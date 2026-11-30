###############################################################################
#
# MIT License
#
# Copyright (c) 2026 Advanced Micro Devices, Inc.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
###############################################################################
"""Carry HTTP from this process to a host that only an SSH server can reach.

SshRelayTunnel opens one SSH channel per HTTP connection and hands the caller one end of a
socket pair, with a pump thread copying bytes between the other end and the channel. Nothing
listens on a local port. SshRelayAdapter plugs the tunnel into requests, so a session sends to
the real AMC URL and urllib3 takes its socket from the tunnel instead of dialling the host.
"""
from __future__ import annotations

import logging
import select
import socket
import threading
from typing import Any, Optional

from paramiko.common import OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
from paramiko.ssh_exception import ChannelException, SSHException
from requests.adapters import HTTPAdapter
from requests.exceptions import InvalidProxyURL
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import NewConnectionError
from urllib3.poolmanager import PoolManager

from nodescraper.connection.inband.inbandremote import CHANNEL_OPEN_TIMEOUT, RemoteShell
from nodescraper.connection.oob_ssh.bmc_relay import (
    DEFAULT_EXEC_RELAY_CMD,
    ChannelMode,
    exec_relay_failure_detail,
    open_relay_channel,
    validate_exec_relay_cmd,
)

_BUFFER_SIZE = 32 * 1024
_PUMP_POLL_INTERVAL = 1.0
_JOIN_TIMEOUT = 5.0
_EXIT_STATUS_WAIT = 0.5
_PROHIBITED_HINT = (
    "the BMC does not allow port forwarding, set channel_mode to 'exec' (or 'auto') with an "
    "exec_relay_cmd such as 'nc {host} {port}'"
)
# Shell exit status for a command that is not installed.
_COMMAND_NOT_FOUND = 127
_NOT_FOUND_HINT = (
    "the command in exec_relay_cmd '{cmd}' was not found on the BMC, set exec_relay_cmd to "
    "one the BMC has, such as 'nc {{host}} {{port}}'"
)
# Keyword that carries the tunnel from the pool manager to each urllib3 connection.
_TUNNEL_KW = "relay_tunnel"


def _logger() -> logging.Logger:
    """Return the shared nodescraper logger.

    Returns:
        The "nodescraper" logger.
    """
    return logging.getLogger("nodescraper")


def _close(resource: Any, what: str) -> None:
    """Close a socket or channel during cleanup, logging when the close fails.

    Args:
        resource: Socket or paramiko channel to close.
        what: Short description used in the debug message.
    """
    try:
        resource.close()
    except (OSError, SSHException, EOFError) as exc:
        _logger().debug("SSH relay tunnel: skipped closing %s, close failed: %s", what, exc)


def _normalize_host(host: str) -> str:
    """Return a host in the form used to compare request hosts with the tunnel's target.

    Args:
        host: Hostname or IP address, IPv6 optionally in brackets.

    Returns:
        Lower-case host without brackets or a trailing dot.
    """
    return host.strip("[]").rstrip(".").lower()


class SshRelayTunnelError(OSError):
    """Raised when the tunnel cannot give the caller a stream to the remote host."""


class SshRelayTunnel:
    """Open byte streams to host:port through a RemoteShell's SSH transport.

    open_socket() runs in the caller's thread and opens one channel with
    bmc_relay.open_relay_channel. ChannelMode.DIRECT_TCPIP opens an SSH direct-tcpip channel,
    which needs the SSH server to allow TCP forwarding. ChannelMode.EXEC runs exec_relay_cmd
    (socat by default, or for example "nc {host} {port}") on the SSH server and relays through
    its stdin/stdout. ChannelMode.AUTO tries direct-tcpip and switches to exec when forwarding
    is prohibited; once it has switched, later streams go straight to exec.

    No local port is opened: the caller gets one end of a socket pair, so only this process can
    use the tunnel.
    """

    def __init__(
        self,
        shell: RemoteShell,
        remote_host: str,
        remote_port: int,
        channel_timeout: float = CHANNEL_OPEN_TIMEOUT,
        mode: ChannelMode = ChannelMode.DIRECT_TCPIP,
        exec_relay_cmd: str = DEFAULT_EXEC_RELAY_CMD,
    ):
        """Create a tunnel. No channel is opened until open_socket() is called.

        Args:
            shell: Connected RemoteShell whose SSH transport carries the traffic.
            remote_host: Host to connect to, as seen from the SSH server.
            remote_port: Port to connect to on remote_host.
            channel_timeout: Seconds to wait for each SSH channel to open.
            mode: How the SSH server reaches remote_host: DIRECT_TCPIP, EXEC or AUTO.
            exec_relay_cmd: Relay command template with {host} and {port}, run on the SSH
                server in EXEC mode and after an AUTO fallback.

        Raises:
            ValueError: If mode is not a ChannelMode value, or exec_relay_cmd lacks {host} or
                {port}.
        """
        self._mode = ChannelMode(mode)
        self._open_mode = self._mode
        self._exec_relay_cmd = validate_exec_relay_cmd(exec_relay_cmd)
        self._shell = shell
        self._remote_host = remote_host
        self._remote_port = remote_port
        self._channel_timeout = channel_timeout
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self._live: list[tuple[socket.socket, Any]] = []
        self._pumps: list[threading.Thread] = []
        self._relay_errors: dict[int, str] = {}

    @property
    def remote_host(self) -> str:
        """Host the tunnel connects to, as seen from the SSH server.

        Returns:
            The remote_host passed to the constructor.
        """
        return self._remote_host

    @property
    def remote_port(self) -> int:
        """Port the tunnel connects to on remote_host.

        Returns:
            The remote_port passed to the constructor.
        """
        return self._remote_port

    @property
    def mode(self) -> ChannelMode:
        """Channel mode passed to the constructor.

        Returns:
            DIRECT_TCPIP, EXEC or AUTO.
        """
        return self._mode

    @property
    def exec_relay_cmd(self) -> str:
        """Relay command template used in exec mode.

        Returns:
            The template passed to the constructor.
        """
        return self._exec_relay_cmd

    @property
    def stopped(self) -> bool:
        """Whether stop() has been called.

        Returns:
            True after stop().
        """
        return self._stopped.is_set()

    def serves(self, host: str, port: int) -> bool:
        """Return whether host:port is the tunnel's remote host and port.

        Args:
            host: Host from the request URL.
            port: Port from the request URL.

        Returns:
            True when both match remote_host and remote_port.
        """
        return (
            _normalize_host(host) == _normalize_host(self._remote_host)
            and int(port) == self._remote_port
        )

    def _describe(self, mode: ChannelMode) -> str:
        """Return the tunnel description used in error messages.

        Args:
            mode: EXEC for an exec relay; any other mode describes a port forward.

        Returns:
            For example "SSH port forward to 192.0.2.10:80" or "SSH relay to 192.0.2.10:80".
        """
        kind = "relay" if mode is ChannelMode.EXEC else "port forward"
        return f"SSH {kind} to {self._remote_host}:{self._remote_port}"

    def _error(self, mode: ChannelMode, reason: str) -> SshRelayTunnelError:
        """Build the error raised when a stream cannot be opened.

        Args:
            mode: Channel mode that was being opened, used for the wording.
            reason: Why the stream could not be opened.

        Returns:
            Error whose text names the tunnel and the reason.
        """
        message = f"{self._describe(mode)} failed: {reason}"
        _logger().debug(message)
        return SshRelayTunnelError(message)

    def transport_active(self) -> bool:
        """Return whether the shell's current SSH transport is usable.

        Returns:
            True when the transport exists and is active.
        """
        transport = self._shell.client.get_transport()
        return transport is not None and transport.is_active()

    def open_socket(self) -> socket.socket:
        """Open a stream to remote_host:remote_port and return a local socket for it.

        The transport is read from the shell on every call, so a session opened again by
        reconnect_ssh() is used for later streams. A relay that exits non-zero is recorded for
        the calling thread; read it with pop_relay_error().

        Returns:
            Connected socket; bytes written to it reach the remote host.

        Raises:
            SshRelayTunnelError: When the tunnel is stopped, the SSH transport is not active,
                or the SSH server does not open the channel.
        """
        open_mode = self._open_mode
        if self._stopped.is_set():
            raise self._error(open_mode, "the tunnel is stopped")
        transport = self._shell.client.get_transport()
        if transport is None or not transport.is_active():
            raise self._error(open_mode, "SSH transport is not active")
        try:
            chan, used_mode = open_relay_channel(
                transport,
                self._remote_host,
                self._remote_port,
                mode=open_mode,
                exec_relay_cmd=self._exec_relay_cmd,
                timeout=self._channel_timeout,
                logger=_logger(),
            )
        except ChannelException as exc:
            reason = str(exc.text) or f"channel open refused (code {exc.code})"
            if (
                open_mode is ChannelMode.DIRECT_TCPIP
                and exc.code == OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
            ):
                reason = f"{reason}; {_PROHIBITED_HINT}"
            raise self._error(open_mode, reason) from exc
        except (SSHException, OSError, EOFError) as exc:
            raise self._error(open_mode, str(exc) or type(exc).__name__) from exc
        if chan is None:
            raise self._error(open_mode, "SSH server returned no channel")
        if open_mode is ChannelMode.AUTO and used_mode is ChannelMode.EXEC:
            self._open_mode = ChannelMode.EXEC

        client_end, relay_end = socket.socketpair()
        pump = threading.Thread(
            target=self._relay,
            args=(relay_end, chan, used_mode, threading.get_ident()),
            name=f"ssh-relay-{self._remote_host}:{self._remote_port}",
            daemon=True,
        )
        with self._lock:
            if self._stopped.is_set():
                _close(client_end, "client socket opened during stop")
                _close(relay_end, "relay socket opened during stop")
                _close(chan, "SSH channel opened during stop")
                raise self._error(used_mode, "the tunnel is stopped")
            self._pumps = [t for t in self._pumps if t.is_alive()]
            self._pumps.append(pump)
            self._live.append((relay_end, chan))
        pump.start()
        return client_end

    def pop_relay_error(self) -> Optional[str]:
        """Return and forget the last relay failure recorded for the calling thread.

        Returns:
            Error text, or None when no relay opened by this thread has failed since the last
            call.
        """
        with self._lock:
            return self._relay_errors.pop(threading.get_ident(), None)

    def stop(self) -> None:
        """Refuse new streams, close every open one and wait for the pump threads.

        Returns:
            None.
        """
        self._stopped.set()
        with self._lock:
            live = list(self._live)
            self._live.clear()
            pumps = list(self._pumps)
            self._pumps.clear()
        for relay_end, chan in live:
            try:
                relay_end.shutdown(socket.SHUT_RDWR)
            except OSError as exc:
                _logger().debug("SSH relay tunnel: skipped shutting down a relay socket: %s", exc)
            _close(relay_end, "relay socket")
            _close(chan, "relay SSH channel")
        for pump in pumps:
            if pump is threading.current_thread():
                continue
            pump.join(timeout=_JOIN_TIMEOUT)
            if pump.is_alive():
                _logger().debug("SSH relay tunnel: pump thread did not exit within timeout")

    def _relay(
        self, relay_end: socket.socket, chan: Any, used_mode: ChannelMode, requester: int
    ) -> None:
        """Pump one stream until it ends, record an exec relay failure, then close it.

        The failure is recorded before relay_end is closed, so the caller sees EOF only after
        pop_relay_error() can return it.

        Args:
            relay_end: Socket-pair end owned by the tunnel.
            chan: Open paramiko channel to the remote host.
            used_mode: Mode the channel was opened with.
            requester: Ident of the thread that called open_socket().
        """
        pair = (relay_end, chan)
        try:
            self._pump(relay_end, chan)
            if used_mode is ChannelMode.EXEC:
                self._record_relay_exit(chan, requester)
        finally:
            with self._lock:
                if pair in self._live:
                    self._live.remove(pair)
            _close(relay_end, "relay socket")
            _close(chan, "relay SSH channel")

    def _record_relay_exit(self, chan: Any, requester: int) -> None:
        """Record why an exec relay ended, when it exited non-zero.

        The exit status is waited for briefly only when the remote side sent EOF, since a
        local client that closes first leaves the relay running a little longer.

        Args:
            chan: Exec relay channel after the pump has returned.
            requester: Ident of the thread the failure is recorded for.
        """
        wait = _EXIT_STATUS_WAIT if chan.eof_received else 0.0
        detail = exec_relay_failure_detail(chan, wait=wait)
        if not detail:
            return
        if chan.recv_exit_status() == _COMMAND_NOT_FOUND:
            detail = f"{detail}; {_NOT_FOUND_HINT.format(cmd=self._exec_relay_cmd)}"
        message = f"{self._describe(ChannelMode.EXEC)} failed: {detail}"
        _logger().debug(message)
        with self._lock:
            self._relay_errors[requester] = message

    @staticmethod
    def _pump(sock: socket.socket, chan: Any) -> None:
        """Copy bytes both ways between a socket and an SSH channel until either closes.

        Args:
            sock: Socket-pair end owned by the tunnel.
            chan: Open paramiko channel to the remote host.
        """
        try:
            while True:
                readable, _, _ = select.select([sock, chan], [], [], _PUMP_POLL_INTERVAL)
                if sock in readable:
                    data = sock.recv(_BUFFER_SIZE)
                    if not data:
                        return
                    chan.sendall(data)
                if chan in readable:
                    data = chan.recv(_BUFFER_SIZE)
                    if not data:
                        return
                    sock.sendall(data)
        except (OSError, ValueError, SSHException, EOFError) as exc:
            _logger().debug("SSH relay tunnel: stream ended on error, closing it: %s", exc)


def _tunnel_socket(conn: HTTPConnection, tunnel: Optional[SshRelayTunnel]) -> socket.socket:
    """Return a socket for a urllib3 connection, opened through the tunnel.

    Args:
        conn: Connection asking for a socket; its host and port must be the tunnel's target.
        tunnel: Tunnel attached by SshRelayAdapter.

    Returns:
        Socket from tunnel.open_socket(), with the connection's timeout applied.

    Raises:
        NewConnectionError: When no tunnel is attached, the host or port is not the tunnel's
            target, or the tunnel cannot open a stream.
    """
    if tunnel is None:
        raise NewConnectionError(conn, "no SSH relay tunnel is attached to this connection")
    if not tunnel.serves(conn.host, conn.port):
        refused = SshRelayTunnelError(
            f"refusing to send a request for {conn.host}:{conn.port} through the SSH relay "
            f"tunnel to {tunnel.remote_host}:{tunnel.remote_port}"
        )
        raise NewConnectionError(conn, str(refused)) from refused
    try:
        sock = tunnel.open_socket()
    except SshRelayTunnelError as exc:
        raise NewConnectionError(conn, str(exc)) from exc
    if isinstance(conn.timeout, (int, float)):
        sock.settimeout(conn.timeout)
    return sock


class _RelayHTTPConnection(HTTPConnection):
    """urllib3 HTTP connection whose socket comes from an SshRelayTunnel."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._relay_tunnel: Optional[SshRelayTunnel] = kwargs.pop(_TUNNEL_KW, None)
        super().__init__(*args, **kwargs)

    def _new_conn(self) -> socket.socket:
        return _tunnel_socket(self, self._relay_tunnel)


class _RelayHTTPSConnection(HTTPSConnection):
    """urllib3 HTTPS connection whose socket comes from an SshRelayTunnel.

    TLS runs over the tunnel socket, with the request URL's host for SNI.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._relay_tunnel: Optional[SshRelayTunnel] = kwargs.pop(_TUNNEL_KW, None)
        super().__init__(*args, **kwargs)

    def _new_conn(self) -> socket.socket:
        return _tunnel_socket(self, self._relay_tunnel)


class _RelayHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = _RelayHTTPConnection


class _RelayHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _RelayHTTPSConnection


class _RelayPoolManager(PoolManager):
    """PoolManager whose pools build tunnel connections for one SshRelayTunnel."""

    def __init__(self, tunnel: SshRelayTunnel, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._relay_tunnel = tunnel
        self.pool_classes_by_scheme = {
            "http": _RelayHTTPConnectionPool,
            "https": _RelayHTTPSConnectionPool,
        }

    def _new_pool(
        self,
        scheme: str,
        host: str,
        port: int,
        request_context: Optional[dict[str, Any]] = None,
    ) -> HTTPConnectionPool:
        pool = super()._new_pool(scheme, host, port, request_context)
        pool.conn_kw[_TUNNEL_KW] = self._relay_tunnel
        return pool


class SshRelayAdapter(HTTPAdapter):
    """requests adapter that sends every request through an SshRelayTunnel.

    Mount it for "http://" and "https://". Requests keep the real URL, so the Host header and
    TLS SNI name the remote host; only the socket comes from the tunnel. A request for any
    other host or port fails with requests.ConnectionError before a channel is opened.
    """

    def __init__(self, tunnel: SshRelayTunnel, **kwargs: Any) -> None:
        """Create the adapter.

        Args:
            tunnel: Tunnel that opens a stream for each new connection.
            **kwargs: Passed to HTTPAdapter.
        """
        self._relay_tunnel = tunnel
        super().__init__(**kwargs)

    def init_poolmanager(
        self, connections: int, maxsize: int, block: bool = False, **pool_kwargs: Any
    ) -> None:
        """Create the pool manager; called by HTTPAdapter.__init__.

        Args:
            connections: Number of connection pools to cache.
            maxsize: Maximum connections kept per pool.
            block: Whether to block when no free connection is available.
            **pool_kwargs: Extra pool keyword arguments.
        """
        self._pool_connections = connections
        self._pool_maxsize = maxsize
        self._pool_block = block
        self.poolmanager = _RelayPoolManager(
            self._relay_tunnel,
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            **pool_kwargs,
        )

    def proxy_manager_for(self, proxy: str, **proxy_kwargs: Any) -> Any:
        """Refuse HTTP proxies, which would send the request around the tunnel.

        Args:
            proxy: Proxy URL.
            **proxy_kwargs: Ignored.

        Raises:
            requests.exceptions.InvalidProxyURL: Always.
        """
        raise InvalidProxyURL(f"HTTP proxy {proxy} cannot be used through the SSH relay tunnel")

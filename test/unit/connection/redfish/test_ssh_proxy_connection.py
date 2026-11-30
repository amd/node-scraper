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
import logging
import shlex
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Iterator, Optional, cast, get_args
from unittest.mock import MagicMock, patch

import pytest
import requests
from paramiko import ChannelException, RejectPolicy, WarningPolicy
from pydantic import ValidationError

from nodescraper.connection.inband.inband import CommandArtifact
from nodescraper.connection.inband.inbandremote import (
    RemoteShell,
    SSHConnectionError,
    WarningPolicyRemoteShell,
)
from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_ssh.amc_manager import AmcRemoteShell
from nodescraper.connection.oob_ssh.amc_params import AmcInBandConnectionParams
from nodescraper.connection.oob_ssh.bmc_relay import (
    DEFAULT_EXEC_RELAY_CMD,
    EXEC_RELAY_CHANNEL_NAME,
    ChannelMode,
    validate_exec_relay_cmd,
)
from nodescraper.connection.redfish.redfish_connection import RedfishConnectionError
from nodescraper.connection.redfish.redfish_manager import MultiTargetRedfishConnection
from nodescraper.connection.redfish.redfish_path import RedfishPath
from nodescraper.connection.redfish.ssh_proxy_connection import (
    CONNECTION_CHANNEL_MODES,
    CurlResponse,
    SshProxyRedfishConnection,
    parse_curl_headers,
    split_curl_stdout,
)
from nodescraper.connection.redfish.ssh_proxy_manager import (
    RedfishSshProxyConnectionManager,
    _close_shell,
)
from nodescraper.connection.redfish.ssh_proxy_params import (
    ProxyChannelMode,
    RedfishSshProxyConnectionParams,
)
from nodescraper.connection.redfish.ssh_relay_tunnel import (
    SshRelayAdapter,
    SshRelayTunnel,
    SshRelayTunnelError,
)
from nodescraper.enums import ExecutionStatus


class FakeRemoteShell:
    def __init__(self, status=200, headers="", body=b"{}", fail_times=0, reconnect_error=None):
        self.status = status
        self.headers = headers
        self.body = body
        self.commands = []
        self.client = MagicMock()
        self.fail_times = fail_times
        self.reconnect_error = reconnect_error
        self.reconnects = 0
        self._curls = 0
        self._proxy_ssh_down = False

    def run_command(self, command, sudo=False, timeout=30, strip=True):
        self.commands.append(command)
        if command.startswith("curl"):
            self._curls += 1
            if self._curls <= self.fail_times:
                return CommandArtifact(
                    command=command,
                    stdout="",
                    stderr="Server connection dropped:",
                    exit_code=124,
                )
            parts = shlex.split(command)
            trailer = parts[parts.index("-w") + 1].replace("%{http_code}", str(self.status))
            stdout = f"{self.headers}{self.body.decode('utf-8')}{trailer}"
            return CommandArtifact(command=command, stdout=stdout, stderr="", exit_code=0)
        return CommandArtifact(command=command, stdout="", stderr="unexpected", exit_code=1)

    def reconnect_ssh(self):
        self.reconnects += 1
        if self.reconnect_error is not None:
            raise self.reconnect_error


AMC_HOST = "192.0.2.10"
AMC_PORT = 80
AMC_BASE = f"http://{AMC_HOST}:{AMC_PORT}"
OTHER_HOST = "192.0.2.99"
_WAIT_TIMEOUT = 2.0


@dataclass
class RecordedRequest:
    """One HTTP request as seen by the fake Redfish server."""

    method: str
    path: str
    host: Optional[str]
    body: bytes


@dataclass
class CannedResponse:
    """Response the fake Redfish server returns for a path."""

    status: int = 200
    body: bytes = b'{"RedfishVersion": "1.15.0"}'
    headers: dict[str, str] = field(default_factory=lambda: {"Content-Type": "application/json"})


class _RecordingHandler(BaseHTTPRequestHandler):
    """Record each request on the server and reply with its canned response."""

    server: "FakeRedfishServer"

    def _serve(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.record(
            RecordedRequest(
                method=self.command,
                path=self.path,
                host=self.headers.get("Host"),
                body=body,
            )
        )
        canned = self.server.response_for(self.path)
        self.send_response(canned.status)
        for name, value in canned.headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(canned.body)))
        self.end_headers()
        self.wfile.write(canned.body)

    def log_message(self, format: str, *args: Any) -> None:
        """Keep test output quiet."""


# http.server dispatches on do_<VERB> method names.
for _verb in ("GET", "POST", "PATCH", "DELETE"):
    setattr(_RecordingHandler, f"do_{_verb}", _RecordingHandler._serve)


class FakeRedfishServer(ThreadingHTTPServer):
    """Local HTTP server on 127.0.0.1 standing in for the AMC behind the SSH tunnel."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _RecordingHandler)
        self.requests: list[RecordedRequest] = []
        self.default_response = CannedResponse()
        self.responses: dict[str, CannedResponse] = {}
        self._record_lock = threading.Lock()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def set_response(self, path: str, response: CannedResponse) -> None:
        self.responses[path] = response

    def response_for(self, path: str) -> CannedResponse:
        return self.responses.get(path, self.default_response)

    def record(self, request: RecordedRequest) -> None:
        with self._record_lock:
            self.requests.append(request)


@dataclass
class ChannelCall:
    """Arguments of one FakeTransport.open_channel call."""

    kind: str
    dest: Any
    src: Any
    timeout: Optional[float]


SOCAT_NOT_FOUND = b"sh: socat: not found\n"
NC_REFUSED = b"nc: can't connect to remote host (192.0.2.10): Connection refused\n"
NOT_FOUND_HINT = (
    "the command in exec_relay_cmd 'socat - TCP:{host}:{port}' was not found on the BMC, "
    "set exec_relay_cmd to one the BMC has, such as 'nc {host} {port}'"
)
PROHIBITED_HINT = (
    "the BMC does not allow port forwarding, set channel_mode to 'exec' (or 'auto') with "
    "an exec_relay_cmd such as 'nc {host} {port}'"
)
PROHIBITED = ChannelException(1, "Administratively prohibited")


class FakeExecChannel:
    """paramiko exec-channel stand-in backed by a real socket.

    Exposes what SshRelayTunnel and bmc_relay use in exec mode: select via fileno(), the
    data methods, set_name/get_name, exec_command, status_event, and the exit-status and
    stderr accessors.
    """

    def __init__(self, sock: socket.socket, exit_status: Optional[int] = None, stderr=b""):
        self._sock = sock
        self._exit_status = exit_status
        self._stderr = stderr
        self._name = "session"
        self.status_event = threading.Event()
        if exit_status is not None:
            self.status_event.set()
        self.eof_received = exit_status is not None
        self.commands: list[str] = []

    def set_name(self, name: str) -> None:
        self._name = name

    def get_name(self) -> str:
        return self._name

    def exec_command(self, command: str) -> None:
        self.commands.append(command)

    def fileno(self) -> int:
        return self._sock.fileno()

    def recv(self, size: int) -> bytes:
        return self._sock.recv(size)

    def sendall(self, data: bytes) -> None:
        self._sock.sendall(data)

    def close(self) -> None:
        self._sock.close()

    def recv_exit_status(self) -> int:
        assert self._exit_status is not None
        return self._exit_status

    def recv_stderr_ready(self) -> bool:
        return bool(self._stderr)

    def recv_stderr(self, size: int) -> bytes:
        data, self._stderr = self._stderr[:size], self._stderr[size:]
        return data


def _exited_relay(status: int, stderr: bytes) -> FakeExecChannel:
    """Return an exec channel whose relay has already exited with status and stderr."""
    sock, peer = socket.socketpair()
    peer.close()
    return FakeExecChannel(sock, exit_status=status, stderr=stderr)


class FakeTransport:
    """paramiko Transport stand-in whose channels are plain sockets to the fake server."""

    def __init__(
        self,
        http_port: int,
        active: bool = True,
        channel_error: Optional[BaseException] = None,
        relay_exit_status: Optional[int] = None,
        relay_stderr: bytes = b"",
    ):
        self.http_port = http_port
        self.active = active
        self.channel_error = channel_error
        self.relay_exit_status = relay_exit_status
        self.relay_stderr = relay_stderr
        self.channel_calls: list[ChannelCall] = []
        self.sessions: list[FakeExecChannel] = []
        self.session_timeouts: list[Optional[float]] = []

    def is_active(self) -> bool:
        return self.active

    def open_channel(self, kind: str, dest: Any = None, src: Any = None, timeout=None):
        self.channel_calls.append(ChannelCall(kind=kind, dest=dest, src=src, timeout=timeout))
        if self.channel_error is not None:
            raise self.channel_error
        return socket.create_connection(("127.0.0.1", self.http_port))

    def _new_session(self) -> FakeExecChannel:
        if self.relay_exit_status is not None:
            return _exited_relay(self.relay_exit_status, self.relay_stderr)
        return FakeExecChannel(socket.create_connection(("127.0.0.1", self.http_port)))

    def open_session(self, timeout=None) -> FakeExecChannel:
        """Open a fake exec channel: a relay to the fake server, or a relay that exits."""
        self.session_timeouts.append(timeout)
        chan = self._new_session()
        self.sessions.append(chan)
        return chan


class PerThreadRelayTransport(FakeTransport):
    """Transport whose exec relays fail differently depending on the requesting thread."""

    def __init__(self, http_port: int, failures: dict[str, tuple[int, bytes]]):
        super().__init__(http_port)
        self.failures = failures

    def _new_session(self) -> FakeExecChannel:
        status, stderr = self.failures[threading.current_thread().name]
        return _exited_relay(status, stderr)


class FakeTunnelShell:
    """RemoteShell stand-in for the SSH relay tunnel: exposes the current transport only."""

    def __init__(
        self,
        transport: Optional[FakeTransport],
        reconnect_transport: Optional[FakeTransport] = None,
        reconnect_error: Optional[BaseException] = None,
    ):
        self.transport = transport
        self.reconnect_transport = reconnect_transport
        self.reconnect_error = reconnect_error
        self.reconnects = 0
        self._proxy_ssh_down = False
        self.client = MagicMock()
        self.client.get_transport.side_effect = lambda: self.transport
        self.run_command = MagicMock()

    def reconnect_ssh(self) -> None:
        self.reconnects += 1
        if self.reconnect_error is not None:
            raise self.reconnect_error
        if self.reconnect_transport is not None:
            self.transport = self.reconnect_transport


@pytest.fixture
def http_server() -> Iterator[FakeRedfishServer]:
    server = FakeRedfishServer()
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        name="fake-redfish-http",
        daemon=True,
    )
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def transport(http_server: FakeRedfishServer) -> FakeTransport:
    return FakeTransport(http_server.port)


@pytest.fixture
def tunnel_shell(transport: FakeTransport) -> FakeTunnelShell:
    return FakeTunnelShell(transport)


@pytest.fixture
def make_tunnel() -> Iterator[Callable[..., SshRelayTunnel]]:
    """Build SshRelayTunnels that are always stopped at teardown."""
    created: list[SshRelayTunnel] = []

    def _make(
        shell: Any,
        host: str = AMC_HOST,
        port: int = AMC_PORT,
        mode: ChannelMode = ChannelMode.DIRECT_TCPIP,
        exec_relay_cmd: str = DEFAULT_EXEC_RELAY_CMD,
    ) -> SshRelayTunnel:
        tunnel = SshRelayTunnel(
            shell, host, port, channel_timeout=5.0, mode=mode, exec_relay_cmd=exec_relay_cmd
        )
        created.append(tunnel)
        return tunnel

    yield _make
    for tunnel in created:
        tunnel.stop()


@pytest.fixture
def make_conn(
    make_tunnel: Callable[..., SshRelayTunnel],
) -> Callable[..., SshProxyRedfishConnection]:
    """Build a connection that sends through a new SshRelayTunnel."""

    def _make(
        shell: Any,
        mode: ChannelMode = ChannelMode.DIRECT_TCPIP,
        exec_relay_cmd: str = DEFAULT_EXEC_RELAY_CMD,
    ) -> SshProxyRedfishConnection:
        tunnel = make_tunnel(shell, mode=mode, exec_relay_cmd=exec_relay_cmd)
        return SshProxyRedfishConnection(
            shell, AMC_BASE, api_root="redfish/v1", tunnel=tunnel, channel_mode=mode.value
        )

    return _make


@pytest.fixture
def tunnel_cls() -> Iterator[MagicMock]:
    """Patch the manager's SshRelayTunnel; each instance is a MagicMock kept in .created."""
    created: list[MagicMock] = []

    def _make(
        shell: Any,
        host: str,
        port: int,
        mode: ChannelMode = ChannelMode.DIRECT_TCPIP,
        exec_relay_cmd: str = DEFAULT_EXEC_RELAY_CMD,
    ) -> MagicMock:
        tunnel = MagicMock(name=f"tunnel-{host}")
        tunnel.mode = mode
        tunnel.exec_relay_cmd = exec_relay_cmd
        created.append(tunnel)
        return tunnel

    with patch(
        "nodescraper.connection.redfish.ssh_proxy_manager.SshRelayTunnel", side_effect=_make
    ) as cls:
        cls.created = created
        yield cls


def _wait_for(predicate: Callable[[], bool], timeout: float = _WAIT_TIMEOUT) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _relay_threads() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if t.name.startswith("ssh-relay") and t.is_alive()}


def _run_in_threads(
    names: list[str], target: Callable[[str], Any]
) -> dict[str, tuple[Any, Optional[BaseException]]]:
    """Run target(name) in one thread per name and return each result or exception."""
    results: dict[str, tuple[Any, Optional[BaseException]]] = {}

    def _run(name: str) -> None:
        try:
            results[name] = (target(name), None)
        except Exception as exc:
            results[name] = (None, exc)

    threads = [threading.Thread(target=_run, args=(name,), name=name) for name in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert set(results) == set(names)
    return results


def test_parse_curl_headers_last_hop_wins():
    text = (
        "HTTP/1.1 301 Moved\n"
        "Location: /old\n"
        "\n"
        "HTTP/1.1 200 OK\n"
        "Location: /redfish/v1/TaskService/Tasks/1\n"
        "Content-Type: application/json\n"
        "\n"
    )
    headers = parse_curl_headers(text)
    assert headers["Location"] == "/redfish/v1/TaskService/Tasks/1"
    assert headers["Content-Type"] == "application/json"


def test_curl_response_json_and_ok():
    resp = CurlResponse(200, b'{"Id": "root"}')
    assert resp.ok
    assert resp.json() == {"Id": "root"}
    assert resp.reason == "OK"


def test_ssh_proxy_get_uses_quoted_internal_url():
    shell = FakeRemoteShell(
        headers="HTTP/1.1 200 OK\nContent-Type: application/json\n\n",
        body=b'{"RedfishVersion": "1.15.0"}',
    )
    conn = SshProxyRedfishConnection(
        shell, "http://192.0.2.10:80", api_root="redfish/v1", channel_mode="curl"
    )
    data = conn.get_service_root()
    assert data["RedfishVersion"] == "1.15.0"
    curl_cmds = [c for c in shell.commands if c.startswith("curl")]
    assert len(curl_cmds) == 1
    assert "http://192.0.2.10:80/redfish/v1" in curl_cmds[0]
    assert "-D -" in curl_cmds[0]
    assert "-o -" in curl_cmds[0]
    assert " -L " not in curl_cmds[0]
    assert all(not command.startswith("mktemp") for command in shell.commands)
    assert shell.reconnects == 0


def test_split_curl_stdout_keeps_crlf_body():
    marker = "NODESCRAPERdeadbeef"
    raw = (
        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"
        '{"Id": "card"}\n'
        f"{marker}200\n"
    )
    status, headers, body = split_curl_stdout(raw, marker)
    assert status == 200
    assert "Content-Type: application/json" in headers
    assert body == b'{"Id": "card"}'


def test_ssh_proxy_reconnects_once_after_dropped_session():
    shell = FakeRemoteShell(
        headers="HTTP/1.1 200 OK\nContent-Type: application/json\n\n",
        body=b'{"RedfishVersion": "1.15.0"}',
        fail_times=1,
    )
    conn = SshProxyRedfishConnection(
        shell, "http://192.0.2.10:80", api_root="redfish/v1", channel_mode="curl"
    )
    data = conn.get_service_root()
    assert data["RedfishVersion"] == "1.15.0"
    assert shell.reconnects == 1
    assert shell._curls == 2


def test_ssh_proxy_does_not_retry_after_the_second_drop():
    shell = FakeRemoteShell(fail_times=5)
    conn = SshProxyRedfishConnection(
        shell, "http://192.0.2.10:80", api_root="redfish/v1", channel_mode="curl"
    )
    with pytest.raises(RedfishConnectionError, match="Server connection dropped"):
        conn.get_service_root()
    with pytest.raises(RedfishConnectionError, match="SSH session not active"):
        conn.get_service_root()
    assert shell.reconnects == 1
    assert shell._curls == 2


def test_ssh_proxy_reports_reconnect_failure():
    shell = FakeRemoteShell(fail_times=1, reconnect_error=SSHConnectionError("SSH Request timeout"))
    conn = SshProxyRedfishConnection(
        shell, "http://192.0.2.10:80", api_root="redfish/v1", channel_mode="curl"
    )
    with pytest.raises(RedfishConnectionError, match="SSH proxy reconnect failed"):
        conn.get_service_root()
    assert shell.reconnects == 1
    assert shell._curls == 1


def test_ssh_proxy_curl_timeout_does_not_reconnect():
    shell = FakeRemoteShell()

    def timed_out(command, sudo=False, timeout=30, strip=True):
        shell.commands.append(command)
        return CommandArtifact(
            command=command, stdout="", stderr="Command timed out", exit_code=124
        )

    shell.run_command = timed_out
    conn = SshProxyRedfishConnection(
        shell, "http://192.0.2.10:80", api_root="redfish/v1", channel_mode="curl"
    )
    with pytest.raises(RedfishConnectionError, match="Command timed out"):
        conn.get_service_root()
    assert shell.reconnects == 0


def test_download_binary_retries_after_dropped_command_session():
    shell = FakeRemoteShell()
    results = [
        CommandArtifact(
            command="curl", stdout="", stderr="Server connection dropped", exit_code=124
        ),
        CommandArtifact(command="curl", stdout="OK\n", stderr="", exit_code=0),
    ]

    def run_command(command, sudo=False, timeout=30, strip=True):
        shell.commands.append(command)
        if command.startswith("rm -f"):
            return CommandArtifact(command=command, stdout="", stderr="", exit_code=0)
        return results.pop(0)

    shell.run_command = run_command
    sftp = MagicMock()
    sftp.open.return_value.__enter__.return_value.read.return_value = b"\x00archive"
    shell.client.open_sftp.return_value = sftp
    conn = SshProxyRedfishConnection(shell, "http://192.0.2.10:80")

    assert conn.download_binary("/attachment") == b"\x00archive"
    assert shell.reconnects == 1
    assert len([command for command in shell.commands if command.startswith("curl")]) == 2


def test_download_binary_retries_after_interrupted_sftp_transfer():
    shell = FakeRemoteShell()
    shell.run_command = lambda command, **kwargs: CommandArtifact(
        command=command, stdout="OK\n", stderr="", exit_code=0
    )
    sftp = MagicMock()
    sftp.open.return_value.__enter__.return_value.read.return_value = b"\x00archive"
    shell.client.open_sftp.side_effect = [EOFError(), sftp]
    conn = SshProxyRedfishConnection(shell, "http://192.0.2.10:80")

    assert conn.download_binary("/attachment") == b"\x00archive"
    assert shell.reconnects == 1
    assert shell.client.open_sftp.call_count == 2


def test_download_binary_rejects_http_error_status():
    shell = FakeRemoteShell()

    def run_command(command, sudo=False, timeout=30, strip=True):
        shell.commands.append(command)
        if command.startswith("rm -f"):
            return CommandArtifact(command=command, stdout="", stderr="", exit_code=0)
        return CommandArtifact(
            command=command, stdout="", stderr="curl: (22) HTTP 404", exit_code=22
        )

    shell.run_command = run_command
    conn = SshProxyRedfishConnection(shell, "http://192.0.2.10:80")

    assert conn.download_binary("/missing") is None
    assert shell.reconnects == 0
    assert "--fail" in next(command for command in shell.commands if command.startswith("curl"))


def test_ssh_proxy_post_includes_json_body():
    shell = FakeRemoteShell(body=b'{"TaskState": "Running"}')
    conn = SshProxyRedfishConnection(shell, "http://192.0.2.10:80", channel_mode="curl")
    resp = conn.post(
        "redfish/v1/Managers/dummy-amc/LogServices/Dump/Actions/LogService.CollectDiagnosticData",
        json={"DiagnosticDataType": "Manager"},
    )
    assert resp.status_code == 200
    curl_cmds = [c for c in shell.commands if c.startswith("curl")]
    assert "-X POST" in curl_cmds[0]
    assert "DiagnosticDataType" in curl_cmds[0]


def test_ssh_proxy_curl_post_is_not_retried_after_reconnect():
    """A curl POST on a dropped session reconnects for later calls but does not run again."""
    shell = FakeRemoteShell(body=b'{"RedfishVersion": "1.15.0"}', fail_times=1)
    conn = SshProxyRedfishConnection(shell, AMC_BASE, api_root="redfish/v1", channel_mode="curl")

    with pytest.raises(RedfishConnectionError) as exc_info:
        conn.post("redfish/v1/Managers/1/Actions/Manager.Reset", json={})

    assert "Server connection dropped" in str(exc_info.value)
    assert "the POST was not retried" in str(exc_info.value)
    assert shell.reconnects == 1
    assert shell._curls == 1
    assert shell._proxy_ssh_down is False
    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    assert shell._curls == 2


def test_ssh_proxy_manager_connect_success(system_info, tunnel_cls):
    shell = FakeRemoteShell(body=b'{"RedfishVersion": "1.15.0"}')
    shell.connect_ssh = MagicMock()
    params = {
        "host": "192.0.2.10",
        "port": 80,
        "use_https": False,
        "ssh": {
            "hostname": "bmc.example.test",
            "username": "testuser",
            "key_filename": "/tmp/dummy_id",
        },
    }
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with (
        patch(
            "nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell",
            return_value=shell,
        ),
        patch.object(
            SshProxyRedfishConnection, "get_service_root", return_value={"RedfishVersion": "1"}
        ),
    ):
        result = mgr.connect()
    assert result.status in (ExecutionStatus.UNSET, ExecutionStatus.OK)
    assert isinstance(mgr.connection, SshProxyRedfishConnection)
    tunnel_cls.assert_called_once_with(
        shell,
        "192.0.2.10",
        80,
        mode=ChannelMode.DIRECT_TCPIP,
        exec_relay_cmd=DEFAULT_EXEC_RELAY_CMD,
    )
    tunnel = tunnel_cls.created[0]
    assert mgr.connection._tunnel is tunnel
    assert mgr.connection.channel_mode == "direct-tcpip"
    assert shell.commands == []

    mgr.disconnect()
    tunnel.stop.assert_called_once_with()
    assert shell.client.close.called


@pytest.mark.parametrize(("use_https", "expected_port"), [(True, 443), (False, 80)])
def test_ssh_proxy_manager_default_port_by_scheme(
    system_info, tunnel_cls, use_https, expected_port
):
    """With no port configured, the tunnel targets 443 for https and 80 for http."""
    shell = MagicMock()
    params = RedfishSshProxyConnectionParams(
        host="192.0.2.10",
        port=None,
        use_https=use_https,
        channel_mode="exec",
        exec_relay_cmd="nc {host} {port}",
        ssh=SSHConnectionParams(
            hostname="bmc.example.test", username="testuser", key_filename="/tmp/dummy_id"
        ),
    )
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with (
        patch("nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell", return_value=shell),
        patch.object(SshProxyRedfishConnection, "get_service_root", return_value={}),
    ):
        mgr.connect()
    tunnel_cls.assert_called_once_with(
        shell,
        "192.0.2.10",
        expected_port,
        mode=ChannelMode.EXEC,
        exec_relay_cmd="nc {host} {port}",
    )
    assert isinstance(mgr.connection, SshProxyRedfishConnection)
    assert mgr.connection.channel_mode == "exec"


def test_ssh_proxy_manager_curl_mode_creates_no_tunnel(system_info, tunnel_cls):
    """channel_mode curl runs curl on the BMC, so the manager creates no tunnel."""
    shell = FakeRemoteShell(body=b'{"RedfishVersion": "1.15.0"}')
    shell.connect_ssh = MagicMock()
    params = {
        "host": "192.0.2.10",
        "channel_mode": "curl",
        "ssh": {
            "hostname": "bmc.example.test",
            "username": "testuser",
            "key_filename": "/tmp/dummy_id",
        },
    }
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with patch(
        "nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell",
        return_value=shell,
    ):
        result = mgr.connect()
    assert result.status in (ExecutionStatus.UNSET, ExecutionStatus.OK)
    tunnel_cls.assert_not_called()
    assert isinstance(mgr.connection, SshProxyRedfishConnection)
    assert mgr.connection._tunnel is None
    assert mgr.connection.channel_mode == "curl"
    assert [c for c in shell.commands if c.startswith("curl")]

    mgr.disconnect()
    assert shell.client.close.called


def test_ssh_proxy_manager_stops_tunnel_when_redfish_check_fails(system_info, tunnel_cls):
    """A failed service-root check stops the tunnel and closes the BMC session."""
    shell = MagicMock()
    params = {
        "host": "192.0.2.10",
        "ssh": {
            "hostname": "bmc.example.test",
            "username": "testuser",
            "key_filename": "/tmp/dummy_id",
        },
    }
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with (
        patch("nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell", return_value=shell),
        patch.object(
            SshProxyRedfishConnection,
            "get_service_root",
            side_effect=RedfishConnectionError("unreachable"),
        ),
    ):
        result = mgr.connect()
    assert result.status == ExecutionStatus.EXECUTION_FAILURE
    tunnel_cls.created[0].stop.assert_called_once_with()
    assert shell.client.close.called


def test_ssh_proxy_manager_close_failure_is_logged_not_raised(system_info, tunnel_cls):
    """An OSError while closing the BMC session does not mask the connect failure."""
    shell = MagicMock()
    shell.client.close.side_effect = OSError("socket is closed")
    params = {
        "host": "192.0.2.10",
        "ssh": {
            "hostname": "bmc.example.test",
            "username": "testuser",
            "key_filename": "/tmp/dummy_id",
        },
    }
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    tunnel_cls.side_effect = OSError("tunnel failed")
    with patch("nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell", return_value=shell):
        result = mgr.connect()
    assert result.status == ExecutionStatus.EXECUTION_FAILURE
    assert any("tunnel failed" in event.description for event in result.events)
    assert shell.client.close.called


def test_close_shell_eof_error_is_logged_not_raised(caplog):
    shell = MagicMock()
    shell.client.close.side_effect = EOFError("transport gone")

    with caplog.at_level(logging.DEBUG, logger="nodescraper"):
        _close_shell(shell)

    assert shell.client.close.called
    assert any("close failed: transport gone" in record.getMessage() for record in caplog.records)


def test_ssh_proxy_disconnect_closes_every_target_when_one_fails(system_info, caplog):
    """A target whose tunnel fails to stop is logged; every BMC session is still closed."""
    shells = [MagicMock(name="shell-a"), MagicMock(name="shell-b")]
    tunnels = [MagicMock(name="tunnel-a"), MagicMock(name="tunnel-b")]
    tunnels[0].stop.side_effect = OSError("relay socket already closed")
    conns = {
        key: SshProxyRedfishConnection(shell, AMC_BASE, tunnel=tunnel)
        for key, shell, tunnel in zip(("a", "b"), shells, tunnels, strict=False)
    }
    mgr = RedfishSshProxyConnectionManager(
        system_info=system_info,
        connection_args={
            "targets": [
                {
                    "target_key": "a",
                    "host": AMC_HOST,
                    "ssh": {"hostname": "bmc.example.com", "username": "testuser"},
                },
            ]
        },
    )
    mgr.connection = cast(Any, MultiTargetRedfishConnection(conns))

    with caplog.at_level(logging.WARNING):
        mgr.disconnect()

    assert mgr.connection is None
    for shell, tunnel in zip(shells, tunnels, strict=False):
        tunnel.stop.assert_called_once_with()
        assert shell.client.close.called
    assert any(
        "target 'a'" in record.getMessage() and "relay socket already closed" in record.getMessage()
        for record in caplog.records
    )


def test_ssh_proxy_params_require_ssh():
    with pytest.raises(ValidationError):
        RedfishSshProxyConnectionParams(host="192.0.2.10")


def _proxy_target(
    target_key: Optional[str], amc_host: str, ssh_host: str
) -> RedfishSshProxyConnectionParams:
    return RedfishSshProxyConnectionParams(
        target_key=target_key,
        host=amc_host,
        ssh=SSHConnectionParams(
            hostname=ssh_host, username="testuser", key_filename="/tmp/dummy_id"
        ),
    )


def test_ssh_proxy_partial_connect_keeps_reachable_bmc(system_info, tunnel_cls):
    """One unreachable BMC leaves the reachable BMC connected at warning."""
    shells: list[MagicMock] = []

    def factory(_params):
        shell = MagicMock()
        shells.append(shell)
        return shell

    def service_root(conn):
        if "amc-down" in conn.base_url:
            raise RedfishConnectionError("unreachable")
        return {"RedfishVersion": "1.0"}

    params = RedfishSshProxyConnectionParams(
        max_workers=2,
        targets=[
            _proxy_target("good", "192.0.2.10", "bmc-good.example"),
            _proxy_target("bad", "amc-down.example", "bmc-down.example"),
        ],
    )
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with (
        patch(
            "nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell",
            side_effect=factory,
        ),
        patch.object(SshProxyRedfishConnection, "get_service_root", service_root),
    ):
        result = mgr.connect()

    assert result.status == ExecutionStatus.WARNING
    assert isinstance(mgr.connection, MultiTargetRedfishConnection)
    assert set(mgr.connection.target_connections) == {"good"}
    assert "bad" in mgr.connection.failed_targets
    assert mgr.connection.max_workers == 2
    assert shells[1].client.close.called
    assert not shells[0].client.close.called
    good_tunnel, bad_tunnel = tunnel_cls.created
    assert tunnel_cls.call_args_list[1].args[1] == "amc-down.example"
    bad_tunnel.stop.assert_called_once_with()
    good_tunnel.stop.assert_not_called()

    mgr.connection.multi_target_data["good"] = {"label": "ok"}
    mgr.disconnect()
    assert mgr.connection is None
    assert mgr._multi_target_data == {"good": {"label": "ok"}}
    assert shells[0].client.close.called
    good_tunnel.stop.assert_called_once_with()


def test_ssh_proxy_every_target_down_fails_connect(system_info, tunnel_cls):
    """Every target failing is an execution failure and does not set a connection."""

    def service_root(_conn):
        raise RedfishConnectionError("unreachable")

    params = RedfishSshProxyConnectionParams(
        targets=[
            _proxy_target("a", "amc-down-a.example", "bmc-a.example"),
            _proxy_target("b", "amc-down-b.example", "bmc-b.example"),
        ],
    )
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with (
        patch(
            "nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell",
            return_value=MagicMock(),
        ),
        patch.object(SshProxyRedfishConnection, "get_service_root", service_root),
    ):
        result = mgr.connect()

    assert result.status == ExecutionStatus.EXECUTION_FAILURE
    assert mgr.connection is None


def test_ssh_proxy_target_key_defaults_to_ssh_hostname(system_info, tunnel_cls):
    """Targets that share an AMC address stay distinct by SSH hostname."""

    def service_root(_conn):
        return {"RedfishVersion": "1.0"}

    params = RedfishSshProxyConnectionParams(
        targets=[
            _proxy_target(None, "192.0.2.10", "bmc-one.example"),
            _proxy_target(None, "192.0.2.10", "bmc-two.example"),
        ],
    )
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with (
        patch(
            "nodescraper.connection.redfish.ssh_proxy_manager.RemoteShell",
            return_value=MagicMock(),
        ),
        patch.object(SshProxyRedfishConnection, "get_service_root", service_root),
    ):
        result = mgr.connect()

    assert result.status in (ExecutionStatus.UNSET, ExecutionStatus.OK)
    assert isinstance(mgr.connection, MultiTargetRedfishConnection)
    assert set(mgr.connection.target_connections) == {"bmc-one.example", "bmc-two.example"}


def test_tunnel_get_sends_amc_host_over_direct_tcpip(
    http_server, transport, tunnel_shell, make_conn
):
    """A GET is carried over a direct-tcpip channel to the AMC, with the AMC as Host."""
    conn = make_conn(tunnel_shell)

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}

    assert http_server.requests == [
        RecordedRequest(method="GET", path="/redfish/v1", host=AMC_HOST, body=b"")
    ]
    assert len(transport.channel_calls) == 1
    call = transport.channel_calls[0]
    assert call.kind == "direct-tcpip"
    assert call.dest == (AMC_HOST, AMC_PORT)
    assert call.src == ("127.0.0.1", 0)
    assert call.timeout == 5.0
    assert conn.base_url == AMC_BASE
    tunnel_shell.run_command.assert_not_called()
    assert tunnel_shell.reconnects == 0


def test_tunnel_post_sends_json_and_returns_headers(http_server, tunnel_shell, make_conn):
    path = (
        "/redfish/v1/Managers/dummy-amc/LogServices/Dump/Actions/LogService.CollectDiagnosticData"
    )
    http_server.set_response(
        path,
        CannedResponse(
            status=202,
            body=b'{"TaskState": "Running"}',
            headers={
                "Content-Type": "application/json",
                "Location": "/redfish/v1/TaskService/Tasks/1",
            },
        ),
    )
    conn = make_conn(tunnel_shell)

    resp = conn.post(path, json={"DiagnosticDataType": "Manager"})

    assert isinstance(resp, requests.Response)
    assert resp.status_code == 202
    assert resp.json() == {"TaskState": "Running"}
    assert resp.headers["Location"] == "/redfish/v1/TaskService/Tasks/1"
    assert http_server.requests == [
        RecordedRequest(
            method="POST",
            path=path,
            host=AMC_HOST,
            body=b'{"DiagnosticDataType": "Manager"}',
        )
    ]
    tunnel_shell.run_command.assert_not_called()


def test_tunnel_opens_no_listening_socket(http_server, tunnel_shell, make_conn, monkeypatch):
    """Requests go through a socket pair: nothing calls listen() and there is no local port."""
    listen_calls: list[Any] = []

    def no_listen(self: socket.socket, *args: Any) -> None:
        listen_calls.append(self)
        raise AssertionError("the SSH relay tunnel must not listen on a socket")

    conn = make_conn(tunnel_shell)
    monkeypatch.setattr(socket.socket, "listen", no_listen)

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    assert conn.post("redfish/v1/Systems/1/Actions/Reset", json={}).status_code == 200

    assert listen_calls == []
    assert conn._tunnel is not None
    assert not hasattr(conn._tunnel, "local_port")
    assert [r.method for r in http_server.requests] == ["GET", "POST"]


def test_tunnel_session_uses_relay_adapter_for_http_and_https(tunnel_shell, make_conn):
    conn = make_conn(tunnel_shell)

    session = conn._ensure_session()

    assert isinstance(session.get_adapter("http://192.0.2.10/"), SshRelayAdapter)
    assert isinstance(session.get_adapter("https://192.0.2.10/"), SshRelayAdapter)
    assert session.headers["Accept"] == "application/json"
    assert "Host" not in session.headers
    assert session.verify is False
    assert conn._ensure_session() is session


def test_tunnel_does_not_follow_redirects(http_server, transport, tunnel_shell, make_conn):
    """A redirect, even to an absolute URL, is returned as the response and not followed."""
    http_server.set_response(
        "/redfish/v1/Systems",
        CannedResponse(status=301, body=b"", headers={"Location": f"http://{OTHER_HOST}/x"}),
    )
    conn = make_conn(tunnel_shell)

    resp = conn.get_response("redfish/v1/Systems")

    assert resp.status_code == 301
    assert resp.headers["Location"] == f"http://{OTHER_HOST}/x"
    assert [r.path for r in http_server.requests] == ["/redfish/v1/Systems"]
    assert len(transport.channel_calls) == 1


@pytest.mark.parametrize(
    "url",
    [
        f"http://{OTHER_HOST}/redfish/v1",
        f"http://{AMC_HOST}:8080/redfish/v1",
        f"https://{AMC_HOST}/redfish/v1",
    ],
)
def test_tunnel_refuses_other_host_without_opening_a_channel(
    http_server, transport, tunnel_shell, make_conn, url
):
    """An absolute URL for any other host or port fails before a channel is opened."""
    conn = make_conn(tunnel_shell)

    with pytest.raises(RedfishConnectionError, match="refusing to send a request") as exc_info:
        conn.get_response(url)

    assert f"SSH relay tunnel to {AMC_HOST}:{AMC_PORT}" in str(exc_info.value)
    assert transport.channel_calls == []
    assert transport.sessions == []
    assert http_server.requests == []
    assert tunnel_shell.reconnects == 0


def test_tunnel_requests_absolute_amc_url_directly(http_server, tunnel_shell, make_conn):
    """An absolute AMC URL, such as an @odata.nextLink, is requested as is."""
    conn = make_conn(tunnel_shell)

    resp = conn.get_response(f"{AMC_BASE}/redfish/v1/Chassis?$skip=1")

    assert resp.status_code == 200
    assert [r.path for r in http_server.requests] == ["/redfish/v1/Chassis?$skip=1"]
    assert http_server.requests[0].host == AMC_HOST


def test_tunnel_404_is_returned_and_get_raises(http_server, tunnel_shell, make_conn):
    """A non-2xx status is a response from get_response() and an error from get()."""
    missing = "/redfish/v1/Chassis/missing"
    http_server.set_response(missing, CannedResponse(status=404, body=b"{}"))
    conn = make_conn(tunnel_shell)

    assert conn.get_response(missing).status_code == 404
    with pytest.raises(RedfishConnectionError, match="failed: 404") as exc_info:
        conn.get(RedfishPath(missing.lstrip("/")))

    assert exc_info.value.response is not None
    assert exc_info.value.response.status_code == 404


def test_tunnel_channel_refused_then_recovers(http_server, transport, tunnel_shell, make_conn):
    """A refused channel fails that request with the reason; the next request opens a new one."""
    transport.channel_error = ChannelException(2, "Connect failed")
    conn = make_conn(tunnel_shell)

    with pytest.raises(RedfishConnectionError) as exc_info:
        conn.get_service_root()

    assert str(exc_info.value) == (
        f"Redfish connection failed: {AMC_HOST} "
        f"(SSH port forward to {AMC_HOST}:{AMC_PORT} failed: Connect failed)"
    )
    assert http_server.requests == []
    assert tunnel_shell.reconnects == 0

    transport.channel_error = None
    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    assert len(transport.channel_calls) == 2


@pytest.mark.parametrize(
    ("transport_state", "mode", "wording"),
    [
        ("missing", ChannelMode.DIRECT_TCPIP, "SSH port forward"),
        ("inactive", ChannelMode.DIRECT_TCPIP, "SSH port forward"),
        ("inactive", ChannelMode.EXEC, "SSH relay"),
    ],
)
def test_tunnel_without_active_transport_fails(
    transport, tunnel_shell, make_tunnel, transport_state, mode, wording
):
    """No channel is opened when the shell has no transport or an inactive one."""
    if transport_state == "missing":
        tunnel_shell.transport = None
    else:
        transport.active = False
    tunnel = make_tunnel(tunnel_shell, mode=mode)

    with pytest.raises(SshRelayTunnelError) as exc_info:
        tunnel.open_socket()

    assert str(exc_info.value) == (
        f"{wording} to {AMC_HOST}:{AMC_PORT} failed: SSH transport is not active"
    )
    assert transport.channel_calls == []
    assert transport.sessions == []


@pytest.mark.parametrize(
    ("transport_state", "expected"),
    [("active", True), ("inactive", False), ("missing", False)],
)
def test_tunnel_transport_active(transport_state, expected):
    if transport_state == "missing":
        shell = FakeTunnelShell(None)
    else:
        shell = FakeTunnelShell(FakeTransport(0, active=transport_state == "active"))
    tunnel = SshRelayTunnel(shell, AMC_HOST, AMC_PORT)

    assert tunnel.transport_active() is expected


def test_tunnel_stop_closes_streams_and_threads(http_server, transport, tunnel_shell, make_tunnel):
    """stop() closes open streams, leaves no pump threads and refuses new streams."""
    before = _relay_threads()
    tunnel = make_tunnel(tunnel_shell)
    client = tunnel.open_socket()
    try:
        assert _relay_threads() - before

        tunnel.stop()

        client.settimeout(5)
        assert client.recv(1024) == b""
    finally:
        client.close()

    assert _wait_for(lambda: not (_relay_threads() - before))
    assert tunnel.stopped
    with pytest.raises(SshRelayTunnelError, match="the tunnel is stopped"):
        tunnel.open_socket()
    assert len(transport.channel_calls) == 1


def test_request_after_stop_raises(http_server, transport, tunnel_shell, make_conn):
    """A request after stop() fails, without reconnecting and without a new channel."""
    conn = make_conn(tunnel_shell)
    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    assert conn._tunnel is not None

    conn._tunnel.stop()

    with pytest.raises(RedfishConnectionError, match="the tunnel is stopped"):
        conn.get_service_root()
    assert len(transport.channel_calls) == 1
    assert tunnel_shell.reconnects == 0
    assert len(http_server.requests) == 1


def test_tunnel_reads_transport_per_stream(http_server, make_conn):
    """A transport swapped in by a reconnect is used for the next stream."""
    first = FakeTransport(http_server.port)
    second = FakeTransport(http_server.port)
    shell = FakeTunnelShell(first, reconnect_transport=second)
    conn = make_conn(shell)

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    shell.reconnect_ssh()
    conn._drop_session()
    assert conn.get_response("redfish/v1/Chassis").status_code == 200

    assert [c.dest for c in first.channel_calls] == [(AMC_HOST, AMC_PORT)]
    assert [c.dest for c in second.channel_calls] == [(AMC_HOST, AMC_PORT)]
    assert [r.path for r in http_server.requests] == ["/redfish/v1", "/redfish/v1/Chassis"]


@pytest.mark.parametrize(
    ("exec_relay_cmd", "expected_command"),
    [
        (DEFAULT_EXEC_RELAY_CMD, f"socat - TCP:{AMC_HOST}:{AMC_PORT}"),
        ("nc {host} {port}", f"nc {AMC_HOST} {AMC_PORT}"),
    ],
)
def test_exec_get_reaches_server(
    http_server, transport, tunnel_shell, make_conn, exec_relay_cmd, expected_command
):
    """In exec mode a GET is relayed through the relay command on the BMC, not direct-tcpip."""
    conn = make_conn(tunnel_shell, mode=ChannelMode.EXEC, exec_relay_cmd=exec_relay_cmd)

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}

    assert conn.channel_mode == "exec"
    assert http_server.requests == [
        RecordedRequest(method="GET", path="/redfish/v1", host=AMC_HOST, body=b"")
    ]
    assert transport.channel_calls == []
    assert transport.session_timeouts == [5.0]
    assert [chan.commands for chan in transport.sessions] == [[expected_command]]
    assert [chan.get_name() for chan in transport.sessions] == [EXEC_RELAY_CHANNEL_NAME]
    tunnel_shell.run_command.assert_not_called()


@pytest.mark.parametrize(
    ("exec_relay_cmd", "status", "stderr", "expected_detail"),
    [
        (
            DEFAULT_EXEC_RELAY_CMD,
            127,
            SOCAT_NOT_FOUND,
            f"relay exited with status 127: sh: socat: not found; {NOT_FOUND_HINT}",
        ),
        (
            "nc {host} {port}",
            1,
            NC_REFUSED,
            "relay exited with status 1: "
            "nc: can't connect to remote host (192.0.2.10): Connection refused",
        ),
    ],
)
def test_exec_relay_exit_is_reported(
    http_server, tunnel_shell, make_conn, exec_relay_cmd, status, stderr, expected_detail
):
    """A relay that exits non-zero is appended to the request error, without a reconnect.

    Exit 127 (command not found) adds a hint to set exec_relay_cmd.
    """
    tunnel_shell.transport = FakeTransport(
        http_server.port, relay_exit_status=status, relay_stderr=stderr
    )
    conn = make_conn(tunnel_shell, mode=ChannelMode.EXEC, exec_relay_cmd=exec_relay_cmd)

    with pytest.raises(RedfishConnectionError) as exc_info:
        conn.get_service_root()

    assert str(exc_info.value).endswith(
        f"(SSH relay to {AMC_HOST}:{AMC_PORT} failed: {expected_detail})"
    )
    assert conn._tunnel is not None
    assert conn._tunnel.pop_relay_error() is None
    assert tunnel_shell.reconnects == 0
    assert http_server.requests == []


def test_relay_errors_are_kept_per_thread(http_server, tunnel_shell, make_conn):
    """Each thread's error names only the relay that thread opened."""
    tunnel_shell.transport = PerThreadRelayTransport(
        http_server.port,
        failures={"socat-thread": (127, SOCAT_NOT_FOUND), "nc-thread": (1, NC_REFUSED)},
    )
    conn = make_conn(tunnel_shell, mode=ChannelMode.EXEC)
    conns = {"socat-thread": conn, "nc-thread": conn.copy()}
    barrier = threading.Barrier(2, timeout=5)

    def request(name: str) -> Any:
        barrier.wait()
        return conns[name].get_service_root()

    results = _run_in_threads(list(conns), request)

    socat_error = str(results["socat-thread"][1])
    nc_error = str(results["nc-thread"][1])
    assert "relay exited with status 127: sh: socat: not found" in socat_error
    assert "nc:" not in socat_error
    assert "relay exited with status 1: nc: can't connect" in nc_error
    assert "127" not in nc_error and "socat" not in nc_error
    assert tunnel_shell.reconnects == 0


def test_auto_falls_back_to_exec_once_then_skips_direct_tcpip(
    http_server, transport, tunnel_shell, make_conn
):
    """AUTO falls back to exec when forwarding is prohibited, then goes straight to exec."""
    transport.channel_error = PROHIBITED
    conn = make_conn(tunnel_shell, mode=ChannelMode.AUTO, exec_relay_cmd="nc {host} {port}")

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    assert len(transport.channel_calls) == 1
    assert len(transport.sessions) == 1

    conn._drop_session()
    assert conn.get_response("redfish/v1/Chassis").status_code == 200

    assert len(transport.channel_calls) == 1
    assert [chan.commands for chan in transport.sessions] == [
        [f"nc {AMC_HOST} {AMC_PORT}"],
        [f"nc {AMC_HOST} {AMC_PORT}"],
    ]
    assert [r.path for r in http_server.requests] == ["/redfish/v1", "/redfish/v1/Chassis"]
    assert conn._tunnel is not None
    assert conn._tunnel.mode is ChannelMode.AUTO


def test_auto_uses_direct_tcpip_when_allowed(http_server, transport, tunnel_shell, make_tunnel):
    """AUTO keeps using direct-tcpip while the BMC allows it."""
    tunnel = make_tunnel(tunnel_shell, mode=ChannelMode.AUTO)

    for _ in range(2):
        tunnel.open_socket().close()

    assert len(transport.channel_calls) == 2
    assert transport.sessions == []


def test_direct_tcpip_prohibited_hints_at_exec(http_server, transport, tunnel_shell, make_conn):
    """A prohibited port forward fails without a reconnect and tells the user what to set."""
    transport.channel_error = PROHIBITED
    conn = make_conn(tunnel_shell)

    with pytest.raises(RedfishConnectionError) as exc_info:
        conn.get_service_root()

    assert str(exc_info.value) == (
        f"Redfish connection failed: {AMC_HOST} "
        f"(SSH port forward to {AMC_HOST}:{AMC_PORT} failed: Administratively prohibited; "
        f"{PROHIBITED_HINT})"
    )
    assert tunnel_shell.reconnects == 0
    assert tunnel_shell._proxy_ssh_down is False
    assert transport.sessions == []
    assert http_server.requests == []


@pytest.mark.parametrize("mode", ["netcat", "curl"])
def test_tunnel_unknown_mode_rejected(tunnel_shell, mode):
    """curl is a connection channel_mode with no tunnel, so the tunnel rejects it too."""
    with pytest.raises(ValueError, match="is not a valid ChannelMode"):
        SshRelayTunnel(tunnel_shell, AMC_HOST, AMC_PORT, mode=mode)


@pytest.mark.parametrize(
    "exec_relay_cmd", ["nc 192.0.2.10 80", "nc {host}", "nc {host} {port} {extra}"]
)
def test_tunnel_bad_exec_relay_cmd_rejected(tunnel_shell, exec_relay_cmd):
    with pytest.raises(ValueError, match="exec_relay_cmd"):
        SshRelayTunnel(tunnel_shell, AMC_HOST, AMC_PORT, exec_relay_cmd=exec_relay_cmd)


def test_tunnel_reconnects_and_retries_get_once(http_server, make_conn):
    """A GET on a dead transport reopens the session once and is retried on the new one."""
    dead = FakeTransport(http_server.port, active=False)
    live = FakeTransport(http_server.port)
    shell = FakeTunnelShell(dead, reconnect_transport=live)
    conn = make_conn(shell)

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}

    assert shell.reconnects == 1
    assert shell._proxy_ssh_down is False
    assert dead.channel_calls == []
    assert len(live.channel_calls) == 1
    assert [r.path for r in http_server.requests] == ["/redfish/v1"]


def test_tunnel_post_is_not_retried_after_reconnect(http_server, make_conn):
    """A POST on a dead transport reopens the session for later calls but is not sent again."""
    dead = FakeTransport(http_server.port, active=False)
    live = FakeTransport(http_server.port)
    shell = FakeTunnelShell(dead, reconnect_transport=live)
    conn = make_conn(shell)

    with pytest.raises(RedfishConnectionError) as exc_info:
        conn.post("redfish/v1/Managers/1/Actions/Manager.Reset", json={"ResetType": "On"})

    message = str(exc_info.value)
    assert "SSH transport is not active" in message
    assert "the SSH session was reconnected, but the POST was not retried" in message
    assert shell.reconnects == 1
    assert shell._proxy_ssh_down is False
    assert live.channel_calls == []
    assert http_server.requests == []

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    assert shell.reconnects == 1
    assert [r.method for r in http_server.requests] == ["GET"]


def test_tunnel_concurrent_reconnect_happens_once(http_server, make_conn, monkeypatch, caplog):
    """Two requests failing on the same dead session lead to one reconnect, and both succeed."""
    dead = FakeTransport(http_server.port, active=False)
    live = FakeTransport(http_server.port)
    shell = FakeTunnelShell(dead, reconnect_transport=live)
    conn = make_conn(shell)
    tunnel = conn._tunnel
    assert tunnel is not None
    open_socket = tunnel.open_socket
    reconnect_ssh = shell.reconnect_ssh
    failed: list[str] = []
    failed_lock = threading.Lock()
    both_failed = threading.Event()

    def counting_open_socket() -> socket.socket:
        try:
            return open_socket()
        except SshRelayTunnelError:
            with failed_lock:
                failed.append(threading.current_thread().name)
                if len(failed) == 2:
                    both_failed.set()
            raise

    def reconnect_after_both_failed() -> None:
        # Reconnect only once both requests have failed on the dead session, so the second
        # thread has to wait for the first one's reconnect instead of running after it.
        assert both_failed.wait(timeout=5)
        reconnect_ssh()

    monkeypatch.setattr(tunnel, "open_socket", counting_open_socket)
    monkeypatch.setattr(shell, "reconnect_ssh", reconnect_after_both_failed)
    conns = {"first": conn, "second": conn.copy()}

    with caplog.at_level(logging.DEBUG, logger="nodescraper"):
        results = _run_in_threads(list(conns), lambda name: conns[name].get_service_root())

    assert results == {
        "first": ({"RedfishVersion": "1.15.0"}, None),
        "second": ({"RedfishVersion": "1.15.0"}, None),
    }
    assert shell.reconnects == 1
    assert shell._proxy_ssh_down is False
    assert len(live.channel_calls) == 2
    assert sorted(failed) == ["first", "second"]
    messages = [record.getMessage() for record in caplog.records]
    assert sum("already reopened by another request" in m for m in messages) == 1


def test_tunnel_marks_session_down_when_still_dead(http_server, make_conn):
    """A transport still dead after the reconnect marks the session down for later calls."""
    shell = FakeTunnelShell(FakeTransport(http_server.port, active=False))
    conn = make_conn(shell)

    with pytest.raises(RedfishConnectionError) as exc_info:
        conn.get_service_root()

    assert str(exc_info.value) == (
        f"Redfish connection failed: {AMC_HOST} "
        f"(SSH port forward to {AMC_HOST}:{AMC_PORT} failed: SSH transport is not active)"
    )
    assert shell._proxy_ssh_down is True
    with pytest.raises(RedfishConnectionError, match="SSH session not active"):
        conn.get_service_root()
    assert shell.reconnects == 1
    assert http_server.requests == []


def test_tunnel_reports_reconnect_failure(http_server, make_conn):
    shell = FakeTunnelShell(
        FakeTransport(http_server.port, active=False),
        reconnect_error=SSHConnectionError("SSH Request timeout"),
    )
    conn = make_conn(shell)

    with pytest.raises(RedfishConnectionError, match="SSH proxy reconnect failed"):
        conn.get_service_root()

    assert shell.reconnects == 1
    assert shell._proxy_ssh_down is True


def test_tunnel_copy_shares_tunnel(http_server, tunnel_shell, make_conn):
    """copy() shares the tunnel; closing the copy leaves the tunnel usable."""
    conn = make_conn(tunnel_shell)

    clone = conn.copy()

    assert clone._tunnel is conn._tunnel
    assert clone._shell is tunnel_shell
    assert clone.channel_mode == "direct-tcpip"
    assert clone.base_url == conn.base_url
    assert clone.get_service_root() == {"RedfishVersion": "1.15.0"}
    assert clone._session is not None
    assert clone._session is not conn._session

    clone.close()

    assert clone._session is None
    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}


def test_ssh_proxy_without_tunnel_fails_requests_not_construction(tunnel_shell):
    """A tunnel mode built without a tunnel constructs, then fails each request."""
    conn = SshProxyRedfishConnection(tunnel_shell, AMC_BASE)

    with pytest.raises(RedfishConnectionError, match="SSH relay tunnel is not configured"):
        conn.get_service_root()
    with pytest.raises(RedfishConnectionError, match="SSH relay tunnel is not configured"):
        conn.post("redfish/v1/Systems", json={})
    assert tunnel_shell.reconnects == 0
    tunnel_shell.run_command.assert_not_called()


def test_ssh_proxy_rejects_bad_channel_mode_combinations(tunnel_shell, make_tunnel):
    with pytest.raises(ValueError, match="takes no tunnel"):
        SshProxyRedfishConnection(
            tunnel_shell, AMC_BASE, tunnel=make_tunnel(tunnel_shell), channel_mode="curl"
        )
    with pytest.raises(ValueError, match="Unknown SSH proxy channel_mode 'netcat'"):
        SshProxyRedfishConnection(tunnel_shell, AMC_BASE, channel_mode="netcat")


@pytest.mark.parametrize(
    ("channel_mode", "expected"),
    [
        ("direct-tcpip", "direct-tcpip"),
        ("exec", "exec"),
        ("auto", "auto"),
        (ChannelMode.AUTO, "auto"),
    ],
)
def test_ssh_proxy_accepts_tunnel_channel_modes(tunnel_shell, make_tunnel, channel_mode, expected):
    conn = SshProxyRedfishConnection(
        tunnel_shell, AMC_BASE, tunnel=make_tunnel(tunnel_shell), channel_mode=channel_mode
    )
    assert conn.channel_mode == expected
    assert conn.copy().channel_mode == expected


def test_ssh_proxy_curl_mode_runs_curl_without_tunnel():
    """channel_mode curl sends GET and POST as curl on the BMC through the same _send seam."""
    shell = FakeRemoteShell(body=b'{"RedfishVersion": "1.15.0"}')
    conn = SshProxyRedfishConnection(shell, AMC_BASE, api_root="redfish/v1", channel_mode="curl")

    assert conn.get_service_root() == {"RedfishVersion": "1.15.0"}
    resp = conn.post("redfish/v1/Systems/1/Actions/Reset", json={"ResetType": "On"})

    assert resp.status_code == 200
    assert conn._tunnel is None
    assert conn.channel_mode == "curl"
    get_cmd, post_cmd = shell.commands
    assert get_cmd.startswith("curl ") and get_cmd.endswith(f" {AMC_BASE}/redfish/v1")
    assert "-X POST" not in get_cmd
    assert post_cmd.endswith(
        "-X POST -H 'Content-Type: application/json' -d '{\"ResetType\": \"On\"}' "
        f"{AMC_BASE}/redfish/v1/Systems/1/Actions/Reset"
    )
    assert shell.client.get_transport.call_count == 0
    assert conn.copy().channel_mode == "curl"


def test_ssh_proxy_params_channel_mode_values_match_bmc_relay():
    """The params values are the bmc_relay ChannelMode values plus curl."""
    assert set(get_args(ProxyChannelMode)) == {mode.value for mode in ChannelMode} | {"curl"}


def test_connection_channel_modes_come_from_params_literal():
    assert CONNECTION_CHANNEL_MODES == get_args(ProxyChannelMode)


def test_ssh_proxy_params_channel_mode_default_and_values():
    ssh = {"hostname": "bmc.example.test", "username": "testuser", "key_filename": "/tmp/k"}
    params = RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh)
    assert params.channel_mode == "direct-tcpip"
    assert params.exec_relay_cmd == DEFAULT_EXEC_RELAY_CMD
    for value in ("direct-tcpip", "exec", "auto", "curl"):
        params = RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh, channel_mode=value)
        assert params.channel_mode == value
    for bad in ("netcat", "port_forward"):
        with pytest.raises(ValidationError):
            RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh, channel_mode=bad)


@pytest.mark.parametrize("exec_relay_cmd", ["nc 192.0.2.10 80", "nc {host}", "socat - TCP:{port}"])
def test_ssh_proxy_params_exec_relay_cmd_requires_placeholders(exec_relay_cmd):
    ssh = {"hostname": "bmc.example.test", "username": "testuser", "key_filename": "/tmp/k"}
    with pytest.raises(ValidationError, match=r"\{host\} and \{port\}"):
        RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh, exec_relay_cmd=exec_relay_cmd)


@pytest.mark.parametrize(
    ("exec_relay_cmd", "message"),
    [
        ("nc {host}", r"must contain both \{host\} and \{port\} placeholders"),
        ("nc {host} {port} {extra}", r"may only use the \{host\} and \{port\} placeholders"),
    ],
)
def test_exec_relay_cmd_validator_is_shared_by_both_params(exec_relay_cmd, message):
    """bmc_relay.validate_exec_relay_cmd checks the AMC and SSH-proxy params the same way."""
    ssh = {"hostname": "bmc.example.com", "username": "testuser", "key_filename": "/tmp/k"}
    with pytest.raises(ValueError, match=message):
        validate_exec_relay_cmd(exec_relay_cmd)
    with pytest.raises(ValidationError, match=message):
        RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh, exec_relay_cmd=exec_relay_cmd)
    with pytest.raises(ValidationError, match=message):
        AmcInBandConnectionParams(
            bmc_ssh=SSHConnectionParams(**ssh),
            amc_username="root",
            amc_password="dummy",
            exec_relay_cmd=exec_relay_cmd,
        )
    good = "nc {host} {port}"
    assert validate_exec_relay_cmd(good) == good
    assert RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh, exec_relay_cmd=good)
    assert AmcInBandConnectionParams(
        bmc_ssh=SSHConnectionParams(**ssh),
        amc_username="root",
        amc_password="dummy",
        exec_relay_cmd=good,
    )


def test_ssh_proxy_params_channel_mode_per_target():
    ssh = {"hostname": "bmc.example.test", "username": "testuser", "key_filename": "/tmp/k"}
    params = RedfishSshProxyConnectionParams.model_validate(
        {
            "targets": [
                {"target_key": "fwd", "host": "192.0.2.10", "ssh": ssh},
                {
                    "target_key": "relay",
                    "host": "192.0.2.11",
                    "ssh": ssh,
                    "channel_mode": "exec",
                    "exec_relay_cmd": "nc {host} {port}",
                },
                {"target_key": "legacy", "host": "192.0.2.12", "ssh": ssh, "channel_mode": "curl"},
            ]
        }
    )
    assert params.targets is not None
    assert {t.target_key: (t.channel_mode, t.exec_relay_cmd) for t in params.targets} == {
        "fwd": ("direct-tcpip", DEFAULT_EXEC_RELAY_CMD),
        "relay": ("exec", "nc {host} {port}"),
        "legacy": ("curl", DEFAULT_EXEC_RELAY_CMD),
    }


def test_ssh_proxy_params_allow_unknown_host_keys_default_and_true():
    ssh = {"hostname": "bmc.example.test", "username": "testuser", "key_filename": "/tmp/k"}
    params = RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh)
    assert params.allow_unknown_host_keys is False
    params = RedfishSshProxyConnectionParams(host=AMC_HOST, ssh=ssh, allow_unknown_host_keys=True)
    assert params.allow_unknown_host_keys is True


def test_ssh_proxy_params_allow_unknown_host_keys_per_target():
    ssh = {"hostname": "bmc.example.test", "username": "testuser", "key_filename": "/tmp/k"}
    params = RedfishSshProxyConnectionParams.model_validate(
        {
            "targets": [
                {"target_key": "strict", "host": "192.0.2.10", "ssh": ssh},
                {
                    "target_key": "lenient",
                    "host": "192.0.2.11",
                    "ssh": ssh,
                    "allow_unknown_host_keys": True,
                },
            ]
        }
    )
    assert params.targets is not None
    assert {t.target_key: t.allow_unknown_host_keys for t in params.targets} == {
        "strict": False,
        "lenient": True,
    }


@pytest.mark.parametrize(
    ("allow_unknown", "shell_type", "policy_type"),
    [(False, RemoteShell, RejectPolicy), (True, WarningPolicyRemoteShell, WarningPolicy)],
)
def test_ssh_proxy_open_proxy_host_key_policy(system_info, allow_unknown, shell_type, policy_type):
    """The BMC shell rejects unknown host keys unless the target sets allow_unknown_host_keys."""
    params = RedfishSshProxyConnectionParams(
        host="192.0.2.10",
        channel_mode="curl",
        allow_unknown_host_keys=allow_unknown,
        ssh=SSHConnectionParams(
            hostname="bmc.example.test", username="testuser", key_filename="/tmp/dummy_id"
        ),
    )
    mgr = RedfishSshProxyConnectionManager(system_info=system_info, connection_args=params)
    with (
        patch.object(RemoteShell, "connect_ssh") as connect_ssh,
        patch.object(SshProxyRedfishConnection, "get_service_root", return_value={}),
    ):
        conn = mgr._open_proxy(params)
    connect_ssh.assert_called_once_with()
    shell = conn._shell
    assert type(shell) is shell_type
    assert type(shell.client._policy) is policy_type
    mgr._close_proxy(conn)


def test_warning_policy_shell_is_shared_by_amc_and_proxy():
    """The AMC shell and the proxy's lenient BMC shell are the same WarningPolicy shell."""
    assert issubclass(AmcRemoteShell, WarningPolicyRemoteShell)
    assert AmcRemoteShell.host_key_policy is WarningPolicy
    assert WarningPolicyRemoteShell.host_key_policy is WarningPolicy
    assert RemoteShell.host_key_policy is RejectPolicy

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
from __future__ import annotations

import json as json_lib
import logging
import secrets
import shlex
import threading
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Callable, Optional, TypeVar, Union, get_args
from urllib.parse import urljoin, urlparse

import requests
from requests.structures import CaseInsensitiveDict

from nodescraper.connection.inband.inband import CommandArtifact
from nodescraper.connection.inband.inbandremote import RemoteShell, SSHConnectionError
from nodescraper.connection.oob_ssh.bmc_relay import ChannelMode

from .redfish_connection import (
    RedfishConnection,
    RedfishConnectionError,
    RedfishHttpResponse,
)
from .redfish_path import RedfishPath
from .ssh_proxy_params import ProxyChannelMode
from .ssh_relay_tunnel import SshRelayAdapter, SshRelayTunnel, SshRelayTunnelError

MODE_CURL = "curl"
CONNECTION_CHANNEL_MODES: tuple[str, ...] = get_args(ProxyChannelMode)

_R = TypeVar("_R")
# Attribute on a RemoteShell holding the reconnect state shared by every connection copy.
_RECONNECT_STATE_ATTR = "_ssh_proxy_reconnect_state"
_RECONNECT_STATE_GUARD = threading.Lock()


@dataclass
class _ReconnectState:
    """Reconnect lock and counter for one BMC SSH session, shared by connection copies."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    generation: int = 0


def _reconnect_state(shell: RemoteShell) -> _ReconnectState:
    """Return the reconnect state stored on a shell, creating it on first use.

    Args:
        shell: BMC RemoteShell shared by the connection and its copies.

    Returns:
        The shell's _ReconnectState.
    """
    with _RECONNECT_STATE_GUARD:
        state = getattr(shell, _RECONNECT_STATE_ATTR, None)
        if not isinstance(state, _ReconnectState):
            state = _ReconnectState()
            setattr(shell, _RECONNECT_STATE_ATTR, state)
        return state


def _tunnel_error(exc: BaseException) -> Optional[SshRelayTunnelError]:
    """Find the SshRelayTunnelError behind a requests or urllib3 error.

    Args:
        exc: Exception raised by requests.

    Returns:
        The tunnel error in the cause chain, or None.
    """
    current: Optional[BaseException] = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        if isinstance(current, SshRelayTunnelError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def parse_curl_headers(header_text: str) -> CaseInsensitiveDict:
    """Parse curl -D header blocks into a case-insensitive map (last hop wins).

    Args:
        header_text: Raw HTTP header dump from curl -D.

    Returns:
        CaseInsensitiveDict of header name to value.
    """
    headers: CaseInsensitiveDict = CaseInsensitiveDict()
    for block in header_text.replace("\r\n", "\n").split("\n\n"):
        for line in block.split("\n"):
            if not line or line.lower().startswith("http/"):
                continue
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            headers[name.strip()] = value.strip()
    return headers


_DEAD_SESSION_MARKERS = (
    "server connection dropped",
    "ssh session not active",
    "session not active",
    "timeout opening channel",
    "socket is closed",
    "connection reset",
    "connection lost",
    "channel closed",
    "transport is closed",
    "eof",
    "not connected",
    "ssh channel failed",
)


def _is_dead_session(detail: str) -> bool:
    """Return whether an SSH error means the BMC session is gone.

    Args:
        detail: Error text from the SSH client.

    Returns:
        True when the session should be opened again.
    """
    text = detail.lower()
    return any(marker in text for marker in _DEAD_SESSION_MARKERS)


def split_curl_stdout(raw: str, marker: str) -> tuple[int, str, bytes]:
    """Split curl stdout into an HTTP status, headers, and body.

    Args:
        raw: Combined curl stdout.
        marker: Trailer token written by curl -w.

    Returns:
        Status code, header text, and body bytes.
    """
    payload, found, tail = raw.rpartition(marker)
    if not found:
        raise RedfishConnectionError("curl stdout is missing the status trailer")
    if payload.endswith("\n"):
        payload = payload[:-1]
    try:
        status_code = int(tail.strip())
    except (TypeError, ValueError) as exc:
        raise RedfishConnectionError(f"curl status is not numeric: {tail.strip()}") from exc
    header_text, body_text = _split_header_and_body(payload)
    return status_code, header_text, body_text.encode("utf-8")


def _split_header_and_body(payload: str) -> tuple[str, str]:
    """Split a curl -D - payload into header text and body text.

    Args:
        payload: Headers and body with the status trailer removed.

    Returns:
        Header text and body text. Header text is empty when no header block is present.
    """
    for separator in ("\r\n\r\n", "\n\n"):
        index = payload.find(separator)
        if index != -1:
            return payload[:index], payload[index + len(separator) :]
    return "", payload


def _url_path(url: str) -> str:
    """Return the URL path for log messages (no host).

    Args:
        url: Absolute URL.

    Returns:
        Path component or the original string.
    """
    return urlparse(url).path or url


class CurlResponse:
    """Minimal requests.Response stand-in for curl over SSH."""

    def __init__(
        self,
        status_code: int,
        content: bytes,
        headers: Optional[CaseInsensitiveDict] = None,
    ):
        self.status_code = status_code
        self.content = content
        self.headers = headers or CaseInsensitiveDict()

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400

    @property
    def reason(self) -> str:
        try:
            return HTTPStatus(self.status_code).phrase
        except ValueError:
            return ""

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        """Parse the body as JSON.

        Returns:
            Parsed object, or empty dict when the body is empty.
        """
        if not self.content or not self.text.strip():
            return {}
        return json_lib.loads(self.text)


class SshProxyRedfishConnection(RedfishConnection):
    """Redfish client that reaches an AMC URL visible only from a BMC, over SSH to that BMC.

    The method is chosen by ``channel_mode``:

    - "direct-tcpip", "exec" and "auto": requests sends real HTTP to the AMC URL. An
      SshRelayAdapter mounted on the session takes each connection's socket from an
      SshRelayTunnel, which opens an SSH channel with the same bmc_relay.ChannelMode.
      direct-tcpip needs the BMC sshd to allow TCP forwarding; exec runs a relay command such
      as socat or nc on the BMC; auto tries direct-tcpip and falls back to exec. Nothing
      listens on a local port, and a request for any other host fails.
    - "curl": the legacy method. curl runs on the BMC for each request, and its output is
      parsed back into a response. curl must be installed there. No tunnel is used.

    Redirects are not followed in either method.
    """

    def __init__(
        self,
        shell: RemoteShell,
        base_url: str,
        timeout: float = 60.0,
        api_root: Optional[str] = None,
        tunnel: Optional[SshRelayTunnel] = None,
        channel_mode: str = ChannelMode.DIRECT_TCPIP.value,
    ):
        """Create the connection. No request is sent until the first GET or POST.

        Args:
            shell: Connected RemoteShell to the BMC.
            base_url: AMC Redfish URL as seen from the BMC, for example http://192.0.2.10:80.
            timeout: Seconds to wait for each request.
            api_root: Redfish API path, for example redfish/v1.
            tunnel: SshRelayTunnel to the AMC for the "direct-tcpip", "exec" and "auto" modes.
                It is owned by the caller and shared by copy(). When it is None in those modes,
                requests fail with "SSH relay tunnel is not configured".
            channel_mode: "direct-tcpip", "exec", "auto" or "curl".

        Raises:
            ValueError: If channel_mode is unknown, or a tunnel is given with "curl".
        """
        channel_mode = str(getattr(channel_mode, "value", channel_mode))
        if channel_mode not in CONNECTION_CHANNEL_MODES:
            raise ValueError(
                f"Unknown SSH proxy channel_mode {channel_mode!r}; expected one of "
                f"{', '.join(CONNECTION_CHANNEL_MODES)}"
            )
        if channel_mode == MODE_CURL and tunnel is not None:
            raise ValueError("channel_mode 'curl' runs curl on the BMC and takes no tunnel")
        super().__init__(
            base_url=base_url,
            username="",
            password=None,
            timeout=timeout,
            use_session_auth=False,
            verify_ssl=False,
            api_root=api_root,
        )
        self._shell = shell
        self._tunnel = tunnel
        self._channel_mode = channel_mode

    @property
    def channel_mode(self) -> str:
        """Method used to carry requests across the BMC.

        Returns:
            "direct-tcpip", "exec", "auto" or "curl".
        """
        return self._channel_mode

    def _cmd_timeout(self) -> int:
        return max(int(self.timeout) + 15, 30)

    def _with_reconnect(
        self,
        method: str,
        url: str,
        request_fn: Callable[[], _R],
        is_dead: Callable[[RedfishConnectionError], bool],
    ) -> _R:
        """Send a request, and open the SSH session again once if it has dropped.

        A GET is retried once after the reconnect. Other methods are not retried, since the
        request may already have run on the AMC; the session is still reopened so that later
        requests work. A session still dead after the retry is marked down, and later requests
        fail fast.

        Args:
            method: HTTP method.
            url: Absolute URL, used in log messages.
            request_fn: Sends the request once.
            is_dead: Returns True when a failure means the SSH session is gone.

        Returns:
            The result of request_fn.

        Raises:
            RedfishConnectionError: When the request fails, the reconnect fails, the session is
                down, or a non-GET request failed on a dropped session.
        """
        if self._shell._proxy_ssh_down:
            raise RedfishConnectionError("SSH session not active")
        state = _reconnect_state(self._shell)
        generation = state.generation
        try:
            return request_fn()
        except RedfishConnectionError as exc:
            # A session reopened by another request while this one ran means this one failed
            # on the old session, even though the transport looks healthy now.
            if not is_dead(exc) and state.generation == generation:
                raise
            first_error = exc
        self._reconnect(state, generation, method, url)
        self._drop_session()
        if method != "GET":
            raise RedfishConnectionError(
                f"{first_error}; the SSH session was reconnected, but the {method} was not "
                "retried because it may already have run",
                response=first_error.response,
            ) from first_error
        try:
            return request_fn()
        except RedfishConnectionError as retry_exc:
            if is_dead(retry_exc):
                self._shell._proxy_ssh_down = True
            raise

    def _reconnect(self, state: _ReconnectState, generation: int, method: str, url: str) -> None:
        """Open the BMC SSH session again, unless another request already has.

        Reconnects are serialized on the shell's reconnect lock. A thread that waited for the
        lock skips reconnect_ssh() when the session was reopened after its request started,
        or when the tunnel's transport is active again.

        Args:
            state: Reconnect state of the shell.
            generation: state.generation read before the failed request was sent.
            method: HTTP method, used in the log message.
            url: Absolute URL, used in the log message.

        Raises:
            RedfishConnectionError: When the session is down or reconnect_ssh() fails.
        """
        log = logging.getLogger("nodescraper")
        with state.lock:
            if self._shell._proxy_ssh_down:
                raise RedfishConnectionError("SSH session not active")
            if state.generation != generation or (
                self._tunnel is not None and self._tunnel.transport_active()
            ):
                log.debug(
                    "SSH proxy session was already reopened by another request; not "
                    "reconnecting for %s %s",
                    method,
                    _url_path(url),
                )
                return
            log.info(
                "SSH proxy session dropped; reconnecting%s %s %s",
                " and retrying" if method == "GET" else " without retrying",
                method,
                _url_path(url),
            )
            try:
                self._shell.reconnect_ssh()
            except (SSHConnectionError, OSError) as reconnect_exc:
                self._shell._proxy_ssh_down = True
                raise RedfishConnectionError(
                    f"SSH proxy reconnect failed: {reconnect_exc}"
                ) from reconnect_exc
            state.generation += 1

    def _curl(self, method: str, url: str, json: Optional[dict[str, Any]] = None) -> CurlResponse:
        """Run curl over SSH, and open the session again once if it has dropped.

        Args:
            method: HTTP method.
            url: Absolute URL to request.
            json: JSON body, or None for no body.

        Returns:
            CurlResponse with status, headers, and body.
        """
        extra_flags = self._curl_flags(method, json)
        return self._with_reconnect(
            method,
            url,
            lambda: self._curl_once(url, extra_flags),
            lambda exc: _is_dead_session(str(exc)),
        )

    def _curl_once(self, url: str, extra_flags: str = "") -> CurlResponse:
        """Run one curl on the BMC and read the response from that command.

        curl runs without -L, so a redirect is returned as the response.

        Args:
            url: Absolute URL to request.
            extra_flags: Extra curl arguments, including a trailing space when set.

        Returns:
            CurlResponse with status, headers, and body.
        """
        marker = f"NODESCRAPER{secrets.token_hex(16)}"
        max_time = max(int(self.timeout), 1)
        trailer = f"\n{marker}%{{http_code}}\n"
        cmd = (
            f"curl -sS --max-time {max_time} -D - -o - "
            f"-w {shlex.quote(trailer)} {extra_flags}{shlex.quote(url)}"
        )
        result: CommandArtifact = self._shell.run_command(
            cmd, timeout=self._cmd_timeout(), strip=False
        )
        if _is_dead_session(result.stderr or ""):
            raise RedfishConnectionError((result.stderr or "").strip() or "SSH session not active")
        raw = result.stdout or ""
        detail = (result.stderr or result.stdout or "").strip()
        if marker not in raw:
            raise RedfishConnectionError(f"curl to {_url_path(url)} failed: {detail}")
        try:
            status_code, header_text, body = split_curl_stdout(raw, marker)
        except RedfishConnectionError as exc:
            raise RedfishConnectionError(f"curl to {_url_path(url)} failed: {exc}") from exc
        if result.exit_code != 0 and status_code == 0:
            raise RedfishConnectionError(f"curl to {_url_path(url)} failed: {detail}")
        return CurlResponse(
            status_code=status_code,
            content=body,
            headers=parse_curl_headers(header_text),
        )

    @staticmethod
    def _curl_flags(method: str, json: Optional[dict[str, Any]]) -> str:
        """Build the curl arguments that select the method and send a JSON body.

        Args:
            method: HTTP method.
            json: JSON body, or None for no body.

        Returns:
            Extra curl arguments with a trailing space, or "" for a GET without a body.
        """
        flags = ""
        if method != "GET":
            flags += f"-X {shlex.quote(method)} "
        if json is not None:
            flags += (
                f"-H {shlex.quote('Content-Type: application/json')} "
                f"-d {shlex.quote(json_lib.dumps(json))} "
            )
        return flags

    def _ensure_session(self) -> requests.Session:
        """Return the HTTP session, with the SSH relay adapter mounted on a new session.

        The base class sets the session up. It does no login, because the SSH proxy has no
        Redfish credentials.

        Returns:
            The requests session, created on first use.
        """
        is_new = self._session is None
        session = super()._ensure_session()
        if is_new and self._tunnel is not None:
            adapter = SshRelayAdapter(self._tunnel)
            session.mount("http://", adapter)
            session.mount("https://", adapter)
        return session

    def _transport_error_message(self, exc: Exception) -> str:
        """Describe a request failure, adding why the tunnel could not open a stream.

        Args:
            exc: Exception raised by requests.

        Returns:
            The base message, followed by the tunnel error in parentheses when there is one.
        """
        message = super()._transport_error_message(exc)
        tunnel_exc = _tunnel_error(exc)
        if tunnel_exc is None:
            return message
        return f"{message} ({tunnel_exc})"

    def _require_tunnel(self) -> SshRelayTunnel:
        """Return the tunnel, or fail the request when there is none.

        Returns:
            The SshRelayTunnel passed to the constructor.

        Raises:
            RedfishConnectionError: When no tunnel was given.
        """
        if self._tunnel is None:
            raise RedfishConnectionError("SSH relay tunnel is not configured")
        return self._tunnel

    def _send(
        self, method: str, url: str, json: Optional[dict[str, Any]] = None
    ) -> RedfishHttpResponse:
        """Send one Redfish request through the configured channel_mode.

        With "curl" the request runs as curl on the BMC. In the tunnel modes it is sent with
        requests through the SshRelayAdapter. Either way, a failure on a dead SSH session opens
        the session again once (see _with_reconnect).

        Args:
            method: HTTP method.
            url: Redfish path or absolute AMC URL.
            json: JSON body, or None for no body.

        Returns:
            The HTTP response. A non-2xx status, including a redirect, is returned, not raised.

        Raises:
            RedfishConnectionError: When the request cannot be sent or the session is down.
        """
        target = self._abs_url(url)
        if self._channel_mode == MODE_CURL:
            return self._curl(method, target, json)
        tunnel = self._require_tunnel()
        return self._with_reconnect(
            method,
            target,
            lambda: self._send_once(method, target, json),
            lambda _exc: not tunnel.transport_active(),
        )

    def _send_once(
        self, method: str, url: str, json: Optional[dict[str, Any]] = None
    ) -> requests.Response:
        """Send one request through the tunnel, without retrying or following redirects.

        Args:
            method: HTTP method.
            url: Absolute AMC URL.
            json: JSON body, or None for no body.

        Returns:
            The HTTP response.

        Raises:
            RedfishConnectionError: When the request fails. A relay failure recorded for this
                thread during the request is appended.
        """
        tunnel = self._require_tunnel()
        stale = tunnel.pop_relay_error()
        if stale:
            logging.getLogger("nodescraper").debug(
                "SSH proxy: dropped a relay failure left by an earlier connection: %s", stale
            )
        session = self._ensure_session()
        try:
            return self._execute_request(
                lambda: session.request(
                    method, url, json=json, timeout=self.timeout, allow_redirects=False
                )
            )
        except RedfishConnectionError as exc:
            detail = tunnel.pop_relay_error()
            if not detail:
                raise
            raise RedfishConnectionError(f"{exc} ({detail})") from exc

    def get_response(self, path: Union[str, "RedfishPath"]) -> RedfishHttpResponse:
        """GET a Redfish path through the SSH tunnel.

        Args:
            path: Redfish URI, absolute AMC URL, or RedfishPath.

        Returns:
            requests.Response in the tunnel modes, CurlResponse with channel_mode "curl".
        """
        return self._send("GET", self._abs_url(str(path)))

    def post(
        self, path: Union[str, "RedfishPath"], json: Optional[dict[str, Any]] = None
    ) -> RedfishHttpResponse:
        """POST JSON to a Redfish path through the SSH tunnel.

        Args:
            path: Redfish URI, absolute AMC URL, or RedfishPath.
            json: JSON body.

        Returns:
            requests.Response in the tunnel modes, CurlResponse with channel_mode "curl".
        """
        return self._send("POST", self._abs_url(str(path)), json=json or {})

    def get(self, path: RedfishPath) -> dict[str, Any]:
        """GET a Redfish path and return the JSON body.

        Args:
            path: Redfish path object.

        Returns:
            Parsed JSON object.

        Raises:
            RedfishConnectionError: When the GET fails or the body is not JSON.
        """
        path_str = str(path)
        resp = self.get_response(path_str)
        if not resp.ok:
            raise RedfishConnectionError(
                f"GET {path_str} failed: {resp.status_code} {resp.reason}",
                response=resp,
            )
        try:
            data = resp.json()
        except (ValueError, json_lib.JSONDecodeError) as exc:
            raise RedfishConnectionError(
                f"GET {path_str} returned invalid JSON: {exc}",
                response=resp,
            ) from exc
        if not isinstance(data, dict):
            raise RedfishConnectionError(
                f"GET {path_str} did not return a JSON object",
                response=resp,
            )
        return data

    def copy(self) -> "SshProxyRedfishConnection":
        """Return a connection with its own HTTP session that shares the SSH tunnel.

        Returns:
            SshProxyRedfishConnection using the same RemoteShell, tunnel and channel_mode.
        """
        return SshProxyRedfishConnection(
            shell=self._shell,
            base_url=self.base_url,
            timeout=self.timeout,
            api_root=self.api_root,
            tunnel=self._tunnel,
            channel_mode=self._channel_mode,
        )

    def close(self) -> None:
        """Drop the HTTP session. The SSH session and tunnel belong to the manager.

        Returns:
            None.
        """
        self._drop_session()

    def download_binary(self, path: str, timeout: int = 3600) -> Optional[bytes]:
        """Download a binary resource via curl-to-file + SFTP on the BMC.

        Avoids the text-channel corruption that happens when binary curl output
        passes through the SSH shell's stdout.

        Args:
            path: Redfish URI or absolute URL.
            timeout: Max seconds for curl and the SSH command. Defaults to 3600
                (1 hour) to handle large diagnostic bundles like AllLogs.

        Returns:
            Raw bytes of the downloaded resource, or None on failure.
        """
        url = self._abs_url(path)
        token = secrets.token_hex(8)
        remote_tmp = f"/tmp/_ns_download_{token}"
        dl_cmd = (
            f"curl -sS -k --fail --max-time {timeout} -o {remote_tmp} "
            f"{shlex.quote(url)} && echo OK"
        )
        for attempt in range(2):
            sftp_transfer = False
            try:
                result = self._shell.run_command(dl_cmd, timeout=timeout + 30)
                detail = (result.stderr or result.stdout or "").strip()
                if _is_dead_session(detail):
                    raise RedfishConnectionError(detail)
                if result.exit_code != 0 or "OK" not in (result.stdout or "").splitlines():
                    if attempt == 0 and not (result.stdout or result.stderr):
                        raise RedfishConnectionError("SSH command returned no download result")
                    self._remove_remote_tmp(remote_tmp)
                    return None
                sftp_transfer = True
                sftp = self._shell.client.open_sftp()
                try:
                    with sftp.open(remote_tmp, "rb") as f:
                        data = f.read()
                    return data
                finally:
                    try:
                        sftp.remove(remote_tmp)
                    except Exception:
                        self._remove_remote_tmp(remote_tmp)
                    sftp.close()
            except Exception as exc:
                self._remove_remote_tmp(remote_tmp)
                if attempt == 0 and (sftp_transfer or _is_dead_session(str(exc))):
                    logging.getLogger("nodescraper").info(
                        "SSH proxy session dropped; reconnecting and retrying binary download %s",
                        _url_path(url),
                    )
                    try:
                        self._shell.reconnect_ssh()
                    except (SSHConnectionError, OSError):
                        self._shell._proxy_ssh_down = True
                        return None
                    continue
                return None
        return None

    def _remove_remote_tmp(self, remote_path: str) -> None:
        """Best-effort removal of a temp file on the BMC via shell command."""
        try:
            self._shell.run_command(f"rm -f {remote_path}", timeout=10)
        except Exception:
            pass

    def _abs_url(self, path: str) -> str:
        if path.startswith("http"):
            return path
        return urljoin(self.base_url + "/", path.lstrip("/"))

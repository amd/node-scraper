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

import json
import socket
from functools import partial
from typing import Any, Callable, ClassVar, Optional, Protocol, TypeVar, Union
from urllib.parse import ParseResult, urljoin, urlparse

import requests
import urllib3  # type: ignore[import-untyped]
from pydantic import BaseModel
from requests.auth import HTTPBasicAuth

from .redfish_constants import RF_MEMBERS, RF_MEMBERS_COUNT, RF_MEMBERS_NEXT_LINK
from .redfish_path import RedfishPath

DEFAULT_REDFISH_API_ROOT = "redfish/v1"

# Status codes that mean the connection itself has a credentials/permission problem, likely to
# affect every subsequent request, not just this one.
AUTH_STATUS_CODES: frozenset[int] = frozenset(
    {requests.codes.unauthorized, requests.codes.forbidden}
)

_T = TypeVar("_T")


class RedfishGetResult(BaseModel):
    """Artifact for the result of a Redfish GET request.
    Logged under the same filename as inband command artifacts (command_artifacts.json).
    """

    ARTIFACT_LOG_BASENAME: ClassVar[str] = "command_artifacts"

    path: str
    success: bool
    data: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    status_code: Optional[int] = None
    log_html: bool = False
    pages_complete: bool = True
    """False when run_get_paged stopped before exhausting Members@odata.nextLink (a later page
    failed, a continuation link pointed off-origin, or max_pages was reached): ``data`` is a
    truncated partial merge, not the full collection, even though ``success`` is True."""
    pages_fetched: int = 1
    """Number of actual GET requests run_get_paged issued to produce this result (1 for a plain
    run_get or a first-page-only merge). Lets a caller with its own total-request safety cap
    (e.g. a discovery walk) charge the real request count a paged GET consumed, not just 1."""
    advertised_count: Optional[int] = None
    """Members@odata.count advertised by the first page. run_get_paged overwrites the merged
    body's count with the number of members actually received, so this keeps the original total
    for callers that must tell a short collection from a complete one."""

    def to_html_entry(self) -> dict:
        """Return a dict suitable for HTML command artifact rendering."""
        stdout = json.dumps(self.data, indent=2, sort_keys=True) if self.data is not None else ""
        stderr = self.error or ""
        exit_code = 0 if self.success else (self.status_code if self.status_code is not None else 1)
        return {
            "command": f"GET {self.path}",
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
        }


class RedfishPostResult(BaseModel):
    """Artifact for the result of a Redfish POST request."""

    ARTIFACT_LOG_BASENAME: ClassVar[str] = "command_artifacts"

    path: str
    success: bool
    data: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    status_code: Optional[int] = None

    def to_html_entry(self) -> dict:
        """Return a dict suitable for HTML command artifact rendering."""
        stdout = json.dumps(self.data, indent=2, sort_keys=True) if self.data is not None else ""
        stderr = self.error or ""
        exit_code = 0 if self.success else (self.status_code if self.status_code is not None else 1)
        return {
            "command": f"POST {self.path}",
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
        }


class RedfishHttpResponse(Protocol):
    """Status, headers, and body from a Redfish GET or POST."""

    status_code: int
    headers: Any

    @property
    def content(self) -> bytes: ...

    @property
    def ok(self) -> bool: ...

    @property
    def reason(self) -> str: ...

    @property
    def text(self) -> str: ...

    def json(self) -> Any: ...


class RedfishConnectionError(Exception):
    """Raised when a Redfish API request fails."""

    def __init__(self, message: str, response: Optional[RedfishHttpResponse] = None):
        super().__init__(message)
        self.response = response


class RedfishConnection:
    """Redfish REST client for GET requests."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: Optional[str] = None,
        timeout: float = 10.0,
        use_session_auth: bool = True,
        verify_ssl: bool = True,
        api_root: Optional[str] = None,
    ):
        """Creates a RedfishConnection instance.

        Args:
            base_url (str): The base url for the redfish service typically this is /redfish/v1
            username (str): The username for the redfish service.
            password (Optional[str], optional): The password for the redfish service. Defaults to None.
            timeout (float, optional): The timeout for redfish requests in seconds. Defaults to 10.0.
            use_session_auth (bool, optional): Whether to use session-based authentication. Defaults to True.
            verify_ssl (bool, optional): Whether to verify the SSL certificate. Defaults to True.
            api_root (Optional[str], optional): The API root for the redfish services. Defaults to None.
        """
        self.base_url: str = base_url.rstrip("/")
        self.api_root: str = (api_root or DEFAULT_REDFISH_API_ROOT).strip("/")
        self.username: str = username
        self.password: str = password or ""
        self.timeout: float = timeout
        self.use_session_auth: bool = use_session_auth
        self.verify_ssl: bool = verify_ssl
        self._session: Optional[requests.Session] = None
        self._session_token: Optional[str] = None
        self._session_uri: Optional[str] = None  # For logout DELETE

    def _host_label(self) -> str:
        return urlparse(self.base_url).hostname or self.base_url

    @staticmethod
    def _is_name_resolution_error(exc: BaseException) -> bool:
        current: Optional[BaseException] = exc
        seen: set[int] = set()
        while current is not None and id(current) not in seen:
            if isinstance(current, socket.gaierror):
                return True
            if type(current).__name__ == "NameResolutionError":
                return True
            seen.add(id(current))
            current = current.__cause__ or current.__context__
        message = str(exc)
        return "Failed to resolve" in message or "No address associated with hostname" in message

    def _transport_error_message(self, exc: Exception) -> str:
        host = self._host_label()
        if isinstance(exc, socket.gaierror) or self._is_name_resolution_error(exc):
            return f"Redfish hostname could not be resolved: {host}"
        if isinstance(exc, requests.exceptions.Timeout):
            return f"Redfish connection timed out: {host}"
        if isinstance(exc, requests.exceptions.ConnectionError):
            return f"Redfish connection failed: {host}"
        return f"Redfish connection failed: {exc}"

    def _execute_request(self, request_fn: Callable[[], _T]) -> _T:
        try:
            return request_fn()
        except requests.exceptions.RequestException as exc:
            raise RedfishConnectionError(self._transport_error_message(exc)) from exc
        except socket.gaierror as exc:
            raise RedfishConnectionError(self._transport_error_message(exc)) from exc

    def _ensure_session(self) -> requests.Session:
        if self._session is None:
            if not self.verify_ssl:
                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            self._session = requests.Session()
            self._session.verify = self.verify_ssl
            if not self.verify_ssl:
                self._session.trust_env = False
            self._session.headers["Content-Type"] = "application/json"
            self._session.headers["Accept"] = "application/json"
            if self.use_session_auth and self.password:
                self._login_session()
            elif self.password:
                self._session.auth = HTTPBasicAuth(self.username, self.password)
        return self._session

    def _login_session(self) -> None:
        """Create a Redfish session and set X-Auth-Token."""
        session = self._session
        assert session is not None
        sess_url = urljoin(self.base_url + "/", f"{self.api_root}/SessionService/Sessions")
        payload = {"UserName": self.username, "Password": self.password}
        resp = self._execute_request(
            lambda: session.post(
                sess_url,
                json=payload,
                timeout=self.timeout,
            )
        )
        if not resp.ok:
            raise RedfishConnectionError(
                f"Session login failed: {resp.status_code} {resp.reason}", response=resp
            )
        self._session_token = resp.headers.get("X-Auth-Token")
        location = resp.headers.get("Location")
        if location:
            self._session_uri = (
                location
                if location.startswith("http")
                else urljoin(self.base_url + "/", location.lstrip("/"))
            )
        if self._session_token:
            session.headers["X-Auth-Token"] = self._session_token
        else:
            session.auth = HTTPBasicAuth(self.username, self.password)

    def _drop_session(self) -> None:
        """Discard the HTTP session without logging out of Redfish.

        Args:
            None

        Returns:
            None
        """
        if self._session is not None:
            self._session.close()
        self._session = None
        self._session_token = None
        self._session_uri = None

    def get(self, path: RedfishPath) -> dict[str, Any]:
        """GET a Redfish path and return the JSON body. path must be a RedfishPath."""
        path_str = str(path)
        resp = self.get_response(path_str)
        if not resp.ok:
            raise RedfishConnectionError(
                f"GET {path_str} failed: {resp.status_code} {resp.reason}",
                response=resp,
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise RedfishConnectionError(
                f"GET {path_str} returned a body that is not valid JSON", response=resp
            ) from exc

    def get_response(self, path: Union[str, "RedfishPath"]) -> RedfishHttpResponse:
        """GET a Redfish path and refresh the session once after HTTP 401.

        Args:
            path: Redfish path or absolute URL.

        Returns:
            The HTTP response, including a second 401 when reauthentication fails.
        """
        path = str(path)
        session = self._ensure_session()
        url = path if path.startswith("http") else urljoin(self.base_url + "/", path.lstrip("/"))
        response = self._get_with_safe_redirects(session, url)
        if response.status_code != 401 or not self.use_session_auth or not self.password:
            return response
        self._drop_session()
        session = self._ensure_session()
        return self._get_with_safe_redirects(session, url)

    _MAX_REDIRECTS: ClassVar[int] = 5

    def _get_with_safe_redirects(self, session: requests.Session, url: str) -> RedfishHttpResponse:
        """GET url, following only same-origin redirects so session credentials (the X-Auth-Token
        header or basic-auth on the session) are never sent to a redirect target off the BMC's
        origin. requests' automatic redirect handling would otherwise resend those credentials
        to any Location a validated same-origin page returns via a 3xx response.
        """
        current_url = url
        # Use functools.partial (rather than a lambda closing over current_url) so the URL is
        # bound immediately: a lambda would instead look up current_url when _execute_request
        # calls it, which is only safe here because that happens synchronously before
        # current_url is reassigned, but is fragile and flagged by static analysis (ruff B023).
        response = self._execute_request(
            partial(session.get, current_url, timeout=self.timeout, allow_redirects=False)
        )
        for _ in range(self._MAX_REDIRECTS):
            if response.status_code not in (301, 302, 303, 307, 308):
                return response
            location = response.headers.get("Location")
            next_url = self._resolve_redirect_target(current_url, location) if location else None
            if next_url is None:
                return response
            current_url = next_url
            response = self._execute_request(
                partial(session.get, current_url, timeout=self.timeout, allow_redirects=False)
            )
        return response

    def _resolve_redirect_target(self, current_url: str, location: str) -> Optional[str]:
        """Return the absolute redirect URL, or None if it would leave the BMC's origin."""
        if not isinstance(location, str) or not location.strip():
            return None
        try:
            target = urlparse(urljoin(current_url, location.strip()))
        except ValueError:
            return None
        if not self._is_same_origin(target):
            return None
        return target.geturl()

    def post(
        self, path: Union[str, "RedfishPath"], json: Optional[dict[str, Any]] = None
    ) -> RedfishHttpResponse:
        """POST to a Redfish path and return the raw Response. path may be a string or RedfishPath."""
        path = str(path)
        session = self._ensure_session()
        url = path if path.startswith("http") else urljoin(self.base_url + "/", path.lstrip("/"))
        return self._execute_request(
            lambda: session.post(url, json=json or {}, timeout=self.timeout)
        )

    def run_get(self, path: Union[str, RedfishPath]) -> RedfishGetResult:
        """Run a Redfish GET request and return a result object. path may be a string or RedfishPath."""
        path_norm = str(path).strip()
        if not path_norm.startswith("/"):
            path_norm = "/" + path_norm
        path_obj = RedfishPath(path_norm.strip("/")) if isinstance(path, str) else path
        try:
            data = self.get(path_obj)
            return RedfishGetResult(
                path=path_norm,
                success=True,
                data=data,
                status_code=200,
            )
        except RedfishConnectionError as e:
            status = e.response.status_code if e.response is not None else None
            return RedfishGetResult(
                path=path_norm,
                success=False,
                error=str(e),
                status_code=status,
            )
        except Exception as e:
            return RedfishGetResult(
                path=path_norm,
                success=False,
                error=str(e),
                status_code=None,
            )

    def run_get_paged(
        self,
        path: Union[str, RedfishPath],
        max_pages: int = 200,
    ) -> RedfishGetResult:
        """Run a Redfish GET and transparently follow Members@odata.nextLink pagination.

        Each subsequent page's Members list is appended to the first page's Members list
        so the caller receives a single merged response body. The Members@odata.nextLink key
        and Members@odata.count are updated to reflect the merged result. If there is no
        Members@odata.nextLink in the first response this behaves identically to run_get.
        max_pages is a safety cap on the number of pages to fetch (default 200). A continuation
        link that resolves off the authenticated origin is never followed; pagination stops
        there instead. The returned result's pages_complete is False whenever pagination stopped
        early (origin mismatch, a later page failing, or max_pages being reached) so callers can
        tell a truncated partial merge from a fully fetched collection. pages_fetched reports the
        actual number of GET requests this call issued, so a caller enforcing its own
        total-request budget can charge the real cost of a paged GET instead of a flat 1.
        """
        first = self.run_get(path)
        if not first.success or first.data is None:
            return first

        # Short-circuit when there is nothing to page through.
        if RF_MEMBERS_NEXT_LINK not in first.data:
            return first

        merged_members: list = list(first.data.get(RF_MEMBERS) or [])
        merged_data: dict = dict(first.data)
        advertised_count: Optional[int]
        try:
            advertised_count = int(first.data[RF_MEMBERS_COUNT])
        except (KeyError, TypeError, ValueError):
            advertised_count = None
        pages_fetched = 1
        next_link: Optional[str] = first.data.get(RF_MEMBERS_NEXT_LINK)
        last_status_code = first.status_code

        while next_link and pages_fetched < max_pages:
            safe_next_link = self._normalize_paged_next_link(next_link)
            if safe_next_link is None:
                break
            page_result = self.run_get(safe_next_link)
            # Count this continuation attempt immediately, before checking success: a failed
            # GET still consumed one request against the caller's total-request budget, so a
            # successful page followed by a failing one must report 2 pages_fetched, not 1.
            pages_fetched += 1
            last_status_code = page_result.status_code
            if not page_result.success or page_result.data is None:
                break
            merged_members.extend(page_result.data.get(RF_MEMBERS) or [])
            next_link = page_result.data.get(RF_MEMBERS_NEXT_LINK)

        # next_link is only still truthy here if the loop stopped early (origin mismatch, a
        # failed page, or max_pages exhausted) rather than running out of pages naturally.
        pages_complete = not next_link

        merged_data[RF_MEMBERS] = merged_members
        merged_data[RF_MEMBERS_COUNT] = len(merged_members)
        merged_data.pop(RF_MEMBERS_NEXT_LINK, None)

        return RedfishGetResult(
            path=first.path,
            success=True,
            data=merged_data,
            pages_complete=pages_complete,
            pages_fetched=pages_fetched,
            advertised_count=advertised_count,
            status_code=last_status_code,
        )

    def _is_same_origin(self, target: ParseResult) -> bool:
        """Return True only if target shares scheme, hostname and port with self.base_url.

        Used to decide whether an authenticated request (session cookie/X-Auth-Token/basic
        auth) is safe to send to target, for both nextLink continuation paths and redirect
        Location targets.
        """
        base = urlparse(self.base_url)
        if (
            target.username is not None
            or target.password is not None
            or base.scheme.lower() not in ("http", "https")
            or target.scheme.lower() != base.scheme.lower()
            or (target.hostname or "").lower() != (base.hostname or "").lower()
        ):
            return False
        default_port = 443 if base.scheme.lower() == "https" else 80
        return (target.port or default_port) == (base.port or default_port)

    def _normalize_paged_next_link(self, next_link: str) -> Optional[str]:
        """Return a continuation path only when it cannot redirect requests off-origin."""
        if not isinstance(next_link, str) or not next_link.strip():
            return None

        link = next_link.strip()
        try:
            parsed = urlparse(link)
            if not parsed.scheme and not parsed.netloc:
                stripped_path = link.lstrip("/")
                normalized = urlparse(stripped_path)
                if normalized.scheme or normalized.netloc or stripped_path.startswith("http"):
                    return None
                return link

            target = urlparse(urljoin(self.base_url + "/", link))
            if not self._is_same_origin(target):
                return None

            path = target.path or "/"
            if path.lstrip("/").startswith("http"):
                return None
            return path + (f"?{target.query}" if target.query else "")
        except ValueError:
            return None

    def copy(self) -> "RedfishConnection":
        """Return a new connection with the same config and its own session (for concurrent use)."""
        return RedfishConnection(
            base_url=self.base_url,
            username=self.username,
            password=self.password,
            timeout=self.timeout,
            use_session_auth=self.use_session_auth,
            verify_ssl=self.verify_ssl,
            api_root=self.api_root,
        )

    def get_service_root(self) -> dict[str, Any]:
        """GET service root (e.g. /redfish/v1/)."""
        return self.get(RedfishPath(self.api_root))

    def close(self) -> None:
        """Release session and logout if session auth was used."""
        if self._session and self._session_uri:
            try:
                self._session.delete(self._session_uri, timeout=self.timeout)
            except Exception:
                pass

        if self._session:
            self._session.close()
        self._session = None
        self._session_token = None
        self._session_uri = None

    def __enter__(self) -> RedfishConnection:
        self._ensure_session()
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

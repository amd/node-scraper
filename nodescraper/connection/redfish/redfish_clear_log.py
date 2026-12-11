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
"""Redfish LogService.ClearLog discovery and execution."""

from __future__ import annotations

import logging
from typing import NamedTuple, Optional, Sequence

from pydantic import BaseModel

from .redfish_connection import RedfishConnection, RedfishConnectionError
from .redfish_constants import RF_MEMBERS, RF_ODATA_ID

_module_logger = logging.getLogger(__name__)

_ACTION_CLEAR_LOG_KEYS = ("#LogService.ClearLog", "LogService.ClearLog")
_NEVER_OVERWRITE = "NeverOverWrites"

# Redfish DSP0266 standard LogServices sub-resource segment
_LOG_SERVICES_SEGMENT = "LogServices"


class ClearLogEndpoint(BaseModel):
    """A discovered Redfish LogService.ClearLog action endpoint."""

    path: str
    overwrite_policy: str = ""


class ClearLogResult(BaseModel):
    """The result of a single LogService.ClearLog POST."""

    path: str
    success: bool
    status_code: Optional[int] = None
    error: Optional[str] = None


class DiscoveredLogService(NamedTuple):
    """A Redfish LogService resource found below Systems or Managers."""

    path: str
    data: dict


class LogServiceDiscovery(NamedTuple):
    """Discovered LogServices plus whether discovery covered everything it tried to read."""

    services: list[DiscoveredLogService]
    complete: bool


def _odata_id_to_path(odata_id: str, base_url: str) -> str:
    """Normalize an @odata.id value to a relative path (no leading slash).

    Args:
        odata_id: Raw @odata.id string (relative path or full URL).
        base_url: Connection base URL, used to strip the host prefix.

    Returns:
        Relative path with no leading slash, or an empty string if invalid.
    """
    if not odata_id or not isinstance(odata_id, str):
        return ""
    s = odata_id.strip()
    base = base_url.rstrip("/")
    if s.startswith(base + "/"):
        s = s[len(base) :]
    if s.startswith(("http://", "https://")):
        from urllib.parse import urlparse

        s = urlparse(s).path or "/"
    return s.lstrip("/")


def _get_collection(
    conn: RedfishConnection, path: str, log: logging.Logger
) -> tuple[Optional[dict], bool]:
    """Read a Redfish collection, logging failed or truncated discovery.

    Returns:
        (body, complete). A 404 is treated as an absent collection, not an incomplete one.
    """
    result = conn.run_get_paged(path)
    if not result.success or result.data is None:
        message = f"LogService discovery: GET {path} failed: {result.error or result.status_code}"
        if result.status_code == 404:
            log.debug(message)
            return None, True
        log.warning(message)
        return None, False
    if not result.pages_complete:
        log.warning("LogService discovery: pagination stopped early for %s", path)
        return result.data, False
    body = result.data
    reported = result.advertised_count
    if reported is None:
        try:
            reported = int(body.get("Members@odata.count") or 0)
        except (TypeError, ValueError):
            reported = 0
    if reported > len(body.get(RF_MEMBERS) or []):
        log.warning("LogService discovery: %s returned fewer members than advertised", path)
        return body, False
    return body, True


def _parse_clear_endpoint(svc_data: dict) -> Optional[ClearLogEndpoint]:
    """Extract a ClearLogEndpoint from a LogService resource body.

    Args:
        svc_data: Parsed LogService JSON body.

    Returns:
        ClearLogEndpoint if the service advertises ClearLog, else None.
    """
    actions = svc_data.get("Actions") or {}
    for key in _ACTION_CLEAR_LOG_KEYS:
        action = actions.get(key)
        if not isinstance(action, dict):
            continue
        target = action.get("target") or ""
        if not target:
            continue
        return ClearLogEndpoint(
            path=target.strip(),
            overwrite_policy=svc_data.get("OverWritePolicy", ""),
        )
    return None


def discover_log_services(
    conn: RedfishConnection,
    roots: Sequence[str] = ("Systems", "Managers"),
    member_ids: Optional[dict[str, list[str]]] = None,
    logger: Optional[logging.Logger] = None,
) -> list[DiscoveredLogService]:
    """Walk Redfish Systems/Managers and return their LogService resources.

    See discover_log_services_with_status for the variant that also reports completeness.
    """
    return discover_log_services_with_status(conn, roots, member_ids, logger).services


def discover_log_services_with_status(
    conn: RedfishConnection,
    roots: Sequence[str] = ("Systems", "Managers"),
    member_ids: Optional[dict[str, list[str]]] = None,
    logger: Optional[logging.Logger] = None,
) -> LogServiceDiscovery:
    """Walk Redfish Systems/Managers and return their LogService resources.

    For each root, either walks the collection or uses explicit member IDs.
    Follows the same discovery pattern as ARC's RedfishTool._discover_log_services.

    Args:
        conn: Established Redfish connection.
        roots: Root collections to search ("Systems", "Managers").
        member_ids: Optional map of root → list of member IDs to use directly
            (bypasses the root collection GET). E.g. {"Managers": ["AMC"]}.
        logger: Logger instance.

    Returns:
        LogServiceDiscovery with the discovered service paths and resource bodies, and
        ``complete=False`` if any collection or service read failed (other than a 404)
        or a collection was truncated.
    """
    log = logger or _module_logger
    api_root = (getattr(conn, "api_root", None) or "redfish/v1").strip("/")
    base_url = getattr(conn, "base_url", "")
    services: list[DiscoveredLogService] = []
    complete = True
    ids_map = member_ids or {}

    for root in roots:
        explicit_ids = ids_map.get(root)
        if explicit_ids is not None:
            members = [{RF_ODATA_ID: f"/{api_root}/{root}/{mid}"} for mid in explicit_ids]
        else:
            root_body, root_complete = _get_collection(conn, f"/{api_root}/{root}", log)
            complete = complete and root_complete
            if root_body is None:
                continue
            members = root_body.get(RF_MEMBERS) or []

        for member in members:
            if not isinstance(member, dict):
                continue
            odata_id = member.get(RF_ODATA_ID, "")
            member_path = _odata_id_to_path(odata_id, base_url)
            if not member_path:
                continue

            ls_path = f"/{member_path}/{_LOG_SERVICES_SEGMENT}"
            ls_body, ls_complete = _get_collection(conn, ls_path, log)
            complete = complete and ls_complete
            if ls_body is None:
                continue

            for ls_member in ls_body.get(RF_MEMBERS) or []:
                if not isinstance(ls_member, dict):
                    continue
                ls_odata = ls_member.get(RF_ODATA_ID, "")
                ls_svc_path = _odata_id_to_path(ls_odata, base_url)
                if not ls_svc_path:
                    continue

                try:
                    svc_resp = conn.get_response(f"/{ls_svc_path}")
                except RedfishConnectionError as connection_error:
                    log.warning(
                        "LogService discovery: could not read /%s: %s",
                        ls_svc_path,
                        connection_error,
                    )
                    complete = False
                    continue
                if svc_resp.status_code == 404:
                    log.debug("LogService discovery: /%s not found", ls_svc_path)
                    continue
                if not svc_resp.ok:
                    log.warning(
                        "LogService discovery: GET /%s returned %s",
                        ls_svc_path,
                        svc_resp.status_code,
                    )
                    complete = False
                    continue
                try:
                    svc_data = svc_resp.json()
                except ValueError as parse_error:
                    log.warning(
                        "LogService discovery: /%s is not valid JSON: %s",
                        ls_svc_path,
                        parse_error,
                    )
                    complete = False
                    continue

                if not isinstance(svc_data, dict):
                    log.warning(
                        "LogService discovery: %s did not return a JSON object", ls_svc_path
                    )
                    complete = False
                    continue
                services.append(DiscoveredLogService(path=ls_svc_path, data=svc_data))

    if not services:
        log.debug("No LogServices discovered in %s", list(roots))
    return LogServiceDiscovery(services=services, complete=complete)


def discover_clear_log_endpoints(
    conn: RedfishConnection,
    roots: Sequence[str] = ("Systems", "Managers"),
    member_ids: Optional[dict[str, list[str]]] = None,
    logger: Optional[logging.Logger] = None,
) -> list[ClearLogEndpoint]:
    """Walk Redfish Systems/Managers LogServices to find ClearLog action endpoints."""
    log = logger or _module_logger
    endpoints: list[ClearLogEndpoint] = []
    for service in discover_log_services(
        conn,
        roots=roots,
        member_ids=member_ids,
        logger=log,
    ):
        endpoint = _parse_clear_endpoint(service.data)
        if endpoint is not None:
            endpoints.append(endpoint)
            log.debug(
                "Discovered ClearLog endpoint: %s (OverWritePolicy=%s)",
                endpoint.path,
                endpoint.overwrite_policy,
            )
    if not endpoints:
        log.debug("No ClearLog endpoints discovered in %s", list(roots))
    return endpoints


def clear_redfish_logs(
    conn: RedfishConnection,
    endpoints: list[ClearLogEndpoint],
    logger: Optional[logging.Logger] = None,
) -> list[ClearLogResult]:
    """POST LogService.ClearLog to each discovered endpoint, skipping NeverOverWrites.

    Mirrors ARC's RedfishTool.clear_log_stores: filters out NeverOverWrites
    stores and continues on individual failures.

    Args:
        conn: Established Redfish connection.
        endpoints: Discovered clear-log endpoints from discover_clear_log_endpoints.
        logger: Logger instance.

    Returns:
        List of ClearLogResult, one per clearable endpoint. Endpoints with
        OverWritePolicy=NeverOverWrites are omitted (not attempted).
    """
    log = logger or _module_logger
    clearable = [e for e in endpoints if e.overwrite_policy != _NEVER_OVERWRITE]
    results: list[ClearLogResult] = []

    for endpoint in clearable:
        path = endpoint.path
        try:
            resp = conn.post(path, json={})
            status_code = resp.status_code
            success = status_code in (200, 202, 204)
            if success:
                log.debug("Cleared log store: %s (status %s)", path, status_code)
                results.append(ClearLogResult(path=path, success=True, status_code=status_code))
            else:
                body_snippet = ""
                try:
                    body_snippet = resp.text[:300] if resp.text else ""
                except Exception:
                    pass
                error = f"POST {path} returned {status_code}"
                if body_snippet:
                    error = f"{error}: {body_snippet}"
                log.warning("Failed to clear log store %s: %s", path, error)
                results.append(
                    ClearLogResult(path=path, success=False, status_code=status_code, error=error)
                )
        except RedfishConnectionError as exc:
            log.warning("Failed to clear log store %s: %s", path, exc)
            results.append(ClearLogResult(path=path, success=False, error=str(exc)))

    skipped = [e for e in endpoints if e.overwrite_policy == _NEVER_OVERWRITE]
    for endpoint in skipped:
        log.debug("Skipping ClearLog for %s: OverWritePolicy=NeverOverWrites", endpoint.path)

    return results

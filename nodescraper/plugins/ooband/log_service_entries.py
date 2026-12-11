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
import json
from typing import Any, Callable, NamedTuple, Optional

from nodescraper.connection.redfish import RedfishGetResult


class LogServiceEntriesRead(NamedTuple):
    """Result of reading a Redfish LogService Entries collection."""

    members: list[dict[str, Any]]
    reported_count: int
    error: Optional[str]
    complete: bool
    warnings: tuple[str, ...] = ()


def _member_key(member: dict[str, Any]) -> str:
    key = member.get("@odata.id") or member.get("Id")
    return str(key) if key else json.dumps(member, sort_keys=True, default=str)


def _reported_count(data: dict[str, Any]) -> int:
    try:
        return int(data.get("Members@odata.count") or 0)
    except (TypeError, ValueError):
        return 0


def read_log_service_entries(
    get_page: Callable[[str], RedfishGetResult],
    entries_path: str,
    max_pages: int,
) -> LogServiceEntriesRead:
    """Read and deduplicate every $skip page from a LogService Entries collection."""
    members: list[dict[str, Any]] = []
    seen: set[str] = set()
    reported = 0
    skip = 0

    for page in range(max_pages):
        path = entries_path if skip == 0 else f"{entries_path}?$skip={skip}"
        response = get_page(path)
        if not response.success or response.data is None:
            error = response.error or f"HTTP {response.status_code}"
            if page == 0:
                return LogServiceEntriesRead([], 0, error, False)
            warning = f"LogService page {path} failed: {error}"
            return LogServiceEntriesRead(members, reported, None, False, (warning,))

        if page == 0:
            reported = _reported_count(response.data)
        page_members = [
            member for member in response.data.get("Members") or [] if isinstance(member, dict)
        ]
        new_members = []
        for member in page_members:
            key = _member_key(member)
            if key in seen:
                continue
            seen.add(key)
            new_members.append(member)
        members.extend(new_members)
        skip += len(page_members)

        if not new_members:
            if reported:
                complete = len(members) >= reported
            else:
                complete = not page_members and "Members@odata.nextLink" not in response.data
            warnings: tuple[str, ...] = ()
            if not complete:
                warnings = (
                    f"LogService {entries_path}: page at "
                    f"$skip={skip - len(page_members)} returned no new entries "
                    f"({len(members)} of {reported} read)",
                )
            return LogServiceEntriesRead(members, reported, None, complete, warnings)
        if reported and len(members) >= reported:
            return LogServiceEntriesRead(members, reported, None, True)
        if not reported and "Members@odata.nextLink" not in response.data:
            return LogServiceEntriesRead(members, reported, None, True)

    warning = (
        f"LogService {entries_path}: stopped after max_pages={max_pages} "
        f"({len(members)} of {reported or '?'} read)"
    )
    return LogServiceEntriesRead(members, reported, None, False, (warning,))

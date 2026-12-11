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
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class KnownDefect(BaseModel):
    """One tolerated Redfish reading or HTTP status."""

    model_config = ConfigDict(extra="forbid")

    uri: str
    path: Optional[str] = None
    missing: bool = False
    http_status: Optional[int] = None
    value: Any = None


def normalize_redfish_uri(uri: str) -> str:
    """Normalize a Redfish URI for comparison.

    Args:
        uri: Raw URI from config or a GET path.

    Returns:
        Path with a leading slash and no trailing slash.
    """
    text = (uri or "").strip()
    if not text:
        return ""
    if not text.startswith("/"):
        text = "/" + text
    return text.rstrip("/") or "/"


def known_http_status(defects: list[KnownDefect], uri: str, status: Optional[int]) -> bool:
    """Return whether a URI and HTTP status are a configured known defect.

    Args:
        defects: Known-defect entries from collector or analyzer args.
        uri: URI that was requested.
        status: HTTP status from the GET, or None.

    Returns:
        True when a defect lists this URI and http_status.
    """
    if status is None:
        return False
    target = normalize_redfish_uri(uri)
    for defect in defects:
        if defect.http_status != status:
            continue
        if normalize_redfish_uri(defect.uri) == target:
            return True
    return False


def recorded_http_status(http_statuses: dict[str, int], uri: str) -> Optional[int]:
    """Return a stored HTTP status for a URI.

    Args:
        http_statuses: URI to status recorded during collection.
        uri: URI to look up.

    Returns:
        The stored status, or None when this URI was not recorded.
    """
    target = normalize_redfish_uri(uri)
    for key, status in http_statuses.items():
        if normalize_redfish_uri(key) == target:
            return status
    return None


def match_known_reading(
    defects: list[KnownDefect], uri: str, path: str, state: str
) -> Optional[str]:
    """Return a known-defect kind when this reading is tolerated.

    Args:
        defects: Configured known defects.
        uri: Response URI that held the reading.
        path: JSON path that was checked.
        state: missing, null, or value.

    Returns:
        null, missing, or None.
    """
    target = normalize_redfish_uri(uri)
    for defect in defects:
        if normalize_redfish_uri(defect.uri) != target or defect.path != path:
            continue
        if defect.missing and state == "missing":
            return "missing"
        if "value" in defect.model_fields_set and defect.value is None and state == "null":
            return "null"
    return None

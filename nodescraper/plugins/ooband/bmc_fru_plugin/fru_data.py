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

from pydantic import BaseModel, Field

from nodescraper.models import DataModel

# nodescraper.models.event.Event rejects a description >= 2KB and data >= 100KB, raising a
# ValueError that propagates out of _log_event. Event.validate_data measures
# str(data).encode("utf-8"), and str() on a dict reprs every string value, so control
# characters, quotes and backslashes in BMC-provided text expand into multi-character escape
# sequences there -- bounding each value's *raw* byte length is not enough to bound that
# represented size. Task._build_event also merges task_name/task_type/parent/session_id/
# system_metadata into data after bounded_event_data runs, so the budget below targets well
# under the 100KB cap to leave that later metadata room. Full values are still retained in
# whatever the caller keeps for itself (e.g. collected artifacts, analyzer findings).
_EVENT_DESCRIPTION_BUDGET = 1024
_EVENT_DATA_VALUE_BUDGET = 1024
_EVENT_DATA_LIST_PREVIEW = 20
_EVENT_DATA_TOTAL_BUDGET = 48 * 1024


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Return text, or a UTF-8-safe prefix of it with a truncation marker, within max_bytes."""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    marker = "...(truncated)"
    budget = max(max_bytes - len(marker.encode("utf-8")), 0)
    # Decode leniently so slicing the encoded bytes can never split a multi-byte character.
    return encoded[:budget].decode("utf-8", errors="ignore") + marker


def _represented_size(value: Any) -> int:
    """Bytes value contributes to str(dict) once Event.validate_data reprs it, matching how
    that check actually measures size (repr() escapes quotes/backslashes/control characters
    into multi-character sequences, so this can be larger than value's own UTF-8 byte length).
    """
    return len(repr(value).encode("utf-8"))


def _truncate_represented(text: str, max_bytes: int) -> str:
    """Return text, or a prefix of it, whose repr() fits within max_bytes once escaped.

    Plain UTF-8 byte truncation is not sufficient here: a string full of control characters
    can expand several-fold once Event.validate_data reprs it. Shrink by character count
    (repr length only grows with more characters) until the escaped form fits.
    """
    if _represented_size(text) <= max_bytes:
        return text
    marker = "...(truncated)"
    budget_chars = len(text)
    while budget_chars > 0:
        candidate = text[:budget_chars] + marker
        if _represented_size(candidate) <= max_bytes:
            return candidate
        # Shrink proportionally to the overflow so this converges in a handful of iterations
        # even for strings whose repr expands several-fold.
        budget_chars -= max(1, budget_chars // 4)
    return marker


def bounded_event_description(description: str) -> str:
    """Bound a human-readable event description so it can never fail Event's 2KB size check."""
    return _truncate_utf8(description, _EVENT_DESCRIPTION_BUDGET)


def bounded_event_data(data: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of data with long strings/lists shortened so it can never fail Event's 100KB
    size check, regardless of how long a BMC-provided value is, how large a URI group is, or how
    much control-character escaping Event's repr-based size check adds.
    """
    bounded: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, str):
            bounded[key] = _truncate_represented(value, _EVENT_DATA_VALUE_BUDGET)
        elif isinstance(value, list):
            preview = [
                (
                    _truncate_represented(item, _EVENT_DATA_VALUE_BUDGET)
                    if isinstance(item, str)
                    else item
                )
                for item in value[:_EVENT_DATA_LIST_PREVIEW]
            ]
            if len(value) > _EVENT_DATA_LIST_PREVIEW:
                preview.append(f"...({len(value) - _EVENT_DATA_LIST_PREVIEW} more)")
            bounded[key] = preview
        else:
            bounded[key] = value

    # Per-value truncation alone does not bound the dict as a whole: many keys, or a list with
    # up to _EVENT_DATA_LIST_PREVIEW items each near the per-value budget, can still add up past
    # the limit once Event.validate_data reprs the entire dict (see the escaping note above).
    # Shrink list previews, then string values, until the whole dict's represented size fits
    # comfortably under Event's 100KB cap, leaving headroom for the metadata
    # Task._build_event merges in afterwards (task_name, task_type, parent, session_id,
    # system_metadata).
    while _represented_size(bounded) > _EVENT_DATA_TOTAL_BUDGET:
        shrunk = False
        for key, value in bounded.items():
            if isinstance(value, list) and len(value) > 1:
                bounded[key] = value[:-1]
                shrunk = True
                break
        if shrunk:
            continue
        for key, value in bounded.items():
            if isinstance(value, str) and len(value) > 32:
                bounded[key] = _truncate_represented(value, max(len(value) // 2, 32))
                shrunk = True
                break
        if not shrunk:
            break
    return bounded


# Normalized FRU fields that every record exposes.
FRU_FIELDS: tuple[str, ...] = (
    "name",
    "part_number",
    "serial_number",
    "manufacturer",
    "model",
    "version",
    "production_date",
    "spare_part_number",
    "sku",
)


class FruRecord(BaseModel):
    """One FRU / assembly entry, normalized from a Redfish response."""

    source_uri: str
    name: Optional[str] = None
    part_number: Optional[str] = None
    serial_number: Optional[str] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    version: Optional[str] = None
    production_date: Optional[str] = None
    spare_part_number: Optional[str] = None
    sku: Optional[str] = None
    fields: dict[str, Any] = Field(
        default_factory=dict,
        description="Original scalar key/value pairs of the entry, for checks on non-standard keys.",
    )
    field_notes: list[str] = Field(
        default_factory=list,
        description=(
            "Human-readable notes recorded when a blank alias for a field was skipped in favor "
            "of a populated alias (for example 'part_number read from ProductPartNumber because "
            "PartNumber was blank')."
        ),
    )


class BmcFruDataModel(DataModel):
    """FRU records parsed from Redfish responses. The raw responses themselves are not kept
    here: they are already saved to the collector's artifact directory as command_artifacts.
    """

    records: list[FruRecord] = Field(default_factory=list)

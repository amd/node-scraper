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
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union, cast

from pydantic import BaseModel, Field

from nodescraper.models import DataModel
from nodescraper.plugins.ooband.redfish_event_log.event_log_data import EventLogEntry


def _message_args(member: dict[str, Any]) -> list[str]:
    value = member.get("MessageArgs") or []
    return [str(item) for item in value] if isinstance(value, list) else [str(value)]


def _optional_int(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _optional_float(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class StandardLogEntry(EventLogEntry):
    """Common Redfish LogEntry fields for non-PostCode services."""

    kind: Literal["log_entry"] = "log_entry"

    @classmethod
    def from_redfish(cls, member: dict[str, Any]) -> StandardLogEntry:
        return cast(StandardLogEntry, super().from_redfish(member))


class PostCodeEntry(BaseModel):
    """A Redfish PostCode entry with the positional MessageArgs exposed."""

    kind: Literal["post_code"] = "post_code"
    id: str = ""
    odata_id: Optional[str] = None
    created: Optional[str] = None
    message: Optional[str] = None
    message_args: list[str] = Field(default_factory=list)
    boot_count: Optional[int] = None
    time_offset: Optional[float] = None
    post_code: Optional[str] = None

    @classmethod
    def from_redfish(cls, member: dict[str, Any]) -> PostCodeEntry:
        """Parse [boot count, time offset, raw PostCode] while retaining all args."""
        args = _message_args(member)
        boot_count = args[0] if len(args) > 0 else None
        time_offset = args[1] if len(args) > 1 else None
        return cls(
            id=str(member.get("Id") or ""),
            odata_id=member.get("@odata.id"),
            created=member.get("Created"),
            message=member.get("Message"),
            message_args=args,
            boot_count=_optional_int(boot_count),
            time_offset=_optional_float(time_offset),
            post_code=args[2] if len(args) > 2 else None,
        )


LogServiceEntry = Annotated[
    Union[StandardLogEntry, PostCodeEntry],
    Field(discriminator="kind"),
]


class LogServiceResult(BaseModel):
    """Entries and collection completeness for one discovered LogService."""

    path: str
    service_id: str
    kind: Literal["log_entry", "post_code"]
    reported_count: int = 0
    read_count: int = 0
    complete: bool = True
    unresolved_entries: int = 0
    entries: list[LogServiceEntry] = Field(default_factory=list)


class LogServiceFailure(BaseModel):
    """A selected LogService whose Entries collection could not be read."""

    path: str
    service_id: str
    error: str


class LogServicesDataModel(DataModel):
    """Results for selected Redfish LogServices, keyed by LogService path."""

    services: dict[str, LogServiceResult] = Field(default_factory=dict)
    failed_services: dict[str, LogServiceFailure] = Field(default_factory=dict)
    unmatched_selectors: list[str] = Field(default_factory=list)
    incomplete_discovery_messages: list[str] = Field(default_factory=list)

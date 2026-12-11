###############################################################################
#
# MIT License
#
# Copyright (c) 2025 Advanced Micro Devices, Inc.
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
import datetime
import logging
import re
import uuid
from enum import Enum
from typing import Any, Optional, Union, cast

from pydantic import BaseModel, Field, field_serializer, field_validator
from pydantic_core import to_jsonable_python

from nodescraper.constants import DEFAULT_EVENT_REPORTER
from nodescraper.enums import EventPriority


def _data_to_json_safe(obj: Any) -> Any:
    """Convert data to JSON-serializable form using Pydantic's fast Rust core."""
    return to_jsonable_python(obj, fallback=lambda x: str(x))


LOG_LEVEL_MAP = {
    logging.INFO: EventPriority.INFO,
    logging.WARNING: EventPriority.WARNING,
    logging.ERROR: EventPriority.ERROR,
    logging.CRITICAL: EventPriority.CRITICAL,
    logging.FATAL: EventPriority.CRITICAL,
}

DEFAULT_DESCRIPTION_BUDGET = 1024


def bounded_description(text: str, max_bytes: int = DEFAULT_DESCRIPTION_BUDGET) -> str:
    """Return text, or a UTF-8-safe prefix of it with a truncation marker, within max_bytes.

    Event rejects a description >= 2KB (UTF-8 encoded); a caller that forwards arbitrary,
    arbitrarily long server/exception text can use this to keep it safely under that limit
    regardless of how long or corrupted it is.
    """
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    marker = "...(truncated)"
    budget = max(max_bytes - len(marker.encode("utf-8")), 0)
    # Decode leniently so slicing the encoded bytes can never split a multi-byte character.
    return encoded[:budget].decode("utf-8", errors="ignore") + marker


class Event(BaseModel):
    """Base event class"""

    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    timestamp: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc)
    )
    reporter: str = DEFAULT_EVENT_REPORTER
    category: str
    description: str
    data: dict = Field(default_factory=dict)
    priority: EventPriority
    system_id: Optional[str] = None

    @property
    def occurrences(self) -> list[datetime.datetime]:
        """Timestamps of each occurrence represented by this event.

        Grouped events (those with ``data["timestamps"]``) return one parsed
        datetime per recorded occurrence.  Ungrouped events with a single
        ``data["timestamp"]`` return that value.  All other events fall back to
        ``[self.timestamp]`` (the moment the Event object was created).

        Returns:
            list[datetime.datetime]: One entry per occurrence, oldest first
                when the analyzer preserves order.
        """
        raw_list = self.data.get("timestamps")
        if isinstance(raw_list, list) and raw_list:
            parsed = []
            for ts in raw_list:
                if isinstance(ts, datetime.datetime):
                    parsed.append(ts)
                elif isinstance(ts, str):
                    try:
                        parsed.append(
                            datetime.datetime.fromisoformat(
                                ts.replace(",", ".").replace("Z", "+00:00")
                            )
                        )
                    except (ValueError, TypeError):
                        continue
            if parsed:
                return parsed

        raw_single = self.data.get("timestamp")
        if raw_single is not None:
            if isinstance(raw_single, datetime.datetime):
                return [raw_single]
            if isinstance(raw_single, str):
                try:
                    return [
                        datetime.datetime.fromisoformat(
                            raw_single.replace(",", ".").replace("Z", "+00:00")
                        )
                    ]
                except (ValueError, TypeError):
                    pass

        return [self.timestamp]

    @field_validator("timestamp")
    @classmethod
    def validate_timestamp(cls, timestamp: datetime.datetime) -> datetime.datetime:
        """validate timestamp, will convert to utc timezone as long as input is timezone aware
        Args:
            timestamp (datetime): datetime object
        Raises:
            ValueError: if value is not a datetime object
            ValueError: if value is not timezone aware
        Returns:
            datetime: validated datetime
        """

        if timestamp.tzinfo is None or timestamp.tzinfo.utcoffset(timestamp) is None:
            raise ValueError("datetime must be timezone aware")

        utc_offset = timestamp.utcoffset()
        if utc_offset is not None and utc_offset.total_seconds() != 0:
            timestamp = timestamp.astimezone(datetime.timezone.utc)

        return timestamp

    @field_validator("category", mode="before")
    @classmethod
    def validate_category(cls, category: Optional[Union[str, Enum]]) -> str:
        """ensure category is has consistent formatting
        Args:
            category (str | Enum): category string
        Returns:
            str: formatted category string
        """
        if isinstance(category, Enum):
            category = category.value

        category = str(category).strip().upper()
        category = re.sub(r"[\s-]", "_", category)
        return category

    @field_validator("priority", mode="before")
    @classmethod
    def validate_priority(cls, priority: Union[str, int, EventPriority]) -> EventPriority:
        """Allow priority via :class:`EventPriority`, name string, or integer value.

        Integer values use :class:`~enum.IntEnum` construction (same numeric scale as
        ``EventPriority``). Values outside the enum (e.g. foreign severity codes) map
        to :attr:`EventPriority.ERROR`. Booleans are rejected (``bool`` is a subclass
        of ``int`` in Python).

        Args:
            priority: Enum, member name, or integer severity.

        Raises:
            ValueError: if *priority* is a boolean or an invalid string name.

        Returns:
            Resolved :class:`EventPriority`.
        """
        if type(priority) is bool:
            raise ValueError("priority must not be a boolean")
        if isinstance(priority, int):
            try:
                return cast(EventPriority, EventPriority(priority))
            except ValueError:
                return EventPriority.ERROR
        if isinstance(priority, str):
            try:
                return getattr(EventPriority, priority.upper())
            except AttributeError as e:
                raise ValueError(
                    f"priority must be one of {[p.name for p in EventPriority]}"
                ) from e
        if isinstance(priority, EventPriority):
            return priority
        raise ValueError(
            "priority must be an EventPriority, its name as a string, or an int "
            "(unknown ints map to ERROR)"
        )

    @field_serializer("priority")
    def serialize_priority(self, priority: EventPriority, _info) -> str:
        """Use priority name when serializing events
        Args:
            priority (EventPriority): priority enum
        Returns:
            str: priority name string
        """
        return priority.name

    @field_serializer("data")
    def serialize_data(self, data: dict, _info) -> dict:
        """Ensure data is JSON-serializable (e.g. convert nested exceptions to str)."""
        return _data_to_json_safe(data)

    @field_validator("data")
    @classmethod
    def validate_data(cls, data: dict) -> dict:
        """Ensure data is below 100KB
        Args:
            data (dict): data input
        Raises:
            ValueError: When data is above 100KB in size
        Returns:
            dict: data output
        """
        # Use the same serialization that will happen during model_dump()
        json_safe_data = _data_to_json_safe(data)
        if len(str(json_safe_data).encode("utf-8")) >= (1024 * 100):
            raise ValueError("Data must be below 100KB in size")
        return data

    @field_validator("description")
    @classmethod
    def validate_description(cls, desc: str) -> str:
        """Ensure description is below 2KB
        Args:
            desc (str): description input
        Raises:
            ValueError: When desc is above 2KB in size
        Returns:
            str: desc output
        """
        if len(desc.encode("utf-8")) >= 1024 * 2:
            raise ValueError("Description must be below 2KB in size")
        return desc

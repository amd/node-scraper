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
import os
from datetime import datetime, timezone
from typing import Optional, Union

from pydantic import AwareDatetime, ConfigDict, Field, field_validator

from nodescraper.models import DataModel


class JournalJsonEntry(DataModel):
    """Data model for journalctl json log entry"""

    model_config = ConfigDict(populate_by_name=True, extra="allow")  # allow extra fields
    TRANSPORT: Optional[str] = Field(None, alias="_TRANSPORT")
    MACHINE_ID: Optional[str] = Field(None, alias="_MACHINE_ID")
    HOSTNAME: Optional[str] = Field(None, alias="_HOSTNAME")
    SYSLOG_IDENTIFIER: Optional[str] = Field(None, alias="SYSLOG_IDENTIFIER")
    CURSOR: Optional[str] = Field(None, alias="__CURSOR")
    SYSLOG_FACILITY: Optional[int] = Field(None, alias="SYSLOG_FACILITY")
    SOURCE_REALTIME_TIMESTAMP: Optional[AwareDatetime] = Field(
        None, alias="_SOURCE_REALTIME_TIMESTAMP"
    )
    REALTIME_TIMESTAMP: Optional[AwareDatetime] = Field(None, alias="__REALTIME_TIMESTAMP")
    PRIORITY: int = Field(default=7, alias="PRIORITY")  # Default to DEBUG (7) if not present
    BOOT_ID: Optional[str] = Field(None, alias="_BOOT_ID")
    SOURCE_MONOTONIC_TIMESTAMP: Optional[float] = Field(None, alias="_SOURCE_MONOTONIC_TIMESTAMP")
    MONOTONIC_TIMESTAMP: Optional[float] = Field(None, alias="__MONOTONIC_TIMESTAMP")
    MESSAGE: str = Field(default="", alias="MESSAGE")

    @field_validator("SOURCE_REALTIME_TIMESTAMP", "REALTIME_TIMESTAMP", mode="before")
    @classmethod
    def validate_realtime_timestamp(cls, v):
        """Return a UTC datetime."""
        if v is None:
            return None

        if isinstance(v, datetime):
            parsed = v
        else:
            try:
                parsed = datetime.fromisoformat(str(v))
            except ValueError:
                return datetime.fromtimestamp(float(v) / 1e6, tz=timezone.utc)

        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @field_validator("SOURCE_MONOTONIC_TIMESTAMP", mode="before")
    @classmethod
    def validate_source_monotonic_timestamp(cls, v):
        if v is None:
            return None
        return float(v)

    @field_validator("MONOTONIC_TIMESTAMP", mode="before")
    @classmethod
    def validate_monotonic_timestamp(cls, v):
        if v is None:
            return None
        return float(v)

    @field_validator("PRIORITY", mode="before")
    @classmethod
    def validate_priority(cls, v):
        priority_map = {
            "EMERG": 0,
            "ALERT": 1,
            "CRIT": 2,
            "ERR": 3,
            "WARNING": 4,
            "NOTICE": 5,
            "INFO": 6,
            "DEBUG": 7,
        }
        if isinstance(v, str):
            return priority_map.get(v.upper(), 7)  # Default to DEBUG if unknown
        return int(v)

    @field_validator("SYSLOG_FACILITY", mode="before")
    @classmethod
    def validate_syslog_facility(cls, v):
        if v is None:
            return None
        return int(v)

    @field_validator("MESSAGE", mode="before")
    @classmethod
    def validate_message(cls, v):
        """Convert MESSAGE to text, including journald's JSON byte-array form."""

        def to_text(item) -> str:
            if item is None:
                return ""
            if isinstance(item, list):
                return bytes(item).decode("utf-8", errors="replace")
            return str(item)

        if isinstance(v, list) and not all(isinstance(b, int) for b in v):
            return " ".join(to_text(item) for item in v)
        return to_text(v)


def _journal_filename(label: str) -> str:
    """Build the log file name for one boot offset.

    Args:
        label: Boot offset such as 0 or -1.

    Returns:
        journal_plus_<digits>.log for positive offsets, journal_<digits>.log for
        nonpositive offsets, or journal.log for a non-offset label.
    """
    digits = label.lstrip("-")
    if digits.isdigit():
        if not label.startswith("-") and int(digits) > 0:
            return f"journal_plus_{digits}.log"
        return f"journal_{digits}.log"
    return "journal.log"


def _write_journal_file(log_path: str, filename: str, contents: str) -> None:
    """Write one journal text file.

    Args:
        log_path: Directory for the log file.
        filename: File name inside that directory.
        contents: Journal text.

    Returns:
        None
    """
    with open(os.path.join(log_path, filename), "w", encoding="utf-8") as log_filename:
        log_filename.write(contents)


class JournalData(DataModel):
    """Data model for journal logs"""

    journal_log: str
    journal_logs: dict[str, str] = Field(default_factory=dict)
    journal_content_json: list[JournalJsonEntry] = Field(default_factory=list)

    def log_model(self, log_path: str):
        """Write each collected boot to its own file, plus the full model when several boots were collected.

        Args:
            log_path: Directory for the log files.

        Returns:
            None
        """
        if len(self.journal_logs) > 1:
            super().log_model(log_path)
            for label, contents in self.journal_logs.items():
                _write_journal_file(log_path, _journal_filename(label), contents)
            return
        contents = next(iter(self.journal_logs.values()), self.journal_log)
        _write_journal_file(log_path, "journal.log", contents)

    @classmethod
    def import_model(cls, model_input: Union[str, dict]) -> "JournalData":
        """Load journal data from a file path or dict.

        Args:
            model_input: Path to journal.log file, or dict of field values.

        Returns:
            JournalData: Loaded journal data instance.
        """
        if isinstance(model_input, dict):
            return cls(**model_input)
        if isinstance(model_input, str):
            with open(model_input, "r", encoding="utf-8") as f:
                return cls(journal_log=f.read(), journal_content_json=[])
        raise ValueError("Invalid input for journal data")

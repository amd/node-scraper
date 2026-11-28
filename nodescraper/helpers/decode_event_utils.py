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
"""Helpers for reading decoded hardware error events, shared by the plugins that decode them."""

from typing import Any, Optional

from nodescraper.enums import EventPriority

SEVERITY_PRIORITY = {
    "fatal": EventPriority.CRITICAL,
    "uncorrected": EventPriority.ERROR,
    "uncorrectable": EventPriority.ERROR,
    "non_fatal": EventPriority.ERROR,
    "recoverable": EventPriority.ERROR,
    "deferred": EventPriority.ERROR,
    "fail_to_init": EventPriority.ERROR,
    "corrected": EventPriority.WARNING,
    "correctable": EventPriority.WARNING,
    "informational": EventPriority.INFO,
}


def normalize_severity(severity: str) -> str:
    """Put a decoded event's severity string into the form used as a SEVERITY_PRIORITY key.

    Args:
        severity: Severity text from a decoded event, such as "Non-Fatal" or "Corrected".

    Returns:
        The severity in lower case with spaces and dashes replaced by underscores.
    """
    return "_".join(severity.strip().lower().replace("-", " ").split())


def severity_priority(severity: str) -> EventPriority:
    """Map a decoded event's severity string to an event priority.

    Args:
        severity: Severity text from a decoded event.

    Returns:
        The event priority for that severity, WARNING when the severity is not recognised.
    """
    return SEVERITY_PRIORITY.get(normalize_severity(severity), EventPriority.WARNING)


def _severity_of(entry: Any) -> Optional[str]:
    """Read the severity from one event report or metadata entry.

    Args:
        entry: An event_report or metadata object from a decoded event.

    Returns:
        The severity text, or None when the entry has none. Newer decoder schemas write
        ``severity``; older schemas and some decoders write ``error_severity``.
    """
    if not isinstance(entry, dict):
        return None
    for key in ("severity", "error_severity"):
        if entry.get(key):
            return str(entry[key])
    return None


def event_severities(event: dict[str, Any]) -> list[str]:
    """Collect the severities reported for one decoded event.

    Args:
        event: One item from the ``events`` list of a decode result.

    Returns:
        The severities from event_report, which may be one report or a list of reports. When
        none is found there, the section descriptor severity in metadata is used.
    """
    report = event.get("event_report")
    entries = report if isinstance(report, list) else [report]
    found = [severity for severity in (_severity_of(entry) for entry in entries) if severity]
    if not found:
        metadata_severity = _severity_of(event.get("metadata"))
        if metadata_severity:
            found.append(metadata_severity)
    return found


def event_severity_text(event: dict[str, Any]) -> Optional[str]:
    """Join the severities reported for one decoded event into one string.

    Args:
        event: One item from the ``events`` list of a decode result.

    Returns:
        The severities separated by " | ", or None when the event reports none.
    """
    severities = event_severities(event)
    return " | ".join(severities) if severities else None


def event_priority(event: dict[str, Any]) -> EventPriority:
    """Choose the event priority for one decoded event.

    Args:
        event: One item from the ``events`` list of a decode result.

    Returns:
        ERROR for a record the decoder flagged as corrupted, otherwise the highest priority among the
        event's severities, and WARNING when it reports no severity.
    """
    if (event.get("validation") or {}).get("corrupted"):
        return EventPriority.ERROR
    priorities = [severity_priority(severity) for severity in event_severities(event)]
    return max(priorities) if priorities else EventPriority.WARNING


def event_description(event: dict[str, Any], default: str = "Decoded event") -> str:
    """Pick a short description for one decoded event.

    Args:
        event: One item from the ``events`` list of a decode result.
        default: Text to use when the event has no description of its own.

    Returns:
        The error type, error description or name from the event report, which may be one
        report or a list of reports, falling back to the event class in metadata and then to
        default. With a list, the first report that has a description is used.
    """
    report = event.get("event_report")
    reports = report if isinstance(report, list) else [report]
    for entry in reports:
        if not isinstance(entry, dict):
            continue
        for key in ("error_type", "error_description", "name"):
            if entry.get(key):
                return str(entry[key])
    return str((event.get("metadata") or {}).get("event_class") or default)


def first_afid(decoded: dict[str, Any]) -> Optional[int]:
    """Return the first AFID in a decode result.

    Args:
        decoded: A decode result, or a single event from one.

    Returns:
        The first AFID from the first event that reports any, or None when the decoder
        reported none.
    """
    events = decoded.get("events") or [decoded]
    for event in events:
        if not isinstance(event, dict):
            continue
        afids = (event.get("analysis") or {}).get("afid") or []
        if afids:
            return afids[0]
    return None

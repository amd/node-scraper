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
import re
import unicodedata
from datetime import datetime
from typing import Any, Optional

from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.interfaces import DataAnalyzer
from nodescraper.models import TaskResult

from .analyzer_args import BmcFruAnalyzerArgs, FruFinding
from .fru_data import (
    FRU_FIELDS,
    BmcFruDataModel,
    FruRecord,
    bounded_event_data,
    bounded_event_description,
)
from .fru_parser import normalize_key

_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%a %b %d %H:%M:%S %Y")


def _field_value(record: FruRecord, field: str) -> Optional[str]:
    """Look up a normalized field first, then an original key (exact, then normalized)."""
    if field in FRU_FIELDS:
        return getattr(record, field)
    if field in record.fields:
        value = record.fields[field]
        return None if value is None else str(value)
    wanted = normalize_key(field)
    for key, value in record.fields.items():
        if normalize_key(key) == wanted:
            return None if value is None else str(value)
    return None


def _parse_date(value: str) -> Optional[datetime]:
    text = value.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _is_corrupt(value: str) -> bool:
    """A value is corrupted when it contains a control character (Unicode category "Cc": the
    ASCII C0 controls, DEL, and the C1 controls, none of which are printable text) or the
    Unicode replacement character U+FFFD (left behind when invalid bytes were decoded as UTF-8
    with errors replaced) -- both are reliable signs of a truncated or garbled read, never
    legitimate FRU content. The Redfish spec allows any valid UTF-8 string, so an ordinary
    non-ASCII character (an accented letter, CJK text, ...) must never be flagged on its own.
    """
    return any(ch == "\ufffd" or unicodedata.category(ch) == "Cc" for ch in value)


_ASSEMBLY_ENTRY_RE = re.compile(r"/Assembly#/(?:Assemblies|Members)/(\d+)$", re.IGNORECASE)
_ASSEMBLY_SUFFIX_RE = re.compile(r"/Assembly$", re.IGNORECASE)


def _owning_resource(source_uri: str) -> str:
    """Return the resource path that 'owns' a record, collapsing a resource and its own
    nested, whole /Assembly sub-resource (or its entry 0, which conventionally describes the
    resource itself) to the same owner -- same physical unit reported twice. Every other
    /Assembly entry index addresses a distinct physical sub-component and keeps its own
    identity, both from the parent and from sibling entries.
    """
    entry_match = _ASSEMBLY_ENTRY_RE.search(source_uri)
    if entry_match:
        if entry_match.group(1) == "0":
            return source_uri[: entry_match.start()]
        return source_uri
    return _ASSEMBLY_SUFFIX_RE.sub("", source_uri)


class BmcFruAnalyzer(DataAnalyzer[BmcFruDataModel, BmcFruAnalyzerArgs]):
    """Reports blank, incomplete, misaligned, corrupted and duplicated FRU records."""

    DATA_MODEL = BmcFruDataModel

    DOCUMENTATION_ANALYSIS_ITEMS: tuple[str, ...] = (
        "Blank FRU: every identity field is empty, a placeholder, or an erased-EEPROM pattern.",
        "Missing required field on a record that is otherwise populated.",
        "Misaligned FRU: a field does not fully match the user-supplied regex in analysis_args.expectations.",
        "Corrupted field: a control character or the Unicode replacement character (U+FFFD) in "
        "a string field; valid non-ASCII UTF-8 content is never flagged.",
        "Duplicate serial number across records from different owning resources. A resource and "
        "its own nested /Assembly sub-resource (same physical unit reported twice) are not "
        "counted as a duplicate against each other.",
        "Production date older than analysis_args.min_production_date, and too few records.",
        "Each finding can carry a user-supplied AFID from analysis_args.afids.",
    )

    def _is_blank(self, value: Optional[str], args: BmcFruAnalyzerArgs) -> bool:
        if value is None:
            return True
        text = value.strip()
        if text.lower() in {v.strip().lower() for v in args.blank_values}:
            return True
        return any(re.fullmatch(p, text) for p in args.blank_patterns)

    def analyze_data(
        self, data: BmcFruDataModel, args: Optional[BmcFruAnalyzerArgs] = None
    ) -> TaskResult:
        """Run every enabled FRU check and log one event per finding."""
        args = args or BmcFruAnalyzerArgs()
        afids = args.afids
        findings: list[dict[str, Any]] = []

        def add(finding: FruFinding, description: str, **info: Any) -> None:
            entry: dict[str, Any] = {"finding": finding.value, **info}
            if finding.value in afids:
                entry["afid"] = afids[finding.value]
            findings.append(entry)
            # entry (above) keeps the full values; the event only gets a bounded preview so a
            # long BMC-provided name, corrupted value, or large duplicate-URI group can never
            # raise Event's size validation error and abort the rest of the analysis.
            self._log_event(
                category=EventCategory.PLATFORM,
                description=bounded_event_description(description),
                data=bounded_event_data(entry),
                priority=EventPriority.ERROR,
                console_log=True,
            )

        min_date = None
        if args.min_production_date:
            min_date = _parse_date(args.min_production_date)
            if min_date is None:
                self.result.status = ExecutionStatus.ERROR
                self.result.message = f"Invalid min_production_date {args.min_production_date!r}"
                return self.result

        if args.min_records and len(data.records) < args.min_records:
            add(
                FruFinding.TOO_FEW_RECORDS,
                f"Expected at least {args.min_records} FRU record(s), found {len(data.records)}",
                expected_min=args.min_records,
                actual=len(data.records),
            )

        serials: dict[str, dict[str, list[str]]] = {}
        for record in data.records:
            label = record.name or record.source_uri
            where = {"source_uri": record.source_uri, "name": record.name}

            identity = [_field_value(record, f) for f in args.identity_fields]
            if args.identity_fields and all(self._is_blank(v, args) for v in identity):
                add(FruFinding.BLANK_FRU, f"FRU is blank: {label}", **where)
                continue

            for field in args.required_fields:
                if self._is_blank(_field_value(record, field), args):
                    add(
                        FruFinding.MISSING_REQUIRED_FIELD,
                        f"FRU {label} is missing required field {field}",
                        field=field,
                        **where,
                    )

            for selector, field_patterns in args.expectations.items():
                if selector != "*" and not (
                    re.search(selector, record.name or "") or re.search(selector, record.source_uri)
                ):
                    continue
                for field, pattern in field_patterns.items():
                    value = _field_value(record, field)
                    if value is None or not re.fullmatch(pattern, value):
                        add(
                            FruFinding.FIELD_MISMATCH,
                            f"FRU {label} field {field} does not match expected pattern",
                            field=field,
                            expected_pattern=pattern,
                            actual=value,
                            **where,
                        )

            if args.check_corruption:
                for key, value in record.fields.items():
                    if isinstance(value, str) and _is_corrupt(value):
                        add(
                            FruFinding.CORRUPTED_FIELD,
                            f"FRU {label} field {key} contains invalid characters",
                            field=key,
                            actual=value,
                            **where,
                        )

            if min_date is not None and record.production_date:
                parsed = _parse_date(record.production_date)
                if parsed is not None and parsed < min_date:
                    add(
                        FruFinding.PRODUCTION_DATE_TOO_OLD,
                        f"FRU {label} production date is older than {args.min_production_date}",
                        production_date=record.production_date,
                        min_production_date=args.min_production_date,
                        **where,
                    )

            if args.check_duplicate_serials and not self._is_blank(record.serial_number, args):
                serial = str(record.serial_number).strip()
                owner = _owning_resource(record.source_uri)
                serials.setdefault(serial, {}).setdefault(owner, []).append(record.source_uri)

        for serial, by_owner in serials.items():
            if len(by_owner) > 1:
                uris = [uri for uri_list in by_owner.values() for uri in uri_list]
                add(
                    FruFinding.DUPLICATE_SERIAL,
                    f"Serial number {serial} appears on {len(uris)} FRU records",
                    serial_number=serial,
                    source_uris=uris,
                )

        if findings:
            self.result.status = ExecutionStatus.ERROR
            self.result.message = f"{len(findings)} FRU finding(s)"
        else:
            self.result.status = ExecutionStatus.OK
            self.result.message = f"All {len(data.records)} FRU record(s) passed checks"
        return self.result

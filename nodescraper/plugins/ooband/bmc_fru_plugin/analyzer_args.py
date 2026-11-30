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
from enum import Enum
from typing import Optional, Union

from pydantic import Field, field_validator

from nodescraper.models import AnalyzerArgs


class FruFinding(str, Enum):
    """Finding types the FRU analyzer can report; also the keys accepted by ``afids``."""

    BLANK_FRU = "blank_fru"
    MISSING_REQUIRED_FIELD = "missing_required_field"
    FIELD_MISMATCH = "field_mismatch"
    CORRUPTED_FIELD = "corrupted_field"
    DUPLICATE_SERIAL = "duplicate_serial"
    PRODUCTION_DATE_TOO_OLD = "production_date_too_old"
    TOO_FEW_RECORDS = "too_few_records"


def _check_patterns(patterns: list[str]) -> None:
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"Invalid regular expression {pattern!r}: {exc}") from exc


class BmcFruAnalyzerArgs(AnalyzerArgs):
    """Analyzer args for FRU checks.

    identity_fields / blank_values / blank_patterns ship with sensible defaults below so basic
    blank-FRU checks work out of the box. required_fields defaults to empty (no field is
    required unless the user opts in), and nothing platform- or vendor-specific is built in:
    part numbers, vendor names, serial formats, field-match regexes (expectations) and AFIDs are
    never hardcoded and must be supplied by the user.
    """

    identity_fields: list[str] = Field(
        default_factory=lambda: [
            "part_number",
            "serial_number",
            "manufacturer",
            "model",
            "production_date",
        ],
        description="A record is a blank FRU when every one of these fields is empty or a placeholder.",
    )
    required_fields: list[str] = Field(
        default_factory=list,
        description="Fields that must be non-blank on a record that is not already reported as a blank FRU.",
    )
    blank_values: list[str] = Field(
        default_factory=lambda: [
            "",
            "n/a",
            "na",
            "none",
            "null",
            "unknown",
            "undefined",
            "tbd",
            "not specified",
        ],
        description="Case-insensitive values (after stripping whitespace) treated as blank.",
    )
    blank_patterns: list[str] = Field(
        default_factory=lambda: [r"[0\-\s]+", r"(0x)?0+", r"(0x)?[fF]+"],
        description=(
            "Regexes (full match) for values treated as blank, by default all-zero or all-0xFF "
            "content as left by an erased or unprogrammed FRU."
        ),
    )
    expectations: dict[str, dict[str, str]] = Field(
        default_factory=dict,
        description=(
            "Map: record selector -> { field: regex }. The selector is a regex searched in the record "
            "name and source URI; use `*` to select every record. A record whose field does not fully "
            "match the regex is reported as a field mismatch (misaligned FRU). Field names are the "
            "normalized names (part_number, serial_number, manufacturer, model, version, "
            "production_date, spare_part_number, sku, name) or any original key of the entry. "
            'Example: { "*": { "serial_number": "[A-Z0-9]{10,}" } }.'
        ),
    )
    min_production_date: Optional[str] = Field(
        default=None,
        description="ISO date (YYYY-MM-DD). A parseable production_date older than this is reported.",
    )
    check_corruption: bool = Field(
        default=True,
        description=(
            "Report string fields that contain a control character or the Unicode replacement "
            "character (U+FFFD, left behind when invalid bytes were decoded as UTF-8). The "
            "Redfish spec allows any valid UTF-8 content in a string field, so legitimate "
            "non-ASCII text (accented letters, CJK, ...) is never flagged on its own."
        ),
    )
    check_duplicate_serials: bool = Field(
        default=True,
        description="Report non-blank serial numbers that appear on more than one record.",
    )
    min_records: int = Field(
        default=0,
        ge=0,
        description="Minimum number of FRU records expected from the collected endpoints (0 = no check).",
    )
    afids: dict[str, Union[int, str]] = Field(
        default_factory=dict,
        description=(
            "Map: finding type (blank_fru, missing_required_field, field_mismatch, corrupted_field, "
            "duplicate_serial, production_date_too_old, too_few_records) -> AFID attached to the "
            "event data for that finding. No AFIDs are built in."
        ),
    )

    @field_validator("blank_patterns")
    @classmethod
    def _validate_blank_patterns(cls, v: list[str]) -> list[str]:
        _check_patterns(v)
        return v

    @field_validator("expectations")
    @classmethod
    def _validate_expectations(cls, v: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        for selector, field_patterns in v.items():
            if selector != "*":
                _check_patterns([selector])
            _check_patterns(list(field_patterns.values()))
        return v

    @field_validator("afids")
    @classmethod
    def _validate_afids(cls, v: dict[str, Union[int, str]]) -> dict[str, Union[int, str]]:
        valid = {f.value for f in FruFinding}
        unknown = sorted(set(v) - valid)
        if unknown:
            raise ValueError(f"Unknown finding type(s) in afids: {unknown}; valid: {sorted(valid)}")
        return v

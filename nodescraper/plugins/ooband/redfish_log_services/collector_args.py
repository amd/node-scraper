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
from typing import Optional

from pydantic import Field, field_validator

from nodescraper.models import CollectorArgs


class LogServicesCollectorArgs(CollectorArgs):
    """Configuration for discovering and reading Redfish LogServices."""

    service_selectors: list[str] = Field(
        default_factory=lambda: ["*"],
        description=(
            "Case-insensitive glob patterns matched against discovered LogService Id values. "
            "Every selector is required; an unmatched selector produces a warning."
        ),
    )
    service_paths: list[str] = Field(
        default_factory=list,
        description="Explicit LogService paths to collect in addition to discovered selector matches.",
    )
    max_entries: Optional[int] = Field(
        default=None,
        ge=1,
        description=(
            "Retain only the newest N typed entries per service after all pages are fetched. "
            "Raw page artifacts are still preserved."
        ),
    )
    max_pages: int = Field(
        default=100,
        ge=1,
        le=10000,
        description="Safety cap on the number of $skip pages requested per service.",
    )
    max_reference_reads: int = Field(
        default=1000,
        ge=1,
        description=(
            "Safety cap on single-entry GET requests per service when an Entries collection "
            "lists only @odata.id references. Entries past the cap are counted as unresolved."
        ),
    )

    @field_validator("service_selectors", "service_paths")
    @classmethod
    def _strip_nonempty(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip().strip("/") for value in values if value.strip().strip("/")]
        if len(cleaned) != len(values):
            raise ValueError("values must not be empty")
        return cleaned

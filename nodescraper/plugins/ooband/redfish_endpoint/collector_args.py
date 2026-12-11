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
from pydantic import Field, field_validator

from nodescraper.models import CollectorArgs

from .known_defect import KnownDefect


class RedfishEndpointCollectorArgs(CollectorArgs):
    """Collection args: uris to GET (or discover from tree), optional concurrency and tree discovery."""

    uris: list[str] = Field(
        default_factory=list,
        description="Redfish URIs to GET. Ignored when discover_tree is True.",
    )
    discover_tree: bool = Field(
        default=False,
        description="If True, discover endpoints from the BMC Redfish tree (service root and links) instead of using uris.",
    )
    tree_max_depth: int = Field(
        default=2,
        ge=1,
        le=20,
        description="When discover_tree is True: max traversal depth (1=service root only, 2=root + collections, 3=+ members).",
    )
    tree_max_endpoints: int = Field(
        default=0,
        ge=0,
        le=10_000,
        description="When discover_tree is True: max endpoints to discover (0=no limit).",
    )
    tree_max_collection_pages: int = Field(
        default=1,
        ge=1,
        le=10_000,
        description="When discover_tree is True: max pages to collect for each paginated collection.",
    )
    tree_max_log_entry_members: int = Field(
        default=0,
        ge=0,
        le=10_000,
        description=(
            "When discover_tree is True: max individual LogService entries to collect per collection. "
            "Zero keeps every referenced entry within the depth limit."
        ),
    )
    max_workers: int = Field(
        default=1,
        ge=1,
        le=32,
        description="Max concurrent GETs (1=sequential). Use >1 for async endpoint fetches.",
    )
    follow_next_link: bool = Field(
        default=False,
        description=(
            "If True, follow Redfish Members collection OData nextLink pagination for each URI "
            "and merge all pages into a single response."
        ),
    )
    max_pages: int = Field(
        default=200,
        ge=1,
        le=10_000,  # Some arbitrary value - may need to be revisited
        description="When follow_next_link is True: safety cap on the number of pages to follow per URI (default 200).",
    )

    known_defects: list[KnownDefect] = Field(
        default_factory=list,
        description=(
            "HTTP statuses that stay a warning instead of a collection failure. "
            "Each entry needs uri and http_status. "
            "A requested URI that returns HTTP 500 is always logged as a warning event."
        ),
    )

    clear_log_uris: list[str] = Field(
        default_factory=list,
        description=(
            "Redfish LogService.ClearLog action URIs to POST {} to after successful collection. "
            "Each URI is posted with an empty JSON body. "
            "Requires system_interaction_level >= INTERACTIVE."
        ),
    )

    @field_validator("uris", mode="before")
    @classmethod
    def strip_uris(cls, v: list[str]) -> list[str]:
        """Strip whitespace from each URI in the list."""
        if not v:
            return v
        return [str(uri).strip() for uri in v]

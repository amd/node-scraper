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
from typing import Optional

from pydantic import Field, field_validator

from nodescraper.models import CollectorArgs


class BmcFruCollectorArgs(CollectorArgs):
    """Collection args: the Redfish URIs that hold FRU / assembly data (no built-in defaults)."""

    uris: list[str] = Field(
        default_factory=list,
        description=(
            "Redfish URIs to GET that expose FRU or assembly data, for example an Assembly resource "
            "or a FRU device collection. No endpoints are built in; every URI comes from this list."
        ),
    )
    expand_members: bool = Field(
        default=True,
        description=(
            "If True, GET each collection member that is only an @odata.id reference so that "
            "per-device FRU data is collected, up to max_expanded_members."
        ),
    )
    max_expanded_members: int = Field(
        default=256,
        ge=0,
        le=10_000,
        description="When expand_members is True: safety cap on the number of member GETs per run.",
    )
    max_pages: int = Field(
        default=200,
        ge=1,
        le=10_000,
        description=(
            "Safety cap on the number of Members@odata.nextLink continuation pages merged per "
            "collection GET (including the first page), so a paginated collection is not "
            "truncated to its first page. Applies to uris, expand_members and auto_discover."
        ),
    )
    auto_discover: bool = Field(
        default=False,
        description=(
            "If True, in addition to uris, walk the fixed set of standard Redfish schema paths "
            "in fru_templates.ASSEMBLY_TEMPLATES (for example Systems/{id}/Processors/{id}/"
            "Assembly or Chassis/{id}/PowerSubsystem/PowerSupplies/{id}/Assembly) starting at "
            "discovery_roots, enumerating each collection along the way to find real instance "
            "IDs. Only standard, publicly documented DMTF Redfish schema paths are tried; no "
            "vendor- or customer-specific endpoints are built in. Combine with uris to add "
            "endpoints the walk would not reach on a given platform."
        ),
    )
    discovery_roots: list[str] = Field(
        default_factory=list,
        description=(
            "Redfish resources that auto_discover starts walking from. Empty (the default) uses "
            "the active connection's Redfish service root. Override to narrow or redirect the "
            "walk (for example to a single Chassis instance)."
        ),
    )
    max_discovery_requests: int = Field(
        default=1000,
        ge=0,
        le=20_000,
        description=(
            "Safety cap on the total number of GET requests auto_discover issues while walking "
            "the resource graph."
        ),
    )
    max_discovery_depth: int = Field(
        default=10,
        ge=0,
        le=20,
        description=(
            "Safety cap on how many nested collection levels (for example Chassis -> "
            "ThermalEquipment/CDUs -> Reservoirs -> Filters) auto_discover follows away from a "
            "discovery root. The fixed ASSEMBLY_TEMPLATES set never nests more than a handful "
            "of levels deep, so this cap is a pure safety backstop and is not expected to bind "
            "with the default."
        ),
    )
    expand_collections: Optional[bool] = Field(
        default=None,
        description=(
            "Whether auto_discover appends a Redfish $expand query to each collection GET so "
            "members are returned inline, avoiding one extra GET per discovered member. True "
            "forces it on (using expand_query, or a '$expand=.($levels=1)' default). False "
            "always disables it. None (default) auto-detects support from the service root's "
            "ProtocolFeaturesSupported.ExpandQuery and only uses it if advertised. Regardless of "
            "this setting, a collection GET that fails or is rejected with $expand (status 400, "
            "403, 404, 405, 500, or 501) is retried once as a plain GET, and $expand is not "
            "attempted again for the rest of the run."
        ),
    )
    expand_query: Optional[str] = Field(
        default=None,
        description=(
            "Override the exact $expand query fragment auto_discover appends to collection GETs "
            "(for example '$expand=.($levels=1)' or '$expand=*'). When unset, a fragment is "
            "derived from the service root's advertised ExpandQuery capabilities (preferring the "
            "no-links '.' token over '*') when expand_collections allows it."
        ),
    )

    @field_validator("uris", "discovery_roots", mode="before")
    @classmethod
    def strip_uris(cls, v: list[str]) -> list[str]:
        """Strip whitespace from each URI in the list."""
        if not v:
            return v
        return [str(uri).strip() for uri in v]

    @field_validator("expand_query")
    @classmethod
    def validate_expand_query(cls, v: Optional[str]) -> Optional[str]:
        """Require the literal '$expand=' query fragment so a malformed override fails fast
        instead of silently being appended as a useless query parameter.
        """
        if v is not None and not v.strip().startswith("$expand="):
            raise ValueError("expand_query must start with '$expand='")
        return v

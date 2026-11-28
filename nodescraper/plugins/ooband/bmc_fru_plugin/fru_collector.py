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

from requests.status_codes import codes

from nodescraper.base import RedfishDataCollector
from nodescraper.connection.redfish import (
    normalize_redfish_path,
    reference_members,
)
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.models import TaskResult

from .collector_args import BmcFruCollectorArgs
from .fru_data import (
    BmcFruDataModel,
    FruRecord,
    bounded_event_data,
    bounded_event_description,
)
from .fru_parser import extract_fru_records
from .fru_templates import ASSEMBLY_TEMPLATE_TREE

# Collection GET status codes that mean the BMC rejected or mishandled a $expand query rather
# than a genuine resource failure: some BMCs advertise $expand support generically (via
# ProtocolFeaturesSupported.ExpandQuery) but reject it -- or mishandle the query string -- for
# particular endpoints. A collection GET that fails with one of these is retried once as a
# plain GET of the same path before being treated as a real failure.
_EXPAND_RETRY_STATUS_CODES: frozenset[int] = frozenset(
    {
        codes.bad_request,
        codes.forbidden,
        codes.not_found,
        codes.method_not_allowed,
        codes.internal_server_error,
        codes.not_implemented,
    }
)
_DEFAULT_EXPAND_QUERY = "$expand=.($levels=1)"
_DEFAULT_EXPAND_LEVELS = 1


def _detect_expand_query(features: Optional[dict]) -> Optional[str]:
    """Derive a $expand query fragment from ProtocolFeaturesSupported.ExpandQuery (DMTF Redfish
    ServiceRoot capability announcement).

    Prefers the 'NoLinks' token ('.') over 'ExpandAll' ('*'): '.' expands only the referenced
    resources needed to inline a collection's Members, while '*' also recursively expands every
    resource those members link to in turn, which costs the BMC more for no benefit here. A bare
    'Links' capability (expand only the Links section, never Members) is never useful for
    inlining collection members and is ignored. Returns None when neither token is advertised,
    so the caller falls back to one plain GET per discovered member.
    """
    if not isinstance(features, dict):
        return None
    expand = features.get("ExpandQuery")
    if not isinstance(expand, dict):
        return None
    if expand.get("NoLinks"):
        token = "."
    elif expand.get("ExpandAll"):
        token = "*"
    else:
        return None
    if expand.get("Levels"):
        max_levels = expand.get("MaxLevels")
        levels = _DEFAULT_EXPAND_LEVELS
        if isinstance(max_levels, int) and max_levels > 0:
            levels = min(levels, max_levels)
        return f"$expand={token}($levels={levels})"
    return f"$expand={token}"


class BmcFruCollector(RedfishDataCollector[BmcFruDataModel, BmcFruCollectorArgs]):
    """Collects FRU / assembly data from collection_args.uris and/or auto-discovery."""

    DATA_MODEL = BmcFruDataModel

    DOCUMENTATION_COLLECTION_ITEMS: tuple[str, ...] = (
        "Redfish GET: explicit paths from collection_args.uris (no endpoints are built in).",
        "Redfish GET of each collection member that is only an @odata.id reference, when expand_members is true.",
        "When auto_discover is true: Redfish GET walk of the fixed, standard DMTF Redfish schema "
        "paths in fru_templates.ASSEMBLY_TEMPLATES (for example Systems/{id}/Processors/{id}/"
        "Assembly), starting at collection_args.discovery_roots and enumerating each collection "
        "to discover real instance IDs, bounded by max_discovery_requests / max_discovery_depth. "
        "Only a discovered 'replaceable' resource's own body and its Assembly sub-resource (when "
        "present) are collected; collection bodies used only to enumerate instance IDs are not.",
        "Optionally appends a Redfish $expand query to discovery's collection GETs so members "
        "are returned inline (expand_collections / expand_query), auto-detected from the service "
        "root's ProtocolFeaturesSupported.ExpandQuery.",
        "Normalizes Assemblies / Members / single-resource bodies into FRU records "
        "(name, part number, serial number, manufacturer, model, version, production date).",
        "Every GET merges Members@odata.nextLink continuation pages, up to max_pages.",
    )

    _expand_resolved: bool = False
    _expand_query_resolved: Optional[str] = None

    def _resolve_expand_query(self, args: BmcFruCollectorArgs) -> tuple[Optional[str], int]:
        """Resolve, once per collect_data() call, the $expand query fragment discovery's
        collection GETs should use (or None to never use one). See
        BmcFruCollectorArgs.expand_collections / expand_query for the exact precedence.

        Returns (query_or_None, pages_used): pages_used accounts for the service-root GET this
        performs when auto-detecting support, so the caller can charge it against its own
        request budget.
        """
        if self._expand_resolved:
            return self._expand_query_resolved, 0
        self._expand_resolved = True
        if args.expand_collections is False:
            return None, 0
        if args.expand_query:
            self._expand_query_resolved = args.expand_query
            return self._expand_query_resolved, 0
        if args.expand_collections is True:
            self._expand_query_resolved = _DEFAULT_EXPAND_QUERY
            return self._expand_query_resolved, 0
        service_root, pages_used = self._get(self._default_discovery_root().rstrip("/"), quiet=True)
        features = service_root.get("ProtocolFeaturesSupported") if service_root else None
        self._expand_query_resolved = _detect_expand_query(features)
        return self._expand_query_resolved, pages_used

    def _get_collection(
        self, path: str, expand_query: Optional[str], max_pages: int
    ) -> tuple[Optional[dict], int]:
        """GET a discovery collection path, trying expand_query first (when set) and falling
        back to one plain GET of the same path if the BMC rejects or mishandles it (see
        _EXPAND_RETRY_STATUS_CODES).
        """
        if not expand_query:
            return self._get(path, quiet=True, max_pages=max_pages)
        res = self._run_redfish_get_paged(
            f"{path}?{expand_query}", max_pages=max_pages, log_artifact=True
        )
        if res.success and res.data is not None:
            return self._finalize_get(path, res, quiet=True)
        if res.status_code in _EXPAND_RETRY_STATUS_CODES:
            plain_body, plain_pages = self._get(path, quiet=True, max_pages=max_pages)
            return plain_body, res.pages_fetched + plain_pages
        return self._finalize_get(path, res, quiet=True)

    def _discover_assemblies(
        self,
        args: BmcFruCollectorArgs,
        responses: dict[str, dict],
        visited: set[str],
    ) -> None:
        """Walk fru_templates.ASSEMBLY_TEMPLATE_TREE from discovery_roots into ``responses``,
        using the generic RedfishDataCollector._walk_redfish_templates walk (shared with any
        other collector that wants to discover instances under its own fixed set of Redfish
        schema paths).

        Enumerates only the standard, publicly documented DMTF Redfish collections that can lead
        to a "replaceable" resource (Drives, Processors, PowerSupplies, Fans, CDUs, ...; see
        fru_templates.ASSEMBLY_TEMPLATES for the complete list). For every such resource instance
        found, both its own body (it may carry FRU fields -- PartNumber, SerialNumber, ... --
        directly, with or without a nested Assembly) and its Assembly sub-resource (when present)
        are fetched and stored into ``responses``. Collection bodies fetched only to enumerate
        instance IDs along the way (Chassis, Systems, ThermalEquipment, ...) are never stored, so
        FRU-record extraction downstream never runs over a purely navigational body. Bounded by
        max_discovery_requests (total GETs, charged per actual page fetched, not per call) and
        max_discovery_depth (nested collection levels from a root; the fixed template set never
        nests more than a handful of levels, so this is a pure safety backstop).
        """
        expand_query, pages_used = self._resolve_expand_query(args)
        # The service-root GET performed while resolving $expand support is charged against the
        # same total-request budget the walk itself enforces.
        remaining_requests = max(args.max_discovery_requests - pages_used, 0)

        def fetch_collection(path: str, remaining_budget: int) -> tuple[Optional[dict], int]:
            page_cap = min(self._max_pages, remaining_budget)
            return self._get_collection(path, expand_query, page_cap)

        def on_leaf(member_path: str, inline_body: Optional[dict], remaining_budget: int) -> int:
            pages_used = 0
            member_body = inline_body
            if member_body is None:
                member_body, fetched = self._get(member_path, quiet=True)
                pages_used += fetched
            if member_body is not None:
                responses[member_path] = member_body
            if remaining_budget - pages_used <= 0:
                self._collection_incomplete = True
                return pages_used
            assembly_path = member_path.rstrip("/") + "/Assembly"
            assembly_body, fetched = self._get(assembly_path, quiet=True)
            pages_used += fetched
            if assembly_body is not None:
                responses[assembly_path] = assembly_body
            return pages_used

        incomplete = self._walk_redfish_templates(
            tree=ASSEMBLY_TEMPLATE_TREE,
            roots=args.discovery_roots or [self._default_discovery_root()],
            visited=visited,
            max_requests=remaining_requests,
            max_depth=args.max_discovery_depth,
            fetch_collection=fetch_collection,
            on_leaf=on_leaf,
        )
        if incomplete:
            self._collection_incomplete = True

    def collect_data(
        self, args: Optional[BmcFruCollectorArgs] = None
    ) -> tuple[TaskResult, Optional[BmcFruDataModel]]:
        """GET configured/discovered URIs, expand referenced members and parse FRU records."""
        args = args or BmcFruCollectorArgs()
        self._collection_incomplete = False
        self._max_pages = args.max_pages
        self._expand_resolved = False
        self._expand_query_resolved = None
        paths = [p for p in (normalize_redfish_path(u) for u in args.uris) if p]
        if not paths and not args.auto_discover:
            self.result.message = (
                "No FRU endpoints configured: set collection_args.uris and/or "
                "collection_args.auto_discover"
            )
            self.result.status = ExecutionStatus.NOT_RAN
            return self.result, None

        responses: dict[str, dict] = {}
        visited: set[str] = set()

        for path in paths:
            visited.add(path)
            body, _ = self._get(path)
            if body is not None:
                responses[path] = body

        if args.expand_members:
            budget = args.max_expanded_members
            for body in list(responses.values()):
                for member in reference_members(body):
                    if budget <= 0:
                        # max_expanded_members exhausted with members still unread: the member
                        # expansion did not finish, so it is not a complete OK.
                        self._collection_incomplete = True
                        break
                    member_path = normalize_redfish_path(member)
                    if not member_path or member_path in visited:
                        continue
                    budget -= 1
                    visited.add(member_path)
                    member_body, _ = self._get(member_path)
                    if member_body is not None:
                        responses[member_path] = member_body

        if args.auto_discover:
            self._discover_assemblies(args, responses, visited)

        if not responses:
            self.result.message = "No Redfish FRU endpoints could be read"
            self.result.status = ExecutionStatus.ERROR
            return self.result, None

        records: list[FruRecord] = []
        for path, body in responses.items():
            records.extend(extract_fru_records(path, body))

        for record in records:
            for note in record.field_notes:
                label = record.name or record.source_uri
                # record.name/source_uri/note are all BMC-provided and can be arbitrarily long or
                # corrupted; bound the preview so this can never abort collection, while the full
                # record (name/source_uri included) is still retained in responses/records above.
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=bounded_event_description(f"FRU {label}: {note}"),
                    priority=EventPriority.INFO,
                    data=bounded_event_data(
                        {"source_uri": record.source_uri, "name": record.name, "note": note}
                    ),
                    console_log=True,
                )

        self.result.message = (
            f"Collected {len(responses)} Redfish endpoint(s), parsed {len(records)} FRU record(s)"
        )
        if self._collection_incomplete:
            self.result.message += (
                "; one or more FRU endpoints could not be fully read (GET failure, pagination "
                "cut short, or a request/member budget was exhausted), see warnings"
            )
            self.result.status = ExecutionStatus.WARNING
        else:
            self.result.status = ExecutionStatus.OK
        return self.result, BmcFruDataModel(records=records)

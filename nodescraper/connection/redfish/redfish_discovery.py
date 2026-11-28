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
"""Generic, protocol-level helpers for walking a Redfish resource graph by following a fixed set
of standard schema paths (as opposed to reading whatever links a body happens to advertise).

Any Redfish collector that needs to discover real instance paths under a set of DMTF-documented
collection names (for example FRU/Assembly discovery, or some other resource family) can build
its own path-template tuple, merge it with ``build_template_tree``, and walk it with
``RedfishDataCollector._walk_redfish_templates`` (nodescraper.base.redfishcollectortask) --
nothing here is specific to any one resource family.
"""
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence
from urllib.parse import urlparse

from .redfish_constants import RF_MEMBERS, RF_ODATA_ID


def normalize_redfish_path(path: str) -> str:
    """Return a local absolute path, or "" to reject absolute/foreign-origin URIs.

    A Redfish GET treats any path starting with "http" as a literal URL, so an @odata.id that is
    itself an absolute URL (e.g. from a compromised/foreign Redfish response) must never be
    allowed through: that would send the connection's authenticated session credentials to
    whatever host the URL points at.
    """
    stripped = path.strip() if path else ""
    if not stripped:
        return ""
    parsed = urlparse(stripped)
    normalized = urlparse(stripped.lstrip("/"))
    if parsed.scheme or parsed.netloc or normalized.scheme or normalized.netloc:
        return ""
    if not stripped.startswith("/"):
        stripped = "/" + stripped
    return stripped.split("#", 1)[0]


def is_reference_only(item: Any) -> bool:
    """True when item is a bare ``{"@odata.id": ...}`` reference (no other properties)."""
    return isinstance(item, dict) and set(item.keys()) <= {RF_ODATA_ID}


def reference_members(body: dict[str, Any]) -> list[str]:
    """Return the @odata.id values of collection members that are bare references."""
    members = body.get(RF_MEMBERS)
    if not isinstance(members, list):
        return []
    return [
        item[RF_ODATA_ID]
        for item in members
        if is_reference_only(item) and isinstance(item.get(RF_ODATA_ID), str)
    ]


def collection_members(body: dict[str, Any]) -> list[tuple[str, Optional[dict[str, Any]]]]:
    """Return each Members entry as (@odata.id, inline body or None).

    A bare ``{"@odata.id": ...}`` reference needs a separate GET to see its data (``None`` here).
    A fully inlined entry -- as returned when a ``$expand`` query was used on the collection --
    already carries that data, so the caller can use it directly instead of issuing an extra GET.
    """
    members = body.get(RF_MEMBERS)
    if not isinstance(members, list):
        return []
    result: list[tuple[str, Optional[dict[str, Any]]]] = []
    for item in members:
        if not isinstance(item, dict):
            continue
        uri = item.get(RF_ODATA_ID)
        if not isinstance(uri, str):
            continue
        result.append((uri, None if is_reference_only(item) else item))
    return result


@dataclass
class RedfishTemplateNode:
    """One node in a merged tree of fixed Redfish schema path templates.

    ``children`` maps a collection segment (the resource/collection name(s) to GET, relative to
    this node's own discovered instance path, in order to enumerate the next level of instances)
    to the node describing what can be found under each of its instances. ``is_leaf`` is True
    when at least one template ends at this exact node: instances reached here are the resources
    the caller actually cares about collecting (for example a "replaceable" Redfish resource that
    may carry an Assembly sub-resource), as opposed to a node that exists purely to reach a
    nested collection.
    """

    children: dict[str, "RedfishTemplateNode"] = field(default_factory=dict)
    is_leaf: bool = False


def parse_template_segments(template: str, terminal: str) -> list[str]:
    """Split one fixed Redfish path template into its ordered collection segments.

    Drops the leading "redfish/v1" (callers supply their own root) and every "{Placeholder}" id
    segment. Consecutive literal segments between two placeholders (or between the last
    placeholder and the trailing ``terminal``) are combined into one segment string, since a
    singleton sub-resource name (for example "PowerSubsystem") is a fixed path fragment, not a
    collection that itself needs to be fetched and enumerated -- only the array endpoint that
    follows it does.

    Args:
        template: A path template, for example
            "/redfish/v1/Chassis/{ChassisId}/PowerSubsystem/PowerSupplies/{PowerSupplyId}/Assembly".
        terminal: The fixed literal resource name every template must end in (for example
            "Assembly"); raises ValueError if template does not end there.
    """
    raw_segments = [s for s in template.strip("/").split("/") if s]
    if raw_segments[:2] == ["redfish", "v1"]:
        raw_segments = raw_segments[2:]

    segments: list[str] = []
    pending: list[str] = []
    for segment in raw_segments:
        if segment.startswith("{") and segment.endswith("}"):
            segments.append("/".join(pending))
            pending = []
        else:
            pending.append(segment)

    if pending != [terminal]:
        raise ValueError(f"Template must end in '.../{terminal}': {template!r}")
    return segments


def build_template_tree(templates: Sequence[str], terminal: str) -> RedfishTemplateNode:
    """Merge every template's collection segments into one shared-prefix tree.

    A resource type reachable from more than one template (for example "Chassis") is only ever
    fetched once per discovered instance, regardless of how many templates branch from it.
    """
    root = RedfishTemplateNode()
    for template in templates:
        node = root
        for segment in parse_template_segments(template, terminal):
            node = node.children.setdefault(segment, RedfishTemplateNode())
        node.is_leaf = True
    return root

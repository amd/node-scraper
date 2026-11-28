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
import pytest

from nodescraper.connection.redfish import (
    build_template_tree,
    collection_members,
    is_reference_only,
    normalize_redfish_path,
    parse_template_segments,
    reference_members,
)


def test_normalize_redfish_path_rejects_foreign_origin_urls():
    """An @odata.id that is an absolute/foreign-origin URL must be rejected, not mangled into a
    local-looking path: a Redfish GET treats any path starting with 'http' literally, and
    urljoin() resolves a bare absolute URL to itself regardless of a stray leading slash.
    """
    assert normalize_redfish_path("https://other-host/Assembly") == ""
    assert normalize_redfish_path("http://other-host/Assembly") == ""
    assert normalize_redfish_path("//other-host/Assembly") == ""  # protocol-relative
    assert (
        normalize_redfish_path("/redfish/v1/Chassis/1/Assembly") == "/redfish/v1/Chassis/1/Assembly"
    )
    assert (
        normalize_redfish_path("redfish/v1/Chassis/1/Assembly") == "/redfish/v1/Chassis/1/Assembly"
    )
    assert normalize_redfish_path("") == ""
    assert normalize_redfish_path(None) == ""


def test_parse_template_segments_simple_template():
    assert parse_template_segments("/redfish/v1/Cables/{CableId}/Assembly", "Assembly") == [
        "Cables"
    ]


def test_parse_template_segments_nested_template():
    assert parse_template_segments(
        "/redfish/v1/Systems/{ComputerSystemId}/Storage/{StorageId}/Drives/{DriveId}/Assembly",
        "Assembly",
    ) == ["Systems", "Storage", "Drives"]


def test_parse_template_segments_combines_singleton_container_with_its_collection():
    """A singleton sub-resource name (PowerSubsystem) immediately followed by another literal
    segment (PowerSupplies) before the next placeholder must be combined into one segment: the
    singleton container has no ID of its own and is never fetched separately."""
    assert parse_template_segments(
        "/redfish/v1/Chassis/{ChassisId}/PowerSubsystem/PowerSupplies/{PowerSupplyId}/Assembly",
        "Assembly",
    ) == ["Chassis", "PowerSubsystem/PowerSupplies"]


def test_parse_template_segments_rejects_malformed_template():
    with pytest.raises(ValueError, match="Assembly"):
        parse_template_segments("/redfish/v1/Chassis/{ChassisId}/NotAssembly", "Assembly")


def test_parse_template_segments_supports_any_terminal():
    """The terminal literal is not hardcoded to "Assembly": any fixed resource collectors want
    to discover instances under can be used."""
    assert parse_template_segments(
        "/redfish/v1/Chassis/{ChassisId}/LogServices/{LogServiceId}/Entries", "Entries"
    ) == ["Chassis", "LogServices"]


def test_build_template_tree_merges_shared_prefixes():
    """Chassis is a shared prefix across many templates; it must appear exactly once in the
    tree with every one of its distinct children merged under it."""
    tree = build_template_tree(
        (
            "/redfish/v1/Chassis/{ChassisId}/Assembly",
            "/redfish/v1/Chassis/{ChassisId}/Drives/{DriveId}/Assembly",
            "/redfish/v1/Chassis/{ChassisId}/PCIeDevices/{PCIeDeviceId}/Assembly",
        ),
        terminal="Assembly",
    )
    assert list(tree.children) == ["Chassis"]
    chassis = tree.children["Chassis"]
    # Chassis itself can have a direct Assembly (the short template)...
    assert chassis.is_leaf is True
    # ...while also having further nested replaceable resource types.
    assert set(chassis.children) == {"Drives", "PCIeDevices"}
    assert chassis.children["Drives"].is_leaf is True
    assert chassis.children["Drives"].children == {}


def test_is_reference_only():
    assert is_reference_only({"@odata.id": "/redfish/v1/Cables/1"}) is True
    assert is_reference_only({"@odata.id": "/redfish/v1/Cables/1", "PartNumber": "PN"}) is False
    assert is_reference_only("not-a-dict") is False


def test_reference_members_only_returns_bare_references():
    body = {
        "Members": [
            {"@odata.id": "/redfish/v1/Cables/1"},
            {"@odata.id": "/redfish/v1/Cables/2", "PartNumber": "PN-2"},
        ]
    }
    assert reference_members(body) == ["/redfish/v1/Cables/1"]
    assert reference_members({}) == []


def test_collection_members_bare_and_inline():
    body = {
        "Members": [
            {"@odata.id": "/redfish/v1/Cables/1"},
            {"@odata.id": "/redfish/v1/Cables/2", "PartNumber": "PN-2"},
            {"NotAnId": "ignored"},
            "not-a-dict",
        ]
    }
    assert collection_members(body) == [
        ("/redfish/v1/Cables/1", None),
        ("/redfish/v1/Cables/2", {"@odata.id": "/redfish/v1/Cables/2", "PartNumber": "PN-2"}),
    ]
    assert collection_members({}) == []

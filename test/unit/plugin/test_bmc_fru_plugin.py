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

from nodescraper.connection.redfish import RedfishGetResult
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.models import Event
from nodescraper.plugins.ooband.bmc_fru_plugin import (
    BmcFruAnalyzer,
    BmcFruAnalyzerArgs,
    BmcFruCollector,
    BmcFruCollectorArgs,
    BmcFruDataModel,
    FruRecord,
)
from nodescraper.plugins.ooband.bmc_fru_plugin.fru_collector import _detect_expand_query
from nodescraper.plugins.ooband.bmc_fru_plugin.fru_data import bounded_event_data
from nodescraper.plugins.ooband.bmc_fru_plugin.fru_parser import extract_fru_records

ASSEMBLY_URI = "/example/Assembly"
DEVICES_URI = "/example/InventoryDevices"


def _assembly_body():
    return {
        "Assemblies": [
            {
                "@odata.id": "/example/Assembly#/0",
                "Name": "Board A",
                "PartNumber": "PN-100",
                "SerialNumber": "SN0000000001",
                "Vendor": "ExampleCo",
                "Model": "M1",
                "ProductionDate": "2024-05-01T00:00:00+00:00",
            },
            {
                "@odata.id": "/example/Assembly#/1",
                "Name": "Board B",
                "PartNumber": "",
                "SerialNumber": "",
                "Vendor": "",
                "Model": "",
                "ProductionDate": "",
            },
        ]
    }


@pytest.fixture
def collector(system_info, redfish_conn_mock):
    redfish_conn_mock.api_root = "redfish/v1"
    return BmcFruCollector(system_info=system_info, connection=redfish_conn_mock)


@pytest.fixture
def analyzer(system_info):
    return BmcFruAnalyzer(system_info=system_info)


def _rec(**kwargs):
    base = {"source_uri": "/x", "name": "N"}
    base.update(kwargs)
    return FruRecord(**base)


def test_parser_assemblies():
    records = extract_fru_records(ASSEMBLY_URI, _assembly_body())
    assert [r.name for r in records] == ["Board A", "Board B"]
    assert records[0].part_number == "PN-100"
    assert records[0].manufacturer == "ExampleCo"
    assert records[1].serial_number == ""


def test_parser_blank_primary_alias_falls_back_to_populated_secondary():
    """A blank board-level field (e.g. PartNumber) must not shadow a populated product-level
    alias (e.g. ProductPartNumber) for the same normalized field. Based on a real FRU_MB
    Chassis response where PartNumber was blank but ProductPartNumber was populated."""
    body = {
        "Name": "FRU_MB",
        "PartNumber": "              ",
        "ProductPartNumber": "MK242AY7      ",
    }
    (record,) = extract_fru_records("/redfish/v1/Chassis/FRU_MB", body)
    assert record.part_number == "MK242AY7      "
    assert any(
        "part_number" in note and "ProductPartNumber" in note and "PartNumber" in note
        for note in record.field_notes
    )


def test_parser_non_blank_primary_alias_is_kept_over_secondary():
    """When the first-seen alias already has a value, it is kept even if a later alias for the
    same field also has a (different, also non-blank) value; no fallback note is recorded. This
    fix only reorders blank-vs-populated; it does not otherwise re-prioritize which non-blank
    alias "wins" (e.g. a real FRU_MB response has both a non-blank ProductSerialNumber shared
    across many units and a non-blank, per-unit SerialNumber -- that ambiguity is unchanged)."""
    body = {"Name": "N", "PartNumber": "PN1", "ProductPartNumber": "PN2"}
    (record,) = extract_fru_records("/x", body)
    assert record.part_number == "PN1"
    assert record.field_notes == []


def test_parser_both_aliases_blank_keeps_first_blank_value_with_no_note():
    """When every alias for a field is blank, the first one is kept verbatim (so missing-field
    checks downstream still see a blank value) and no fallback note is recorded."""
    body = {"Name": "N", "PartNumber": "   ", "ProductPartNumber": ""}
    (record,) = extract_fru_records("/x", body)
    assert record.part_number == "   "
    assert record.field_notes == []


def test_parser_members_with_information():
    body = {
        "Members": [
            {
                "Name": "Dev1",
                "Information": {"Board Part Number": "P1", "Board Serial Number": "S1"},
            }
        ]
    }
    (record,) = extract_fru_records(DEVICES_URI, body)
    assert record.name == "Dev1"
    assert record.part_number == "P1"
    assert record.serial_number == "S1"


def test_parser_reference_only_members_yield_nothing():
    assert extract_fru_records(DEVICES_URI, {"Members": [{"@odata.id": "/a"}]}) == []


def test_parser_power_supplies_inline_array():
    """The deprecated Redfish Power resource embeds each supply's FRU fields directly in a
    PowerSupplies array rather than as a separately addressable collection."""
    body = {
        "PowerSupplies": [
            {
                "Name": "PSU1",
                "Manufacturer": "ExampleCo",
                "PartNumber": "PN-PSU1",
                "SerialNumber": "SN-PSU1",
            },
            {"@odata.id": "/example/Power#/PowerSupplies/1"},
        ]
    }
    records = extract_fru_records("/example/Power", body)
    assert [r.name for r in records] == ["PSU1"]
    assert records[0].part_number == "PN-PSU1"
    assert records[0].manufacturer == "ExampleCo"


def test_parser_fans_inline_array():
    """The deprecated Redfish Thermal resource embeds each fan's FRU fields directly in a Fans
    array rather than as a separately addressable collection."""
    body = {"Fans": [{"Name": "Fan1", "PartNumber": "PN-FAN1", "SerialNumber": "SN-FAN1"}]}
    (record,) = extract_fru_records("/example/Thermal", body)
    assert record.part_number == "PN-FAN1"
    assert record.serial_number == "SN-FAN1"


def test_parser_power_supplies_reference_link_yields_nothing():
    """Under the newer PowerSubsystem schema, "PowerSupplies" is a bare @odata.id reference
    link (not an inline array); the parent body is not itself a single FRU entry either."""
    body = {"Name": "PowerSubsystem", "PowerSupplies": {"@odata.id": "/example/PowerSupplies"}}
    assert extract_fru_records("/example/PowerSubsystem", body) == []


def test_parser_single_resource_and_name_only_body():
    (record,) = extract_fru_records(
        "/r", {"Name": "R", "SerialNumber": "S", "BuildDate": "2024-01-01"}
    )
    assert record.serial_number == "S"
    assert record.production_date == "2024-01-01"
    assert extract_fru_records("/", {"Name": "Root"}) == []


def test_collector_no_uris(collector):
    result, data = collector.collect_data()
    assert result.status == ExecutionStatus.NOT_RAN
    assert data is None


def test_collector_get_failure(collector, redfish_conn_mock):
    redfish_conn_mock.run_get_paged.return_value = RedfishGetResult(
        path=ASSEMBLY_URI, success=False, error="refused", status_code=None
    )
    result, data = collector.collect_data(BmcFruCollectorArgs(uris=[ASSEMBLY_URI]))
    assert result.status == ExecutionStatus.ERROR
    assert data is None


def test_collector_assembly(collector, redfish_conn_mock):
    redfish_conn_mock.run_get_paged.return_value = RedfishGetResult(
        path=ASSEMBLY_URI, success=True, data=_assembly_body(), status_code=200
    )
    result, data = collector.collect_data(BmcFruCollectorArgs(uris=["example/Assembly"]))
    assert result.status == ExecutionStatus.OK
    assert data is not None and len(data.records) == 2
    assert redfish_conn_mock.run_get_paged.call_args[0][0] == ASSEMBLY_URI


def test_collector_uses_paged_get_with_max_pages(collector, redfish_conn_mock):
    """Every GET must merge Members@odata.nextLink continuation pages (via the connection's
    paged-GET helper) so a paginated collection is not silently truncated to its first page."""
    redfish_conn_mock.run_get_paged.return_value = RedfishGetResult(
        path=ASSEMBLY_URI, success=True, data=_assembly_body(), status_code=200
    )
    collector.collect_data(BmcFruCollectorArgs(uris=[ASSEMBLY_URI], max_pages=7))
    redfish_conn_mock.run_get_paged.assert_called_once_with(ASSEMBLY_URI, max_pages=7)
    assert redfish_conn_mock.run_get.call_count == 0


def test_collector_expands_member_references(collector, redfish_conn_mock):
    bodies = {
        DEVICES_URI: {"Members": [{"@odata.id": "/example/InventoryDevices/1"}]},
        "/example/InventoryDevices/1": {"Members": [{"Information": {"Part Number": "P1"}}]},
    }
    redfish_conn_mock.run_get_paged.side_effect = lambda path, max_pages=None: RedfishGetResult(
        path=path, success=True, data=bodies[path], status_code=200
    )
    result, data = collector.collect_data(BmcFruCollectorArgs(uris=[DEVICES_URI]))
    assert result.status == ExecutionStatus.OK
    assert data is not None and len(data.records) == 1
    assert data.records[0].part_number == "P1"

    redfish_conn_mock.run_get_paged.reset_mock()
    _, data = collector.collect_data(BmcFruCollectorArgs(uris=[DEVICES_URI], expand_members=False))
    assert data is not None and data.records == []
    assert redfish_conn_mock.run_get_paged.call_count == 1


@pytest.mark.parametrize(
    "status_code,expected_priority,expected_fragment",
    [
        (None, "ERROR", "transport error"),
        (401, "ERROR", "authentication/permission error"),
        (403, "ERROR", "authentication/permission error"),
        (404, "WARNING", "resource not found"),
        (500, "WARNING", "BMC server error"),
        (503, "WARNING", "BMC server error"),
        (400, "WARNING", "status 400"),
    ],
)
def test_log_redfish_get_failure_categorizes_by_status_code(
    collector, status_code, expected_priority, expected_fragment
):
    """_log_redfish_get_failure (shared on RedfishDataCollector, used by every Redfish
    collector) must not report every failure identically: an auth/permission failure and a
    connection-level transport failure are distinct from a one-off missing resource or a
    transient server error.
    """
    res = RedfishGetResult(
        path="/redfish/v1/Chassis", success=False, error="boom", status_code=status_code
    )
    logged = collector._log_redfish_get_failure("/redfish/v1/Chassis", res, quiet=False)
    assert logged is True
    assert len(collector.result.events) == 1
    event = collector.result.events[0]
    assert event.priority.name == expected_priority
    assert expected_fragment in event.description
    assert "boom" in event.description


def test_log_redfish_get_failure_quiet_404_logs_nothing(collector):
    """A quiet, expected 404 (for example during auto-discovery) must not log any event."""
    res = RedfishGetResult(
        path="/redfish/v1/Chassis", success=False, error="not found", status_code=404
    )
    logged = collector._log_redfish_get_failure("/redfish/v1/Chassis", res, quiet=True)
    assert logged is False
    assert collector.result.events == []


def test_log_redfish_get_failure_non_quiet_404_still_logs(collector):
    """A 404 when quiet=False (an explicitly configured uri/member that is missing) is still a
    reportable warning, unlike the quiet-discovery case."""
    res = RedfishGetResult(
        path="/redfish/v1/Chassis", success=False, error="not found", status_code=404
    )
    logged = collector._log_redfish_get_failure("/redfish/v1/Chassis", res, quiet=False)
    assert logged is True
    assert collector.result.events[0].priority.name == "WARNING"


def test_collector_discover_never_fetches_foreign_origin_link(collector, redfish_conn_mock):
    """A foreign-origin @odata.id found in a discovered collection's Members array must never
    reach the Redfish connection: that would send the BMC's authenticated session credentials to
    another host."""
    chassis_uri = "/redfish/v1/Chassis"
    bodies = {
        chassis_uri: {"Members": [{"@odata.id": "https://other-host/Chassis/1"}]},
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    # The only member found is the rejected foreign-origin reference, so nothing legitimate was
    # ever collected.
    assert result.status == ExecutionStatus.ERROR
    assert data is None
    assert not any(
        "other-host" in c.args[0] for c in redfish_conn_mock.run_get_paged.call_args_list
    )


def test_collector_auto_discover_walks_fixed_templates(collector, redfish_conn_mock):
    """auto_discover finds Assembly data (and FRU fields on the replaceable resource's own body)
    without any explicit uris, using the fixed ASSEMBLY_TEMPLATES paths directly (Systems ->
    Processors -> Assembly), without reading any service-root or intermediate body's advertised
    links -- unlike the generic schema-link walk this replaces, collections that are not part of
    the fixed template set (Managers, CompositionService, ...) are simply never tried."""
    systems_uri = "/redfish/v1/Systems"
    system_uri = "/redfish/v1/Systems/1"
    processors_uri = "/redfish/v1/Systems/1/Processors"
    processor_uri = "/redfish/v1/Systems/1/Processors/1"
    processor_assembly_uri = "/redfish/v1/Systems/1/Processors/1/Assembly"

    bodies = {
        systems_uri: {"Members": [{"@odata.id": system_uri}]},
        processors_uri: {"Members": [{"@odata.id": processor_uri}]},
        # The replaceable resource's own body: PartNumber/SerialNumber here (independent of its
        # nested Assembly) must also be collected and parsed (point 1: not just Assembly data).
        processor_uri: {"Name": "CPU0", "PartNumber": "CPU-PN-1", "SerialNumber": "CPU-SN-1"},
        processor_assembly_uri: _assembly_body(),
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    assert result.status == ExecutionStatus.OK
    assert data is not None
    fetched_paths = {c.args[0] for c in redfish_conn_mock.run_get_paged.call_args_list}
    assert processor_uri in fetched_paths
    assert processor_assembly_uri in fetched_paths
    # Purely navigational collection bodies (Systems, Processors) are fetched to enumerate
    # instance IDs, but FRU-record extraction must never run over them: the exact record set
    # below proves no record came from systems_uri/processors_uri/system_uri.
    assert systems_uri in fetched_paths
    assert processors_uri in fetched_paths
    assert sorted(r.name for r in data.records) == ["Board A", "Board B", "CPU0"]
    assert not any(e.priority.name == "WARNING" for e in result.events)


def test_collector_auto_discover_reaches_thermal_and_power_equipment(collector, redfish_conn_mock):
    """ThermalEquipment/CDUs and PowerEquipment/PowerShelves are singleton containers whose
    array sub-resource is fetched directly as one combined path, matching the real DMTF Redfish
    schema shape; the singleton container names themselves are never fetched separately."""
    cdus_uri = "/redfish/v1/ThermalEquipment/CDUs"
    cdu_uri = "/redfish/v1/ThermalEquipment/CDUs/1"
    pumps_uri = "/redfish/v1/ThermalEquipment/CDUs/1/Pumps"
    pump_uri = "/redfish/v1/ThermalEquipment/CDUs/1/Pumps/1"
    pump_assembly_uri = "/redfish/v1/ThermalEquipment/CDUs/1/Pumps/1/Assembly"
    power_shelves_uri = "/redfish/v1/PowerEquipment/PowerShelves"

    bodies = {
        cdus_uri: {"Members": [{"@odata.id": cdu_uri}]},
        cdu_uri: {"Name": "CDU 1"},
        pumps_uri: {"Members": [{"@odata.id": pump_uri}]},
        pump_uri: {"Name": "Pump 1"},
        pump_assembly_uri: _assembly_body(),
        power_shelves_uri: {"Members": []},
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    assert result.status == ExecutionStatus.OK
    assert data is not None
    fetched_paths = {c.args[0] for c in redfish_conn_mock.run_get_paged.call_args_list}
    assert cdus_uri in fetched_paths
    assert cdu_uri in fetched_paths  # CDU itself can also have a direct Assembly
    assert pump_assembly_uri in fetched_paths
    assert power_shelves_uri in fetched_paths
    # An empty (navigational-only) collection body is fetched but never extracted: the Assembly
    # under Pumps is the only source of FRU records here.
    assert sorted(r.name for r in data.records) == ["Board A", "Board B"]
    # The singleton "ThermalEquipment"/"PowerEquipment" containers are never GET'd on their own.
    assert "/redfish/v1/ThermalEquipment" not in fetched_paths
    assert "/redfish/v1/PowerEquipment" not in fetched_paths


def test_collector_auto_discover_respects_request_budget(collector, redfish_conn_mock):
    redfish_conn_mock.run_get_paged.return_value = RedfishGetResult(
        path="x", success=False, error="not found", status_code=404
    )
    collector.collect_data(
        BmcFruCollectorArgs(
            auto_discover=True,
            discovery_roots=["/a", "/b", "/c", "/d"],
            max_discovery_requests=2,
        )
    )
    assert redfish_conn_mock.run_get_paged.call_count == 2


def test_collector_auto_discover_stops_at_max_depth(collector, redfish_conn_mock):
    """max_discovery_depth bounds how many nested collection levels are followed beneath a
    discovery root. The cap only blocks descending into a further nested collection; the
    resource instance at the cap still has its own body and Assembly collected."""
    cdus_uri = "/redfish/v1/ThermalEquipment/CDUs"
    cdu_uri = "/redfish/v1/ThermalEquipment/CDUs/1"
    pumps_uri = "/redfish/v1/ThermalEquipment/CDUs/1/Pumps"
    pump_uri = "/redfish/v1/ThermalEquipment/CDUs/1/Pumps/1"
    pump_filters_uri = "/redfish/v1/ThermalEquipment/CDUs/1/Pumps/1/Filters"
    filter_uri = "/redfish/v1/ThermalEquipment/CDUs/1/Pumps/1/Filters/1"

    bodies = {
        cdus_uri: {"Members": [{"@odata.id": cdu_uri}]},
        cdu_uri: {"Name": "CDU 1"},
        pumps_uri: {"Members": [{"@odata.id": pump_uri}]},
        pump_uri: {"Name": "Pump 1"},
        pump_filters_uri: {"Members": [{"@odata.id": filter_uri}]},
        filter_uri: _assembly_body(),
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(
        BmcFruCollectorArgs(auto_discover=True, max_discovery_depth=1)
    )
    assert data is not None
    fetched_paths = {c.args[0] for c in redfish_conn_mock.run_get_paged.call_args_list}
    # CDU 1 (root level) and Pump 1 (one hop deeper) are both collected...
    assert cdu_uri in fetched_paths
    assert pump_uri in fetched_paths
    # ...but Pump 1's nested Filters collection (two hops deep) is never explored.
    assert filter_uri not in fetched_paths
    assert pump_filters_uri not in fetched_paths
    # The depth cap blocked traversal of a nested collection Pump 1 actually has (Filters): the
    # walk did not finish exploring the resource graph, so this must not be a complete OK.
    assert result.status == ExecutionStatus.WARNING


def test_collector_auto_discover_max_depth_with_no_blocked_links_is_ok(
    collector, redfish_conn_mock
):
    """Reaching the depth cap on a resource type with no further nested collection (a leaf, for
    example Cables) must not be reported as incomplete: nothing was actually left unexplored."""
    cables_uri = "/redfish/v1/Cables"
    cable_uri = "/redfish/v1/Cables/1"
    bodies = {
        cables_uri: {"Members": [{"@odata.id": cable_uri}]},
        cable_uri: _assembly_body(),
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(
        BmcFruCollectorArgs(auto_discover=True, max_discovery_depth=0)
    )
    assert data is not None
    assert sorted(r.name for r in data.records) == ["Board A", "Board B"]
    assert result.status == ExecutionStatus.OK


def test_collector_auto_discover_unexpected_failure_is_not_reported_ok(
    collector, redfish_conn_mock
):
    """A non-404, non-auth failure during discovery (BMC server error, transport error, ...)
    means the walk may have missed real data, so it must be reported as a warning, not silently
    swallowed with an OK status."""
    cable_uri = "/redfish/v1/Cables/1"
    bodies = {
        "/redfish/v1/Cables": {"Members": [{"@odata.id": cable_uri}]},
        cable_uri: _assembly_body(),
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        if "Chassis" in path:
            return RedfishGetResult(
                path=path, success=False, error="internal error", status_code=500
            )
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    assert data is not None
    assert sorted(r.name for r in data.records) == ["Board A", "Board B"]
    assert result.status == ExecutionStatus.WARNING
    assert any(e.priority.name == "WARNING" for e in result.events)


def test_collector_auto_discover_auth_failure_logged_as_error(collector, redfish_conn_mock):
    """A 401/403 during discovery is a credentials/permission problem that likely affects every
    subsequent request on this connection too, so it is logged at ERROR (not WARNING) priority,
    distinct from a one-off missing resource or a transient server error."""
    cable_uri = "/redfish/v1/Cables/1"
    bodies = {
        "/redfish/v1/Cables": {"Members": [{"@odata.id": cable_uri}]},
        cable_uri: _assembly_body(),
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        if "Chassis" in path:
            return RedfishGetResult(path=path, success=False, error="forbidden", status_code=403)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    assert data is not None
    assert result.status == ExecutionStatus.WARNING
    assert any(
        e.priority.name == "ERROR" and "authentication/permission" in e.description
        for e in result.events
    )


def test_collector_auto_discover_transport_failure_logged_as_error(collector, redfish_conn_mock):
    """A failure with no status_code at all (timeout, connection refused, DNS failure, ...) is a
    connection-level transport failure, not a BMC-returned error status, and is also logged at
    ERROR priority."""
    cable_uri = "/redfish/v1/Cables/1"
    bodies = {
        "/redfish/v1/Cables": {"Members": [{"@odata.id": cable_uri}]},
        cable_uri: _assembly_body(),
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        if "Chassis" in path:
            return RedfishGetResult(path=path, success=False, error="timed out", status_code=None)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    assert data is not None
    assert result.status == ExecutionStatus.WARNING
    assert any(
        e.priority.name == "ERROR" and "transport error" in e.description for e in result.events
    )


def test_collector_uris_and_auto_discover_combine_without_duplicate_gets(
    collector, redfish_conn_mock
):
    """An explicit uri that coincides with a path auto_discover would also reach is only fetched
    once between the two (shared visited-path bookkeeping)."""
    systems_uri = "/redfish/v1/Systems"
    system_uri = "/redfish/v1/Systems/1"
    processors_uri = "/redfish/v1/Systems/1/Processors"
    processor_uri = "/redfish/v1/Systems/1/Processors/1"

    bodies = {
        systems_uri: {"Members": [{"@odata.id": system_uri}]},
        processors_uri: {"Members": [{"@odata.id": processor_uri}]},
        processor_uri: {"PartNumber": "CPU-PN-1"},
    }

    def fake_get(path, max_pages=None):
        if path in bodies:
            return RedfishGetResult(path=path, success=True, data=bodies[path], status_code=200)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    collector.collect_data(BmcFruCollectorArgs(uris=[processor_uri], auto_discover=True))
    paths_fetched = [c.args[0] for c in redfish_conn_mock.run_get_paged.call_args_list]
    assert paths_fetched.count(processor_uri) == 1


def test_collector_auto_discover_collection_pagination_cut_short_is_incomplete(
    collector, redfish_conn_mock
):
    """A collection enumerated during discovery that needed Members@odata.nextLink pagination,
    but was cut short, must mark the run as incomplete -- the same guarantee that already
    applies to a plain uris/expand_members GET also applies to discovery's own collection
    enumeration GETs."""
    cables_uri = "/redfish/v1/Cables"
    cable_uri = "/redfish/v1/Cables/1"

    def fake_get(path, max_pages=None):
        if path == cables_uri:
            return RedfishGetResult(
                path=path,
                success=True,
                data={"Members": [{"@odata.id": cable_uri}]},
                status_code=200,
                pages_complete=False,  # pagination was cut short (e.g. by max_pages)
                pages_fetched=2,
            )
        if path == cable_uri:
            return RedfishGetResult(
                path=path, success=True, data={"PartNumber": "CBL-1"}, status_code=200
            )
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    assert data is not None
    assert result.status == ExecutionStatus.WARNING


def test_detect_expand_query_prefers_nolinks_over_expandall():
    """'.' (NoLinks) is preferred: it expands only what is needed to inline Members, unlike '*'
    (ExpandAll) which also recursively expands every resource those members link to in turn."""
    features = {"ExpandQuery": {"NoLinks": True, "ExpandAll": True, "Levels": True, "MaxLevels": 5}}
    assert _detect_expand_query(features) == "$expand=.($levels=1)"


def test_detect_expand_query_falls_back_to_expandall():
    features = {"ExpandQuery": {"ExpandAll": True, "Levels": True, "MaxLevels": 3}}
    assert _detect_expand_query(features) == "$expand=*($levels=1)"


def test_detect_expand_query_without_levels_support():
    assert _detect_expand_query({"ExpandQuery": {"NoLinks": True}}) == "$expand=."


def test_detect_expand_query_links_only_is_ignored():
    """A bare 'Links' capability (expand only the Links section, never Members) is never useful
    for inlining collection members and must not be used."""
    assert _detect_expand_query({"ExpandQuery": {"Links": True}}) is None


def test_detect_expand_query_missing_or_malformed():
    assert _detect_expand_query(None) is None
    assert _detect_expand_query({}) is None
    assert _detect_expand_query({"ExpandQuery": "not-a-dict"}) is None


def test_collector_auto_discover_auto_detects_expand_from_service_root(
    collector, redfish_conn_mock
):
    """When the service root advertises ExpandQuery support, discovery's collection GETs use it:
    the inlined member body is used directly, with no separate GET for that member."""
    cable_uri = "/redfish/v1/Cables/1"

    def fake_get(path, max_pages=None):
        if path == "/redfish/v1":
            return RedfishGetResult(
                path=path,
                success=True,
                data={"ProtocolFeaturesSupported": {"ExpandQuery": {"NoLinks": True}}},
                status_code=200,
            )
        if path == "/redfish/v1/Cables?$expand=.":
            return RedfishGetResult(
                path=path,
                success=True,
                data={"Members": [{"@odata.id": cable_uri, "PartNumber": "CBL-1"}]},
                status_code=200,
            )
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(BmcFruCollectorArgs(auto_discover=True))
    assert data is not None
    assert any(r.source_uri == cable_uri and r.part_number == "CBL-1" for r in data.records)
    # The inlined member body was used directly: no separate GET of cable_uri itself.
    assert all(c.args[0] != cable_uri for c in redfish_conn_mock.run_get_paged.call_args_list)


def test_collector_auto_discover_expand_collections_false_disables_expand(
    collector, redfish_conn_mock
):
    calls = []

    def fake_get(path, max_pages=None):
        calls.append(path)
        if path == "/redfish/v1":
            return RedfishGetResult(
                path=path,
                success=True,
                data={"ProtocolFeaturesSupported": {"ExpandQuery": {"ExpandAll": True}}},
                status_code=200,
            )
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    collector.collect_data(BmcFruCollectorArgs(auto_discover=True, expand_collections=False))
    assert not any("$expand" in path for path in calls)
    # expand_collections=False must also skip the service-root detection GET entirely.
    assert "/redfish/v1" not in calls


def test_collector_auto_discover_expand_query_override_used_verbatim(collector, redfish_conn_mock):
    calls = []

    def fake_get(path, max_pages=None):
        calls.append(path)
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    collector.collect_data(BmcFruCollectorArgs(auto_discover=True, expand_query="$expand=*"))
    assert any(path.endswith("?$expand=*") for path in calls)
    # An explicit expand_query must skip the service-root detection GET (nothing to detect).
    assert "/redfish/v1" not in calls


def test_collector_auto_discover_falls_back_to_plain_get_when_expand_rejected(
    collector, redfish_conn_mock
):
    """A collection GET that fails with an $expand query (status in the retry set) is retried
    once as a plain GET of the same path, and that failed attempt is not itself reported as a
    warning once the plain retry succeeds."""
    cables_uri = "/redfish/v1/Cables"
    cable_uri = "/redfish/v1/Cables/1"
    expanded_path = f"{cables_uri}?$expand=*"

    def fake_get(path, max_pages=None):
        if path == expanded_path:
            return RedfishGetResult(path=path, success=False, error="bad request", status_code=400)
        if path == cables_uri:
            return RedfishGetResult(
                path=path,
                success=True,
                data={"Members": [{"@odata.id": cable_uri}]},
                status_code=200,
            )
        if path == cable_uri:
            return RedfishGetResult(
                path=path, success=True, data={"PartNumber": "CBL-1"}, status_code=200
            )
        return RedfishGetResult(path=path, success=False, error="not found", status_code=404)

    redfish_conn_mock.run_get_paged.side_effect = fake_get
    result, data = collector.collect_data(
        BmcFruCollectorArgs(auto_discover=True, expand_query="$expand=*")
    )
    assert data is not None
    assert any(r.source_uri == cable_uri and r.part_number == "CBL-1" for r in data.records)
    paths_fetched = [c.args[0] for c in redfish_conn_mock.run_get_paged.call_args_list]
    assert expanded_path in paths_fetched
    assert cables_uri in paths_fetched  # the plain retry of the same path
    assert result.status == ExecutionStatus.OK


def test_analyzer_blank_and_populated(analyzer):
    data = BmcFruDataModel(records=extract_fru_records(ASSEMBLY_URI, _assembly_body()))
    result = analyzer.analyze_data(data)
    assert result.status == ExecutionStatus.ERROR
    findings = [e.data["finding"] for e in result.events]
    assert findings == ["blank_fru"]


def test_analyzer_erased_eeprom_pattern_is_blank(analyzer):
    data = BmcFruDataModel(
        records=[_rec(part_number="FFFFFF", serial_number="0x00", manufacturer="", model=None)]
    )
    result = analyzer.analyze_data(data)
    assert [e.data["finding"] for e in result.events] == ["blank_fru"]


def test_analyzer_missing_required_field(analyzer):
    data = BmcFruDataModel(records=[_rec(part_number="P1", serial_number="")])
    args = BmcFruAnalyzerArgs(required_fields=["part_number", "serial_number"])
    result = analyzer.analyze_data(data, args)
    assert [e.data["finding"] for e in result.events] == ["missing_required_field"]
    assert result.events[0].data["field"] == "serial_number"


def test_analyzer_required_fields_empty_by_default(analyzer):
    """required_fields has no default: a record missing a field is not reported unless the
    user opts in by configuring required_fields."""
    data = BmcFruDataModel(records=[_rec(part_number="P1", serial_number="")])
    result = analyzer.analyze_data(data)
    assert result.events == []


def test_analyzer_expectations_misaligned(analyzer):
    data = BmcFruDataModel(
        records=[
            _rec(source_uri="/a", name="Board A", part_number="P1", serial_number="BAD"),
            _rec(source_uri="/b", name="Other", part_number="P2", serial_number="BAD"),
        ]
    )
    args = BmcFruAnalyzerArgs(
        expectations={"^Board": {"serial_number": "S[0-9]+"}},
        check_duplicate_serials=False,
    )
    result = analyzer.analyze_data(data, args)
    assert [e.data["finding"] for e in result.events] == ["field_mismatch"]
    assert result.events[0].data["source_uri"] == "/a"


def test_analyzer_expectation_on_original_key(analyzer):
    data = BmcFruDataModel(
        records=[_rec(part_number="P1", serial_number="S1", fields={"Board Extra": "x"})]
    )
    args = BmcFruAnalyzerArgs(expectations={"*": {"board extra": "y"}})
    result = analyzer.analyze_data(data, args)
    assert [e.data["finding"] for e in result.events] == ["field_mismatch"]


def test_analyzer_corrupted_field(analyzer):
    data = BmcFruDataModel(
        records=[
            _rec(
                part_number="P1",
                serial_number="S1",
                fields={"PartNumber": "P\x011", "Name": "ok"},
            )
        ]
    )
    result = analyzer.analyze_data(data)
    assert [e.data["finding"] for e in result.events] == ["corrupted_field"]
    result = analyzer.analyze_data(data, BmcFruAnalyzerArgs(check_corruption=False))
    assert result.status == ExecutionStatus.OK


def test_analyzer_corruption_check_ignores_valid_non_ascii_utf8(analyzer):
    """The Redfish spec allows any valid UTF-8 content in a string field, so legitimate
    non-ASCII text (accented letters, CJK, ...) must never be reported as corrupted."""
    data = BmcFruDataModel(
        records=[
            _rec(
                part_number="P1",
                serial_number="S1",
                fields={"Manufacturer": "Société Électronique", "Model": "東京"},
            )
        ]
    )
    result = analyzer.analyze_data(data)
    assert result.status == ExecutionStatus.OK
    assert result.events == []


def test_analyzer_corruption_check_flags_unicode_replacement_character(analyzer):
    """U+FFFD is left behind when invalid bytes were decoded as UTF-8 with errors replaced: a
    reliable sign of a truncated/garbled read, unlike ordinary non-ASCII text."""
    data = BmcFruDataModel(
        records=[
            _rec(
                part_number="P1",
                serial_number="S1",
                fields={"Manufacturer": "Acme\ufffdCorp"},
            )
        ]
    )
    result = analyzer.analyze_data(data)
    assert [e.data["finding"] for e in result.events] == ["corrupted_field"]


def test_analyzer_duplicate_serial_across_sibling_assembly_entries_still_flagged(analyzer):
    """Different entries of the same Assemblies array are distinct physical sub-components, so a
    shared serial across them (not matched against entry 0 nor the parent) must still be flagged."""
    data = BmcFruDataModel(
        records=[
            _rec(
                source_uri="/redfish/v1/Chassis/1/Assembly#/Assemblies/1",
                name="Board 1",
                part_number="P1",
                serial_number="S1",
            ),
            _rec(
                source_uri="/redfish/v1/Chassis/1/Assembly#/Assemblies/2",
                name="Board 2",
                part_number="P1",
                serial_number="S1",
            ),
        ]
    )
    result = analyzer.analyze_data(data)
    assert [e.data["finding"] for e in result.events] == ["duplicate_serial"]


def test_analyzer_duplicate_serial(analyzer):
    data = BmcFruDataModel(
        records=[
            _rec(source_uri="/a", part_number="P1", serial_number="S1"),
            _rec(source_uri="/b", part_number="P2", serial_number="S1"),
        ]
    )
    result = analyzer.analyze_data(data)
    assert [e.data["finding"] for e in result.events] == ["duplicate_serial"]


def test_analyzer_same_resource_and_its_own_assembly_not_counted_as_duplicate(analyzer):
    """A resource and its own nested /Assembly sub-resource describing the same physical unit
    (same serial by definition) must not be reported as a duplicate-serial finding."""
    data = BmcFruDataModel(
        records=[
            _rec(
                source_uri="/redfish/v1/Chassis/Instinct_EAM_0",
                name="Chassis EAM_0",
                part_number="P1",
                serial_number="S1",
            ),
            _rec(
                source_uri="/redfish/v1/Chassis/Instinct_EAM_0/Assembly#/Assemblies/0",
                name="EAM_0 Assembly",
                part_number="P1",
                serial_number="S1",
            ),
        ]
    )
    result = analyzer.analyze_data(data)
    assert result.status == ExecutionStatus.OK
    assert result.events == []


def test_analyzer_duplicate_serial_across_different_owning_resources_still_flagged(analyzer):
    """Two genuinely different physical units (different owning resources) sharing a serial is
    still reported, even though each also has its own /Assembly sub-resource."""
    data = BmcFruDataModel(
        records=[
            _rec(
                source_uri="/redfish/v1/Chassis/Instinct_EAM_0",
                name="Chassis EAM_0",
                part_number="P1",
                serial_number="S1",
            ),
            _rec(
                source_uri="/redfish/v1/Chassis/Instinct_EAM_0/Assembly#/Assemblies/0",
                name="EAM_0 Assembly",
                part_number="P1",
                serial_number="S1",
            ),
            _rec(
                source_uri="/redfish/v1/Chassis/Instinct_EAM_1",
                name="Chassis EAM_1",
                part_number="P1",
                serial_number="S1",
            ),
            _rec(
                source_uri="/redfish/v1/Chassis/Instinct_EAM_1/Assembly#/Assemblies/0",
                name="EAM_1 Assembly",
                part_number="P1",
                serial_number="S1",
            ),
        ]
    )
    result = analyzer.analyze_data(data)
    assert [e.data["finding"] for e in result.events] == ["duplicate_serial"]
    assert result.events[0].data["source_uris"] == [
        "/redfish/v1/Chassis/Instinct_EAM_0",
        "/redfish/v1/Chassis/Instinct_EAM_0/Assembly#/Assemblies/0",
        "/redfish/v1/Chassis/Instinct_EAM_1",
        "/redfish/v1/Chassis/Instinct_EAM_1/Assembly#/Assemblies/0",
    ]


def test_analyzer_min_production_date_and_records(analyzer):
    data = BmcFruDataModel(
        records=[
            _rec(
                part_number="P1",
                serial_number="S1",
                production_date="0001-01-01T00:00:00+00:00",
            )
        ]
    )
    args = BmcFruAnalyzerArgs(min_production_date="2010-01-01", min_records=2)
    result = analyzer.analyze_data(data, args)
    assert sorted(e.data["finding"] for e in result.events) == [
        "production_date_too_old",
        "too_few_records",
    ]


def test_analyzer_afid_attached_only_when_configured(analyzer):
    data = BmcFruDataModel(records=[_rec(part_number="", serial_number="")])
    result = analyzer.analyze_data(data, BmcFruAnalyzerArgs(afids={"blank_fru": 1234}))
    assert result.events[0].data["afid"] == 1234
    result = analyzer.analyze_data(data)
    assert "afid" not in result.events[0].data


def test_analyzer_all_ok(analyzer):
    data = BmcFruDataModel(records=[_rec(part_number="P1", serial_number="S1")])
    result = analyzer.analyze_data(data)
    assert result.status == ExecutionStatus.OK


def test_args_validation():
    with pytest.raises(ValueError):
        BmcFruAnalyzerArgs(expectations={"*": {"part_number": "("}})
    with pytest.raises(ValueError):
        BmcFruAnalyzerArgs(afids={"not_a_finding": 1})
    with pytest.raises(ValueError):
        BmcFruAnalyzerArgs(blank_patterns=["["])


def test_analyzer_invalid_min_date(analyzer):
    data = BmcFruDataModel(records=[_rec(part_number="P1", serial_number="S1")])
    result = analyzer.analyze_data(data, BmcFruAnalyzerArgs(min_production_date="soon"))
    assert result.status == ExecutionStatus.ERROR
    assert "Invalid min_production_date" in result.message


def test_bounded_event_data_stays_under_event_size_limit_with_control_characters():
    """A duplicate_serial finding with many long, control-character-laden source URIs must stay
    under Event's 100KB check, which measures the repr()-escaped representation of the whole
    dict (control characters expand into multi-character escape sequences there), and must leave
    headroom for the task_name/task_type/parent/session_id/system_metadata keys
    Task._build_event merges in afterwards.
    """
    uri = "/redfish/v1/Chassis/" + "A" * 500 + "\x00\x01\x02\x03" * 100 + "/Assembly"
    entry = {
        "finding": "duplicate_serial",
        "serial_number": "SN" + "X" * 200,
        "source_uris": [uri] * 20,
    }
    bounded = bounded_event_data(entry)
    # Simulate the extra keys Task._build_event merges into data after this helper runs.
    bounded["task_name"] = "BmcFruAnalyzer"
    bounded["task_type"] = "analyzer"
    bounded["session_id"] = "session-1234"
    event = Event(
        category=EventCategory.PLATFORM,
        description="duplicate serial",
        data=bounded,
        priority=EventPriority.ERROR,
    )
    assert len(repr(event.data).encode("utf-8")) < 100 * 1024


def test_bounded_event_data_leaves_small_payloads_unchanged():
    entry = {"finding": "blank_fru", "field": "part_number"}
    assert bounded_event_data(entry) == entry

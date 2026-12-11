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
import logging
from typing import Any, Optional
from unittest.mock import MagicMock, patch

from nodescraper.connection.redfish import (
    MultiTargetRedfishConnection,
    RedfishGetResult,
)
from nodescraper.connection.redfish.redfish_clear_log import (
    DiscoveredLogService,
    LogServiceDiscovery,
)
from nodescraper.enums import EventPriority, ExecutionStatus
from nodescraper.plugins.ooband.redfish_log_services import (
    LogServiceFailure,
    LogServiceResult,
    LogServicesAnalyzer,
    LogServicesAnalyzerArgs,
    LogServicesCollector,
    LogServicesCollectorArgs,
    LogServicesDataModel,
    PostCodeEntry,
)

SYSTEM_EVENT = "redfish/v1/Systems/system/LogServices/EventLog"
SYSTEM_POST = "redfish/v1/Systems/system/LogServices/PostCodes"
MANAGER_POST = "redfish/v1/Managers/System/LogServices/PostCode0"
DISCOVERY_PATCH = (
    "nodescraper.plugins.ooband.redfish_log_services.log_services_collector."
    "discover_log_services_with_status"
)


def _page(members: list[dict[str, Any]], count: Optional[int] = None) -> dict[str, Any]:
    body: dict[str, Any] = {"Members": members}
    if count is not None:
        body["Members@odata.count"] = count
    return body


def _connection(pages: dict[str, Optional[dict[str, Any]]]) -> MagicMock:
    conn = MagicMock()

    def run_get(path: str) -> RedfishGetResult:
        body = pages.get(str(path))
        if body is None:
            return RedfishGetResult(
                path=str(path), success=False, error="not found", status_code=404
            )
        return RedfishGetResult(path=str(path), success=True, data=body, status_code=200)

    conn.run_get.side_effect = run_get
    return conn


def _post_entry(entry_id: int, boot: int, offset: float, code: str) -> dict[str, Any]:
    return {
        "@odata.id": f"{SYSTEM_POST}/Entries/{entry_id}",
        "Id": str(entry_id),
        "Created": "2026-01-01T00:00:00Z",
        "MessageArgs": [str(boot), str(offset), code],
    }


def _collect(discovered, pages, system_info, discovery_complete=True, **kwargs):
    conn = _connection(pages)
    collector = LogServicesCollector(system_info=system_info, connection=conn)
    with patch(DISCOVERY_PATCH, return_value=LogServiceDiscovery(discovered, discovery_complete)):
        result, data = collector.collect_data(LogServicesCollectorArgs(**kwargs))
    return result, data, conn


def _analysis_model(services: dict[str, LogServiceResult], **kwargs) -> LogServicesDataModel:
    return LogServicesDataModel(services=services, **kwargs)


def _event_service(complete: bool = True, read_count: int = 1) -> LogServiceResult:
    return LogServiceResult(
        path=SYSTEM_EVENT,
        service_id="EventLog",
        kind="log_entry",
        reported_count=read_count,
        read_count=read_count,
        complete=complete,
    )


def test_default_selectors_collect_system_eventlog_and_manager_postcode(system_info):
    discovered = [
        DiscoveredLogService(SYSTEM_EVENT, {"Id": "EventLog"}),
        DiscoveredLogService(MANAGER_POST, {"Id": "pOsTcOdE0"}),
    ]
    pages = {
        f"{SYSTEM_EVENT}/Entries": _page([{"Id": "1", "Created": "2026-01-01T00:00:00Z"}], 1),
        f"{MANAGER_POST}/Entries": _page([_post_entry(1, 1, 0.5, "0xAA")], 1),
    }

    result, data, _ = _collect(discovered, pages, system_info)

    assert result.status == ExecutionStatus.OK
    assert [service.service_id for service in data.services.values()] == [
        "EventLog",
        "pOsTcOdE0",
    ]
    assert data.unmatched_selectors == []


def test_selectors_match_service_id_ignoring_case(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    pages = {f"{SYSTEM_POST}/Entries": _page([_post_entry(1, 1, 1.0, "0x01")], 1)}

    result, data, _ = _collect(discovered, pages, system_info, service_selectors=["postcodes"])

    assert result.status == ExecutionStatus.OK
    assert list(data.services) == [SYSTEM_POST]
    assert data.unmatched_selectors == []


def test_postcodes_sort_by_created_then_boot_and_offset(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    members = [
        _post_entry(1, 1, 99.0, "0x01"),
        _post_entry(2, 2, 1.0, "0x02"),
        _post_entry(3, 2, 2.0, "0x03"),
    ]
    members[0]["Created"] = "2026-02-01T00:00:00Z"

    result, data, _ = _collect(
        discovered,
        {f"{SYSTEM_POST}/Entries": _page(members, 3)},
        system_info,
        service_selectors=["PostCode*"],
        max_entries=2,
    )

    assert result.status == ExecutionStatus.OK
    service = data.services[SYSTEM_POST]
    assert service.read_count == 3
    assert len(service.entries) == 2
    assert [entry.id for entry in service.entries] == ["1", "3"]
    assert isinstance(service.entries[0], PostCodeEntry)
    assert service.entries[0].boot_count == 1
    assert service.entries[0].time_offset == 99.0
    assert service.entries[0].post_code == "0x01"


def test_successful_pagination_preserves_pages_and_sorts_across_them(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    pages = {
        f"{SYSTEM_POST}/Entries": _page([_post_entry(1, 1, 1.0, "0x01")], 2),
        f"{SYSTEM_POST}/Entries?$skip=1": _page([_post_entry(2, 2, 1.0, "0x02")], 2),
    }

    result, data, conn = _collect(
        discovered,
        pages,
        system_info,
        service_selectors=["PostCode*"],
    )

    assert result.status == ExecutionStatus.OK
    assert [entry.id for entry in data.services[SYSTEM_POST].entries] == ["2", "1"]
    assert len(result.artifacts) == 2
    assert conn.run_get.call_count == 2


def test_explicit_service_path_does_not_require_discovery_match(system_info):
    service = "redfish/v1/Managers/System/LogServices/SEL"
    result, data, _ = _collect(
        [],
        {f"{service}/Entries": _page([{"Id": "1"}], 1)},
        system_info,
        service_selectors=[],
        service_paths=[service],
    )

    assert result.status == ExecutionStatus.OK
    assert data.services[service].service_id == "SEL"


def test_no_selectors_skips_discovery_entirely(system_info):
    service = "redfish/v1/Managers/System/LogServices/SEL"
    conn = _connection({f"{service}/Entries": _page([{"Id": "1"}], 1)})
    collector = LogServicesCollector(system_info=system_info, connection=conn)

    with patch(DISCOVERY_PATCH) as discovery_mock:
        result, data = collector.collect_data(
            LogServicesCollectorArgs(service_selectors=[], service_paths=[service])
        )

    discovery_mock.assert_not_called()
    assert result.status == ExecutionStatus.OK
    assert list(data.services) == [service]


def test_postcode_parser_preserves_unexpected_message_args():
    missing = PostCodeEntry.from_redfish({"Id": "1", "MessageArgs": ["007"]})
    extra = PostCodeEntry.from_redfish({"Id": "2", "MessageArgs": ["8", "1.5", "0xAA", "x"]})

    assert missing.message_args == ["007"]
    assert missing.boot_count == 7
    assert missing.time_offset is None
    assert missing.post_code is None
    assert extra.message_args == ["8", "1.5", "0xAA", "x"]
    assert extra.post_code == "0xAA"


def test_static_page_is_deduplicated_and_marked_incomplete(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    first = _page([_post_entry(1, 1, 1.0, "0x01")], 2)
    pages = {
        f"{SYSTEM_POST}/Entries": first,
        f"{SYSTEM_POST}/Entries?$skip=1": first,
    }

    result, data, conn = _collect(
        discovered,
        pages,
        system_info,
        service_selectors=["PostCode*"],
    )

    assert result.status == ExecutionStatus.WARNING
    assert data.services[SYSTEM_POST].complete is False
    assert data.services[SYSTEM_POST].read_count == 1
    assert conn.run_get.call_count == 2


def test_max_pages_keeps_partial_service_and_marks_warning(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    pages = {
        f"{SYSTEM_POST}/Entries": _page([_post_entry(1, 1, 1.0, "0x01")], 3),
        f"{SYSTEM_POST}/Entries?$skip=1": _page([_post_entry(2, 1, 2.0, "0x02")], 3),
    }

    result, data, conn = _collect(
        discovered,
        pages,
        system_info,
        service_selectors=["PostCode*"],
        max_pages=2,
    )

    assert result.status == ExecutionStatus.WARNING
    assert data.services[SYSTEM_POST].read_count == 2
    assert data.services[SYSTEM_POST].complete is False
    assert conn.run_get.call_count == 2


def test_partial_service_failure_is_warning_and_logged_as_error(system_info):
    discovered = [
        DiscoveredLogService(SYSTEM_EVENT, {"Id": "EventLog"}),
        DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"}),
    ]
    pages = {
        f"{SYSTEM_EVENT}/Entries": _page([{"Id": "1"}], 1),
    }

    result, data, _ = _collect(discovered, pages, system_info)

    assert result.status == ExecutionStatus.WARNING
    assert list(data.services) == [SYSTEM_EVENT]
    assert data.failed_services[SYSTEM_POST].service_id == "PostCodes"
    assert any(event.priority == EventPriority.ERROR for event in result.events)


def test_no_matching_or_explicit_service_is_execution_failure(system_info):
    result, data, _ = _collect([], {}, system_info)

    assert result.status == ExecutionStatus.EXECUTION_FAILURE
    assert data is None
    assert "unmatched selectors: *" in result.message


def test_malformed_entry_is_skipped_and_the_rest_of_the_service_is_kept(system_info):
    discovered = [DiscoveredLogService(SYSTEM_EVENT, {"Id": "EventLog"})]
    pages = {
        f"{SYSTEM_EVENT}/Entries": _page(
            [
                {"Id": "1", "Message": {"unexpected": "object"}},
                {"Id": "2", "Created": "2026-01-01T00:00:00Z", "Message": "ok"},
            ],
            2,
        ),
    }

    result, data, _ = _collect(discovered, pages, system_info)

    service = data.services[SYSTEM_EVENT]
    assert [entry.id for entry in service.entries] == ["2"]
    assert service.unresolved_entries == 1
    assert service.complete is False
    assert result.status == ExecutionStatus.WARNING
    assert any("could not be parsed" in event.description for event in result.events)


def test_completeness_analyzer_errors_when_required_service_is_empty(system_info):
    data = _analysis_model(
        {
            SYSTEM_POST: LogServiceResult(
                path=SYSTEM_POST,
                service_id="PostCodes",
                kind="post_code",
                reported_count=0,
                read_count=0,
            )
        }
    )
    args = LogServicesAnalyzerArgs(required_non_empty_service_ids=["PostCode*"])

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data, args)

    assert result.status == ExecutionStatus.ERROR
    assert f"{SYSTEM_POST}=0" in result.message


def test_empty_service_is_ok_when_no_service_is_required(system_info):
    data = _analysis_model(
        {
            SYSTEM_POST: LogServiceResult(
                path=SYSTEM_POST,
                service_id="PostCodes",
                kind="post_code",
                reported_count=0,
                read_count=0,
            )
        }
    )

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data)

    assert result.status == ExecutionStatus.OK


def test_required_pattern_matching_no_collected_service_is_error(system_info):
    data = _analysis_model({SYSTEM_EVENT: _event_service(read_count=5)})
    args = LogServicesAnalyzerArgs(required_non_empty_service_ids=["PostCode*"])

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data, args)

    assert result.status == ExecutionStatus.ERROR
    assert any("PostCode*" in event.description for event in result.events)


def test_required_pattern_matched_by_populated_service_is_ok(system_info):
    data = _analysis_model(
        {
            SYSTEM_POST: LogServiceResult(
                path=SYSTEM_POST,
                service_id="PostCodes",
                kind="post_code",
                reported_count=3,
                read_count=3,
            )
        }
    )
    args = LogServicesAnalyzerArgs(required_non_empty_service_ids=["PostCode*"])

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data, args)

    assert result.status == ExecutionStatus.OK


def test_required_pattern_matching_only_failed_service_is_error(system_info):
    data = _analysis_model(
        {SYSTEM_EVENT: _event_service(read_count=5)},
        failed_services={
            SYSTEM_POST: LogServiceFailure(
                path=SYSTEM_POST, service_id="PostCodes", error="500 Internal Server Error"
            )
        },
    )
    args = LogServicesAnalyzerArgs(required_non_empty_service_ids=["PostCode*"])

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data, args)

    assert result.status == ExecutionStatus.ERROR


def test_analyzer_errors_when_no_services_were_collected(system_info):
    result = LogServicesAnalyzer(system_info=system_info).analyze_data(LogServicesDataModel())

    assert result.status == ExecutionStatus.ERROR


def test_analyzer_warns_on_incomplete_read_and_logs_only_that_event(system_info):
    data = LogServicesDataModel(
        services={
            SYSTEM_EVENT: LogServiceResult(
                path=SYSTEM_EVENT,
                service_id="EventLog",
                kind="log_entry",
                reported_count=2,
                read_count=1,
                complete=False,
                entries=[{"kind": "log_entry", "id": "1"}],
            )
        },
        unmatched_selectors=["PostCode*"],
        failed_services={
            SYSTEM_POST: LogServiceFailure(
                path=SYSTEM_POST, service_id="PostCodes", error="HTTP 500"
            )
        },
    )

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data)

    assert result.status == ExecutionStatus.WARNING
    assert len(result.events) == 1


def test_incomplete_discovery_alone_is_warning(system_info):
    data = _analysis_model(
        {SYSTEM_EVENT: _event_service()},
        incomplete_discovery_messages=["LogService discovery was incomplete"],
    )

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data)

    assert result.status == ExecutionStatus.WARNING


def test_unmatched_selector_alone_is_warning(system_info):
    data = _analysis_model(
        {SYSTEM_EVENT: _event_service()},
        unmatched_selectors=["PostCode*"],
    )

    result = LogServicesAnalyzer(system_info=system_info).analyze_data(data)

    assert result.status == ExecutionStatus.WARNING


def test_reference_only_entries_are_fetched_before_parsing(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    full = _post_entry(1, 3, 0.5, "0xAA")
    pages = {
        f"{SYSTEM_POST}/Entries": _page([{"@odata.id": full["@odata.id"]}], 1),
        full["@odata.id"]: full,
    }

    result, data, _ = _collect(discovered, pages, system_info, service_selectors=["PostCode*"])

    assert result.status == ExecutionStatus.OK
    entry = data.services[SYSTEM_POST].entries[0]
    assert entry.boot_count == 3
    assert entry.post_code == "0xAA"
    assert data.services[SYSTEM_POST].unresolved_entries == 0


def test_reference_reads_are_capped_and_not_saved_as_artifacts(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    pages: dict[str, Optional[dict[str, Any]]] = {
        f"{SYSTEM_POST}/Entries": _page(
            [{"@odata.id": f"{SYSTEM_POST}/Entries/{index}"} for index in range(5)], 5
        ),
    }
    for index in range(5):
        pages[f"{SYSTEM_POST}/Entries/{index}"] = _post_entry(index, 1, 0.5, "0xAA")

    result, data, conn = _collect(
        discovered,
        pages,
        system_info,
        service_selectors=["PostCode*"],
        max_reference_reads=2,
    )

    service = data.services[SYSTEM_POST]
    assert service.read_count == 2
    assert service.unresolved_entries == 3
    assert service.complete is False
    assert result.status == ExecutionStatus.WARNING
    assert conn.run_get.call_count == 3
    assert len(result.artifacts) == 1


def test_unresolvable_reference_entries_mark_service_incomplete(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    pages = {
        f"{SYSTEM_POST}/Entries": _page([{"@odata.id": f"{SYSTEM_POST}/Entries/1"}], 1),
    }

    result, data, _ = _collect(discovered, pages, system_info, service_selectors=["PostCode*"])

    assert result.status == ExecutionStatus.WARNING
    service = data.services[SYSTEM_POST]
    assert not service.complete
    assert service.read_count == 0
    assert service.unresolved_entries == 1


def test_incomplete_discovery_yields_warning(system_info):
    discovered = [DiscoveredLogService(SYSTEM_EVENT, {"Id": "EventLog"})]
    pages = {f"{SYSTEM_EVENT}/Entries": _page([{"Id": "1", "Created": "2026-01-01T00:00:00Z"}], 1)}

    result, data, _ = _collect(discovered, pages, system_info, discovery_complete=False)

    assert result.status == ExecutionStatus.WARNING
    assert data.incomplete_discovery_messages


def test_multi_target_keeps_each_target_and_its_discovery_problems(system_info):
    entry = {"Id": "1", "Created": "2026-01-01T00:00:00Z"}
    conn_a = _connection({f"{SYSTEM_EVENT}/Entries": _page([entry], 1)})
    conn_b = _connection({f"{SYSTEM_EVENT}/Entries": _page([entry], 1)})
    complete_by_connection = {id(conn_a): True, id(conn_b): False}

    def fake_discovery(connection, logger=None):
        return LogServiceDiscovery(
            [DiscoveredLogService(SYSTEM_EVENT, {"Id": "EventLog"})],
            complete_by_connection[id(connection)],
        )

    multi = MultiTargetRedfishConnection({"node-a": conn_a, "node-b": conn_b})
    collector = LogServicesCollector(
        system_info=system_info,
        connection=multi,
        logger=logging.getLogger("log-services-test"),
        parent="LogServicesPlugin",
    )

    with patch(DISCOVERY_PATCH, side_effect=fake_discovery):
        _result, data = collector.collect_data(LogServicesCollectorArgs())

    assert set(data.services) == {f"node-a:{SYSTEM_EVENT}", f"node-b:{SYSTEM_EVENT}"}
    assert data.incomplete_discovery_messages
    analysis = LogServicesAnalyzer(system_info=system_info).analyze_data(data)
    assert analysis.status == ExecutionStatus.WARNING


def test_duplicate_entries_within_one_page_are_not_double_counted(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    entry = _post_entry(1, 1, 1.0, "0x01")
    pages = {
        f"{SYSTEM_POST}/Entries": _page([entry, entry], 2),
        f"{SYSTEM_POST}/Entries?$skip=2": _page([], 2),
    }

    result, data, _ = _collect(discovered, pages, system_info, service_selectors=["PostCode*"])

    assert result.status == ExecutionStatus.WARNING
    assert data.services[SYSTEM_POST].read_count == 1
    assert data.services[SYSTEM_POST].complete is False


def test_repeated_page_without_count_is_incomplete(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    first_page = _page([_post_entry(1, 1, 1.0, "0x01")])
    first_page["Members@odata.nextLink"] = f"/{SYSTEM_POST}/Entries?$skip=1"
    pages = {
        f"{SYSTEM_POST}/Entries": first_page,
        f"{SYSTEM_POST}/Entries?$skip=1": first_page,
    }

    result, data, _ = _collect(discovered, pages, system_info, service_selectors=["PostCode*"])

    assert result.status == ExecutionStatus.WARNING
    assert data.services[SYSTEM_POST].complete is False


def test_malformed_entry_does_not_discard_other_services(system_info):
    discovered = [
        DiscoveredLogService(SYSTEM_EVENT, {"Id": "EventLog"}),
        DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"}),
    ]
    malformed_entry = {"Id": "1", "Created": {"not": "a string"}}
    pages = {
        f"{SYSTEM_EVENT}/Entries": _page([{"Id": "1", "Created": "2026-01-01T00:00:00Z"}], 1),
        f"{SYSTEM_POST}/Entries": _page([malformed_entry], 1),
    }

    result, data, _ = _collect(discovered, pages, system_info, service_selectors=["*"])

    assert result.status == ExecutionStatus.WARNING
    assert data.services[SYSTEM_EVENT].read_count == 1
    assert data.services[SYSTEM_EVENT].complete is True
    assert data.services[SYSTEM_POST].read_count == 0
    assert data.services[SYSTEM_POST].unresolved_entries == 1
    assert data.services[SYSTEM_POST].complete is False


def test_reference_resolving_to_reference_only_body_is_unresolved(system_info):
    discovered = [DiscoveredLogService(SYSTEM_POST, {"Id": "PostCodes"})]
    reference = {"@odata.id": f"{SYSTEM_POST}/Entries/1"}
    pages = {f"{SYSTEM_POST}/Entries": _page([reference], 1), reference["@odata.id"]: {}}

    result, data, _ = _collect(discovered, pages, system_info, service_selectors=["PostCode*"])

    assert result.status == ExecutionStatus.WARNING
    assert data.services[SYSTEM_POST].read_count == 0
    assert data.services[SYSTEM_POST].unresolved_entries == 1

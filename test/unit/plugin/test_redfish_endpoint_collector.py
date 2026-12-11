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
import logging
from unittest.mock import MagicMock

import pytest

from nodescraper.connection.redfish import RedfishGetResult
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.plugins.ooband.redfish_endpoint import (
    RedfishEndpointCollector,
    RedfishEndpointCollectorArgs,
)
from nodescraper.plugins.ooband.redfish_endpoint import endpoint_collector as ec
from nodescraper.plugins.ooband.redfish_endpoint.known_defect import KnownDefect


@pytest.fixture
def redfish_endpoint_collector(system_info, redfish_conn_mock):
    return RedfishEndpointCollector(
        system_info=system_info,
        connection=redfish_conn_mock,
    )


def test_redfish_endpoint_collector_no_uris(redfish_endpoint_collector):
    result, data = redfish_endpoint_collector.collect_data()
    assert result.status == ExecutionStatus.NOT_RAN
    assert "No collection mode configured" in result.message
    assert data is None


def test_redfish_endpoint_collector_no_uris_with_args(redfish_endpoint_collector):
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=[])
    )
    assert result.status == ExecutionStatus.NOT_RAN
    assert "No collection mode configured" in result.message
    assert data is None


def test_redfish_endpoint_collector_one_uri_success(redfish_endpoint_collector, redfish_conn_mock):
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1",
        success=True,
        data={"Name": "Root"},
        status_code=200,
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=["/redfish/v1"])
    )
    assert result.status == ExecutionStatus.OK
    assert result.message == "Collected 1 Redfish endpoint(s)"
    assert data is not None
    assert data.responses["/redfish/v1"]["Name"] == "Root"
    redfish_conn_mock.run_get.assert_called_once()
    call_path = redfish_conn_mock.run_get.call_args[0][0]
    assert call_path == "/redfish/v1" or call_path.strip("/") == "redfish/v1"


def test_redfish_endpoint_collector_uri_normalized_with_leading_slash(
    redfish_endpoint_collector, redfish_conn_mock
):
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1/Systems",
        success=True,
        data={"Members": []},
        status_code=200,
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=["redfish/v1/Systems"])
    )
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert "/redfish/v1/Systems" in data.responses or "redfish/v1/Systems" in data.responses


def test_redfish_endpoint_collector_one_fail_no_success(
    redfish_endpoint_collector, redfish_conn_mock
):
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1",
        success=False,
        error="Connection refused",
        status_code=None,
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=["/redfish/v1"])
    )
    assert result.status == ExecutionStatus.ERROR
    assert result.message.startswith("No Redfish endpoints could be read")
    assert data is None
    assert len(result.events) >= 1
    assert any(
        e.category == EventCategory.RUNTIME.value or "Redfish GET failed" in (e.description or "")
        for e in result.events
    )


def test_redfish_endpoint_collector_mixed_success_fail(
    redfish_endpoint_collector, redfish_conn_mock
):
    def run_get_side_effect(path):
        path_str = str(path)
        if "Systems" in path_str:
            return RedfishGetResult(
                path=path_str if path_str.startswith("/") else "/" + path_str,
                success=True,
                data={"Id": "1"},
                status_code=200,
            )
        return RedfishGetResult(
            path=path_str if path_str.startswith("/") else "/" + path_str,
            success=False,
            error="Not Found",
            status_code=404,
        )

    redfish_conn_mock.run_get.side_effect = run_get_side_effect
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=["/redfish/v1/Systems", "/redfish/v1/Bad"])
    )
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert len(data.responses) == 1
    keys = list(data.responses.keys())
    assert any("Systems" in k for k in keys)
    assert list(data.responses.values())[0].get("Id") == "1"


def test_normalize_path_empty_or_invalid():
    api = "redfish/v1"
    assert ec._normalize_path("", api) == ""
    assert ec._normalize_path(None, api) == ""  # type: ignore[arg-type]
    assert ec._normalize_path("  ", api) == ""


def test_normalize_path_relative_path():
    api = "redfish/v1"
    assert ec._normalize_path("/redfish/v1", api) == "/redfish/v1"
    assert ec._normalize_path("/redfish/v1/", api) == "/redfish/v1"
    assert ec._normalize_path("redfish/v1/Systems", api) == "/redfish/v1/Systems"
    assert ec._normalize_path("  /redfish/v1/Chassis  ", api) == "/redfish/v1/Chassis"


def test_normalize_path_full_url():
    api = "redfish/v1"
    assert ec._normalize_path("https://host/redfish/v1/Systems", api) == "/redfish/v1/Systems"
    assert ec._normalize_path("http://bmc/redfish/v1", api) == "/redfish/v1"


def test_normalize_path_outside_api_root():
    api = "redfish/v1"
    assert ec._normalize_path("/other/root", api) == ""
    assert ec._normalize_path("https://host/other/path", api) == ""


def test_extract_odata_ids_empty():
    assert ec._extract_odata_ids({}) == []
    assert ec._extract_odata_ids([]) == []
    assert ec._extract_odata_ids("x") == []


def test_extract_odata_ids_single():
    assert ec._extract_odata_ids({"@odata.id": "/redfish/v1"}) == ["/redfish/v1"]
    assert ec._extract_odata_ids({"@odata.id": "https://host/redfish/v1"}) == [
        "https://host/redfish/v1"
    ]


def test_extract_odata_ids_members():
    body = {
        "Members": [
            {"@odata.id": "/redfish/v1/Systems/1"},
            {"@odata.id": "/redfish/v1/Systems/2"},
        ]
    }
    assert set(ec._extract_odata_ids(body)) == {"/redfish/v1/Systems/1", "/redfish/v1/Systems/2"}


def test_extract_odata_ids_nested_and_members():
    body = {
        "@odata.id": "/redfish/v1",
        "Systems": {"@odata.id": "/redfish/v1/Systems", "Members": []},
        "Chassis": {
            "Members": [{"@odata.id": "/redfish/v1/Chassis/1"}],
        },
    }
    ids = ec._extract_odata_ids(body)
    assert "/redfish/v1" in ids
    assert "/redfish/v1/Systems" in ids
    assert "/redfish/v1/Chassis/1" in ids


def test_uris_from_args_none():
    assert ec._uris_from_args(None) == []


def test_uris_from_args_empty():
    assert ec._uris_from_args(RedfishEndpointCollectorArgs(uris=[])) == []


def test_uris_from_args_with_uris():
    args = RedfishEndpointCollectorArgs(uris=["/redfish/v1", "/redfish/v1/Systems"])
    assert ec._uris_from_args(args) == ["/redfish/v1", "/redfish/v1/Systems"]


def test_fetch_one_calls_run_get():
    conn = MagicMock()
    conn.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=True, data={}, status_code=200
    )
    out = ec._fetch_one(conn, "/redfish/v1")
    conn.run_get.assert_called_once_with("/redfish/v1")
    assert out.success is True
    assert out.path == "/redfish/v1"


def test_fetch_one_paged_calls_run_get_paged():
    conn = MagicMock()
    conn.run_get_paged.return_value = RedfishGetResult(
        path="/redfish/v1/Systems",
        success=True,
        data={"Members": []},
        status_code=200,
    )
    out = ec._fetch_one_paged(conn, "/redfish/v1/Systems", max_pages=42)
    conn.run_get_paged.assert_called_once_with("/redfish/v1/Systems", max_pages=42)
    assert out.success is True


def test_run_redfish_get_paged_appends_artifact_when_enabled(
    redfish_endpoint_collector, redfish_conn_mock
):
    redfish_conn_mock.run_get_paged.return_value = RedfishGetResult(
        path="/redfish/v1/Systems",
        success=True,
        data={"Members": []},
        status_code=200,
    )
    redfish_endpoint_collector.result.artifacts.clear()
    res = redfish_endpoint_collector._run_redfish_get_paged(
        "/redfish/v1/Systems", max_pages=5, log_artifact=True
    )
    redfish_conn_mock.run_get_paged.assert_called_once_with("/redfish/v1/Systems", max_pages=5)
    assert res.success is True
    assert len(redfish_endpoint_collector.result.artifacts) == 1


def test_run_redfish_get_paged_skips_artifact_when_disabled(
    redfish_endpoint_collector, redfish_conn_mock
):
    redfish_conn_mock.run_get_paged.return_value = RedfishGetResult(
        path="/x",
        success=True,
        data={"Members": []},
        status_code=200,
    )
    redfish_endpoint_collector.result.artifacts.clear()
    redfish_endpoint_collector._run_redfish_get_paged("/x", log_artifact=False)
    assert len(redfish_endpoint_collector.result.artifacts) == 0


def test_collect_follow_next_link_sequential_uses_run_get_paged(
    redfish_endpoint_collector, redfish_conn_mock
):
    redfish_conn_mock.run_get_paged.return_value = RedfishGetResult(
        path="/redfish/v1/Systems",
        success=True,
        data={"Members": [{"@odata.id": "/redfish/v1/Systems/1"}], "Members@odata.count": 1},
        status_code=200,
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=["/redfish/v1/Systems"],
            follow_next_link=True,
            max_pages=50,
        )
    )
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert data.responses["/redfish/v1/Systems"]["Members@odata.count"] == 1
    redfish_conn_mock.run_get_paged.assert_called_once_with("/redfish/v1/Systems", max_pages=50)
    redfish_conn_mock.run_get.assert_not_called()


def test_collect_follow_next_link_concurrent_uses_connection_copy(
    redfish_endpoint_collector, redfish_conn_mock
):
    copy_a = MagicMock()
    copy_b = MagicMock()
    copies = [copy_a, copy_b]

    def next_copy():
        return copies.pop(0) if copies else MagicMock()

    redfish_conn_mock.copy.side_effect = next_copy

    copy_a.run_get_paged.return_value = RedfishGetResult(
        path="/a",
        success=True,
        data={"Members": []},
        status_code=200,
    )
    copy_b.run_get_paged.return_value = RedfishGetResult(
        path="/b",
        success=True,
        data={"Members": []},
        status_code=200,
    )

    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=["/a", "/b"],
            max_workers=2,
            follow_next_link=True,
            max_pages=10,
        )
    )
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert len(data.responses) == 2
    copy_a.run_get_paged.assert_called_once_with("/a", max_pages=10)
    copy_b.run_get_paged.assert_called_once_with("/b", max_pages=10)
    assert redfish_conn_mock.copy.call_count == 2
    assert len(result.artifacts) == 2


def test_discover_tree_single_root():
    conn = MagicMock()
    conn.run_get.return_value = RedfishGetResult(
        path="/redfish/v1",
        success=True,
        data={"@odata.id": "/redfish/v1", "Name": "Root"},
        status_code=200,
    )
    paths, responses, results = ec._discover_tree(
        conn, api_root="redfish/v1", max_depth=2, max_endpoints=0
    )
    assert paths == ["/redfish/v1"]
    assert list(responses.keys()) == ["/redfish/v1"]
    assert responses["/redfish/v1"]["Name"] == "Root"
    assert len(results) == 1
    conn.run_get.assert_called_once_with("/redfish/v1")


def test_discover_tree_follows_links():
    conn = MagicMock()
    root_data = {
        "@odata.id": "/redfish/v1",
        "Systems": {"@odata.id": "/redfish/v1/Systems"},
    }
    systems_data = {
        "@odata.id": "/redfish/v1/Systems",
        "Members": [{"@odata.id": "/redfish/v1/Systems/1"}],
    }
    system1_data = {"@odata.id": "/redfish/v1/Systems/1", "Id": "1"}

    def run_get(path):
        if path == "/redfish/v1":
            return RedfishGetResult(path=path, success=True, data=root_data, status_code=200)
        if path == "/redfish/v1/Systems":
            return RedfishGetResult(path=path, success=True, data=systems_data, status_code=200)
        if path == "/redfish/v1/Systems/1":
            return RedfishGetResult(path=path, success=True, data=system1_data, status_code=200)
        return RedfishGetResult(path=path, success=False, error="Not Found", status_code=404)

    conn.run_get.side_effect = run_get
    paths, responses, results = ec._discover_tree(
        conn, api_root="redfish/v1", max_depth=3, max_endpoints=0
    )
    assert "/redfish/v1" in paths
    assert "/redfish/v1/Systems" in paths
    assert "/redfish/v1/Systems/1" in paths
    assert responses["/redfish/v1"]["@odata.id"] == "/redfish/v1"
    assert responses["/redfish/v1/Systems"]["@odata.id"] == "/redfish/v1/Systems"
    assert responses["/redfish/v1/Systems/1"]["Id"] == "1"
    assert len(results) >= 3


def test_discover_tree_respects_max_depth():
    conn = MagicMock()
    root_data = {"@odata.id": "/redfish/v1", "Systems": {"@odata.id": "/redfish/v1/Systems"}}
    systems_data = {
        "@odata.id": "/redfish/v1/Systems",
        "Members": [{"@odata.id": "/redfish/v1/Systems/1"}],
    }

    def run_get(path):
        if path == "/redfish/v1":
            return RedfishGetResult(path=path, success=True, data=root_data, status_code=200)
        if path == "/redfish/v1/Systems":
            return RedfishGetResult(path=path, success=True, data=systems_data, status_code=200)
        return RedfishGetResult(path=path, success=True, data={}, status_code=200)

    conn.run_get.side_effect = run_get
    paths, responses, results = ec._discover_tree(
        conn, api_root="redfish/v1", max_depth=1, max_endpoints=0
    )
    assert "/redfish/v1" in paths
    assert "/redfish/v1/Systems" not in paths
    assert len(responses) == 1


def test_discover_tree_respects_max_endpoints():
    conn = MagicMock()
    conn.run_get.return_value = RedfishGetResult(
        path="/redfish/v1",
        success=True,
        data={"@odata.id": "/redfish/v1", "Systems": {"@odata.id": "/redfish/v1/Systems"}},
        status_code=200,
    )
    paths, responses, results = ec._discover_tree(
        conn, api_root="redfish/v1", max_depth=5, max_endpoints=1
    )
    assert len(paths) == 1
    assert len(responses) == 1
    conn.run_get.assert_called_once()


def test_collect_data_discover_tree_success(redfish_endpoint_collector, redfish_conn_mock):
    redfish_conn_mock.api_root = "redfish/v1"
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1",
        success=True,
        data={"@odata.id": "/redfish/v1", "Name": "Root"},
        status_code=200,
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(discover_tree=True)
    )
    assert result.status == ExecutionStatus.OK
    assert result.message == "Collected 1 Redfish endpoint(s) from tree"
    assert data is not None
    assert "/redfish/v1" in data.responses
    assert data.responses["/redfish/v1"]["Name"] == "Root"


def test_collect_data_discover_tree_no_responses(redfish_endpoint_collector, redfish_conn_mock):
    redfish_conn_mock.api_root = "redfish/v1"
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=False, error="Connection refused", status_code=None
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(discover_tree=True)
    )
    assert result.status == ExecutionStatus.ERROR
    assert result.message.startswith("No Redfish endpoints discovered from tree")
    assert data is None


def test_collect_data_concurrent_two_uris(redfish_endpoint_collector, redfish_conn_mock):
    redfish_conn_mock.copy.return_value = redfish_conn_mock
    call_count = 0

    def run_get(path):
        nonlocal call_count
        call_count += 1
        return RedfishGetResult(
            path=path if path.startswith("/") else "/" + path,
            success=True,
            data={"path": path},
            status_code=200,
        )

    redfish_conn_mock.run_get.side_effect = run_get
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=["/redfish/v1", "/redfish/v1/Systems"], max_workers=2
        )
    )
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert len(data.responses) == 2
    assert "/redfish/v1" in data.responses or "redfish/v1" in data.responses
    assert any("Systems" in k for k in data.responses)
    assert redfish_conn_mock.copy.called


@MagicMock
def _ok_post_resp():
    resp = MagicMock()
    resp.ok = True
    resp.status_code = 200
    resp.content = b"{}"
    resp.json.return_value = {}
    return resp


def test_clear_log_uris_posted_after_successful_collection(
    redfish_endpoint_collector, redfish_conn_mock
):
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=True, data={"Name": "Root"}, status_code=200
    )
    resp = MagicMock()
    resp.ok = True
    resp.status_code = 200
    resp.content = b"{}"
    resp.reason = "OK"
    redfish_conn_mock.post.return_value = resp

    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=["/redfish/v1"],
            clear_log_uris=[
                "/redfish/v1/Systems/UBB/LogServices/DiagLogs/Actions/LogService.ClearLog"
            ],
        )
    )
    assert result.status == ExecutionStatus.OK
    redfish_conn_mock.post.assert_called_once_with(
        "/redfish/v1/Systems/UBB/LogServices/DiagLogs/Actions/LogService.ClearLog",
        json={},
    )


def test_clear_log_uris_failure_downgrades_to_warning(
    redfish_endpoint_collector, redfish_conn_mock
):
    from nodescraper.enums import EventPriority

    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=True, data={"Name": "Root"}, status_code=200
    )
    resp = MagicMock()
    resp.ok = False
    resp.status_code = 500
    resp.reason = "Internal Server Error"
    resp.content = b""
    redfish_conn_mock.post.return_value = resp

    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=["/redfish/v1"],
            clear_log_uris=["/some/ClearLog"],
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert "log store(s) failed to clear" in result.message
    warning_events = [e for e in result.events if e.priority == EventPriority.WARNING]
    assert any("Failed to clear" in e.description for e in warning_events)


def test_clear_log_uris_not_posted_when_passive(system_info, redfish_conn_mock):
    from nodescraper.enums import SystemInteractionLevel

    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=True, data={"Name": "Root"}, status_code=200
    )
    from nodescraper.plugins.ooband.redfish_endpoint import RedfishEndpointCollector

    collector = RedfishEndpointCollector(
        system_info=system_info,
        connection=redfish_conn_mock,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
    )
    result, data = collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=["/redfish/v1"],
            clear_log_uris=["/some/ClearLog"],
        )
    )
    assert result.status == ExecutionStatus.OK
    redfish_conn_mock.post.assert_not_called()


def test_clear_log_uris_empty_list_no_post(redfish_endpoint_collector, redfish_conn_mock):
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=True, data={"Name": "Root"}, status_code=200
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=["/redfish/v1"], clear_log_uris=[])
    )
    assert result.status == ExecutionStatus.OK
    redfish_conn_mock.post.assert_not_called()


def test_clear_log_uris_not_posted_when_collection_fails(
    redfish_endpoint_collector, redfish_conn_mock
):
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=False, error="Timeout", status_code=None
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=["/redfish/v1"],
            clear_log_uris=["/some/ClearLog"],
        )
    )
    assert result.status == ExecutionStatus.ERROR
    redfish_conn_mock.post.assert_not_called()


def test_clear_log_uris_multiple_uris_all_posted(redfish_endpoint_collector, redfish_conn_mock):
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path="/redfish/v1", success=True, data={"Name": "Root"}, status_code=200
    )
    resp = MagicMock()
    resp.ok = True
    resp.status_code = 200
    resp.content = b"{}"
    resp.reason = "OK"
    redfish_conn_mock.post.return_value = resp

    clear_uris = ["/clear/a", "/clear/b"]
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=["/redfish/v1"], clear_log_uris=clear_uris)
    )
    assert result.status == ExecutionStatus.OK
    assert redfish_conn_mock.post.call_count == 2
    posted_paths = {call.args[0] for call in redfish_conn_mock.post.call_args_list}
    assert "/clear/a" in posted_paths
    assert "/clear/b" in posted_paths


def test_discover_tree_skips_oem_origin_and_fragments():
    conn = MagicMock()
    root = {
        "@odata.id": "/redfish/v1",
        "Systems": {"@odata.id": "/redfish/v1/Systems"},
        "Oem": {"Secret": {"@odata.id": "/redfish/v1/Oem/Secret"}},
        "OriginOfCondition": {"@odata.id": "/redfish/v1/Chassis/other"},
        "Assembly": {"@odata.id": "/redfish/v1/Chassis/1/Assembly#/Assemblies/0"},
    }
    systems = {"@odata.id": "/redfish/v1/Systems", "Members": []}

    def run_get(path):
        body = root if path == "/redfish/v1" else systems
        return RedfishGetResult(path=path, success=True, data=body, status_code=200)

    conn.run_get.side_effect = run_get
    paths, responses, _results = ec._discover_tree(
        conn, api_root="redfish/v1", max_depth=3, max_endpoints=0
    )
    assert "/redfish/v1/Systems" in paths
    assert "/redfish/v1/Oem/Secret" not in responses
    assert "/redfish/v1/Chassis/other" not in responses
    assert "/redfish/v1/Chassis/1/Assembly" not in responses


def test_discover_tree_keeps_collection_pages_separate():
    conn = MagicMock()
    first = "/redfish/v1/Managers/bmc/LogServices/EventLog/Entries"
    second = first + "?$skip=2"
    pages = {
        "/redfish/v1": {
            "@odata.id": "/redfish/v1",
            "Managers": {"@odata.id": "/redfish/v1/Managers"},
        },
        "/redfish/v1/Managers": {
            "@odata.id": "/redfish/v1/Managers",
            "Members": [{"@odata.id": "/redfish/v1/Managers/bmc"}],
        },
        "/redfish/v1/Managers/bmc": {
            "@odata.id": "/redfish/v1/Managers/bmc",
            "LogServices": {"@odata.id": "/redfish/v1/Managers/bmc/LogServices"},
        },
        "/redfish/v1/Managers/bmc/LogServices": {
            "@odata.id": "/redfish/v1/Managers/bmc/LogServices",
            "Members": [{"@odata.id": "/redfish/v1/Managers/bmc/LogServices/EventLog"}],
        },
        "/redfish/v1/Managers/bmc/LogServices/EventLog": {
            "@odata.id": "/redfish/v1/Managers/bmc/LogServices/EventLog",
            "Entries": {"@odata.id": first},
        },
        first: {
            "@odata.id": first,
            "Members": [{"@odata.id": first + "/1"}, {"@odata.id": first + "/2"}],
            "Members@odata.nextLink": second,
        },
        second: {
            "@odata.id": second,
            "Members": [{"@odata.id": first + "/3"}],
        },
        first + "/1": {"@odata.id": first + "/1", "Id": "1"},
        first + "/3": {"@odata.id": first + "/3", "Id": "3"},
    }

    def run_get(path):
        body = pages.get(path)
        if body is None:
            return RedfishGetResult(path=path, success=False, error="missing", status_code=404)
        return RedfishGetResult(path=path, success=True, data=body, status_code=200)

    conn.run_get.side_effect = run_get
    _paths, responses, _results = ec._discover_tree(
        conn,
        api_root="redfish/v1",
        max_depth=8,
        max_endpoints=0,
        max_collection_pages=2,
        max_log_entry_members=1,
    )
    assert responses[first]["Members@odata.nextLink"] == second
    assert second in responses
    assert responses[second]["Members"][0]["@odata.id"] == first + "/3"
    assert first + "/1" in responses
    assert first + "/2" not in responses
    assert first + "/3" in responses


def test_passed_uri_http_500_logs_warning_event(redfish_endpoint_collector, redfish_conn_mock):
    uri = "/redfish/v1/Systems/1/LogServices/Log1"
    redfish_endpoint_collector.logger = MagicMock()
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path=uri,
        success=False,
        error=f"GET {uri} failed: 500 Internal Server Error",
        status_code=500,
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=[uri])
    )
    assert result.status == ExecutionStatus.ERROR
    assert data is None
    event = next(item for item in result.events if "HTTP 500" in item.description)
    assert uri in event.description
    assert event.priority == EventPriority.WARNING
    assert event.data["uri"] == uri
    assert event.data["http_status"] == 500
    assert event.data["known_defect"] is False
    levels = [call.args[0] for call in redfish_endpoint_collector.logger.log.call_args_list]
    assert logging.WARNING in levels


def test_known_http_500_is_warning_not_collection_error(
    redfish_endpoint_collector, redfish_conn_mock
):
    uri = "/redfish/v1/Systems/1/LogServices/Log1"
    redfish_endpoint_collector.logger = MagicMock()
    redfish_conn_mock.run_get.return_value = RedfishGetResult(
        path=uri,
        success=False,
        error=f"GET {uri} failed: 500 Internal Server Error",
        status_code=500,
    )
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=[uri],
            known_defects=[KnownDefect(uri=uri, http_status=500)],
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert data is not None
    assert data.responses == {}
    assert data.http_statuses[uri] == 500
    assert any("HTTP 500" in item.description for item in result.events)
    levels = [call.args[0] for call in redfish_endpoint_collector.logger.log.call_args_list]
    assert logging.WARNING in levels


def test_known_http_500_with_other_success_stays_warning(
    redfish_endpoint_collector, redfish_conn_mock
):
    good = "/redfish/v1/Systems/1"
    bad = "/redfish/v1/Systems/1/LogServices/Log1"

    def run_get(path):
        if path == good:
            return RedfishGetResult(path=path, success=True, data={"Id": "1"}, status_code=200)
        return RedfishGetResult(
            path=path,
            success=False,
            error="GET failed: 500 Internal Server Error",
            status_code=500,
        )

    redfish_conn_mock.copy.return_value = redfish_conn_mock
    redfish_conn_mock.run_get.side_effect = run_get
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=[good, bad],
            max_workers=2,
            known_defects=[KnownDefect(uri=bad, http_status=500)],
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert data is not None
    assert data.responses[good]["Id"] == "1"
    assert data.http_statuses[bad] == 500
    assert any(bad in item.description and "HTTP 500" in item.description for item in result.events)


def _partial_paged_result(path: str, status_code: int) -> RedfishGetResult:
    return RedfishGetResult(
        path=path,
        success=True,
        data={"Members": [{"@odata.id": f"{path}/1"}]},
        status_code=status_code,
    )


def test_later_page_http_500_is_a_collection_failure(redfish_endpoint_collector, redfish_conn_mock):
    uri = "/redfish/v1/Systems/1/LogServices/Log1/Entries"
    redfish_conn_mock.run_get_paged.return_value = _partial_paged_result(uri, 500)
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=[uri], follow_next_link=True)
    )
    assert result.status == ExecutionStatus.ERROR
    assert data is None
    event = next(item for item in result.events if "HTTP 500" in item.description)
    assert event.priority == EventPriority.WARNING
    assert event.data["known_defect"] is False


def test_later_page_http_500_known_defect_keeps_status_not_partial_body(
    redfish_endpoint_collector, redfish_conn_mock
):
    uri = "/redfish/v1/Systems/1/LogServices/Log1/Entries"
    redfish_conn_mock.run_get_paged.return_value = _partial_paged_result(uri, 500)
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=[uri],
            follow_next_link=True,
            known_defects=[KnownDefect(uri=uri, http_status=500)],
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert data is not None
    assert data.responses == {}
    assert data.http_statuses[uri] == 500


def test_later_page_http_500_concurrent_keeps_other_responses(
    redfish_endpoint_collector, redfish_conn_mock
):
    good = "/redfish/v1/Systems/1"
    bad = "/redfish/v1/Systems/1/LogServices/Log1/Entries"

    def run_get_paged(path, max_pages=200):
        if path == good:
            return RedfishGetResult(path=path, success=True, data={"Id": "1"}, status_code=200)
        return _partial_paged_result(path, 500)

    redfish_conn_mock.copy.return_value = redfish_conn_mock
    redfish_conn_mock.run_get_paged.side_effect = run_get_paged
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            uris=[good, bad],
            max_workers=2,
            follow_next_link=True,
            known_defects=[KnownDefect(uri=bad, http_status=500)],
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert data is not None
    assert list(data.responses) == [good]
    assert data.http_statuses == {bad: 500}


def test_later_page_http_error_status_is_named_in_the_event(
    redfish_endpoint_collector, redfish_conn_mock
):
    uri = "/redfish/v1/Systems/1/LogServices/Log1/Entries"
    redfish_conn_mock.run_get_paged.return_value = _partial_paged_result(uri, 404)
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(uris=[uri], follow_next_link=True)
    )
    assert result.status == ExecutionStatus.ERROR
    assert data is None
    assert any("HTTP 404 on a later collection page" in item.description for item in result.events)


def _tree_run_get(child: str):
    def run_get(path):
        if path == "/redfish/v1":
            return RedfishGetResult(
                path=path,
                success=True,
                data={"@odata.id": "/redfish/v1", "Systems": {"@odata.id": child}},
                status_code=200,
            )
        return RedfishGetResult(
            path=path,
            success=False,
            error=f"GET {path} failed: 500 Internal Server Error",
            status_code=500,
        )

    return run_get


def test_tree_discovery_honors_known_http_500_defect(redfish_endpoint_collector, redfish_conn_mock):
    child = "/redfish/v1/Systems"
    redfish_conn_mock.api_root = "redfish/v1"
    redfish_conn_mock.run_get.side_effect = _tree_run_get(child)
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(
            discover_tree=True,
            known_defects=[KnownDefect(uri=child, http_status=500)],
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert f"known defect HTTP 500 for {child}" in result.message
    assert data is not None
    assert list(data.responses) == ["/redfish/v1"]
    assert data.http_statuses == {child: 500}
    event = next(item for item in result.events if "HTTP 500" in item.description)
    assert event.data["known_defect"] is True


def test_tree_discovery_http_500_without_known_defect_is_not_recorded(
    redfish_endpoint_collector, redfish_conn_mock
):
    child = "/redfish/v1/Systems"
    redfish_conn_mock.api_root = "redfish/v1"
    redfish_conn_mock.run_get.side_effect = _tree_run_get(child)
    result, data = redfish_endpoint_collector.collect_data(
        args=RedfishEndpointCollectorArgs(discover_tree=True)
    )
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert data.http_statuses == {}
    event = next(item for item in result.events if "HTTP 500" in item.description)
    assert event.data["known_defect"] is False

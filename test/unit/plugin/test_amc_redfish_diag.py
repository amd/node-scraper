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
from unittest.mock import patch

import pytest

from nodescraper.connection.redfish import (
    AmcRedfishSshProxyConnectionManager,
    RedfishGetResult,
)
from nodescraper.enums import EventPriority, ExecutionStatus
from nodescraper.pluginregistry import PluginRegistry
from nodescraper.plugins.ooband.amc_redfish_diag import (
    AmcDiagCollectionSpec,
    AmcRedfishDiagCollector,
    AmcRedfishDiagCollectorArgs,
    AmcRedfishDiagPlugin,
)
from nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_analyzer import (
    AmcDiagAnalyzer,
)
from nodescraper.plugins.ooband.amc_redfish_diag.analyzer_args import (
    AmcDiagAnalyzerArgs,
)
from nodescraper.taskresulthooks.filesystemloghook import FileSystemLogHook


@pytest.fixture
def amc_collector(system_info, redfish_conn_mock):
    redfish_conn_mock.api_root = "redfish/v1"
    return AmcRedfishDiagCollector(
        system_info=system_info,
        connection=redfish_conn_mock,
    )


def test_amc_redfish_diag_plugin_registers():
    assert AmcRedfishDiagPlugin.is_valid()
    assert AmcRedfishDiagPlugin.CONNECTION_TYPE is AmcRedfishSshProxyConnectionManager
    assert "AmcRedfishDiagPlugin" in PluginRegistry().plugins
    assert "RedfishSshProxyConnectionManager" in PluginRegistry().connection_managers
    assert "AmcRedfishSshProxyConnectionManager" in PluginRegistry().connection_managers


def test_amc_redfish_diag_plugin_has_analyzer():
    assert AmcRedfishDiagPlugin.ANALYZER is AmcDiagAnalyzer
    assert AmcRedfishDiagPlugin.ANALYZER_ARGS is AmcDiagAnalyzerArgs


def test_amc_collector_no_jobs(amc_collector):
    result, data = amc_collector.collect_data(args=AmcRedfishDiagCollectorArgs(collections=[]))
    assert result.status == ExecutionStatus.NOT_RAN
    assert data is None


def _get_side_effect(path):
    p = str(path)
    if p.endswith("/LogServices"):
        if "Managers" in p:
            oid = "/redfish/v1/Managers/dummy-amc/LogServices/Dump"
        else:
            oid = "/redfish/v1/Systems/dummy-system/LogServices/DiagLogs"
        return RedfishGetResult(
            path=p,
            success=True,
            data={"Members": [{"@odata.id": oid}]},
            status_code=200,
        )
    if p.endswith("/Dump") or p.endswith("/DiagLogs"):
        return RedfishGetResult(
            path=p,
            success=True,
            data={"Actions": {"#LogService.CollectDiagnosticData": {}}},
            status_code=200,
        )
    return RedfishGetResult(path=p, success=False, error="unexpected", status_code=404)


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_amc_collector_runs_manager_and_system_jobs(mock_collect, amc_collector):
    mock_collect.return_value = (b"archive", {"Id": "1"}, None)
    amc_collector.connection.run_get.side_effect = _get_side_effect
    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            system_ids=["dummy-system"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
                AmcDiagCollectionSpec(
                    root="Systems",
                    diagnostic_data_type="OEM",
                    oem_data_type="AllLogs",
                ),
            ],
        )
    )
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert "Managers:Manager" in data.results
    assert "Systems:OEM:AllLogs" in data.results
    assert mock_collect.call_count == 2
    first_kwargs = mock_collect.call_args_list[0].kwargs
    assert first_kwargs["diagnostic_data_type"] == "Manager"
    second_kwargs = mock_collect.call_args_list[1].kwargs
    assert second_kwargs["diagnostic_data_type"] == "OEM"
    assert second_kwargs["oem_diagnostic_type"] == "AllLogs"


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_amc_collector_missing_log_service(mock_collect, amc_collector):
    amc_collector.connection.run_get.return_value = RedfishGetResult(
        path="/redfish/v1/Managers/dummy-amc/LogServices",
        success=True,
        data={"Members": []},
        status_code=200,
    )
    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            system_ids=["dummy-system"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
        )
    )
    assert result.status == ExecutionStatus.ERROR
    assert data is not None
    assert data.results["Managers:Manager"].success is False
    mock_collect.assert_not_called()


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_amc_collector_output_dir_is_diag_logs(
    mock_collect, system_info, redfish_conn_mock, tmp_path
):
    mock_collect.return_value = (b"archive", {"Id": "1"}, None)
    redfish_conn_mock.api_root = "redfish/v1"
    redfish_conn_mock.run_get.side_effect = _get_side_effect
    collector = AmcRedfishDiagCollector(
        system_info=system_info,
        connection=redfish_conn_mock,
        log_path=str(tmp_path),
    )
    collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
        )
    )
    output_dir = mock_collect.call_args.kwargs["output_dir"]
    assert output_dir == (tmp_path / "diag_logs").resolve()
    assert not output_dir.exists()


def _both_collections():
    return [
        AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
        AmcDiagCollectionSpec(root="Systems", diagnostic_data_type="OEM", oem_data_type="AllLogs"),
    ]


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_amc_collector_partial_failure_is_warning(mock_collect, amc_collector):
    def side_effect(conn, log_service_path, diagnostic_data_type, **kwargs):
        if diagnostic_data_type == "Manager":
            return (None, None, "LogEntry GET failed")
        return (b"archive", {"Id": "34"}, None)

    mock_collect.side_effect = side_effect
    amc_collector.connection.run_get.side_effect = _get_side_effect
    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            system_ids=["dummy-system"],
            collections=_both_collections(),
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert data.results["Managers:Manager"].success is False
    assert data.results["Systems:OEM:AllLogs"].success is True
    warnings = [e for e in result.events if e.priority == EventPriority.WARNING]
    assert len(warnings) == 1
    assert warnings[0].description == "AMC diag Managers:Manager: error"
    assert warnings[0].data["response_body"] == "LogEntry GET failed"


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_amc_collector_all_failed_is_error_with_event_per_failure(mock_collect, amc_collector):
    mock_collect.return_value = (None, None, "LogEntry GET failed")
    amc_collector.connection.run_get.side_effect = _get_side_effect
    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            system_ids=["dummy-system"],
            collections=_both_collections(),
        )
    )
    assert result.status == ExecutionStatus.ERROR
    assert all(not r.success for r in data.results.values())
    warnings = [e for e in result.events if e.priority == EventPriority.WARNING]
    assert len(warnings) == 2


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_amc_collector_redfish_body_stays_on_event_not_description(mock_collect, amc_collector):
    body = '{"error":{"code":"Base.1.21.ResourceInUse",' '"message":"The resource is in use."}}'
    full = f"Unexpected status 503 for CollectDiagnosticData: {body}"
    mock_collect.return_value = (None, None, full)
    amc_collector.connection.run_get.side_effect = _get_side_effect
    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
        )
    )
    warning = result.events[0]
    assert warning.description == "AMC diag Managers:Manager: error"
    assert warning.data["response_body"] == full
    assert data.results["Managers:Manager"].error == full
    assert "{" not in result.message


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_amc_collector_logs_event_for_ssh_failure(mock_collect, amc_collector):
    mock_collect.return_value = (None, None, "Timeout opening channel.")
    amc_collector.connection.run_get.side_effect = _get_side_effect
    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
        )
    )
    warning = result.events[0]
    assert warning.description == "AMC diag Managers:Manager: error"
    assert warning.data["response_body"] == "Timeout opening channel."
    assert data.results["Managers:Manager"].error == "Timeout opening channel."


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
def test_failed_collection_skips_diag_logs_and_writes_events(
    mock_collect, system_info, redfish_conn_mock, tmp_path
):
    full = (
        "Unexpected status 503 for CollectDiagnosticData: "
        '{"error":{"code":"Base.1.21.ResourceInUse","message":"The resource is in use."}}'
    )
    mock_collect.return_value = (None, None, full)
    redfish_conn_mock.api_root = "redfish/v1"
    redfish_conn_mock.run_get.side_effect = _get_side_effect
    collector = AmcRedfishDiagCollector(
        system_info=system_info,
        connection=redfish_conn_mock,
        log_path=str(tmp_path),
        task_result_hooks=[FileSystemLogHook(log_base_path=str(tmp_path), include_task_path=False)],
    )
    result, _data = collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
        )
    )
    assert result.status == ExecutionStatus.ERROR
    assert not (tmp_path / "diag_logs").exists()
    event_log = (tmp_path / "events.json").read_text(encoding="utf-8")
    assert "ResourceInUse" in event_log
    assert "The resource is in use." in event_log


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector._parse_clear_endpoint")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.clear_redfish_logs")
def test_amc_clear_logs_called_after_success(mock_clear, mock_parse, mock_collect, amc_collector):
    from nodescraper.connection.redfish.redfish_clear_log import (
        ClearLogEndpoint,
        ClearLogResult,
    )

    mock_collect.return_value = (b"archive", {"Id": "1"}, None)
    amc_collector.connection.run_get.side_effect = _get_side_effect
    endpoint = ClearLogEndpoint(
        path="/redfish/v1/Managers/dummy-amc/LogServices/Dump/Actions/LogService.ClearLog"
    )
    mock_parse.return_value = endpoint
    mock_clear.return_value = [ClearLogResult(path=endpoint.path, success=True, status_code=200)]

    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            system_ids=["dummy-system"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
            clear_logs_after_collection=True,
        )
    )
    assert result.status == ExecutionStatus.OK
    mock_parse.assert_called_once()
    mock_clear.assert_called_once()


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector._parse_clear_endpoint")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.clear_redfish_logs")
def test_amc_clear_logs_not_called_when_all_failed(
    mock_clear, mock_parse, mock_collect, amc_collector
):
    mock_collect.return_value = (None, None, "Task timeout")
    amc_collector.connection.run_get.side_effect = _get_side_effect

    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
            clear_logs_after_collection=True,
        )
    )
    assert result.status == ExecutionStatus.ERROR
    mock_parse.assert_not_called()
    mock_clear.assert_not_called()


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector._parse_clear_endpoint")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.clear_redfish_logs")
def test_amc_clear_log_failure_downgrades_ok_to_warning(
    mock_clear, mock_parse, mock_collect, amc_collector
):
    from nodescraper.connection.redfish.redfish_clear_log import (
        ClearLogEndpoint,
        ClearLogResult,
    )

    mock_collect.return_value = (b"archive", {"Id": "1"}, None)
    amc_collector.connection.run_get.side_effect = _get_side_effect
    endpoint = ClearLogEndpoint(path="/some/ClearLog")
    mock_parse.return_value = endpoint
    mock_clear.return_value = [
        ClearLogResult(path=endpoint.path, success=False, status_code=503, error="Server Error")
    ]

    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
            clear_logs_after_collection=True,
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert "log store(s) failed to clear" in result.message
    warning_events = [e for e in result.events if e.priority == EventPriority.WARNING]
    assert any("Failed to clear" in e.description for e in warning_events)


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector._parse_clear_endpoint")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.clear_redfish_logs")
def test_amc_clear_logs_skipped_when_passive(
    mock_clear, mock_parse, mock_collect, system_info, redfish_conn_mock
):
    from nodescraper.enums import SystemInteractionLevel

    mock_collect.return_value = (b"archive", {"Id": "1"}, None)
    redfish_conn_mock.api_root = "redfish/v1"
    redfish_conn_mock.run_get.side_effect = _get_side_effect
    collector = AmcRedfishDiagCollector(
        system_info=system_info,
        connection=redfish_conn_mock,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
    )
    result, data = collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            collections=[
                AmcDiagCollectionSpec(root="Managers", diagnostic_data_type="Manager"),
            ],
            clear_logs_after_collection=True,
        )
    )
    assert result.status == ExecutionStatus.OK
    mock_parse.assert_not_called()
    mock_clear.assert_not_called()


@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.collect_oem_diagnostic_data")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector._parse_clear_endpoint")
@patch("nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_collector.clear_redfish_logs")
def test_amc_clear_only_clears_successful_log_services(
    mock_clear, mock_parse, mock_collect, amc_collector
):
    """Only log services whose collection succeeded are cleared; failed ones are skipped."""
    from nodescraper.connection.redfish.redfish_clear_log import (
        ClearLogEndpoint,
        ClearLogResult,
    )

    def collect_side(conn, log_service_path, diagnostic_data_type, **kwargs):
        if diagnostic_data_type == "Manager":
            return (None, None, "Task timeout")
        return (b"archive", {"Id": "1"}, None)

    mock_collect.side_effect = collect_side
    amc_collector.connection.run_get.side_effect = _get_side_effect
    endpoint = ClearLogEndpoint(path="/some/Systems/ClearLog")
    mock_parse.return_value = endpoint
    mock_clear.return_value = [ClearLogResult(path=endpoint.path, success=True, status_code=200)]

    result, data = amc_collector.collect_data(
        args=AmcRedfishDiagCollectorArgs(
            manager_ids=["dummy-amc"],
            system_ids=["dummy-system"],
            collections=_both_collections(),
            clear_logs_after_collection=True,
        )
    )
    assert result.status == ExecutionStatus.WARNING
    assert data.results["Managers:Manager"].success is False
    assert data.results["Systems:OEM:AllLogs"].success is True
    # _parse_clear_endpoint called once (for the Systems log service that succeeded only)
    mock_parse.assert_called_once()
    mock_clear.assert_called_once()

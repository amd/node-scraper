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

from nodescraper.enums import EventPriority, ExecutionStatus
from nodescraper.plugins.ooband.redfish_endpoint import (
    RedfishEndpointAnalyzer,
    RedfishEndpointAnalyzerArgs,
    RedfishEndpointDataModel,
)
from nodescraper.plugins.ooband.redfish_endpoint.endpoint_analyzer import (
    _check_constraint,
    _get_by_path,
)
from nodescraper.plugins.ooband.redfish_endpoint.known_defect import KnownDefect


@pytest.fixture
def redfish_endpoint_analyzer(system_info):
    return RedfishEndpointAnalyzer(system_info=system_info)


def test_get_by_path_empty_returns_obj():
    obj = {"a": 1}
    assert _get_by_path(obj, "") == obj
    assert _get_by_path(obj, "   ") == obj


def test_get_by_path_single_key():
    assert _get_by_path({"x": 42}, "x") == 42
    assert _get_by_path({"Status": {"Health": "OK"}}, "Status") == {"Health": "OK"}


def test_get_by_path_nested_slash():
    obj = {"Status": {"Health": "OK", "State": "Enabled"}}
    assert _get_by_path(obj, "Status/Health") == "OK"
    assert _get_by_path(obj, "Status/State") == "Enabled"


def test_get_by_path_list_index():
    obj = {"PowerControl": [{"PowerConsumedWatts": 100}, {"PowerConsumedWatts": 200}]}
    assert _get_by_path(obj, "PowerControl/0/PowerConsumedWatts") == 100
    assert _get_by_path(obj, "PowerControl/1/PowerConsumedWatts") == 200


def test_get_by_path_missing_returns_none():
    assert _get_by_path({"a": 1}, "b") is None
    assert _get_by_path({"a": {"b": 2}}, "a/c") is None
    assert _get_by_path(None, "a") is None


def test_get_by_path_invalid_list_index():
    obj = {"list": [1, 2, 3]}
    assert _get_by_path(obj, "list/10") is None
    assert _get_by_path(obj, "list/xyz") is None


def test_check_constraint_eq_pass():
    ok, msg = _check_constraint("On", {"eq": "On"})
    assert ok is True


def test_check_constraint_eq_fail():
    ok, msg = _check_constraint("Off", {"eq": "On"})
    assert ok is False
    assert "On" in msg and "Off" in msg


def test_check_constraint_min_max_pass():
    ok, _ = _check_constraint(50, {"min": 0, "max": 100})
    assert ok is True
    ok, _ = _check_constraint(0, {"min": 0})
    assert ok is True
    ok, _ = _check_constraint(100, {"max": 100})
    assert ok is True


def test_check_constraint_min_fail():
    ok, msg = _check_constraint(10, {"min": 20})
    assert ok is False
    assert "below min" in msg or "20" in msg


def test_check_constraint_max_fail():
    ok, msg = _check_constraint(150, {"max": 100})
    assert ok is False
    assert "above max" in msg or "100" in msg


def test_check_constraint_any_of_pass():
    ok, _ = _check_constraint("OK", {"anyOf": ["OK", "Warning"]})
    assert ok is True
    ok, _ = _check_constraint("Warning", {"anyOf": ["OK", "Warning"]})
    assert ok is True


def test_check_constraint_any_of_fail():
    ok, msg = _check_constraint("Critical", {"anyOf": ["OK", "Warning"]})
    assert ok is False
    assert "any of" in msg or "OK" in msg


def test_check_constraint_literal_match():
    ok, _ = _check_constraint("On", "On")
    assert ok is True
    ok, msg = _check_constraint("Off", "On")
    assert ok is False


def test_check_constraint_regex_pass():
    ok, _ = _check_constraint("123e4567-e89b-12d3-a456-426614174000", {"regex": r"^[0-9a-f-]{36}$"})
    assert ok is True
    ok, _ = _check_constraint("SN1234", {"regex": r"\d"})
    assert ok is True


def test_check_constraint_regex_fail():
    ok, msg = _check_constraint("000000000000", {"regex": r"^(?!0+$).+$"})
    assert ok is False
    assert "expected match" in msg


def test_check_constraint_regex_non_string_fails():
    for actual in (None, 42, {"a": 1}):
        ok, msg = _check_constraint(actual, {"regex": ".*"})
        assert ok is False
        assert "expected string" in msg


def test_check_constraint_regex_invalid_pattern_fails():
    ok, msg = _check_constraint("abc", {"regex": "("})
    assert ok is False
    assert "invalid regex" in msg


def test_check_constraint_exists():
    for present in ("x", 0, False, {}, {"@odata.id": "/redfish/v1/Chassis/1/Sensors"}):
        assert _check_constraint(present, {"exists": True})[0] is True
        assert _check_constraint(present, {"exists": False})[0] is False
    assert _check_constraint(None, {"exists": True})[0] is False
    assert _check_constraint(None, {"exists": False})[0] is True


def test_redfish_endpoint_analyzer_regex_and_exists(redfish_endpoint_analyzer):
    data = RedfishEndpointDataModel(
        responses={
            "/redfish/v1/Chassis/1": {
                "UUID": "123e4567-e89b-12d3-a456-426614174000",
                "SerialNumber": "000000000000",
                "Sensors": {"@odata.id": "/redfish/v1/Chassis/1/Sensors"},
            },
        }
    )
    args = RedfishEndpointAnalyzerArgs(
        checks={
            "/redfish/v1/Chassis/1": {
                "UUID": {"regex": r"^[0-9a-fA-F-]{36}$"},
                "SerialNumber": {"regex": r"^(?!0+$).+$"},
                "Sensors": {"exists": True},
                "Assembly": {"exists": True},
            },
        }
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.ERROR
    failures = result.events[-1].data["failures"]
    assert sorted(f["path"] for f in failures) == ["Assembly", "SerialNumber"]


def test_redfish_endpoint_analyzer_no_checks(redfish_endpoint_analyzer):
    data = RedfishEndpointDataModel(responses={"/redfish/v1": {}})
    result = redfish_endpoint_analyzer.analyze_data(data, args=None)
    assert result.status == ExecutionStatus.OK
    assert result.message == "No checks configured"


def test_redfish_endpoint_analyzer_empty_checks(redfish_endpoint_analyzer):
    data = RedfishEndpointDataModel(responses={"/redfish/v1": {"Status": {"Health": "OK"}}})
    result = redfish_endpoint_analyzer.analyze_data(
        data, args=RedfishEndpointAnalyzerArgs(checks={})
    )
    assert result.status == ExecutionStatus.OK
    assert result.message == "No checks configured"


def test_redfish_endpoint_analyzer_all_pass(redfish_endpoint_analyzer):
    data = RedfishEndpointDataModel(
        responses={
            "/redfish/v1/Systems/1": {"Status": {"Health": "OK"}, "PowerState": "On"},
        }
    )
    args = RedfishEndpointAnalyzerArgs(
        checks={
            "/redfish/v1/Systems/1": {
                "Status/Health": {"anyOf": ["OK", "Warning"]},
                "PowerState": "On",
            },
        }
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.OK
    assert result.message == "All Redfish endpoint checks passed"


def test_redfish_endpoint_analyzer_one_fail(redfish_endpoint_analyzer):
    data = RedfishEndpointDataModel(
        responses={
            "/redfish/v1/Systems/1": {"Status": {"Health": "Critical"}},
        }
    )
    args = RedfishEndpointAnalyzerArgs(
        checks={
            "/redfish/v1/Systems/1": {"Status/Health": {"anyOf": ["OK", "Warning"]}},
        }
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.ERROR
    assert "check(s) failed" in result.message


def test_redfish_endpoint_analyzer_uri_not_in_responses(redfish_endpoint_analyzer):
    data = RedfishEndpointDataModel(responses={"/redfish/v1": {}})
    args = RedfishEndpointAnalyzerArgs(
        checks={
            "/redfish/v1/Systems/1": {"Status/Health": "OK"},
        }
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.ERROR
    assert "check(s) failed" in result.message or "failed" in result.message


def test_redfish_endpoint_analyzer_wildcard_applies_to_all_bodies(redfish_endpoint_analyzer):
    data = RedfishEndpointDataModel(
        responses={
            "/redfish/v1/Chassis/1": {"Status": {"Health": "OK"}},
            "/redfish/v1/Chassis/2": {"Status": {"Health": "OK"}},
        }
    )
    args = RedfishEndpointAnalyzerArgs(
        checks={
            "*": {"Status/Health": {"anyOf": ["OK", "Warning"]}},
        }
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.OK
    assert result.message == "All Redfish endpoint checks passed"


def test_known_null_reading_is_warning(redfish_endpoint_analyzer):
    uri = "/redfish/v1/Systems/1/Memory/1"
    path = "MemoryMetrics/CorrectableECCErrorCount"
    redfish_endpoint_analyzer.logger = MagicMock()
    data = RedfishEndpointDataModel(
        responses={uri: {"MemoryMetrics": {"CorrectableECCErrorCount": None}}}
    )
    args = RedfishEndpointAnalyzerArgs(
        checks={uri: {path: {"min": 0}}},
        known_defects=[KnownDefect(uri=uri, path=path, value=None)],
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.WARNING
    event = next(item for item in result.events if item.data.get("known_defect") == "null")
    assert event.priority == EventPriority.WARNING
    assert path in event.description
    assert uri in event.description
    levels = [call.args[0] for call in redfish_endpoint_analyzer.logger.log.call_args_list]
    assert logging.WARNING in levels


def test_known_missing_reading_is_warning(redfish_endpoint_analyzer):
    uri = "/redfish/v1/Chassis/1/Sensors/Temperature"
    path = "Thresholds/UpperCritical"
    data = RedfishEndpointDataModel(responses={uri: {"Thresholds": {"UpperCaution": 70}}})
    args = RedfishEndpointAnalyzerArgs(
        checks={uri: {path: {"exists": True}}},
        known_defects=[KnownDefect(uri=uri, path=path, missing=True)],
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.WARNING
    assert any(item.data.get("known_defect") == "missing" for item in result.events)


def test_unlisted_null_reading_is_still_an_error(redfish_endpoint_analyzer):
    uri = "/redfish/v1/Systems/1/Memory/1"
    path = "MemoryMetrics/CorrectableECCErrorCount"
    data = RedfishEndpointDataModel(
        responses={uri: {"MemoryMetrics": {"CorrectableECCErrorCount": None}}}
    )
    args = RedfishEndpointAnalyzerArgs(checks={uri: {path: {"min": 0}}})
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.ERROR


def test_known_null_does_not_hide_a_real_value(redfish_endpoint_analyzer):
    uri = "/redfish/v1/Systems/1/Memory/1"
    path = "MemoryMetrics/CorrectableECCErrorCount"
    data = RedfishEndpointDataModel(
        responses={uri: {"MemoryMetrics": {"CorrectableECCErrorCount": 4}}}
    )
    args = RedfishEndpointAnalyzerArgs(
        checks={uri: {path: {"max": 0}}},
        known_defects=[KnownDefect(uri=uri, path=path, value=None)],
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.ERROR


def test_known_http_500_missing_uri_is_warning(redfish_endpoint_analyzer):
    uri = "/redfish/v1/Systems/1/LogServices/Log1"
    data = RedfishEndpointDataModel(responses={}, http_statuses={uri: 500})
    args = RedfishEndpointAnalyzerArgs(
        checks={uri: {"Status/Health": "OK"}},
        known_defects=[KnownDefect(uri=uri, http_status=500)],
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.WARNING
    assert len(result.events) == 1
    assert result.events[0].data["http_status"] == 500
    assert result.events[0].data["known_defect"] is True


def test_http_defect_without_recorded_status_stays_an_error(redfish_endpoint_analyzer):
    """A configured HTTP 500 does not hide a URI that has no recorded status."""
    uri = "/redfish/v1/Systems/1/LogServices/Log1"
    data = RedfishEndpointDataModel(responses={}, http_statuses={})
    args = RedfishEndpointAnalyzerArgs(
        checks={uri: {"Status/Health": "OK"}},
        known_defects=[KnownDefect(uri=uri, http_status=500)],
    )
    result = redfish_endpoint_analyzer.analyze_data(data, args=args)
    assert result.status == ExecutionStatus.ERROR

    mismatched = RedfishEndpointDataModel(responses={}, http_statuses={uri: 404})
    mismatched_result = redfish_endpoint_analyzer.analyze_data(mismatched, args=args)
    assert mismatched_result.status == ExecutionStatus.ERROR

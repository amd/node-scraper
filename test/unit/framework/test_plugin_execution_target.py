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
from framework.common.shared_utils import DummyDataModel

from nodescraper.base.inbanddataplugin import InBandDataPlugin
from nodescraper.base.oobanddataplugin import OOBandDataPlugin
from nodescraper.enums import SystemLocation
from nodescraper.helpers.plugin_execution_target import (
    format_in_band_target_summary,
    format_plugin_execution_target,
)
from nodescraper.models import SystemInfo
from nodescraper.models import systeminfo as systeminfo_mod


class _DummyOobPlugin(OOBandDataPlugin):
    DATA_MODEL = DummyDataModel


class _DummyInBandPlugin(InBandDataPlugin):
    DATA_MODEL = DummyDataModel


def test_format_in_band_target_summary_local():
    summary = format_in_band_target_summary(SystemInfo(name="workstation01"))
    assert summary == "In-band default: local host (workstation01)"


def test_format_in_band_target_summary_remote():
    summary = format_in_band_target_summary(
        SystemInfo(name="workstation01", location=SystemLocation.REMOTE),
        connection_configs={
            "InBandConnectionManager": {
                "hostname": "sut.example.com",
            }
        },
    )
    assert summary == "In-band default: remote host via SSH (sut.example.com)"


def test_format_plugin_execution_target_redfish():
    target = format_plugin_execution_target(
        _DummyOobPlugin,
        system_info=SystemInfo(name="workstation01"),
        connection_configs={
            "RedfishConnectionManager": {"host": "bmc.example.com"},
        },
    )
    assert target == "Execution target: BMC via Redfish OOB (bmc.example.com)"


def test_format_plugin_execution_target_inband_local():
    target = format_plugin_execution_target(
        _DummyInBandPlugin,
        system_info=SystemInfo(name="workstation01", location=SystemLocation.LOCAL),
    )
    assert target == "Execution target: local host (workstation01)"


def test_format_plugin_execution_target_inband_remote():
    target = format_plugin_execution_target(
        _DummyInBandPlugin,
        system_info=SystemInfo(name="workstation01", location=SystemLocation.REMOTE),
        connection_configs={
            "InBandConnectionManager": {"hostname": "sut.example.com"},
        },
    )
    assert target == "Execution target: remote host via SSH (sut.example.com)"


def test_format_in_band_target_summary_no_location_with_in_band_config_is_remote():
    summary = format_in_band_target_summary(
        SystemInfo(name="test_host"),
        connection_configs={"InBandConnectionManager": {"hostname": "test_host"}},
    )
    assert summary == "In-band default: remote host via SSH (test_host)"


def test_format_in_band_target_summary_no_location_no_in_band_config_is_local():
    summary = format_in_band_target_summary(
        SystemInfo(name="test_host"),
        connection_configs={"RedfishConnectionManager": {"host": "test_bmc"}},
    )
    assert summary == "In-band default: local host (test_host)"


def test_format_in_band_target_summary_empty_in_band_config_is_local():
    summary = format_in_band_target_summary(
        SystemInfo(name="test_host"),
        connection_configs={"InBandConnectionManager": {}},
    )
    assert summary == "In-band default: local host (test_host)"


def test_format_in_band_target_summary_no_name_local():
    summary = format_in_band_target_summary(SystemInfo())
    assert summary == "In-band default: local host"


def test_format_plugin_execution_target_inband_no_name_local():
    target = format_plugin_execution_target(_DummyInBandPlugin, system_info=SystemInfo())
    assert target == "Execution target: local host"


def test_format_plugin_execution_target_inband_no_location_with_in_band_config_is_remote():
    target = format_plugin_execution_target(
        _DummyInBandPlugin,
        system_info=SystemInfo(name="test_host"),
        connection_configs={"InBandConnectionManager": {"hostname": "test_host"}},
    )
    assert target == "Execution target: remote host via SSH (test_host)"


def test_format_plugin_execution_target_inband_no_location_no_config_is_local():
    target = format_plugin_execution_target(
        _DummyInBandPlugin,
        system_info=SystemInfo(name="test_host"),
    )
    assert target == "Execution target: local host (test_host)"


def test_format_targets_explicit_local_with_in_band_config_stays_local_while_switch_on():
    system_info = SystemInfo(name="test_host", location=SystemLocation.LOCAL)
    configs = {"InBandConnectionManager": {"hostname": "test_host"}}

    assert (
        format_in_band_target_summary(system_info, connection_configs=configs)
        == "In-band default: local host (test_host)"
    )
    assert (
        format_plugin_execution_target(
            _DummyInBandPlugin, system_info=system_info, connection_configs=configs
        )
        == "Execution target: local host (test_host)"
    )


def test_format_targets_explicit_local_with_in_band_config_is_remote_when_switch_off(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(systeminfo_mod, "SYSTEM_LOCATION_ENABLED", False)
    system_info = SystemInfo(name="test_host", location=SystemLocation.LOCAL)
    configs = {"InBandConnectionManager": {"hostname": "test_host"}}

    assert (
        format_in_band_target_summary(system_info, connection_configs=configs)
        == "In-band default: remote host via SSH (test_host)"
    )
    assert (
        format_plugin_execution_target(
            _DummyInBandPlugin, system_info=system_info, connection_configs=configs
        )
        == "Execution target: remote host via SSH (test_host)"
    )


def test_format_targets_explicit_remote_without_config_is_local_when_switch_off(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(systeminfo_mod, "SYSTEM_LOCATION_ENABLED", False)
    system_info = SystemInfo(name="test_host", location=SystemLocation.REMOTE)

    assert format_in_band_target_summary(system_info) == "In-band default: local host (test_host)"
    assert (
        format_plugin_execution_target(_DummyInBandPlugin, system_info=system_info)
        == "Execution target: local host (test_host)"
    )

###############################################################################
#
# MIT License
#
# Copyright (c) 2025 Advanced Micro Devices, Inc.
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
from types import SimpleNamespace

import pytest

from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus, OSFamily
from nodescraper.plugins.inband.sysctl.sysctl_collector import SysctlCollector
from nodescraper.plugins.inband.sysctl.sysctldata import SysctlDataModel


@pytest.fixture
def linux_sysctl_collector(system_info, conn_mock):
    system_info.os_family = OSFamily.LINUX
    return SysctlCollector(system_info, conn_mock)


def make_artifact(cmd, exit_code, stdout):
    return SimpleNamespace(command=cmd, exit_code=exit_code, stdout=stdout, stderr="")


def _checked_fields():
    return [name for name in SysctlDataModel.model_fields if name != "settings"]


def test_collect_data_all_fields_success(linux_sysctl_collector):
    lines = [f"{name.replace('_', '.', 1)} = 111" for name in _checked_fields()]
    lines.append("kernel.hostname = testhost")
    stdout = "\n".join(lines) + "\n"

    linux_sysctl_collector._run_sut_cmd = lambda cmd: make_artifact(cmd, 0, stdout)

    result, data = linux_sysctl_collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert isinstance(data, SysctlDataModel)
    for field in _checked_fields():
        assert getattr(data, field) == 111
    assert data.settings["vm.swappiness"] == "111"
    assert data.settings["kernel.hostname"] == "testhost"
    assert result.artifacts[-1].filename == "sysctl_a.txt"
    assert "kernel.hostname = testhost" in result.artifacts[-1].contents

    event = result.events[-1]
    assert event.category == "OS"
    assert event.priority == EventPriority.INFO.value
    assert "settings" not in event.data
    assert result.message == "SYSCTL data collected"


def test_collect_data_falls_back_when_sysctl_a_fails(linux_sysctl_collector):
    def run(cmd):
        if cmd == "sysctl -a":
            return make_artifact(cmd, 1, "")
        return make_artifact(cmd, 0, "111")

    linux_sysctl_collector._run_sut_cmd = run
    result, data = linux_sysctl_collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert data.vm_swappiness == 111
    assert data.settings["kernel.numa_balancing"] == "111"


def test_collect_data_all_fail(linux_sysctl_collector):
    def always_fail(cmd):
        return make_artifact(cmd, 1, "")

    linux_sysctl_collector._run_sut_cmd = always_fail
    result, data = linux_sysctl_collector.collect_data()

    assert result.status == ExecutionStatus.ERROR
    assert data is None

    evt = result.events[0]
    assert evt.category == EventCategory.OS.value
    assert "Sysctl settings not read" in result.message

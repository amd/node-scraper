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

from nodescraper.connection.inband.inband import CommandArtifact
from nodescraper.enums.executionstatus import ExecutionStatus
from nodescraper.enums.systeminteraction import SystemInteractionLevel
from nodescraper.models.systeminfo import OSFamily
from nodescraper.plugins.inband.dmesg_triage.collector_args import (
    DmesgTriageCollectorArgs,
)
from nodescraper.plugins.inband.dmesg_triage.dmesg_triage_collector import (
    DmesgTriageCollector,
    _parse_kfd_pids,
)


@pytest.fixture
def collector(system_info, conn_mock):
    return DmesgTriageCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )


def _cmd_artifact(stdout: str) -> CommandArtifact:
    return CommandArtifact(exit_code=0, stdout=stdout, stderr="", command="")


# --- pure function tests ---


def test_parse_kfd_pids_typical():
    assert _parse_kfd_pids("1234\n5678\n9012\n") == ["1234", "5678", "9012"]


def test_parse_kfd_pids_empty():
    assert _parse_kfd_pids("") == []


def test_parse_kfd_pids_ignores_non_numeric():
    assert _parse_kfd_pids("1234\nsome_dir\n5678\n") == ["1234", "5678"]


_HANG_LINE = "INFO: task kworker/0:1:123 blocked for more than 120 seconds."


# --- collector tests ---


def test_no_hang_signature_skips_collection(collector, conn_mock):
    collector.system_info.os_family = OSFamily.LINUX
    conn_mock.run_command.return_value = _cmd_artifact("")

    res, data = collector.collect_data()

    assert res.status == ExecutionStatus.OK
    assert "skipping" in res.message.lower()
    assert data is not None
    assert data.dumps == []
    # Only the dmesg check should have run — no KFD proc listing or rocgdb calls.
    assert conn_mock.run_command.call_count == 1


def test_no_kfd_processes(collector, conn_mock):
    collector.system_info.os_family = OSFamily.LINUX
    conn_mock.run_command.side_effect = [
        _cmd_artifact(_HANG_LINE),  # hang check
        _cmd_artifact(""),  # ls KFD procs
    ]

    res, data = collector.collect_data()

    assert res.status == ExecutionStatus.OK
    assert res.message == "No KFD processes found"
    assert data is not None
    assert data.dumps == []


def test_collects_one_pid(collector, conn_mock):
    collector.system_info.os_family = OSFamily.LINUX
    conn_mock.run_command.side_effect = [
        _cmd_artifact(_HANG_LINE),  # hang check
        _cmd_artifact("1234\n"),  # ls KFD procs
        _cmd_artifact("(queue output for 1234)"),
        _cmd_artifact("(backtrace for 1234)"),
    ]

    res, data = collector.collect_data()

    assert res.status == ExecutionStatus.OK
    assert len(data.dumps) == 1
    assert data.dumps[0].pid == "1234"
    assert data.dumps[0].queues == "(queue output for 1234)"
    assert data.dumps[0].backtrace == "(backtrace for 1234)"


def test_collects_multiple_pids(collector, conn_mock):
    collector.system_info.os_family = OSFamily.LINUX
    conn_mock.run_command.side_effect = [
        _cmd_artifact(_HANG_LINE),  # hang check
        _cmd_artifact("1111\n2222\n3333\n"),
        _cmd_artifact("queues 1111"),
        _cmd_artifact("bt 1111"),
        _cmd_artifact("queues 2222"),
        _cmd_artifact("bt 2222"),
        _cmd_artifact("queues 3333"),
        _cmd_artifact("bt 3333"),
    ]

    res, data = collector.collect_data()

    assert res.status == ExecutionStatus.OK
    assert len(data.dumps) == 3
    assert [d.pid for d in data.dumps] == ["1111", "2222", "3333"]


def test_max_pids_limits_collection(collector, conn_mock):
    collector.system_info.os_family = OSFamily.LINUX
    conn_mock.run_command.side_effect = [
        _cmd_artifact(_HANG_LINE),  # hang check
        _cmd_artifact("1111\n2222\n3333\n4444\n"),
        _cmd_artifact("queues 1111"),
        _cmd_artifact("bt 1111"),
        _cmd_artifact("queues 2222"),
        _cmd_artifact("bt 2222"),
    ]

    res, data = collector.collect_data(args=DmesgTriageCollectorArgs(max_pids=2))

    assert res.status == ExecutionStatus.OK
    assert len(data.dumps) == 2
    assert [d.pid for d in data.dumps] == ["1111", "2222"]

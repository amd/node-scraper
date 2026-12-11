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
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from nodescraper.connection.inband.inband import CommandArtifact
from nodescraper.enums import EventPriority
from nodescraper.enums.executionstatus import ExecutionStatus
from nodescraper.enums.systeminteraction import SystemInteractionLevel
from nodescraper.plugins.generic_collection import (
    CommandCollectionResult,
    CommandSpec,
    GenericCollectionCollector,
    GenericCollectionCollectorArgs,
    GenericCollectionDataModel,
    GenericCollectionPlugin,
)


@pytest.fixture
def collector(system_info, conn_mock):
    return GenericCollectionCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.INTERACTIVE,
        connection=conn_mock,
    )


@pytest.fixture
def passive_collector(system_info, conn_mock):
    return GenericCollectionCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )


def test_collect_all_commands_success(collector):
    collector._run_sut_cmd = MagicMock(
        side_effect=[
            CommandArtifact(exit_code=0, stdout="linux\n", stderr="", command="uname -s"),
            CommandArtifact(exit_code=0, stdout="ok\n", stderr="", command="echo ok"),
        ]
    )
    args = GenericCollectionCollectorArgs(
        commands=[
            CommandSpec(name="kernel_os", command="uname -s"),
            CommandSpec(name="echo_ok", command="echo ok"),
        ]
    )

    result, data = collector.collect_data(args)

    assert result.status == ExecutionStatus.OK
    assert data == GenericCollectionDataModel(
        results=[
            CommandCollectionResult(
                name="kernel_os",
                command="uname -s",
                success=True,
                exit_code=0,
                sudo=False,
                stdout="linux\n",
            ),
            CommandCollectionResult(
                name="echo_ok",
                command="echo ok",
                success=True,
                exit_code=0,
                sudo=False,
                stdout="ok\n",
            ),
        ]
    )
    assert collector._run_sut_cmd.call_count == 2


def test_collect_reports_partial_failure(collector):
    collector._run_sut_cmd = MagicMock(
        side_effect=[
            CommandArtifact(exit_code=0, stdout="linux\n", stderr="", command="uname -s"),
            CommandArtifact(exit_code=1, stdout="", stderr="failed", command="false"),
        ]
    )
    args = GenericCollectionCollectorArgs(
        commands=[
            CommandSpec(name="kernel_os", command="uname -s"),
            CommandSpec(name="false_cmd", command="false"),
        ]
    )

    result, data = collector.collect_data(args)

    assert result.status == ExecutionStatus.ERROR
    assert data.results[0].success is True
    assert data.results[1].success is False
    assert data.results[1].exit_code == 1
    assert data.results[1].stderr == "failed"


def test_collect_no_commands(collector):
    result, data = collector.collect_data(GenericCollectionCollectorArgs())

    assert result.status == ExecutionStatus.NOT_RAN
    assert data is None


def test_collect_passes_global_sudo_and_timeout(collector):
    collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(exit_code=0, stdout="", stderr="", command="id")
    )
    args = GenericCollectionCollectorArgs(
        commands=[CommandSpec(name="user_id", command="id")],
        sudo=True,
        timeout=60,
    )

    collector.collect_data(args)

    collector._run_sut_cmd.assert_called_once_with("id", sudo=True, timeout=60)


def test_collect_per_command_sudo_overrides(collector):
    collector._run_sut_cmd = MagicMock(
        side_effect=[
            CommandArtifact(exit_code=0, stdout="", stderr="", command="id"),
            CommandArtifact(exit_code=0, stdout="", stderr="", command="cat /var/log/messages"),
        ]
    )
    args = GenericCollectionCollectorArgs(
        commands=[
            CommandSpec(name="user_id", command="id"),
            CommandSpec(name="messages", command="cat /var/log/messages", sudo=True),
        ],
        sudo=False,
        timeout=300,
    )

    result, data = collector.collect_data(args)

    assert result.status == ExecutionStatus.OK
    assert collector._run_sut_cmd.call_args_list[0].kwargs == {"sudo": False, "timeout": 300}
    assert collector._run_sut_cmd.call_args_list[1].kwargs == {"sudo": True, "timeout": 300}
    assert data.results[0].sudo is False
    assert data.results[1].sudo is True


def test_collect_per_command_timeout_override(collector):
    collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(exit_code=0, stdout="", stderr="", command="sleep 1")
    )
    args = GenericCollectionCollectorArgs(
        commands=[CommandSpec(name="sleep_one", command="sleep 1", timeout=10)],
        timeout=300,
    )

    collector.collect_data(args)

    collector._run_sut_cmd.assert_called_once_with("sleep 1", sudo=False, timeout=10)


def test_collect_stores_stdout_when_disabled(collector):
    collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(
            exit_code=0, stdout="secret\n", stderr="", command="echo secret"
        )
    )
    args = GenericCollectionCollectorArgs(
        commands=[CommandSpec(name="secret", command="echo secret", include_stdout=False)],
        include_stdout=True,
    )

    _, data = collector.collect_data(args)

    assert data.results[0].stdout is None


def test_passive_run_skips_commands_without_a_declared_level(passive_collector):
    passive_collector._run_sut_cmd = MagicMock()
    args = GenericCollectionCollectorArgs(
        commands=[CommandSpec(name="write_probe", command="touch /tmp/probe")]
    )

    result, data = passive_collector.collect_data(args)

    passive_collector._run_sut_cmd.assert_not_called()
    assert result.status == ExecutionStatus.WARNING
    assert result.message.startswith("Generic collection: 0/1 commands succeeded, 1 skipped")
    assert data.results[0].skipped is True
    assert data.results[0].success is False
    assert data.results[0].exit_code is None
    assert (
        data.results[0].skip_reason == "system_interaction_level is PASSIVE (requires INTERACTIVE)"
    )


def test_passive_run_runs_commands_declared_passive(passive_collector):
    passive_collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(exit_code=0, stdout="linux\n", stderr="", command="uname -s")
    )
    args = GenericCollectionCollectorArgs(
        commands=[
            CommandSpec(name="kernel_os", command="uname -s", required_interaction_level="PASSIVE"),
            CommandSpec(name="write_probe", command="touch /tmp/probe"),
        ]
    )

    result, data = passive_collector.collect_data(args)

    passive_collector._run_sut_cmd.assert_called_once_with("uname -s", sudo=False, timeout=300)
    assert result.status == ExecutionStatus.WARNING
    assert result.message.startswith("Generic collection: 1/2 commands succeeded, 1 skipped")
    assert [command_result.skipped for command_result in data.results] == [False, True]


def test_collection_default_level_applies_and_per_command_level_overrides(passive_collector):
    passive_collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(exit_code=0, stdout="", stderr="", command="id")
    )
    args = GenericCollectionCollectorArgs(
        required_interaction_level="PASSIVE",
        commands=[
            CommandSpec(name="user_id", command="id"),
            CommandSpec(
                name="write_probe",
                command="touch /tmp/probe",
                required_interaction_level="INTERACTIVE",
            ),
        ],
    )

    _, data = passive_collector.collect_data(args)

    passive_collector._run_sut_cmd.assert_called_once_with("id", sudo=False, timeout=300)
    assert [command_result.skipped for command_result in data.results] == [False, True]


def test_collector_without_an_interaction_level_runs_as_interactive(system_info, conn_mock):
    collector = GenericCollectionCollector(
        system_info=system_info,
        system_interaction_level=None,
        connection=conn_mock,
    )
    collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(exit_code=0, stdout="ok\n", stderr="", command="echo ok")
    )

    result, data = collector.collect_data(
        GenericCollectionCollectorArgs(commands=[CommandSpec(name="echo_ok", command="echo ok")])
    )

    assert collector.system_interaction_level == SystemInteractionLevel.INTERACTIVE
    assert result.status == ExecutionStatus.OK
    assert data.results[0].success is True


def test_interactive_run_skips_disruptive_commands(collector):
    collector._run_sut_cmd = MagicMock()
    args = GenericCollectionCollectorArgs(
        commands=[
            CommandSpec(
                name="reload_driver",
                command="modprobe -r example",
                required_interaction_level="DISRUPTIVE",
            )
        ]
    )

    result, data = collector.collect_data(args)

    collector._run_sut_cmd.assert_not_called()
    assert result.status == ExecutionStatus.WARNING
    assert (
        data.results[0].skip_reason
        == "system_interaction_level is INTERACTIVE (requires DISRUPTIVE)"
    )


def test_disruptive_run_runs_every_command(system_info, conn_mock):
    disruptive_collector = GenericCollectionCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.DISRUPTIVE,
        connection=conn_mock,
    )
    disruptive_collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(exit_code=0, stdout="", stderr="", command="id")
    )
    args = GenericCollectionCollectorArgs(
        commands=[
            CommandSpec(name="user_id", command="id", required_interaction_level="PASSIVE"),
            CommandSpec(name="write_probe", command="touch /tmp/probe"),
            CommandSpec(
                name="reload_driver",
                command="modprobe -r example",
                required_interaction_level="DISRUPTIVE",
            ),
        ]
    )

    result, data = disruptive_collector.collect_data(args)

    assert result.status == ExecutionStatus.OK
    assert disruptive_collector._run_sut_cmd.call_count == 3
    assert not any(command_result.skipped for command_result in data.results)


def test_skipped_command_logs_a_warning_event(passive_collector):
    passive_collector._run_sut_cmd = MagicMock()
    args = GenericCollectionCollectorArgs(
        commands=[CommandSpec(name="write_probe", command="touch /tmp/probe")]
    )

    result, _ = passive_collector.collect_data(args)

    skip_events = [event for event in result.events if event.description.startswith("Skipped")]
    assert len(skip_events) == 1
    assert skip_events[0].priority == EventPriority.WARNING
    assert skip_events[0].data["required_interaction_level"] == "INTERACTIVE"
    assert skip_events[0].data["system_interaction_level"] == "PASSIVE"


def test_failed_command_outranks_skipped_commands(passive_collector):
    passive_collector._run_sut_cmd = MagicMock(
        return_value=CommandArtifact(exit_code=1, stdout="", stderr="failed", command="false")
    )
    args = GenericCollectionCollectorArgs(
        commands=[
            CommandSpec(name="false_cmd", command="false", required_interaction_level="PASSIVE"),
            CommandSpec(name="write_probe", command="touch /tmp/probe"),
        ]
    )

    result, _ = passive_collector.collect_data(args)

    assert result.status == ExecutionStatus.ERROR
    assert result.message.startswith("Generic collection: 0/2 commands succeeded, 1 skipped")


def test_collector_args_default_to_the_conservative_interaction_level():
    assert (
        GenericCollectionCollectorArgs().required_interaction_level
        == SystemInteractionLevel.INTERACTIVE
    )
    assert CommandSpec(name="user_id", command="id").required_interaction_level is None


@pytest.mark.parametrize("level", list(SystemInteractionLevel))
def test_collector_args_accept_every_system_interaction_level(level):
    assert (
        CommandSpec(
            name="user_id", command="id", required_interaction_level=level
        ).required_interaction_level
        is level
    )
    assert (
        GenericCollectionCollectorArgs(
            required_interaction_level=level.name.lower()
        ).required_interaction_level
        is level
    )


def test_collector_args_reject_unknown_interaction_level():
    with pytest.raises(ValidationError):
        GenericCollectionCollectorArgs(required_interaction_level="ROOT")
    with pytest.raises(ValidationError):
        CommandSpec(name="user_id", command="id", required_interaction_level="ROOT")


def test_result_without_an_exit_code_is_rejected_unless_skipped():
    with pytest.raises(ValidationError, match="exit_code is required"):
        CommandCollectionResult(name="user_id", command="id", success=True)

    skipped_result = CommandCollectionResult(
        name="user_id",
        command="id",
        success=False,
        skipped=True,
        skip_reason="system_interaction_level is PASSIVE (requires INTERACTIVE)",
    )
    assert skipped_result.exit_code is None


def test_saved_data_without_an_exit_code_is_rejected_unless_skipped():
    saved_result = {"name": "user_id", "command": "id", "success": True}

    with pytest.raises(ValidationError, match="exit_code is required"):
        GenericCollectionDataModel(results=[saved_result])

    data = GenericCollectionDataModel(results=[{**saved_result, "exit_code": 0}])
    assert data.results[0].exit_code == 0


def test_collector_args_reject_plain_string_commands():
    with pytest.raises(ValidationError, match="name' and 'command'"):
        GenericCollectionCollectorArgs(commands=["uname -s"])


def test_collector_args_require_name():
    with pytest.raises(ValidationError):
        GenericCollectionCollectorArgs(commands=[CommandSpec(name="", command="uname -s")])


def test_collector_args_require_unique_names():
    with pytest.raises(ValidationError, match="Duplicate command name"):
        GenericCollectionCollectorArgs(
            commands=[
                CommandSpec(name="dup", command="uname -s"),
                CommandSpec(name="dup", command="uname -m"),
            ]
        )


def test_generic_collection_plugin_wiring():
    from nodescraper.plugins.generic_collection import (
        GenericAnalyzer,
        GenericAnalyzerArgs,
    )

    assert GenericCollectionPlugin.DATA_MODEL is GenericCollectionDataModel
    assert GenericCollectionPlugin.get_collector_classes() == (GenericCollectionCollector,)
    assert GenericCollectionPlugin.COLLECTOR_ARGS is GenericCollectionCollectorArgs
    assert GenericCollectionPlugin.ANALYZER is GenericAnalyzer
    assert GenericCollectionPlugin.ANALYZER_ARGS is GenericAnalyzerArgs

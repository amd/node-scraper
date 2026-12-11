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
from unittest.mock import MagicMock, patch

import pytest
from pydantic import SecretStr

from nodescraper.connection.inband.inband import CommandArtifact
from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_ssh import (
    AmcInBandConnectionManager,
    AmcInBandConnectionParams,
    AmcShellHopConnectionManager,
)
from nodescraper.enums import EventPriority, ExecutionStatus, SystemInteractionLevel
from nodescraper.interfaces import DataPlugin
from nodescraper.models import TaskResult
from nodescraper.pluginregistry import PluginRegistry
from nodescraper.plugins.generic_collection import (
    AmcOobGenericCollectionPlugin,
    GenericAnalyzer,
    GenericAnalyzerArgs,
    GenericCollectionCollector,
    GenericCollectionCollectorArgs,
    GenericCollectionDataModel,
    GenericCollectionPlugin,
    GenericCollectionPluginMixin,
    OobGenericCollectionPlugin,
)

KERNEL_COMMAND = "uname -r"
SERVICE_COMMAND = "systemctl is-active example.service"
COLLECTION_ARGS = {
    "commands": [
        {"name": "kernel_release", "command": KERNEL_COMMAND},
        {"name": "service_state", "command": SERVICE_COMMAND},
    ]
}
COMMAND_OUTPUT = {KERNEL_COMMAND: "6.6.0-example", SERVICE_COMMAND: "active"}


def _amc_connection(command_output: dict[str, str], failing_commands: tuple[str, ...] = ()):
    """Build a stand-in AMC shell that answers each command from a table."""

    def run_command(command, sudo=False, timeout=300, strip=True):
        if command in failing_commands:
            return CommandArtifact(
                command=command, stdout="", stderr="command not found", exit_code=127
            )
        return CommandArtifact(
            command=command, stdout=command_output[command], stderr="", exit_code=0
        )

    amc_connection = MagicMock()
    amc_connection.run_command.side_effect = run_command
    return amc_connection


def _connected_amc_manager(amc_connection: MagicMock) -> MagicMock:
    """Build a connection manager that is already connected to the stand-in AMC shell."""
    connection_manager = MagicMock()
    connection_manager.connection = amc_connection
    connection_manager.result = TaskResult(status=ExecutionStatus.OK)
    return connection_manager


def _commands_sent(amc_connection: MagicMock) -> list[str]:
    return [call.kwargs["command"] for call in amc_connection.run_command.call_args_list]


@pytest.fixture
def amc_connection_params() -> AmcInBandConnectionParams:
    return AmcInBandConnectionParams(
        bmc_ssh=SSHConnectionParams(
            hostname="bmc.example.com",
            username="test_user",
            password=SecretStr("placeholder"),
        ),
        amc_username="test_user",
        amc_password=SecretStr("placeholder"),
    )


def test_amc_generic_collection_plugin_is_valid_and_registered():
    assert AmcOobGenericCollectionPlugin.is_valid()
    assert (
        PluginRegistry().plugins["AmcOobGenericCollectionPlugin"] is AmcOobGenericCollectionPlugin
    )


def test_amc_generic_collection_plugin_connects_to_the_amc_with_a_shell_hop_fallback():
    assert issubclass(AmcOobGenericCollectionPlugin, DataPlugin)
    assert AmcOobGenericCollectionPlugin.CONNECTION_TYPE is AmcInBandConnectionManager
    assert AmcOobGenericCollectionPlugin.FALLBACK_CONNECTION_TYPE is AmcShellHopConnectionManager


def test_amc_generic_collection_plugin_reuses_the_shared_generic_components():
    assert issubclass(AmcOobGenericCollectionPlugin, GenericCollectionPluginMixin)
    assert AmcOobGenericCollectionPlugin.DATA_MODEL is GenericCollectionDataModel
    assert AmcOobGenericCollectionPlugin.get_collector_classes() == (GenericCollectionCollector,)
    assert AmcOobGenericCollectionPlugin.COLLECTOR_ARGS is GenericCollectionCollectorArgs
    assert AmcOobGenericCollectionPlugin.ANALYZER is GenericAnalyzer
    assert AmcOobGenericCollectionPlugin.ANALYZER_ARGS is GenericAnalyzerArgs
    for sibling_plugin in (GenericCollectionPlugin, OobGenericCollectionPlugin):
        assert AmcOobGenericCollectionPlugin.COLLECTOR is sibling_plugin.COLLECTOR
        assert AmcOobGenericCollectionPlugin.ANALYZER is sibling_plugin.ANALYZER


def test_run_executes_each_configured_command_on_the_amc_and_passes_matching_checks(system_info):
    amc_connection = _amc_connection(COMMAND_OUTPUT)
    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_connected_amc_manager(amc_connection)
    )

    plugin_result = plugin.run(
        collection_args=COLLECTION_ARGS,
        analysis_args={
            "checks": [
                {"name": "kernel_release", "expected_regex": r"^\d+\.\d+"},
                {"name": "service_state", "expected": "active"},
            ]
        },
    )

    assert plugin_result.status == ExecutionStatus.OK
    assert _commands_sent(amc_connection) == [KERNEL_COMMAND, SERVICE_COMMAND]
    collected_output = {
        command_result.name: command_result.stdout for command_result in plugin.data.results
    }
    assert collected_output == {"kernel_release": "6.6.0-example", "service_state": "active"}
    assert plugin.collection_result.message == "Generic collection: 2/2 commands succeeded"
    assert plugin.analysis_result.message == "Generic analysis: 2/2 checks passed"


def test_run_reports_an_error_when_amc_output_does_not_match_a_check(system_info):
    amc_connection = _amc_connection({**COMMAND_OUTPUT, SERVICE_COMMAND: "inactive"})
    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_connected_amc_manager(amc_connection)
    )

    plugin_result = plugin.run(
        collection_args=COLLECTION_ARGS,
        analysis_args={"checks": [{"name": "service_state", "expected": "active"}]},
    )

    assert plugin_result.status == ExecutionStatus.ERROR
    assert plugin.collection_result.status == ExecutionStatus.OK
    assert plugin.analysis_result.status == ExecutionStatus.ERROR
    failed_check_events = [
        event
        for event in plugin.analysis_result.events
        if event.description == "Check failed: service_state"
    ]
    assert len(failed_check_events) == 1
    assert failed_check_events[0].priority == EventPriority.ERROR


def test_run_keeps_collecting_after_a_command_fails_on_the_amc(system_info):
    amc_connection = _amc_connection(COMMAND_OUTPUT, failing_commands=(KERNEL_COMMAND,))
    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_connected_amc_manager(amc_connection)
    )

    plugin_result = plugin.run(collection_args=COLLECTION_ARGS, analysis=False)

    assert plugin_result.status == ExecutionStatus.ERROR
    assert plugin.collection_result.message.startswith("Generic collection: 1/2 commands succeeded")
    assert _commands_sent(amc_connection) == [KERNEL_COMMAND, SERVICE_COMMAND]
    command_success = {
        command_result.name: command_result.success for command_result in plugin.data.results
    }
    assert command_success == {"kernel_release": False, "service_state": True}


def test_passive_run_sends_only_commands_declared_passive_to_the_amc(system_info):
    amc_connection = _amc_connection(COMMAND_OUTPUT)
    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_connected_amc_manager(amc_connection)
    )

    plugin_result = plugin.run(
        collection_args={
            "commands": [
                {
                    "name": "kernel_release",
                    "command": KERNEL_COMMAND,
                    "required_interaction_level": "PASSIVE",
                },
                {"name": "service_state", "command": SERVICE_COMMAND},
            ]
        },
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        analysis=False,
    )

    assert plugin_result.status == ExecutionStatus.WARNING
    assert _commands_sent(amc_connection) == [KERNEL_COMMAND]
    assert plugin.collection_result.message.startswith(
        "Generic collection: 1/2 commands succeeded, 1 skipped"
    )
    command_skipped = {
        command_result.name: command_result.skipped for command_result in plugin.data.results
    }
    assert command_skipped == {"kernel_release": False, "service_state": True}


def test_passive_run_sends_no_commands_to_the_amc_when_none_declare_a_level(system_info):
    amc_connection = _amc_connection(COMMAND_OUTPUT)
    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_connected_amc_manager(amc_connection)
    )

    plugin.run(
        collection_args=COLLECTION_ARGS,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        analysis=False,
    )

    assert _commands_sent(amc_connection) == []
    assert all(command_result.skipped for command_result in plugin.data.results)


def test_run_uses_the_shell_hop_fallback_when_the_amc_tunnel_does_not_connect(
    system_info, amc_connection_params
):
    primary_manager = MagicMock()
    primary_manager.connection = None
    primary_manager.connection_args = amc_connection_params
    primary_manager.result = TaskResult(status=ExecutionStatus.UNSET)

    def fail_to_connect():
        primary_manager.result.status = ExecutionStatus.EXECUTION_FAILURE
        return primary_manager.result

    primary_manager.connect.side_effect = fail_to_connect
    fallback_connection = _amc_connection(COMMAND_OUTPUT)
    created_fallbacks = []

    class RecordingFallbackManager:
        def __init__(self, **init_kwargs):
            self.connection_args = init_kwargs["connection_args"]
            self.connection = fallback_connection
            self.result = MagicMock(status=ExecutionStatus.OK)
            self.is_disconnected = False
            created_fallbacks.append(self)

        def connect(self):
            return self.result

        def safe_disconnect(self):
            self.is_disconnected = True

    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=primary_manager
    )
    with patch.object(
        AmcOobGenericCollectionPlugin, "FALLBACK_CONNECTION_TYPE", RecordingFallbackManager
    ):
        plugin_result = plugin.run(collection_args=COLLECTION_ARGS, analysis=False)

    assert plugin_result.status == ExecutionStatus.OK
    assert len(created_fallbacks) == 1
    assert created_fallbacks[0].connection_args is amc_connection_params
    assert _commands_sent(fallback_connection) == [KERNEL_COMMAND, SERVICE_COMMAND]
    assert created_fallbacks[0].is_disconnected is True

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

from nodescraper.base import InBandDataPlugin, OOBSSHDataPlugin
from nodescraper.connection.inband.inband import CommandArtifact
from nodescraper.connection.inband.inbandmanager import InBandConnectionManager
from nodescraper.connection.redfish import RedfishConnectionManager
from nodescraper.enums import ExecutionStatus, SystemInteractionLevel
from nodescraper.models import TaskResult
from nodescraper.pluginregistry import PluginRegistry
from nodescraper.plugins.generic_collection import (
    GenericAnalyzer,
    GenericAnalyzerArgs,
    GenericCollectionCollector,
    GenericCollectionCollectorArgs,
    GenericCollectionDataModel,
    GenericCollectionPlugin,
    GenericCollectionPluginMixin,
    OobGenericCollectionPlugin,
)


def test_generic_collection_plugins_are_valid():
    assert GenericCollectionPlugin.is_valid()
    assert OobGenericCollectionPlugin.is_valid()


def test_generic_collection_plugins_register():
    registry = PluginRegistry()
    assert "GenericCollectionPlugin" in registry.plugins
    assert "OobGenericCollectionPlugin" in registry.plugins


def test_generic_collection_plugin_mixin_wiring():
    for plugin_cls in (GenericCollectionPlugin, OobGenericCollectionPlugin):
        assert plugin_cls.DATA_MODEL is GenericCollectionDataModel
        assert plugin_cls.get_collector_classes() == (GenericCollectionCollector,)
        assert plugin_cls.COLLECTOR_ARGS is GenericCollectionCollectorArgs
        assert plugin_cls.ANALYZER is GenericAnalyzer
        assert plugin_cls.ANALYZER_ARGS is GenericAnalyzerArgs


def test_generic_collection_plugin_uses_inband_base():
    assert issubclass(GenericCollectionPlugin, InBandDataPlugin)
    assert issubclass(GenericCollectionPlugin, GenericCollectionPluginMixin)
    assert GenericCollectionPlugin.CONNECTION_TYPE is InBandConnectionManager


def test_oob_generic_collection_plugin_uses_oob_ssh_base():
    assert issubclass(OobGenericCollectionPlugin, OOBSSHDataPlugin)
    assert issubclass(OobGenericCollectionPlugin, GenericCollectionPluginMixin)
    assert OobGenericCollectionPlugin.CONNECTION_TYPE is RedfishConnectionManager
    assert GenericCollectionPlugin.COLLECTOR is OobGenericCollectionPlugin.COLLECTOR
    assert GenericCollectionPlugin.ANALYZER is OobGenericCollectionPlugin.ANALYZER


KERNEL_COMMAND = "uname -r"
SERVICE_COMMAND = "systemctl is-active example.service"


def _bmc_connection() -> MagicMock:
    def run_command(command, sudo=False, timeout=300, strip=True):
        return CommandArtifact(command=command, stdout="ok", stderr="", exit_code=0)

    bmc_connection = MagicMock()
    bmc_connection.run_command.side_effect = run_command
    return bmc_connection


def _connected_bmc_manager(bmc_connection: MagicMock) -> MagicMock:
    connection_manager = MagicMock()
    connection_manager.connection = bmc_connection
    connection_manager.result = TaskResult(status=ExecutionStatus.OK)
    return connection_manager


def _commands_sent(bmc_connection: MagicMock) -> list[str]:
    return [call.kwargs["command"] for call in bmc_connection.run_command.call_args_list]


def test_passive_run_sends_only_commands_declared_passive_to_the_bmc(system_info):
    bmc_connection = _bmc_connection()
    plugin = OobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_connected_bmc_manager(bmc_connection)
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
    assert _commands_sent(bmc_connection) == [KERNEL_COMMAND]
    assert plugin.collection_result.message.startswith(
        "Generic collection: 1/2 commands succeeded, 1 skipped"
    )


def test_interactive_run_sends_every_command_to_the_bmc(system_info):
    bmc_connection = _bmc_connection()
    plugin = OobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_connected_bmc_manager(bmc_connection)
    )

    plugin_result = plugin.run(
        collection_args={
            "commands": [
                {"name": "kernel_release", "command": KERNEL_COMMAND},
                {"name": "service_state", "command": SERVICE_COMMAND},
            ]
        },
        analysis=False,
    )

    assert plugin_result.status == ExecutionStatus.OK
    assert _commands_sent(bmc_connection) == [KERNEL_COMMAND, SERVICE_COMMAND]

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
import unittest
from typing import Any, Optional

from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_ssh import OobSshConnectionManager
from nodescraper.connection.redfish import (
    AmcRedfishSshProxyConnectionManager,
    RedfishConnectionManager,
    RedfishConnectionParams,
    RedfishSshProxyConnectionManager,
)
from nodescraper.enums import OSFamily, SystemLocation
from nodescraper.interfaces import ConnectionManager
from nodescraper.models import PluginConfig, SystemInfo
from nodescraper.pluginexecutor import PluginExecutor

REDFISH_PLUGIN = "RedfishEndpointPlugin"
PROXY_PLUGIN = "AmcRedfishDiagPlugin"

DIRECT_CONFIG: dict[str, Any] = {
    "RedfishConnectionManager": {"host": "bmc.example.com", "username": "root", "password": "x"}
}
PROXY_CONFIG: dict[str, Any] = {
    "RedfishSshProxyConnectionManager": {
        "host": "192.0.2.10",
        "ssh": {"hostname": "bmc.example.com", "username": "root", "password": "x"},
    }
}
AMC_PROXY_CONFIG: dict[str, Any] = {
    "AmcRedfishSshProxyConnectionManager": {
        "host": "192.0.2.20",
        "ssh": {"hostname": "bmc.example.com", "username": "root", "password": "x"},
    }
}
BOTH_CONFIG: dict[str, Any] = {**DIRECT_CONFIG, **PROXY_CONFIG}
BOTH_PROXIES_CONFIG: dict[str, Any] = {**PROXY_CONFIG, **AMC_PROXY_CONFIG}
PROXY_TARGETS_ONLY_CONFIG: dict[str, Any] = {
    "RedfishSshProxyConnectionManager": {
        "targets": [
            {
                "host": "192.0.2.10",
                "ssh": {"hostname": "bmc-a.example.com", "username": "root", "password": "x"},
            },
            {
                "host": "192.0.2.10",
                "ssh": {"hostname": "bmc-b.example.com", "username": "root", "password": "x"},
            },
        ]
    }
}
INVALID_PROXY_CONFIG: dict[str, Any] = {
    "RedfishSshProxyConnectionManager": {
        "host": "192.0.2.10",
        "port": "not-a-port",
        "ssh": {"hostname": "bmc.example.com", "username": "root", "password": "sentinel-secret"},
    }
}
BMC_SHELL_PLUGINS = (
    "BmcJournalctlPlugin",
    "OobBmcArchivePlugin",
    "OobCperPlugin",
    "OobGenericCollectionPlugin",
)
AMC_PROXY_PLUGINS = (
    "AmcRedfishDiagPlugin",
    "AmcRedfishEndpointPlugin",
    "AmcRedfishEventLogPlugin",
    "AmcRedfishInventoryPlugin",
    "AmcRedfishSensorPlugin",
)


def _executor(connections: dict) -> PluginExecutor:
    return PluginExecutor(
        plugin_configs=[PluginConfig(plugins={REDFISH_PLUGIN: {}})],
        connections=connections,
        system_info=SystemInfo(
            name="test", location=SystemLocation.REMOTE, os_family=OSFamily.LINUX
        ),
    )


def _resolve(
    executor: PluginExecutor, plugin_name: str = REDFISH_PLUGIN
) -> Optional[ConnectionManager]:
    plugin_cls = executor.plugin_registry.plugins[plugin_name]
    return executor._get_connection_manager_for_plugin(plugin_cls, plugin_name)


class TestRedfishConnectionSelection(unittest.TestCase):
    def test_plugin_declares_direct_redfish(self):
        executor = _executor({})
        plugin_cls = executor.plugin_registry.plugins[REDFISH_PLUGIN]
        self.assertIs(plugin_cls.CONNECTION_TYPE, RedfishConnectionManager)

    def test_direct_only_uses_direct(self):
        executor = _executor(DIRECT_CONFIG)
        self.assertIs(_resolve(executor), executor.connection_library[RedfishConnectionManager])

    def test_proxy_only_falls_back_to_proxy(self):
        executor = _executor(PROXY_CONFIG)
        self.assertIs(
            _resolve(executor), executor.connection_library[RedfishSshProxyConnectionManager]
        )

    def test_both_prefers_direct(self):
        executor = _executor(BOTH_CONFIG)
        self.assertIs(_resolve(executor), executor.connection_library[RedfishConnectionManager])

    def test_neither_skips_plugin(self):
        executor = _executor({})
        self.assertIsNone(_resolve(executor))
        self.assertNotIn(RedfishConnectionManager, executor.connection_library)
        self.assertFalse(
            executor._run_single_plugin(
                REDFISH_PLUGIN,
                executor.plugin_config.plugins[REDFISH_PLUGIN],
                [],
                queue_callback=None,
            )
        )

    def test_plugin_declaring_proxy_keeps_proxy_when_both_configured(self):
        executor = _executor(BOTH_CONFIG)
        plugin_cls = executor.plugin_registry.plugins[PROXY_PLUGIN]
        self.assertIs(plugin_cls.CONNECTION_TYPE, AmcRedfishSshProxyConnectionManager)
        self.assertIs(
            _resolve(executor, PROXY_PLUGIN),
            executor.connection_library[RedfishSshProxyConnectionManager],
        )

    def test_inventory_plugins_split_bmc_and_amc_when_both_configured(self):
        executor = _executor(BOTH_CONFIG)
        self.assertIs(
            _resolve(executor, "RedfishInventoryPlugin"),
            executor.connection_library[RedfishConnectionManager],
        )
        self.assertIs(
            _resolve(executor, "AmcRedfishInventoryPlugin"),
            executor.connection_library[RedfishSshProxyConnectionManager],
        )

    def test_endpoint_plugins_split_bmc_and_amc_when_both_configured(self):
        executor = _executor(BOTH_CONFIG)
        self.assertIs(
            _resolve(executor, "RedfishEndpointPlugin"),
            executor.connection_library[RedfishConnectionManager],
        )
        self.assertIs(
            _resolve(executor, "AmcRedfishEndpointPlugin"),
            executor.connection_library[RedfishSshProxyConnectionManager],
        )

    def test_amc_plugins_declare_amc_proxy(self):
        executor = _executor({})
        for plugin_name in AMC_PROXY_PLUGINS:
            with self.subTest(plugin=plugin_name):
                plugin_cls = executor.plugin_registry.plugins[plugin_name]
                self.assertIs(plugin_cls.CONNECTION_TYPE, AmcRedfishSshProxyConnectionManager)

    def test_amc_plugins_use_amc_proxy_when_configured(self):
        executor = _executor(AMC_PROXY_CONFIG)
        for plugin_name in AMC_PROXY_PLUGINS:
            with self.subTest(plugin=plugin_name):
                self.assertIs(
                    _resolve(executor, plugin_name),
                    executor.connection_library[AmcRedfishSshProxyConnectionManager],
                )

    def test_amc_plugins_fall_back_to_proxy_when_amc_proxy_absent(self):
        executor = _executor(PROXY_CONFIG)
        for plugin_name in AMC_PROXY_PLUGINS:
            with self.subTest(plugin=plugin_name):
                self.assertIs(
                    _resolve(executor, plugin_name),
                    executor.connection_library[RedfishSshProxyConnectionManager],
                )

    def test_amc_plugins_prefer_amc_proxy_when_both_proxies_configured(self):
        executor = _executor(BOTH_PROXIES_CONFIG)
        for plugin_name in AMC_PROXY_PLUGINS:
            with self.subTest(plugin=plugin_name):
                self.assertIs(
                    _resolve(executor, plugin_name),
                    executor.connection_library[AmcRedfishSshProxyConnectionManager],
                )

    def test_bmc_plugin_uses_proxy_and_amc_plugin_uses_amc_proxy_in_one_run(self):
        executor = _executor(BOTH_PROXIES_CONFIG)
        self.assertIs(
            _resolve(executor, "RedfishInventoryPlugin"),
            executor.connection_library[RedfishSshProxyConnectionManager],
        )
        self.assertIs(
            _resolve(executor, "AmcRedfishInventoryPlugin"),
            executor.connection_library[AmcRedfishSshProxyConnectionManager],
        )

    def test_amc_plugin_skipped_when_no_proxy_configured(self):
        executor = _executor(DIRECT_CONFIG)
        self.assertIsNone(_resolve(executor, PROXY_PLUGIN))
        self.assertNotIn(AmcRedfishSshProxyConnectionManager, executor.connection_library)


class TestBmcShellLoginSelection(unittest.TestCase):
    """Where plugins that run shell commands on the BMC take their SSH login from."""

    def test_direct_block_supplies_the_login(self):
        executor = _executor(DIRECT_CONFIG)
        for plugin_name in BMC_SHELL_PLUGINS:
            with self.subTest(plugin=plugin_name):
                manager = _resolve(executor, plugin_name)
                self.assertIsInstance(manager, OobSshConnectionManager)
                self.assertIsInstance(manager.connection_args, RedfishConnectionParams)
                self.assertEqual(manager.connection_args.host, "bmc.example.com")

    def test_proxy_only_supplies_the_login_from_its_ssh_section(self):
        executor = _executor(PROXY_CONFIG)
        for plugin_name in BMC_SHELL_PLUGINS:
            with self.subTest(plugin=plugin_name):
                manager = _resolve(executor, plugin_name)
                self.assertIsInstance(manager, OobSshConnectionManager)
                self.assertIsInstance(manager.connection_args, SSHConnectionParams)
                self.assertEqual(manager.connection_args.hostname, "bmc.example.com")
                self.assertEqual(manager.connection_args.username, "root")

    def test_both_blocks_prefer_the_direct_block(self):
        executor = _executor(BOTH_CONFIG)
        manager = _resolve(executor, "BmcJournalctlPlugin")
        self.assertIsInstance(manager.connection_args, RedfishConnectionParams)

    def test_amc_proxy_block_alone_does_not_supply_the_login(self):
        executor = _executor(AMC_PROXY_CONFIG)
        with self.assertLogs(executor.logger, level="ERROR") as captured_logs:
            self.assertIsNone(_resolve(executor, "BmcJournalctlPlugin"))
        self.assertNotIn(OobSshConnectionManager, executor.connection_library)
        self.assertIn("RedfishSshProxyConnectionManager", "\n".join(captured_logs.output))

    def test_proxy_targets_list_without_ssh_section_skips_the_plugin(self):
        executor = _executor(PROXY_TARGETS_ONLY_CONFIG)
        with self.assertLogs(executor.logger, level="ERROR") as captured_logs:
            self.assertIsNone(_resolve(executor, "BmcJournalctlPlugin"))
        self.assertNotIn(OobSshConnectionManager, executor.connection_library)
        self.assertIn("targets list", "\n".join(captured_logs.output))

    def test_invalid_proxy_block_skips_the_plugin_without_logging_its_values(self):
        executor = _executor(PROXY_CONFIG)
        executor.connection_configs = INVALID_PROXY_CONFIG
        with self.assertLogs(executor.logger, level="ERROR") as captured_logs:
            self.assertIsNone(_resolve(executor, "BmcJournalctlPlugin"))
        logged_text = "\n".join(captured_logs.output)
        self.assertNotIn(OobSshConnectionManager, executor.connection_library)
        self.assertIn("is not valid", logged_text)
        self.assertIn("port", logged_text)
        self.assertNotIn("sentinel-secret", logged_text)
        self.assertNotIn("not-a-port", logged_text)

    def test_neither_block_skips_the_plugin(self):
        executor = _executor({})
        with self.assertLogs(executor.logger, level="ERROR") as captured_logs:
            self.assertIsNone(_resolve(executor, "BmcJournalctlPlugin"))
        self.assertIn("RedfishConnectionManager", "\n".join(captured_logs.output))


if __name__ == "__main__":
    unittest.main()

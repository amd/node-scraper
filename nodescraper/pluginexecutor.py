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
from __future__ import annotations

import copy
import inspect
import json
import logging
import os
import uuid
from collections import deque
from collections.abc import Callable, Sequence
from typing import Any, Optional, Type, Union

from pydantic import BaseModel, ValidationError
from pydantic_core import to_jsonable_python

from nodescraper.base.oobsshdataplugin import OOBSSHDataPlugin
from nodescraper.connection.inband import InBandConnectionManager, TextFileArtifact
from nodescraper.connection.inband.osdetection import discover_and_write_os_family
from nodescraper.connection.oob_ssh import OobSshConnectionManager
from nodescraper.connection.redfish import (
    AmcRedfishSshProxyConnectionManager,
    RedfishConnectionManager,
    RedfishSshProxyConnectionManager,
    RedfishSshProxyConnectionParams,
)
from nodescraper.constants import DEFAULT_LOGGER
from nodescraper.enums import ExecutionStatus, OSFamily
from nodescraper.helpers.plugin_execution_target import (
    format_in_band_target_summary,
)
from nodescraper.interfaces import ConnectionManager, DataPlugin, PluginInterface
from nodescraper.interfaces.taskresulthook import TaskResultHook
from nodescraper.models import PluginConfig, SystemInfo, TaskResult
from nodescraper.models.pluginresult import PluginResult
from nodescraper.models.taskresult import STATUS_LOG_LEVEL_MAP
from nodescraper.pluginregistry import PluginRegistry, default_registry
from nodescraper.taskresulthooks import FileSystemLogHook
from nodescraper.taskresulthooks.filesystemloghook import hooks_for_fixed_directory
from nodescraper.typeutils import TypeUtils

OS_DISCOVERY_DIR = "os_discovery"
PLUGIN_ARGS_FILE = "plugin_config.json"
CONNECTION_CONFIG_FILE = "connection_config.json"

_CONNECTION_FALLBACK_ORDER: dict[type[ConnectionManager], tuple[type[ConnectionManager], ...]] = {
    RedfishConnectionManager: (RedfishConnectionManager, RedfishSshProxyConnectionManager),
    AmcRedfishSshProxyConnectionManager: (
        AmcRedfishSshProxyConnectionManager,
        RedfishSshProxyConnectionManager,
    ),
}


class _ScrubSkippedError(ValueError):
    """Raised when args cannot be dumped with secrets masked. Its message never holds values."""


def _describe_scrub_error(error: Exception) -> str:
    """Describe a validation or JSON-dump failure for a log line, without any input values.

    Args:
        error: The exception raised while validating or JSON-dumping args.

    Returns:
        str: For a ValidationError, each error's location and type. For _ScrubSkippedError, its
        message. For anything else, only the exception type, as its message may hold values.
    """
    if isinstance(error, ValidationError):
        details = "; ".join(
            f"{'.'.join(map(str, err['loc']))}: {err['type']}"
            for err in error.errors(include_input=False)
        )
        return f"validation failed ({details})"
    if isinstance(error, _ScrubSkippedError):
        return str(error)
    return f"{type(error).__name__} raised"


class PluginExecutor:
    """Class to manage execution of data collectors and error detectors"""

    def __init__(
        self,
        plugin_configs: list[PluginConfig],
        connections: Optional[dict[str, Union[dict, BaseModel]]] = None,
        system_info: Optional[SystemInfo] = None,
        logger: Optional[logging.Logger] = None,
        plugin_registry: Optional[PluginRegistry] = None,
        log_path: Optional[str] = None,
        session_id: Optional[str] = None,
        plugin_run_result_hooks: Optional[Sequence[Callable[[PluginResult], None]]] = None,
    ):
        """Initialize the PluginExecutor instance.

        Args:
            plugin_configs (list[PluginConfig]): This is a list of the PluginConfig Object, when this list is greater than a single PluginConfig
                then the plugin_configs will be merged into a single PluginConfig. The single PluginConfig post merge will be used to control
                all of the execution that is done by this executor. It will run all `plugins` defined in the merged PluginConfig.
            connections (Optional[dict[str, Union[dict, BaseModel]]], optional): Connections is a dictionary where the
                keys represent connection names and the values are either dictionaries or BaseModel instances containing the connection details
                Optionally the user can provide just the dict[str, dict[Any,Any]] In this case the dictionary attributed to that connection name
                will be transformed into a BaseModel instance and it will raise an error when this model fails to validate.
                Any key in this dict will be promptly built using the args during `__init__` even if the connection is not used by any of the tasks
                defined in the plugin_configs. If the connection isn't defined for a particular Plugin but that plugin requires the connection then
                that connection will be built anyway but the arguments will not be provided which may lead to connection to not being properly established.
                It is recommended that in-band connection arg should always be provided for remote connections. Defaults to None.
            system_info (Optional[SystemInfo], optional): System information for the plugin executor, this is passed to the connection, and plugins, The executor will
                only give out copies to other components. If the original system_info passed here is OSFamily.UNKOWN then the executor will attempt to detect the correct OS family
                by starting a in-band connection and then determining the correct OS family. Defaults to None.
            logger (Optional[logging.Logger], optional): Logger instance for the plugin executor. Defaults to None.
            plugin_registry (Optional[PluginRegistry], optional): Plugin registry instance for the plugin executor, when this is None then the PluginRegistry will be
            assigned a default `PluginRegistry()`. Defaults to None.
            log_path (Optional[str], optional): Path to the log file for the plugin executor. When this is defined then the FileSystemLogHook will be automatically
                added to the connection results hooks resulting in it logging to the defined folder. Defaults to None.
            session_id (Optional[str], optional): Session identifier for the plugin executor. Defaults to None.
            plugin_run_result_hooks (Optional[Sequence[Callable[[PluginResult], None]]], optional): Sequence of callables to be executed with the result of each plugin run. When this is
            None then then this will be made empty list [] . Defaults to None.

        Raises:
            ValueError: If the provided session_id is not a valid UUID string.
        """
        if logger is None:
            logger = logging.getLogger(DEFAULT_LOGGER)
        self.logger = logger

        self.plugin_registry = plugin_registry or default_registry()

        if system_info is None:
            system_info = SystemInfo()
        self.system_info = system_info

        if session_id is not None:
            try:
                uuid.UUID(session_id)
                self.session_id = session_id
            except (ValueError, AttributeError, TypeError) as e:
                raise ValueError(
                    f"session_id must be a valid UUID string, got: {session_id}"
                ) from e
        else:
            self.session_id = None

        self.plugin_config = self.merge_configs(plugin_configs)

        self.connection_library: dict[type[ConnectionManager], ConnectionManager] = {}
        self.connection_configs: dict[str, Union[dict, BaseModel]] = (
            dict(connections) if connections else {}
        )

        self.log_path = log_path

        # Scrubbed args of every plugin run, in run order, written to PLUGIN_ARGS_FILE
        self.plugin_run_args: list[dict[str, Any]] = []

        self.plugin_run_result_hooks: list[Callable[[PluginResult], None]] = (
            list(plugin_run_result_hooks) if plugin_run_result_hooks else []
        )

        self.connection_result_hooks: list[TaskResultHook] = []
        if log_path:
            self.connection_result_hooks.append(FileSystemLogHook(log_base_path=log_path))

        self._populate_connection_library(connections)

        if self.system_info.name:
            self.logger.info("System Name: %s", self.system_info.name)
        if self.system_info.sku:
            self.logger.info("System SKU: %s", self.system_info.sku)
        if self.system_info.platform:
            self.logger.info("System Platform: %s", self.system_info.platform)
        self.logger.info(
            "%s",
            format_in_band_target_summary(self.system_info, self.connection_configs),
        )

    def _populate_connection_library(
        self, connections: dict[str, dict[str, Any] | BaseModel] | None
    ) -> None:
        """Init the connection library with the provided connections.

        Args:
            connections (dict[str, dict[str, Any]]): A dictionary mapping connection names to their arguments.
            where the first level of the dict is always a name of the connection class and then its arguments.
        """
        if connections is None:
            return
        for connection, connection_args in connections.items():
            if connection not in self.plugin_registry.connection_managers:
                self.logger.error(
                    "Unable to find registered connection manager class for %s",
                    connection,
                )
                continue

            connection_manager = self.plugin_registry.connection_managers[connection]

            self.connection_library[connection_manager] = connection_manager(
                system_info=self.system_info,
                logger=self.logger,
                connection_args=connection_args,
                task_result_hooks=self.connection_result_hooks,
                session_id=self.session_id,
            )

    @staticmethod
    def _deep_merge_plugin_args(existing: dict, incoming: dict) -> dict:
        """Merge incoming plugin args into existing; do not let empty dicts overwrite
        For instance when --plugin--configs and run-plugin is used in same cmd."""
        result = dict(existing)
        for k, v in incoming.items():
            if v is None:
                continue
            if k in ("collection_args", "analysis_args") and isinstance(v, dict):
                existing_sub = result.get(k)
                if isinstance(existing_sub, dict) and v:
                    result[k] = {**existing_sub, **v}
                elif v:
                    result[k] = dict(v)
            else:
                result[k] = v
        return result

    @staticmethod
    def merge_configs(plugin_configs: list[PluginConfig]) -> PluginConfig:
        """Merge multiple PluginConfig instances into a single PluginConfig.

        Args:
            plugin_configs (list[PluginConfig]): A list of PluginConfig instances to merge.

        Returns:
            PluginConfig: A single PluginConfig instance containing the merged configurations.
        """
        merged_config = PluginConfig()
        for config in plugin_configs:
            merged_config.global_args.update(config.global_args)
            for plugin_name, plugin_args in config.plugins.items():
                if plugin_name in merged_config.plugins and plugin_args:
                    merged_config.plugins[plugin_name] = PluginExecutor._deep_merge_plugin_args(
                        merged_config.plugins[plugin_name], plugin_args
                    )
                elif plugin_name in merged_config.plugins:
                    pass  # dont overwrite with empty from run-plugins subparser
                else:
                    merged_config.plugins[plugin_name] = dict(plugin_args)
            merged_config.result_collators.update(config.result_collators)
            merged_config.post_action_plugins.extend(config.post_action_plugins)

        return merged_config

    def discover_os_info(self) -> None:
        """Use a dedicated InBandConnectionManager to discover OS info and update system_info.

        The discovery connection is separate from the connection library and its result is
        saved under ``<log_path>/os_discovery`` so it does not mix with the results of the
        connections used by plugins. self.system_info will be updated with the discovered OS info.
        """
        if self.log_path:
            hooks = hooks_for_fixed_directory(
                self.connection_result_hooks,
                os.path.join(self.log_path, OS_DISCOVERY_DIR),
            )
        else:
            hooks = list(self.connection_result_hooks)
        try:
            inband_connection = InBandConnectionManager(
                system_info=self.system_info,
                logger=self.logger,
                connection_args=self.connection_configs.get(InBandConnectionManager.__name__),
                task_result_hooks=hooks,
                parent=OS_DISCOVERY_DIR,
                session_id=self.session_id,
            )
        except Exception as e:
            # Raised for missing or invalid connection args or an invalid session_id.
            self.logger.error(
                "Error occurred while initializing InBandConnectionManager: %s", str(e)
            )
            return
        try:
            result = inband_connection.connect() if inband_connection else None
            if (not inband_connection) or (not result) or (result.status != ExecutionStatus.OK):
                self.logger.info(
                    "InBandConnectionManager not available or failed to connect for OS discovery. Skipping OS discovery."
                )
                return
            discover_and_write_os_family(inband_connection, self.system_info, self.logger)
        except Exception as e:
            self.logger.error(
                "Error occurred during OS discovery with InBandConnectionManager: %s",
                str(e),
            )
        finally:
            inband_connection.safe_disconnect()

    def _resolve_first_configured_manager(
        self,
        plugin_name: str,
        manager_classes: tuple[type[ConnectionManager], ...],
    ) -> Optional[ConnectionManager]:
        """Return the first of manager_classes that has a block in the connection config.

        Args:
            plugin_name: Registry key for the plugin (for logging).
            manager_classes: Connection manager classes in order of preference.

        Returns:
            The connection manager instance, or None when none of them is configured.
        """
        manager_names = [manager_class.__name__ for manager_class in manager_classes]
        for manager_name in manager_names:
            if manager_name not in self.connection_configs:
                continue
            mgr_impl = self.plugin_registry.connection_managers.get(manager_name)
            conn_mgr = self.connection_library.get(mgr_impl) if mgr_impl else None
            if conn_mgr is not None:
                return conn_mgr
        self.logger.error(
            "%s requires %s in the connection config",
            plugin_name,
            " or ".join(manager_names),
        )
        return None

    def _resolve_bmc_ssh_connection_args(
        self, plugin_name: str
    ) -> Optional[Union[dict[str, Any], BaseModel]]:
        """Find the BMC SSH login from the RedfishConnectionManager block or the proxy ssh section.

        Args:
            plugin_name: Registry key for the plugin (for logging).

        Returns:
            The connection args for the BMC SSH manager, or None when no usable block is
            configured (the reason is logged and the caller skips the plugin).
        """
        redfish_args = self.connection_configs.get(RedfishConnectionManager.__name__)
        if redfish_args is not None:
            return redfish_args

        proxy_manager_name = RedfishSshProxyConnectionManager.__name__
        proxy_args = self.connection_configs.get(proxy_manager_name)
        if proxy_args is None:
            self.logger.error(
                "%s requires %s or %s in the connection config",
                plugin_name,
                RedfishConnectionManager.__name__,
                proxy_manager_name,
            )
            return None

        try:
            proxy_params = RedfishSshProxyConnectionParams.model_validate(proxy_args)
        except ValueError as validation_error:
            self.logger.error(
                "%s skipped: the %s block is not valid, so its BMC SSH login cannot be used: %s",
                plugin_name,
                proxy_manager_name,
                _describe_scrub_error(validation_error),
            )
            return None
        if proxy_params.ssh is None:
            self.logger.error(
                "%s skipped: BMC shell plugins use a single BMC, and the %s block has a targets "
                "list with no top-level ssh section",
                plugin_name,
                proxy_manager_name,
            )
            return None
        return proxy_params.ssh

    def _get_connection_manager_for_plugin(
        self,
        plugin_class: type,
        plugin_name: str,
    ) -> Optional[ConnectionManager]:
        """Resolve and (if needed) initialise the connection manager for *plugin_class*.

        Returns the :class:`~nodescraper.interfaces.ConnectionManager` instance to
        use, or ``None`` if one cannot be obtained (errors are logged and the caller
        should skip the plugin).

        The resolved manager is stored in ``self.connection_library`` so that it can
        be shared across plugins that require the same type.

        Some connection types fall back to a second manager when their own block is not in
        the connection config (see _CONNECTION_FALLBACK_ORDER): plugins declaring
        RedfishConnectionManager fall back to RedfishSshProxyConnectionManager, and
        plugins declaring AmcRedfishSshProxyConnectionManager fall back to
        RedfishSshProxyConnectionManager. Plugins declaring
        RedfishSshProxyConnectionManager always use that proxy.

        Plugins that run shell commands on the BMC (OOBSSHDataPlugin) take their SSH
        login from RedfishConnectionManager, or from the ssh section of
        RedfishSshProxyConnectionManager when the former is not configured
        (see _resolve_bmc_ssh_connection_args).
        """
        if not plugin_class.CONNECTION_TYPE:
            return None

        if issubclass(plugin_class, OOBSSHDataPlugin):
            mgr_impl = OobSshConnectionManager
            connection_args = self._resolve_bmc_ssh_connection_args(plugin_name)
            if connection_args is None:
                return None
        else:
            connection_manager_class: Type[ConnectionManager] = plugin_class.CONNECTION_TYPE
            fallback_order = _CONNECTION_FALLBACK_ORDER.get(connection_manager_class)
            if fallback_order is not None:
                return self._resolve_first_configured_manager(plugin_name, fallback_order)
            if connection_manager_class.__name__ in self.plugin_registry.connection_managers:
                mgr_impl = self.plugin_registry.connection_managers[
                    connection_manager_class.__name__
                ]
            elif (
                inspect.isclass(connection_manager_class)
                and issubclass(connection_manager_class, ConnectionManager)
                and not inspect.isabstract(connection_manager_class)
            ):
                # External packages set CONNECTION_TYPE on the plugin; use it when
                # not listed under nodescraper.connection_managers entry points.
                mgr_impl = connection_manager_class
            else:
                self.logger.error(
                    "Unable to find registered connection manager class for %s that is required by %s",
                    getattr(connection_manager_class, "__name__", connection_manager_class),
                    plugin_name,
                )
                return None
            connection_args = None

        if mgr_impl not in self.connection_library:
            self.logger.info("Initializing connection manager for %s", mgr_impl.__name__)
            init_kwargs = {
                "system_info": self.system_info,
                "logger": self.logger,
                "task_result_hooks": self.connection_result_hooks,
                "session_id": self.session_id,
            }
            if connection_args is not None:
                init_kwargs["connection_args"] = connection_args
            try:
                self.connection_library[mgr_impl] = mgr_impl(**init_kwargs)
            except Exception as e:
                self.logger.error(
                    "Failed to initialize %s for %s: %s",
                    mgr_impl.__name__,
                    plugin_name,
                    e,
                )
                return None

        return self.connection_library[mgr_impl]

    def _run_single_plugin(
        self,
        plugin_name: str,
        plugin_args: dict,
        plugin_results: list[PluginResult],
        *,
        queue_callback: Optional[Callable],
    ) -> bool:
        """Instantiate and run one plugin, appending its result to *plugin_results*.

        Args:
            plugin_name:     Registry key for the plugin to run.
            plugin_args:     Arguments forwarded to ``plugin_inst.run()``.
            plugin_results:  Accumulated results list; mutated in-place on success.
            queue_callback:  Passed to the plugin constructor so it can enqueue
                             additional plugins.  Pass ``None`` for post-action
                             plugins that must not extend the primary queue.

        Returns:
            ``True`` if the plugin ran (or raised an unexpected exception that was
            logged), ``False`` if it was skipped due to a registry miss, missing
            connection manager, or invalid global args.
        """
        # With a lazy registry this is where the plugin module is imported.
        plugin_class = self.plugin_registry.plugins.get(plugin_name)
        if plugin_class is None:
            self.logger.error("Unable to find registered plugin for name %s", plugin_name)
            return False

        init_payload = {
            "system_info": self.system_info,
            "logger": self.logger,
            "queue_callback": queue_callback,
            "log_path": self.log_path,
            "session_id": self.session_id,
        }

        conn_mgr: Optional[ConnectionManager] = None
        if plugin_class.CONNECTION_TYPE:
            conn_mgr = self._get_connection_manager_for_plugin(plugin_class, plugin_name)
            connection_config = self.connection_configs.get(plugin_class.CONNECTION_TYPE.__name__)
            init_payload["connection_args"] = connection_config
            if conn_mgr is None:
                return False
            init_payload["connection_manager"] = conn_mgr
        try:
            plugin_inst = plugin_class(**init_payload)

            plugin_run_args = copy.deepcopy(plugin_args)

            try:
                global_run_args = self.apply_global_args_to_plugin(
                    plugin_inst, plugin_class, self.plugin_config.global_args
                )

                run_payload = self.merge_plugin_run_args(plugin_run_args, global_run_args)
            except ValueError as ve:
                self.logger.error(
                    "Invalid global_args for plugin %s: %s. Skipping plugin.",
                    plugin_name,
                    str(ve),
                )
                return False

            # Record before running so a plugin that raises still has its args saved
            self._record_plugin_run_args(
                plugin_name,
                plugin_class,
                run_payload,
                post_action=queue_callback is None,
            )
            plugin_result = plugin_inst.run(**run_payload)
            plugin_results.append(plugin_result)
            for hook in self.plugin_run_result_hooks:
                hook(plugin_result)

        except Exception as e:
            self.logger.exception("Unexpected exception when running plugin %s: %s", plugin_name, e)
            if conn_mgr is not None:
                conn_mgr.safe_disconnect()

        return True

    def run_queue(self) -> list[PluginResult]:
        """Run the plugin queue and return results

        Returns:
            list[PluginResult]: List of results from running the plugins in the queue
        """
        plugin_results = []
        # A reused executor's plugin_config.json only holds the runs of this queue
        self.plugin_run_args = []
        if self.connection_configs:
            self._write_connection_config_file()
        # For Plugins discover OS Family
        if self.system_info.os_family is None or self.system_info.os_family == OSFamily.UNKNOWN:
            self.discover_os_info()
        plugin_queue = deque(self.plugin_config.plugins.items())
        try:
            while len(plugin_queue) > 0:
                plugin_name, plugin_args = plugin_queue.popleft()
                self.logger.info("-" * 50)
                self._run_single_plugin(
                    plugin_name,
                    plugin_args,
                    plugin_results,
                    queue_callback=plugin_queue.append,
                )
        except Exception as e:
            self.logger.exception("Unexpected exception running plugin queue: %s", str(e))
        finally:
            try:
                # Run post-action plugins before tearing down connections or collating
                # results so that post-actions still have access to live connections
                # and their results are included in the collator output.
                self._run_post_actions(plugin_results)
                self._run_result_collators(plugin_results)
            finally:
                try:
                    self._close_connections()
                finally:
                    # Written last so it includes post-actions, even if the queue raised
                    self._write_run_file(PLUGIN_ARGS_FILE, self.plugin_run_args)

        return plugin_results

    def _record_plugin_run_args(
        self,
        plugin_name: str,
        plugin_class: type[PluginInterface],
        run_payload: dict[str, Any],
        *,
        post_action: bool,
    ) -> None:
        """Append the scrubbed run args of one plugin run to ``self.plugin_run_args``.

        ``collection_args`` and ``analysis_args`` are recorded as the JSON-mode dump of the
        plugin's args models (CollectorArgs / AnalyzerArgs), which masks SecretStr fields. A key
        that cannot be validated into a model or dumped is left out of the record with a warning,
        so unscrubbed args are never written. Other kwargs hold no secrets and are recorded as JSON.
        Nothing here raises, the plugin always runs.

        Args:
            plugin_name: Registry key for the plugin.
            plugin_class: The plugin class, whose COLLECTOR_ARGS / ANALYZER_ARGS are used.
            run_payload: Kwargs that will be passed to ``plugin_inst.run()``.
            post_action: True when the plugin runs as a post-action.
        """
        args: dict[str, Any] = {}
        for key, value in run_payload.items():
            try:
                if key == "collection_args":
                    args[key] = self._dump_collection_args(plugin_name, plugin_class, value)
                elif key == "analysis_args":
                    args[key] = self._dump_args_model(
                        getattr(plugin_class, "ANALYZER_ARGS", None), value
                    )
                else:
                    args[key] = to_jsonable_python(value, fallback=str)
            except Exception as e:
                self.logger.warning(
                    "%s of plugin %s left out of %s, it cannot be scrubbed: %s",
                    key,
                    plugin_name,
                    PLUGIN_ARGS_FILE,
                    _describe_scrub_error(e),
                )
        self.plugin_run_args.append(
            {"plugin": plugin_name, "post_action": post_action, "args": args}
        )

    @staticmethod
    def _dump_args_model(args_cls: Any, value: Any) -> Any:
        """Return value as an args model's JSON-mode dump, which masks its secrets.

        Args:
            args_cls: Pydantic args model class used to validate a dict value, or None.
            value: Pydantic model instance, dict of args, or None.

        Raises:
            _ScrubSkippedError: If value is neither a pydantic model nor a dict with an args model.
            ValidationError: If a dict value fails validation.
            PydanticSerializationError: If the model cannot be dumped in JSON mode.

        Returns:
            Any: The JSON-mode dump, or None when value is None.
        """
        if value is None:
            return None
        if isinstance(value, BaseModel):
            model = value
        elif (
            isinstance(value, dict)
            and isinstance(args_cls, type)
            and issubclass(args_cls, BaseModel)
        ):
            model = args_cls.model_validate(value)
        else:
            raise _ScrubSkippedError(
                f"{type(value).__name__} is not a pydantic model and there is no args model to "
                f"validate it (args class: {args_cls!r})"
            )
        return model.model_dump(mode="json")

    def _dump_collection_args(
        self, plugin_name: str, plugin_class: type[PluginInterface], value: Any
    ) -> Any:
        """Dump collection_args per collector, resolved like DataPlugin._resolve_collector_args.

        A collector whose args cannot be scrubbed is left out with a warning; the others are kept.

        Args:
            plugin_name: Registry key for the plugin (for logging).
            plugin_class: The plugin class.
            value: collection_args passed to ``run()``.

        Raises:
            _ScrubSkippedError: If the plugin has no collector classes, or no collector's args could
                be scrubbed.

        Returns:
            Any: None when value is None. For one collector, its scrubbed args (None when keyed
            input has no entry for it). For several, scrubbed args keyed by collector name.
        """
        if value is None:
            return None
        get_collector_classes = getattr(plugin_class, "get_collector_classes", None)
        collector_classes = get_collector_classes() if callable(get_collector_classes) else ()
        if not collector_classes:
            raise _ScrubSkippedError("the plugin has no collector classes to validate them with")
        collector_names = {collector_cls.__name__ for collector_cls in collector_classes}
        # Keys that match no collector are ignored, as DataPlugin._resolve_collector_args does
        keyed = isinstance(value, dict) and bool(collector_names.intersection(value))

        collector_args_class = getattr(plugin_class, "_collector_args_class", None)
        scrubbed: dict[str, Any] = {}
        failed = 0
        for collector_cls in collector_classes:
            name = collector_cls.__name__
            raw_args = value.get(name) if keyed else value
            if raw_args is None:
                continue
            try:
                args_cls = (
                    collector_args_class(collector_cls) if callable(collector_args_class) else None
                )
                scrubbed[name] = self._dump_args_model(args_cls, raw_args)
            except Exception as e:
                failed += 1
                self.logger.warning(
                    "collection_args of plugin %s for collector %s left out of %s, they cannot "
                    "be scrubbed: %s",
                    plugin_name,
                    name,
                    PLUGIN_ARGS_FILE,
                    _describe_scrub_error(e),
                )
        if failed and not scrubbed:
            raise _ScrubSkippedError("no collector's args could be scrubbed")
        if len(collector_classes) == 1:
            return scrubbed.get(collector_classes[0].__name__)
        return scrubbed

    def _connection_managers_for_scrub(self) -> dict[str, type[ConnectionManager]]:
        """Return connection manager classes by name, for scrubbing the connection config.

        Registered managers come first. External managers that are only set as the
        ``CONNECTION_TYPE`` of a plugin in this run are added so their configs are scrubbed by
        their own args model too. Only the plugins of this run are looked up, never the whole
        registry.

        Returns:
            dict[str, type[ConnectionManager]]: Connection manager classes by class name.
        """
        managers: dict[str, type[ConnectionManager]] = {}
        plugin_names = list(self.plugin_config.plugins) + [
            post_action.plugin for post_action in self.plugin_config.post_action_plugins
        ]
        for plugin_name in plugin_names:
            try:
                plugin_class = self.plugin_registry.plugins.get(plugin_name)
            except Exception as e:
                self.logger.warning(
                    "Plugin %s not looked up for %s, its connection type cannot be resolved: %s",
                    plugin_name,
                    CONNECTION_CONFIG_FILE,
                    e,
                )
                continue
            connection_type = getattr(plugin_class, "CONNECTION_TYPE", None)
            if isinstance(connection_type, type):
                managers.setdefault(connection_type.__name__, connection_type)
        # Registered managers take precedence over plugin-declared ones with the same name
        managers.update(self.plugin_registry.connection_managers)
        return managers

    def _dumped_connection_configs(self) -> dict[str, Any]:
        """Return each connection config as the JSON-mode dump of its connection args model.

        The model (a nodescraper.models.ConnectionParams) keeps secrets out of its JSON dump. A
        connection that cannot be dumped (unknown manager, no args model, not a pydantic model,
        validation error, JSON-dump error) is left out with a warning and nothing raises.

        Returns:
            dict[str, Any]: Scrubbed connection configs by connection manager name.
        """
        managers = self._connection_managers_for_scrub()
        scrubbed: dict[str, Any] = {}
        for name, cfg in self.connection_configs.items():
            try:
                manager = managers.get(name)
                if manager is None:
                    raise _ScrubSkippedError("no connection manager is known by that name")
                model_cls = getattr(manager, "CONNECTION_ARGS_MODEL", None)
                if isinstance(cfg, BaseModel):
                    model = cfg
                elif isinstance(model_cls, type) and issubclass(model_cls, BaseModel):
                    model = model_cls.model_validate(cfg)
                else:
                    raise _ScrubSkippedError(
                        f"the config is not a pydantic model and {manager.__name__} has no "
                        "CONNECTION_ARGS_MODEL (a nodescraper.models.ConnectionParams) to "
                        "validate it"
                    )
                scrubbed[name] = model.model_dump(mode="json")
            except Exception as e:
                self.logger.warning(
                    "Connection %s left out of %s, it cannot be scrubbed: %s",
                    name,
                    CONNECTION_CONFIG_FILE,
                    _describe_scrub_error(e),
                )
        return scrubbed

    def _write_connection_config_file(self) -> None:
        """Write the scrubbed connection configs to CONNECTION_CONFIG_FILE.

        Connections that cannot be scrubbed are left out; with none left the file is skipped.
        """
        if not self.log_path:
            return
        payload = self._dumped_connection_configs()
        if not payload:
            self.logger.warning(
                "%s not written, no connection config could be scrubbed",
                CONNECTION_CONFIG_FILE,
            )
            return
        self._write_run_file(CONNECTION_CONFIG_FILE, payload)

    def _write_run_file(self, filename: str, payload: Any) -> None:
        """Write payload as JSON to filename at the top level of the run's log directory.

        Does nothing when ``self.log_path`` is unset. A write failure is logged and the file is
        skipped, it never fails the run.

        Args:
            filename: File name, resolved under ``self.log_path`` like other file artifacts.
            payload: JSON-serialisable data to write.
        """
        if not self.log_path:
            return
        try:
            TextFileArtifact(filename=filename, contents=json.dumps(payload, indent=2)).log_model(
                self.log_path
            )
        except Exception as e:
            self.logger.error("%s not written to %s: %s", filename, self.log_path, e)

    def _run_result_collators(self, plugin_results: list[PluginResult]) -> None:
        """Run the configured result collators over the plugin and connection results."""
        if not self.plugin_config.result_collators:
            return

        self.logger.info("Running result collators")
        connection_results = [
            connection_manager.result for connection_manager in self.connection_library.values()
        ]
        for collator, collator_args in self.plugin_config.result_collators.items():
            collator_class = self.plugin_registry.result_collators.get(collator)
            if collator_class is None:
                self.logger.warning("No result collator found in registry for name: %s", collator)
                continue

            self.logger.info("Running %s result collator", collator)
            collator_inst = collator_class(logger=self.logger, log_path=self.log_path)
            collator_inst.collate_results(plugin_results, connection_results, **collator_args)

    def _log_connection_result(self, result: TaskResult) -> None:
        self.logger.log(
            STATUS_LOG_LEVEL_MAP.get(result.status, logging.INFO),
            "Connection result for %s: %s%s",
            result.task,
            result.status.name,
            f" - {result.message}" if result.message else "",
        )

    def _close_connections(self) -> None:
        """Close every connection and log the connection results.

        Each manager's own result was already saved by connect(). A failing disconnect cannot
        prevent the remaining connections from being closed.
        """
        self.logger.info("Closing connections")
        for connection_manager in self.connection_library.values():
            connection_manager.safe_disconnect()
            result = connection_manager.result
            if result.status != ExecutionStatus.UNSET or result.events:
                self._log_connection_result(result)

    def _run_post_actions(self, plugin_results: list[PluginResult]) -> None:
        """Evaluate post-action conditions and run qualifying plugins.

        Post-action plugins are run after all primary plugins have finished but
        *before* connections are closed, so they have full access to the same
        connection managers.  Their :class:`~nodescraper.models.PluginResult`
        objects are appended to *plugin_results* in-place, making them visible
        to result collators and any ``plugin_run_result_hooks``.

        Each :class:`~nodescraper.models.PostActionPluginConfig` entry in
        ``self.plugin_config.post_action_plugins`` is evaluated independently;
        those whose conditions are satisfied (OR semantics within each entry's
        ``conditions`` list) are run in order.

        .. note::
            The same plugin name may appear in multiple entries with different
            ``conditions`` or ``plugin_args``.  Each entry is an independent
            trigger — if both entries' conditions are met the plugin runs once
            per matching entry.  To trigger a single run on condition A **or**
            condition B, place both conditions inside the same entry's
            ``conditions`` list rather than using two entries.

        Args:
            plugin_results: Accumulated primary plugin results.  Mutated in-place
                with results from post-action plugins that fire.
        """
        if not self.plugin_config.post_action_plugins:
            return

        self.logger.info("Evaluating post-action plugin conditions")

        for post_action in self.plugin_config.post_action_plugins:
            plugin_name = post_action.plugin

            if not post_action.should_run(plugin_results):
                self.logger.info("Post-action plugin %s: conditions not met, skipping", plugin_name)
                continue

            self.logger.info("=" * 50)
            self.logger.info("Running post-action plugin: %s", plugin_name)

            self._run_single_plugin(
                plugin_name,
                post_action.plugin_args,
                plugin_results,
                queue_callback=None,
            )

    @staticmethod
    def merge_plugin_run_args(plugin_args: dict, global_run_args: dict) -> dict:
        """Apply per-plugin run() overrides on top of global defaults."""
        run_payload = copy.deepcopy(global_run_args)
        plugin_overrides = copy.deepcopy(plugin_args)
        for args_key in ("analysis_args", "collection_args"):
            plugin_nested = plugin_overrides.pop(args_key, None)
            if plugin_nested is None:
                continue
            global_nested = run_payload.get(args_key)
            if isinstance(global_nested, dict) and isinstance(plugin_nested, dict):
                run_payload[args_key] = {**global_nested, **plugin_nested}
            else:
                run_payload[args_key] = plugin_nested
        run_payload.update(plugin_overrides)
        return run_payload

    def apply_global_args_to_plugin(
        self,
        plugin_inst: PluginInterface,
        plugin_class: type,
        global_args: dict,
    ) -> dict:
        """
        Applies global arguments to the plugin instance, including standard attributes
        and merging Pydantic model arguments (collection_args, analysis_args).

        Args:
            plugin_inst: The plugin instance to update.
            plugin_class: The plugin class (needed for model instantiation).
            global_args: Dict of global argument overrides.
        """

        run_args = {}
        for key in global_args:
            if key in ("collection_args", "analysis_args"):
                continue
            run_args[key] = global_args[key]

        if "collection_args" in global_args and hasattr(plugin_class, "COLLECTOR_ARGS"):
            collector_args = plugin_class.COLLECTOR_ARGS
            if (
                isinstance(plugin_inst, DataPlugin)
                and plugin_class.get_collector_classes()
                and isinstance(collector_args, dict)
            ):
                per_collector_args: dict[str, dict] = {}
                for collector_cls in plugin_class.get_collector_classes():
                    args_cls = plugin_class._collector_args_class(collector_cls)
                    if args_cls is None:
                        continue
                    filtered = TypeUtils.filter_to_model_fields(
                        args_cls, global_args["collection_args"]
                    )
                    if filtered:
                        per_collector_args[collector_cls.__name__] = filtered
                if per_collector_args:
                    run_args["collection_args"] = per_collector_args
            elif collector_args is not None and not isinstance(collector_args, dict):
                filtered = TypeUtils.filter_to_model_fields(
                    collector_args, global_args["collection_args"]
                )
                if filtered:
                    run_args["collection_args"] = filtered

        if (
            "analysis_args" in global_args
            and hasattr(plugin_class, "ANALYZER_ARGS")
            and plugin_class.ANALYZER_ARGS is not None
        ):
            filtered = TypeUtils.filter_to_model_fields(
                plugin_class.ANALYZER_ARGS, global_args["analysis_args"]
            )
            if filtered:
                run_args["analysis_args"] = filtered

        return run_args

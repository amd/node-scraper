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
import argparse
import csv
import glob
import json
import logging
import os
import sys
from copy import deepcopy
from pathlib import Path
from typing import Optional, Sequence, Tuple

from pydantic import BaseModel, ValidationError

from nodescraper.cli.inputargtypes import ModelArgHandler
from nodescraper.configbuilder import ConfigBuilder
from nodescraper.configregistry import ConfigRegistry
from nodescraper.enums import ExecutionStatus, SystemInteractionLevel, SystemLocation
from nodescraper.models import PluginConfig, PluginResult, SystemInfo, TaskResult
from nodescraper.models import systeminfo as systeminfo_mod
from nodescraper.pluginexecutor import PluginExecutor
from nodescraper.pluginregistry import PluginRegistry
from nodescraper.resultcollators.tablesummary import TableSummary


def get_system_info(args: argparse.Namespace) -> SystemInfo:
    """build system info object using args

    Args:
        args (argparse.Namespace): parsed args

    The deprecated system location (``--sys-location`` or the connection config
    ``sys_location`` key) is only applied while ``SYSTEM_LOCATION_ENABLED`` is True.

    Raises:
        argparse.ArgumentTypeError: if system location arg is invalid

    Returns:
        SystemInfo: system info instance
    """

    if args.system_config:
        system_info = args.system_config
    else:
        system_info = SystemInfo()

    if args.sys_name:
        system_info.name = args.sys_name

    if args.sys_sku:
        system_info.sku = args.sys_sku

    if args.sys_platform:
        system_info.platform = args.sys_platform

    # Deprecated: only honour sys_location while the kill switch is on.
    if systeminfo_mod.SYSTEM_LOCATION_ENABLED:
        conn = getattr(args, "connection_config", None) or {}
        location_name = getattr(args, "sys_location", None) or conn.get("sys_location")
        if location_name:
            try:
                system_info.location = getattr(SystemLocation, str(location_name).upper())
            except Exception as e:
                raise argparse.ArgumentTypeError("Invalid input for system location") from e

    return system_info


def warn_if_sys_location_used(
    args: argparse.Namespace, system_info: SystemInfo, logger: logging.Logger
) -> None:
    """Log a deprecation warning when the deprecated system location is set anywhere.

    The location can come from ``--sys-location``, a ``sys_location`` key in
    ``--connection-config`` or ``location`` in ``--system-config``. When
    ``SYSTEM_LOCATION_ENABLED`` is False the warning also says the value is ignored.

    Args:
        args (argparse.Namespace): parsed args
        system_info (SystemInfo): system info built from the args
        logger (logging.Logger): logger instance

    Returns:
        None
    """
    conn = getattr(args, "connection_config", None) or {}
    used = (
        getattr(args, "sys_location", None) is not None
        or (isinstance(conn, dict) and "sys_location" in conn)
        or system_info.location is not None
    )
    if not used:
        return
    if systeminfo_mod.SYSTEM_LOCATION_ENABLED:
        logger.warning("%s", systeminfo_mod.SYSTEM_LOCATION_DEPRECATION_MSG)
    else:
        logger.warning(
            "%s The system location setting is disabled and is being ignored.",
            systeminfo_mod.SYSTEM_LOCATION_DEPRECATION_MSG,
        )


def get_log_name_slug(system_info: SystemInfo) -> str:
    """Return the system name in a form safe for log directory and csv names.

    Args:
        system_info (SystemInfo): system info instance

    Returns:
        str: lower-cased name with '-' and '.' replaced by '_', or "" when no name is set
    """
    if not system_info.name:
        return ""
    return system_info.name.lower().replace("-", "_").replace(".", "_")


def build_run_dir_name(sname: str, timestamp: str) -> str:
    """Build the run log directory name.

    Args:
        sname (str): system name slug from get_log_name_slug, may be empty
        timestamp (str): run timestamp

    Returns:
        str: scraper_logs_<sname>_<timestamp>, or scraper_logs_<timestamp> when sname is empty
    """
    if sname:
        return f"scraper_logs_{sname}_{timestamp}"
    return f"scraper_logs_{timestamp}"


def get_plugin_configs(
    plugin_config_input: list[str],
    system_interaction_level: SystemInteractionLevel,
    built_in_configs: dict[str, PluginConfig],
    parsed_plugin_args: dict[str, argparse.Namespace],
    plugin_subparser_map: dict[str, tuple[argparse.ArgumentParser, dict]],
) -> list[PluginConfig]:
    """Build list of plugin configs based on input args

    Args:
        plugin_config_input (list[str]): list of plugin config inputs, can be paths to JSON files or built-in config names
        system_interaction_level (SystemInteractionLevel): system interaction level, used to determine the type of actions that plugins can perform
        built_in_configs (dict[str, PluginConfig]): built-in plugin configs, mapping from config name to PluginConfig instance
        parsed_plugin_args (dict[str, argparse.Namespace]): parsed plugin arguments, mapping from plugin name to parsed args
        plugin_subparser_map (dict[str, tuple[argparse.ArgumentParser, dict]]): plugin subparser map, mapping from plugin name to tuple of parser and model type map

    Raises:
        argparse.ArgumentTypeError: if system interaction level is invalid
        argparse.ArgumentTypeError: if no plugin config found for a given input

    Returns:
        list[PluginConfig]: list of PluginConfig instances based on input args
    """
    try:
        system_interaction_level = getattr(SystemInteractionLevel, system_interaction_level)
    except Exception as e:
        raise argparse.ArgumentTypeError("Invalid input for system interaction level") from e

    base_config = PluginConfig(result_collators={str(TableSummary.__name__): {}})

    base_config.global_args["system_interaction_level"] = system_interaction_level

    # Copy each until we are done
    plugin_configs = [deepcopy(base_config)]

    if plugin_config_input:
        for config in plugin_config_input:
            if os.path.exists(config):
                plugin_configs.append(ModelArgHandler(PluginConfig).process_file_arg(config))
            elif config in built_in_configs:
                plugin_configs.append(deepcopy(built_in_configs[config]))
            else:
                raise argparse.ArgumentTypeError(f"No plugin config found for: {config}")

    if parsed_plugin_args:
        plugin_input_config = PluginConfig()

        for plugin, plugin_args in parsed_plugin_args.items():
            config = {}
            model_type_map = plugin_subparser_map[plugin][1]
            for arg, val in vars(plugin_args).items():
                if val is None:
                    continue
                if arg in model_type_map:
                    model = model_type_map[arg]
                    if model in config:
                        config[model][arg] = val
                    else:
                        config[model] = {arg: val}
                else:
                    config[arg] = val
            plugin_input_config.plugins[plugin] = config

        plugin_configs.append(plugin_input_config)

    return plugin_configs


def _arg_models(plugin_cls: type, section: str) -> list[type[BaseModel]]:
    """Return the pydantic models that accept one plugin config section.

    Args:
        plugin_cls: Plugin class named in the config.
        section: collection_args or analysis_args.

    Returns:
        Model classes for that section. Empty when the plugin has none.
    """
    if section == "analysis_args":
        model = getattr(plugin_cls, "ANALYZER_ARGS", None)
        return [model] if isinstance(model, type) else []
    collector_args = getattr(plugin_cls, "COLLECTOR_ARGS", None)
    if isinstance(collector_args, dict):
        return [model for model in collector_args.values() if isinstance(model, type)]
    if isinstance(collector_args, type):
        return [collector_args]
    return []


def _merged_section(plugin_args: dict, global_args: dict, section: str) -> object:
    """Merge one args section, with the plugin value overriding the global value.

    Args:
        plugin_args: Per-plugin config entry.
        global_args: Config-wide args applied to every plugin.
        section: collection_args or analysis_args.

    Returns:
        The merged mapping, or a string describing a value that is not an object.
    """
    merged: dict = {}
    for source_name, source in (("global_args", global_args), ("plugin", plugin_args)):
        if not isinstance(source, dict) or section not in source:
            continue
        value = source[section]
        if source_name == "plugin" and value is None:
            continue
        if not isinstance(value, dict):
            return f"{section} in {source_name} must be an object, got {type(value).__name__}"
        merged.update(value)
    return merged


def _validate_section(plugin_name: str, plugin_cls: type, payload: dict, section: str) -> list[str]:
    """Check one args object against the plugin models that declare its fields.

    Args:
        plugin_name: Plugin name from the config.
        plugin_cls: Registered plugin class.
        payload: Merged args for this section.
        section: collection_args or analysis_args.

    Returns:
        Human-readable problems. Empty when the values match the models.
    """
    problems: list[str] = []
    for model in _arg_models(plugin_cls, section):
        subset = {key: value for key, value in payload.items() if key in model.model_fields}
        if not subset:
            continue
        try:
            current = model().model_dump()
        except ValidationError:
            current = {}
        current.update(subset)
        try:
            model.model_validate(current)
        except ValidationError as exc:
            for item in exc.errors(include_url=False):
                field = ".".join(str(part) for part in item.get("loc", ())) or section
                if field not in subset and not any(field.startswith(f"{key}.") for key in subset):
                    continue
                problems.append(
                    f"Invalid {section} for {plugin_name}: {field}: {item['msg']} "
                    f"(got {item.get('input')!r})"
                )
    return problems


def validate_plugin_config_types(
    plugin_configs: list[PluginConfig], plugin_registry: PluginRegistry
) -> None:
    """Reject plugin config values whose types do not match the plugin arg models.

    Args:
        plugin_configs: Configs that will be merged and run.
        plugin_registry: Registry used to look up each plugin.

    Returns:
        None

    Raises:
        argparse.ArgumentTypeError: when a plugin is unknown or an arg has the wrong type.
    """
    merged = PluginExecutor.merge_configs(plugin_configs)
    problems: list[str] = []
    entries = list(merged.plugins.items())
    entries.extend(
        (post_action.plugin, post_action.plugin_args) for post_action in merged.post_action_plugins
    )
    for plugin_name, plugin_args in entries:
        try:
            plugin_cls = plugin_registry.plugins[plugin_name]
        except KeyError:
            problems.append(f"Unknown plugin in plugin config: {plugin_name}")
            continue
        if not isinstance(plugin_args, dict):
            problems.append(
                f"Plugin config for {plugin_name} must be an object, got {type(plugin_args).__name__}"
            )
            continue
        for section in ("collection_args", "analysis_args"):
            payload = _merged_section(plugin_args, merged.global_args, section)
            if isinstance(payload, str):
                problems.append(f"Invalid {section} for {plugin_name}: {payload}")
                continue
            problems.extend(_validate_section(plugin_name, plugin_cls, payload, section))
    if problems:
        raise argparse.ArgumentTypeError("\n".join(problems))


def build_config(
    config_reg: ConfigRegistry,
    plugin_reg: PluginRegistry,
    logger: logging.Logger,
    plugins: Optional[list[str]] = None,
    built_in_configs: Optional[list[str]] = None,
) -> PluginConfig:
    """build a plugin config

    Args:
        config_reg (ConfigRegistry): config registry instance
        plugin_reg (PluginRegistry): plugin registry instance
        logger (logging.Logger): logger instance
        plugins (Optional[list[str]], optional): list of plugin names to include. Defaults to None.
        built_in_configs (Optional[list[str]], optional): list of built in config names to include. Defaults to None.

    Returns:
        PluginConfig: plugin config obf
    """
    configs = []
    if plugins:
        logger.info("Building config for plugins: %s", plugins)
        config_builder = ConfigBuilder(plugin_registry=plugin_reg)
        configs.append(config_builder.gen_config(plugins))

    if built_in_configs:
        logger.info("Retrieving built in configs: %s", built_in_configs)
        for config in built_in_configs:
            if config not in config_reg.configs:
                logger.warning("No built in config found for name: %s", config)
            else:
                configs.append(config_reg.configs[config])

    config = PluginExecutor.merge_configs(configs)
    return config


def log_cli_text_block(logger: logging.Logger, lines: Sequence[str]) -> None:
    """Emit user-facing multi-line text through logging (respects handlers / --no-console-log)."""
    text = "\n".join(lines).rstrip("\n")
    if text:
        logger.info("%s", text)


def parse_describe(
    parsed_args: argparse.Namespace,
    plugin_reg: PluginRegistry,
    config_reg: ConfigRegistry,
    logger: logging.Logger,
):
    """parse 'describe' cmd line argument

    Args:
        parsed_args (argparse.Namespace): parsed cmd line arguments
        plugin_reg (PluginRegistry): plugin registry instance
        config_reg (ConfigRegistry): config registry instance
        logger (logging.Logger): logger instance
    """
    if not parsed_args.name:
        out: list[str] = []
        if parsed_args.type == "config":
            out.append("Available configs:")
            for name in sorted(config_reg.configs):
                out.append(f"  {name}")
        elif parsed_args.type == "plugin":
            out.append("Available plugins:")
            for name in plugin_reg.plugins:
                out.append(f"  {name}")
        out.append("")
        out.append(f"Usage: describe {parsed_args.type} <name>")
        log_cli_text_block(logger, out)
        sys.exit(0)

    if parsed_args.type == "config":
        if parsed_args.name not in config_reg.configs:
            logger.error("No config found for name: %s", parsed_args.name)
            sys.exit(1)
        config_model = config_reg.configs[parsed_args.name]
        out = [
            f"Config Name: {parsed_args.name}",
            f"Description: {getattr(config_model, 'desc', '')}",
            "Plugins:",
        ]
        for plugin in getattr(config_model, "plugins", []):
            out.append(f"\t{plugin}")
        log_cli_text_block(logger, out)

    elif parsed_args.type == "plugin":
        plugin_class = plugin_reg.plugins.get(parsed_args.name)
        if plugin_class is None:
            logger.error("No plugin found for name: %s", parsed_args.name)
            sys.exit(1)
        out = [
            f"Plugin Name: {parsed_args.name}",
            f"Description: {getattr(plugin_class, '__doc__', '')}",
        ]
        log_cli_text_block(logger, out)

    sys.exit(0)


def parse_gen_plugin_config(
    parsed_args: argparse.Namespace,
    plugin_reg: PluginRegistry,
    config_reg: ConfigRegistry,
    logger: logging.Logger,
    artifact_dir: Optional[str] = None,
):
    """parse 'gen_plugin_config' cmd line argument

    Args:
        parsed_args (argparse.Namespace): parsed cmd line arguments
        plugin_reg (PluginRegistry): plugin registry instance
        config_reg (ConfigRegistry): config registry instance
        logger (logging.Logger): logger instance
        artifact_dir (Optional[str]): if set, write the config under this directory (CLI run log dir)
    """
    try:
        config = build_config(
            config_reg,
            plugin_reg,
            logger,
            parsed_args.plugins,
            parsed_args.built_in_configs,
        )

        config.name = parsed_args.config_name.split(".")[0]
        config.desc = "Auto generated config"
        out_dir = artifact_dir if artifact_dir else parsed_args.output_path
        output_path = os.path.join(out_dir, parsed_args.config_name)
        with open(output_path, "w", encoding="utf-8") as out_file:
            out_file.write(config.model_dump_json(indent=2))

        logger.info("Config saved to: %s", output_path)
        sys.exit(0)
    except Exception:
        logger.exception("Exception when building config")
        sys.exit(1)


def log_system_info(log_path: Optional[str], system_info: SystemInfo, logger: logging.Logger):
    """dump system info object to json log

    Args:
        log_path (str): path to log folder
        system_info (SystemInfo): system object instance
    """
    if log_path:
        try:
            with open(
                os.path.join(log_path, "system_info.json"), "w", encoding="utf-8"
            ) as log_file:
                json.dump(
                    system_info.model_dump(mode="json", exclude_none=True),
                    log_file,
                    indent=2,
                )
        except Exception as exp:
            logger.error(exp)


def extract_analyzer_args_from_model(
    plugin_cls: type, data_model: BaseModel, logger: logging.Logger
) -> Optional[BaseModel]:
    """Extract analyzer args from a plugin and a data model.

    Args:
        plugin_cls (type): The plugin class from registry.
        data_model (BaseModel): System data model.
        logger (logging.Logger): logger.

    Returns:
        Optional[BaseModel]: Instance of analyzer args model or None if unavailable.
    """
    if not hasattr(plugin_cls, "ANALYZER_ARGS") or not plugin_cls.ANALYZER_ARGS:
        logger.warning(
            "Plugin: %s does not support reference config creation. No analyzer args defined.",
            getattr(plugin_cls, "__name__", str(plugin_cls)),
        )
        return None

    try:
        return plugin_cls.ANALYZER_ARGS.build_from_model(data_model)
    except NotImplementedError as e:
        logger.info("%s: %s", plugin_cls.__name__, str(e))
        return None


def generate_reference_config(
    results: list[PluginResult],
    plugin_reg: PluginRegistry,
    logger: logging.Logger,
    run_plugin_config: Optional[PluginConfig] = None,
) -> PluginConfig:
    """Generate reference config from plugin results.

    Args:
        results: List of plugin results from the run.
        plugin_reg: Registry containing all registered plugins.
        logger: Logger instance.
        run_plugin_config: Optional merged plugin config used for the run;

    Returns:
        PluginConfig: Reference config with plugins dict containing
        collection_args and analysis_args for each successful plugin.
    """
    plugin_config = PluginConfig()
    plugins = {}
    run_plugins = (run_plugin_config.plugins if run_plugin_config else {}) or {}

    for obj in results:
        if obj.result_data.collection_result.status != ExecutionStatus.OK:
            logger.warning(
                "Plugin: %s result status is %s, skipping",
                obj.source,
                obj.result_data.collection_result.status,
            )
            continue

        data_model = obj.result_data.system_data
        if data_model is None:
            logger.warning("Plugin: %s data model not found: %s, skipping", obj.source, data_model)
            continue

        plugin = plugin_reg.plugins.get(obj.source)

        if obj.source not in plugins:
            plugins[obj.source] = {}

        run_args = run_plugins.get(obj.source) or {}
        if run_args.get("collection_args"):
            plugins[obj.source]["collection_args"] = dict(run_args["collection_args"])

        a_args = extract_analyzer_args_from_model(plugin, data_model, logger)
        if a_args:
            plugins[obj.source]["analysis_args"] = a_args.model_dump(exclude_none=True)

    plugin_config.plugins = plugins

    return plugin_config


def process_args(
    raw_arg_input: list[str], plugin_names: list[str]
) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """Separate top level args from plugin args.

    Args:
        raw_arg_input: list of all arg input
        plugin_names: list of plugin names

    Returns:
        tuple of (top_level_args, plugin_arg_map, invalid_plugins)
    """
    top_level_args = raw_arg_input
    try:
        plugin_arg_index = raw_arg_input.index("run-plugins")
    except ValueError:
        plugin_arg_index = -1

    plugin_arg_map: dict[str, list[str]] = {}
    invalid_plugins: list[str] = []
    if plugin_arg_index != -1 and plugin_arg_index != len(raw_arg_input) - 1:
        top_level_args = raw_arg_input[: plugin_arg_index + 1]
        plugin_args = raw_arg_input[plugin_arg_index + 1 :]

        if plugin_args == ["-h"]:
            top_level_args += plugin_args
        else:
            cur_plugin = None
            for arg in plugin_args:
                # Only split on commas before a plugin context is set (e.g. "P1,P2").
                if not arg.startswith("-") and "," in arg and cur_plugin is None:
                    for potential_plugin in arg.split(","):
                        potential_plugin = potential_plugin.strip()
                        if potential_plugin in plugin_names:
                            plugin_arg_map[potential_plugin] = []
                            cur_plugin = potential_plugin
                        elif potential_plugin:
                            invalid_plugins.append(potential_plugin)
                elif arg in plugin_names:
                    plugin_arg_map[arg] = []
                    cur_plugin = arg
                elif cur_plugin:
                    plugin_arg_map[cur_plugin].append(arg)
                elif not arg.startswith("-"):
                    invalid_plugins.append(arg)
    return (top_level_args, plugin_arg_map, invalid_plugins)


def generate_reference_config_from_logs(
    path: str, plugin_reg: PluginRegistry, logger: logging.Logger
) -> PluginConfig:
    """Parse previous log files and generate plugin config with populated analyzer args

    Args:
        path (str): path to log files
        plugin_reg (PluginRegistry): plugin registry instance
        logger (logging.Logger): logger instance

    Returns:
        PluginConfig: instance of plugin config
    """
    found = find_datamodel_and_result(path, plugin_reg)
    plugin_config = PluginConfig()
    plugins = {}
    for dm, res in found:
        result_path = Path(res)
        res_payload = json.loads(result_path.read_text(encoding="utf-8"))
        task_res = TaskResult(**res_payload)
        plugin = plugin_reg.plugins.get(task_res.parent)
        if not plugin:
            logger.warning(
                "Plugin %s not found in the plugin registry, skipping.",
                task_res.parent,
            )
            continue

        data_model_cls = getattr(plugin, "DATA_MODEL", None)
        if not data_model_cls:
            continue
        dm_path = Path(dm)
        if str(dm_path).lower().endswith(".log"):
            import_model = getattr(data_model_cls, "import_model", None)
            if callable(import_model):
                data_model = import_model(str(dm_path))
            else:
                continue
        else:
            dm_payload = json.loads(dm_path.read_text(encoding="utf-8"))
            data_model = data_model_cls.model_validate(dm_payload)

        args = extract_analyzer_args_from_model(plugin, data_model, logger)
        if not args:
            continue

        plugins[task_res.parent] = {"analysis_args": args.model_dump(exclude_none=True)}

    plugin_config.plugins = plugins
    return plugin_config


def find_datamodel_and_result(
    base_path: str, plugin_reg: Optional[PluginRegistry] = None
) -> list[Tuple[str, str]]:
    """Get datamodel and result files

    Args:
        base_path (str): location of previous run logs
        plugin_reg (Optional[PluginRegistry]): if provided, also find datamodel files
            named <DATA_MODEL.__name__.lower()>.json or any *.log in the collector dir

    Returns:
        list[Tuple[str, str]]: tuple of (datamodel_path, result_path)
    """
    tuple_list: list[Tuple[str, str]] = []
    for root, _, files in os.walk(base_path):
        if "collector" not in os.path.basename(root).lower():
            continue
        result_path = os.path.join(root, "result.json")
        if "result.json" not in [f for f in files if f.lower() == "result.json"]:
            continue

        datamodel_path = None
        if plugin_reg:
            try:
                res_payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
                parent = res_payload.get("parent")
                if parent:
                    plugin = plugin_reg.plugins.get(parent)
                    data_model_cls = getattr(plugin, "DATA_MODEL", None) if plugin else None
                    if data_model_cls:
                        want_json = data_model_cls.__name__.lower() + ".json"
                        for fname in files:
                            low = fname.lower()
                            if low.endswith("datamodel.json") or low == want_json:
                                datamodel_path = os.path.join(root, fname)
                                break
                        if not datamodel_path:
                            for fname in files:
                                if fname.lower().endswith(".log"):
                                    datamodel_path = os.path.join(root, fname)
                                    break
            except (json.JSONDecodeError, OSError):
                pass

        if not datamodel_path:
            for fname in files:
                if fname.lower().endswith("datamodel.json"):
                    datamodel_path = os.path.join(root, fname)
                    break

        if datamodel_path and result_path:
            tuple_list.append((datamodel_path, result_path))

    return tuple_list


def dump_results_to_csv(
    results: list[PluginResult],
    nodename: str,
    log_path: str,
    timestamp: str,
    logger: logging.Logger,
):
    """dump node-scraper summary results to csv file

    Args:
        results (list[PluginResult]): list of PluginResults
        nodename (str): node where results come from
        log_path (str): path to results
        timestamp (str): time when results were taken
        logger (logging.Logger): instance of logger
    """
    fieldnames = ["nodename", "plugin", "status", "timestamp", "message"]
    filename = log_path + "/nodescraper.csv"
    all_rows = []
    for res in results:
        row = {
            "nodename": nodename,
            "plugin": res.source,
            "status": res.status.name,
            "timestamp": timestamp,
            "message": res.message,
        }
        all_rows.append(row)

    dump_to_csv(all_rows, filename, fieldnames, logger)


def dump_to_csv(all_rows: list, filename: str, fieldnames: list[str], logger: logging.Logger):
    """dump data to csv

    Args:
        all_rows (list): rows to be written
        filename (str): name of file to write to
        fieldnames (list[str]): header for csv file
        logger (logging.Logger): isntance of logger
    """
    DEFAULT_ERR_MSG_PREFIX = "Could not dump data to csv file"
    try:
        with open(filename, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in all_rows:
                writer.writerow(row)
        logger.info("Data written to csv file: %s", filename)
    except FileNotFoundError as fnf_exp:
        logger.error("%s, File not found: %s", DEFAULT_ERR_MSG_PREFIX, fnf_exp)
    except ValueError as val_exp:
        logger.error("%s, Value error: %s", DEFAULT_ERR_MSG_PREFIX, val_exp)
    except Exception as exp:
        logger.error("%s, Exception: %s", DEFAULT_ERR_MSG_PREFIX, exp)


def generate_summary(
    search_path: str,
    output_path: Optional[str],
    logger: logging.Logger,
    artifact_dir: Optional[str] = None,
):
    """Concatenate csv files into 1 summary csv file

    Args:
        search_path (str): Path for previous runs
        output_path (Optional[str]): Directory for new summary.csv (ignored when artifact_dir is set)
        logger (logging.Logger): instance of logger
        artifact_dir (Optional[str]): if set, write summary.csv under this directory (CLI run log dir)
    """

    fieldnames = ["nodename", "plugin", "status", "timestamp", "message"]
    all_rows = []

    pattern = os.path.join(search_path, "**", "nodescraper.csv")
    matched_files = glob.glob(pattern, recursive=True)

    if not matched_files:
        logger.error(f"No nodescraper.csv files found under {search_path}")
        return

    for filepath in matched_files:
        logger.info(f"Reading: {filepath}")
        with open(filepath, newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                all_rows.append(row)

    if not all_rows:
        logger.error("No data rows found in matched CSV files.")
        return

    base_dir = artifact_dir if artifact_dir else (output_path or os.getcwd())
    out_file = os.path.join(base_dir, "summary.csv")
    dump_to_csv(all_rows, out_file, fieldnames, logger)

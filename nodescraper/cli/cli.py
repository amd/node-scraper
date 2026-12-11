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
import datetime
import functools
import json
import logging
import os
import sys
import uuid
from collections.abc import Callable, Collection, Sequence
from typing import Optional

import nodescraper
from nodescraper.cli.compare_runs import run_compare_runs
from nodescraper.cli.constants import (
    DEFAULT_CONFIG,
    KEYBOARD_INTERRUPT_EXIT_CODE,
    META_VAR_MAP,
)
from nodescraper.cli.dynamicparserbuilder import DynamicParserBuilder
from nodescraper.cli.helper import (
    build_run_dir_name,
    dump_results_to_csv,
    generate_reference_config,
    generate_reference_config_from_logs,
    generate_summary,
    get_log_name_slug,
    get_plugin_configs,
    get_system_info,
    log_system_info,
    parse_describe,
    parse_gen_plugin_config,
    process_args,
    validate_plugin_config_types,
    warn_if_sys_location_used,
)
from nodescraper.cli.host_cli_embed import (
    apply_host_cli_args_to_parsed_args,
    merge_plugin_connection_config_from_host_ns,
)
from nodescraper.cli.inputargtypes import ModelArgHandler, json_arg, log_path_arg
from nodescraper.cli.invocation import run_plugin_queue_with_invocation
from nodescraper.configregistry import ConfigRegistry
from nodescraper.connection.redfish import (
    RedfishConnection,
    get_oem_diagnostic_allowable_values,
)
from nodescraper.connection.redfish.redfish_params import RedfishConnectionParams
from nodescraper.constants import DEFAULT_LOGGER
from nodescraper.enums import ExecutionStatus, SystemInteractionLevel, SystemLocation
from nodescraper.models import SystemInfo
from nodescraper.models.pluginresult import PluginResult
from nodescraper.pluginexecutor import PluginExecutor
from nodescraper.pluginrecipe.discovery import PluginDiscovery
from nodescraper.pluginregistry import PluginRegistry, set_default_registry


def _parse_plugin_configs_csv(value: str) -> list[str]:
    """Split a comma-separated ``--plugin-configs`` value into names/paths."""
    return [p.strip() for p in value.split(",") if p.strip()]


def _default_config_registry(lazy: bool = False) -> ConfigRegistry:
    """Build the config registry from bundled JSON and plugin-config entry points.

    Args:
        lazy (bool): Evaluate entry-point configs (recipes) only when requested by name, so that
            recipes which inspect every plugin do not defeat lazy plugin loading.

    Returns:
        ConfigRegistry: Registry containing bundled and entry-point plugin configs.
    """
    return ConfigRegistry(lazy_entry_point_configs=lazy)


def _add_cli_root_globals(
    parser: argparse.ArgumentParser,
    config_reg: ConfigRegistry,
) -> None:
    """Register top-level flags before ``subcmd`` subparsers (shared with :func:`build_global_argument_parser`)."""
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {nodescraper.__version__}",
    )

    parser.add_argument(
        "--sys-name",
        default=None,
        help="System name, used for logging and as a human reference",
        metavar=META_VAR_MAP[str],
    )

    parser.add_argument(
        "--sys-location",
        type=str.upper,
        choices=[e.name for e in SystemLocation],
        default=None,
        help=(
            "DEPRECATED: Location of target system. Local vs remote in-band execution is now "
            "chosen by --connection-config (an InBandConnectionManager entry means SSH)"
        ),
    )

    parser.add_argument(
        "--sys-interaction-level",
        type=str.upper,
        choices=[e.name for e in SystemInteractionLevel],
        default="INTERACTIVE",
        help="Specify system interaction level, used to determine the type of actions that plugins can perform",
    )

    parser.add_argument(
        "--sys-sku",
        type=str.upper,
        required=False,
        help="Manually specify SKU of system",
        metavar=META_VAR_MAP[str],
    )

    parser.add_argument(
        "--sys-platform",
        type=str,
        required=False,
        help="Specify system platform",
        metavar=META_VAR_MAP[str],
    )

    parser.add_argument(
        "--plugin-configs",
        type=_parse_plugin_configs_csv,
        default=None,
        help=(
            "Comma-separated built-in names and/or plugin config JSON paths "
            f"(e.g. --plugin-configs=NodeStatus,/path/c.json). Built-ins: {', '.join(config_reg.configs.keys())}"
        ),
        metavar="LIST",
    )

    parser.add_argument(
        "--system-config",
        type=ModelArgHandler(SystemInfo).process_file_arg,
        required=False,
        help="Path to system config json",
        metavar=META_VAR_MAP[str],
    )

    parser.add_argument(
        "--connection-config",
        type=json_arg,
        required=False,
        help="Path to connection config json",
        metavar=META_VAR_MAP[str],
    )

    parser.add_argument(
        "--log-path",
        default=".",
        type=log_path_arg,
        help="Specifies local path for node scraper logs, use 'None' to disable logging",
        metavar=META_VAR_MAP[str],
    )

    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=logging._nameToLevel,
        help="Change python log level",
    )

    parser.add_argument(
        "--no-console-log",
        action="store_true",
        help="Write logs only to nodescraper.log under the run directory; do not print to stdout. "
        "If no run log directory would be created (e.g. --log-path None), uses ./scraper_logs_[<sys-name>_]<timestamp>/ "
        "like the default layout.",
    )

    parser.add_argument(
        "--gen-reference-config",
        dest="reference_config",
        action="store_true",
        help="Generate reference config from system. Writes to ./reference_config.json.",
    )

    parser.add_argument(
        "--skip-sudo",
        dest="skip_sudo",
        action="store_true",
        help="Skip plugins that require sudo permissions",
    )

    parser.add_argument(
        "--lazy-load",
        dest="lazy_load",
        action="store_true",
        help="Import plugin modules only when they are needed instead of at startup",
    )


def build_global_argument_parser(*, add_help: bool = True) -> argparse.ArgumentParser:
    """Globals only (no subcommands), for host CLIs."""
    config_reg = _default_config_registry(lazy=True)
    parser = argparse.ArgumentParser(
        description="node scraper CLI (global options only)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        add_help=add_help,
    )
    _add_cli_root_globals(parser, config_reg)
    return parser


def build_parser(
    plugin_reg: PluginRegistry,
    config_reg: ConfigRegistry,
    only_plugins: Optional[Collection[str]] = None,
) -> tuple[argparse.ArgumentParser, dict[str, tuple[argparse.ArgumentParser, dict]]]:
    """Build an argument parser

    Args:
        plugin_reg (PluginRegistry): registry of plugins
        config_reg (ConfigRegistry): registry of configs
        only_plugins (Optional[Collection[str]]): if given, per-plugin ``run-plugins`` subparsers are
            built (which requires importing the plugin class) only for these names. ``None`` builds
            a subparser for every registered plugin.

    Returns:
        tuple[argparse.ArgumentParser, dict[str, tuple[argparse.ArgumentParser, dict]]]: tuple containing main
        parser and subparsers for each plugin module
    """
    parser = argparse.ArgumentParser(
        description="node scraper CLI",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    _add_cli_root_globals(parser, config_reg)

    subparsers = parser.add_subparsers(dest="subcmd", help="Subcommands")
    subparsers.default = "run-plugins"

    summary_parser = subparsers.add_parser(
        "summary",
        help="Generates summary csv file",
    )

    summary_parser.add_argument(
        "--search-path",
        dest="search_path",
        type=log_path_arg,
        help="Path to node-scraper previously generated results.",
    )

    summary_parser.add_argument(
        "--output-path",
        dest="output_path",
        type=log_path_arg,
        help="Specifies path for summary.csv.",
    )

    run_plugin_parser = subparsers.add_parser(
        "run-plugins",
        help="Run a series of plugins",
    )

    describe_parser = subparsers.add_parser(
        "describe",
        help="Display details on a built-in config or plugin",
    )

    describe_parser.add_argument(
        "type",
        choices=["config", "plugin"],
        help="Type of object to describe (config or plugin)",
    )

    describe_parser.add_argument(
        "name",
        nargs="?",
        help="Name of the config or plugin to describe",
    )

    config_builder_parser = subparsers.add_parser(
        "gen-plugin-config",
        help="Generate a config for a plugin or list of plugins",
    )

    config_builder_parser.add_argument(
        "--gen-reference-config-from-logs",
        dest="reference_config_from_logs",
        type=log_path_arg,
        help="Generate reference config from previous run logfiles. Writes to --output-path/reference_config.json if provided, otherwise ./reference_config.json.",
    )

    compare_runs_parser = subparsers.add_parser(
        "compare-runs",
        help="Compare datamodels from two run log directories",
    )
    compare_runs_parser.add_argument(
        "path1",
        type=str,
        help="Path to first run log directory",
    )
    compare_runs_parser.add_argument(
        "path2",
        type=str,
        help="Path to second run log directory",
    )
    compare_runs_parser.add_argument(
        "--skip-plugins",
        nargs="*",
        choices=list(plugin_reg.plugins.keys()),
        metavar="PLUGIN",
        help="Plugin names to exclude from comparison",
    )
    compare_runs_parser.add_argument(
        "--include-plugins",
        nargs="*",
        choices=list(plugin_reg.plugins.keys()),
        metavar="PLUGIN",
        help="If set, only compare data for these plugins (default: compare all found)",
    )
    compare_runs_parser.add_argument(
        "--dont-truncate",
        action="store_true",
        dest="dont_truncate",
        help="Do not truncate the Message column; show full error text and all errors (not just first 3)",
    )

    show_redfish_allowable_parser = subparsers.add_parser(
        "show-redfish-oem-allowable",
        help="Fetch OEM diagnostic allowable types from Redfish LogService (for oem_diagnostic_types_allowable)",
    )
    show_redfish_allowable_parser.add_argument(
        "--log-service-path",
        required=True,
        help="Redfish path to LogService (e.g. redfish/v1/Systems/1/LogServices/DiagLogs)",
    )

    config_builder_parser.add_argument(
        "--plugins",
        nargs="*",
        choices=list(plugin_reg.plugins.keys()),
        help="Plugins to generate config for",
    )

    config_builder_parser.add_argument(
        "--built-in-configs",
        nargs="*",
        choices=list(config_reg.configs.keys()),
        help="Built in config names",
    )

    config_builder_parser.add_argument(
        "--output-path",
        default=os.getcwd(),
        help="Directory to store config",
    )

    config_builder_parser.add_argument(
        "--config-name",
        default="plugin_config.json",
        help="Name of config file",
    )

    plugin_subparsers = run_plugin_parser.add_subparsers(
        dest="plugin_name", help="Available plugins"
    )

    plugin_subparser_map = {}
    if only_plugins is None:
        plugin_items = list(plugin_reg.plugins.items())
    else:
        plugin_items = [
            (name, plugin_class)
            for name, plugin_class in ((n, plugin_reg.plugins.get(n)) for n in only_plugins)
            if plugin_class is not None
        ]
    for plugin_name, plugin_class in plugin_items:
        plugin_subparser = plugin_subparsers.add_parser(
            plugin_name,
            help=f"Run {plugin_name} plugin",
        )
        try:
            parser_builder = DynamicParserBuilder(plugin_subparser, plugin_class)
            model_type_map = parser_builder.build_plugin_parser()
        except Exception as e:
            logging.getLogger(DEFAULT_LOGGER).error(
                "Exception building arg parsers for %s: %s",
                plugin_name,
                e,
                exc_info=True,
            )
            continue
        plugin_subparser_map[plugin_name] = (plugin_subparser, model_type_map)

    return parser, plugin_subparser_map


def _top_level_subcommand_names(root: argparse.ArgumentParser) -> tuple[str, ...]:
    """Return ``dest=subcmd`` subparser names from the root CLI parser.

    Args:
        root: Parser returned by :func:`build_parser`.

    Returns:
        Tuple of top-level subcommand strings.
    """
    for action in root._actions:
        if isinstance(action, argparse._SubParsersAction) and action.dest == "subcmd":
            return tuple(action.choices.keys())
    raise RuntimeError("nodescraper CLI root parser has no subcmd subparsers")


@functools.lru_cache(maxsize=1)
def get_cli_top_level_subcommands() -> tuple[str, ...]:
    """Return top-level subcommand names from a parser built like :func:`main` (cached).

    Returns:
        Tuple of ``subcmd`` subparser names; call ``cache_clear()`` if registries change in-process.
    """
    plugin_reg = PluginRegistry(lazy_load=True)
    config_reg = _default_config_registry(lazy=True)
    parser, _plugin_subparser_map = build_parser(plugin_reg, config_reg, only_plugins=())
    return _top_level_subcommand_names(parser)


def setup_logger(
    log_level: str = "INFO",
    log_path: Optional[str] = None,
    *,
    console: bool = True,
) -> logging.Logger:
    """set up root logger when using the CLI

    Args:
        log_level (str): log level to use
        log_path (Optional[str]): optional path to filesystem log location
        console (bool): if False, omit the stdout StreamHandler (file-only when log_path is set)

    Returns:
        logging.Logger: logger intstance
    """
    log_level_no = getattr(logging, log_level, logging.INFO)

    handlers: list[logging.Handler] = []
    if console:
        handlers.append(logging.StreamHandler(stream=sys.stdout))

    if log_path:
        log_file_name = os.path.join(log_path, "nodescraper.log")
        handlers.append(
            logging.FileHandler(filename=log_file_name, mode="wt", encoding="utf-8"),
        )

    if not handlers:
        handlers.append(logging.NullHandler())

    logging.basicConfig(
        force=True,
        level=log_level_no,
        format="%(asctime)25s %(levelname)10s %(name)25s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S %Z",
        handlers=handlers,
        encoding="utf-8",
    )
    logging.root.setLevel(log_level_no)
    # Paramiko logs full tracebacks at ERROR; nodescraper surfaces SSH failures itself.
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)

    logger = logging.getLogger(DEFAULT_LOGGER)

    return logger


def _handle_keyboard_interrupt(logger: Optional[logging.Logger] = None) -> None:
    if logger is not None:
        logger.info("Received Ctrl+C. Shutting down...")
    else:
        sys.stderr.write("Interrupted.\n")
    sys.exit(KEYBOARD_INTERRUPT_EXIT_CODE)


def _lazy_load_flag_present(arg_input: Sequence[str]) -> bool:
    """True if ``--lazy-load`` appears among the top-level args (before ``run-plugins``).

    The registry must exist before the real parser is built, so this checks for the flag
    on its own.
    """
    top_level = list(arg_input)
    if "run-plugins" in top_level:
        top_level = top_level[: top_level.index("run-plugins")]
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--lazy-load", dest="lazy_load", action="store_true")
    known, _ = pre_parser.parse_known_args(top_level)
    return bool(known.lazy_load)


def _plugins_needing_parsers(
    plugin_reg: PluginRegistry, arg_input: Sequence[str]
) -> Optional[list[str]]:
    """Plugin names whose ``run-plugins`` subparser must be built in lazy mode.

    Returns ``None`` (build everything) when help was requested so help output stays complete.
    """
    if any(arg in ("-h", "--help") for arg in arg_input):
        return None
    _, plugin_arg_map, _ = process_args(list(arg_input), list(plugin_reg.plugins.keys()))
    return list(plugin_arg_map)


def main(
    arg_input: Optional[list[str]] = None,
    *,
    host_cli_args: Optional[argparse.Namespace] = None,
    plugin_run_result_hooks: Optional[Sequence[Callable[[PluginResult], None]]] = None,
):
    """Main entry point for the CLI

    Args:
        arg_input (Optional[list[str]], optional): list of args to parse. Defaults to None.
        host_cli_args: Optional namespace from an embedding host (e.g. detect-errors) for code that
            calls get_plugin_run_invocation during the plugin queue.
        plugin_run_result_hooks: Optional callbacks invoked with each plugin's :class:`PluginResult`
            after ``run()`` completes. Used by embedded hosts.
    """
    logger: Optional[logging.Logger] = None
    try:
        if arg_input is None:
            arg_input = sys.argv[1:]

        # The one registry for this invocation: shared with recipes/discovery and the executor.
        plugin_reg = PluginRegistry(lazy_load=_lazy_load_flag_present(arg_input))
        set_default_registry(plugin_reg)
        PluginDiscovery.clear_cache()
        lazy = bool(getattr(plugin_reg, "lazy", False))
        config_reg = _default_config_registry(lazy=lazy)
        only_plugins = _plugins_needing_parsers(plugin_reg, arg_input) if lazy else None
        parser, plugin_subparser_map = build_parser(plugin_reg, config_reg, only_plugins)

        try:
            top_level_args, plugin_arg_map, invalid_plugins = process_args(
                arg_input, list(plugin_subparser_map.keys())
            )

            parsed_args = parser.parse_args(top_level_args)
            apply_host_cli_args_to_parsed_args(parsed_args, host_cli_args)
            merge_plugin_connection_config_from_host_ns(parsed_args, host_cli_args)
            system_info = get_system_info(parsed_args)
            sname = get_log_name_slug(system_info)
            timestamp = datetime.datetime.now().strftime("%Y_%m_%d-%I_%M_%S_%p")

            if parsed_args.log_path:
                log_path = os.path.join(
                    parsed_args.log_path,
                    build_run_dir_name(sname, timestamp),
                )
                os.makedirs(log_path)
            else:
                log_path = None

            if parsed_args.no_console_log and not log_path:
                base_dir = parsed_args.log_path if parsed_args.log_path else "."
                log_path = os.path.join(base_dir, build_run_dir_name(sname, timestamp))
                os.makedirs(log_path, exist_ok=True)

            logger = setup_logger(
                parsed_args.log_level,
                log_path,
                console=not parsed_args.no_console_log,
            )
            warn_if_sys_location_used(parsed_args, system_info, logger)
            if log_path:
                logger.info("Log path: %s", log_path)

            # Log warning if invalid plugin names were provided
            if invalid_plugins:
                logger.warning(
                    "Invalid plugin name(s) ignored: %s. Use 'describe plugin' to list available plugins.",
                    ", ".join(invalid_plugins),
                )

            if parsed_args.subcmd == "summary":
                generate_summary(
                    parsed_args.search_path,
                    parsed_args.output_path,
                    logger,
                    artifact_dir=log_path,
                )
                sys.exit(0)

            if parsed_args.subcmd == "describe":
                parse_describe(parsed_args, plugin_reg, config_reg, logger)

            if parsed_args.subcmd == "compare-runs":
                run_compare_runs(
                    parsed_args.path1,
                    parsed_args.path2,
                    plugin_reg,
                    logger,
                    skip_plugins=getattr(parsed_args, "skip_plugins", None) or [],
                    include_plugins=getattr(parsed_args, "include_plugins", None),
                    truncate_message=not getattr(parsed_args, "dont_truncate", False),
                    artifact_dir=log_path,
                )
                sys.exit(0)

            if parsed_args.subcmd == "show-redfish-oem-allowable":
                if not parsed_args.connection_config:
                    parser.error("show-redfish-oem-allowable requires --connection-config")
                raw = parsed_args.connection_config.get("RedfishConnectionManager")
                if not raw:
                    logger.error("Connection config must contain RedfishConnectionManager")
                    sys.exit(1)
                params = RedfishConnectionParams.model_validate(raw)
                password = params.password.get_secret_value() if params.password else None
                base_url = f"{'https' if params.use_https else 'http'}://{params.host}" + (
                    f":{params.port}" if params.port else ""
                )
                conn = RedfishConnection(
                    base_url=base_url,
                    username=params.username,
                    password=password,
                    timeout=params.timeout_seconds,
                    use_session_auth=params.use_session_auth,
                    verify_ssl=params.verify_ssl,
                    api_root=params.api_root,
                )
                try:
                    conn._ensure_session()
                    allowable = get_oem_diagnostic_allowable_values(
                        conn, parsed_args.log_service_path
                    )
                    if allowable is None:
                        logger.warning(
                            "Could not read OEMDiagnosticDataType@Redfish.AllowableValues from LogService"
                        )
                        sys.exit(1)
                    logger.info("%s", json.dumps(allowable, indent=2))
                finally:
                    conn.close()
                sys.exit(0)

            if parsed_args.subcmd == "gen-plugin-config":
                if parsed_args.reference_config_from_logs:
                    ref_config = generate_reference_config_from_logs(
                        parsed_args.reference_config_from_logs, plugin_reg, logger
                    )
                    out_dir = log_path if log_path else parsed_args.output_path
                    path = os.path.join(out_dir, "reference_config.json")
                    try:
                        with open(path, "w") as f:
                            json.dump(
                                ref_config.model_dump(mode="json", exclude_none=True),
                                f,
                                indent=2,
                            )
                            logger.info("Reference config written to: %s", path)
                    except Exception as exp:
                        logger.error(exp)
                    sys.exit(0)

                parse_gen_plugin_config(
                    parsed_args, plugin_reg, config_reg, logger, artifact_dir=log_path
                )

            parsed_plugin_args = {}
            for plugin, plugin_args in plugin_arg_map.items():
                try:
                    parsed_plugin_args[plugin] = plugin_subparser_map[plugin][0].parse_args(
                        plugin_args
                    )
                except Exception as e:
                    logger.error("%s exception parsing args for plugin: %s", str(e), plugin)

            if not parsed_plugin_args and not parsed_args.plugin_configs:
                logger.info(
                    "No plugins config args specified, running default config: %s",
                    DEFAULT_CONFIG,
                )
                plugin_configs = [DEFAULT_CONFIG]
            else:
                plugin_configs = parsed_args.plugin_configs or []

            plugin_config_inst_list = get_plugin_configs(
                plugin_config_input=plugin_configs,
                system_interaction_level=parsed_args.sys_interaction_level,
                built_in_configs=config_reg.configs,
                parsed_plugin_args=parsed_plugin_args,
                plugin_subparser_map=plugin_subparser_map,
            )

            if parsed_args.skip_sudo:
                # Add skip_sudo to the collection_args of the last plugin config instance
                plugin_config_inst_list[-1].global_args.setdefault("collection_args", {})[
                    "skip_sudo"
                ] = True

            validate_plugin_config_types(plugin_config_inst_list, plugin_reg)

        except Exception as e:
            parser.error(str(e))

        results = run_plugin_queue_with_invocation(
            plugin_reg=plugin_reg,
            parsed_args=parsed_args,
            plugin_config_inst_list=plugin_config_inst_list,
            system_info=system_info,
            log_path=log_path,
            logger=logger,
            timestamp=timestamp,
            sname=sname,
            host_cli_args=host_cli_args,
            session_id=str(uuid.uuid4()),
            plugin_run_result_hooks=plugin_run_result_hooks,
        )

        log_system_info(log_path, system_info, logger)

        dump_results_to_csv(results, sname, log_path, timestamp, logger)

        if parsed_args.reference_config:
            if any(result.status > ExecutionStatus.WARNING for result in results):
                logger.warning("Skipping reference config write because one or more plugins failed")
            else:
                merged_plugin_config = PluginExecutor.merge_configs(plugin_config_inst_list)
                ref_config = generate_reference_config(
                    results, plugin_reg, logger, run_plugin_config=merged_plugin_config
                )
                if log_path:
                    path = os.path.join(log_path, "reference_config.json")
                else:
                    path = os.path.join(os.getcwd(), "reference_config.json")
                try:
                    with open(path, "w") as f:
                        json.dump(
                            ref_config.model_dump(mode="json", exclude_none=True),
                            f,
                            indent=2,
                        )
                        logger.info("Reference config written to: %s", path)
                except Exception as exp:
                    logger.error(exp)

        if any(result.status > ExecutionStatus.WARNING for result in results):
            sys.exit(1)
        else:
            sys.exit(0)
    except KeyboardInterrupt:
        _handle_keyboard_interrupt(logger)


if __name__ == "__main__":
    main()

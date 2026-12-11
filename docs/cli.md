<!--
Copyright (c) 2026 Advanced Micro Devices, Inc.
-->

# CLI usage

AMD Node Scraper collects and analyzes system data through **plugins**. Each plugin targets a specific area — BIOS, dmesg logs, GPU info, memory, and more.

Global options (like `--connection-config` or `--log-path`) come before the subcommand. Plugin names and plugin-specific flags come after `run-plugins`. For connection setup, see [Connection examples](connection_examples.md). For plugin config file options, see [Plugin configs](plugins.md).

## Quick start

The `NodeStatus` built-in config is a good starting point. It runs a set of common plugins (BIOS, kernel, OS, dmesg, memory, storage, and more) to check the overall health and configuration of a system:

```sh
node-scraper --plugin-configs=NodeStatus
```

AMD Node Scraper logs each plugin as it runs. Here is an abbreviated example of the output:

```text
2026-12-03 10:33:19 EST       INFO         nodescraper | Log path: ./scraper_logs_2026_12_03-10_33_19_AM
2026-12-03 10:33:19 EST       INFO         nodescraper | In-band default: local host
2026-12-03 10:33:19 EST       INFO         nodescraper | --------------------------------------------------
2026-12-03 10:33:19 EST       INFO         nodescraper | Running plugin BiosPlugin
2026-12-03 10:33:19 EST       INFO         nodescraper | Running data collector: BiosCollector
2026-12-03 10:33:19 EST       INFO         nodescraper | (BiosPlugin) BIOS: 1.0.0a
2026-12-03 10:33:19 EST       INFO         nodescraper | --------------------------------------------------
2026-12-03 10:33:19 EST       INFO         nodescraper | Running plugin OsPlugin
2026-12-03 10:33:19 EST       INFO         nodescraper | Running data collector: OsCollector
2026-12-03 10:33:19 EST       INFO         nodescraper | (OsPlugin) OS: Ubuntu 22.04.3 LTS
...
2026-12-03 10:33:21 EST       INFO         nodescraper | Data written to csv file: ./scraper_logs_2026_12_03-10_33_19_AM/nodescraper.csv
```

When the run finishes, results are saved under a timestamped directory. You can review the summary CSV to see which plugins passed or encountered issues:

```text
scraper_logs_2026_12_03-10_33_19_AM/
├── nodescraper.csv          # Summary: plugin name, status (OK/ERROR), message
├── nodescraper.log          # Full log output
├── plugin_config.json       # Resolved config used for this run
├── system_info.json         # Detected system metadata
├── bios_plugin/             # BiosPlugin results
├── os_plugin/               # OsPlugin results
├── dmesg_plugin/            # DmesgPlugin results
├── kernel_plugin/           # KernelPlugin results
└── ...                      # One directory per plugin
```

The `nodescraper.csv` contains a one-line summary per plugin:

```text
nodename,plugin,status,timestamp,message
,BiosPlugin,OK,2026_12_03-10_33_19_AM,Plugin tasks completed successfully
,OsPlugin,OK,2026_12_03-10_33_19_AM,Plugin tasks completed successfully
,DmesgPlugin,OK,2026_12_03-10_33_19_AM,Plugin tasks completed successfully
,KernelPlugin,OK,2026_12_03-10_33_19_AM,Plugin tasks completed successfully
,MemoryPlugin,OK,2026_12_03-10_33_19_AM,Plugin tasks completed successfully
...
```

To see which plugins are included in `NodeStatus`, use `describe`:

```sh
node-scraper describe config NodeStatus
```

## Top-level options

Run `node-scraper -h` to see all global options:

<!-- node-scraper -h start -->
```text
usage: cli.py [-h] [--version] [--sys-name STRING]
              [--sys-location {LOCAL,REMOTE}]
              [--sys-interaction-level {PASSIVE,INTERACTIVE,DISRUPTIVE}]
              [--sys-sku STRING] [--sys-platform STRING]
              [--plugin-configs LIST] [--system-config STRING]
              [--connection-config STRING] [--log-path STRING]
              [--log-level {CRITICAL,FATAL,ERROR,WARN,WARNING,INFO,DEBUG,NOTSET}]
              [--no-console-log] [--gen-reference-config] [--skip-sudo]
              [--lazy-load]
              {summary,run-plugins,describe,gen-plugin-config,compare-runs,show-redfish-oem-allowable}
              ...

node scraper CLI

positional arguments:
  {summary,run-plugins,describe,gen-plugin-config,compare-runs,show-redfish-oem-allowable}
                        Subcommands
    summary             Generates summary csv file
    run-plugins         Run a series of plugins
    describe            Display details on a built-in config or plugin
    gen-plugin-config   Generate a config for a plugin or list of plugins
    compare-runs        Compare datamodels from two run log directories
    show-redfish-oem-allowable
                        Fetch OEM diagnostic allowable types from Redfish
                        LogService (for oem_diagnostic_types_allowable)

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
  --sys-name STRING     System name, used for logging and as a human reference
                        (default: None)
  --sys-location {LOCAL,REMOTE}
                        DEPRECATED: Location of target system. Local vs remote
                        in-band execution is now chosen by --connection-config
                        (an InBandConnectionManager entry means SSH) (default:
                        None)
  --sys-interaction-level {PASSIVE,INTERACTIVE,DISRUPTIVE}
                        Specify system interaction level, used to determine
                        the type of actions that plugins can perform (default:
                        INTERACTIVE)
  --sys-sku STRING      Manually specify SKU of system (default: None)
  --sys-platform STRING
                        Specify system platform (default: None)
  --plugin-configs LIST
                        Comma-separated built-in names and/or plugin config
                        JSON paths (e.g. --plugin-
                        configs=NodeStatus,/path/c.json). Built-ins:
                        AllIbPlugins, NodeStatus (default: None)
  --system-config STRING
                        Path to system config json (default: None)
  --connection-config STRING
                        Path to connection config json (default: None)
  --log-path STRING     Specifies local path for node scraper logs, use 'None'
                        to disable logging (default: .)
  --log-level {CRITICAL,FATAL,ERROR,WARN,WARNING,INFO,DEBUG,NOTSET}
                        Change python log level (default: INFO)
  --no-console-log      Write logs only to nodescraper.log under the run
                        directory; do not print to stdout. If no run log
                        directory would be created (e.g. --log-path None),
                        uses ./scraper_logs_[<sys-name>_]<timestamp>/ like the
                        default layout. (default: False)
  --gen-reference-config
                        Generate reference config from system. Writes to
                        ./reference_config.json. (default: False)
  --skip-sudo           Skip plugins that require sudo permissions (default:
                        False)
  --lazy-load           Import plugin modules only when they are needed
                        instead of at startup (default: False)
```
<!-- node-scraper -h end -->

Commonly used options:

| Option | What it does |
|---|---|
| `--plugin-configs` | Load a built-in config (e.g. `NodeStatus`) or a JSON config file |
| `--connection-config` | Point to a JSON file for remote SSH or BMC Redfish access |
| `--sys-name` | Label the run (appears in the log directory name) |
| `--log-path` | Choose where log directories are created (default: current directory) |
| `--skip-sudo` | Skip any plugin that needs root privileges |
| `--lazy-load` | Speed up startup by only importing plugins you actually use |

## Local and remote execution

AMD Node Scraper can run **locally** on the target system or **remotely** from your workstation over SSH.

### Running locally

No extra configuration needed — run plugins directly on the target host:

```sh
node-scraper run-plugins DmesgPlugin OsPlugin
```

### Running remotely over SSH

Create a connection config JSON file that tells AMD Node Scraper how to reach the remote host:

```json
{
  "InBandConnectionManager": {
    "hostname": "remote-host.example.com",
    "port": 22,
    "username": "myuser",
    "key_filename": "/path/to/private/key"
  }
}
```

Then pass it with `--connection-config`:

```sh
node-scraper --sys-name remote-host.example.com \
    --connection-config connection_inband.json \
    run-plugins DmesgPlugin OsPlugin
```

AMD Node Scraper does **not** need to be installed on the remote host. Use `key_filename` or `password` for authentication. `--skip-sudo` skips plugins that require root on the remote system.

For BMC Redfish, BMC SSH, and multi-target connection setups, see [Connection examples](connection_examples.md).

### Run output

Each run creates a timestamped directory (e.g. `scraper_logs_2026_12_03-10_33_19_AM/`) containing:

- **Per-plugin results** — data models and analysis output for each plugin
- **`nodescraper.csv`** — summary of plugin pass/fail status
- **`plugin_config.json`** — the resolved configuration that was used
- **`connection_config.json`** — the connection config (if provided), with passwords automatically masked
- **`nodescraper.log`** — full log output

If `--sys-name` is provided, it is included in the directory name (e.g. `scraper_logs_remote_host_example_com_<timestamp>/`).

For details on how secrets are handled in saved config files, see [Secrets and saved configs](connection_examples.md#secrets-and-saved-configs).

## Lazy plugin loading

By default, AMD Node Scraper imports every plugin at startup. Use `--lazy-load` to import plugins only when needed, so runs with a few plugins start faster:

```sh
node-scraper --lazy-load run-plugins OsPlugin
```

Only the plugins named on the command line or in the selected config are imported. A plugin that fails to import is logged and skipped.

## Subcommands

Plugins can be selected with `--plugin-configs`, with `run-plugins`, or with both.

The available subcommands are:

| Subcommand | Purpose |
|---|---|
| `describe` | Inspect built-in configs and plugins |
| `run-plugins` | Execute one or more plugins on a target system |
| `gen-plugin-config` | Generate a starter plugin config JSON file |
| `compare-runs` | Diff data models from two previous runs |
| `summary` | Merge CSV results from multiple runs |

### describe

Use `describe` to explore what configs and plugins are available before running anything. This is especially useful for discovering plugin names and understanding what a built-in config includes.

```text
usage: node-scraper describe [-h] {config,plugin} [name]

positional arguments:
  {config,plugin}  Type of object to describe (config or plugin)
  name             Name of the config or plugin to describe

options:
  -h, --help       show this help message and exit
```

#### List built-in configs

```sh
node-scraper describe config
```

Example output:

```text
Available configs:
  AllIbPlugins
  NodeStatus

Usage: describe config <name>
```

#### Show one built-in config

```sh
node-scraper describe config NodeStatus
```

Example output:

```text
Config Name: NodeStatus
Description: Check configuration and status of the node.
Plugins:
        BiosPlugin
        CmdlinePlugin
        DimmPlugin
        DkmsPlugin
        DmesgPlugin
        KernelPlugin
        MemoryPlugin
        OsPlugin
        RocmPlugin
        StoragePlugin
        UptimePlugin
```

The `AllIbPlugins` config runs every registered in-band plugin:

```sh
node-scraper describe config AllIbPlugins
```

Example output:

```text
Config Name: AllIbPlugins
Description: Run all registered in-band plugins with default arguments.
Plugins:
        AmdSmiFlavorPlugin
        AmdSmiPlugin
        BiosPlugin
        CmdlinePlugin
        DeviceEnumerationPlugin
        DimmPlugin
        DkmsPlugin
        DmesgPlugin
        DmesgTriagePlugin
        FabricsPlugin
        GenericCollectionPlugin
        JournalPlugin
        KernelModulePlugin
        KernelPlugin
        MemoryPlugin
        NetworkPlugin
        NicPlugin
        NvmePlugin
        OsPlugin
        PackagePlugin
        PciePlugin
        ProcessPlugin
        RdmaPlugin
        RegexSearchPlugin
        RocmPlugin
        ScaleOutAristaPlugin
        ScaleOutDellPlugin
        ScaleUpSonicPlugin
        StoragePlugin
        SysSettingsPlugin
        SysctlPlugin
        SyslogPlugin
        UptimePlugin
```

#### List plugins

```sh
node-scraper describe plugin
```

Example output (truncated):

```text
Available plugins:
  GenericCollectionPlugin
  OobGenericCollectionPlugin
  AmdSmiFlavorPlugin
  AmdSmiPlugin
  BiosPlugin
  CmdlinePlugin
  ...
  RedfishInventoryPlugin
  RedfishOemDiagPlugin

Usage: describe plugin <name>
```

#### Show one plugin

```sh
node-scraper describe plugin BiosPlugin
```

Example output:

```text
Plugin Name: BiosPlugin
Description: Plugin for collection and analysis of BIOS data
```

### run-plugins

The main subcommand for running data collection and analysis. Name plugins on the command line, optionally with per-plugin flags, or use a JSON config file with `--plugin-configs`.

```sh
node-scraper run-plugins BiosPlugin RocmPlugin
node-scraper --plugin-configs=plugin_config.json
```

For detailed examples — running multiple plugins, controlling collection vs. analysis, using plugin config JSON files, and generating configs — see [Plugins](running_plugins.md).

### gen-plugin-config

Generate a starter plugin config JSON file for one or more plugins. The generated file contains all arguments with their defaults, ready to customize.

```sh
node-scraper gen-plugin-config --plugins DmesgPlugin
```

| Option | What it does |
|---|---|
| `--plugins` | Plugins to generate config for |
| `--built-in-configs` | Built-in configs to include, such as `NodeStatus` or `AllIbPlugins` |
| `--config-name` | Name of the config file (default: `plugin_config.json`) |
| `--output-path` | Directory to store the config, used only when run logging is off (global `--log-path None`) |
| `--gen-reference-config-from-logs` | Build a reference config from a previous run directory instead |

With default logging, the file is written into the run's log directory, for example `./scraper_logs_<timestamp>/plugin_config.json`.

For generated config examples and reference config generation, see [Plugins](running_plugins.md#generating-plugin-configs).

### compare-runs

Compare results from two previous runs. Every plugin present in both is compared unless you filter with `--skip-plugins` or `--include-plugins`.

```text
usage: node-scraper compare-runs [-h] [--skip-plugins [PLUGIN ...]]
                                 [--include-plugins [PLUGIN ...]]
                                 [--dont-truncate]
                                 path1 path2

positional arguments:
  path1                 Path to first run log directory
  path2                 Path to second run log directory

options:
  -h, --help            show this help message and exit
  --skip-plugins [PLUGIN ...]
                        Plugin names to exclude from comparison
  --include-plugins [PLUGIN ...]
                        If set, only compare data for these plugins
                        (default: compare all found)
  --dont-truncate       Do not truncate the Message column; show full
                        error text and all errors (not just first 3)
```

Examples:

```sh
# Compare all plugins from two runs
node-scraper compare-runs scraper_logs_run1/ scraper_logs_run2/

# Compare only DmesgPlugin results
node-scraper compare-runs scraper_logs_run1/ scraper_logs_run2/ --include-plugins DmesgPlugin

# Exclude a plugin from comparison
node-scraper compare-runs scraper_logs_run1/ scraper_logs_run2/ --skip-plugins SomePlugin

# Show full output without truncation
node-scraper compare-runs scraper_logs_run1/ scraper_logs_run2/ --include-plugins DmesgPlugin --dont-truncate
```

`--dont-truncate` prints the full Message column and does not cap the number of differences. `--skip-plugins` and `--include-plugins` each accept more than one plugin name.

### show-redfish-oem-allowable

Read `OEMDiagnosticDataType@Redfish.AllowableValues` from a Redfish LogService. The names are the ones you can put in `oem_diagnostic_types_allowable` and `oem_diagnostic_types`. This needs a Redfish connection config and `--log-service-path`. The plugin config that consumes the list is in [Plugins](plugins.md#redfish-oem-diagnostic-logs).

```sh
node-scraper --connection-config examples/connection_redfish.json show-redfish-oem-allowable --log-service-path "redfish/v1/Systems/1/LogServices/DiagLogs"
```

The output is a JSON array of type names.

### summary

Combine `nodescraper.csv` files from many runs into one `summary.csv`. This is useful for aggregating results across multiple hosts or time periods.

```text
usage: node-scraper summary [-h] [--search-path SEARCH_PATH]
                            [--output-path OUTPUT_PATH]

options:
  -h, --help            show this help message and exit
  --search-path SEARCH_PATH
                        Path to node-scraper previously generated results.
  --output-path OUTPUT_PATH
                        Specifies path for summary.csv.
```

Example:

```sh
node-scraper summary --search-path /path/to/node-scraper-logs
```

The file is written to `/path/to/node-scraper-logs/summary.csv`.

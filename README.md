# AMD Node Scraper

## Overview

AMD Node Scraper is an automated data collection and analysis tool for system debug. It runs plugins against a node to collect logs, configuration, and hardware data, analyzes that data for errors and anomalies, and writes the results to a run log directory. Each plugin collects data, analyzes it, or both.

AMD Node Scraper is a collection of plugins that share one command-line interface, `node-scraper`. The CLI lists, describes, and runs plugins by name. In-band plugins run on the local system or over SSH. Out-of-band (OOB) plugins talk to a baseboard management controller (BMC) over Redfish or SSH. Each plugin is a Python module registered through the `nodescraper.plugins` entry point.

Plugin descriptions and their arguments are in the plugin reference. Configuration file formats and examples are in the command line guide and the connection examples.

## Prerequisites

- Python 3.10 or newer on the machine that runs `node-scraper`.
- Linux on the target system for in-band plugins.
- Root or sudo access on the target for plugins that need it. Use `--skip-sudo` to skip those plugins.
- SSH access to the target (key or password) for remote in-band runs. Configure it with an `InBandConnectionManager` entry.
- Network access to the BMC over HTTPS or SSH for OOB plugins. Configure it with a `RedfishConnectionManager` entry.
- `amd-smi` on the target for the AMD SMI plugins. It is found on PATH or under `/opt/rocm/bin`.

## Table of Contents
- [AMD Node Scraper](#amd-node-scraper)
  - [Overview](#overview)
  - [Prerequisites](#prerequisites)
  - [Table of Contents](#table-of-contents)
  - [Installation](#installation)
    - [Install from PyPI](#install-from-pypi)
    - [Install from Source](#install-from-source)
    - [1. Install uv](#1-install-uv)
    - [2. Virtual Environment (Optional)](#2-virtual-environment-optional)
    - [3. Install from Source (Required)](#3-install-from-source-required)
    - [4. Git Hooks (Optional)](#4-git-hooks-optional)
  - [CLI Usage](#cli-usage)
    - [Lazy plugin loading](#lazy-plugin-loading)
    - [Execution Methods](#execution-methods)
      - [Example: Remote Execution](#example-remote-execution)
        - [Example: connection\_config.json](#example-connection_configjson)
    - [Subcommands](#subcommands)
      - [**'describe' subcommand**](#describe-subcommand)
      - [**'run-plugins' sub command**](#run-plugins-sub-command)
      - [**'gen-plugin-config' sub command**](#gen-plugin-config-sub-command)
      - [**'compare-runs' subcommand**](#compare-runs-subcommand)
      - [**'show-redfish-oem-allowable' subcommand**](#show-redfish-oem-allowable-subcommand)
      - [**RedfishEndpointPlugin**](#redfishendpointplugin)
      - [**BmcFruPlugin**](#bmcfruplugin)
      - [**'summary' sub command**](#summary-sub-command)
    - [Configs](#configs)
      - [Global args](#global-args)
      - [Plugin config: **'--plugin-configs' command**](#plugin-config---plugin-configs-command)
      - [Post-action plugins](#post-action-plugins)
        - [Config structure](#config-structure)
        - [Condition fields](#condition-fields)
        - [Example: run OsPlugin if DmesgPlugin finds error-level events](#example-run-osplugin-if-dmesgplugin-finds-error-level-events)
      - [Reference config: **'gen-reference-config' command**](#reference-config-gen-reference-config-command)

## Installation

### Install from PyPI

AMD Node Scraper is published on [PyPI](https://pypi.org/project/amd-node-scraper/) as **amd-node-scraper**. Install it with Python 3.10 or newer:

```sh
pip install amd-node-scraper
```

With [uv](https://docs.astral.sh/uv/):

```sh
uv pip install amd-node-scraper
```

Use a virtual environment if you prefer. After installation, confirm the CLI is available:

```sh
node-scraper --help
```

### Install from Source

AMD Node Scraper requires Python 3.10+ for installation. After cloning this repository,
run `dev-setup.sh` with `source`. This script uses [uv](https://docs.astral.sh/uv/) to create a
Python 3.10+ virtual environment, perform an editable install, and configure pre-commit hooks.

```sh
source dev-setup.sh
```

Alternatively, follow these manual steps:

### 1. Install uv

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### 2. Virtual Environment (Optional)

```sh
uv venv venv --python 3.10
source venv/bin/activate
```

On Debian/Ubuntu without uv, you can use `python3.10 -m venv venv` instead.

### 3. Install from Source (Required)

```sh
uv pip install -e ".[dev]"
```

This installs AMD Node Scraper in editable mode with development dependencies. To verify: `node-scraper --help`

Equivalent using pip:

```sh
python3 -m pip install --editable .[dev] --upgrade
```

### 4. Git Hooks (Optional)
```sh
pre-commit install
```
Sets up pre-commit hooks for code quality checks. On Debian/Ubuntu, you may need: `sudo apt install pre-commit`

## CLI Usage
The AMD Node Scraper CLI can be used to run Node Scraper plugins on a target system. The following CLI
options are available:

<!-- node-scraper -h start -->
```sh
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
  --sys-name STRING     System name (default: None)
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

### Lazy plugin loading

By default node-scraper imports every plugin at startup this can be inefficient to run a single plugin run.
Lazy loading imports a plugin only when it is first needed, so runs that use a few plugins start faster and use less memory.

```sh
node-scraper --lazy-load run-plugins OsPlugin
```

What to expect in lazy mode:
- Plugin names are read from the `nodescraper.plugins` entry points in `pyproject.toml` without importing them. Built-in plugins are listed there, and a plugin must be registered there to be available in lazy mode (see [external plugins](docs/node-scraper-external/README.md) for the format). After adding or renaming a plugin, reinstall the package (`pip install -e .`) to refresh the entry-point metadata.
- Only the plugins you name on the command line (or in a config) are imported.
- `describe plugin` lists every plugin from the entry points without importing any; `describe plugin <name>` imports just that plugin to show its description. `--help` still imports every plugin because it documents each one's arguments.
- A plugin that fails to import is logged and skipped instead of stopping node-scraper.
- Named configs from `--plugin-configs` are evaluated only when you select them, so recipes such as `AllIbPlugins` (which inspects every plugin) do not import everything at startup.

### Execution Methods

AMD Node Scraper can operate in two modes, local and remote, determined by the connection configuration passed with `--connection-config`.

- **Local** (default): no `InBandConnectionManager` entry. AMD Node Scraper is installed and run directly on the target system. All data collection and plugin execution occur locally.
- **Remote**: an `InBandConnectionManager` entry with SSH fields. AMD Node Scraper runs on your local machine but targets a remote system over SSH. In this mode, AMD Node Scraper does not need to be installed on the remote system; all commands are executed remotely via SSH.

To use remote execution, provide a connection configuration file with an `InBandConnectionManager` entry using `--connection-config`.

`--sys-location` is deprecated. An explicit value (or a `sys_location` key in the connection config, or `location` in `--system-config`) still overrides the connection config for now, and a deprecation warning is logged.

`--sys-name` is optional. Without it the run directory is `scraper_logs_<timestamp>`; with it the name is included, as in `scraper_logs_<sys_name>_<timestamp>`.

#### Example: Remote Execution

```sh
node-scraper --sys-name <remote_host> --connection-config ./connection_config.json run-plugins DmesgPlugin
```

##### Example: connection_config.json

In-band (SSH) connection:

```json
{
    "InBandConnectionManager": {
        "hostname": "remote_host.example.com",
        "port": 22,
        "username": "myuser",
        "password": "mypassword",
        "key_filename": "/path/to/private/key"
    }
}
```

A sample is in `config/connection-config_inband.example.json`. Use `password` or `key_filename`.

Redfish (BMC) connection for Redfish-only plugins:

```json
{
    "RedfishConnectionManager": {
        "host": "bmc.example.com",
        "port": 443,
        "username": "admin",
        "password": "secret",
        "use_https": true,
        "verify_ssl": true,
        "api_root": "redfish/v1"
    }
}
```

- `api_root` (optional): Redfish API path (e.g. `redfish/v1`). If omitted, the default `redfish/v1` is used. Override this when your BMC uses a different API version path.

OOB SSH plugins use this same single-host `RedfishConnectionManager` block and open SSH to that BMC. A sample is in `config/connection-config_oob.example.json`.

#### Redfish multi-target

Redfish plugins can collect from multiple BMCs concurrently. In-band plugins and OOB SSH plugins stay single-host. If this config has no top-level `host`, OOB SSH plugins are skipped. Add a top-level `host` when those plugins should still run against one BMC.

```json
{
    "RedfishConnectionManager": {
        "targets": [
            {
                "target_key": "node-a",
                "host": "bmc-node-a.example.com",
                "username": "admin",
                "password": "secret",
                "use_https": true,
                "verify_ssl": false,
                "timeout_seconds": 30
            },
            {
                "target_key": "node-b",
                "host": "bmc-node-b.example.com",
                "username": "admin",
                "password": "secret",
                "use_https": true,
                "verify_ssl": false,
                "timeout_seconds": 30
            }
        ],
        "max_workers": 32
    }
}
```

List each Redfish plugin once. Put the hosts on that plugin's connection manager `targets` list. `RedfishConnectionManager` is the direct BMC session used by `RedfishEndpointPlugin`, `RedfishInventoryPlugin`, and `RedfishOemDiagPlugin`. `AmcRedfishSshProxyConnectionManager` is the SSH proxy used by `AmcRedfishInventoryPlugin`, `AmcRedfishEndpointPlugin`, and `AmcRedfishDiagPlugin`. They fall back to `RedfishSshProxyConnectionManager` when that block is absent. The direct and proxy managers are separate lists, so a plugin compares and collects only the targets it connected.

Targets are collected concurrently. Connect failures stay on the connection result. The plugin result shows collection and analysis for the targets that connected, and the run fails when every target fails to connect or analysis reports an error.

- `targets`: list of per-target connection parameters. Each entry accepts the same fields as the single-target config plus an optional `target_key` (used as the result key; defaults to the host string).
- `max_workers` (optional): maximum concurrent collection threads. Defaults to `min(len(targets), 32)` and is capped at 32.

Per-target results are written to `<plugin>/<collector>/<target_key>/`. Single-target results stay in `<plugin>/<collector>/`. The same layout is used for the analyzer directory and for the AMC SSH-proxy plugin. Inventory collection writes `redfishinventorydatamodel.json` in the collector directory.

A ready-to-edit sample is in `config/connection-config_redfish_multi_target.example.json`. Replace the example hosts and password, then pass it with `--connection-config`.

**Firmware comparison:** `RedfishInventoryPlugin` and `AmcRedfishInventoryPlugin` compare `FirmwareInventory` across the targets that plugin connected. `analysis_args.compare_firmware` defaults to `true`. Each member is compared by its published `Id`. A missing or empty `Version` is recorded as `N/A`. The warning also records `Status.Health`, `Status.State`, `SoftwareId`, `Updateable`, and `Oem.SVN`. A different version, or a member present on one connected target and absent on another, logs one `FW` warning per component. BMC firmware is not compared with AMC firmware. A target that failed to connect is excluded. One connected target does not warn. Set `compare_firmware` to `false` to skip the check.

The console summary reports the warning count. Each component is in the analyzer `events.json`, and `result.json` has the summary. Collection profiles and the other inventory switches are in the [plugin reference](docs/PLUGIN_DOC.md).

**Notes:**
- If using SSH keys, specify `key_filename` instead of `password`.
- The remote user must have permissions to run the requested plugins and access required files. If needed, use the `--skip-sudo` argument to skip plugins requiring sudo.

### Subcommands

Plugins to run can be specified in two ways, using a plugin JSON config file or using the
'run-plugins' sub command. These two options are not mutually exclusive and can be used together.

#### **'describe' subcommand**

You can use the `describe` subcommand to display details about built-in configs or plugins.
List all built-in configs:
```sh
node-scraper describe config
```

Show details for a specific built-in config
```sh
node-scraper describe config <config-name>
```

List all available plugins**
```sh
node-scraper describe plugin
```

Show details for a specific plugin
```sh
node-scraper describe plugin <plugin-name>
```

#### **'run-plugins' sub command**
The plugins to run and their associated arguments can also be specified directly on the CLI using
the 'run-plugins' sub-command. Using this sub-command you can specify a plugin name followed by
the arguments for that particular plugin. Multiple plugins can be specified at once.

You can view the available arguments for a particular plugin by running
`node-scraper run-plugins <plugin-name> -h`:
```sh
usage: node-scraper run-plugins BiosPlugin [-h] [--collection {True,False}] [--analysis {True,False}] [--system-interaction-level STRING]
                                            [--data STRING] [--exp-bios-version [STRING ...]] [--regex-match {True,False}]

options:
  -h, --help            show this help message and exit
  --collection {True,False}
  --analysis {True,False}
  --system-interaction-level STRING
  --data STRING
  --exp-bios-version [STRING ...]
  --regex-match {True,False}

```

Examples

Run a single plugin
```sh
node-scraper run-plugins BiosPlugin --exp-bios-version TestBios123
```

Run multiple plugins
```sh
node-scraper run-plugins BiosPlugin --exp-bios-version TestBios123 RocmPlugin --exp-rocm TestRocm123
```

Run plugins without specifying args (plugin defaults will be used)

```sh
node-scraper run-plugins BiosPlugin RocmPlugin
```

Use plugin configs and 'run-plugins'

```sh
node-scraper run-plugins BiosPlugin
```

#### **'gen-plugin-config' sub command**
The 'gen-plugin-config' sub command can be used to generate a plugin config JSON file for a plugin
or list of plugins that can then be customized. Plugin arguments which have default values will be
prepopulated in the JSON file, arguments without default values will have a value of 'null'.

Examples

Generate a config for the DmesgPlugin:
```sh
node-scraper gen-plugin-config --plugins DmesgPlugin
```

This would produce the following config:

```json
{
  "global_args": {},
  "plugins": {
    "DmesgPlugin": {
      "collection": true,
      "analysis": true,
      "system_interaction_level": "INTERACTIVE",
      "data": null,
      "analysis_args": {
        "analysis_range_start": null,
        "analysis_range_end": null,
        "check_unknown_dmesg_errors": true,
        "exclude_category": null,
        "interval_to_collapse_event": 60,
        "num_timestamps": 3
      }
    }
  },
  "result_collators": {}
}
```

**Running DmesgPlugin with a dmesg log file:**

Instead of collecting dmesg from the system, you can analyze a pre-existing dmesg log file using the `--data` argument:

```sh
node-scraper --run-plugins DmesgPlugin --data /path/to/dmesg.log --collection False
```

This will skip the collection phase and directly analyze the provided dmesg.log file.

**Custom Error Regex Example:**

You can extend the built-in error detection with custom regex patterns. Create a config file with custom error patterns:

```json
{
  "global_args": {},
  "plugins": {
    "DmesgPlugin": {
      "analysis_args": {
        "check_unknown_dmesg_errors": false,
        "interval_to_collapse_event": 60,
        "num_timestamps": 3,
        "error_regex": [
          {
            "regex": "MY_CUSTOM_ERROR.*",
            "message": "My Custom Error Detected",
            "event_category": "SW_DRIVER",
            "event_priority": 3
          },
          {
            "regex": "APPLICATION_CRASH: .*",
            "message": "Application Crash",
            "event_category": "SW_DRIVER",
            "event_priority": 4
          }
        ],
        "priority_override_rules": [
          {
            "message": "Application Crash",
            "new_priority": "ERROR"
          },
          {
            "event_category": "SW_DRIVER",
            "new_priority": "WARNING"
          }
        ]
      }
    }
  },
  "result_collators": {}
}
```

Save this to `dmesg_custom_config.json` and run:

```sh
node-scraper --plugin-configs=dmesg_custom_config.json run-plugins DmesgPlugin
```

#### **'compare-runs' subcommand**
The `compare-runs` subcommand compares datamodels from two run log directories (e.g. two
`nodescraper_log_*` folders). By default, all plugins with data in both runs are compared.

**Basic usage:**
```sh
node-scraper compare-runs <path1> <path2>
```

**Exclude specific plugins from the comparison** with `--skip-plugins`:
```sh
node-scraper compare-runs path1 path2 --skip-plugins SomePlugin
```

**Compare only certain plugins** with `--include-plugins`:
```sh
node-scraper compare-runs path1 path2 --include-plugins DmesgPlugin
```

**Show full diff output** (no truncation of the Message column or limit on number of errors) with `--dont-truncate`:
```sh
node-scraper compare-runs path1 path2 --include-plugins DmesgPlugin --dont-truncate
```

You can pass multiple plugin names to `--skip-plugins` or `--include-plugins`.

#### **'show-redfish-oem-allowable' subcommand**
The `show-redfish-oem-allowable` subcommand fetches the list of OEM diagnostic types supported by your BMC (from the Redfish LogService `OEMDiagnosticDataType@Redfish.AllowableValues`). Use it to discover which types you can put in `oem_diagnostic_types_allowable` and `oem_diagnostic_types` in the Redfish OEM diag plugin config.

**Requirements:** A Redfish connection config (same as for RedfishOemDiagPlugin).

**Command:**
```sh
node-scraper --connection-config connection-config.json show-redfish-oem-allowable --log-service-path "redfish/v1/Systems/UBB/LogServices/DiagLogs"
```

Output is a JSON array of allowable type names (e.g. `["Dmesg", "JournalControl", "AllLogs", ...]`). Copy that list into your plugin config’s `oem_diagnostic_types_allowable` if you want to match your BMC.

**Redfish OEM diag plugin config example**

Use a plugin config that points at your LogService and lists the types to collect. Logs are written under the run log path (see `--log-path`).

```json
{
  "name": "Redfish OEM diagnostic logs",
  "desc": "Collect OEM diagnostic logs from Redfish LogService. Requires Redfish connection config.",
  "global_args": {},
  "plugins": {
    "RedfishOemDiagPlugin": {
      "collection_args": {
        "log_service_path": "redfish/v1/Systems/UBB/LogServices/DiagLogs",
        "oem_diagnostic_types_allowable": [
          "JournalControl",
            ...
          "AllLogs",
        ],
        "oem_diagnostic_types": ["JournalControl", "AllLogs"],
        "task_timeout_s": 600
      },
      "analysis_args": {
        "require_all_success": false
      }
    }
  },
  "result_collators": {}
}
```

- **`log_service_path`**: Redfish path to the LogService (e.g. DiagLogs). Must match your system (e.g. `UBB` vs. another system id).
- **`oem_diagnostic_types_allowable`**: Full list of types the BMC supports (from `show-redfish-oem-allowable` or vendor docs).
- **`oem_diagnostic_types`**: Subset of types to collect on each run (e.g. `["JournalControl", "AllLogs"]`).
- **`task_timeout_s`**: Max seconds to wait per collection task.

**How to use**

1. **Discover allowable types** (optional): run `show-redfish-oem-allowable` and paste the output into `oem_diagnostic_types_allowable` in your plugin config.
2. **Set `oem_diagnostic_types`** to the list you want to collect (e.g. `["JournalControl", "AllLogs"]`).
3. **Run the plugin** with a Redfish connection config and your plugin config:
   ```sh
   node-scraper --connection-config connection-config.json --plugin-config plugin_config_redfish_oem_diag.json run-plugins RedfishOemDiagPlugin
   ```
4. Use **`--log-path`** to choose where run logs (and OEM diag archives) are written; archives go under `<log-path>/scraper_logs_[<name>_]<timestamp>/redfish_oem_diag_plugin/redfish_oem_diag_collector/`.

#### **RedfishEndpointPlugin**

The RedfishEndpointPlugin collects Redfish URIs (GET responses) and optionally runs checks on the returned JSON. It requires a Redfish connection config (same as RedfishOemDiagPlugin).

**Multi-target support:** `RedfishEndpointPlugin` collects from each BMC in the `targets` list at the same time. Use the [Redfish multi-target](#redfish-multi-target) connection config. The same `uris` and `checks` apply to every target. Per-target results are written to `redfish_endpoint_plugin/redfish_endpoint_collector/<target_key>/` under the run log directory. A BMC that cannot be reached is reported as a warning when another target succeeds.

**How to run**

1. Create a connection config (e.g. `connection-config.json`) with `RedfishConnectionManager` and your BMC host (single target) or `targets` list (multi-target).
2. Create a plugin config with `uris` to collect and optional `checks` for analysis (see example below). For example save as `plugin_config_redfish_endpoint.json`.
3. Run:
   ```sh
   node-scraper --connection-config connection-config.json --plugin-config plugin_config_redfish_endpoint.json run-plugins RedfishEndpointPlugin
   ```

**Sample plugin config** (`plugin_config_redfish_endpoint.json`):

```json
{
  "name": "RedfishEndpointPlugin",
  "desc": "Redfish endpoint: collect URIs and optional checks",
  "global_args": {},
  "plugins": {
    "RedfishEndpointPlugin": {
      "collection_args": {
        "uris": [
          "/redfish/v1/",
          "/redfish/v1/Systems/1",
          "/redfish/v1/Chassis/1/Power"
        ]
      },
      "analysis_args": {
        "checks": {
          "/redfish/v1/Systems/1": {
            "PowerState": "On",
            "Status/Health": { "anyOf": ["OK", "Warning"] }
          },
          "/redfish/v1/Chassis/1/Power": {
            "PowerControl/0/PowerConsumedWatts": { "max": 1000 }
          }
        }
      }
    }
  },
  "result_collators": {}
}
```

**`collection_args`**
- **`uris`**: List of Redfish paths (e.g. `/redfish/v1/`, `/redfish/v1/Systems/1`) to GET and store.
- **`follow_next_link`**: Optional (default `false`). When `true`, the collector follows `Members@odata.nextLink` pagination for each URI and merges all pages into a single response.
- **`max_pages`**: Optional (default `200`). Safety cap on the number of pages to follow per URI when `follow_next_link` is enabled.

**`analysis_args`**
- **`checks`**: Optional. Map of URI to expected values or constraints for analysis. Supports exact match (e.g. `"PowerState": "On"`), `anyOf`, `min`/`max`, etc.
#### **LogServicesPlugin**

The LogServicesPlugin discovers LogServices below Redfish `Systems` and `Managers` when `service_selectors` is set. It collects every discovered service by default, pages every Entries collection with `$skip`, and preserves each raw page as an artifact. Use `service_selectors` to limit collection by service `Id`.

PostCode entries expose boot count, time offset, and the raw PostCode from `MessageArgs`; decoding is out of scope. An entry that fails validation is skipped, counted, and reported as a warning, and the rest of its service is kept. Entries that are bare `@odata.id` references are read one at a time; those single GETs are not saved as artifacts.

**`collection_args`**
- **`service_selectors`**: LogService `Id` globs. Defaults to `["*"]`. An empty list skips discovery.
- **`service_paths`**: Optional explicit LogService paths in addition to discovery matches.
- **`max_entries`**: Optional. Keep the newest N typed entries per service after all pages are read.
- **`max_pages`**: Optional (default `100`). Safety cap on `$skip` pages per service.
- **`max_reference_reads`**: Optional (default `1000`). Safety cap on single-entry GETs per service. Entries past the cap are counted as unresolved.

**`analysis_args`**
- **`required_non_empty_service_ids`**: Optional case-insensitive `Id` globs. A matching service that holds zero entries is an error, and so is a pattern that matches no collected service. Services that match no pattern may be empty.

Analysis checks completeness only. ERROR means that no service was collected, that a required service is empty, or that a required pattern matches no collected service. WARNING means an incomplete read, incomplete discovery, an unmatched selector, or a failed service. Each problem is logged once, by the collector for request failures and by the analyzer for completeness.

#### **RedfishEventLogPlugin**

The RedfishEventLogPlugin reads every entry from a Redfish LogService (for example an EventLog) and reports Critical and Warning entries. It requires a Redfish connection config and supports [Redfish multi-target](#redfish-multi-target). Use `AmcRedfishEventLogPlugin` for the AMC EventLog via the SSH proxy.

Use this plugin when EventLog severity analysis is required. Do not enable it with `LogServicesPlugin` against the same EventLog.

The collector reads `<log_service_path>/Entries` and pages with `$skip` until `Members@odata.count` is reached. Each page is saved as an artifact, and entries are stored newest first by `Created`. It uses `$skip` instead of `Members@odata.nextLink` because some services return the same `nextLink` on every page.

The analyzer reports Critical entries as errors and Warning entries as warnings. Entries with the same `Severity` and `MessageId` are reported once, with a count and the newest message.

**`collection_args`**
- **`log_service_path`**: Redfish path to the LogService. Entries are read from `<log_service_path>/Entries`.
- **`max_entries`**: Optional. Keep only the newest N entries. All pages are still read.
- **`max_pages`**: Optional (default `100`). Safety cap on the number of `$skip` pages requested.
- **`clear_logs_after_collection`**: Optional (default `false`). POST `LogService.ClearLog` after a successful collection.

**`analysis_args`**
- **`since`**: Optional ISO 8601 time. Only entries created at or after it are analyzed.
- **`message_id_include`**: Optional list of regexes. Only entries whose `MessageId` matches one are analyzed.
- **`message_id_exclude`**: Optional list of regexes. Entries whose `MessageId` matches any are skipped.

#### **BmcFruPlugin**

The BmcFruPlugin collects FRU / assembly data from Redfish and reports blank, incomplete, misaligned, corrupted and duplicated FRUs. It is read-only (GET only). No part numbers, vendors, serial formats or AFIDs are built in; every expectation comes from the plugin config. It uses the same Redfish connection config as `RedfishEndpointPlugin`. FRU data can come from two sources, which can be combined:

- **`uris`** — explicit Redfish paths you list yourself (an `Assembly` resource, a FRU device collection, etc).
- **`auto_discover`** — walks the fixed, standard DMTF Redfish schema paths in `fru_templates.ASSEMBLY_TEMPLATES` (for example `Systems/{id}/Processors/{id}/Assembly`, `Chassis/{id}/PowerSubsystem/PowerSupplies/{id}/Assembly`, `ThermalEquipment/CDUs/{id}/Pumps/{id}/Assembly`) starting at the real Redfish service root (`/redfish/v1/`), enumerating each collection along the way to find real instance IDs, so you do not have to enumerate every leaf URI by hand. Only a discovered "replaceable" resource's own body (it may carry `PartNumber` / `SerialNumber` / ... directly) and its `Assembly` sub-resource (when present) are collected; collection bodies used only to enumerate instance IDs are not. No vendor- or customer-specific endpoints are built in.

```sh
node-scraper --connection-config connection-config.json --plugin-config plugin_config_redfish_fru.json run-plugins BmcFruPlugin
```

**Sample plugin config: explicit URIs** (placeholder values; replace with your own):

```json
{
  "name": "BmcFruPlugin",
  "desc": "FRU checks on user-defined Redfish endpoints",
  "global_args": {},
  "plugins": {
    "BmcFruPlugin": {
      "collection_args": {
        "uris": ["<assembly-or-fru-collection-uri>"]
      },
      "analysis_args": {
        "expectations": { "*": { "serial_number": "[A-Z0-9]{10,}" } },
        "min_production_date": "2015-01-01",
        "min_records": 1,
        "afids": { "blank_fru": 1 }
      }
    }
  },
  "result_collators": {}
}
```

**Sample plugin config: auto-discovery** (no URIs required; walks the fixed ASSEMBLY_TEMPLATES paths from the Redfish service root):

```json
{
  "name": "BmcFruPlugin",
  "desc": "FRU checks via auto-discovered Redfish Assembly/FRU endpoints",
  "global_args": {},
  "plugins": {
    "BmcFruPlugin": {
      "collection_args": {
        "auto_discover": true
      },
      "analysis_args": {
        "min_records": 1
      }
    }
  },
  "result_collators": {}
}
```

**`collection_args`**
- **`uris`**: Redfish paths that expose FRU data (an `Assemblies` array, a collection with inline entries, or a single resource). No endpoints are built in here; every URI comes from this list.
- **`expand_members`**: Optional (default `true`). GET each collection member that is only an `@odata.id` reference, for both `uris` and `auto_discover` results.
- **`max_expanded_members`**: Optional (default `256`). Safety cap on member GETs performed for `uris`.
- **`max_pages`**: Optional (default `200`). Safety cap on `Members@odata.nextLink` continuation pages merged per collection GET (including the first page), so a paginated collection (`uris`, `expand_members` or `auto_discover`) is not truncated to its first page.
- **`auto_discover`**: Optional (default `false`). If `true`, also walk the fixed `fru_templates.ASSEMBLY_TEMPLATES` resource paths from `discovery_roots` looking for FRU / Assembly data. Combine with `uris` to add endpoints the walk would not reach on a given platform.
- **`discovery_roots`**: Optional (default `[]`, which uses the active connection's Redfish service root, e.g. `/redfish/v1/`). `auto_discover` starts walking from here. Override to narrow or redirect the walk (for example to a single Chassis instance).
- **`max_discovery_requests`**: Optional (default `1000`). Safety cap on the total number of GET requests `auto_discover` issues.
- **`max_discovery_depth`**: Optional (default `10`). Safety cap on how many nested collection levels (for example `Chassis -> ThermalEquipment/CDUs -> Reservoirs -> Filters`) `auto_discover` follows away from a discovery root. The fixed template set never nests more than a handful of levels, so this is a pure safety backstop.
- **`expand_collections`**: Optional (default unset / auto-detect). Whether `auto_discover` appends a Redfish `$expand` query to each collection GET so members are returned inline, avoiding one extra GET per discovered member. `true` forces it on, `false` always disables it, and leaving it unset auto-detects support from the service root's `ProtocolFeaturesSupported.ExpandQuery`. Regardless of this setting, a collection GET that fails or is rejected with `$expand` (status `400`, `403`, `404`, `405`, `500`, or `501`) is retried once as a plain GET.
- **`expand_query`**: Optional. Override the exact `$expand` query fragment (for example `"$expand=.($levels=1)"`). When unset, a fragment is derived from the detected `ExpandQuery` capabilities.

**`analysis_args`** (all optional)
- **`identity_fields`** / **`blank_values`** / **`blank_patterns`**: A record is a *blank FRU* when all identity fields are empty, a placeholder, or an all-zero / all-`0xFF` pattern.
- **`required_fields`**: Fields that must be non-blank on a populated record (default `part_number`, `serial_number`).
- **`expectations`**: `{ record-selector-regex or "*": { field: full-match-regex } }`. A non-matching field is reported as a misaligned FRU. Fields are the normalized names (`part_number`, `serial_number`, `manufacturer`, `model`, `version`, `production_date`, `spare_part_number`, `sku`, `name`) or any original key.
- **`min_production_date`**, **`min_records`**, **`check_corruption`**, **`check_duplicate_serials`**: Additional checks.
- **`afids`**: `{ finding-type: AFID }`. The AFID is attached to the event data of that finding type (`blank_fru`, `missing_required_field`, `field_mismatch`, `corrupted_field`, `duplicate_serial`, `production_date_too_old`, `too_few_records`).

```sh
pre-commit install
```

Sets up pre-commit hooks for code quality checks. On Debian/Ubuntu, you may need: `sudo apt install pre-commit`

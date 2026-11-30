<!--
Copyright (c) 2026 Advanced Micro Devices, Inc.
-->

# CLI usage

The `node-scraper` command runs plugins on a target system. Global options come before the subcommand. Plugin names and plugin flags come after `run-plugins`.

Connection JSON is documented in [Connection examples](connection_examples.md). Plugin config JSON, built-in recipes, and Redfish plugin arguments are in [Plugins](plugins.md).

## Top-level help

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
  --sys-name STRING     System name (default: <current hostname>)
  --sys-location {LOCAL,REMOTE}
                        Location of target system (default: LOCAL)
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
                        uses ./scraper_logs_<host>_<timestamp>/ like the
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

## Lazy plugin loading

By default node-scraper imports every plugin at startup. Lazy loading imports a plugin only when it is first needed, so a run that uses a few plugins starts faster and uses less memory.

```sh
node-scraper --lazy-load run-plugins OsPlugin
```

- Plugin names are read from the `nodescraper.plugins` entry points without importing them. A plugin must be registered there to be available in lazy mode. After adding or renaming a plugin, reinstall the package so the entry-point metadata refreshes. See [external plugins](node-scraper-external/README.md).
- Only the plugins named on the command line, or in a selected config, are imported.
- `describe plugin` lists every plugin from the entry points without importing any. `describe plugin <name>` imports that plugin. `--help` still imports every plugin because it documents each plugin's arguments.
- A plugin that fails to import is logged and skipped.
- Named configs from `--plugin-configs` are evaluated only when selected, so recipes such as `AllIbPlugins` do not import every plugin at startup.

## Local and remote execution

`--sys-location` selects where collection runs.

- **LOCAL** (default): Node Scraper runs on the target system. Collection happens on that host.
- **REMOTE**: Node Scraper runs on your machine and reaches the target over SSH. The tool does not need to be installed on the remote host.

Remote execution needs `--sys-location REMOTE` and `--connection-config`. The JSON keys are connection manager class names. Samples for in-band SSH, BMC Redfish, BMC SSH, BMC-to-AMC, and multi-target Redfish are in [Connection examples](connection_examples.md).

```sh
node-scraper --sys-name remote-host.example.com --sys-location REMOTE --connection-config examples/connection_inband.json run-plugins DmesgPlugin
```

Use `key_filename` or `password` in the in-band block. The remote user must be allowed to run the requested commands. `--skip-sudo` skips plugins that require sudo.

## Subcommands

Plugins can be selected with `--plugin-configs`, with `run-plugins`, or with both.

### describe

List built-in configs:

```sh
node-scraper describe config
```

Show one built-in config:

```sh
node-scraper describe config NodeStatus
```

List plugins:

```sh
node-scraper describe plugin
```

Show one plugin:

```sh
node-scraper describe plugin BiosPlugin
```

### run-plugins

Name a plugin, then its flags. Repeat that pattern for more plugins. Plugin help is `node-scraper run-plugins <plugin-name> -h`.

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

One plugin:

```sh
node-scraper run-plugins BiosPlugin --exp-bios-version TestBios123
```

Several plugins. Flags after a plugin name belong to that plugin:

```sh
node-scraper run-plugins BiosPlugin --exp-bios-version TestBios123 RocmPlugin --exp-rocm TestRocm123
```

Defaults only:

```sh
node-scraper run-plugins BiosPlugin RocmPlugin
```

A built-in config plus extra plugins:

```sh
node-scraper --plugin-configs=NodeStatus run-plugins PciePlugin
```

Collection and analysis both run unless you turn one off:

```sh
node-scraper run-plugins BiosPlugin --analysis False
node-scraper run-plugins DmesgPlugin --data ./dmesg.log --collection False
```

### gen-plugin-config

Write a plugin config JSON for one or more plugins. Arguments that have defaults are filled in. Arguments without defaults are `null`.

```sh
node-scraper gen-plugin-config --plugins DmesgPlugin
```

The shape of that file is [examples/plugin_config_dmesg_generated.json](../examples/plugin_config_dmesg_generated.json).

Analyze a saved dmesg log instead of collecting one:

```sh
node-scraper run-plugins DmesgPlugin --data /path/to/dmesg.log --collection False
```

`--gen-reference-config` fills analyzer expectations from the current system and writes `./reference_config.json`:

```sh
node-scraper --gen-reference-config run-plugins BiosPlugin OsPlugin
```

A sample of that output is [examples/plugin_config_reference.json](../examples/plugin_config_reference.json). Reuse a generated file on another host:

```sh
node-scraper --plugin-configs=examples/plugin_config_reference.json
```

Build a reference config from a previous run directory:

```sh
node-scraper gen-plugin-config --gen-reference-config-from-logs scraper_logs_example/ --output-path custom_output_dir
```

That writes `custom_output_dir/reference_config.json` for plugins that logged results under `scraper_logs_example/`.

Run every registered in-band plugin:

```sh
node-scraper --plugin-configs=AllIbPlugins
```

### compare-runs

Compare data models from two run directories. Every plugin present in both runs is compared unless you filter.

```sh
node-scraper compare-runs <path1> <path2>
node-scraper compare-runs path1 path2 --skip-plugins SomePlugin
node-scraper compare-runs path1 path2 --include-plugins DmesgPlugin
node-scraper compare-runs path1 path2 --include-plugins DmesgPlugin --dont-truncate
```

`--dont-truncate` prints the full Message column and does not cap the number of differences. `--skip-plugins` and `--include-plugins` each accept more than one plugin name.

### show-redfish-oem-allowable

Read `OEMDiagnosticDataType@Redfish.AllowableValues` from a Redfish LogService. The names are the ones you can put in `oem_diagnostic_types_allowable` and `oem_diagnostic_types`. This needs a Redfish connection config. The plugin config that consumes the list is in [Plugins](plugins.md#redfish-oem-diagnostic-logs).

```sh
node-scraper --connection-config examples/connection_redfish.json show-redfish-oem-allowable --log-service-path "redfish/v1/Systems/1/LogServices/DiagLogs"
```

The output is a JSON array of type names.

### summary

Combine `nodescraper.csv` files from many runs into one `summary.csv`.

```sh
node-scraper summary --search-path /path/to/node-scraper-logs
```

The file is written to `/path/to/node-scraper-logs/summary.csv`.

<!--
Copyright (c) 2026 Advanced Micro Devices, Inc.
-->

# Plugins

A plugin collects data, analyzes it, or both. The CLI selects plugins with `run-plugins` and with `--plugin-configs`. Command examples are in [CLI usage](cli.md). Field-level reference for each plugin is in [PLUGIN_DOC.md](PLUGIN_DOC.md).

## Built-in configs

| Name | What it runs |
| --- | --- |
| `NodeStatus` | A subset of in-band plugins |
| `AllIbPlugins` | Every registered in-band plugin with default arguments |

Names and JSON paths can be mixed. Values are comma-separated:

```sh
node-scraper --plugin-configs=NodeStatus run-plugins PciePlugin
node-scraper --log-path ./logs --plugin-configs=NodeStatus run-plugins PciePlugin
node-scraper --plugin-configs=examples/plugin_config_expectations.json
```

`describe config` and `describe plugin` list what is installed. See [CLI usage](cli.md#describe).

## Plugin config JSON

`global_args` is passed to every plugin that accepts those keys. `plugins` maps a plugin name to that plugin's arguments. `result_collators` names collators that run on the results. The CLI adds the TableSummary collator, which prints a table of each plugin's result. Samples live in [examples](../examples).

| File | What it shows |
| --- | --- |
| [examples/plugin_config_basic.json](../examples/plugin_config_basic.json) | Two plugins with analyzer expectations |
| [examples/plugin_config_global_args.json](../examples/plugin_config_global_args.json) | Skip sudo for Dmesg and Storage, and turn analysis off |
| [examples/plugin_config_expectations.json](../examples/plugin_config_expectations.json) | Analyzer expectations for the common in-band plugins |
| [examples/plugin_config_dmesg_custom.json](../examples/plugin_config_dmesg_custom.json) | Extra dmesg patterns and priority overrides |
| [examples/plugin_config_dmesg_os_post_action.json](../examples/plugin_config_dmesg_os_post_action.json) | Run `OsPlugin` after an error-level dmesg event |
| [examples/plugin_config_dmesg_generated.json](../examples/plugin_config_dmesg_generated.json) | Shape written by `gen-plugin-config --plugins DmesgPlugin` |
| [examples/plugin_config_reference.json](../examples/plugin_config_reference.json) | Shape written by `--gen-reference-config` |
| [examples/plugin_config_redfish.json](../examples/plugin_config_redfish.json) | BMC Redfish plugins in one run |
| [examples/plugin_config_redfish_endpoint.json](../examples/plugin_config_redfish_endpoint.json) | Redfish URIs and checks |
| [examples/plugin_config_redfish_endpoint_tree.json](../examples/plugin_config_redfish_endpoint_tree.json) | Discover the Redfish tree from the service root |
| [examples/plugin_config_redfish_inventory.json](../examples/plugin_config_redfish_inventory.json) | Inventory areas and firmware comparison |
| [examples/plugin_config_redfish_event_log.json](../examples/plugin_config_redfish_event_log.json) | Event log window and MessageId filters |
| [examples/plugin_config_redfish_oem_diag.json](../examples/plugin_config_redfish_oem_diag.json) | OEM diagnostic log types |
| [examples/plugin_config_amc_redfish.json](../examples/plugin_config_amc_redfish.json) | AMC Redfish plugins through the BMC SSH proxy |
| [examples/plugin_config_amc_redfish_diag.json](../examples/plugin_config_amc_redfish_diag.json) | AMC CollectDiagnosticData jobs |

### Global args

Global args can turn collection or analysis on or off for every plugin in the file. `skip_sudo` is kept only for a collector that defines it. [examples/plugin_config_global_args.json](../examples/plugin_config_global_args.json) uses `DmesgPlugin` and `StoragePlugin`, which both accept it.

### Dmesg custom patterns

`error_regex` adds patterns on top of the built-in dmesg checks. `priority_override_rules` changes the priority of a match. See [examples/plugin_config_dmesg_custom.json](../examples/plugin_config_dmesg_custom.json).

```sh
node-scraper --plugin-configs=examples/plugin_config_dmesg_custom.json run-plugins DmesgPlugin
```

## Post-action plugins

`post_action_plugins` run after the primary plugins finish, and only when a condition matches. They use the same connection managers as the primary plugins. A post-action plugin cannot enqueue more primary plugins.

The shape is in [examples/plugin_config_dmesg_os_post_action.json](../examples/plugin_config_dmesg_os_post_action.json).

- `plugin` is the registry name.
- `plugin_args` matches a normal `plugins` entry (`collection`, `analysis`, `collection_args`, `analysis_args`).
- `conditions` is a list. Any one condition is enough. Inside one condition, every field that is set must match. A condition with no fields matches any result.

| Field | Meaning |
| --- | --- |
| `plugin` | Only the result whose `source` is this name. Omit it to consider every primary result. |
| `status` | The primary status must be at least this value. Order: `OK`, `WARNING`, `ERROR`, `EXECUTION_FAILURE`. |
| `event_category` | At least one event has this category. Compared after uppercasing and turning spaces and hyphens into underscores. |
| `event_priority` | At least one event priority is at least this value: `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `event_description_contains` | At least one event description contains this text. The match is case-sensitive. |

Run `OsPlugin` when `DmesgPlugin` reports an error-level event:

```sh
node-scraper --plugin-configs=examples/plugin_config_dmesg_os_post_action.json
```

Post-action results are in the console table, `nodescraper.csv`, and result hooks.

## Connections

Each plugin asks for one connection manager. The `--connection-config` JSON uses that class name as the top-level key. Full samples, including a file that sets every manager at once, are in [Connection examples](connection_examples.md).

| JSON key | Reaches | Plugins |
| --- | --- | --- |
| `InBandConnectionManager` | The host, locally or over SSH | In-band plugins (`BiosPlugin`, `DmesgPlugin`, switch plugins, and the rest of `AllIbPlugins`) |
| `RedfishConnectionManager` | The BMC Redfish API. A `targets` list collects from several BMCs at once | `RedfishEndpointPlugin`, `RedfishInventoryPlugin`, `RedfishOemDiagPlugin`, `RedfishEventLogPlugin` |
| `RedfishConnectionManager` | The BMC shell on SSH port 22, using the same host and credentials. There is no separate JSON key. A `targets` list with no top-level `host` does not open this shell | `BmcJournalctlPlugin`, `OobBmcArchivePlugin`, `OobGenericCollectionPlugin` |
| `RedfishSshProxyConnectionManager` | SSH to the BMC, then HTTP to an address only the BMC can reach (the AMC). Also accepts `targets` | `AmcRedfishEndpointPlugin`, `AmcRedfishInventoryPlugin`, `AmcRedfishDiagPlugin`, `AmcRedfishEventLogPlugin` |
| `AmcInBandConnectionManager` | SSH to the BMC, then a channel from the BMC to the AMC, then SSH on the AMC | `AmcJournalctlPlugin` |
| `OobRestConnectionManager` | A username and password login, then JSON over HTTPS | No built-in plugin. External plugins can select it |

A plugin that declares `RedfishConnectionManager` uses `RedfishSshProxyConnectionManager` when the config has the proxy block and no direct Redfish block. `AmcJournalctlPlugin` tries `AmcInBandConnectionManager` first. If that tunnel does not connect and `amc_password` is set, it opens `AmcShellHopConnectionManager` with the same block. The hop runs `ssh` on the BMC and needs the AMC password. A private key is enough for the tunnel and is not enough for the hop.

## Redfish plugins

### Redfish OEM diagnostic logs

`show-redfish-oem-allowable` prints the type names a LogService allows. See [CLI usage](cli.md#show-redfish-oem-allowable). Paste that list into `oem_diagnostic_types_allowable`, and put the types to collect in `oem_diagnostic_types`. The sample is [examples/plugin_config_redfish_oem_diag.json](../examples/plugin_config_redfish_oem_diag.json).

- `log_service_path` is the LogService path. The system id (`1` in the example) has to match the BMC.
- `oem_diagnostic_types_allowable` is the full set the BMC supports.
- `oem_diagnostic_types` is the subset collected on this run.
- `task_timeout_s` is the per-task limit in seconds.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish_oem_diag.json run-plugins RedfishOemDiagPlugin
```

Archives are written under `<log-path>/scraper_logs_<name>_<timestamp>/redfish_oem_diag_plugin/redfish_oem_diag_collector/`.

### Redfish endpoint

`RedfishEndpointPlugin` GETs the URIs in `collection_args.uris` and checks the JSON when `analysis_args.checks` is set. The same URIs and checks apply to every target. The sample is [examples/plugin_config_redfish_endpoint.json](../examples/plugin_config_redfish_endpoint.json). Multi-target layout is in [Connection examples](connection_examples.md#redfish-multi-target). Per-target files go to `redfish_endpoint_plugin/redfish_endpoint_collector/<target_key>/`. A BMC that cannot be reached is a warning when another target connects.

- `uris`: Redfish paths to GET. Ignored when `discover_tree` is true.
- `discover_tree`: walk links from the service root. [examples/plugin_config_redfish_endpoint_tree.json](../examples/plugin_config_redfish_endpoint_tree.json) stops at depth 2.
- `follow_next_link`: when true, follow `Members@odata.nextLink` and merge the pages. Default is false.
- `max_pages`: page cap when `follow_next_link` is true. Default is 200.
- `checks`: map of URI to expected values. A string is an exact match. Objects can use `anyOf`, `min`, and `max`.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish_endpoint.json run-plugins RedfishEndpointPlugin
```

`AmcRedfishEndpointPlugin` runs the same collection through `RedfishSshProxyConnectionManager`. Pair it with `RedfishEndpointPlugin` to read the BMC on the direct connection and the AMC through the proxy in one run. [examples/plugin_config_amc_redfish.json](../examples/plugin_config_amc_redfish.json) is that AMC set.

### Redfish event log

`RedfishEventLogPlugin` reads every entry under `<log_service_path>/Entries`. Pages use `$skip` until `Members@odata.count` is reached. Entries are stored newest first by `Created`. Critical entries are errors. Warning entries are warnings. Entries that share `Severity` and `MessageId` are reported once, with a count and the newest message.

`AmcRedfishEventLogPlugin` reads the AMC EventLog through the SSH proxy. Both plugins can run in one invocation.

- `log_service_path`: LogService path. Entries are `<log_service_path>/Entries`.
- `max_entries`: keep the newest N entries. Every page is still read.
- `max_pages`: cap on `$skip` pages. Default is 100.
- `clear_logs_after_collection`: POST `LogService.ClearLog` after a successful collection. Default is false.
- `since`: ISO 8601 time. Only entries created at or after it are analyzed.
- `message_id_include`: regexes. An entry is analyzed when `MessageId` matches one of them.
- `message_id_exclude`: regexes. An entry is skipped when `MessageId` matches any of them.

The sample is [examples/plugin_config_redfish_event_log.json](../examples/plugin_config_redfish_event_log.json). Replace `Systems/1` with the system member id on the BMC.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish_event_log.json run-plugins RedfishEventLogPlugin
```

### Firmware comparison

`RedfishInventoryPlugin` and `AmcRedfishInventoryPlugin` compare `FirmwareInventory` across the targets that plugin connected. `analysis_args.compare_firmware` defaults to true. Each member is compared by its `Id`. A missing or empty `Version` is recorded as `N/A`. The warning also records `Status.Health`, `Status.State`, `SoftwareId`, `Updateable`, and `Oem.SVN`. A different version, or a member present on one connected target and absent on another, logs one `FW` warning per component. BMC firmware is not compared with AMC firmware. A target that failed to connect is excluded. One connected target does not warn. Set `compare_firmware` to false to skip the check.

The console summary reports the warning count. Each component is in the analyzer `events.json`, and `result.json` has the summary. Inventory collection writes `redfishinventorydatamodel.json` in the collector directory.

[examples/plugin_config_redfish_inventory.json](../examples/plugin_config_redfish_inventory.json) turns every area on except metrics and compares firmware. Omitted `enabled` keys stay at the profile default, which is on. One connected target does not warn, so firmware comparison needs the multi-target connection.

```sh
node-scraper --connection-config examples/connection_redfish_multi_target.json --plugin-configs examples/plugin_config_redfish_inventory.json run-plugins RedfishInventoryPlugin
```

### BMC and AMC in one file

[examples/plugin_config_redfish.json](../examples/plugin_config_redfish.json) runs the endpoint, inventory, event log, and OEM diagnostic plugins on `RedfishConnectionManager`.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish.json
```

[examples/plugin_config_amc_redfish.json](../examples/plugin_config_amc_redfish.json) runs the AMC copies through `RedfishSshProxyConnectionManager`. [examples/plugin_config_amc_redfish_diag.json](../examples/plugin_config_amc_redfish_diag.json) is the diagnostic dump on its own. Empty `manager_ids` and `system_ids` walk the Managers and Systems collections. `collections` is the manager dump, then an OEM `AllLogs` job.

```sh
node-scraper --connection-config examples/connection_redfish_ssh_proxy.json --plugin-configs examples/plugin_config_amc_redfish.json
```

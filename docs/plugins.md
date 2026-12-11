<!--
Copyright (c) 2026 Advanced Micro Devices, Inc.
-->

# Plugin configs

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

`global_args` is passed to every plugin that accepts those keys. `plugins` maps a plugin name to that plugin's arguments. `result_collators` names collators that run on the results. The CLI adds the TableSummary collator, which prints a table of each plugin's result. Samples live in [examples](https://github.com/amd/node-scraper/tree/development/examples).

| File | What it shows |
| --- | --- |
| [examples/plugin_config_basic.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_basic.json) | Two plugins with analyzer expectations |
| [examples/plugin_config_global_args.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_global_args.json) | Skip sudo for Dmesg and Storage, and turn analysis off |
| [examples/plugin_config_expectations.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_expectations.json) | Analyzer expectations for the common in-band plugins |
| [examples/plugin_config_dmesg_custom.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_dmesg_custom.json) | Extra dmesg patterns and priority overrides |
| [examples/plugin_config_dmesg_os_post_action.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_dmesg_os_post_action.json) | Run `OsPlugin` after an error-level dmesg event |
| [examples/plugin_config_dmesg_generated.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_dmesg_generated.json) | Shape written by `gen-plugin-config --plugins DmesgPlugin` |
| [examples/plugin_config_reference.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_reference.json) | Shape written by `--gen-reference-config` |
| [examples/plugin_config_redfish.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish.json) | BMC Redfish plugins in one run |
| [examples/plugin_config_redfish_endpoint.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_endpoint.json) | Redfish URIs and checks |
| [examples/plugin_config_redfish_endpoint_tree.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_endpoint_tree.json) | Discover the Redfish tree from the service root |
| [examples/plugin_config_redfish_inventory.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_inventory.json) | Inventory areas and firmware comparison |
| [examples/plugin_config_redfish_event_log.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_event_log.json) | Event log window and MessageId filters |
| [examples/plugin_config_redfish_oem_diag.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_oem_diag.json) | OEM diagnostic log types |
| [examples/plugin_config_amc_redfish.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_amc_redfish.json) | AMC Redfish plugins through the BMC SSH proxy |
| [examples/plugin_config_amc_redfish_diag.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_amc_redfish_diag.json) | AMC CollectDiagnosticData jobs |

### Global args

Global args can turn collection or analysis on or off for every plugin in the file. `skip_sudo` is kept only for a collector that defines it. [examples/plugin_config_global_args.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_global_args.json) uses `DmesgPlugin` and `StoragePlugin`, which both accept it.

### Dmesg custom patterns

`error_regex` adds patterns on top of the built-in dmesg checks. `priority_override_rules` changes the priority of a match. See [examples/plugin_config_dmesg_custom.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_dmesg_custom.json).

```sh
node-scraper --plugin-configs=examples/plugin_config_dmesg_custom.json run-plugins DmesgPlugin
```

## Post-action plugins

`post_action_plugins` run after the primary plugins finish, and only when a condition matches. They use the same connection managers as the primary plugins. A post-action plugin cannot enqueue more primary plugins.

The shape is in [examples/plugin_config_dmesg_os_post_action.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_dmesg_os_post_action.json).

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
| `RedfishConnectionManager` | The BMC Redfish API. A `targets` list collects from several BMCs at once | `RedfishEndpointPlugin`, `RedfishInventoryPlugin`, `RedfishOemDiagPlugin`, `LogServicesPlugin`, `RedfishEventLogPlugin`, `BmcRedfishSensorPlugin` |
| `RedfishConnectionManager` | The BMC shell on SSH port 22, using the same host and credentials. There is no separate JSON key. When this block is absent, the `ssh` section of a single-target `RedfishSshProxyConnectionManager` block supplies the BMC login. A `targets` list with no top-level `host` does not open this shell | `BmcJournalctlPlugin`, `OobBmcArchivePlugin`, `OobCperPlugin`, `OobGenericCollectionPlugin` |
| `RedfishSshProxyConnectionManager` | SSH to the BMC, then HTTP to an address only the BMC can reach (the AMC). Also accepts `targets` | The AMC plugins below when `AmcRedfishSshProxyConnectionManager` is absent. Direct Redfish plugins when `RedfishConnectionManager` is absent |
| `AmcRedfishSshProxyConnectionManager` | The same SSH proxy under its own key, so one run can hold two proxy blocks | `AmcRedfishEndpointPlugin`, `AmcRedfishInventoryPlugin`, `AmcRedfishDiagPlugin`, `AmcRedfishEventLogPlugin`, `AmcRedfishSensorPlugin` |
| `AmcInBandConnectionManager` | SSH to the BMC, then a channel from the BMC to the AMC, then SSH on the AMC | `AmcJournalctlPlugin`, `AmcOobGenericCollectionPlugin` |
| `OobRestConnectionManager` | A username and password login, then JSON over HTTPS | No built-in plugin. External plugins can select it |

A plugin that declares `RedfishConnectionManager` uses `RedfishSshProxyConnectionManager` when the config has the proxy block and no direct Redfish block. A plugin that declares `AmcRedfishSshProxyConnectionManager` uses `RedfishSshProxyConnectionManager` when the config has that block and no `AmcRedfishSshProxyConnectionManager` block. `AmcJournalctlPlugin` and `AmcOobGenericCollectionPlugin` try `AmcInBandConnectionManager` first. If that tunnel does not connect and `amc_password` is set, it opens `AmcShellHopConnectionManager` with the same block. The hop runs `ssh` on the BMC and needs the AMC password. A private key is enough for the tunnel and is not enough for the hop.

## Redfish plugins

### Redfish OEM diagnostic logs

Set `oem_diagnostic_types_allowable` to the full set of types the BMC supports, and `oem_diagnostic_types` to the subset to collect. The sample is [examples/plugin_config_redfish_oem_diag.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_oem_diag.json).

- `log_service_path` is the LogService path. The system id (`1` in the example) has to match the BMC.
- `oem_diagnostic_types_allowable` is the full set the BMC supports.
- `oem_diagnostic_types` is the subset collected on this run.
- `task_timeout_s` is the per-task limit in seconds.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish_oem_diag.json run-plugins RedfishOemDiagPlugin
```

Archives are written under `<log-path>/scraper_logs_<name>_<timestamp>/redfish_oem_diag_plugin/redfish_oem_diag_collector/`.

### Redfish endpoint

`RedfishEndpointPlugin` GETs the URIs in `collection_args.uris` and checks the JSON when `analysis_args.checks` is set. The same URIs and checks apply to every target. The sample is [examples/plugin_config_redfish_endpoint.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_endpoint.json). Multi-target layout is in [Connection examples](connection_examples.md#redfish-multi-target). Per-target files go to `redfish_endpoint_plugin/redfish_endpoint_collector/<target_key>/`. A BMC that cannot be reached is a warning when another target connects.

- `uris`: Redfish paths to GET. Ignored when `discover_tree` is true.
- `discover_tree`: walk links from the service root. [examples/plugin_config_redfish_endpoint_tree.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_endpoint_tree.json) stops at depth 2.
- `follow_next_link`: when true, follow `Members@odata.nextLink` and merge the pages. Default is false.
- `max_pages`: page cap when `follow_next_link` is true. Default is 200.
- `checks`: map of URI to expected values. A string is an exact match. Objects can use `anyOf`, `min`, and `max`.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish_endpoint.json run-plugins RedfishEndpointPlugin
```

`AmcRedfishEndpointPlugin` runs the same collection through `AmcRedfishSshProxyConnectionManager`, or `RedfishSshProxyConnectionManager` when that block is absent. Pair it with `RedfishEndpointPlugin` to read the BMC on the direct connection and the AMC through the proxy in one run. [examples/plugin_config_amc_redfish.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_amc_redfish.json) is that AMC set.

### Redfish LogServices

`LogServicesPlugin` discovers LogServices below Redfish `Systems` and `Managers`. It collects every discovered service by default, including the `PostCodes` service used by Helios-P/R. Every selected Entries collection is paged with `$skip`, and each raw page is preserved as an artifact. Use `service_selectors` to limit collection by service `Id`.

PostCode `MessageArgs` are exposed as boot count, time offset, and raw PostCode. The raw argument list is retained and the code is not decoded. An entry that fails validation is skipped and counted, and the rest of its service is kept. Analysis checks collection completeness only. ERROR means no service was collected, a service named in `required_non_empty_service_ids` is empty, or a pattern in `required_non_empty_service_ids` matches no collected service. WARNING means an incomplete read, incomplete discovery, an unmatched selector, or a failed service.

- `service_selectors`: case-insensitive glob patterns matched against LogService `Id`. Defaults to `["*"]`. An empty list skips discovery.
- `service_paths`: explicit LogService paths collected in addition to discovery matches.
- `max_entries`: retain the newest N typed entries per service after reading all pages.
- `max_pages`: cap on `$skip` pages per service. Default is 100.
- `max_reference_reads`: cap on single-entry GETs per service when an Entries collection lists only references. Default is 1000. Those GETs are not saved as artifacts.
- `required_non_empty_service_ids` (analysis args): case-insensitive glob patterns. A matching service that holds zero entries is an error, and so is a pattern that matches no collected service.

### Redfish sensors

`BmcRedfishSensorPlugin` reads the `Sensors` collection of every chassis over `RedfishConnectionManager`. `AmcRedfishSensorPlugin` reads the same collections through `AmcRedfishSshProxyConnectionManager`, or `RedfishSshProxyConnectionManager` when that block is absent. Both plugins can run in one invocation.

With no `uris`, each chassis is discovered and its `Sensors` link is read. `use_expand` requests the members in one response and falls back to reading each member when the expanded request fails. `uris` skips discovery and reads only those sensor URIs. Each URI has to be a sensor path, `/redfish/v1/Chassis/<Id>/Sensors/<Id>`.

Analysis checks every collected sensor when `expected_sensors` is empty. When it is set, only those sensors are checked, and a sensor that was not collected is reported as missing. A reading at or beyond a threshold the BMC reports is a warning for a caution threshold and an error for a critical or fatal one. `user_thresholds` adds a reading range per sensor URI, with an inclusive `min`, `max`, or both, and a reading outside it is an error.

- `uris`: sensor URIs to read directly. Empty discovers every chassis Sensors collection.
- `use_expand`: request each collection with `$expand`. Default is true.
- `member_timeout_seconds`: timeout in seconds for each sensor read when a collection is not expanded. Default is 5.
- `max_pages`: cap on pages per collection. Default is 100.
- `expected_sensors` (analysis args): sensor URIs to check. Empty checks every collected sensor.
- `user_thresholds` (analysis args): reading limits keyed by sensor URI, each with `min`, `max`, or both.

```sh
node-scraper --connection-config examples/connection_redfish.json run-plugins BmcRedfishSensorPlugin
```

### Redfish event log

`RedfishEventLogPlugin` reads every entry under `<log_service_path>/Entries`. Pages use `$skip` until `Members@odata.count` is reached. Entries are stored newest first by `Created`. Critical entries are errors. Warning entries are warnings. Entries that share `Severity` and `MessageId` are reported once, with a count and the newest message.

`AmcRedfishEventLogPlugin` reads the AMC EventLog through the SSH proxy. Both plugins can run in one invocation.

Use `RedfishEventLogPlugin` when EventLog severity analysis is required. Do not enable it with `LogServicesPlugin` for the same EventLog because that duplicates collection.

- `log_service_path`: LogService path. Entries are `<log_service_path>/Entries`.
- `max_entries`: keep the newest N entries. Every page is still read.
- `max_pages`: cap on `$skip` pages. Default is 100.
- `clear_logs_after_collection`: POST `LogService.ClearLog` after a successful collection. Default is false.
- `since`: ISO 8601 time. Only entries created at or after it are analyzed.
- `message_id_include`: regexes. An entry is analyzed when `MessageId` matches one of them.
- `message_id_exclude`: regexes. An entry is skipped when `MessageId` matches any of them.

The sample is [examples/plugin_config_redfish_event_log.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_event_log.json). Replace `Systems/1` with the system member id on the BMC.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish_event_log.json run-plugins RedfishEventLogPlugin
```

### Firmware comparison

`RedfishInventoryPlugin` and `AmcRedfishInventoryPlugin` compare `FirmwareInventory` across the targets that plugin connected. `analysis_args.compare_firmware` defaults to true. Each member is compared by its `Id`. A missing or empty `Version` is recorded as `N/A`. The warning also records `Status.Health`, `Status.State`, `SoftwareId`, `Updateable`, and `Oem.SVN`. A different version, or a member present on one connected target and absent on another, logs one `FW` warning per component. BMC firmware is not compared with AMC firmware. A target that failed to connect is excluded. One connected target does not warn. Set `compare_firmware` to false to skip the check.

The console summary reports the warning count. Each component is in the analyzer `events.json`, and `result.json` has the summary. Inventory collection writes `redfishinventorydatamodel.json` in the collector directory.

[examples/plugin_config_redfish_inventory.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish_inventory.json) turns every area on except metrics and compares firmware. Omitted `enabled` keys stay at the profile default, which is on. One connected target does not warn, so firmware comparison needs the multi-target connection.

```sh
node-scraper --connection-config examples/connection_redfish_multi_target.json --plugin-configs examples/plugin_config_redfish_inventory.json run-plugins RedfishInventoryPlugin
```

### BMC and AMC in one file

[examples/plugin_config_redfish.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_redfish.json) runs the endpoint, inventory, event log, and OEM diagnostic plugins on `RedfishConnectionManager`.

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish.json
```

[examples/plugin_config_amc_redfish.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_amc_redfish.json) runs the AMC copies through `AmcRedfishSshProxyConnectionManager`, or `RedfishSshProxyConnectionManager` when that block is absent. [examples/plugin_config_amc_redfish_diag.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_amc_redfish_diag.json) is the diagnostic dump on its own. Empty `manager_ids` and `system_ids` walk the Managers and Systems collections. `collections` is the manager dump, then an OEM `AllLogs` job.

```sh
node-scraper --connection-config examples/connection_redfish_ssh_proxy.json --plugin-configs examples/plugin_config_amc_redfish.json
```

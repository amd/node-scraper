<!--
Copyright (c) 2026 Advanced Micro Devices, Inc.
-->

# Plugins

Plugins are grouped by the part of the system they debug. Find the area you are looking at, run the plugins listed for it, and use the connection that area needs. The sections after the groups explain how to run plugins, control collection and analysis, and use plugin config files. Field-level details for every plugin are in the [plugin reference](PLUGIN_DOC.md).

## Where to start

| What you are debugging | Plugin group | How Node Scraper reaches it |
| --- | --- | --- |
| The BMC: hardware inventory, event log, FRU data, diagnostic logs, journal | [BMC and Redfish plugins](#bmc-and-redfish-plugins) | `RedfishConnectionManager`, or SSH to the BMC |
| The AMC behind the BMC | [AMC plugins](#amc-plugins) | `RedfishSshProxyConnectionManager` or `AmcInBandConnectionManager` |
| The node itself: GPUs, memory, storage, OS, kernel, logs | [Host plugins](#host-plugins) | `InBandConnectionManager`, locally or over SSH |
| Node network adapters, RDMA, and fabric | [Node networking plugins](#node-networking-plugins) | `InBandConnectionManager` |
| Network switches | [Switch plugins](#switch-plugins) | `InBandConnectionManager` pointed at the switch |

Connection files for each manager are in [Connection examples](connection_examples.md). One connection file can set several managers, so a single run can mix groups. The sample with every manager set is `examples/connection_all.json`.

## BMC and Redfish plugins

These plugins talk to the BMC, not to the host operating system. Use them to check hardware health, firmware, and logs that the BMC reports. For configuration details, sample files, and multi-BMC runs, see the Redfish section in [Plugin configs](plugins.md#redfish-plugins).

### Redfish on the BMC

| Plugin | What it does |
| --- | --- |
| `RedfishEndpointPlugin` | GETs the Redfish URIs you list, or walks the tree from the service root, and checks the JSON values |
| `RedfishInventoryPlugin` | Collects chassis, manager, system, and firmware inventory, and compares firmware versions across BMCs |
| `RedfishEventLogPlugin` | Reads the BMC event log and reports Critical and Warning entries |
| `RedfishOemDiagPlugin` | Collects OEM diagnostic log bundles with `CollectDiagnosticData` |
| `BmcFruPlugin` | Reads FRU and assembly data and flags blank, missing, mismatched, corrupted, and duplicate fields |
| `BmcRedfishSensorPlugin` | Reads every chassis `Sensors` collection, or the sensor URIs you list, and checks the readings against the BMC thresholds and any limits you set |
| `ServiceabilityPluginMI3XX` | Reads the BMC event log and CPER attachments for MI3XX systems and builds AFID events and service recommendations |
| `Mi4xxServiceabilityPlugin` | Builds AFID events and service recommendations from the BMC event log for MI4xx systems |

```sh
node-scraper --connection-config examples/connection_redfish.json --plugin-configs examples/plugin_config_redfish.json
```

### BMC shell over SSH

| Plugin | What it does |
| --- | --- |
| `BmcJournalctlPlugin` | Runs `journalctl` on the BMC and reports priority 0 to 3 entries as errors and priority 4 as warnings |
| `OobBmcArchivePlugin` | Archives the BMC paths you list with `tar` |
| `OobCperPlugin` | Copies CPER files from the BMC and from the AMC behind it |
| `OobGenericCollectionPlugin` | Runs the commands you list on the BMC and checks the results |

### AMC plugins

The AMC is reached through the BMC. The AMC Redfish plugins run the same collection as their BMC versions, through the BMC SSH proxy. Run a BMC plugin and its AMC copy in one invocation to compare both sides.

| Plugin | What it does |
| --- | --- |
| `AmcRedfishEndpointPlugin` | Same as `RedfishEndpointPlugin`, through the BMC SSH proxy |
| `AmcRedfishInventoryPlugin` | Same as `RedfishInventoryPlugin`, through the BMC SSH proxy |
| `AmcRedfishEventLogPlugin` | Same as `RedfishEventLogPlugin`, through the BMC SSH proxy |
| `AmcRedfishSensorPlugin` | Same as `BmcRedfishSensorPlugin`, through the BMC SSH proxy |
| `AmcRedfishDiagPlugin` | Collects manager and system diagnostic bundles, and scans the dmesg and journal files in them for errors |
| `AmcJournalctlPlugin` | Runs `journalctl` on the AMC over two-hop SSH, BMC then AMC |
| `OobAmcArchivePlugin` | Archives the AMC paths you list with `tar` |

```sh
node-scraper --connection-config examples/connection_redfish_ssh_proxy.json --plugin-configs examples/plugin_config_amc_redfish.json
```

## Host plugins

These plugins run on the node's operating system, either locally or over SSH. Run them without a connection file to check the machine Node Scraper is installed on, or add `--connection-config` to reach a remote host. To run every registered in-band plugin with defaults, use the `AllIbPlugins` config.

```sh
node-scraper run-plugins AmdSmiPlugin DmesgPlugin PciePlugin
node-scraper --connection-config examples/connection_inband.json run-plugins AmdSmiPlugin DmesgPlugin PciePlugin
```

### GPUs and PCIe

| Plugin | What it does |
| --- | --- |
| `AmdSmiPlugin` | Collects `amd-smi` data such as firmware, partition modes, XGMI links, RAS, and processes, and checks expected values |
| `AmdSmiFlavorPlugin` | Same as `AmdSmiPlugin`, and detects the driver flavor (virtualization host, guest VF, or bare metal) to pick matching commands |
| `RocmPlugin` | Collects the ROCm version and install details |
| `DkmsPlugin` | Collects `dkms` status and version |
| `KernelModulePlugin` | Collects loaded kernel modules and `amdgpu` module information |
| `DeviceEnumerationPlugin` | Counts CPUs, GPUs, and virtual functions |
| `PciePlugin` | Collects PCIe link speed, width, and config space, and checks for AER errors |

### CPU, memory, and storage

| Plugin | What it does |
| --- | --- |
| `MemoryPlugin` | Collects installed and free memory and NUMA layout, and checks minimums |
| `DimmPlugin` | Collects DIMM details from `dmidecode` |
| `StoragePlugin` | Collects filesystem usage and checks free space |
| `NvmePlugin` | Collects NVMe SMART and error logs and checks the media error count |
| `ProcessPlugin` | Samples the top processes by CPU use and checks total CPU usage |

### OS, kernel, and firmware settings

| Plugin | What it does |
| --- | --- |
| `OsPlugin` | Collects the OS version and load average |
| `KernelPlugin` | Collects the kernel version and NUMA balancing setting |
| `CmdlinePlugin` | Collects the kernel command line and checks required and banned parameters |
| `SysctlPlugin` | Collects `sysctl` values and checks the ones you set |
| `SysSettingsPlugin` | Reads the sysfs paths you list and checks their values |
| `BiosPlugin` | Collects the BIOS version, server vendor, and model |
| `PackagePlugin` | Collects installed package versions |
| `UptimePlugin` | Collects system uptime |

### Logs

| Plugin | What it does |
| --- | --- |
| `DmesgPlugin` | Collects the kernel log and matches built-in patterns for GPU, PCIe, RAS, and MCE errors |
| `DmesgTriagePlugin` | Follow-up collection for hung tasks: when the kernel log shows a blocked-task message, collects KFD queue state and backtraces for processes with open KFD file descriptors |
| `JournalPlugin` | Collects the system journal and reports entries at or above a priority |
| `SyslogPlugin` | Collects `/var/log/syslog` or `/var/log/messages` |
| `RegexSearchPlugin` | Searches your regexes against a log file or directory passed with `--data`. It does not collect |
| `GenericCollectionPlugin` | Runs the commands you list on the host and checks the results |

## Node networking plugins

These plugins collect the node's own network adapters and fabric. They run in-band, like the host plugins.

| Plugin | What it does |
| --- | --- |
| `NetworkPlugin` | Collects interfaces, routes, LLDP neighbors, and `ethtool` data, with an optional `ping`, `wget`, or `curl` probe |
| `NicPlugin` | Collects NIC health, link, QoS, and firmware data with the Broadcom (`niccli`, `bcmcli`) and `nicctl` tools |
| `RdmaPlugin` | Collects RDMA links and statistics |
| `FabricsPlugin` | Collects InfiniBand and RDMA fabric configuration |

```sh
node-scraper run-plugins NetworkPlugin NicPlugin RdmaPlugin
```

## Switch plugins

Switch plugins are in-band plugins that run `show` commands on a switch. Set the `InBandConnectionManager` SSH host and credentials to the switch instead of a compute node, then name the plugin that matches the switch.

| Plugin | What it does |
| --- | --- |
| `ScaleOutAristaPlugin` | Collects Arista interface counters, errors, flow control, QoS, and LLDP data, and checks port bandwidth |
| `ScaleOutDellPlugin` | Collects Dell SONiC interface counters, FEC, transceiver, flow control, and QoS data, and checks port speed |
| `ScaleUpSonicPlugin` | Collects scale-up SONiC interface status, counters, FEC, LLDP, and queue data, and checks port speed |

```sh
node-scraper --connection-config my_switch_connection.json run-plugins ScaleOutAristaPlugin
```

Here `my_switch_connection.json` is a copy of `examples/connection_inband.json` with the SSH host set to the switch.

## Running plugins from the command line

Name a plugin after `run-plugins`, then its flags. Repeat for additional plugins.

To see all options for a specific plugin:

```sh
node-scraper run-plugins <PluginName> -h
```

For example:

```text
usage: node-scraper run-plugins BiosPlugin [-h] [--collection {True,False}] [--analysis {True,False}]
                                            [--system-interaction-level STRING]
                                            [--data STRING] [--exp-bios-version [STRING ...]]
                                            [--regex-match {True,False}]

options:
  -h, --help            show this help message and exit
  --collection {True,False}
  --analysis {True,False}
  --system-interaction-level STRING
  --data STRING
  --exp-bios-version [STRING ...]
  --regex-match {True,False}
```

### Run one plugin

```sh
node-scraper run-plugins BiosPlugin --exp-bios-version TestBios123
```

### Run several plugins

Flags after a plugin name belong to that plugin:

```sh
node-scraper run-plugins BiosPlugin --exp-bios-version TestBios123 RocmPlugin --exp-rocm TestRocm123
```

### Run with defaults only

```sh
node-scraper run-plugins BiosPlugin RocmPlugin
```

### Combine a built-in config with extra plugins

```sh
node-scraper --plugin-configs=NodeStatus run-plugins PciePlugin
```

This runs all the plugins from the `NodeStatus` config, plus `PciePlugin`.

### Run every registered in-band plugin

Use the `AllIbPlugins` built-in config to run all registered in-band plugins with default arguments:

```sh
node-scraper --plugin-configs=AllIbPlugins
```

### Control collection and analysis separately

Collection and analysis both run unless you turn one off:

```sh
# Skip analysis, only collect data
node-scraper run-plugins BiosPlugin --analysis False

# Skip collection, only analyze a previously saved log
node-scraper run-plugins DmesgPlugin --data ./dmesg.log --collection False
```

## Using a plugin config JSON file

Instead of passing plugin names and flags on the command line, you can define everything in a JSON file and pass it with `--plugin-configs`. This is useful for repeatable runs or complex configurations. For the full reference on plugin config structure, available options, and per-plugin arguments, see [Plugin configs](plugins.md).

A basic plugin config (`plugin_config_basic.json`):

```json
{
  "global_args": {},
  "plugins": {
    "BiosPlugin": {
      "analysis_args": {
        "exp_bios_version": "TestBios123"
      }
    },
    "RocmPlugin": {
      "analysis_args": {
        "exp_rocm": "TestRocm123"
      }
    }
  },
  "result_collators": {}
}
```

Run it:

```sh
node-scraper --plugin-configs=plugin_config_basic.json
```

A more advanced config with custom dmesg error patterns (`plugin_config_dmesg_custom.json`):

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

More plugin config examples are in the [examples/](https://github.com/amd/node-scraper/tree/development/examples) directory.

## Generating plugin configs

Use `gen-plugin-config` to generate a starter plugin config JSON for one or more plugins. Arguments with defaults are filled in; arguments without defaults are set to `null`.

```sh
node-scraper gen-plugin-config --plugins DmesgPlugin
```

Example output:

```text
Building config for plugins: ['DmesgPlugin']
Config saved to: ./scraper_logs_<timestamp>/plugin_config.json
```

The generated JSON contains all collection and analysis arguments with their defaults:

```json
{
  "global_args": {},
  "plugins": {
    "DmesgPlugin": {
      "collection": true,
      "analysis": true,
      "system_interaction_level": "INTERACTIVE",
      "data": null,
      "collection_args": {
        "html_view": false,
        "collect_rotated_logs": false,
        "skip_sudo": false,
        "log_dmesg_data": true
      },
      "analysis_args": {
        "analysis_range_start": null,
        "analysis_range_end": null,
        "check_unknown_dmesg_errors": true,
        "exclude_category": null,
        "interval_to_collapse_event": 60,
        "num_timestamps": 3,
        "error_regex": null,
        "priority_override_rules": null,
        "mce_threshold": null,
        "ignore_match_rules": null
      }
    }
  },
  "result_collators": {},
  "post_action_plugins": [],
  "name": "plugin_config",
  "desc": "Auto generated config"
}
```

The shape of that file is also shown in [examples/plugin_config_dmesg_generated.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_dmesg_generated.json).

### Generate a reference config from the current system

`--gen-reference-config` captures the current system's values (BIOS version, OS, etc.) and writes them as expected values in `./reference_config.json`. You can then use this config on other hosts to check whether they match:

```sh
node-scraper --gen-reference-config run-plugins BiosPlugin OsPlugin
```

A sample of that output is [examples/plugin_config_reference.json](https://github.com/amd/node-scraper/blob/development/examples/plugin_config_reference.json). Reuse a generated file on another host:

```sh
node-scraper --plugin-configs=examples/plugin_config_reference.json
```

### Build a reference config from a previous run

```sh
node-scraper gen-plugin-config --gen-reference-config-from-logs scraper_logs_example/ --output-path custom_output_dir
```

This reads the data models from a previous run and writes `custom_output_dir/reference_config.json`.

<!--
Copyright (c) 2026 Advanced Micro Devices, Inc.
-->

# Connection examples

Pass one JSON file with `--connection-config`. Each top-level key is a connection manager class name. A key that is not a registered manager is skipped. Which plugin uses which key is in [Plugins](plugins.md#connections).

The files are in [examples](../examples). Replace `placeholder` and the example host names before use. Use `password` or `key_filename`, not both, unless you intend a specific fallback.

| File | Connection |
| --- | --- |
| [examples/connection_inband.json](../examples/connection_inband.json) | Host SSH |
| [examples/connection_redfish.json](../examples/connection_redfish.json) | One BMC over Redfish, and the BMC shell |
| [examples/connection_redfish_multi_target.json](../examples/connection_redfish_multi_target.json) | Several BMCs over Redfish |
| [examples/connection_redfish_ssh_proxy.json](../examples/connection_redfish_ssh_proxy.json) | BMC SSH, then Redfish on the AMC |
| [examples/connection_redfish_ssh_proxy_multi_target.json](../examples/connection_redfish_ssh_proxy_multi_target.json) | Several BMCs, each with its own AMC Redfish target |
| [examples/connection_amc_tunnel.json](../examples/connection_amc_tunnel.json) | BMC to AMC shell through a forwarding tunnel |
| [examples/connection_amc_shell_hop.json](../examples/connection_amc_shell_hop.json) | Same tunnel, with the shell hop available as fallback |
| [examples/connection_amc_shell_hop_only.json](../examples/connection_amc_shell_hop_only.json) | Shell hop selected by class name |
| [examples/connection_oob_rest.json](../examples/connection_oob_rest.json) | Generic REST login |
| [examples/connection_all.json](../examples/connection_all.json) | Every manager in one file |

## In-band SSH

`InBandConnectionManager` is the host shell. With `--sys-location REMOTE` the fields in [examples/connection_inband.json](../examples/connection_inband.json) open SSH. With `--sys-location LOCAL` the host shell is local and this block is optional. Password auth uses `password` in place of `key_filename`.

Set `allow_unknown_hosts` to true to connect to a host whose key is not in `known_hosts`. It defaults to false. Paramiko logs a warning and does not save the key. A host whose key has changed still fails. The same field works inside the nested `bmc_ssh` and `ssh` blocks.

## Redfish, one BMC

`RedfishConnectionManager` is the direct BMC Redfish session. See [examples/connection_redfish.json](../examples/connection_redfish.json).

`api_root` defaults to `redfish/v1`. Set `verify_ssl` to false for a BMC certificate that is not signed by a public CA. `use_session_auth` defaults to true.

## BMC shell

`BmcJournalctlPlugin`, `OobBmcArchivePlugin`, and `OobGenericCollectionPlugin` SSH to the BMC. They read the `RedfishConnectionManager` block and connect on SSH port 22 with that host, username, and password. Do not add an `OobSshConnectionManager` key.

Set `allow_unknown_hosts` to true in the `RedfishConnectionManager` block to let these plugins connect to a BMC whose SSH host key is not in `known_hosts`. Redfish HTTP requests ignore it.

[examples/connection_redfish.json](../examples/connection_redfish.json) is enough. If the block is multi-target and has no top-level `host`, these plugins do not run. Add a top-level `host` when they should still open one BMC shell. [examples/connection_all.json](../examples/connection_all.json) does that.

## Redfish multi-target

A `targets` list collects from each BMC at the same time. In-band plugins stay on `InBandConnectionManager`. `max_workers` defaults to the target count and is capped at 32. `target_key` is the result directory name. If it is omitted, the host string is used. Each target accepts the same fields as the single-BMC block, plus `target_key`. See [examples/connection_redfish_multi_target.json](../examples/connection_redfish_multi_target.json).

Per-target results are written to `<plugin>/<collector>/<target_key>/`. A single target stays in `<plugin>/<collector>/`. A connect failure stays on the connection result. The plugin result covers the targets that connected. The run fails when every target fails to connect or analysis reports an error.

## BMC SSH proxy to AMC Redfish

`RedfishSshProxyConnectionManager` SSHes to the BMC and requests Redfish from an address the BMC can reach. For an AMC that is the address on the BMC's internal link. `host` is that address, not the BMC name. The BMC login is the nested `ssh` object. `use_https` defaults to false and `port` defaults to 80 because the internal link is plain HTTP.

`AmcRedfishEndpointPlugin`, `AmcRedfishInventoryPlugin`, `AmcRedfishDiagPlugin`, and `AmcRedfishEventLogPlugin` use this manager. A direct Redfish plugin uses it only when `RedfishConnectionManager` is absent and this block is present.

One BMC: [examples/connection_redfish_ssh_proxy.json](../examples/connection_redfish_ssh_proxy.json). Several BMCs, each with its own `ssh` block and AMC `host`: [examples/connection_redfish_ssh_proxy_multi_target.json](../examples/connection_redfish_ssh_proxy_multi_target.json).

## BMC to AMC shell, tunnel

`AmcInBandConnectionManager` SSHes to the BMC, opens a byte stream from the BMC to the AMC, then SSHes over that stream. `AmcJournalctlPlugin` uses this manager. `amc_host` defaults to `192.168.31.1` and `amc_port` defaults to 22. Set `amc_password` or `amc_key_filename`.

`channel_mode` chooses how the BMC reaches the AMC:

| Value | Behavior |
| --- | --- |
| `auto` | Try SSH port forwarding. If the BMC prohibits it, run `exec_relay_cmd` on the BMC. This is the default. |
| `direct-tcpip` | SSH port forwarding only. |
| `exec` | Run `exec_relay_cmd` on the BMC and relay its stdin and stdout. The default command is `socat - TCP:{host}:{port}`. The template must contain `{host}` and `{port}`. |

[examples/connection_amc_tunnel.json](../examples/connection_amc_tunnel.json) forces the forwarding tunnel and authenticates to the AMC with a key.

```sh
node-scraper --sys-location REMOTE --sys-name remote-host.example.com --connection-config examples/connection_amc_tunnel.json run-plugins AmcJournalctlPlugin
```

## BMC to AMC shell, hop

The shell hop is a second path, not a second JSON key for `AmcJournalctlPlugin`. If the tunnel does not connect and `amc_password` is set, that plugin opens `AmcShellHopConnectionManager` with the same block. The hop SSHes to the BMC and then runs `ssh` from the BMC shell to the AMC. The BMC client prompts for the AMC password, so `amc_key_filename` alone cannot complete the hop.

`channel_mode` still applies to the tunnel attempt. `auto` tries forwarding and then the exec relay before the hop runs. That file is [examples/connection_amc_shell_hop.json](../examples/connection_amc_shell_hop.json).

A plugin whose connection type is `AmcShellHopConnectionManager` looks up that class name instead. See [examples/connection_amc_shell_hop_only.json](../examples/connection_amc_shell_hop_only.json).

## Generic out-of-band REST

`OobRestConnectionManager` logs in with a username and password POST, then reads JSON over HTTPS. No built-in plugin uses it. An external plugin can set it as its connection type. `login_payload_extra` is merged into the login body. `verify_ssl` defaults to false. See [examples/connection_oob_rest.json](../examples/connection_oob_rest.json).

## Every connection in one file

[examples/connection_all.json](../examples/connection_all.json) registers every manager. Redfish plugins use the `targets` list. `host` on `RedfishConnectionManager` keeps `BmcJournalctlPlugin` and the other BMC-shell plugins on one BMC, because a targets-only block does not open that shell. AMC Redfish plugins use `RedfishSshProxyConnectionManager`. `AmcJournalctlPlugin` uses `AmcInBandConnectionManager` and can fall back to the shell hop because `amc_password` is set.

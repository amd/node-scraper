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
import re
from typing import Dict, List, Optional, Tuple

from pydantic import ValidationError

from nodescraper.base import InBandDataCollector
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus, OSFamily
from nodescraper.models import TaskResult
from nodescraper.utils import get_exception_traceback, shell_quote

from .collector_args import NetworkCollectorArgs
from .ethtool_vendor import (
    VENDOR_PREFIX_MAP,
    EthtoolStatistics,
    VendorEthtoolStatisticsModel,
    extract_queue_counters,
)
from .networkdata import (
    EthtoolFecStatistics,
    EthtoolInfo,
    IpAddress,
    Neighbor,
    NetworkDataModel,
    NetworkInterface,
    Route,
    RoutingRule,
)


class NetworkCollector(InBandDataCollector[NetworkDataModel, NetworkCollectorArgs]):
    """Collect network configuration details using ip command"""

    DATA_MODEL = NetworkDataModel
    CMD_ADDR = "ip addr show"
    CMD_LINK = "ip link show"
    CMD_ROUTE = "ip route show"
    CMD_RULE = "ip rule show"
    CMD_NEIGHBOR = "ip neighbor show"
    CMD_ETHTOOL_TEMPLATE = "ethtool {interface}"
    CMD_ETHTOOL_S_TEMPLATE = "ethtool -S {interface}"
    CMD_ETHTOOL_I_TEMPLATE = "ethtool -i {interface}"
    CMD_ETHTOOL_M_TEMPLATE = "ethtool -m {interface}"
    CMD_ETHTOOL_G_TEMPLATE = "ethtool -g {interface}"
    CMD_ETHTOOL_FEC_TEMPLATE = "ethtool -I --show-fec {interface}"
    CMD_ETHTOOL_FEC_NO_STATS_TEMPLATE = "ethtool --show-fec {interface}"
    CMD_PING = "ping"
    CMD_WGET = "wget"
    CMD_CURL = "curl"

    # LLDP commands
    CMD_LLDPCLI_NEIGHBOR = "lldpcli show neighbor"
    CMD_LLDPCTL = "lldpctl"

    def _parse_ip_addr(self, output: str) -> List[NetworkInterface]:
        """Parse 'ip addr show' output into NetworkInterface objects.

        Args:
            output: Raw output from 'ip addr show' command

        Returns:
            List of NetworkInterface objects
        """
        interfaces = {}
        current_interface = None

        for line in output.splitlines():
            # Check if this is an interface header line
            # Format: 1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN ...
            if re.match(r"^\d+:", line):
                parts = line.split()

                # Extract interface index and name
                idx_str = parts[0].rstrip(":")
                try:
                    index = int(idx_str)
                except ValueError:
                    index = None

                ifname = parts[1].rstrip(":")
                current_interface = ifname

                # Extract flags
                flags: List[str] = []
                if "<" in line:
                    flag_match = re.search(r"<([^>]+)>", line)
                    if flag_match:
                        flags = flag_match.group(1).split(",")

                # Extract other attributes
                mtu = None
                qdisc = None
                state = None

                # Known keyword-value pairs
                keyword_value_pairs = ["mtu", "qdisc", "state"]

                for i, part in enumerate(parts):
                    if part in keyword_value_pairs and i + 1 < len(parts):
                        if part == "mtu":
                            try:
                                mtu = int(parts[i + 1])
                            except ValueError:
                                pass
                        elif part == "qdisc":
                            qdisc = parts[i + 1]
                        elif part == "state":
                            state = parts[i + 1]

                interfaces[ifname] = NetworkInterface(
                    name=ifname,
                    index=index,
                    state=state,
                    mtu=mtu,
                    qdisc=qdisc,
                    flags=flags,
                )

            # Check if this is a link line (contains MAC address)
            # Format:     link/ether 00:40:a6:96:d7:5a brd ff:ff:ff:ff:ff:ff
            elif "link/" in line and current_interface:
                parts = line.split()
                if "link/ether" in parts:
                    idx = parts.index("link/ether")
                    if idx + 1 < len(parts):
                        interfaces[current_interface].mac_address = parts[idx + 1]
                elif "link/loopback" in parts:
                    # Loopback interface
                    if len(parts) > 1:
                        interfaces[current_interface].mac_address = parts[1]

            # Check if this is an inet/inet6 address line
            # Format:     inet 10.228.152.67/22 brd 10.228.155.255 scope global noprefixroute enp129s0
            elif any(x in line for x in ["inet ", "inet6 "]) and current_interface:
                parts = line.split()

                # Parse the IP address
                family = None
                address = None
                prefix_len = None
                scope = None
                broadcast = None

                for i, part in enumerate(parts):
                    if part in ["inet", "inet6"]:
                        family = part
                        if i + 1 < len(parts):
                            addr_part = parts[i + 1]
                            if "/" in addr_part:
                                address, prefix = addr_part.split("/")
                                try:
                                    prefix_len = int(prefix)
                                except ValueError:
                                    pass
                            else:
                                address = addr_part
                    elif part == "scope" and i + 1 < len(parts):
                        scope = parts[i + 1]
                    elif part in ["brd", "broadcast"] and i + 1 < len(parts):
                        broadcast = parts[i + 1]

                if address and current_interface in interfaces:
                    ip_addr = IpAddress(
                        address=address,
                        prefix_len=prefix_len,
                        family=family,
                        scope=scope,
                        broadcast=broadcast,
                        label=current_interface,
                    )
                    interfaces[current_interface].addresses.append(ip_addr)

        return list(interfaces.values())

    def _parse_ip_route(self, output: str) -> List[Route]:
        """Parse 'ip route show' output into Route objects.

        Args:
            output: Raw output from 'ip route show' command

        Returns:
            List of Route objects
        """
        routes = []

        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue

            parts = line.split()
            if not parts:
                continue

            # First part is destination (can be "default" or a network)
            destination = parts[0]

            route = Route(destination=destination)

            # Known keyword-value pairs
            keyword_value_pairs = ["via", "dev", "proto", "scope", "metric", "src", "table"]

            # Parse route attributes
            i = 1
            while i < len(parts):
                if parts[i] in keyword_value_pairs and i + 1 < len(parts):
                    keyword = parts[i]
                    value = parts[i + 1]

                    if keyword == "via":
                        route.gateway = value
                    elif keyword == "dev":
                        route.device = value
                    elif keyword == "proto":
                        route.protocol = value
                    elif keyword == "scope":
                        route.scope = value
                    elif keyword == "metric":
                        try:
                            route.metric = int(value)
                        except ValueError:
                            pass
                    elif keyword == "src":
                        route.source = value
                    elif keyword == "table":
                        route.table = value
                    i += 2
                else:
                    i += 1

            routes.append(route)

        return routes

    def _parse_ip_rule(self, output: str) -> List[RoutingRule]:
        """Parse 'ip rule show' output into RoutingRule objects.
           Example ip rule: 200: from 172.16.0.0/12 to 8.8.8.8 iif wlan0 oif eth0 fwmark 0x20 table vpn_table

        Args:
            output: Raw output from 'ip rule show' command

        Returns:
            List of RoutingRule objects
        """
        rules = []

        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue

            parts = line.split()
            if not parts:
                continue

            # First part is priority followed by ":"
            priority_str = parts[0].rstrip(":")
            try:
                priority = int(priority_str)
            except ValueError:
                continue

            rule = RoutingRule(priority=priority)

            # Parse rule attributes
            i = 1
            while i < len(parts):
                if parts[i] == "from" and i + 1 < len(parts):
                    if parts[i + 1] != "all":
                        rule.source = parts[i + 1]
                    i += 2
                elif parts[i] == "to" and i + 1 < len(parts):
                    if parts[i + 1] != "all":
                        rule.destination = parts[i + 1]
                    i += 2
                elif parts[i] in ["lookup", "table"] and i + 1 < len(parts):
                    rule.table = parts[i + 1]
                    if parts[i] == "lookup":
                        rule.action = "lookup"
                    i += 2
                elif parts[i] == "iif" and i + 1 < len(parts):
                    rule.iif = parts[i + 1]
                    i += 2
                elif parts[i] == "oif" and i + 1 < len(parts):
                    rule.oif = parts[i + 1]
                    i += 2
                elif parts[i] == "fwmark" and i + 1 < len(parts):
                    rule.fwmark = parts[i + 1]
                    i += 2
                elif parts[i] in ["unreachable", "prohibit", "blackhole"]:
                    rule.action = parts[i]
                    i += 1
                else:
                    i += 1

            rules.append(rule)

        return rules

    def _parse_ip_neighbor(self, output: str) -> List[Neighbor]:
        """Parse 'ip neighbor show' output into Neighbor objects.

        Args:
            output: Raw output from 'ip neighbor show' command

        Returns:
            List of Neighbor objects
        """
        neighbors = []

        # Known keyword-value pairs (keyword takes next element as value)
        keyword_value_pairs = ["dev", "lladdr", "nud", "vlan", "via"]

        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue

            parts = line.split()
            if not parts:
                continue

            # First part is the IP address
            ip_address = parts[0]

            neighbor = Neighbor(ip_address=ip_address)

            # Parse neighbor attributes
            i = 1
            while i < len(parts):
                current = parts[i]

                # Check for known keyword-value pairs
                if current in keyword_value_pairs and i + 1 < len(parts):
                    if current == "dev":
                        neighbor.device = parts[i + 1]
                    elif current == "lladdr":
                        neighbor.mac_address = parts[i + 1]
                    # Other keyword-value pairs can be added here as needed
                    i += 2

                # Check if it's a state (all uppercase, typically single word)
                elif current.isupper() and current.isalpha():
                    # States: REACHABLE, STALE, DELAY, PROBE, FAILED, INCOMPLETE, PERMANENT, NOARP
                    # Future states will also be captured
                    neighbor.state = current
                    i += 1

                # Check if it looks like a MAC address (contains colons)
                elif ":" in current and not current.startswith("http"):
                    # Already handled by lladdr, but in case it appears standalone
                    if not neighbor.mac_address:
                        neighbor.mac_address = current
                    i += 1

                # Check if it looks like an IP address (has dots or is IPv6)
                elif "." in current or ("::" in current):
                    # Skip IP addresses that might appear (already captured as first element)
                    i += 1

                # Anything else that's a simple lowercase word is likely a flag
                elif current.isalpha() and current.islower():
                    # Flags: router, proxy, extern_learn, offload, managed, etc.
                    # Captures both known and future flags
                    neighbor.flags.append(current)
                    i += 1

                else:
                    # Unknown format, skip it
                    i += 1

            neighbors.append(neighbor)

        return neighbors

    def _parse_ethtool(self, interface: str, output: str) -> EthtoolInfo:
        """Parse 'ethtool <interface>' output into EthtoolInfo object.

        Args:
            interface: Name of the network interface
            output: Raw output from 'ethtool <interface>' command

        Returns:
            EthtoolInfo object with parsed data
        """
        ethtool_info = EthtoolInfo(interface=interface, raw_output=output)

        # Parse line by line
        current_section = None
        for line in output.splitlines():
            line_stripped = line.strip()
            if not line_stripped:
                continue

            # Detect sections (lines ending with colon and no tab prefix)
            if line_stripped.endswith(":") and not line.startswith("\t"):
                current_section = line_stripped.rstrip(":")
                continue

            # Parse key-value pairs (lines with colon in the middle)
            if ":" in line_stripped:
                # Split on first colon
                parts = line_stripped.split(":", 1)
                if len(parts) == 2:
                    key = parts[0].strip()
                    value = parts[1].strip()

                    # Store in settings dict
                    ethtool_info.settings[key] = value

                    # Extract specific important fields
                    if key == "Speed":
                        ethtool_info.speed = value
                    elif key == "Duplex":
                        ethtool_info.duplex = value
                    elif key == "Port":
                        ethtool_info.port = value
                    elif key == "Auto-negotiation":
                        ethtool_info.auto_negotiation = value
                    elif key == "Link detected":
                        ethtool_info.link_detected = value

            # Parse supported/advertised link modes (typically indented list items)
            elif current_section in ["Supported link modes", "Advertised link modes"]:
                # These are typically list items, possibly with speeds like "10baseT/Half"
                if line.startswith("\t") or line.startswith(" "):
                    mode = line_stripped
                    if current_section == "Supported link modes":
                        ethtool_info.supported_link_modes.append(mode)
                    elif current_section == "Advertised link modes":
                        ethtool_info.advertised_link_modes.append(mode)

        return ethtool_info

    def _parse_ethtool_driver_info(self, info: EthtoolInfo, output: str) -> None:
        """Merge ``ethtool -i`` identity and firmware fields into an interface model."""
        for line in output.splitlines():
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            if not key or not value:
                continue
            info.settings[key] = value
            normalized_key = key.lower().replace("-", "_").replace(" ", "_")
            if normalized_key == "driver":
                info.driver = value
            elif normalized_key in {"bus_info", "bus"}:
                info.bus_info = value
            elif normalized_key in {"firmware_version", "firmware"}:
                firmware_match = re.search(r"\d+(?:\.\d+){2,}", value)
                info.firmware_version = firmware_match.group(0) if firmware_match else value

    def _parse_ethtool_fec(self, info: EthtoolInfo, output: str) -> None:
        """Merge ``ethtool -I --show-fec`` encodings and statistics into an interface model."""
        header, _, statistics = output.partition("Statistics:")
        for line in header.splitlines():
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            if not value:
                continue
            # Older ethtool releases label the first field "Configured FEC encodings".
            if key in {"Supported/Configured FEC encodings", "Configured FEC encodings"}:
                info.supported_fec_encoding = value
            elif key == "Active FEC encoding":
                info.active_fec_encoding = value

        # Counters may share a line ("corrected_blocks: 0  uncorrectable_blocks: 0"),
        # so match every "name: value" pair rather than splitting line by line.
        counters = {
            name: int(value)
            for name, value in re.findall(r"(\w+):\s*(\d+)", statistics)
            if name in EthtoolFecStatistics.model_fields
        }
        if counters:
            info.fec_statistics = EthtoolFecStatistics.model_validate(counters)

    def _parse_ethtool_statistics(self, output: str, interface: str) -> Dict[str, str]:
        """Parse 'ethtool -S <interface>' output into a key-value dictionary.

        Per-queue counters keep their full raw field name (e.g. "[0]: rx_ucast_packets")
        so vendor ``queue_counter_regex`` patterns can match them; scalar counters are
        stored under their plain name (e.g. "rx_total_l4_csum_errors").

        Args:
            output: Raw output from 'ethtool -S <interface>' command
            interface: Name of the network interface (for netdev key)

        Returns:
            Dictionary of statistic name -> value (string)
        """
        stats_dict: Dict[str, str] = {}
        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue
            if "NIC statistics" in line:
                stats_dict["netdev"] = interface
                continue
            if ": " not in line:
                continue
            # Split on the last ": " so per-queue lines like "[0]: rx_ucast_packets: 5"
            # preserve their full "[0]: rx_ucast_packets" name for vendor queue matching.
            name, value = line.rsplit(": ", 1)
            stats_dict[name.strip()] = value.strip()
        return stats_dict

    def _collect_ethtool_info(
        self,
        interfaces: List[NetworkInterface],
        exclusions: Optional[List[re.Pattern]] = None,
    ) -> Tuple[Dict[str, EthtoolInfo], set[str]]:
        """Collect ethtool information for all network interfaces.

        Args:
            interfaces: List of NetworkInterface objects to collect ethtool info for
            exclusions: Compiled regex patterns; interfaces whose name matches any
                pattern are skipped (ethtool is not run against them).

        Returns:
            Tuple of (dictionary mapping interface name to EthtoolInfo, set of
            interface names skipped due to an exclusion regex)
        """
        ethtool_data = {}
        skipped: set[str] = set()

        for iface in interfaces:
            if exclusions and any(pattern.search(iface.name) for pattern in exclusions):
                skipped.add(iface.name)
                continue
            cmd = self.CMD_ETHTOOL_TEMPLATE.format(interface=iface.name)
            res_ethtool = self._run_sut_cmd(cmd, sudo=True)

            if res_ethtool.exit_code == 0:
                ethtool_info = self._parse_ethtool(iface.name, res_ethtool.stdout)
                ethtool_data[iface.name] = ethtool_info
                self._log_event(
                    category=EventCategory.NETWORK,
                    description=f"Collected ethtool info for interface: {iface.name}",
                    data={"interface": iface.name, "speed": ethtool_info.speed},
                    priority=EventPriority.INFO,
                )
            else:
                self._log_event(
                    category=EventCategory.NETWORK,
                    description=f"Error collecting ethtool info for interface: {iface.name}",
                    data={"command": res_ethtool.command, "exit_code": res_ethtool.exit_code},
                    priority=EventPriority.WARNING,
                )

            if iface.name == "lo" or any(flag.upper() == "LOOPBACK" for flag in iface.flags):
                continue

            # ``ethtool <interface>`` does not include firmware identity on all
            # drivers, so always retain the separate ``ethtool -i`` response.
            res_driver = self._run_sut_cmd(
                self.CMD_ETHTOOL_I_TEMPLATE.format(interface=iface.name), sudo=True
            )
            if res_driver.exit_code == 0:
                ethtool_info = ethtool_data.get(
                    iface.name, EthtoolInfo(interface=iface.name, raw_output="")
                )
                self._parse_ethtool_driver_info(ethtool_info, res_driver.stdout)
                ethtool_data[iface.name] = ethtool_info
                self._log_event(
                    category=EventCategory.NETWORK,
                    description=(
                        f"Collected ethtool -i driver info for interface: " f"{iface.name}"
                    ),
                    priority=EventPriority.INFO,
                )
            else:
                self._log_event(
                    category=EventCategory.NETWORK,
                    description=(
                        f"Error collecting ethtool -i driver info for interface: " f"{iface.name}"
                    ),
                    data={
                        "command": res_driver.command,
                        "exit_code": res_driver.exit_code,
                        "stderr": res_driver.stderr,
                    },
                    priority=EventPriority.WARNING,
                )

            module_eeprom = self._read_optional_ethtool(
                iface.name, self.CMD_ETHTOOL_M_TEMPLATE.format(interface=iface.name), "-m"
            )
            ring_parameters = self._read_optional_ethtool(
                iface.name, self.CMD_ETHTOOL_G_TEMPLATE.format(interface=iface.name), "-g"
            )
            if module_eeprom or ring_parameters:
                ethtool_info = ethtool_data.get(
                    iface.name, EthtoolInfo(interface=iface.name, raw_output="")
                )
                if module_eeprom:
                    ethtool_info.module_eeprom = module_eeprom
                if ring_parameters:
                    ethtool_info.ring_parameters = ring_parameters
                ethtool_data[iface.name] = ethtool_info
            res_fec = self._run_sut_cmd(
                self.CMD_ETHTOOL_FEC_TEMPLATE.format(interface=iface.name), sudo=True
            )
            if res_fec.exit_code != 0:
                res_fec = self._run_sut_cmd(
                    self.CMD_ETHTOOL_FEC_NO_STATS_TEMPLATE.format(interface=iface.name),
                    sudo=True,
                )
            if res_fec.exit_code == 0:
                ethtool_info = ethtool_data.get(
                    iface.name, EthtoolInfo(interface=iface.name, raw_output="")
                )
                self._parse_ethtool_fec(ethtool_info, res_fec.stdout)
                ethtool_data[iface.name] = ethtool_info
                self._log_event(
                    category=EventCategory.NETWORK,
                    description=f"Collected ethtool FEC info for interface: {iface.name}",
                    data={
                        "interface": iface.name,
                        "supported_fec_encoding": ethtool_info.supported_fec_encoding,
                        "active_fec_encoding": ethtool_info.active_fec_encoding,
                    },
                    priority=EventPriority.INFO,
                )
            else:
                # FEC reporting is unsupported on many interfaces (virtual devices,
                # bridges, older ethtool), so a failure here is not a warning.
                self._log_event(
                    category=EventCategory.NETWORK,
                    description=f"ethtool FEC info not available for interface: {iface.name}",
                    data={
                        "command": res_fec.command,
                        "exit_code": res_fec.exit_code,
                        "stderr": res_fec.stderr,
                    },
                    priority=EventPriority.INFO,
                )

        return ethtool_data, skipped

    def _read_optional_ethtool(self, interface: str, command: str, label: str) -> Optional[str]:
        """Run an ethtool read that is allowed to fail.

        Args:
            interface: Interface name.
            command: Full ethtool command.
            label: Short flag name used in the warning.

        Returns:
            Command stdout, or None when the command fails or returns no data.
        """
        res = self._run_sut_cmd(command, sudo=True)
        if res.exit_code == 0 and (res.stdout or "").strip():
            return res.stdout
        self._log_event(
            category=EventCategory.NETWORK,
            description=f"ethtool {label} unavailable for interface: {interface}",
            data={"command": res.command, "exit_code": res.exit_code, "stderr": res.stderr},
            priority=EventPriority.WARNING,
        )
        return None

    def _collect_ethtool_statistic(self, netdev: str, driver: str) -> Optional[EthtoolStatistics]:
        """Run `ethtool -S` for netdev and attach vendor-parsed stats.

        The vendor model is selected by matching ``driver`` (from ``ethtool -i``)
        against the known vendor prefixes in ``VENDOR_PREFIX_MAP``.

        Returns:
            EthtoolStatistics, or None on command failure.
        """
        cmd_s = self.CMD_ETHTOOL_S_TEMPLATE.format(interface=netdev)
        res = self._run_sut_cmd(cmd_s, sudo=True)
        if res.exit_code != 0:
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Error executing ethtool -S for device {netdev}",
                data={
                    "command": cmd_s,
                    "exit_code": res.exit_code,
                    "stderr": res.stderr,
                },
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return None

        stats_dict = self._parse_ethtool_statistics(res.stdout, netdev)

        vendor_stats: Optional[VendorEthtoolStatisticsModel] = None
        queue_statistics: Dict[str, int] = {}
        for prefix, vendor_cls in VENDOR_PREFIX_MAP.items():
            if driver.startswith(prefix):
                vendor_fields = set(vendor_cls.model_fields.keys())
                stat_fields = set(stats_dict.keys()) - {"netdev"}

                queue_statistics = extract_queue_counters(
                    stats_dict, vendor_cls.queue_counter_regex
                )

                missing_fields = vendor_fields - stat_fields
                if missing_fields:
                    sorted_missing = sorted(missing_fields)
                    self._log_event(
                        category=EventCategory.NETWORK,
                        description=f"Missing fields in ethtool statistic for {netdev}",
                        data={
                            "netdev": netdev,
                            "driver": driver,
                            "missing_fields_count": len(sorted_missing),
                            "missing_fields": sorted_missing[:50],
                        },
                        priority=EventPriority.WARNING,
                    )

                filtered_stats = {k: v for k, v in stats_dict.items() if k in vendor_fields}
                try:
                    vendor_stats = vendor_cls.model_validate(filtered_stats)
                except ValidationError as ve:
                    self._log_event(
                        category=EventCategory.NETWORK,
                        description=f"Failed to build vendor ethtool model for {netdev}",
                        data={"exception": get_exception_traceback(ve)},
                        priority=EventPriority.WARNING,
                    )
                break

        return EthtoolStatistics(
            netdev=netdev,
            driver=driver or None,
            vendor_statistics=vendor_stats,
            queue_statistics=queue_statistics,
        )

    def _get_netdev_driver(self, netdev: str) -> str:
        """Return the kernel driver for a netdev via `ethtool -i` ("" on failure)."""
        cmd = self.CMD_ETHTOOL_I_TEMPLATE.format(interface=netdev)
        res = self._run_sut_cmd(cmd, sudo=True)
        if res.exit_code != 0:
            return ""
        for line in res.stdout.splitlines():
            line = line.strip()
            if line.startswith("driver:"):
                return line.split(":", 1)[1].strip()
        return ""

    def _collect_ethtool_statistics(
        self,
        interfaces: List[NetworkInterface],
        exclusions: Optional[List[re.Pattern]] = None,
    ) -> tuple[List[str], List[EthtoolStatistics], set[str]]:
        """Collect ethtool -S for vendor netdevs discovered from `ip addr`.

        Each interface's driver is resolved via `ethtool -i`; only interfaces whose
        driver matches a known vendor prefix (see VENDOR_PREFIX_MAP) are collected.

        Args:
            interfaces: Interfaces discovered from `ip addr` to consider.
            exclusions: Compiled regex patterns; matching netdevs are skipped.

        Returns:
            Tuple of (netdev list, statistics list, set of netdev names skipped due to
            an exclusion regex)
        """
        netdev_list: List[str] = []
        statistics_list: List[EthtoolStatistics] = []
        skipped: set[str] = set()

        for iface in interfaces:
            netdev = iface.name
            if not netdev:
                continue
            if exclusions and any(pattern.search(netdev) for pattern in exclusions):
                skipped.add(netdev)
                continue
            driver = self._get_netdev_driver(netdev)
            if not any(driver.startswith(prefix) for prefix in VENDOR_PREFIX_MAP):
                continue
            netdev_list.append(netdev)
            stat = self._collect_ethtool_statistic(netdev, driver)
            if stat is not None:
                statistics_list.append(stat)

        if netdev_list:
            self._log_event(
                category=EventCategory.NETWORK,
                description=(
                    f"Collected ethtool -S for {len(statistics_list)}/"
                    f"{len(netdev_list)} vendor netdev(s)"
                ),
                priority=EventPriority.INFO,
            )

        return netdev_list, statistics_list, skipped

    def _collect_lldp_info(self) -> None:
        """Collect LLDP information using lldpcli and lldpctl commands."""
        # Run lldpcli show neighbor
        res_lldpcli = self._run_sut_cmd(self.CMD_LLDPCLI_NEIGHBOR, sudo=True)
        if res_lldpcli.exit_code == 0:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Collected LLDP neighbor information (lldpcli)",
                priority=EventPriority.INFO,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description="LLDP neighbor collection failed or lldpcli not available",
                data={"command": res_lldpcli.command, "exit_code": res_lldpcli.exit_code},
                priority=EventPriority.INFO,
            )

        # Run lldpctl
        res_lldpctl = self._run_sut_cmd(self.CMD_LLDPCTL, sudo=True)
        if res_lldpctl.exit_code == 0:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Collected LLDP information (lldpctl)",
                priority=EventPriority.INFO,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description="LLDP collection failed or lldpctl not available",
                data={"command": res_lldpctl.command, "exit_code": res_lldpctl.exit_code},
                priority=EventPriority.INFO,
            )

    def _check_network_connectivity(self, cmd: str, url: str) -> bool:
        """Check network connectivity using specified command.

        Args:
            cmd: Command to use for connectivity check (ping, wget, or curl)
            url: URL or hostname to check

        Returns:
            bool: True if network is accessible, False otherwise
        """
        if cmd not in {"ping", "wget", "curl"}:
            raise ValueError(
                f"Invalid network probe command: '{cmd}'. "
                f"Valid options are: 'ping', 'wget', 'curl'"
            )

        url_q = shell_quote(url)
        if cmd == "ping":
            if self.system_info.os_family == OSFamily.LINUX:
                result = self._run_sut_cmd(f"{self.CMD_PING} {url_q} -c 1")
            else:
                result = self._run_sut_cmd(f"{self.CMD_PING} {url_q} -n 1")
        elif cmd == "wget":
            result = self._run_sut_cmd(f"{self.CMD_WGET} {url_q}")
        else:  # curl
            result = self._run_sut_cmd(f"{self.CMD_CURL} {url_q}")

        if result.exit_code == 0:
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Network connectivity check successful: {cmd} to {url} succeeded",
                data={"url": url, "command": cmd, "accessible": True},
                priority=EventPriority.INFO,
                console_log=True,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"{cmd} to {url} failed!",
                data={"url": url, "not accessible": result.exit_code == 0},
                priority=EventPriority.ERROR,
                console_log=True,
            )

        return result.exit_code == 0

    def collect_data(
        self,
        args: Optional[NetworkCollectorArgs] = None,
    ) -> Tuple[TaskResult, Optional[NetworkDataModel]]:
        """Collect network configuration from the system.

        Args:
            args: Optional NetworkCollectorArgs with URL for network connectivity check

        Returns:
            Tuple[TaskResult, Optional[NetworkDataModel]]: tuple containing the task result
            and an instance of NetworkDataModel or None if collection failed.
        """
        interfaces = []
        routes = []
        rules = []
        neighbors = []
        ethtool_data: Dict[str, EthtoolInfo] = {}
        network_accessible: Optional[bool] = None
        ethtool_netdevs: List[str] = []
        ethtool_statistics: List[EthtoolStatistics] = []
        skipped_devices: set[str] = set()
        ip_link: Optional[str] = None

        # Compile device-exclusion regex patterns (netdevs matching any pattern are skipped)
        compiled_exclusions = [
            re.compile(pattern) for pattern in ((args.exclusion_regex if args else None) or [])
        ]

        # Check network connectivity if URL is provided
        if args and args.url:
            cmd = args.netprobe if args.netprobe else "ping"
            try:
                network_accessible = self._check_network_connectivity(cmd, args.url)
            except ValueError as e:
                self._log_event(
                    category=EventCategory.NETWORK,
                    description=str(e),
                    data={"netprobe": cmd, "url": args.url},
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
                # Set network_accessible to None since we couldn't check
                network_accessible = None

        # Collect interface/address information
        res_addr = self._run_sut_cmd(self.CMD_ADDR)
        if res_addr.exit_code == 0:
            interfaces = self._parse_ip_addr(res_addr.stdout)
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Collected {len(interfaces)} network interfaces",
                data={
                    "interfaces": [
                        {"name": iface.name, "state": iface.state, "mtu": iface.mtu}
                        for iface in interfaces
                    ]
                },
                priority=EventPriority.INFO,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Error collecting network interfaces",
                data={"command": res_addr.command, "exit_code": res_addr.exit_code},
                priority=EventPriority.ERROR,
                console_log=True,
            )

        # Collect ethtool information for interfaces
        if interfaces:
            ethtool_data, ethtool_skipped = self._collect_ethtool_info(
                interfaces, compiled_exclusions
            )
            skipped_devices |= ethtool_skipped
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Collected ethtool info for {len(ethtool_data)} interfaces",
                priority=EventPriority.INFO,
            )

        if self.system_info.os_family == OSFamily.LINUX:
            (
                ethtool_netdevs,
                ethtool_statistics,
                ethtool_stat_skipped,
            ) = self._collect_ethtool_statistics(interfaces, compiled_exclusions)
            skipped_devices |= ethtool_stat_skipped

        res_link = self._run_sut_cmd(self.CMD_LINK)
        if res_link.exit_code == 0 and (res_link.stdout or "").strip():
            ip_link = res_link.stdout
            self._log_event(
                category=EventCategory.NETWORK,
                description="Collected ip link show",
                priority=EventPriority.INFO,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Error collecting ip link show",
                data={"command": res_link.command, "exit_code": res_link.exit_code},
                priority=EventPriority.WARNING,
            )

        # Collect routing table
        res_route = self._run_sut_cmd(self.CMD_ROUTE)
        if res_route.exit_code == 0:
            routes = self._parse_ip_route(res_route.stdout)
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Collected {len(routes)} routes",
                priority=EventPriority.INFO,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Error collecting routes",
                data={"command": res_route.command, "exit_code": res_route.exit_code},
                priority=EventPriority.WARNING,
            )

        # Collect routing rules
        res_rule = self._run_sut_cmd(self.CMD_RULE)
        if res_rule.exit_code == 0:
            rules = self._parse_ip_rule(res_rule.stdout)
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Collected {len(rules)} routing rules",
                priority=EventPriority.INFO,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Error collecting routing rules",
                data={"command": res_rule.command, "exit_code": res_rule.exit_code},
                priority=EventPriority.WARNING,
            )

        # Collect neighbor table (ARP/NDP)
        res_neighbor = self._run_sut_cmd(self.CMD_NEIGHBOR)
        if res_neighbor.exit_code == 0:
            neighbors = self._parse_ip_neighbor(res_neighbor.stdout)
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Collected {len(neighbors)} neighbor entries",
                priority=EventPriority.INFO,
            )
        else:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Error collecting neighbor table",
                data={"command": res_neighbor.command, "exit_code": res_neighbor.exit_code},
                priority=EventPriority.WARNING,
            )

        # Collect LLDP information
        self._collect_lldp_info()

        self.result.message = "Network data collected successfully"
        if skipped_devices:
            self.result.message += f" ({len(skipped_devices)} skipped)"

        network_data = NetworkDataModel(
            interfaces=interfaces,
            routes=routes,
            rules=rules,
            neighbors=neighbors,
            ethtool_info=ethtool_data,
            ethtool_netdevs=ethtool_netdevs,
            ethtool_statistics=ethtool_statistics,
            ip_link=ip_link,
            accessible=network_accessible,
        )
        self.result.status = ExecutionStatus.OK
        return self.result, network_data

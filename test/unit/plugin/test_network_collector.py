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
from unittest.mock import MagicMock

import pytest

from nodescraper.enums import EventPriority
from nodescraper.enums.executionstatus import ExecutionStatus
from nodescraper.enums.systeminteraction import SystemInteractionLevel
from nodescraper.models.systeminfo import OSFamily
from nodescraper.plugins.inband.network.ethtool_vendor import (
    Cx7EthtoolStatistics,
    PollaraEthtoolStatistics,
    Thor2EthtoolStatistics,
    extract_queue_counters,
)
from nodescraper.plugins.inband.network.network_collector import NetworkCollector
from nodescraper.plugins.inband.network.networkdata import (
    EthtoolInfo,
    IpAddress,
    Neighbor,
    NetworkDataModel,
    NetworkInterface,
    Route,
    RoutingRule,
)


@pytest.fixture
def collector(system_info, conn_mock):
    return NetworkCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )


# Sample command outputs for testing (mock data)
IP_ADDR_OUTPUT = """1: lo: <LOOPBACK,UP,LOWER_UP> mtu 12345 qdisc noqueue state UNKNOWN group default qlen 1000
    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
    inet 127.0.0.1/8 scope host lo
       valid_lft forever preferred_lft forever
    inet6 ::1/128 scope host
       valid_lft forever preferred_lft forever
2: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 5678 qdisc mq state UP group default qlen 1000
    link/ether aa:bb:cc:dd:ee:ff brd ff:ff:ff:ff:ff:ff
    inet 1.123.123.100/24 brd 1.123.123.255 scope global noprefixroute eth0
       valid_lft forever preferred_lft forever
    inet6 fe80::aabb:ccff/64 scope link
       valid_lft forever preferred_lft forever"""

IP_ROUTE_OUTPUT = """default via 2.123.123.1 dev eth0 proto static metric 100
2.123.123.0/24 dev eth0 proto kernel scope link src 2.123.123.100 metric 100
7.8.0.0/16 dev docker0 proto kernel scope link src 7.8.0.1 linkdown"""

IP_RULE_OUTPUT = """0:	from all lookup local
89145:	from all lookup main
56789:	from all lookup default"""

IP_NEIGHBOR_OUTPUT = """50.50.1.50 dev eth0 lladdr 11:22:33:44:55:66 STALE
50.50.1.1 dev eth0 lladdr 99:88:77:66:55:44 REACHABLE"""

ETHTOOL_OUTPUT = """Settings for ethmock123:
	Supported ports: [ TP ]
	Supported link modes:   10mockbaseT/Half
				123mockbaseT/Half
				1234mockbaseT/Full
	Supported pause frame use: Symmetric
	Supports auto-negotiation: Yes
	Supported FEC modes: Not reported
	Advertised link modes:  10mockbaseT/Half 10mockbaseT/Full
				167mockbaseT/Half 167mockbaseT/Full
				1345mockbaseT/Full
	Advertised pause frame use: Symmetric
	Advertised auto-negotiation: Yes
	Advertised FEC modes: Xyz ABCfec
	Speed: 1000mockMb/s
	Duplex: Full
	Port: MockedTwisted Pair
	PHYAD: 1
	Transceiver: internal
	Auto-negotiation: on
	MDI-X: on (auto)
	Supports Wake-on: qwerty
	Wake-on: g
	Current message level: 0x123123
	Link detected: yes"""

ETHTOOL_NO_LINK_OUTPUT = """Settings for ethmock1:
	Supported ports: [ FIBRE ]
	Supported link modes:   11122mockbaseT/Full
	Speed: Unknown!
	Duplex: Unknown!
	Port: FIBRE
	Auto-negotiation: off
	Link detected: no"""


def test_parse_ip_addr_loopback(collector):
    """Test parsing loopback interface from ip addr output"""
    interfaces = collector._parse_ip_addr(IP_ADDR_OUTPUT)

    # Find loopback interface
    lo = next((i for i in interfaces if i.name == "lo"), None)
    assert lo is not None
    assert lo.index == 1
    assert lo.state == "UNKNOWN"
    assert lo.mtu == 12345
    assert lo.qdisc == "noqueue"
    assert lo.mac_address == "00:00:00:00:00:00"
    assert "LOOPBACK" in lo.flags
    assert "UP" in lo.flags

    # Check addresses
    assert len(lo.addresses) == 2
    ipv4 = next((a for a in lo.addresses if a.family == "inet"), None)
    assert ipv4 is not None
    assert ipv4.address == "127.0.0.1"
    assert ipv4.prefix_len == 8
    assert ipv4.scope == "host"


def test_parse_ip_addr_ethernet(collector):
    """Test parsing ethernet interface from ip addr output"""
    interfaces = collector._parse_ip_addr(IP_ADDR_OUTPUT)

    # Find ethernet interface
    eth = next((i for i in interfaces if i.name == "eth0"), None)
    assert eth is not None
    assert eth.index == 2
    assert eth.state == "UP"
    assert eth.mtu == 5678
    assert eth.qdisc == "mq"
    assert eth.mac_address == "aa:bb:cc:dd:ee:ff"
    assert "BROADCAST" in eth.flags
    assert "MULTICAST" in eth.flags

    # Check IPv4 address
    ipv4 = next((a for a in eth.addresses if a.family == "inet"), None)
    assert ipv4 is not None
    assert ipv4.address == "1.123.123.100"
    assert ipv4.prefix_len == 24
    assert ipv4.broadcast == "1.123.123.255"
    assert ipv4.scope == "global"


def test_parse_ip_route_default(collector):
    """Test parsing default route"""
    routes = collector._parse_ip_route(IP_ROUTE_OUTPUT)

    # Find default route
    default_route = next((r for r in routes if r.destination == "default"), None)
    assert default_route is not None
    assert default_route.gateway == "2.123.123.1"
    assert default_route.device == "eth0"
    assert default_route.protocol == "static"
    assert default_route.metric == 100


def test_parse_ip_route_network(collector):
    """Test parsing network route with source"""
    routes = collector._parse_ip_route(IP_ROUTE_OUTPUT)

    # Find network route
    net_route = next((r for r in routes if r.destination == "2.123.123.0/24"), None)
    assert net_route is not None
    assert net_route.gateway is None  # Direct route, no gateway
    assert net_route.device == "eth0"
    assert net_route.protocol == "kernel"
    assert net_route.scope == "link"
    assert net_route.source == "2.123.123.100"
    assert net_route.metric == 100


def test_parse_ip_route_docker(collector):
    """Test parsing docker bridge route"""
    routes = collector._parse_ip_route(IP_ROUTE_OUTPUT)

    # Find docker route
    docker_route = next((r for r in routes if r.destination == "7.8.0.0/16"), None)
    assert docker_route is not None
    assert docker_route.gateway is None
    assert docker_route.device == "docker0"
    assert docker_route.protocol == "kernel"
    assert docker_route.scope == "link"
    assert docker_route.source == "7.8.0.1"


def test_parse_ip_rule_basic(collector):
    """Test parsing routing rules"""
    rules = collector._parse_ip_rule(IP_RULE_OUTPUT)

    assert len(rules) == 3

    # Check local rule
    local_rule = next((r for r in rules if r.priority == 0), None)
    assert local_rule is not None
    assert local_rule.source is None  # "from all"
    assert local_rule.destination is None
    assert local_rule.table == "local"
    assert local_rule.action == "lookup"

    # Check main rule
    main_rule = next((r for r in rules if r.priority == 89145), None)
    assert main_rule is not None
    assert main_rule.table == "main"

    # Check default rule
    default_rule = next((r for r in rules if r.priority == 56789), None)
    assert default_rule is not None
    assert default_rule.table == "default"


def test_parse_ip_rule_complex(collector):
    """Test parsing complex routing rule with all fields"""
    complex_rule_output = (
        "100: from 192.168.1.0/24 to 10.0.0.0/8 iif eth0 oif eth1 fwmark 0x10 lookup custom_table"
    )

    rules = collector._parse_ip_rule(complex_rule_output)

    assert len(rules) == 1
    rule = rules[0]
    assert rule.priority == 100
    assert rule.source == "192.168.1.0/24"
    assert rule.destination == "10.0.0.0/8"
    assert rule.iif == "eth0"
    assert rule.oif == "eth1"
    assert rule.fwmark == "0x10"
    assert rule.table == "custom_table"
    assert rule.action == "lookup"


def test_parse_ip_neighbor_reachable(collector):
    """Test parsing neighbor entries"""
    neighbors = collector._parse_ip_neighbor(IP_NEIGHBOR_OUTPUT)

    # Check REACHABLE neighbor
    reachable = next((n for n in neighbors if n.state == "REACHABLE"), None)
    assert reachable is not None
    assert reachable.ip_address == "50.50.1.1"
    assert reachable.device == "eth0"
    assert reachable.mac_address == "99:88:77:66:55:44"
    assert reachable.state == "REACHABLE"


def test_parse_ip_neighbor_stale(collector):
    """Test parsing STALE neighbor entry"""
    neighbors = collector._parse_ip_neighbor(IP_NEIGHBOR_OUTPUT)

    # Check STALE neighbor
    stale = next((n for n in neighbors if n.state == "STALE"), None)
    assert stale is not None
    assert stale.ip_address == "50.50.1.50"
    assert stale.device == "eth0"
    assert stale.mac_address == "11:22:33:44:55:66"
    assert stale.state == "STALE"


def test_parse_ip_neighbor_with_flags(collector):
    """Test parsing neighbor with flags"""
    neighbor_with_flags = "10.0.0.1 dev eth0 lladdr aa:bb:cc:dd:ee:ff REACHABLE router proxy"

    neighbors = collector._parse_ip_neighbor(neighbor_with_flags)

    assert len(neighbors) == 1
    neighbor = neighbors[0]
    assert neighbor.ip_address == "10.0.0.1"
    assert neighbor.mac_address == "aa:bb:cc:dd:ee:ff"
    assert neighbor.state == "REACHABLE"
    assert "router" in neighbor.flags
    assert "proxy" in neighbor.flags


def test_collect_data_success(collector, conn_mock):
    """Test successful collection of all network data"""
    collector.system_info.os_family = OSFamily.LINUX

    # Mock successful command execution
    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "addr show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ADDR_OUTPUT, command=cmd)
        elif "route show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ROUTE_OUTPUT, command=cmd)
        elif "rule show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_RULE_OUTPUT, command=cmd)
        elif "neighbor show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_NEIGHBOR_OUTPUT, command=cmd)
        elif "ethtool" in cmd:
            # Fail ethtool commands (simulating no sudo or not supported)
            return MagicMock(exit_code=1, stdout="", command=cmd)
        elif "lldpcli" in cmd or "lldpctl" in cmd:
            # LLDP commands fail (not available)
            return MagicMock(exit_code=1, stdout="", command=cmd)
        return MagicMock(exit_code=1, stdout="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert isinstance(data, NetworkDataModel)
    assert len(data.interfaces) == 2
    assert len(data.routes) == 3
    assert len(data.rules) == 3
    assert len(data.neighbors) == 2
    # Ethtool/LLDP are mocked to fail; collector still reports success
    assert "Network data collected successfully" in result.message


def test_collect_data_logs_interface_mtu_and_speed(collector, conn_mock):
    """Observed interface state, MTU, and ethtool speed are logged. Loopback is omitted."""
    collector.system_info.os_family = OSFamily.LINUX

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if cmd == "ip addr show":
            return MagicMock(exit_code=0, stdout=IP_ADDR_OUTPUT, command=cmd)
        if cmd == "ethtool eth0":
            return MagicMock(exit_code=0, stdout=ETHTOOL_OUTPUT, command=cmd)
        return MagicMock(exit_code=1, stdout="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert data is not None
    interface_event = next(
        event for event in result.events if event.description == "Collected 2 network interfaces"
    )
    eth0 = next(iface for iface in interface_event.data["interfaces"] if iface["name"] == "eth0")
    assert eth0["state"] == "UP"
    assert eth0["mtu"] == 5678
    speed_event = next(
        event
        for event in result.events
        if event.description == "Collected ethtool info for interface: eth0"
    )
    assert speed_event.data["interface"] == "eth0"
    assert speed_event.data["speed"] == "1000mockMb/s"


def test_collect_data_addr_failure(collector, conn_mock):
    """Test collection when ip addr command fails"""
    collector.system_info.os_family = OSFamily.LINUX

    # Mock failed addr command but successful others
    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "addr show" in cmd:
            return MagicMock(exit_code=1, command=cmd)
        elif "route show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ROUTE_OUTPUT, command=cmd)
        elif "rule show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_RULE_OUTPUT, command=cmd)
        elif "neighbor show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_NEIGHBOR_OUTPUT, command=cmd)
        elif "ethtool" in cmd:
            return MagicMock(exit_code=1, command=cmd)
        elif "lldpcli" in cmd or "lldpctl" in cmd:
            # LLDP commands fail (not available)
            return MagicMock(exit_code=1, command=cmd)
        return MagicMock(exit_code=1, command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    # Should still return data from successful commands
    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert len(data.interfaces) == 0  # Failed
    assert len(data.routes) == 3  # Success
    assert len(data.rules) == 3  # Success
    assert len(data.neighbors) == 2  # Success
    assert len(data.ethtool_info) == 0  # No interfaces, so no ethtool data
    assert len(result.events) > 0


def test_collect_data_all_failures(collector, conn_mock):
    """Test collection when all commands fail"""
    collector.system_info.os_family = OSFamily.LINUX

    # Mock all commands failing (including ethtool, LLDP, Broadcom, Pensando)
    def run_sut_cmd_side_effect(cmd, **kwargs):
        return MagicMock(exit_code=1, command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert len(data.interfaces) == 0
    assert len(data.routes) == 0
    assert len(data.rules) == 0
    assert len(data.neighbors) == 0
    assert len(result.events) > 0


def test_parse_empty_output(collector):
    """Test parsing empty command output"""
    interfaces = collector._parse_ip_addr("")
    routes = collector._parse_ip_route("")
    rules = collector._parse_ip_rule("")
    neighbors = collector._parse_ip_neighbor("")

    assert len(interfaces) == 0
    assert len(routes) == 0
    assert len(rules) == 0
    assert len(neighbors) == 0


def test_parse_malformed_output(collector):
    """Test parsing malformed output gracefully"""
    malformed = "this is not valid ip output\nsome random text\n123 456"

    # Should not crash, just return empty or skip bad lines
    interfaces = collector._parse_ip_addr(malformed)
    routes = collector._parse_ip_route(malformed)
    neighbors = collector._parse_ip_neighbor(malformed)

    # Parser should handle gracefully
    assert isinstance(interfaces, list)
    assert isinstance(routes, list)
    assert isinstance(neighbors, list)


def test_parse_ip_addr_ipv6_only(collector):
    """Test parsing interface with only IPv6 address"""
    ipv6_only = """3: eth1: <BROADCAST,MULTICAST,UP> mtu 1500 qdisc pfifo_fast state UP qlen 1000
    link/ether aa:bb:cc:dd:ee:ff brd ff:ff:ff:ff:ff:ff
    inet6 fe80::a8bb:ccff:fedd:eeff/64 scope link
       valid_lft forever preferred_lft forever"""

    interfaces = collector._parse_ip_addr(ipv6_only)

    assert len(interfaces) == 1
    eth1 = interfaces[0]
    assert eth1.name == "eth1"
    assert len(eth1.addresses) == 1
    assert eth1.addresses[0].family == "inet6"
    assert eth1.addresses[0].address == "fe80::a8bb:ccff:fedd:eeff"
    assert eth1.addresses[0].prefix_len == 64


def test_parse_ip_rule_with_action(collector):
    """Test parsing rule with unreachable action"""
    rule_with_action = "200: from 10.0.0.5 unreachable"

    rules = collector._parse_ip_rule(rule_with_action)

    assert len(rules) == 1
    rule = rules[0]
    assert rule.priority == 200
    assert rule.source == "10.0.0.5"
    assert rule.action == "unreachable"
    assert rule.table is None


def test_parse_ethtool_basic(collector):
    """Test parsing basic ethtool output"""
    ethtool_info = collector._parse_ethtool("ethmock123", ETHTOOL_OUTPUT)

    assert ethtool_info.interface == "ethmock123"
    assert ethtool_info.speed == "1000mockMb/s"
    assert ethtool_info.duplex == "Full"
    assert ethtool_info.port == "MockedTwisted Pair"
    assert ethtool_info.auto_negotiation == "on"
    assert ethtool_info.link_detected == "yes"
    assert "Speed" in ethtool_info.settings
    assert ethtool_info.settings["Speed"] == "1000mockMb/s"
    assert ethtool_info.settings["PHYAD"] == "1"
    assert ethtool_info.raw_output == ETHTOOL_OUTPUT


def test_parse_ethtool_driver_info_normalizes_package_firmware(collector):
    """Keep the device firmware version when ethtool reports package metadata too."""
    info = EthtoolInfo(interface="ethmock123", raw_output="")

    collector._parse_ethtool_driver_info(
        info,
        "driver: bnxt_en\n"
        "firmware-version: 238.1.168.0/pkg 238.1.169.0\n"
        "bus-info: 0000:01:00.0\n",
    )

    assert info.driver == "bnxt_en"
    assert info.firmware_version == "238.1.168.0"
    assert info.bus_info == "0000:01:00.0"


def test_parse_ethtool_fec(collector):
    """FEC encodings and counters are parsed, including several counters on one line."""
    info = EthtoolInfo(interface="enP1p73s0", raw_output="")

    collector._parse_ethtool_fec(
        info,
        "FEC parameters for enP1p73s0:\n"
        "Supported/Configured FEC encodings: RS\n"
        "Active FEC encoding: RS\n"
        "Statistics:\n"
        "  corrected_blocks: 786675  uncorrectable_blocks: 2  corrected_bits: 840154"
        "  fec_symbols_err_0: 63529538\n"
        "  fec_symbols_err_1: 511207\n"
        "  fec_symbols_err_15: 0\n",
    )

    assert info.supported_fec_encoding == "RS"
    assert info.active_fec_encoding == "RS"
    assert info.fec_statistics is not None
    assert info.fec_statistics.corrected_blocks == 786675
    assert info.fec_statistics.uncorrectable_blocks == 2
    assert info.fec_statistics.corrected_bits == 840154
    assert info.fec_statistics.fec_symbols_err_0 == 63529538
    assert info.fec_statistics.fec_symbols_err_1 == 511207
    assert info.fec_statistics.fec_symbols_err_15 == 0
    assert info.fec_statistics.fec_symbols_err_2 is None


def test_parse_ethtool_fec_per_lane_layout(collector):
    """One counter per line with per-lane values keeps only the total."""
    info = EthtoolInfo(interface="eth0", raw_output="")

    collector._parse_ethtool_fec(
        info,
        "FEC parameters for eth0:\n"
        "Supported/Configured FEC encodings: Auto Off RS\n"
        "Active FEC encoding: RS\n"
        "Statistics:\n"
        "  corrected_blocks: 12\n"
        "    Lanes: 5 7\n"
        "  uncorrectable_blocks: 0\n",
    )

    assert info.supported_fec_encoding == "Auto Off RS"
    assert info.fec_statistics is not None
    assert info.fec_statistics.corrected_blocks == 12
    assert info.fec_statistics.uncorrectable_blocks == 0


def test_collect_ethtool_info_collects_fec(collector):
    """ethtool -I --show-fec output is merged into the interface's EthtoolInfo."""

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if cmd == "ethtool eth0":
            return MagicMock(exit_code=0, stdout=ETHTOOL_OUTPUT, command=cmd)
        if cmd == "ethtool -I --show-fec eth0":
            return MagicMock(
                exit_code=0,
                stdout=(
                    "FEC parameters for eth0:\n"
                    "Supported/Configured FEC encodings: Off\n"
                    "Active FEC encoding: Off\n"
                ),
                command=cmd,
            )
        return MagicMock(exit_code=1, stdout="", stderr="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    data, _ = collector._collect_ethtool_info([NetworkInterface(name="eth0")])

    assert data["eth0"].supported_fec_encoding == "Off"
    assert data["eth0"].active_fec_encoding == "Off"
    assert data["eth0"].fec_statistics is None
    assert data["eth0"].speed == "1000mockMb/s"


def test_collect_ethtool_info_fec_falls_back_without_statistics_flag(collector):
    """An ethtool that rejects -I is retried with plain --show-fec."""

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if cmd == "ethtool eth0":
            return MagicMock(exit_code=0, stdout=ETHTOOL_OUTPUT, command=cmd)
        if cmd == "ethtool -I --show-fec eth0":
            return MagicMock(
                exit_code=1,
                stdout="",
                stderr="ethtool: bad command line argument(s)",
                command=cmd,
            )
        if cmd == "ethtool --show-fec eth0":
            return MagicMock(
                exit_code=0,
                stdout=(
                    "FEC parameters for eth0:\n"
                    "Configured FEC encodings: Auto RS\n"
                    "Active FEC encoding: RS\n"
                ),
                command=cmd,
            )
        return MagicMock(exit_code=1, stdout="", stderr="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    data, _ = collector._collect_ethtool_info([NetworkInterface(name="eth0")])

    assert data["eth0"].supported_fec_encoding == "Auto RS"
    assert data["eth0"].active_fec_encoding == "RS"
    assert data["eth0"].fec_statistics is None


def test_collect_ethtool_info_fec_failure_is_not_a_warning(collector):
    """An interface without FEC support leaves the fields unset and logs only INFO."""

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if cmd == "ethtool eth0":
            return MagicMock(exit_code=0, stdout=ETHTOOL_OUTPUT, command=cmd)
        if cmd == "ethtool -i eth0":
            return MagicMock(exit_code=0, stdout="driver: e1000e\n", command=cmd)
        if cmd in ("ethtool -m eth0", "ethtool -g eth0"):
            return MagicMock(exit_code=0, stdout="ok\n", command=cmd)
        return MagicMock(
            exit_code=95, stdout="", stderr="netlink error: Operation not supported", command=cmd
        )

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    data, _ = collector._collect_ethtool_info([NetworkInterface(name="eth0")])

    assert data["eth0"].supported_fec_encoding is None
    assert data["eth0"].active_fec_encoding is None
    assert all(event.priority == EventPriority.INFO for event in collector.result.events)
    fec_event = next(event for event in collector.result.events if "FEC" in event.description)
    assert fec_event.data["exit_code"] == 95


def test_parse_ethtool_supported_link_modes(collector):
    """Test parsing supported link modes from ethtool output"""
    ethtool_info = collector._parse_ethtool("ethmock123", ETHTOOL_OUTPUT)

    # Check supported link modes are stored in settings dict
    # Note: The current implementation stores link modes in settings dict,
    # not in the supported_link_modes list
    assert "Supported link modes" in ethtool_info.settings
    assert "10mockbaseT/Half" in ethtool_info.settings["Supported link modes"]


def test_parse_ethtool_advertised_link_modes(collector):
    """Test parsing advertised link modes from ethtool output"""
    ethtool_info = collector._parse_ethtool("ethmock123", ETHTOOL_OUTPUT)

    # Check advertised link modes are stored in settings dict
    # Note: The current implementation stores link modes in settings dict,
    # not in the advertised_link_modes list
    assert "Advertised link modes" in ethtool_info.settings
    assert "10mockbaseT/Half" in ethtool_info.settings["Advertised link modes"]
    assert "10mockbaseT/Full" in ethtool_info.settings["Advertised link modes"]


def test_parse_ethtool_no_link(collector):
    """Test parsing ethtool output when link is down"""
    ethtool_info = collector._parse_ethtool("ethmock1", ETHTOOL_NO_LINK_OUTPUT)

    assert ethtool_info.interface == "ethmock1"
    assert ethtool_info.speed == "Unknown!"
    assert ethtool_info.duplex == "Unknown!"
    assert ethtool_info.port == "FIBRE"
    assert ethtool_info.auto_negotiation == "off"
    assert ethtool_info.link_detected == "no"
    # Check supported link modes are stored in settings dict
    assert "Supported link modes" in ethtool_info.settings
    assert "11122mockbaseT/Full" in ethtool_info.settings["Supported link modes"]


def test_parse_ethtool_empty_output(collector):
    """Test parsing empty ethtool output"""
    ethtool_info = collector._parse_ethtool("eth0", "")

    assert ethtool_info.interface == "eth0"
    assert ethtool_info.speed is None
    assert ethtool_info.duplex is None
    assert ethtool_info.link_detected is None
    assert len(ethtool_info.settings) == 0
    assert len(ethtool_info.supported_link_modes) == 0
    assert len(ethtool_info.advertised_link_modes) == 0


def test_parse_ethtool_statistics(collector):
    """Test parsing ethtool -S output (statistics) for error/health analysis.

    Per-queue bracket lines keep their full raw name so vendor queue patterns match.
    """
    output = """NIC statistics:
     [0]: rx_ucast_packets: 162692536538787551
     [0]: rx_errors: 0
     [1]: rx_ucast_packets: 79657418409137764
     rx_total_l4_csum_errors: 0
     rx_total_buf_errors: 0"""
    stats = collector._parse_ethtool_statistics(output, "abc1p1")
    assert stats.get("netdev") == "abc1p1"
    assert stats.get("[0]: rx_ucast_packets") == "162692536538787551"
    assert stats.get("[0]: rx_errors") == "0"
    assert stats.get("[1]: rx_ucast_packets") == "79657418409137764"
    assert stats.get("rx_total_l4_csum_errors") == "0"
    assert stats.get("rx_total_buf_errors") == "0"


def test_extract_queue_counters_thor2():
    """Thor2 per-queue counters are the bracket-indexed "[<int>]" lines."""
    stats = {
        "netdev": "benic1p1",
        "[0]: rx_ucast_packets": "5",
        "[15]: tx_errors": "0",
        "rx_total_l4_csum_errors": "0",
    }
    queue = extract_queue_counters(stats, Thor2EthtoolStatistics.queue_counter_regex)
    assert queue == {"[0]: rx_ucast_packets": 5, "[15]: tx_errors": 0}
    assert "rx_total_l4_csum_errors" not in queue
    assert "netdev" not in queue


def test_extract_queue_counters_pollara():
    """Pollara per-queue counters start with "rx_<int>" / "tx_<int>"."""
    stats = {
        "rx_0_pkts": "3",
        "tx_12_bytes": "9",
        "rx_csum_error": "0",
        "frames_tx_pri_0": "1",
    }
    queue = extract_queue_counters(stats, PollaraEthtoolStatistics.queue_counter_regex)
    assert queue == {"rx_0_pkts": 3, "tx_12_bytes": 9}


def test_extract_queue_counters_cx7():
    """CX7 per-queue counters start with "rx<int>" / "tx<int>"."""
    stats = {
        "rx0_packets": "7",
        "tx3_bytes": "8",
        "rx_out_of_buffer": "0",
        "rx_prio0_pause": "2",
    }
    queue = extract_queue_counters(stats, Cx7EthtoolStatistics.queue_counter_regex)
    assert queue == {"rx0_packets": 7, "tx3_bytes": 8}


def test_network_data_model_creation(collector):
    """Test creating NetworkDataModel with all components"""
    interface = NetworkInterface(
        name="ethmock123",
        index=1,
        state="UP",
        mtu=5678,
        addresses=[IpAddress(address="1.123.123.100", prefix_len=24, family="inet")],
    )

    route = Route(destination="default", gateway="2.123.123.1", device="ethmock123")

    rule = RoutingRule(priority=100, source="1.123.123.0/24", table="main")

    neighbor = Neighbor(
        ip_address="50.50.1.1",
        device="ethmock123",
        mac_address="11:22:33:44:55:66",
        state="REACHABLE",
    )

    ethtool_info = EthtoolInfo(
        interface="ethmock123", raw_output=ETHTOOL_OUTPUT, speed="1000mockMb/s", duplex="Full"
    )

    data = NetworkDataModel(
        interfaces=[interface],
        routes=[route],
        rules=[rule],
        neighbors=[neighbor],
        ethtool_info={"ethmock123": ethtool_info},
    )

    assert len(data.interfaces) == 1
    assert len(data.routes) == 1
    assert len(data.rules) == 1
    assert len(data.neighbors) == 1
    assert len(data.ethtool_info) == 1
    assert data.interfaces[0].name == "ethmock123"
    assert data.ethtool_info["ethmock123"].speed == "1000mockMb/s"


def test_network_accessibility_linux_success(collector, conn_mock):
    """Test network accessibility check on Linux with successful ping"""
    collector.system_info.os_family = OSFamily.LINUX

    # Mock successful ping command
    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "ping" in cmd:
            return MagicMock(
                exit_code=0,
                stdout=(
                    "PING sample.mock.com (11.22.33.44) 56(84) bytes of data.\n"
                    "64 bytes from mock-server 55.66.77.88): icmp_seq=1 ttl=63 time=0.408 ms\n"
                    "--- sample.mock.com ping statistics ---\n"
                    "1 packets transmitted, 1 received, 0% packet loss, time 0ms\n"
                    "rtt min/avg/max/mdev = 0.408/0.408/0.408/0.000 ms\n"
                ),
                command=cmd,
            )
        return MagicMock(exit_code=1, stdout="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    # Test if collector has accessibility check method
    if hasattr(collector, "check_network_accessibility"):
        result, accessible = collector.check_network_accessibility()
        assert result.status == ExecutionStatus.OK
        assert accessible is True


def test_network_accessibility_windows_success(collector, conn_mock):
    """Test network accessibility check on Windows with successful ping"""
    collector.system_info.os_family = OSFamily.WINDOWS

    # Mock successful ping command
    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "ping" in cmd:
            return MagicMock(
                exit_code=0,
                stdout=(
                    "Pinging sample.mock.com [11.22.33.44] with 32 bytes of data:\n"
                    "Reply from 10.228.151.8: bytes=32 time=224ms TTL=55\n"
                    "Ping statistics for 11.22.33.44:\n"
                    "Packets: Sent = 1, Received = 1, Lost = 0 (0% loss),\n"
                    "Approximate round trip times in milli-seconds:\n"
                    "Minimum = 224ms, Maximum = 224ms, Average = 224ms\n"
                ),
                command=cmd,
            )
        return MagicMock(exit_code=1, stdout="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    # Test if collector has accessibility check method
    if hasattr(collector, "check_network_accessibility"):
        result, accessible = collector.check_network_accessibility()
        assert result.status == ExecutionStatus.OK
        assert accessible is True


def test_network_accessibility_failure(collector, conn_mock):
    """Test network accessibility check with failed ping"""
    collector.system_info.os_family = OSFamily.LINUX

    # Mock failed ping command
    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "ping" in cmd:
            return MagicMock(
                exit_code=1,
                stdout="ping: www.sample.mock.com: Name or service not known",
                command=cmd,
            )
        return MagicMock(exit_code=1, stdout="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    # Test if collector has accessibility check method
    if hasattr(collector, "check_network_accessibility"):
        result, accessible = collector.check_network_accessibility()
        assert result.status == ExecutionStatus.ERRORS_DETECTED
        assert accessible is False


def test_collect_data_includes_ethtool_statistics(collector, conn_mock):
    """ethtool -S is collected for vendor NICs via driver detection (no RDMA)."""
    collector.system_info.os_family = OSFamily.LINUX

    ethtool_s_bnxt = "NIC statistics:\n    tx_pfc_frames: 0\n    rx_pause_frames: 0\n"

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "addr show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ADDR_OUTPUT, command=cmd)
        elif "route show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ROUTE_OUTPUT, command=cmd)
        elif "rule show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_RULE_OUTPUT, command=cmd)
        elif "neighbor show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_NEIGHBOR_OUTPUT, command=cmd)
        elif "ethtool -i" in cmd and "eth0" in cmd:
            return MagicMock(exit_code=0, stdout="driver: bnxt_en\nversion: 1.0\n", command=cmd)
        elif "ethtool -S" in cmd and "eth0" in cmd:
            return MagicMock(exit_code=0, stdout=ethtool_s_bnxt, command=cmd)
        elif "ethtool" in cmd:
            return MagicMock(exit_code=1, stdout="", command=cmd)
        elif "lldpcli" in cmd or "lldpctl" in cmd:
            return MagicMock(exit_code=1, stdout="", command=cmd)
        return MagicMock(exit_code=1, stdout="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert data is not None
    # lo has no vendor driver and is skipped; eth0 (bnxt_en) is collected
    assert data.ethtool_netdevs == ["eth0"]
    assert len(data.ethtool_statistics) == 1
    assert data.ethtool_statistics[0].netdev == "eth0"
    assert data.ethtool_statistics[0].driver == "bnxt_en"
    assert data.ethtool_statistics[0].vendor_statistics is not None


def test_collect_ethtool_info_skips_loopback_driver_command(collector):
    """Loopback interfaces skip ethtool -i, -m, -g, and FEC commands."""
    loopback = NetworkInterface(name="lo", flags=["LOOPBACK"])
    collector._run_sut_cmd = MagicMock(
        return_value=MagicMock(exit_code=0, stdout="", command="ethtool lo")
    )

    data, skipped = collector._collect_ethtool_info([loopback])

    assert "lo" in data
    assert skipped == set()
    collector._run_sut_cmd.assert_called_once()
    assert collector._run_sut_cmd.call_args.args[0] == "ethtool lo"


def test_collect_data_logs_ethtool_driver_failure(collector, conn_mock):
    """A failed ethtool -i command emits a warning with command details."""
    collector.system_info.os_family = OSFamily.LINUX

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "addr show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ADDR_OUTPUT, command=cmd)
        if "route show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ROUTE_OUTPUT, command=cmd)
        if "rule show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_RULE_OUTPUT, command=cmd)
        if "neighbor show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_NEIGHBOR_OUTPUT, command=cmd)
        if "ethtool -i" in cmd and "eth0" in cmd:
            return MagicMock(
                exit_code=1,
                stdout="",
                stderr="driver information unavailable",
                command=cmd,
            )
        if "ethtool" in cmd or "lldpcli" in cmd or "lldpctl" in cmd:
            return MagicMock(exit_code=1, stdout="", stderr="", command=cmd)
        return MagicMock(exit_code=1, stdout="", stderr="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    assert data is not None
    event = next(
        event
        for event in result.events
        if "ethtool -i driver info for interface: eth0" in event.description
    )
    assert event.priority == EventPriority.WARNING
    assert event.data["exit_code"] == 1
    assert event.data["stderr"] == "driver information unavailable"


def test_collect_data_skips_non_vendor_netdev(collector, conn_mock):
    """ethtool -S is not run for netdevs whose driver is not a known vendor."""
    collector.system_info.os_family = OSFamily.LINUX

    ethtool_s_called = {"value": False}

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "addr show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ADDR_OUTPUT, command=cmd)
        elif "route show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ROUTE_OUTPUT, command=cmd)
        elif "rule show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_RULE_OUTPUT, command=cmd)
        elif "neighbor show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_NEIGHBOR_OUTPUT, command=cmd)
        elif "ethtool -i" in cmd and "eth0" in cmd:
            return MagicMock(exit_code=0, stdout="driver: e1000e\n", command=cmd)
        elif "ethtool -S" in cmd:
            ethtool_s_called["value"] = True
            return MagicMock(exit_code=0, stdout="NIC statistics:\n", command=cmd)
        elif "ethtool" in cmd:
            return MagicMock(exit_code=1, stdout="", command=cmd)
        elif "lldpcli" in cmd or "lldpctl" in cmd:
            return MagicMock(exit_code=1, stdout="", command=cmd)
        return MagicMock(exit_code=1, stdout="", command=cmd)

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert data.ethtool_netdevs == []
    assert data.ethtool_statistics == []
    assert ethtool_s_called["value"] is False


def test_collect_data_reads_link_module_and_rings(collector, conn_mock):
    """ip link show, ethtool -m, and ethtool -g are kept. A failed -m is a warning."""
    collector.system_info.os_family = OSFamily.LINUX
    link_output = "2: eth0: <BROADCAST,UP> mtu 1500 state UP\n"

    def run_sut_cmd_side_effect(cmd, **kwargs):
        if "addr show" in cmd:
            return MagicMock(exit_code=0, stdout=IP_ADDR_OUTPUT, command=cmd, stderr="")
        if cmd == "ip link show":
            return MagicMock(exit_code=0, stdout=link_output, command=cmd, stderr="")
        if cmd == "ethtool -m eth0":
            return MagicMock(exit_code=1, stdout="", command=cmd, stderr="no module")
        if cmd == "ethtool -g eth0":
            return MagicMock(
                exit_code=0,
                stdout="Ring parameters for eth0:\nPre-set maximums:\n",
                command=cmd,
                stderr="",
            )
        if "ethtool" in cmd or "route" in cmd or "rule" in cmd or "neighbor" in cmd:
            return MagicMock(exit_code=1, stdout="", command=cmd, stderr="")
        if "lldpcli" in cmd or "lldpctl" in cmd:
            return MagicMock(exit_code=1, stdout="", command=cmd, stderr="")
        return MagicMock(exit_code=1, stdout="", command=cmd, stderr="")

    collector._run_sut_cmd = MagicMock(side_effect=run_sut_cmd_side_effect)

    result, data = collector.collect_data()

    assert result.status == ExecutionStatus.OK
    assert data is not None
    assert data.ip_link == link_output
    assert data.ethtool_info["eth0"].ring_parameters.startswith("Ring parameters")
    assert data.ethtool_info["eth0"].module_eeprom is None
    warning = next(
        event
        for event in result.events
        if event.description == "ethtool -m unavailable for interface: eth0"
    )
    assert warning.priority == EventPriority.WARNING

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
from typing import ClassVar, Dict, List, Optional

from pydantic import BaseModel, Field

from nodescraper.models import DataModel

from .ethtool_vendor import EthtoolStatistics


class IpAddress(BaseModel):
    """Individual IP address on an interface"""

    address: str  # "192.168.1.100"
    prefix_len: Optional[int] = None  # 24
    scope: Optional[str] = None  # "global", "link", "host"
    family: Optional[str] = None  # "inet", "inet6"
    label: Optional[str] = None  # interface label/alias
    broadcast: Optional[str] = None  # broadcast address


class NetworkInterface(BaseModel):
    """Network interface information"""

    name: str  # "eth0", "lo", etc
    index: Optional[int] = None  # interface index
    state: Optional[str] = None  # "UP", "DOWN", "UNKNOWN"
    mtu: Optional[int] = None  # Maximum Transmission Unit
    qdisc: Optional[str] = None  # Queuing discipline
    mac_address: Optional[str] = None  # MAC/hardware address
    flags: List[str] = Field(default_factory=list)  # ["UP", "BROADCAST", "MULTICAST"]
    addresses: List[IpAddress] = Field(default_factory=list)  # IP addresses on this interface


class Route(BaseModel):
    """Routing table entry"""

    destination: str  # "default", "192.168.1.0/24", etc
    gateway: Optional[str] = None  # Gateway IP
    device: Optional[str] = None  # Network interface
    protocol: Optional[str] = None  # "kernel", "boot", "static", etc
    scope: Optional[str] = None  # "link", "global", "host"
    metric: Optional[int] = None  # Route metric/priority
    source: Optional[str] = None  # Preferred source address
    table: Optional[str] = None  # Routing table name/number


class RoutingRule(BaseModel):
    """Routing policy rule"""

    priority: int  # Rule priority
    source: Optional[str] = None  # Source address/network
    destination: Optional[str] = None  # Destination address/network
    table: Optional[str] = None  # Routing table to use
    action: Optional[str] = None  # "lookup", "unreachable", "prohibit", etc
    iif: Optional[str] = None  # Input interface
    oif: Optional[str] = None  # Output interface
    fwmark: Optional[str] = None  # Firewall mark


class Neighbor(BaseModel):
    """ARP/Neighbor table entry"""

    ip_address: str  # IP address of the neighbor
    device: Optional[str] = None  # Network interface
    mac_address: Optional[str] = None  # Link layer (MAC) address
    state: Optional[str] = None  # "REACHABLE", "STALE", "DELAY", "PROBE", "FAILED", "INCOMPLETE"
    flags: List[str] = Field(default_factory=list)  # Additional flags like "router", "proxy"


class EthtoolFecStatistics(BaseModel):
    """FEC counters from the ``ethtool -I --show-fec`` statistics block."""

    corrected_blocks: Optional[int] = None
    uncorrectable_blocks: Optional[int] = None
    corrected_bits: Optional[int] = None
    # Histogram of FEC codewords by number of symbol errors (bin 0 = error-free)
    fec_symbols_err_0: Optional[int] = None
    fec_symbols_err_1: Optional[int] = None
    fec_symbols_err_2: Optional[int] = None
    fec_symbols_err_3: Optional[int] = None
    fec_symbols_err_4: Optional[int] = None
    fec_symbols_err_5: Optional[int] = None
    fec_symbols_err_6: Optional[int] = None
    fec_symbols_err_7: Optional[int] = None
    fec_symbols_err_8: Optional[int] = None
    fec_symbols_err_9: Optional[int] = None
    fec_symbols_err_10: Optional[int] = None
    fec_symbols_err_11: Optional[int] = None
    fec_symbols_err_12: Optional[int] = None
    fec_symbols_err_13: Optional[int] = None
    fec_symbols_err_14: Optional[int] = None
    fec_symbols_err_15: Optional[int] = None

    # Uncorrectable blocks are lost data. Corrected counters are routinely non-zero
    # on a healthy FEC link, so they are collected but not flagged.
    error_fields: ClassVar[list[str]] = ["uncorrectable_blocks"]

    # Codewords that needed more than half of the 15-symbol correction capacity
    # indicate a link running with little margin.
    warning_fields: ClassVar[list[str]] = [
        "fec_symbols_err_8",
        "fec_symbols_err_9",
        "fec_symbols_err_10",
        "fec_symbols_err_11",
        "fec_symbols_err_12",
        "fec_symbols_err_13",
        "fec_symbols_err_14",
        "fec_symbols_err_15",
    ]


class EthtoolInfo(BaseModel):
    """Ethtool information for a network interface"""

    interface: str  # Interface name this info belongs to
    raw_output: str  # Raw ethtool command output
    driver: Optional[str] = None  # Kernel driver from ethtool -i
    bus_info: Optional[str] = None  # PCI bus identity from ethtool -i
    firmware_version: Optional[str] = None  # Firmware version from ethtool -i
    settings: Dict[str, str] = Field(default_factory=dict)  # Parsed key-value settings
    supported_link_modes: List[str] = Field(default_factory=list)  # Supported link modes
    advertised_link_modes: List[str] = Field(default_factory=list)  # Advertised link modes
    speed: Optional[str] = None  # Link speed (e.g., "10000Mb/s")
    duplex: Optional[str] = None  # Duplex mode (e.g., "Full")
    port: Optional[str] = None  # Port type (e.g., "Twisted Pair")
    auto_negotiation: Optional[str] = None  # Auto-negotiation status (e.g., "on", "off")
    link_detected: Optional[str] = None  # Link detection status (e.g., "yes", "no")
    module_eeprom: Optional[str] = None  # Raw ethtool -m output
    ring_parameters: Optional[str] = None  # Raw ethtool -g output
    # Supported/configured FEC encodings from ethtool --show-fec (e.g., "Auto Off RS")
    supported_fec_encoding: Optional[str] = None
    active_fec_encoding: Optional[str] = None  # Active FEC encoding from ethtool --show-fec
    # Counters from the ethtool -I --show-fec statistics block (absent when FEC is off)
    fec_statistics: Optional[EthtoolFecStatistics] = None


class NetworkDataModel(DataModel):
    """Complete network configuration data"""

    interfaces: List[NetworkInterface] = Field(default_factory=list)
    routes: List[Route] = Field(default_factory=list)
    rules: List[RoutingRule] = Field(default_factory=list)
    neighbors: List[Neighbor] = Field(default_factory=list)
    ethtool_info: Dict[str, EthtoolInfo] = Field(default_factory=dict)
    # ethtool -S vendor-parsed counters for netdevs whose driver matches a known vendor
    ethtool_netdevs: List[str] = Field(default_factory=list)
    ethtool_statistics: List[EthtoolStatistics] = Field(default_factory=list)
    ip_link: Optional[str] = None  # Raw output of ip link show
    accessible: Optional[bool] = None  # Network accessibility check via ping

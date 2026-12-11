###############################################################################
#
# MIT License
#
# Copyright (c) 2026 Advanced Micro Devices, Inc.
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
from __future__ import annotations

from typing import Literal, Optional, Union

from pydantic import ConfigDict, Field, field_validator, model_validator
from pydantic.networks import IPvAnyAddress

from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_ssh.bmc_relay import (
    DEFAULT_EXEC_RELAY_CMD,
    validate_exec_relay_cmd,
)
from nodescraper.models.connectionparams import ConnectionParams

from .redfish_connection import DEFAULT_REDFISH_API_ROOT

# The only list of SSH-proxy channel modes: the bmc_relay.ChannelMode values plus "curl".
# SshProxyRedfishConnection derives its valid modes from it; a test keeps it in step with
# ChannelMode.
ProxyChannelMode = Literal["direct-tcpip", "exec", "auto", "curl"]


class RedfishSshProxyConnectionParams(ConnectionParams):
    """Redfish over SSH: curl on the BMC to an AMC address reachable from that host.

    Single-target mode supplies host and ssh. Multi-target mode supplies targets,
    and each entry has its own ssh block, AMC host and channel_mode.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    target_key: Optional[str] = Field(
        default=None,
        description="Identifier used when this entry appears inside a targets list.",
    )
    targets: Optional[list["RedfishSshProxyConnectionParams"]] = Field(
        default=None,
        description="BMC SSH-proxy targets. Each entry has its own ssh block and AMC host.",
    )
    max_workers: Optional[int] = Field(
        default=None,
        ge=1,
        description=(
            "Max concurrent collection threads. Defaults to the target count, capped at 32."
        ),
    )
    host: Optional[Union[IPvAnyAddress, str]] = Field(
        default=None,
        description="Redfish host as seen from the SSH target (internal AMC address).",
    )
    ssh: Optional[SSHConnectionParams] = Field(
        default=None,
        description="SSH parameters for the BMC that can reach host.",
    )
    port: Optional[int] = Field(default=80, ge=1, le=65535)
    use_https: bool = Field(
        default=False,
        description="Use https for Redfish requests sent through the SSH tunnel on the BMC.",
    )
    channel_mode: ProxyChannelMode = Field(
        default="direct-tcpip",
        description=(
            "How Redfish traffic crosses the BMC. 'direct-tcpip' uses SSH port forwarding, so "
            "the BMC sshd must allow TCP forwarding. 'exec' runs exec_relay_cmd on the BMC for "
            "each connection and relays over its stdin/stdout; use it when the BMC denies port "
            "forwarding (AllowTcpForwarding no). 'auto' tries direct-tcpip and switches to exec "
            "when the BMC prohibits port forwarding. 'curl' is the legacy method: it runs curl "
            "on the BMC for each request, so curl must be installed there."
        ),
    )
    exec_relay_cmd: str = Field(
        default=DEFAULT_EXEC_RELAY_CMD,
        description=(
            "Relay command run on the BMC in 'exec' mode and after an 'auto' fallback. Write "
            "{host} and {port} literally: they are filled in from this entry's host and port, "
            "so with host 192.0.2.10 and port 80, 'nc {host} {port}' runs 'nc 192.0.2.10 80'. "
            "The default needs socat on the BMC; use 'nc {host} {port}' on BMCs that have nc "
            "and no socat."
        ),
    )
    allow_unknown_host_keys: bool = Field(
        default=False,
        description=(
            "Accept BMC SSH host keys that are not in known_hosts (a warning is logged for "
            "each). Leave it off unless the BMC's key can't be added to known_hosts. Set per "
            "target, like the other fields."
        ),
    )
    timeout_seconds: float = Field(default=60.0, gt=0, le=3600)
    api_root: str = Field(
        default=DEFAULT_REDFISH_API_ROOT,
        description="Redfish API path (e.g. redfish/v1).",
    )

    @model_validator(mode="after")
    def _validate_target_config(self) -> "RedfishSshProxyConnectionParams":
        """Require host and ssh unless a targets list is set.

        Returns:
            RedfishSshProxyConnectionParams: This params object.
        """
        if self.targets:
            return self
        if self.host is None or self.ssh is None:
            raise ValueError("Either targets or both host and ssh must be provided.")
        return self

    @field_validator("exec_relay_cmd")
    @classmethod
    def _validate_relay_cmd(cls, value: str) -> str:
        """Require {host} and {port} placeholders in the relay command.

        Args:
            value: Relay command template.

        Returns:
            str: The template unchanged.
        """
        return validate_exec_relay_cmd(value)

    @property
    def is_multi_target(self) -> bool:
        """True when one or more targets are configured via the targets list.

        Returns:
            bool: True when targets is non-empty.
        """
        return bool(self.targets)


RedfishSshProxyConnectionParams.model_rebuild()

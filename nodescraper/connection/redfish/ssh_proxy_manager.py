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

import logging
from logging import Logger
from typing import Any, ClassVar, Optional, Union

from paramiko.ssh_exception import SSHException

from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.interfaces.connectionmanager import ConnectionManager
from nodescraper.interfaces.taskresulthook import TaskResultHook
from nodescraper.models import SystemInfo, TaskResult
from nodescraper.utils import get_exception_traceback

from ..inband.inbandremote import (
    RemoteShell,
    SSHConnectionError,
    WarningPolicyRemoteShell,
)
from ..oob_ssh.bmc_relay import ChannelMode
from .redfish_connection import RedfishConnectionError
from .redfish_manager import MultiTargetRedfishConnection, _build_base_url
from .ssh_proxy_connection import MODE_CURL, SshProxyRedfishConnection
from .ssh_proxy_params import RedfishSshProxyConnectionParams
from .ssh_relay_tunnel import SshRelayTunnel

# Errors that closing a connection, its tunnel or its SSH session can raise.
_CLOSE_ERRORS = (OSError, SSHException, EOFError)


class RedfishSshProxyConnectionManager(
    ConnectionManager[SshProxyRedfishConnection, RedfishSshProxyConnectionParams]
):
    """SSH to a BMC and reach Redfish on an address reachable only from that host (AMC).

    Each target's channel_mode picks how requests cross the BMC: an SSH port forward
    ("direct-tcpip", the default), a relay command such as socat or nc run on the BMC
    ("exec"), port forwarding with a fallback to the relay ("auto"), or curl run on the BMC
    for each request ("curl", the legacy method).
    """

    CONNECTION_ARGS_MODEL: ClassVar[type[RedfishSshProxyConnectionParams]] = (
        RedfishSshProxyConnectionParams
    )

    def __init__(
        self,
        system_info: SystemInfo,
        logger: Optional[Logger] = None,
        max_event_priority_level: Union[EventPriority, str] = EventPriority.CRITICAL,
        parent: Optional[str] = None,
        task_result_hooks: Optional[list[TaskResultHook]] = None,
        connection_args: Optional[Union[RedfishSshProxyConnectionParams, dict[str, Any]]] = None,
        **kwargs,
    ):
        super().__init__(
            system_info,
            logger,
            max_event_priority_level,
            parent,
            task_result_hooks,
            connection_args,
            **kwargs,
        )

    def connect(self) -> TaskResult:
        """Open BMC SSH and verify AMC Redfish through each target's channel_mode.

        Returns:
            TaskResult: Connection result. One failed target is a warning when another connects.
        """
        params = self._validated_params()
        if params is None:
            return self.result
        if params.is_multi_target:
            return self._connect_multi(params)
        return self._connect_single(params)

    def _validated_params(self) -> Optional[RedfishSshProxyConnectionParams]:
        """Return connection params or record a failure when they are missing or invalid.

        Returns:
            Optional[RedfishSshProxyConnectionParams]: Parsed params, or None when invalid.
        """
        if not self.connection_args:
            self._fail_connect(
                EventCategory.RUNTIME,
                "Cannot connect through the BMC: no connection details were provided.",
                "No Redfish SSH-proxy connection parameters provided",
                {"connection_args": None},
            )
            return None

        raw = self.connection_args
        if isinstance(raw, dict):
            try:
                return RedfishSshProxyConnectionParams.model_validate(raw)
            except Exception as exc:
                self._fail_connect(
                    EventCategory.RUNTIME,
                    "Cannot connect through the BMC: the connection details are not valid.",
                    f"Invalid Redfish SSH-proxy connection parameters: {exc}",
                    {"exception": str(exc)},
                )
                return None
        if isinstance(raw, RedfishSshProxyConnectionParams):
            return raw
        self._fail_connect(
            EventCategory.RUNTIME,
            "Cannot connect through the BMC: the connection details are not valid.",
            "Redfish SSH-proxy connection_args must be dict or RedfishSshProxyConnectionParams "
            f"(got {type(raw).__name__})",
            {"connection_args_type": type(raw).__name__},
        )
        return None

    def _connect_single(self, params: RedfishSshProxyConnectionParams) -> TaskResult:
        """Connect one BMC SSH proxy.

        Args:
            params: Single-target SSH-proxy parameters.

        Returns:
            TaskResult: Connection result.
        """
        debug_data = {
            "ssh_host": str(params.ssh.hostname) if params.ssh else None,
            "ssh_port": params.ssh.port if params.ssh else None,
            "ssh_username": params.ssh.username if params.ssh else None,
            "redfish_host": str(params.host),
            "redfish_port": params.port,
            "use_https": params.use_https,
            "timeout_seconds": params.timeout_seconds,
        }
        try:
            self.connection = self._open_proxy(params)
        except SSHConnectionError as exc:
            return self._fail_connect(
                EventCategory.SSH,
                "Could not connect to the BMC over SSH.",
                f"SSH connection to BMC '{debug_data['ssh_host']}' failed: {exc}",
                {**debug_data, "exception": str(exc)},
            )
        except RedfishConnectionError as exc:
            return self._fail_connect(
                EventCategory.RUNTIME,
                "Connected to the BMC, but could not reach Redfish through it.",
                f"Redfish check through BMC SSH proxy failed: {exc}",
                {**debug_data, "exception": str(exc)},
            )
        except ValueError as exc:
            return self._fail_connect(
                EventCategory.RUNTIME,
                "Cannot connect through the BMC: the connection details are not valid.",
                f"Invalid Redfish SSH-proxy connection parameters: {exc}",
                {**debug_data, "exception": str(exc)},
            )
        except Exception as exc:
            return self._fail_connect(
                EventCategory.RUNTIME,
                "Connecting through the BMC failed unexpectedly.",
                f"Unexpected error during SSH connection: {exc}",
                {**debug_data, "exception": str(exc), **get_exception_traceback(exc)},
            )
        return self.result

    def _connect_multi(self, params: RedfishSshProxyConnectionParams) -> TaskResult:
        """Connect each SSH-proxy target. One failure does not drop the others.

        Args:
            params: Parameters whose targets list is set.

        Returns:
            TaskResult: Warning when any target connects, execution failure when none do.
        """
        self.target_connections: dict[str, SshProxyRedfishConnection] = {}
        failed_targets: dict[str, str] = {}
        for target in params.targets or []:
            key, conn, error = self._connect_target(target)
            if conn is None:
                failed_targets[key] = error or f"SSH-proxy connection failed for target {key!r}"
                continue
            if key in self.target_connections:
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=(
                        f"Duplicate SSH-proxy target key {key!r}; keeping the first connection"
                    ),
                    priority=EventPriority.WARNING,
                    console_log=True,
                )
                self._close_proxy(conn)
                continue
            self.target_connections[key] = conn

        lines = "\n".join(f"[{k}] {v}" for k, v in failed_targets.items())
        if not self.target_connections:
            summary = "Could not connect to any of the BMC targets."
            self._fail_connect(
                EventCategory.RUNTIME,
                summary,
                f"SSH-proxy Redfish connection failed for every target ({len(failed_targets)} tried)\n{lines}",
                {"failed_targets": dict(failed_targets)},
            )
            return self.result

        if failed_targets:
            self.result.status = ExecutionStatus.WARNING
            self.result.message = f"Some SSH-proxy Redfish targets failed to connect\n{lines}"
        self.connection = MultiTargetRedfishConnection(  # type: ignore[assignment]
            self.target_connections,
            max_workers=params.max_workers,
            failed_targets=failed_targets,
        )
        return self.result

    def _connect_target(
        self, target: RedfishSshProxyConnectionParams
    ) -> tuple[str, Optional[SshProxyRedfishConnection], Optional[str]]:
        """Connect one target and keep going when it fails.

        Args:
            target: SSH-proxy parameters for a single BMC.

        Returns:
            tuple[str, Optional[SshProxyRedfishConnection], Optional[str]]: Key, connection, and error.
        """
        key = _proxy_target_key(target)
        try:
            return key, self._open_proxy(target), None
        except Exception as exc:
            if isinstance(exc, (SSHConnectionError, RedfishConnectionError)):
                description = f"SSH-proxy Redfish connection failed for target {key!r}: {exc}"
            else:
                description = f"Unknown SSH-proxy Redfish error for target {key!r}: {exc}"
            self._log_event(
                category=(
                    EventCategory.SSH
                    if isinstance(exc, SSHConnectionError)
                    else EventCategory.RUNTIME
                ),
                description=description,
                priority=EventPriority.WARNING,
                console_log=True,
            )
            return key, None, description

    def _open_proxy(self, params: RedfishSshProxyConnectionParams) -> SshProxyRedfishConnection:
        """Open one BMC SSH session, create its tunnel and verify the AMC Redfish root.

        The "direct-tcpip", "exec" and "auto" modes create an SshRelayTunnel to the AMC on the
        BMC session. "curl" needs no tunnel, because curl runs on the BMC.

        Args:
            params: Single-target SSH-proxy parameters.

        Returns:
            SshProxyRedfishConnection: Open connection.

        Raises:
            ValueError: When host or ssh is missing.
        """
        if params.host is None or params.ssh is None:
            raise ValueError("SSH-proxy target requires host and ssh")
        base_url = _build_base_url(str(params.host), params.port, params.use_https)
        self.logger.info(
            "Connecting SSH proxy Redfish: ssh=%s channel_mode=%s target=%s",
            params.ssh.hostname,
            params.channel_mode,
            base_url,
        )
        shell_cls = WarningPolicyRemoteShell if params.allow_unknown_host_keys else RemoteShell
        shell = shell_cls(params.ssh)
        tunnel: Optional[SshRelayTunnel] = None
        conn: Optional[SshProxyRedfishConnection] = None
        try:
            shell.connect_ssh()
            if params.channel_mode != MODE_CURL:
                port = params.port
                if port is None:
                    port = 443 if params.use_https else 80
                tunnel = SshRelayTunnel(
                    shell,
                    str(params.host),
                    port,
                    mode=ChannelMode(params.channel_mode),
                    exec_relay_cmd=params.exec_relay_cmd,
                )
            conn = SshProxyRedfishConnection(
                shell=shell,
                base_url=base_url,
                timeout=params.timeout_seconds,
                api_root=params.api_root,
                tunnel=tunnel,
                channel_mode=params.channel_mode,
            )
            conn.get_service_root()
            return conn
        except Exception:
            if conn is not None:
                self._close_proxy(conn)
            else:
                if tunnel is not None:
                    tunnel.stop()
                _close_shell(shell)
            raise

    @staticmethod
    def _close_proxy(conn: SshProxyRedfishConnection) -> None:
        """Close the connection, its tunnel and the BMC SSH session.

        Args:
            conn: SSH-proxy Redfish connection to close.

        Returns:
            None.
        """
        try:
            conn.close()
            if conn._tunnel is not None:
                conn._tunnel.stop()
        finally:
            _close_shell(conn._shell)

    def disconnect(self) -> None:
        """Close every SSH-proxy session and keep collected multi-target data.

        A target that fails to close is logged, and the remaining targets are still closed.
        """
        conn = self.connection
        try:
            if isinstance(conn, MultiTargetRedfishConnection):
                self._multi_target_data: dict = dict(conn.multi_target_data)
                for key, target_conn in conn.target_connections.items():
                    self._close_target(key, target_conn)
                self.target_connections = {}
            elif isinstance(conn, SshProxyRedfishConnection):
                self._close_target(None, conn)
        finally:
            super().disconnect()

    def _close_target(self, key: Optional[str], conn: Any) -> None:
        """Close one target connection, logging a failure instead of raising it.

        Args:
            key: Target key, or None for a single-target connection.
            conn: SshProxyRedfishConnection, or another connection with close().
        """
        try:
            if isinstance(conn, SshProxyRedfishConnection):
                self._close_proxy(conn)
            else:
                conn.close()
        except _CLOSE_ERRORS as exc:
            label = f"target {key!r}" if key is not None else "the BMC"
            self.logger.warning(
                "SSH proxy: closing the connection to %s failed, continuing with the rest: %s",
                label,
                exc,
            )


class AmcRedfishSshProxyConnectionManager(RedfishSshProxyConnectionManager):
    """The same SSH proxy as RedfishSshProxyConnectionManager under its own connection-config key.

    Connection config is keyed by manager class name, so one run can hold two proxy blocks:
    RedfishSshProxyConnectionManager for one Redfish service behind the BMC and this manager
    for another (the AMC). Behavior and parameters are inherited unchanged.
    """


def _proxy_target_key(target: RedfishSshProxyConnectionParams) -> str:
    """Return the target key, falling back to the SSH hostname.

    Args:
        target: One SSH-proxy target.

    Returns:
        str: target_key, otherwise the SSH hostname, otherwise the AMC host.
    """
    if target.target_key:
        return target.target_key
    if target.ssh is not None:
        return str(target.ssh.hostname)
    return str(target.host)


def _close_shell(shell: RemoteShell) -> None:
    """Close a BMC SSH client during cleanup, logging when the close fails.

    Args:
        shell: RemoteShell whose SSH client is closed.

    Returns:
        None.
    """
    try:
        shell.client.close()
    except _CLOSE_ERRORS as exc:
        logging.getLogger("nodescraper").debug(
            "SSH proxy: skipped closing the BMC SSH session, close failed: %s", exc
        )

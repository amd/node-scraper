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
from __future__ import annotations

from logging import Logger
from typing import Any, ClassVar, Optional, Union

from pydantic import BaseModel

from nodescraper.enums import (
    EventCategory,
    EventPriority,
    ExecutionStatus,
    SystemLocation,
)
from nodescraper.interfaces.connectionmanager import ConnectionManager
from nodescraper.interfaces.taskresulthook import TaskResultHook
from nodescraper.models import SystemInfo, TaskResult
from nodescraper.models import systeminfo as systeminfo_mod

from .inband import InBandConnection
from .inbandlocal import LocalShell
from .inbandremote import RemoteShell, SSHConnectionError
from .sshparams import SSHConnectionParams


def resolve_in_band_location(
    system_info: SystemInfo,
    connection_args: Optional[Union[SSHConnectionParams, dict[str, Any], BaseModel]],
) -> SystemLocation:
    """Decide whether in-band collection runs in a local shell or over SSH.

    While ``SYSTEM_LOCATION_ENABLED`` is True, an explicit (deprecated)
    ``system_info.location`` wins. Otherwise the connection config decides: REMOTE when
    in-band connection args are present, LOCAL when they are not. The switch is read
    from the systeminfo module at call time so it can be changed at runtime.

    Connection args count as present when they are a model instance or a non-empty
    dict. None and an empty dict (e.g. ``"InBandConnectionManager": {}``) count as
    absent, since they carry nothing to open an SSH connection with. The manager itself
    rejects an empty dict at construction, so the empty case only matters for callers
    that pass raw config (the execution-target formatters).

    Args:
        system_info (SystemInfo): System info for the targeted system.
        connection_args (Optional[Union[SSHConnectionParams, dict[str, Any], BaseModel]]):
            In-band connection args, either the validated model or the raw config dict.

    Returns:
        SystemLocation: SystemLocation.REMOTE or SystemLocation.LOCAL.
    """
    if systeminfo_mod.SYSTEM_LOCATION_ENABLED and system_info.location is not None:
        return system_info.location
    if connection_args is None:
        return SystemLocation.LOCAL
    if isinstance(connection_args, dict) and not connection_args:
        return SystemLocation.LOCAL
    return SystemLocation.REMOTE


class InBandConnectionManager(ConnectionManager[InBandConnection, SSHConnectionParams]):
    CONNECTION_ARGS_MODEL: ClassVar[type[SSHConnectionParams]] = SSHConnectionParams

    def __init__(
        self,
        system_info: SystemInfo,
        logger: Optional[Logger] = None,
        max_event_priority_level: Union[EventPriority, str] = EventPriority.CRITICAL,
        parent: Optional[str] = None,
        task_result_hooks: Optional[list[TaskResultHook]] = None,
        connection_args: Optional[SSHConnectionParams | dict[str, Any]] = None,
        **kwargs,
    ):
        """Initialize a new InBandConnectionManager instance.

        Args:
            system_info (SystemInfo): System info for the targeted system
            logger (Optional[Logger], optional): Logger for the connection manager. Defaults to None.
            max_event_priority_level (Union[EventPriority, str], optional): Maximum event priority level for logging. Defaults to EventPriority.CRITICAL.
            parent (Optional[str], optional): Parent task identifier. Defaults to None.
            task_result_hooks (Optional[list[TaskResultHook]], optional): List of task result hooks. Defaults to None.
            connection_args (Optional[SSHConnectionParams], optional): SSH connection parameters
                These connections args will be used to establish the SSH connection to the targeted system. Defaults to None.
        """
        super().__init__(
            system_info,
            logger,
            max_event_priority_level,
            parent,
            task_result_hooks,
            connection_args,
            **kwargs,
        )

    def connect(
        self,
    ) -> TaskResult:
        """Connect to the system under test (SUT) using in-band connection

        Returns:
            TaskResult: The result of the connection attempt
        """
        if resolve_in_band_location(self.system_info, self.connection_args) == SystemLocation.LOCAL:
            self.logger.info("Using local shell")
            self.connection = LocalShell()
            return self.result

        if not self.connection_args:
            return self._fail_connect(
                EventCategory.RUNTIME,
                "Cannot connect to the system: no SSH credentials were provided.",
                "No SSH connection arguments provided to InBandConnectionManager",
                {"connection_args": None},
            )

        if not isinstance(self.connection_args, SSHConnectionParams):
            return self._fail_connect(
                EventCategory.RUNTIME,
                "Cannot connect to the system: the SSH credentials are not valid.",
                "SSH connection arguments are not SSHConnectionParams "
                f"(got {type(self.connection_args).__name__})",
                {"connection_args_type": type(self.connection_args).__name__},
            )

        hostname = self.connection_args.hostname
        self.logger.info("Initializing SSH connection to system '%s'", hostname)
        shell = RemoteShell(self.connection_args)
        try:
            shell.connect_ssh()
        except SSHConnectionError as exception:
            shell.client.close()
            port = self.connection_args.port
            return self._fail_connect(
                EventCategory.SSH,
                "Could not connect to the system over SSH.",
                f"SSH connection to '{hostname}:{port}' failed: {exception}",
                {
                    "hostname": str(hostname),
                    "port": port,
                    "username": self.connection_args.username,
                    "exception": str(exception),
                },
            )

        self.connection = shell
        self.result.message = f"SSH connection to '{hostname}' established successfully"
        self.result.status = ExecutionStatus.OK
        return self.result

    def disconnect(self):
        """Disconnect in-band connection"""
        if isinstance(self.connection, RemoteShell):
            self.connection.client.close()
        super().disconnect()

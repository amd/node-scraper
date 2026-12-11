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

from logging import Logger
from typing import ClassVar, Optional, Union

from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.interfaces.connectionmanager import ConnectionManager
from nodescraper.interfaces.taskresulthook import TaskResultHook
from nodescraper.models import SystemInfo, TaskResult

from ..inband.inband import InBandConnection
from ..inband.inbandremote import RemoteShell, SSHConnectionError
from ..inband.sshparams import SSHConnectionParams
from ..redfish.redfish_params import RedfishConnectionParams, redfish_params_to_ssh


class OobSshConnectionManager(
    ConnectionManager[InBandConnection, Union[RedfishConnectionParams, SSHConnectionParams]]
):
    """SSH to the BMC (OOB shell).

    connection_args is either the Redfish parameters, whose host and credentials are reused
    for SSH on port 22, or SSH parameters for the BMC, which are used as given.
    """

    CONNECTION_ARGS_MODEL: ClassVar[type[RedfishConnectionParams]] = RedfishConnectionParams

    def __init__(
        self,
        system_info: SystemInfo,
        logger: Optional[Logger] = None,
        max_event_priority_level: Union[EventPriority, str] = EventPriority.CRITICAL,
        parent: Optional[str] = None,
        task_result_hooks: Optional[list[TaskResultHook]] = None,
        connection_args: Optional[Union[RedfishConnectionParams, SSHConnectionParams, dict]] = None,
        **kwargs,
    ):
        if isinstance(connection_args, dict) and "hostname" in connection_args:
            connection_args = SSHConnectionParams.model_validate(connection_args)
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
        if not self.connection_args:
            return self._fail_connect(
                EventCategory.RUNTIME,
                "Cannot connect to the BMC over SSH: no connection details were provided.",
                "No Redfish connection parameters provided for OOB SSH",
                {"connection_args": None},
            )

        connection_args = self.connection_args
        if isinstance(connection_args, SSHConnectionParams):
            ssh_params: Optional[SSHConnectionParams] = connection_args
        else:
            ssh_params = self._build_ssh_params_from_redfish_args(connection_args)
        if ssh_params is None:
            return self.result

        hostname = ssh_params.hostname
        self.logger.info("Initializing OOB SSH to BMC host %s", hostname)
        shell = RemoteShell(ssh_params)
        try:
            shell.connect_ssh()
        except SSHConnectionError as exception:
            shell.client.close()
            return self._fail_connect(
                EventCategory.SSH,
                "Could not connect to the BMC over SSH.",
                f"OOB SSH connection to BMC '{hostname}:{ssh_params.port}' failed: {exception}",
                {
                    "hostname": str(hostname),
                    "port": ssh_params.port,
                    "username": ssh_params.username,
                    "exception": str(exception),
                },
            )

        self.connection = shell
        return self.result

    def _build_ssh_params_from_redfish_args(
        self, redfish_args: object
    ) -> Optional[SSHConnectionParams]:
        """Build BMC SSH parameters from Redfish connection parameters.

        Args:
            redfish_args: Redfish connection parameters as a model or a dict.

        Returns:
            Optional[SSHConnectionParams]: The SSH parameters, or None when they cannot be
            built. The reason is then already recorded on self.result.
        """
        if isinstance(redfish_args, dict):
            try:
                params = RedfishConnectionParams.model_validate(redfish_args)
            except ValueError as exception:
                self._fail_connect(
                    EventCategory.RUNTIME,
                    "Cannot connect to the BMC over SSH: the connection details are not valid.",
                    f"Invalid Redfish connection parameters for OOB SSH: {exception}",
                    {"exception": str(exception)},
                )
                return None
        elif isinstance(redfish_args, RedfishConnectionParams):
            params = redfish_args
        else:
            self._fail_connect(
                EventCategory.RUNTIME,
                "Cannot connect to the BMC over SSH: the connection details are not valid.",
                "Redfish connection_args must be dict or RedfishConnectionParams "
                f"(got {type(redfish_args).__name__})",
                {"connection_args_type": type(redfish_args).__name__},
            )
            return None

        if params.is_multi_target and params.host is None:
            message = (
                "OOB SSH plugins use a single BMC host. "
                "A targets list applies only to Redfish plugins."
            )
            self._log_event(
                category=EventCategory.RUNTIME,
                description=message,
                priority=EventPriority.WARNING,
                console_log=True,
            )
            self.result.status = ExecutionStatus.NOT_RAN
            self.result.message = message
            return None

        try:
            return redfish_params_to_ssh(params)
        except ValueError as exception:
            self._fail_connect(
                EventCategory.RUNTIME,
                "Cannot connect to the BMC over SSH: the connection details are not valid.",
                f"Could not build OOB SSH parameters from the Redfish parameters: {exception}",
                {
                    "host": str(params.host),
                    "exception": str(exception),
                },
            )
            return None

    def disconnect(self) -> None:
        conn = self.connection
        super().disconnect()
        if isinstance(conn, RemoteShell):
            try:
                conn.client.close()
            except Exception:
                pass

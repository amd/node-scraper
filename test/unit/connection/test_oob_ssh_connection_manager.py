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
from unittest.mock import MagicMock, patch

from pydantic import SecretStr

from nodescraper.connection.inband.inbandremote import SSHConnectionError
from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_ssh.oob_ssh_connection_manager import (
    OobSshConnectionManager,
)
from nodescraper.connection.redfish import RedfishConnectionParams
from nodescraper.enums import EventPriority, ExecutionStatus
from nodescraper.models import SystemInfo

REMOTE_SHELL = "nodescraper.connection.oob_ssh.oob_ssh_connection_manager.RemoteShell"
SECRET = "sentinel-secret"


@patch(REMOTE_SHELL)
def test_ssh_params_are_used_as_given(mock_shell, system_info: SystemInfo) -> None:
    """SSH parameters reach the shell unchanged, including a non-default port and key file."""
    mock_shell.return_value = MagicMock()
    ssh_params = SSHConnectionParams(
        hostname="bmc.example.com",
        username="admin",
        port=2222,
        key_filename="/path/to/placeholder_key",
        allow_unknown_hosts=True,
    )
    manager = OobSshConnectionManager(system_info=system_info, connection_args=ssh_params)

    result = manager.connect()

    assert result.status == ExecutionStatus.OK
    mock_shell.return_value.connect_ssh.assert_called_once()
    assert mock_shell.call_args.args[0] is ssh_params
    assert manager.connection is mock_shell.return_value


@patch(REMOTE_SHELL)
def test_ssh_params_connect_failure_is_reported_without_the_password(
    mock_shell, system_info: SystemInfo
) -> None:
    """A failed SSH login fails the connection with one CRITICAL event and no secret in it."""
    mock_shell.return_value = MagicMock()
    mock_shell.return_value.connect_ssh.side_effect = SSHConnectionError("auth rejected")
    manager = OobSshConnectionManager(
        system_info=system_info,
        connection_args=SSHConnectionParams(
            hostname="bmc.example.com", username="admin", password=SecretStr(SECRET)
        ),
    )

    result = manager.connect()

    assert result.status == ExecutionStatus.EXECUTION_FAILURE
    assert manager.connection is None
    critical_events = [event for event in result.events if event.priority == EventPriority.CRITICAL]
    assert len(critical_events) == 1
    assert critical_events[0].data["hostname"] == "bmc.example.com"
    assert SECRET not in str(critical_events[0].data)
    assert SECRET not in critical_events[0].description
    mock_shell.return_value.client.close.assert_called_once()


@patch(REMOTE_SHELL)
def test_redfish_params_still_map_to_ssh_on_port_22(mock_shell, system_info: SystemInfo) -> None:
    """Redfish parameters keep working: host and credentials are reused for SSH on port 22."""
    mock_shell.return_value = MagicMock()
    manager = OobSshConnectionManager(
        system_info=system_info,
        connection_args=RedfishConnectionParams(host="bmc.example.com", username="admin"),
    )

    result = manager.connect()

    assert result.status == ExecutionStatus.OK
    built_ssh_params = mock_shell.call_args.args[0]
    assert built_ssh_params.hostname == "bmc.example.com"
    assert built_ssh_params.username == "admin"
    assert built_ssh_params.port == 22

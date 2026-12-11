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
import base64
import json
import os
import pty
import re
import select
import subprocess
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest
from paramiko import PKey
from pydantic import SecretStr

from nodescraper.connection.inband.inband import BinaryFileArtifact, CommandArtifact
from nodescraper.connection.inband.inbandremote import SSHConnectionError
from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_ssh.amc_manager import AmcInBandConnectionManager
from nodescraper.connection.oob_ssh.amc_params import AmcInBandConnectionParams
from nodescraper.connection.oob_ssh.amc_shell_hop import (
    AmcShellHopConnectionManager,
    ShellHopConnection,
    open_amc_shell_hop,
)
from nodescraper.connection.oob_ssh.bmc_relay import ChannelMode
from nodescraper.enums import (
    ExecutionStatus,
    OSFamily,
    SystemInteractionLevel,
    SystemLocation,
)
from nodescraper.models import SystemInfo, TaskResult
from nodescraper.plugins.generic_collection import (
    AmcOobGenericCollectionPlugin,
    CommandSpec,
    GenericCollectionCollector,
    GenericCollectionCollectorArgs,
)
from nodescraper.plugins.ooband.bmc_archive import (
    BmcArchiveCollector,
    PathSpec,
)
from nodescraper.plugins.ooband.bmc_journalctl.bmc_journalctl_plugin import (
    AmcJournalctlPlugin,
)


class ScriptedChannel:
    """PTY stand-in that answers the shell-hop login and command sentinels."""

    def __init__(
        self,
        password: str = "secret",
        exit_code: int = 0,
        output: str = "hello",
        reject: bool = False,
        noise_lines: tuple[str, ...] = ("Jan 01 00:00:00 amc kernel: noise",),
    ) -> None:
        self.password = password
        self.exit_code = exit_code
        self.output = output
        self.reject = reject
        self.noise_lines = noise_lines
        self.sent: list[str] = []
        self.pending = b""
        self.closed = False

    def send(self, data: str) -> None:
        self.sent.append(data)
        if data.startswith("exec ssh ") and not self.pending:
            self.pending = b"Are you sure you want to continue connecting (yes/no)? "
        elif data.strip() == "yes":
            self.pending = b"password: "
        elif data.strip() == self.password:
            self.pending = b"Permission denied\n" if self.reject else b"amc:~# \n"
        elif "__NS_S_" in data:
            start_match = re.search(r"__NS_S_[0-9a-f]+__", data)
            end_match = re.search(r"__NS_E_[0-9a-f]+__", data)
            prefix_match = re.search(r"__NS_L_[0-9a-f]+__", data)
            if start_match is None or end_match is None or prefix_match is None:
                return
            reply = [data, start_match.group(0), *self.noise_lines]
            for line in self.output.split("\n"):
                reply.append(f"{prefix_match.group(0)}{line}")
                reply.extend(self.noise_lines)
            reply.append(f"{end_match.group(0)}:{self.exit_code}")
            self.pending = ("\n".join(reply) + "\n").encode()

    def recv_ready(self) -> bool:
        return bool(self.pending)

    def recv(self, nbytes: int) -> bytes:
        chunk = self.pending[:nbytes]
        self.pending = self.pending[nbytes:]
        return chunk

    def close(self) -> None:
        self.closed = True


class _RealShellChannel:
    """Channel that runs each framed script in a POSIX shell and replies like a PTY would."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.pending = b""

    def send(self, data: str) -> None:
        self.sent.append(data)
        if "__NS_S_" not in data:
            return
        completed = subprocess.run(
            ["/bin/sh", "-c", data], capture_output=True, check=False, timeout=10
        )
        self.pending = b"\x1b[?2004l\r" + completed.stdout.replace(b"\n", b"\r\n")

    def recv_ready(self) -> bool:
        return bool(self.pending)

    def recv(self, nbytes: int) -> bytes:
        chunk = self.pending[:nbytes]
        self.pending = self.pending[nbytes:]
        return chunk


class _InteractiveBashChannel:
    """Channel backed by an interactive bash on a pseudo terminal, so PS2 prompts appear."""

    def __init__(self) -> None:
        master_fd, slave_fd = pty.openpty()
        self.master_fd = master_fd
        environment = {"PATH": os.environ["PATH"], "TERM": "dumb", "PS1": "$ ", "PS2": "> "}
        self.process = subprocess.Popen(
            ["bash", "--norc", "--noprofile", "--noediting", "-i"],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=environment,
            close_fds=True,
        )
        os.close(slave_fd)
        self._discard_pending_output(idle_seconds=0.3)

    def _discard_pending_output(self, idle_seconds: float) -> None:
        while select.select([self.master_fd], [], [], idle_seconds)[0]:
            os.read(self.master_fd, 65536)

    def send(self, data: str) -> None:
        os.write(self.master_fd, data.encode())

    def recv_ready(self) -> bool:
        return bool(select.select([self.master_fd], [], [], 0)[0])

    def recv(self, nbytes: int) -> bytes:
        return os.read(self.master_fd, nbytes)

    def close(self) -> None:
        self.process.kill()
        self.process.wait()
        os.close(self.master_fd)


class _SilentChannel:
    """Channel that never answers, like a command that does not finish."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, data: str) -> None:
        self.sent.append(data)

    def recv_ready(self) -> bool:
        return False

    def recv(self, nbytes: int) -> bytes:
        return b""


class _ChannelThatCannotInterrupt(_SilentChannel):
    """Silent channel whose Ctrl-C send fails, like a socket that was closed under the shell."""

    def __init__(self) -> None:
        super().__init__()
        self.closed = False

    def send(self, data: str) -> None:
        super().send(data)
        if data == "\x03":
            raise OSError("socket is closed")

    def close(self) -> None:
        self.closed = True


class _SplitChunkChannel:
    """Channel that delivers one command reply in two reads."""

    def __init__(
        self,
        output: str = "line",
        exit_code_text: str = "141",
        split_output: bool = False,
    ) -> None:
        self.output = output
        self.exit_code_text = exit_code_text
        self.split_output = split_output
        self.sent: list[str] = []
        self.chunks: list[bytes] = []

    def send(self, data: str) -> None:
        self.sent.append(data)
        start_match = re.search(r"__NS_S_[0-9a-f]+__", data)
        end_match = re.search(r"__NS_E_[0-9a-f]+__", data)
        prefix_match = re.search(r"__NS_L_[0-9a-f]+__", data)
        if start_match is None or end_match is None or prefix_match is None:
            return
        start = start_match.group(0)
        end = end_match.group(0)
        prefix = prefix_match.group(0)
        payload = f"{start}\n{prefix}{self.output}\n{end}:{self.exit_code_text}\n".encode()
        if self.split_output:
            cut = payload.index(self.output.encode()) + 1
        else:
            marker = f"{end}:1".encode()
            cut = payload.index(marker) + len(marker)
        self.chunks = [payload[:cut], payload[cut:]]

    def recv_ready(self) -> bool:
        return bool(self.chunks)

    def recv(self, nbytes: int) -> bytes:
        return self.chunks.pop(0)


def _system_info() -> SystemInfo:
    return SystemInfo(name="bmc-under-test", location=SystemLocation.LOCAL)


def _params(mode: ChannelMode = ChannelMode.AUTO) -> AmcInBandConnectionParams:
    return AmcInBandConnectionParams(
        bmc_ssh=SSHConnectionParams(
            hostname="10.1.1.8",
            username="root",
            password=SecretStr("bmc-secret"),
        ),
        amc_username="root",
        amc_password=SecretStr("secret"),
        channel_mode=mode,
    )


def test_shell_hop_runs_command_and_drops_console_noise():
    channel = ScriptedChannel(exit_code=3, output="journal line")
    client = MagicMock()
    client.invoke_shell.return_value = channel

    hop = open_amc_shell_hop(client, "192.168.31.1", "root", "secret", timeout=2)
    result = hop.run_command("journalctl --no-pager -q")

    assert result.exit_code == 3
    assert result.stdout == "journal line"
    assert "noise" not in result.stdout
    ssh_command = next(line for line in channel.sent if line.startswith("exec ssh "))
    assert "-p 22 " in ssh_command
    assert "StrictHostKeyChecking=no" in ssh_command
    assert any(line.strip() == "secret" for line in channel.sent)


def test_shell_hop_rejects_a_bad_password():
    channel = ScriptedChannel(reject=True)
    client = MagicMock()
    client.invoke_shell.return_value = channel

    with pytest.raises(SSHConnectionError):
        open_amc_shell_hop(client, "192.168.31.1", "root", "secret", timeout=2)
    assert channel.closed


def test_shell_hop_reads_a_file():
    channel = ScriptedChannel(output="payload")
    connection = ShellHopConnection(channel)
    artifact = connection.read_file("/var/log/demo.txt")

    assert artifact.contents_str() == "payload"
    assert "cat " in channel.sent[-1]


class _OdFallbackChannel(ScriptedChannel):
    """Mimics an AMC with no base64 and a BusyBox od that only accepts -b and -v."""

    def __init__(self, payload: bytes, od_output: Optional[str] = None) -> None:
        super().__init__()
        self.payload = payload
        self.od_output = od_output

    def send(self, data: str) -> None:
        if "base64" in data:
            self.output = "-sh: base64: command not found"
            self.exit_code = 127
        elif "od -An" in data or "-tx1" in data:
            self.output = "od: invalid option -- 'A'\nBusyBox v1.37.0 () multi-call binary."
            self.exit_code = 1
        elif "od -b -v" in data:
            lines = []
            for index in range(0, len(self.payload), 16):
                chunk = self.payload[index : index + 16]
                octal = " ".join(f"{byte:03o}" for byte in chunk)
                lines.append(f"{index:07o} {octal}")
            lines.append(f"{len(self.payload):07o}")
            self.output = self.od_output if self.od_output is not None else "\n".join(lines)
            self.exit_code = 0
        super().send(data)


def test_shell_hop_reads_binary_archive_bytes():
    payload = b"\x1f\x8b\x08\x00gzip-bytes\xff\xfe"
    wrapped = base64.b64encode(payload).decode("ascii")
    wrapped = "\n".join(wrapped[index : index + 4] for index in range(0, len(wrapped), 4))
    channel = ScriptedChannel(output=wrapped)
    connection = ShellHopConnection(channel)

    artifact = connection.read_file("/tmp/archive.tar.gz", encoding=None, strip=False)

    assert isinstance(artifact, BinaryFileArtifact)
    assert artifact.contents == payload
    assert "base64 < /tmp/archive.tar.gz" in channel.sent[-1]


def test_shell_hop_reads_binary_with_od_when_base64_is_missing():
    payload = bytes(range(256)) + b"\x1f\x8b\x08\x00gzip-bytes\xff\xfe"
    channel = _OdFallbackChannel(payload)
    connection = ShellHopConnection(channel)

    artifact = connection.read_file("/tmp/archive.tar.gz", encoding=None, strip=False)

    assert isinstance(artifact, BinaryFileArtifact)
    assert artifact.contents == payload
    assert any("base64 < /tmp/archive.tar.gz" in sent for sent in channel.sent)
    assert any("od -b -v < /tmp/archive.tar.gz" in sent for sent in channel.sent)
    assert not any("od -An" in sent for sent in channel.sent)


def test_shell_hop_od_fallback_rejects_a_corrupt_dump():
    channel = _OdFallbackChannel(b"", od_output="0000000 777")

    with pytest.raises(OSError):
        ShellHopConnection(channel).read_file("/tmp/archive.tar.gz", encoding=None, strip=False)


def test_archive_collector_reads_gzip_through_shell_hop(monkeypatch):
    payload = b"\x1f\x8b\x08\x00from-shell-hop"
    channel = ScriptedChannel(output=base64.b64encode(payload).decode("ascii"))
    monkeypatch.setattr(
        "nodescraper.base.inbandcollectortask.InBandDataCollector.__init__",
        lambda self, *args, **kwargs: None,
    )
    archive_collector = BmcArchiveCollector(
        system_info=SystemInfo(
            hostname="bmc",
            location=SystemLocation.REMOTE,
            os_family=OSFamily.LINUX,
        ),
        connection=None,
    )
    archive_collector.connection = ShellHopConnection(channel)
    archive_collector.parent = None
    archive_collector.task_result_hooks = []
    archive_collector.result = TaskResult(task=BmcArchiveCollector.__name__, parent=None)
    archive_collector.result.status = ExecutionStatus.OK
    archive_collector.result.message = ""
    archive_collector.logger = MagicMock()
    archive_collector._run_sut_cmd = MagicMock(
        side_effect=[
            CommandArtifact(command="test -e", stdout="", stderr="", exit_code=0),
            CommandArtifact(
                command="tar cf - --ignore-failed-read /dev/null",
                stdout="",
                stderr="",
                exit_code=0,
            ),
            CommandArtifact(command="tar", stdout="", stderr="", exit_code=0),
            CommandArtifact(command="rm -f", stdout="", stderr="", exit_code=0),
        ]
    )
    archive_collector._log_event = MagicMock()

    result, archive = archive_collector._collect_path(
        PathSpec(name="archive_alpha", path="/data/example_a"),
        default_sudo=False,
        default_timeout=600,
        default_skip_if_missing=False,
        default_ignore_failed_read=True,
    )

    assert result.success is True
    assert result.size_bytes == len(payload)
    assert archive is not None
    assert archive.contents == payload


def test_shell_hop_read_file_can_keep_surrounding_whitespace():
    channel = ScriptedChannel(output="  padded  ")
    connection = ShellHopConnection(channel)
    artifact = connection.read_file("/var/log/demo.txt", strip=False)

    assert artifact.contents_str() == "  padded  "


def test_shell_hop_uses_the_configured_port():
    channel = ScriptedChannel()
    client = MagicMock()
    client.invoke_shell.return_value = channel

    open_amc_shell_hop(client, "192.168.31.1", "root", "secret", timeout=2, port=2222)

    ssh_command = next(line for line in channel.sent if line.startswith("exec ssh "))
    assert "-p 2222 " in ssh_command


def test_shell_hop_login_lowers_the_console_log_level_by_default():
    channel = ScriptedChannel()
    client = MagicMock()
    client.invoke_shell.return_value = channel

    open_amc_shell_hop(client, "192.168.31.1", "root", "secret", timeout=2)

    assert any(line.startswith("dmesg -n 1") for line in channel.sent)


def test_shell_hop_login_leaves_the_console_log_level_alone_when_not_quieting():
    channel = ScriptedChannel()
    client = MagicMock()
    client.invoke_shell.return_value = channel

    open_amc_shell_hop(client, "192.168.31.1", "root", "secret", timeout=2, quiet_console=False)

    assert not any("dmesg" in line for line in channel.sent)
    assert any(line.strip() == "secret" for line in channel.sent)


@pytest.mark.parametrize(
    "level, expect_quiet_console",
    [
        (SystemInteractionLevel.PASSIVE, False),
        (SystemInteractionLevel.INTERACTIVE, True),
        (SystemInteractionLevel.DISRUPTIVE, True),
    ],
)
@patch("nodescraper.connection.oob_ssh.amc_shell_hop.RemoteShell")
@patch("nodescraper.connection.oob_ssh.amc_shell_hop.open_amc_shell_hop")
def test_shell_hop_connection_manager_quiets_the_console_only_when_the_level_allows_it(
    mock_hop, mock_remote, level, expect_quiet_console
):
    mock_hop.return_value = ShellHopConnection(ScriptedChannel())
    manager = AmcShellHopConnectionManager(system_info=_system_info(), connection_args=_params())
    manager.system_interaction_level = level

    manager.connect()

    assert mock_hop.call_args.kwargs["quiet_console"] is expect_quiet_console


@patch("nodescraper.connection.oob_ssh.amc_shell_hop.RemoteShell")
@patch("nodescraper.connection.oob_ssh.amc_shell_hop.open_amc_shell_hop")
def test_shell_hop_connection_manager_quiets_the_console_without_a_run_level(mock_hop, mock_remote):
    mock_hop.return_value = ShellHopConnection(ScriptedChannel())
    manager = AmcShellHopConnectionManager(system_info=_system_info(), connection_args=_params())

    manager.connect()

    assert mock_hop.call_args.kwargs["quiet_console"] is True


@pytest.mark.parametrize(
    "level, expect_dmesg",
    [
        (SystemInteractionLevel.PASSIVE, False),
        (SystemInteractionLevel.INTERACTIVE, True),
        (SystemInteractionLevel.DISRUPTIVE, True),
    ],
)
@patch("nodescraper.connection.oob_ssh.amc_shell_hop.RemoteShell")
def test_generic_amc_plugin_shell_hop_fallback_respects_the_run_interaction_level(
    mock_remote, system_info, level, expect_dmesg
):
    channel = ScriptedChannel(output="6.6.0-example")
    mock_remote.return_value.client.invoke_shell.return_value = channel

    primary_manager = MagicMock()
    primary_manager.connection = None
    primary_manager.connection_args = _params()
    primary_manager.result = TaskResult(status=ExecutionStatus.UNSET)

    def fail_to_connect():
        primary_manager.result.status = ExecutionStatus.EXECUTION_FAILURE
        return primary_manager.result

    primary_manager.connect.side_effect = fail_to_connect

    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=primary_manager
    )
    plugin.run(
        collection_args={
            "commands": [
                {
                    "name": "kernel_release",
                    "command": "uname -r",
                    "required_interaction_level": "PASSIVE",
                }
            ]
        },
        system_interaction_level=level,
        analysis=False,
    )

    assert any("dmesg -n 1" in line for line in channel.sent) is expect_dmesg
    assert any("uname -r" in line for line in channel.sent)
    assert plugin.data.results[0].stdout == "6.6.0-example"
    assert primary_manager.system_interaction_level == level


_TIMESTAMPED_ERROR_LINE = "[    1.000000] error: link down"
_CONSOLE_MESSAGES = (
    "[    5.000000] usb 1-1: reset high-speed USB device",
    "Dec 04 12:00:00 amc daemon.notice: service restarted",
    "<4>kernel: console message",
)


def _failing_primary_manager() -> MagicMock:
    primary_manager = MagicMock()
    primary_manager.connection = None
    primary_manager.connection_args = _params()
    primary_manager.result = TaskResult(status=ExecutionStatus.UNSET)

    def fail_to_connect():
        primary_manager.result.status = ExecutionStatus.EXECUTION_FAILURE
        return primary_manager.result

    primary_manager.connect.side_effect = fail_to_connect
    return primary_manager


def test_shell_hop_keeps_timestamped_command_lines_and_drops_console_messages():
    channel = ScriptedChannel(output=_TIMESTAMPED_ERROR_LINE, noise_lines=_CONSOLE_MESSAGES)

    result = ShellHopConnection(channel).run_command("dmesg")

    assert result.stdout == _TIMESTAMPED_ERROR_LINE


def test_shell_hop_returns_exact_output_with_console_messages_interleaved():
    channel = ScriptedChannel(output="active", noise_lines=_CONSOLE_MESSAGES)

    result = ShellHopConnection(channel).run_command("systemctl is-active example.service")

    assert result.stdout == "active"
    assert result.exit_code == 0


def test_shell_hop_keeps_blank_and_indented_lines_when_not_stripping():
    channel = ScriptedChannel(output="alpha\n  beta\n\ngamma", noise_lines=_CONSOLE_MESSAGES)

    result = ShellHopConnection(channel).run_command("cat /etc/example", strip=False)

    assert result.stdout == "alpha\n  beta\n\ngamma"


def test_shell_hop_frames_the_command_output_with_a_per_run_prefix():
    first_channel = ScriptedChannel()
    second_channel = ScriptedChannel()

    ShellHopConnection(first_channel).run_command("uname -r")
    ShellHopConnection(second_channel).run_command("uname -r")

    first_prefix = re.search(r"__NS_L_[0-9a-f]+__", first_channel.sent[-1])
    second_prefix = re.search(r"__NS_L_[0-9a-f]+__", second_channel.sent[-1])
    assert first_prefix is not None and second_prefix is not None
    assert first_prefix.group(0) != second_prefix.group(0)
    assert "2>&1" in first_channel.sent[-1]


def test_shell_hop_runs_a_command_that_ends_in_a_shell_comment_and_the_next_one():
    hop = ShellHopConnection(_RealShellChannel())

    commented = hop.run_command("echo hello # list the files")
    following = hop.run_command("echo after")

    assert (commented.stdout, commented.exit_code) == ("hello", 0)
    assert (following.stdout, following.exit_code) == ("after", 0)


def test_shell_hop_keeps_the_exit_code_and_output_of_a_failing_command():
    hop = ShellHopConnection(_RealShellChannel())

    result = hop.run_command("echo partial; exit 3")

    assert (result.stdout, result.exit_code) == ("partial", 3)


@pytest.mark.parametrize(
    "command, expected",
    [
        ("printf 'progress 10%%\\rdone\\n'", "progress 10%\rdone"),
        ("printf 'first\\fsecond\\n'", "first\x0csecond"),
    ],
)
def test_shell_hop_keeps_output_after_carriage_return_and_form_feed(command, expected):
    hop = ShellHopConnection(_RealShellChannel())

    result = hop.run_command(command)

    assert result.stdout == expected


def test_shell_hop_interrupts_the_shell_when_a_command_times_out():
    channel = _SilentChannel()

    result = ShellHopConnection(channel).run_command("read answer", timeout=0)

    assert result.exit_code == 124
    assert channel.sent[-1] == "\x03"


def test_shell_hop_closes_the_channel_when_the_interrupt_cannot_be_sent():
    channel = _ChannelThatCannotInterrupt()
    hop = ShellHopConnection(channel)

    result = hop.run_command("read answer", timeout=0)

    assert result.exit_code == 124
    assert "interrupt failed, channel closed" in result.stderr
    assert "socket is closed" in result.stderr
    assert channel.closed is True


def test_shell_hop_refuses_new_commands_after_a_failed_interrupt():
    channel = _ChannelThatCannotInterrupt()
    hop = ShellHopConnection(channel)
    hop.run_command("read answer", timeout=0)
    sent_before_next_command = len(channel.sent)

    result = hop.run_command("echo next", timeout=0)

    assert result.exit_code == 124
    assert result.stderr == "AMC shell channel was closed after a failed interrupt"
    assert len(channel.sent) == sent_before_next_command


@pytest.mark.parametrize(
    "command, expected",
    [
        ("printf 'alpha\\n\\n'", "alpha\n\n"),
        ("printf 'alpha\\n'", "alpha\n"),
        ("printf 'alpha'", "alpha"),
        ("printf ''", ""),
    ],
)
def test_shell_hop_keeps_trailing_newlines_when_strip_is_off(command, expected):
    hop = ShellHopConnection(_RealShellChannel())

    result = hop.run_command(command, strip=False)

    assert result.stdout == expected


def test_shell_hop_keeps_trailing_newlines_and_the_exit_code_of_a_failing_command():
    hop = ShellHopConnection(_RealShellChannel())

    result = hop.run_command("echo partial; exit 3", strip=False)

    assert (result.stdout, result.exit_code) == ("partial\n", 3)


def test_shell_hop_reads_output_when_the_shell_prints_a_continuation_prompt():
    channel = _InteractiveBashChannel()
    try:
        result = ShellHopConnection(channel).run_command("echo hello", timeout=10)
    finally:
        channel.close()

    assert (result.stdout, result.exit_code) == ("hello", 0)


def test_shell_hop_runs_sudo_without_prompting_for_a_password():
    channel = ScriptedChannel()

    ShellHopConnection(channel).run_command("whoami", sudo=True)

    assert "sudo -n whoami" in channel.sent[-1]


def test_generic_collector_gets_exact_output_through_the_shell_hop(system_info):
    hop = ShellHopConnection(ScriptedChannel(output="active", noise_lines=_CONSOLE_MESSAGES))
    collector = GenericCollectionCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.INTERACTIVE,
        connection=hop,
    )

    result, data = collector.collect_data(
        GenericCollectionCollectorArgs(
            commands=[
                CommandSpec(name="service_state", command="systemctl is-active example.service")
            ]
        )
    )

    assert result.status == ExecutionStatus.OK
    assert data.results[0].stdout == "active"


@patch("nodescraper.connection.oob_ssh.amc_shell_hop.RemoteShell")
def test_generic_amc_plugin_exact_check_passes_with_console_messages_interleaved(
    mock_remote, system_info
):
    channel = ScriptedChannel(output="active", noise_lines=_CONSOLE_MESSAGES)
    mock_remote.return_value.client.invoke_shell.return_value = channel
    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_failing_primary_manager()
    )

    plugin.run(
        collection_args={
            "commands": [
                {"name": "service_state", "command": "systemctl is-active example.service"}
            ]
        },
        analysis_args={"checks": [{"name": "service_state", "expected": "active"}]},
    )

    assert plugin.data.results[0].stdout == "active"
    assert plugin.analysis_result.status == ExecutionStatus.OK


@patch("nodescraper.connection.oob_ssh.amc_shell_hop.RemoteShell")
def test_generic_amc_plugin_error_check_sees_timestamped_dmesg_lines_through_the_shell_hop(
    mock_remote, system_info
):
    channel = ScriptedChannel(output=_TIMESTAMPED_ERROR_LINE, noise_lines=_CONSOLE_MESSAGES)
    mock_remote.return_value.client.invoke_shell.return_value = channel
    plugin = AmcOobGenericCollectionPlugin(
        system_info=system_info, connection_manager=_failing_primary_manager()
    )

    plugin.run(
        collection_args={"commands": [{"name": "kernel_log", "command": "dmesg"}]},
        analysis_args={"checks": [{"name": "kernel_log", "must_not_contain": "error"}]},
    )

    assert plugin.data.results[0].stdout == _TIMESTAMPED_ERROR_LINE
    assert plugin.analysis_result.status == ExecutionStatus.ERROR


def test_shell_hop_treats_a_closed_session_as_login_failure():
    channel = ScriptedChannel()
    channel.recv_ready = lambda: True
    channel.recv = lambda nbytes: b""
    client = MagicMock()
    client.invoke_shell.return_value = channel

    with pytest.raises(SSHConnectionError, match="AMC SSH session closed"):
        open_amc_shell_hop(client, "192.168.31.1", "root", "secret", timeout=2)
    assert channel.closed


def test_shell_hop_waits_for_a_complete_exit_sentinel():
    channel = _SplitChunkChannel(exit_code_text="141")
    result = ShellHopConnection(channel).run_command("true")

    assert result.exit_code == 141
    assert result.stdout == "line"


def test_shell_hop_joins_a_character_split_across_reads():
    channel = _SplitChunkChannel(output="\u2603", split_output=True)
    result = ShellHopConnection(channel).run_command("printf")

    assert result.stdout == "\u2603"


@patch("nodescraper.connection.oob_ssh.amc_shell_hop.RemoteShell")
@patch("nodescraper.connection.oob_ssh.amc_shell_hop.open_amc_shell_hop")
def test_shell_hop_connection_manager_logs_into_the_amc(mock_hop, mock_remote):
    bmc = MagicMock()
    mock_remote.return_value = bmc
    hop = ShellHopConnection(ScriptedChannel())
    mock_hop.return_value = hop

    manager = AmcShellHopConnectionManager(system_info=_system_info(), connection_args=_params())
    result = manager.connect()

    assert result.status == ExecutionStatus.OK
    assert manager.connection is hop
    mock_remote.return_value.connect_ssh.assert_called_once()
    mock_hop.assert_called_once()
    assert mock_hop.call_args.kwargs["port"] == 22


def test_shell_hop_connection_manager_requires_a_password():
    params = _params()
    params.amc_password = None
    params.amc_key_filename = "/tmp/dummy-key"
    manager = AmcShellHopConnectionManager(system_info=_system_info(), connection_args=params)
    result = manager.connect()

    assert result.status == ExecutionStatus.EXECUTION_FAILURE
    assert manager.connection is None


@patch("nodescraper.connection.oob_ssh.amc_manager.AmcRemoteShell")
@patch("nodescraper.connection.oob_ssh.amc_manager.open_relay_channel")
@patch("nodescraper.connection.oob_ssh.amc_manager.RemoteShell")
def test_direct_mode_does_not_shell_hop(mock_remote, mock_relay, mock_amc):
    bmc = MagicMock()
    bmc.client.get_transport.return_value = MagicMock()
    mock_remote.return_value = bmc
    mock_relay.return_value = (MagicMock(), ChannelMode.DIRECT_TCPIP)
    mock_amc.return_value.connect_ssh.side_effect = SSHConnectionError("tunnel closed")

    manager = AmcInBandConnectionManager(
        system_info=_system_info(),
        connection_args=_params(ChannelMode.DIRECT_TCPIP),
    )
    result = manager.connect()

    assert result.status == ExecutionStatus.EXECUTION_FAILURE
    assert manager.connection is None


def test_amc_journal_plugin_falls_back_to_the_shell_hop_connection(system_info):
    assert AmcJournalctlPlugin.FALLBACK_CONNECTION_TYPE is AmcShellHopConnectionManager

    primary = MagicMock()
    primary.connection = None
    primary.connection_args = _params()
    primary.result.status = ExecutionStatus.UNSET

    def fail_connect():
        primary.connection = None
        primary.result.status = ExecutionStatus.EXECUTION_FAILURE
        return primary.result

    primary.connect.side_effect = fail_connect
    created = {}

    class RecordingFallback:
        def __init__(self, **kwargs):
            self.connection_args = kwargs["connection_args"]
            self.connection = MagicMock()
            self.connection.run_command.return_value = CommandArtifact(
                command="journalctl", stdout="", stderr="", exit_code=0
            )
            self.result = MagicMock(status=ExecutionStatus.OK)
            self.closed = False
            created["manager"] = self

        def connect(self):
            return self.result

        def safe_disconnect(self):
            self.closed = True

    plugin = AmcJournalctlPlugin(system_info=system_info, connection_manager=primary)
    with patch.object(AmcJournalctlPlugin, "FALLBACK_CONNECTION_TYPE", RecordingFallback):
        result = plugin.collect()

    assert result.status == ExecutionStatus.OK
    assert created["manager"].closed is True
    assert created["manager"].connection.run_command.called


def test_amc_params_json_dump_masks_bmc_ssh_and_amc_secrets():
    params = AmcInBandConnectionParams(
        bmc_ssh=SSHConnectionParams(
            hostname="bmc.example.com",
            username="admin",
            password="sentinel-secret",
            pkey=MagicMock(spec=PKey),
        ),
        amc_username="admin",
        amc_password="sentinel-secret",
        amc_key_filename="/path/to/amc/key",
    )

    scrubbed = params.model_dump(mode="json")

    assert "sentinel-secret" not in json.dumps(scrubbed)
    assert scrubbed["bmc_ssh"]["password"] == "**********"
    assert scrubbed["bmc_ssh"]["pkey"] == "**********"
    assert scrubbed["bmc_ssh"]["hostname"] == "bmc.example.com"
    assert scrubbed["amc_password"] == "**********"
    assert scrubbed["amc_username"] == "admin"
    assert scrubbed["amc_key_filename"] == "/path/to/amc/key"


def test_amc_params_json_dump_keeps_unset_amc_password_as_none():
    params = AmcInBandConnectionParams(
        bmc_ssh=SSHConnectionParams(hostname="bmc.example.com", username="admin"),
        amc_username="admin",
        amc_key_filename="/path/to/amc/key",
    )

    scrubbed = params.model_dump(mode="json")

    assert scrubbed["amc_password"] is None
    assert scrubbed["amc_key_filename"] == "/path/to/amc/key"
    assert scrubbed["bmc_ssh"]["password"] is None
    assert scrubbed["bmc_ssh"]["pkey"] is None

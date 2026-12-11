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
import shlex
from unittest.mock import MagicMock

import paramiko
import pytest

from nodescraper.base import OOBSSHDataPlugin
from nodescraper.connection.inband.inband import BinaryFileArtifact, CommandArtifact
from nodescraper.connection.inband.inbandremote import SSHConnectionError
from nodescraper.enums import (
    EventPriority,
    ExecutionStatus,
    OSFamily,
    SystemInteractionLevel,
    SystemLocation,
)
from nodescraper.models import SystemInfo
from nodescraper.pluginregistry import PluginRegistry
from nodescraper.plugins.ooband.oob_cper import (
    CollectedCperFile,
    CperSourceSpec,
    OobCperAnalyzer,
    OobCperAnalyzerArgs,
    OobCperCollector,
    OobCperCollectorArgs,
    OobCperDataModel,
    OobCperPlugin,
)
from nodescraper.plugins.ooband.oob_cper import oob_cper_collector as collector_mod


class FakeShell:
    """In-memory remote filesystem answering the commands the collector uses."""

    def __init__(self, files, sftp_ok=True, links=None):
        self.files = dict(files)
        self.sftp_ok = sftp_ok
        # Symlinked directories: link path -> target directory.
        self.links = dict(links or {})
        self.commands = []
        self.client = MagicMock()

    def _dirs(self):
        dirs = set()
        for path in self.files:
            parent = os.path.dirname(path)
            while parent and parent != "/":
                dirs.add(parent)
                parent = os.path.dirname(parent)
        return dirs

    def run_command(self, command, sudo=False, timeout=30, strip=True):
        self.commands.append((command, sudo))
        words = shlex.split(command)
        arg = words[2] if words[0] == "test" else words[1]
        if command.startswith("test -d"):
            path = arg.rstrip("/")
            code = 0 if self.links.get(path, path) in self._dirs() else 1
            return CommandArtifact(command=command, stdout="", stderr="", exit_code=code)
        if command.startswith("find"):
            path = arg.rstrip("/")
            target = self.links.get(path)
            if target is not None and not arg.endswith("/"):
                # Like find, a symlink given without a trailing slash is not descended into.
                return CommandArtifact(command=command, stdout="", stderr="", exit_code=0)
            real = (target or path) + "/"
            out = "\n".join(
                path + "/" + p[len(real) :] for p in sorted(self.files) if p.startswith(real)
            )
            return CommandArtifact(command=command, stdout=out, stderr="", exit_code=0)
        if command.startswith("base64"):
            arg = self._resolve(arg)
            if arg not in self.files:
                return CommandArtifact(
                    command=command, stdout="", stderr="No such file", exit_code=1
                )
            out = base64.encodebytes(self.files[arg]).decode()
            return CommandArtifact(command=command, stdout=out, stderr="", exit_code=0)
        raise AssertionError(f"unexpected command {command}")

    def _resolve(self, path):
        for link, target in self.links.items():
            if path.startswith(link + "/"):
                return target + path[len(link) :]
        return path

    def read_file(self, filename, encoding="utf-8", strip=True):
        if not self.sftp_ok:
            raise IOError("SFTP subsystem unavailable")
        return BinaryFileArtifact(
            filename=os.path.basename(filename), contents=self.files[self._resolve(filename)]
        )


BMC_FILES = {
    "/var/lib/amd-bmc-ras/ras-error0.cper": b"cpu-cper-0",
    "/var/lib/amd-bmc-ras/index": b"1",
    "/var/cper/nic/nic0.cper": b"nic-cper",
}
AMC_FILES = {"/run/initramfs/cper/amd-amc-ras/gpu0.cper": b"amc-cper"}


def _make_collector(monkeypatch, connection):
    return OobCperCollector(
        system_info=SystemInfo(
            hostname="bmc", location=SystemLocation.REMOTE, os_family=OSFamily.LINUX
        ),
        connection=connection,
    )


def _priorities(result):
    return [e.priority for e in result.events]


def test_plugin_registers_and_defaults():
    assert OobCperPlugin.is_valid()
    assert issubclass(OobCperPlugin, OOBSSHDataPlugin)
    assert OobCperPlugin.ANALYZER is OobCperAnalyzer
    assert "OobCperPlugin" in PluginRegistry().plugins

    args = OobCperCollectorArgs()
    assert [(s.controller, s.path, s.fallback_paths) for s in args.sources] == [
        ("BMC", "/var/lib/amd-bmc-ras", []),
        ("BMC", "/var/lib/pldm-cper", ["/var/cper"]),
        ("AMC", "/var/lib/amd-amc-ras", []),
        ("AMC", "/run/initramfs/cper/amd-amc-ras", []),
    ]
    assert args.amc_username == "root"
    assert args.amc_password.get_secret_value() == "0penBmc"
    assert OobCperAnalyzerArgs().decode_cpers is True


def test_source_spec_rejects_bad_values():
    with pytest.raises(ValueError):
        CperSourceSpec(name="a/b", controller="BMC", path="/x")
    with pytest.raises(ValueError):
        CperSourceSpec(name="ok", controller="BMC", path="relative")
    with pytest.raises(ValueError):
        OobCperCollectorArgs(
            sources=[
                CperSourceSpec(name="dup", controller="BMC", path="/a"),
                CperSourceSpec(name="dup", controller="BMC", path="/b"),
            ]
        )


def test_collect_bmc_and_amc(monkeypatch):
    bmc = FakeShell(BMC_FILES)
    amc = FakeShell(AMC_FILES)
    collector = _make_collector(monkeypatch, bmc)
    monkeypatch.setattr(collector, "_open_amc_shell", lambda args: (amc, None))

    result, data = collector.collect_data(OobCperCollectorArgs())

    assert sorted(f.log_relpath for f in data.files) == [
        "cpers/AMC/amd-amc-ras_run_initramfs/gpu0.cper",
        "cpers/BMC/CPU_CPERs/ras-error0.cper",
        "cpers/BMC/NIC_CPERs/nic/nic0.cper",
    ]
    statuses = {(s.controller, s.name): s.status for s in data.sources}
    assert statuses == {
        ("BMC", "CPU_CPERs"): "collected",
        ("BMC", "NIC_CPERs"): "collected",
        ("AMC", "amd-amc-ras_var_lib"): "missing",
        ("AMC", "amd-amc-ras_run_initramfs"): "collected",
    }
    assert EventPriority.ERROR not in _priorities(result)
    assert "Collected 3 CPER file(s)" in result.message
    amc.client.close.assert_called_once()
    # Command artifacts say which controller ran each command.
    assert any(a.command.startswith("[AMC] find") for a in result.artifacts)


def test_symlinked_source_directory_is_followed(monkeypatch):
    """A source directory that is a symlink to persistent storage is listed through the link."""
    files = {
        "/mnt/persist/lib/amd-bmc-ras/ras-error0.cper": b"cpu-cper-0",
        "/mnt/persist/lib/amd-bmc-ras/ras_config0.json": b"{}",
    }
    shell = FakeShell(files, links={"/var/lib/amd-bmc-ras": "/mnt/persist/lib/amd-bmc-ras"})
    collector = _make_collector(monkeypatch, shell)
    bmc_only = [CperSourceSpec(name="CPU_CPERs", controller="BMC", path="/var/lib/amd-bmc-ras")]
    result, data = collector.collect_data(OobCperCollectorArgs(sources=bmc_only))

    source = data.sources[0]
    assert source.status == "collected"
    assert (source.file_count, source.cper_count) == (1, 1)
    (cper,) = data.cper_files
    assert cper.remote_path == "/var/lib/amd-bmc-ras/ras-error0.cper"
    assert cper.relative_path == "ras-error0.cper"
    assert cper.contents == b"cpu-cper-0"
    assert ("find '/var/lib/amd-bmc-ras/' -type f", False) in shell.commands


def test_symlinked_source_directory_without_files_is_empty(monkeypatch):
    """Following the link does not invent files: an empty target is still reported as empty."""
    shell = FakeShell(
        {"/mnt/persist/lib/amd-bmc-ras/ras_config0.json": b"{}"},
        links={"/var/lib/amd-bmc-ras": "/mnt/persist/lib/amd-bmc-ras"},
    )
    collector = _make_collector(monkeypatch, shell)
    bmc_only = [CperSourceSpec(name="CPU_CPERs", controller="BMC", path="/var/lib/amd-bmc-ras")]
    _, data = collector.collect_data(OobCperCollectorArgs(sources=bmc_only))

    assert data.sources[0].status == "empty"
    assert data.cper_files == []


NIC_SOURCE = CperSourceSpec(
    name="NIC_CPERs", controller="BMC", path="/var/lib/pldm-cper", fallback_paths=["/var/cper"]
)
PERSISTENT_LINK = {"/var/lib/pldm-cper": "/mnt/persist/lib/pldm-cper"}


def _collect_nic(monkeypatch, shell):
    collector = _make_collector(monkeypatch, shell)
    return collector.collect_data(OobCperCollectorArgs(sources=[NIC_SOURCE]))


def test_main_path_is_used_and_fallback_is_not_checked(monkeypatch):
    """New firmware: NIC CPERs in /var/lib/pldm-cper (a symlink); /var/cper is never looked at."""
    shell = FakeShell(
        {
            "/mnt/persist/lib/pldm-cper/nic-0.cper": b"nic-cper-0",
            "/mnt/persist/lib/pldm-cper/cper_state.json": b"{}",
            "/var/cper/old.cper": b"old",
        },
        links=PERSISTENT_LINK,
    )
    result, data = _collect_nic(monkeypatch, shell)

    source = data.sources[0]
    assert (source.status, source.path, source.cper_count) == (
        "collected",
        "/var/lib/pldm-cper",
        1,
    )
    assert source.paths_tried == ["/var/lib/pldm-cper"]
    assert [f.remote_path for f in data.cper_files] == ["/var/lib/pldm-cper/nic-0.cper"]
    assert not any("/var/cper" in command for command, _ in shell.commands)
    assert not any("fallback path" in e.description for e in result.events)


def test_missing_main_path_falls_back_to_older_path(monkeypatch):
    """Older firmware: no /var/lib/pldm-cper, NIC CPERs still in /var/cper."""
    shell = FakeShell({"/var/cper/nic/nic0.cper": b"nic-cper"})
    result, data = _collect_nic(monkeypatch, shell)

    source = data.sources[0]
    assert (source.status, source.path, source.cper_count) == ("collected", "/var/cper", 1)
    assert source.paths_tried == ["/var/lib/pldm-cper", "/var/cper"]
    (cper,) = data.cper_files
    assert (cper.source, cper.relative_path) == ("NIC_CPERs", "nic/nic0.cper")
    assert "BMC NIC_CPERs collected from fallback path /var/cper" in [
        e.description for e in result.events
    ]


def test_main_path_without_cpers_falls_back(monkeypatch):
    """The main directory exists but holds no CPERs, so the older path is still checked."""
    shell = FakeShell(
        {
            "/mnt/persist/lib/pldm-cper/cper_state.json": b"{}",
            "/var/cper/nic/nic0.cper": b"nic-cper",
        },
        links=PERSISTENT_LINK,
    )
    _, data = _collect_nic(monkeypatch, shell)

    source = data.sources[0]
    assert (source.status, source.path) == ("collected", "/var/cper")
    assert [f.contents for f in data.cper_files] == [b"nic-cper"]


def test_all_paths_missing_reports_main_path(monkeypatch):
    _, data = _collect_nic(monkeypatch, FakeShell({"/var/lib/amd-bmc-ras/x.cper": b"x"}))

    source = data.sources[0]
    assert (source.status, source.path) == ("missing", "/var/lib/pldm-cper")
    assert source.paths_tried == ["/var/lib/pldm-cper", "/var/cper"]
    assert data.cper_files == []


def test_empty_main_path_and_missing_fallback_is_empty(monkeypatch):
    shell = FakeShell({"/mnt/persist/lib/pldm-cper/cper_state.json": b"{}"}, links=PERSISTENT_LINK)
    _, data = _collect_nic(monkeypatch, shell)

    source = data.sources[0]
    assert (source.status, source.path) == ("empty", "/var/lib/pldm-cper")
    assert source.paths_tried == ["/var/lib/pldm-cper", "/var/cper"]


class PldmListingFailsShell(FakeShell):
    """Listing the main NIC directory fails outright."""

    def run_command(self, command, sudo=False, timeout=30, strip=True):
        if command.startswith("find") and "pldm-cper" in command:
            self.commands.append((command, sudo))
            return CommandArtifact(
                command=command, stdout="", stderr="find: Permission denied", exit_code=1
            )
        return super().run_command(command, sudo=sudo, timeout=timeout, strip=strip)


def test_error_on_main_path_is_reported_not_hidden_by_fallback(monkeypatch):
    shell = PldmListingFailsShell(
        {
            "/mnt/persist/lib/pldm-cper/nic-0.cper": b"nic-cper-0",
            "/var/cper/nic/nic0.cper": b"nic-cper",
        },
        links=PERSISTENT_LINK,
    )
    _, data = _collect_nic(monkeypatch, shell)

    source = data.sources[0]
    assert (source.status, source.path) == ("error", "/var/lib/pldm-cper")
    assert source.paths_tried == ["/var/lib/pldm-cper"]
    assert data.cper_files == []


@pytest.mark.parametrize(
    "fallback_paths",
    [["var/cper"], ["/var/lib/pldm-cper/"], ["/var/cper", "/var/cper"]],
)
def test_source_spec_rejects_bad_fallback_paths(fallback_paths):
    with pytest.raises(ValueError):
        CperSourceSpec(
            name="NIC_CPERs",
            controller="BMC",
            path="/var/lib/pldm-cper",
            fallback_paths=fallback_paths,
        )


def test_cper_files_only_false_copies_everything(monkeypatch):
    collector = _make_collector(monkeypatch, FakeShell(BMC_FILES))
    args = OobCperCollectorArgs(
        sources=[CperSourceSpec(name="CPU_CPERs", controller="BMC", path="/var/lib/amd-bmc-ras")],
        cper_files_only=False,
    )
    _, data = collector.collect_data(args)
    assert {f.relative_path for f in data.files} == {"index", "ras-error0.cper"}
    assert data.sources[0].cper_count == 1 and data.sources[0].file_count == 2


def test_base64_fallback_when_sftp_fails(monkeypatch):
    bmc = FakeShell(BMC_FILES, sftp_ok=False)
    collector = _make_collector(monkeypatch, bmc)
    args = OobCperCollectorArgs(
        sources=[CperSourceSpec(name="NIC_CPERs", controller="BMC", path="/var/cper")], sudo=True
    )
    _, data = collector.collect_data(args)
    assert data.files[0].contents == b"nic-cper"
    assert ("base64 '/var/cper/nic/nic0.cper'", True) in bmc.commands


def test_amc_failure_still_collects_bmc_and_reports_reason(monkeypatch):
    collector = _make_collector(monkeypatch, FakeShell(BMC_FILES))
    monkeypatch.setattr(collector, "_open_amc_shell", lambda args: (None, "the AMC is unplugged"))

    result, data = collector.collect_data(OobCperCollectorArgs())

    assert len(data.cper_files) == 2
    errors = [e for e in result.events if e.priority == EventPriority.ERROR]
    assert len(errors) == 1
    assert errors[0].description == "AMC CPERs not collected: the AMC is unplugged"
    assert [s.status for s in data.sources if s.controller == "AMC"] == ["error", "error"]
    assert "failed: AMC/amd-amc-ras_var_lib, AMC/amd-amc-ras_run_initramfs" in result.message


@pytest.mark.parametrize(
    "code, expected",
    [
        (2, "could not open a TCP connection to the AMC at 192.168.31.1:22"),
        (4, "rejected the tunnel to the AMC"),
    ],
)
def test_open_amc_shell_tunnel_errors(monkeypatch, code, expected):
    bmc = FakeShell({})
    transport = bmc.client.get_transport.return_value
    transport.is_active.return_value = True
    transport.open_channel.side_effect = paramiko.ChannelException(code, "nope")
    collector = _make_collector(monkeypatch, bmc)

    shell, reason = collector._open_amc_shell(OobCperCollectorArgs())
    assert shell is None
    assert expected in reason


def test_open_amc_shell_falls_back_to_exec_relay(monkeypatch):
    """When the BMC prohibits port forwarding, the tunnel is relayed through a command on the BMC."""
    bmc = FakeShell({})
    transport = bmc.client.get_transport.return_value
    transport.is_active.return_value = True
    transport.open_channel.side_effect = paramiko.ChannelException(1, "prohibited")
    transport.open_session.side_effect = paramiko.SSHException("session refused")
    collector = _make_collector(monkeypatch, bmc)

    shell, reason = collector._open_amc_shell(OobCperCollectorArgs())
    assert shell is None
    transport.open_session.assert_called_once()
    assert "opening a tunnel through the BMC to the AMC at 192.168.31.1:22 failed" in reason


def test_open_amc_shell_no_bmc_session(monkeypatch):
    bmc = FakeShell({})
    bmc.client.get_transport.return_value = None
    collector = _make_collector(monkeypatch, bmc)
    shell, reason = collector._open_amc_shell(OobCperCollectorArgs())
    assert shell is None and "SSH session to the BMC is not open" in reason


@pytest.mark.parametrize(
    "exc, password, expected",
    [
        (paramiko.AuthenticationException("bad"), "0penBmc", "OpenBMC factory default password"),
        (paramiko.AuthenticationException("bad"), "custom", "collection_args.amc_password"),
        (paramiko.SSHException("Error reading SSH protocol banner"), "0penBmc", "sshd on the AMC"),
        (TimeoutError(), "0penBmc", "did not complete the SSH login in time"),
    ],
)
def test_open_amc_shell_login_errors(monkeypatch, exc, password, expected):
    bmc = FakeShell({})
    bmc.client.get_transport.return_value.is_active.return_value = True
    collector = _make_collector(monkeypatch, bmc)

    def _fail(self):
        # Mirror RemoteShell.connect_ssh, which wraps the underlying error.
        raise SSHConnectionError(str(exc)) from exc

    monkeypatch.setattr(collector_mod.RemoteShell, "connect_ssh", _fail)
    shell, reason = collector._open_amc_shell(OobCperCollectorArgs(amc_password=password))
    assert shell is None
    assert expected in reason


def test_data_model_round_trip(tmp_path):
    data = OobCperDataModel(
        files=[
            CollectedCperFile(
                controller="AMC",
                source="amd-amc-ras_var_lib",
                remote_path="/var/lib/amd-amc-ras/a.cper",
                relative_path="a.cper",
                size_bytes=3,
                contents=b"abc",
            ),
            CollectedCperFile(
                controller="BMC",
                source="CPU_CPERs",
                remote_path="/var/lib/amd-bmc-ras/../../etc/evil.cper",
                relative_path="../../etc/evil.cper",
                contents=b"x",
            ),
        ]
    )
    data.log_model(str(tmp_path))

    assert (tmp_path / "cpers" / "AMC" / "amd-amc-ras_var_lib" / "a.cper").read_bytes() == b"abc"
    assert (tmp_path / "cpers" / "BMC" / "CPU_CPERs" / "etc" / "evil.cper").exists()
    manifest = json.loads((tmp_path / "oobcperdatamodel.json").read_text())
    assert "contents" not in manifest["files"][0]

    for source in (str(tmp_path), str(tmp_path / "oobcperdatamodel.json")):
        loaded = OobCperDataModel.import_model(source)
        assert [f.contents for f in loaded.files] == [b"abc", b"x"]


@pytest.mark.parametrize(
    "field, value",
    [
        ("source", "../../../outside"),
        ("source", ".."),
        ("source", "a/b"),
        ("source", "a\\b"),
        ("source", ""),
        ("controller", "../.."),
        ("controller", "XYZ"),
    ],
)
def test_manifest_with_unsafe_path_component_is_rejected(tmp_path, field, value):
    """A tampered manifest must not make load_contents/log_model touch files outside the run."""
    run_dir = tmp_path / "run" / "collector"
    run_dir.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.cper").write_bytes(b"secret")

    entry = {
        "controller": "AMC",
        "source": "amd-amc-ras_var_lib",
        "remote_path": "/var/lib/amd-amc-ras/secret.cper",
        "relative_path": "secret.cper",
    }
    entry[field] = value
    manifest = run_dir / "oobcperdatamodel.json"
    manifest.write_text(json.dumps({"sources": [], "files": [entry]}))

    for source in (str(run_dir), str(manifest)):
        with pytest.raises(ValueError):
            OobCperDataModel.import_model(source)
    with pytest.raises(ValueError):
        CollectedCperFile(**entry)
    assert (outside / "secret.cper").read_bytes() == b"secret"


def test_log_model_writes_cper_contents_once(tmp_path):
    """The analyzer logs the same model again; only the manifest should be written there."""
    data = OobCperDataModel(
        files=[
            CollectedCperFile(
                controller="AMC",
                source="amd-amc-ras_var_lib",
                remote_path="/var/lib/amd-amc-ras/a.cper",
                relative_path="a.cper",
                contents=b"abc",
            )
        ]
    )
    collector_dir, analyzer_dir = tmp_path / "collector", tmp_path / "analyzer"
    collector_dir.mkdir()
    analyzer_dir.mkdir()

    data.log_model(str(collector_dir))
    data.log_model(str(analyzer_dir))

    assert (collector_dir / "cpers" / "AMC" / "amd-amc-ras_var_lib" / "a.cper").exists()
    assert not (analyzer_dir / "cpers").exists()
    assert (analyzer_dir / "oobcperdatamodel.json").exists()
    assert data.files[0].contents == b"abc"


def _make_analyzer(monkeypatch):
    return OobCperAnalyzer(
        system_info=SystemInfo(
            hostname="bmc", location=SystemLocation.REMOTE, os_family=OSFamily.LINUX
        )
    )


def _sample_data():
    return OobCperDataModel(
        files=[
            CollectedCperFile(
                controller="BMC",
                source="CPU_CPERs",
                remote_path="/var/lib/amd-bmc-ras/r0.cper",
                relative_path="r0.cper",
                contents=b"c",
            )
        ]
    )


def test_analyzer_decode_passes_log_paths_to_mixin(monkeypatch):
    analyzer = _make_analyzer(monkeypatch)
    captured = {}
    monkeypatch.setattr(
        analyzer, "analyzer_cpers", lambda cpers, **kw: captured.update(cpers=cpers, **kw)
    )
    analyzer.analyze_data(_sample_data(), OobCperAnalyzerArgs())
    assert list(captured["cpers"]) == ["cpers/BMC/CPU_CPERs/r0.cper"]
    assert captured["cpers"]["cpers/BMC/CPU_CPERs/r0.cper"].getvalue() == b"c"


def test_analyzer_nodescraper_stub_warns(monkeypatch):
    analyzer = _make_analyzer(monkeypatch)
    result = analyzer.analyze_data(_sample_data())
    assert "CPER data found but analysis is not implemented" in [
        e.description for e in result.events
    ]


def test_analyzer_decode_disabled(monkeypatch):
    analyzer = _make_analyzer(monkeypatch)
    analyzer.analyzer_cpers = MagicMock()
    result = analyzer.analyze_data(_sample_data(), OobCperAnalyzerArgs(decode_cpers=False))
    analyzer.analyzer_cpers.assert_not_called()
    assert result.events[0].priority == EventPriority.WARNING
    assert "not decoded" in result.message


def test_analyzer_no_cpers_is_ok(monkeypatch):
    analyzer = _make_analyzer(monkeypatch)
    result = analyzer.analyze_data(OobCperDataModel())
    assert result.events == [] and result.status != ExecutionStatus.ERROR
    assert result.message == "No CPER files found on the BMC or AMC"


class DtbShell(FakeShell):
    """Fake AMC whose DTB script writes a new tracelog CPER for the SOCs listed in ``powered``."""

    SCRIPT = "/usr/sbin/tbai-dbus-interface-test.sh"

    def __init__(
        self,
        files,
        powered=(0, 1, 2, 3),
        script_present=True,
        failing_snapshots=(),
        rm_fails=False,
    ):
        super().__init__(files)
        self.powered = set(powered)
        self.script_present = script_present
        # Indexes (0 = the baseline) of directory listings that fail like an SSH timeout.
        self.failing_snapshots = set(failing_snapshots)
        self.snapshot_calls = 0
        self.rm_fails = rm_fails
        self.mtimes = {path: 100 for path in self.files}
        self.removed = []

    def run_command(self, command, sudo=False, timeout=30, strip=True):
        def reply(stdout="", code=0):
            self.commands.append((command, sudo))
            return CommandArtifact(command=command, stdout=stdout, stderr="", exit_code=code)

        if command == f"test -x {self.SCRIPT}":
            return reply(code=0 if self.script_present else 1)
        if command.startswith(self.SCRIPT):
            soc = int(command.split("SOC_")[1].split("_")[0])
            if soc in self.powered:
                path = f"/var/lib/amd-dts/soc_{soc}_all_tracelog_20261113_00000001.cper"
                self.files[path] = f"dtb-{soc}".encode()
                self.mtimes[path] = 200
            return reply()
        if command.startswith("for f in "):
            call = self.snapshot_calls
            self.snapshot_calls += 1
            if call in self.failing_snapshots:
                return reply(code=124)
            prefix = command.split()[3].split("*")[0]
            lines = [
                f"{self.mtimes[p]} {len(self.files[p])} {p}"
                for p in sorted(self.files)
                if p.startswith(prefix) and p.endswith(".cper")
            ]
            return reply("\n".join(lines))
        if command.startswith("rm -f"):
            path = shlex.split(command)[2]
            if self.rm_fails:
                return reply(code=1)
            self.removed.append(path)
            self.files.pop(path, None)
            return reply()
        return super().run_command(command, sudo=sudo, timeout=timeout, strip=strip)


STALE_DTB = "/var/lib/amd-dts/soc_0_all_tracelog_20260924_00000001.cper"


def _dtb_collector(monkeypatch, amc):
    collector = _make_collector(monkeypatch, FakeShell({}))
    monkeypatch.setattr(collector, "_open_amc_shell", lambda args: (amc, None))
    monkeypatch.setattr(collector_mod.time, "sleep", lambda seconds: None)
    return collector


def test_dtb_cpers_not_collected_by_default(monkeypatch):
    amc = DtbShell(AMC_FILES)
    collector = _dtb_collector(monkeypatch, amc)
    _, data = collector.collect_data(OobCperCollectorArgs())
    assert not any(DtbShell.SCRIPT in command for command, _ in amc.commands)
    assert all(s.name != "DTB_CPERs" for s in data.sources)


def test_dtb_cpers_generated_and_collected(monkeypatch, tmp_path):
    amc = DtbShell({STALE_DTB: b"old"})
    collector = _dtb_collector(monkeypatch, amc)
    result, data = collector.collect_data(OobCperCollectorArgs(sources=[], collect_dtb_cpers=True))

    dtb = [f for f in data.files if f.source == "DTB_CPERs"]
    assert [f.contents for f in dtb] == [b"dtb-0", b"dtb-1", b"dtb-2", b"dtb-3"]
    assert [s.status for s in data.sources] == ["collected"]
    assert "AMC/DTB_CPERs=4" in result.message
    # Generated files are removed from the AMC; the one that was already there is untouched.
    assert len(amc.removed) == 4 and STALE_DTB not in amc.removed
    assert STALE_DTB in amc.files

    data.log_model(str(tmp_path))
    written = tmp_path / "cpers" / "AMC" / "DTB_CPERs" / "soc_2_all_tracelog_20261113_00000001.cper"
    assert written.read_bytes() == b"dtb-2"


def test_dtb_cpers_kept_on_amc_when_remove_disabled(monkeypatch):
    amc = DtbShell({})
    collector = _dtb_collector(monkeypatch, amc)
    args = OobCperCollectorArgs(
        sources=[], collect_dtb_cpers=True, dtb_socs=[1], dtb_remove_after_collect=False
    )
    _, data = collector.collect_data(args)
    assert len(data.cper_files) == 1 and amc.removed == []


def test_dtb_cpers_soc_without_output_is_reported(monkeypatch):
    amc = DtbShell({STALE_DTB: b"old"}, powered=(1,))
    collector = _dtb_collector(monkeypatch, amc)
    args = OobCperCollectorArgs(sources=[], collect_dtb_cpers=True, dtb_socs=[0, 1])
    result, data = collector.collect_data(args)

    # SOC 0 only has the stale file, which must not be mistaken for new output.
    assert [f.contents for f in data.files] == [b"dtb-1"]
    source = data.sources[0]
    assert source.status == "error" and "1 of 2 SOC(s)" in source.error
    warnings = [e for e in result.events if e.priority == EventPriority.WARNING]
    assert "SOC 0: no DTB CPER appeared within 60s" in warnings[0].data["failures"]


def test_dtb_cpers_skipped_at_passive_level(monkeypatch):
    """PASSIVE is read-only: the script is not run and nothing is deleted, but CPERs are still read."""
    amc = DtbShell(AMC_FILES)
    collector = OobCperCollector(
        system_info=SystemInfo(
            hostname="bmc", location=SystemLocation.REMOTE, os_family=OSFamily.LINUX
        ),
        connection=FakeShell(BMC_FILES),
        system_interaction_level=SystemInteractionLevel.PASSIVE,
    )
    monkeypatch.setattr(collector, "_open_amc_shell", lambda args: (amc, None))
    result, data = collector.collect_data(OobCperCollectorArgs(collect_dtb_cpers=True))

    assert not any(DtbShell.SCRIPT in command for command, _ in amc.commands)
    assert amc.removed == []
    dtb_source = next(s for s in data.sources if s.name == "DTB_CPERs")
    assert dtb_source.status == "skipped" and "requires INTERACTIVE" in dtb_source.error
    assert any("DTB CPERs not collected" in e.description for e in result.events)
    # Ordinary CPER reads on the BMC and AMC are unaffected.
    assert sorted(f.controller for f in data.cper_files) == ["AMC", "BMC", "BMC"]


def test_dtb_only_at_passive_level_does_not_open_amc(monkeypatch):
    collector = OobCperCollector(
        system_info=SystemInfo(
            hostname="bmc", location=SystemLocation.REMOTE, os_family=OSFamily.LINUX
        ),
        connection=FakeShell({}),
        system_interaction_level=SystemInteractionLevel.PASSIVE,
    )
    open_amc = MagicMock()
    monkeypatch.setattr(collector, "_open_amc_shell", open_amc)
    _, data = collector.collect_data(OobCperCollectorArgs(sources=[], collect_dtb_cpers=True))
    open_amc.assert_not_called()
    assert [(s.name, s.status) for s in data.sources] == [("DTB_CPERs", "skipped")]


def test_dtb_cpers_script_missing(monkeypatch):
    amc = DtbShell({}, script_present=False)
    collector = _dtb_collector(monkeypatch, amc)
    result, data = collector.collect_data(OobCperCollectorArgs(sources=[], collect_dtb_cpers=True))
    assert data.sources[0].status == "missing" and data.files == []
    assert any("is not present on the AMC" in e.description for e in result.events)


def test_dtb_cpers_amc_unreachable(monkeypatch):
    collector = _make_collector(monkeypatch, FakeShell({}))
    monkeypatch.setattr(collector, "_open_amc_shell", lambda args: (None, "the AMC is unplugged"))
    _, data = collector.collect_data(OobCperCollectorArgs(sources=[], collect_dtb_cpers=True))
    assert [(s.name, s.status) for s in data.sources] == [("DTB_CPERs", "error")]


def test_dtb_args_validation():
    with pytest.raises(ValueError, match="reserved"):
        OobCperCollectorArgs(
            collect_dtb_cpers=True,
            sources=[CperSourceSpec(name="DTB_CPERs", controller="AMC", path="/var/lib/amd-dts")],
        )
    with pytest.raises(ValueError, match="dtb_socs"):
        OobCperCollectorArgs(dtb_socs=[0, 0])


def _many_cpers(count):
    return OobCperDataModel(
        files=[
            CollectedCperFile(
                controller="AMC",
                source="amd-amc-ras_run_initramfs",
                remote_path=f"/run/initramfs/cper/amd-amc-ras/corrected-{i:05d}.cper",
                relative_path=f"corrected-{i:05d}.cper",
                contents=b"c",
            )
            for i in range(count)
        ]
    )


@pytest.mark.parametrize("decode_cpers", [True, False])
def test_analyzer_handles_thousands_of_cpers(monkeypatch, decode_cpers):
    """Events name only a sample of files, so their data stays under the 100KB event limit."""
    analyzer = _make_analyzer(monkeypatch)
    result = analyzer.analyze_data(
        _many_cpers(3000), OobCperAnalyzerArgs(decode_cpers=decode_cpers)
    )

    assert result.status != ExecutionStatus.EXECUTION_FAILURE
    assert len(result.events) == 1
    data = result.events[0].data
    assert data.get("cper_file_count", data.get("file_count")) == 3000
    assert len(data.get("cper_files", data.get("files"))) == 20
    assert "3000 CPER file(s)" in result.message


class BatchShell(FakeShell):
    """FakeShell with RemoteShell's batch read, counting SFTP sessions and base64 reads."""

    def __init__(self, files, sftp_ok=True, unreadable=()):
        super().__init__(files, sftp_ok=sftp_ok)
        self.unreadable = set(unreadable)
        self.sftp_sessions = 0
        self.sftp_attempts = 0

    def read_files_with_errors(self, filenames, timeout=None):
        self.sftp_attempts += 1
        self.sftp_timeout = timeout
        if not self.sftp_ok:
            raise IOError("SFTP subsystem unavailable")
        self.sftp_sessions += 1
        return [
            PermissionError(f"denied: {name}") if name in self.unreadable else self.files[name]
            for name in filenames
        ]

    def read_file(self, filename, encoding="utf-8", strip=True):
        raise AssertionError("per-file SFTP read must not be used when batch reads exist")

    @property
    def base64_reads(self):
        return [command for command, _ in self.commands if command.startswith("base64")]


MANY_AMC_FILES = {
    f"/run/initramfs/cper/amd-amc-ras/corrected-{i:04d}.cper": f"cper-{i}".encode()
    for i in range(300)
}
AMC_ONLY = [
    CperSourceSpec(
        name="amd-amc-ras_run_initramfs", controller="AMC", path="/run/initramfs/cper/amd-amc-ras"
    ),
    CperSourceSpec(name="amd-amc-ras_var_lib", controller="AMC", path="/var/lib/amd-amc-ras"),
]


def _amc_collector(monkeypatch, amc):
    collector = _make_collector(monkeypatch, FakeShell({}))
    monkeypatch.setattr(collector, "_open_amc_shell", lambda args: (amc, None))
    return collector


def test_one_sftp_session_per_source(monkeypatch):
    amc = BatchShell({**MANY_AMC_FILES, "/var/lib/amd-amc-ras/fatal-1.cper": b"fatal"})
    collector = _amc_collector(monkeypatch, amc)
    _, data = collector.collect_data(OobCperCollectorArgs(sources=AMC_ONLY))

    assert len(data.cper_files) == 301
    assert amc.sftp_sessions == 2  # one per source directory, not one per file
    assert amc.base64_reads == []
    assert data.files[7].contents == b"cper-7"


def test_unreadable_file_falls_back_to_base64_per_file(monkeypatch):
    blocked = "/run/initramfs/cper/amd-amc-ras/corrected-0005.cper"
    amc = BatchShell(MANY_AMC_FILES, unreadable=[blocked])
    collector = _amc_collector(monkeypatch, amc)
    result, data = collector.collect_data(OobCperCollectorArgs(sources=AMC_ONLY[:1]))

    # Only the file SFTP could not read is fetched with base64; it is still collected.
    assert [shlex.split(command) for command in amc.base64_reads] == [["base64", blocked]]
    assert len(data.cper_files) == 300
    assert not [e for e in result.events if e.priority == EventPriority.ERROR]


def test_missing_sftp_is_remembered_across_sources(monkeypatch):
    amc = BatchShell(
        {**MANY_AMC_FILES, "/var/lib/amd-amc-ras/fatal-1.cper": b"fatal"}, sftp_ok=False
    )
    collector = _amc_collector(monkeypatch, amc)
    _, data = collector.collect_data(OobCperCollectorArgs(sources=AMC_ONLY))

    assert len(data.cper_files) == 301
    assert len(amc.base64_reads) == 301
    # The failed SFTP setup happens once, not before every file or every source.
    assert amc.sftp_attempts == 1


class BrokenProbeShell(DtbShell):
    """Shell whose `test` probes fail to run, the way RemoteShell reports an SSH failure."""

    def run_command(self, command, sudo=False, timeout=30, strip=True):
        if command.startswith("test "):
            self.commands.append((command, sudo))
            return CommandArtifact(
                command=command, stdout="", stderr="Command timed out", exit_code=124
            )
        return super().run_command(command, sudo=sudo, timeout=timeout, strip=strip)


def test_directory_check_failure_is_an_error_not_missing(monkeypatch):
    collector = _make_collector(monkeypatch, BrokenProbeShell(BMC_FILES))
    bmc_only = [CperSourceSpec(name="CPU_CPERs", controller="BMC", path="/var/lib/amd-bmc-ras")]
    result, data = collector.collect_data(OobCperCollectorArgs(sources=bmc_only))

    source = data.sources[0]
    assert source.status == "error" and source.error == "Command timed out"
    errors = [e for e in result.events if e.priority == EventPriority.ERROR]
    assert errors[0].description == "Could not check BMC CPER directory /var/lib/amd-bmc-ras"
    assert errors[0].data["exit_code"] == 124
    assert "failed: BMC/CPU_CPERs" in result.message
    # No listing or reads are attempted after the check fails.
    assert [command for command, _ in collector.connection.commands if "find" in command] == []


def test_absent_directory_is_still_missing(monkeypatch):
    collector = _make_collector(monkeypatch, FakeShell({}))
    bmc_only = [CperSourceSpec(name="NIC_CPERs", controller="BMC", path="/var/cper")]
    result, data = collector.collect_data(OobCperCollectorArgs(sources=bmc_only))
    assert data.sources[0].status == "missing" and data.sources[0].error is None
    assert _priorities(result) == [EventPriority.INFO]


def test_dtb_script_check_failure_is_an_error_not_missing(monkeypatch):
    amc = BrokenProbeShell({})
    collector = _dtb_collector(monkeypatch, amc)
    result, data = collector.collect_data(OobCperCollectorArgs(sources=[], collect_dtb_cpers=True))

    source = data.sources[0]
    assert source.status == "error" and source.error == "Command timed out"
    assert not any(DtbShell.SCRIPT + " SOC_" in command for command, _ in amc.commands)
    errors = [e for e in result.events if e.priority == EventPriority.ERROR]
    assert "could not check for" in errors[0].description


class PartialFindShell(FakeShell):
    """find prints the readable files but exits nonzero because a subtree was unreadable."""

    def run_command(self, command, sudo=False, timeout=30, strip=True):
        artifact = super().run_command(command, sudo=sudo, timeout=timeout, strip=strip)
        if command.startswith("find"):
            return CommandArtifact(
                command=command,
                stdout=artifact.stdout,
                stderr="find: '/var/lib/amd-bmc-ras/locked': Permission denied",
                exit_code=1,
            )
        return artifact


def test_partial_find_listing_is_an_error_but_files_are_kept(monkeypatch):
    collector = _make_collector(monkeypatch, PartialFindShell(BMC_FILES))
    bmc_only = [CperSourceSpec(name="CPU_CPERs", controller="BMC", path="/var/lib/amd-bmc-ras")]
    result, data = collector.collect_data(OobCperCollectorArgs(sources=bmc_only))

    source = data.sources[0]
    assert source.status == "error"
    assert "listing incomplete" in source.error and "Permission denied" in source.error
    # The files find did list are still collected rather than thrown away.
    assert [f.contents for f in data.cper_files] == [b"cpu-cper-0"]
    errors = [e for e in result.events if e.priority == EventPriority.ERROR]
    assert errors[0].description == (
        "Listing of BMC CPER directory /var/lib/amd-bmc-ras is incomplete"
    )
    assert "failed: BMC/CPU_CPERs" in result.message


def test_dtb_failed_baseline_stops_generation_and_cleanup(monkeypatch):
    """If the 'what is already there' listing fails, an old file must not be collected or deleted."""
    amc = DtbShell({STALE_DTB: b"old"}, powered=(), failing_snapshots=[0])
    collector = _dtb_collector(monkeypatch, amc)
    result, data = collector.collect_data(
        OobCperCollectorArgs(sources=[], collect_dtb_cpers=True, dtb_socs=[0])
    )

    assert not any(DtbShell.SCRIPT + " SOC_" in command for command, _ in amc.commands)
    assert amc.removed == [] and STALE_DTB in amc.files
    assert data.files == []
    source = data.sources[0]
    assert source.status == "error" and "could not list the existing DTB CPERs" in source.error
    assert [e.priority for e in result.events] == [EventPriority.ERROR]


def test_dtb_failed_poll_listing_is_retried_not_trusted(monkeypatch):
    amc = DtbShell({STALE_DTB: b"old"}, failing_snapshots=[1])
    collector = _dtb_collector(monkeypatch, amc)
    _, data = collector.collect_data(
        OobCperCollectorArgs(sources=[], collect_dtb_cpers=True, dtb_socs=[0])
    )
    # The first poll's listing failed; the next one found the new file. The old file is untouched.
    assert [f.contents for f in data.files] == [b"dtb-0"]
    assert STALE_DTB in amc.files and STALE_DTB not in amc.removed


def test_dtb_cleanup_failure_is_reported(monkeypatch):
    amc = DtbShell({}, rm_fails=True)
    collector = _dtb_collector(monkeypatch, amc)
    result, data = collector.collect_data(
        OobCperCollectorArgs(sources=[], collect_dtb_cpers=True, dtb_socs=[0, 1])
    )
    assert len(data.cper_files) == 2 and data.sources[0].status == "collected"
    warnings = [e for e in result.events if e.priority == EventPriority.WARNING]
    assert warnings[0].description == "Could not remove 2 collected DTB CPER(s) from the AMC"
    assert len(warnings[0].data["failures"]) == 2


class SudoDeniedShell(FakeShell):
    """`sudo test -d` exits 1 with a message when sudo refuses to run the command."""

    def run_command(self, command, sudo=False, timeout=30, strip=True):
        if command.startswith("test -d"):
            self.commands.append((command, sudo))
            return CommandArtifact(
                command=command, stdout="", stderr="Sorry, try again.", exit_code=1
            )
        return super().run_command(command, sudo=sudo, timeout=timeout, strip=strip)


def test_sudo_refusal_is_an_error_not_a_missing_directory(monkeypatch):
    collector = _make_collector(monkeypatch, SudoDeniedShell(BMC_FILES))
    bmc_only = [CperSourceSpec(name="CPU_CPERs", controller="BMC", path="/var/lib/amd-bmc-ras")]
    result, data = collector.collect_data(OobCperCollectorArgs(sources=bmc_only, sudo=True))

    source = data.sources[0]
    assert source.status == "error" and source.error == "Sorry, try again."
    assert [e.priority for e in result.events] == [EventPriority.ERROR]


class StallingSftpShell(BatchShell):
    """SFTP reads the first two files, then stops responding."""

    def read_files_with_errors(self, filenames, timeout=None):
        self.sftp_attempts += 1
        self.sftp_timeout = timeout
        stalled = TimeoutError("timed out")
        return [self.files[name] for name in filenames[:2]] + [stalled] * (len(filenames) - 2)


def test_stalled_sftp_falls_back_to_base64_and_is_not_retried(monkeypatch):
    amc = StallingSftpShell({**MANY_AMC_FILES, "/var/lib/amd-amc-ras/fatal-1.cper": b"fatal"})
    collector = _amc_collector(monkeypatch, amc)
    _, data = collector.collect_data(OobCperCollectorArgs(sources=AMC_ONLY, timeout=45))

    assert len(data.cper_files) == 301
    assert amc.sftp_timeout == 45  # the collection timeout bounds every SFTP operation
    assert len(amc.base64_reads) == 299  # 298 from the stalled source + 1 from the next source
    assert amc.sftp_attempts == 1  # the stalled SFTP is not tried again for the second source

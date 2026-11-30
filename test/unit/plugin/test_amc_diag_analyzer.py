###############################################################################
#
# MIT License
#
# Copyright (c) 2026 Advanced Micro Devices, Inc.
#
###############################################################################
"""Tests for AmcDiagAnalyzer tarball content scanning."""
import io
import os
import tarfile
import tempfile
from typing import Optional
from unittest.mock import MagicMock

from nodescraper.enums import ExecutionStatus
from nodescraper.plugins.ooband.amc_redfish_diag.amc_diag_analyzer import (
    AmcDiagAnalyzer,
)
from nodescraper.plugins.ooband.amc_redfish_diag.analyzer_args import (
    AmcDiagAnalyzerArgs,
)
from nodescraper.plugins.ooband.redfish_oem_diag.oem_diag_data import (
    OemDiagTypeResult,
    RedfishOemDiagDataModel,
)


def _make_tarball(files: dict[str, str]) -> str:
    """Create a temporary .tar.gz with the given filename->content mapping."""
    tmp = tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False)
    with tarfile.open(tmp.name, "w:gz") as tf:
        for name, content in files.items():
            data = content.encode("utf-8")
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return tmp.name


def _analyze(archive_path: Optional[str] = None, **kwargs):
    results = {
        "test:OEM:AllLogs": OemDiagTypeResult(
            success=True, error=None, metadata=None, archive_path=archive_path
        )
    }
    data = RedfishOemDiagDataModel(results=results)
    analyzer = AmcDiagAnalyzer(system_info=MagicMock())
    return analyzer.analyze_data(data, AmcDiagAnalyzerArgs(**kwargs))


def test_no_results():
    data = RedfishOemDiagDataModel(results={})
    analyzer = AmcDiagAnalyzer(system_info=MagicMock())
    result = analyzer.analyze_data(data)
    assert result.status == ExecutionStatus.NOT_RAN


def test_success_no_archive():
    result = _analyze(archive_path=None)
    assert result.status == ExecutionStatus.OK
    assert "1/1 collections succeeded" in result.message


def test_failed_collection():
    results = {"test:Manager": OemDiagTypeResult(success=False, error="timeout", metadata=None)}
    data = RedfishOemDiagDataModel(results=results)
    analyzer = AmcDiagAnalyzer(system_info=MagicMock())
    result = analyzer.analyze_data(data)
    assert result.status == ExecutionStatus.WARNING
    assert any("timeout" in e.description for e in result.events)


def test_dmesg_kernel_panic():
    path = _make_tarball({"dmesg.log": "[ 1.234] Kernel panic - not syncing: Fatal exception"})
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.ERROR
        assert any("Kernel panic" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_dmesg_bug():
    path = _make_tarball({"dmesg.log": "[ 5.678] BUG: unable to handle page fault"})
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.ERROR
        assert any("Kernel BUG" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_dmesg_amdgpu_error():
    path = _make_tarball({"dmesg.log": "[10.0] amdgpu 0000:c1:00.0: amdgpu: GPU reset begin!"})
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.WARNING
        assert any("amdgpu" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_dmesg_apml_error():
    path = _make_tarball({"dmesg.log": "[12.0] APML: mailbox timeout on bus 0"})
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.WARNING
        assert any("APML" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_dmesg_i2c_error():
    path = _make_tarball({"dmesg.log": "[15.0] i2c i2c-3: Transfer timeout"})
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.WARNING
        assert any("I2C" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_journal_fatal():
    path = _make_tarball(
        {"amclog/journal-current.log": "2026-01-01T00:00:00+00:00 host svc: FATAL error occurred"}
    )
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.WARNING
        assert any("FATAL" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_journal_assert():
    path = _make_tarball(
        {
            "amclog/journal-current.log": "2026-01-01T00:00:00+00:00 host svc: ASSERT failed at main.cpp:42"
        }
    )
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.WARNING
        assert any("ASSERT" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_clean_archive_ok():
    path = _make_tarball(
        {
            "dmesg.log": "[ 0.0] Linux version 6.6.0\n[ 1.0] Memory: 16384k available",
            "amclog/journal-current.log": "2026-01-01T00:00:00+00:00 host kernel: Started successfully",
        }
    )
    try:
        result = _analyze(archive_path=path)
        assert result.status == ExecutionStatus.OK
        assert not result.events
    finally:
        os.unlink(path)


def test_grouping():
    dmesg = "\n".join(f"[{i}.0] BUG: something bad #{i}" for i in range(5))
    path = _make_tarball({"dmesg.log": dmesg})
    try:
        result = _analyze(archive_path=path, group=True)
        bug_events = [e for e in result.events if "BUG" in e.description]
        assert len(bug_events) == 5
    finally:
        os.unlink(path)


def test_no_grouping():
    dmesg = "\n".join(f"[{i}.0] BUG: same error" for i in range(3))
    path = _make_tarball({"dmesg.log": dmesg})
    try:
        result = _analyze(archive_path=path, group=False)
        bug_events = [e for e in result.events if "BUG" in e.description]
        assert len(bug_events) == 3
        assert all(e.data["count"] == 1 for e in bug_events)
    finally:
        os.unlink(path)


def test_scan_disabled():
    path = _make_tarball({"dmesg.log": "Kernel panic - not syncing"})
    try:
        result = _analyze(archive_path=path, scan_archives=False)
        assert result.status == ExecutionStatus.OK
        assert not result.events
    finally:
        os.unlink(path)


def test_nested_dmesg_path():
    path = _make_tarball({"logs/system/dmesg.log": "BUG: test"})
    try:
        result = _analyze(archive_path=path)
        assert any("BUG" in e.description for e in result.events)
    finally:
        os.unlink(path)


def test_corrupt_archive():
    tmp = tempfile.NamedTemporaryFile(suffix=".tar.xz", delete=False)
    tmp.write(b"not a valid tarball")
    tmp.close()
    try:
        result = _analyze(archive_path=tmp.name)
        assert result.status == ExecutionStatus.WARNING
        assert any("Failed to open" in e.description for e in result.events)
    finally:
        os.unlink(tmp.name)

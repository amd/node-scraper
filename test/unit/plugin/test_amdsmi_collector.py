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
import io
import json
import tarfile
from typing import Any
from unittest.mock import MagicMock

import pytest

from nodescraper.enums.eventpriority import EventPriority
from nodescraper.enums.executionstatus import ExecutionStatus
from nodescraper.enums.systeminteraction import SystemInteractionLevel
from nodescraper.plugins.inband.amdsmi.amdsmi_collector import (
    AmdSmiCollector,
    _parse_afid_output,
)
from nodescraper.plugins.inband.amdsmi.amdsmidata import (
    AmdSmiDataModel,
    AmdSmiListItem,
    ValueUnit,
)
from nodescraper.plugins.inband.amdsmi.collector_args import AmdSmiCollectorArgs

AMD_SMI_LIST_GPU = """[
 {
        "gpu": 0,
        "bdf": "0000:a1:00.0",
        "uuid": "00000000-0000-0000-0000-000000000001",
        "kfd_id": 1001,
        "node_id": 2,
        "partition_id": 0
    },
    {
        "gpu": 1,
        "bdf": "0000:a2:00.0",
        "uuid": "00000000-0000-0000-0000-000000000002",
        "kfd_id": 1002,
        "node_id": 3,
        "partition_id": 0
    },
    {
        "gpu": 2,
        "bdf": "0000:a3:00.0",
        "uuid": "00000000-0000-0000-0000-000000000003",
        "kfd_id": 1003,
        "node_id": 4,
        "partition_id": 0
    },
    {
        "gpu": 3,
        "bdf": "0000:a4:00.0",
        "uuid": "00000000-0000-0000-0000-000000000004",
        "kfd_id": 1004,
        "node_id": 5,
        "partition_id": 0
    }
]"""
AMD_SMI_LIST_AI_NIC = """
[
    {
        "ai_nic": 0,
        "bdf": "0000:f1:00.0",
        "permanent_address": "00:00:00:00:00:01",
        "product_name": "N/A",
        "part_number": "N/A",
        "serial_number": "N/A",
        "vendor_name": "AMD"
    }
]
"""
AMD_SMI_LIST_GPU_AND_AI_NIC = AMD_SMI_LIST_GPU + "\n" + AMD_SMI_LIST_AI_NIC


def test_collector_args_instantiation():
    """Test AmdSmiCollectorArgs can be instantiated with and without cper_file_path"""
    args1 = AmdSmiCollectorArgs()
    assert args1.cper_file_path is None

    args2 = AmdSmiCollectorArgs(cper_file_path="/path/to/test.cper")
    assert args2.cper_file_path == "/path/to/test.cper"

    args3 = AmdSmiCollectorArgs(**{"cper_file_path": "/another/path.cper"})
    assert args3.cper_file_path == "/another/path.cper"


def test_data_model_cper_afids_field():
    """Test AmdSmiDataModel accepts cper_afids dict field"""
    data1 = AmdSmiDataModel(cper_afids={"file1.cper": 12345, "file2.cper": 67890})
    assert data1.cper_afids == {"file1.cper": 12345, "file2.cper": 67890}

    data2 = AmdSmiDataModel()
    assert data2.cper_afids == {}

    data3 = AmdSmiDataModel(**{"cper_afids": {"test.cper": 99999}})
    assert data3.cper_afids == {"test.cper": 99999}


def make_cmd_result(stdout: str, stderr: str = "", exit_code: int = 0) -> MagicMock:
    """Create a mock command result"""
    result = MagicMock()
    result.stdout = stdout
    result.stderr = stderr
    result.exit_code = exit_code
    return result


def make_json_response(data: Any) -> str:
    """Convert data to JSON string"""
    return json.dumps(data)


@pytest.fixture
def mock_commands(monkeypatch):
    """Mock all amd-smi commands with sample data"""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")

        if "version --json" in cmd:
            return make_cmd_result(
                make_json_response(
                    [
                        {
                            "tool": "amdsmi",
                            "amdsmi_library_version": "1.2.3",
                            "rocm_version": "6.1.0",
                        }
                    ]
                )
            )

        if "list --json" in cmd:
            return make_cmd_result(
                make_json_response(
                    [
                        {
                            "gpu": 0,
                            "bdf": "0000:0b:00.0",
                            "uuid": "GPU-UUID-123",
                            "kfd_id": 7,
                            "node_id": 3,
                            "partition_id": 0,
                        }
                    ]
                )
            )

        if "process --json" in cmd:
            return make_cmd_result(
                make_json_response(
                    [
                        {
                            "gpu": 0,
                            "process_list": [
                                {
                                    "name": "python",
                                    "pid": 4242,
                                    "mem": 1024,
                                    "engine_usage": {"gfx": 1000000, "enc": 0},
                                    "memory_usage": {
                                        "gtt_mem": 0,
                                        "cpu_mem": 4096,
                                        "vram_mem": 2048,
                                    },
                                    "cu_occupancy": 12,
                                },
                                {
                                    "name": "test",
                                    "pid": 9999,
                                    "mem": 0,
                                    "engine_usage": {"gfx": 0, "enc": 0},
                                    "memory_usage": {
                                        "gtt_mem": 0,
                                        "cpu_mem": 0,
                                        "vram_mem": 0,
                                    },
                                    "cu_occupancy": 0,
                                },
                            ],
                        }
                    ]
                )
            )

        if "partition --json" in cmd:
            json_output = (
                make_json_response(
                    [
                        {
                            "gpu": 0,
                            "memory_partition": "NPS1",
                            "compute_partition": "CPX_DISABLED",
                        }
                    ]
                )
                + "\n"
                + make_json_response(
                    [
                        {
                            "gpu": 1,
                            "memory_partition": "NPS1",
                            "compute_partition": "CPX_DISABLED",
                        }
                    ]
                )
                + "\n"
                + make_json_response(
                    [{"gpu_id": "N/A", "profile_index": "N/A", "partition_id": "0"}]
                )
                + "\n\nLegend:\n  * = Current mode"
            )
            return make_cmd_result(json_output)

        if "firmware --json" in cmd:
            return make_cmd_result(
                make_json_response(
                    [
                        {
                            "gpu": 0,
                            "fw_list": [
                                {"fw_name": "SMU", "fw_version": "55.33"},
                                {"fw_name": "VBIOS", "fw_version": "V1"},
                            ],
                        }
                    ]
                )
            )

        if "static -g all --json" in cmd:
            return make_cmd_result(
                make_json_response(
                    {
                        "gpu_data": [
                            {
                                "gpu": 0,
                                "asic": {
                                    "market_name": "SomeGPU",
                                    "vendor_id": "1002",
                                    "vendor_name": "AMD",
                                    "subvendor_id": "1ABC",
                                    "device_id": "0x1234",
                                    "subsystem_id": "0x5678",
                                    "rev_id": "A1",
                                    "asic_serial": "ASERIAL",
                                    "oam_id": 0,
                                    "num_compute_units": 224,
                                    "target_graphics_version": "GFX940",
                                    "vram_type": "HBM3",
                                    "vram_vendor": "Micron",
                                    "vram_bit_width": 4096,
                                },
                                "board": {
                                    "model_number": "Board-42",
                                    "product_serial": "SN0001",
                                    "fru_id": "FRU-1",
                                    "product_name": "ExampleBoard",
                                    "manufacturer_name": "ACME",
                                },
                                "bus": {
                                    "bdf": "0000:0b:00.0",
                                    "max_pcie_width": 16,
                                    "max_pcie_speed": 16.0,
                                    "pcie_interface_version": "PCIe 5.0",
                                    "slot_type": "PCIe",
                                },
                                "vbios": {
                                    "vbios_name": "vbiosA",
                                    "vbios_build_date": "2024-01-01",
                                    "vbios_part_number": "PN123",
                                    "vbios_version": "V1",
                                },
                                "driver": {
                                    "driver_name": "amdgpu",
                                    "driver_version": "6.1.0",
                                },
                                "numa": {"node": 3, "affinity": 0},
                                "vram": {
                                    "vram_type": "HBM3",
                                    "vram_vendor": "Micron",
                                    "vram_bit_width": 4096,
                                    "vram_size_mb": 65536,
                                },
                                "cache": {
                                    "cache": [
                                        {
                                            "cache_level": 1,
                                            "max_num_cu_shared": 8,
                                            "num_cache_instance": 32,
                                            "cache_size": 262144,
                                            "cache_properties": "PropertyA, PropertyB; PropertyC",
                                        }
                                    ]
                                },
                                "clock": {"frequency": [500, 1500, 2000], "current": 1},
                                "soc_pstate": {},
                                "xgmi_plpd": {},
                            }
                        ]
                    }
                )
            )

        return make_cmd_result("", f"Unknown command: {cmd}", 1)

    return mock_run_sut_cmd


@pytest.fixture
def collector(mock_commands, conn_mock, system_info, monkeypatch):
    """Create a collector with mocked commands"""
    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_commands)
    return c


def test_check_amdsmi_installed(collector):
    """Test that _check_amdsmi_installed works"""
    assert collector._check_amdsmi_installed() is True


def test_check_amdsmi_installed_path_hit_leaves_exe_unchanged(collector, monkeypatch):
    """Test that a PATH hit does not trigger the fallback search"""
    mock_run_sut_cmd = MagicMock(return_value=make_cmd_result("/usr/bin/amd-smi"))
    monkeypatch.setattr(collector, "_run_sut_cmd", mock_run_sut_cmd)

    assert collector._check_amdsmi_installed() is True
    assert collector.AMD_SMI_EXE == "amd-smi"
    mock_run_sut_cmd.assert_called_once_with("which amd-smi")


def test_check_amdsmi_installed_falls_back_to_rocm_path(conn_mock, system_info, monkeypatch):
    """Test that a failed PATH lookup falls back to the known install paths"""
    mock_run_sut_cmd = MagicMock(
        side_effect=[
            make_cmd_result("", "no amd-smi in /usr/bin", 1),
            make_cmd_result("/opt/rocm/bin/amd-smi"),
        ]
    )

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    assert c._check_amdsmi_installed() is True
    assert c.AMD_SMI_EXE == "/opt/rocm/bin/amd-smi"
    for path in AmdSmiCollector.AMD_SMI_FALLBACK_PATHS:
        assert path in mock_run_sut_cmd.call_args.args[0]


def test_check_amdsmi_not_installed(conn_mock, system_info, monkeypatch):
    """Test when amd-smi is not installed"""

    def mock_which_fail(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("", "no amd-smi in /usr/bin", 1)
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_which_fail)

    result, data = c.collect_data()
    assert data is None
    assert result.status.name == "NOT_RAN"


def test_collect_data(collector):
    """Test full data collection"""
    result, data = collector.collect_data()
    assert data is not None
    assert data.version is not None
    assert data.version.tool == "amdsmi"
    assert data.version.version == "1.2.3"
    assert data.version.rocm_version == "6.1.0"

    # gpu_list
    assert data.gpu_list is not None and len(data.gpu_list) == 1
    assert data.gpu_list[0].bdf == "0000:0b:00.0"
    assert data.gpu_list[0].uuid == "GPU-UUID-123"
    assert data.gpu_list[0].kfd_id == 7
    assert data.gpu_list[0].node_id == 3

    # processes
    assert data.process is not None and len(data.process) == 1
    assert len(data.process[0].process_list) == 2

    assert data.partition is not None
    assert len(data.partition.memory_partition) >= 1
    assert data.partition.memory_partition[0].partition_type == "NPS1"

    # firmware
    assert data.firmware is not None and len(data.firmware) == 1
    assert len(data.firmware[0].fw_list) == 2

    # static
    assert data.static is not None and len(data.static) == 1
    s = data.static[0]
    assert s.bus is not None and s.bus.max_pcie_speed is not None
    assert float(s.bus.max_pcie_speed.value) == pytest.approx(16.0)
    assert s.bus.pcie_interface_version == "PCIe 5.0"


def test_get_gpu_list(collector):
    """Test GPU list parsing"""
    gpu_list = collector.get_gpu_list()
    assert gpu_list is not None and len(gpu_list) == 1
    assert gpu_list[0].gpu == 0
    assert gpu_list[0].bdf == "0000:0b:00.0"
    assert gpu_list[0].uuid == "GPU-UUID-123"


def test_get_gpu_list_with_ai_nic_block(conn_mock, system_info, monkeypatch):
    """GPU list followed by an AI-NIC list yields the GPUs only, with no parse error."""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "list --json" in cmd:
            return make_cmd_result(AMD_SMI_LIST_GPU_AND_AI_NIC)
        return make_cmd_result("", f"Unknown command: {cmd}", 1)

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    gpu_list = c.get_gpu_list()
    c.result.finalize()

    assert gpu_list is not None
    assert all(isinstance(item, AmdSmiListItem) for item in gpu_list)
    assert [item.gpu for item in gpu_list] == [0, 1, 2, 3]
    assert [item.bdf for item in gpu_list] == [
        "0000:a1:00.0",
        "0000:a2:00.0",
        "0000:a3:00.0",
        "0000:a4:00.0",
    ]
    assert gpu_list[3].uuid == "00000000-0000-0000-0000-000000000004"
    assert gpu_list[3].kfd_id == 1004
    assert gpu_list[3].node_id == 5
    assert not any(item.bdf == "0000:f1:00.0" for item in gpu_list)
    assert c.result.status == ExecutionStatus.WARNING  # It is a warning because of bad json data..
    assert not any(event.priority > EventPriority.WARNING for event in c.result.events)


def test_get_gpu_list_2(conn_mock, system_info, monkeypatch):
    """GPU list yields the GPUs only, with no parse error."""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "list --json" in cmd:
            return make_cmd_result(AMD_SMI_LIST_GPU)
        return make_cmd_result("", f"Unknown command: {cmd}", 1)

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    gpu_list = c.get_gpu_list()
    c.result.finalize()

    assert gpu_list is not None
    assert all(isinstance(item, AmdSmiListItem) for item in gpu_list)
    assert [item.gpu for item in gpu_list] == [0, 1, 2, 3]
    assert [item.bdf for item in gpu_list] == [
        "0000:a1:00.0",
        "0000:a2:00.0",
        "0000:a3:00.0",
        "0000:a4:00.0",
    ]
    assert gpu_list[3].uuid == "00000000-0000-0000-0000-000000000004"
    assert gpu_list[3].kfd_id == 1004
    assert gpu_list[3].node_id == 5
    # A single GPU array is valid JSON: no multi-document fallback, so nothing is logged.
    assert c.result.status == ExecutionStatus.OK
    assert not any(event.priority >= EventPriority.WARNING for event in c.result.events)


def test_get_process(collector):
    """Test process list parsing"""
    procs = collector.get_process()
    assert procs is not None and len(procs) == 1
    assert procs[0].gpu == 0
    assert len(procs[0].process_list) == 2

    p0 = procs[0].process_list[0].process_info
    assert p0.name == "python"
    assert p0.pid == 4242
    assert p0.mem_usage is not None and p0.mem_usage.unit == "B"
    assert p0.usage.gfx is not None and p0.usage.gfx.unit == "ns"

    p1 = procs[0].process_list[1].process_info
    assert p1.name == "test"
    assert p1.pid == 9999


def test_get_partition(collector):
    """Test partition parsing with multi-JSON output"""
    p = collector.get_partition()
    assert p is not None
    assert len(p.memory_partition) >= 1
    assert p.memory_partition[0].partition_type == "NPS1"


def test_get_firmware(collector):
    """Test firmware parsing"""
    fw = collector.get_firmware()
    assert fw is not None and len(fw) == 1
    assert fw[0].gpu == 0
    assert len(fw[0].fw_list) == 2
    assert fw[0].fw_list[0].fw_id == "SMU"
    assert fw[0].fw_list[0].fw_version == "55.33"


def test_get_static(collector):
    """Test static data parsing"""
    stat = collector.get_static()
    assert stat is not None and len(stat) == 1
    s = stat[0]

    # ASIC
    assert s.asic.market_name == "SomeGPU"
    assert s.asic.vendor_name == "AMD"
    assert s.asic.num_compute_units == 224

    # Board
    assert s.board.amdsmi_model_number == "Board-42"
    assert s.board.manufacturer_name == "ACME"

    # Bus/PCIe
    assert s.bus.bdf == "0000:0b:00.0"
    assert s.bus.max_pcie_width is not None
    assert s.bus.max_pcie_speed is not None

    # VRAM
    assert s.vram.type == "HBM3"
    assert s.vram.vendor == "Micron"
    assert s.vram.size is not None
    assert s.vram.size.value == 65536 * 1024 * 1024
    assert s.vram.size.unit == "B"

    # Cache
    assert s.cache_info is not None and len(s.cache_info) == 1
    cache = s.cache_info[0]
    assert cache.cache_level.value == 1
    assert cache.cache_properties

    if s.clock is not None:
        assert isinstance(s.clock, dict)
        if "clk" in s.clock and s.clock["clk"] is not None:
            assert s.clock["clk"].frequency_levels is not None


def test_static_vram_size_reads_current_amd_smi_size(collector):
    """amd-smi 27 reports VRAM as size.value plus a unit, not vram_size_mb."""
    size = collector._static_vram_size({"size": {"value": 294896, "unit": "MB"}})
    assert size is not None
    assert size.value == 294896
    assert size.unit == "MB"


def test_cache_properties_parsing(collector):
    """Test cache properties string parsing"""
    stat = collector.get_static()
    item = stat[0].cache_info[0]
    assert isinstance(item.cache.value, str) and item.cache.value.startswith("Label_")
    assert item.cache_properties
    assert {"PropertyA", "PropertyB", "PropertyC"}.issubset(set(item.cache_properties))


def test_static_data_without_vbios_defaults_to_none(conn_mock, system_info, monkeypatch):
    """When static JSON has no vbios block, get_static() yields AmdSmiStatic with vbios=None"""

    static_payload = {
        "gpu_data": [
            {
                "gpu": 0,
                "asic": {
                    "market_name": "SomeGPU",
                    "vendor_id": "1002",
                    "vendor_name": "AMD",
                    "subvendor_id": "1ABC",
                    "device_id": "0x1234",
                    "subsystem_id": "0x5678",
                    "rev_id": "A1",
                    "asic_serial": "ASERIAL",
                    "oam_id": 0,
                    "num_compute_units": 224,
                    "target_graphics_version": "GFX940",
                },
                "board": {
                    "model_number": "Board-42",
                    "product_serial": "SN0001",
                    "fru_id": "FRU-1",
                    "product_name": "ExampleBoard",
                    "manufacturer_name": "ACME",
                },
                "bus": {
                    "bdf": "0000:0b:00.0",
                    "max_pcie_width": 16,
                    "max_pcie_speed": 16.0,
                    "pcie_interface_version": "PCIe 5.0",
                    "slot_type": "PCIe",
                },
                "driver": {"driver_name": "amdgpu", "driver_version": "6.1.0"},
                "numa": {"node": 3, "affinity": 0},
                "vram": {
                    "vram_type": "HBM3",
                    "vram_vendor": "Micron",
                    "vram_bit_width": 4096,
                    "vram_size_mb": 65536,
                },
                "cache": {
                    "cache": [
                        {
                            "cache_level": 1,
                            "max_num_cu_shared": 8,
                            "num_cache_instance": 32,
                            "cache_size": 262144,
                            "cache_properties": "PropertyA; PropertyB; PropertyC",
                        }
                    ]
                },
                "clock": {"frequency": [500, 1500, 2000], "current": 1},
                "soc_pstate": {},
                "xgmi_plpd": {},
            }
        ]
    }

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "static -g all --json" in cmd:
            return make_cmd_result(make_json_response(static_payload))
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    stat = c.get_static()
    assert stat is not None and len(stat) == 1
    assert stat[0].vbios is None


def test_static_numa_node_na(conn_mock, system_info, monkeypatch):
    """N/A numa node is kept as a string, the same way affinity is."""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "static -g all --json" in cmd:
            return make_cmd_result(
                make_json_response(
                    [
                        {
                            "gpu": 0,
                            "bus": {"bdf": "0000:0b:00.0"},
                            "numa": {"node": "N/A", "affinity": "N/A"},
                        },
                        {
                            "gpu": 1,
                            "bus": {"bdf": "0000:0c:00.0"},
                            "numa": {"node": 3, "affinity": 0},
                        },
                    ]
                )
            )
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    stat = c.get_static()
    assert stat is not None and len(stat) == 2
    assert stat[0].numa.node == "N/A"
    assert stat[0].numa.affinity == "N/A"
    assert stat[1].numa.node == 3
    assert stat[1].numa.affinity == 0


def make_static_collector(conn_mock, system_info, monkeypatch, static_payload) -> AmdSmiCollector:
    """Create a collector whose only mocked amd-smi command is `static`."""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "static -g all --json" in cmd:
            return make_cmd_result(make_json_response(static_payload))
        return make_cmd_result("")

    collector = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(collector, "_run_sut_cmd", mock_run_sut_cmd)
    return collector


def test_static_bus_pcie_levels_collected(conn_mock, system_info, monkeypatch):
    """A pcie_levels block is kept on StaticBus; "N/A" becomes None."""
    pcie_levels_block = {"Level 0": "2.5 GT/s x16", "Level 1": "32 GT/s x16"}
    collector = make_static_collector(
        conn_mock,
        system_info,
        monkeypatch,
        [
            {"gpu": 0, "bus": {"bdf": "0000:0b:00.0", "pcie_levels": pcie_levels_block}},
            {"gpu": 1, "bus": {"bdf": "0000:0c:00.0", "pcie_levels": "N/A"}},
        ],
    )

    static_data = collector.get_static()

    assert static_data is not None and len(static_data) == 2
    assert static_data[0].bus.pcie_levels == pcie_levels_block
    assert static_data[1].bus.pcie_levels is None


def test_static_cache_info_list_collected(conn_mock, system_info, monkeypatch):
    """Newer amd-smi emits a top-level cache_info list; cache_acronym, cache_size and
    total_cache_size are kept with their units."""
    collector = make_static_collector(
        conn_mock,
        system_info,
        monkeypatch,
        [
            {
                "gpu": 0,
                "bus": {"bdf": "0000:0b:00.0"},
                "cache_info": [
                    {
                        "cache": 0,
                        "cache_acronym": "L1D",
                        "cache_properties": ["DATA_CACHE", "SIMD_CACHE"],
                        "cache_size": {"value": 32, "unit": "KB"},
                        "cache_level": 1,
                        "max_num_cu_shared": 1,
                        "num_cache_instance": 256,
                        "total_cache_size": {"value": 8192, "unit": "KB"},
                    },
                    {
                        "cache": 1,
                        "cache_acronym": "N/A",
                        "cache_properties": ["DATA_CACHE"],
                        "cache_size": "N/A",
                        "cache_level": 2,
                        "max_num_cu_shared": 8,
                        "num_cache_instance": 16,
                        "total_cache_size": "N/A",
                    },
                ],
            }
        ],
    )

    static_data = collector.get_static()

    assert static_data is not None and len(static_data) == 1
    cache_info = static_data[0].cache_info
    assert len(cache_info) == 2
    assert cache_info[0].cache_acronym == "L1D"
    assert cache_info[0].cache_size == ValueUnit(value=32, unit="KB")
    assert cache_info[0].total_cache_size == ValueUnit(value=8192, unit="KB")
    assert cache_info[0].cache_level.value == 1
    assert cache_info[1].cache_acronym is None
    assert cache_info[1].cache_size is None
    assert cache_info[1].total_cache_size is None


def test_static_legacy_cache_block_leaves_new_cache_fields_none(
    conn_mock, system_info, monkeypatch
):
    """Older amd-smi nests cache entries under cache.cache without the newer keys."""
    collector = make_static_collector(
        conn_mock,
        system_info,
        monkeypatch,
        [
            {
                "gpu": 0,
                "bus": {"bdf": "0000:0b:00.0"},
                "cache": {
                    "cache": [
                        {
                            "cache_level": 1,
                            "max_num_cu_shared": 8,
                            "num_cache_instance": 32,
                            "cache_size": 262144,
                            "cache_properties": "PropertyA; PropertyB",
                        }
                    ]
                },
            }
        ],
    )

    static_data = collector.get_static()

    assert static_data is not None and len(static_data) == 1
    cache_entry = static_data[0].cache_info[0]
    assert cache_entry.cache_size == ValueUnit(value=262144, unit="")
    assert cache_entry.cache_acronym is None
    assert cache_entry.total_cache_size is None
    assert static_data[0].bus.pcie_levels is None


def test_json_parse_error(conn_mock, system_info, monkeypatch):
    """Test handling of malformed JSON"""

    def mock_bad_json(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "version --json" in cmd:
            return make_cmd_result("{ invalid json }")
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_bad_json)

    result, data = c.collect_data()
    assert data is not None
    assert data.version is None
    assert len(result.events) > 0


def test_command_error(conn_mock, system_info, monkeypatch):
    """Test handling of command execution errors"""

    def mock_cmd_error(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        return make_cmd_result("Command output", "Command failed", 1)

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_cmd_error)

    result, data = c.collect_data()
    assert data is not None
    assert data.version is None
    assert data.gpu_list == []
    assert len(result.events) > 0
    command_error = next(
        event for event in result.events if event.description == "Error running amd-smi command"
    )
    assert command_error.data["stdout"] == "Command output"
    assert command_error.data["stderr"] == "Command failed"


def test_multi_json_parsing(conn_mock, system_info, monkeypatch):
    """Test parsing of multiple JSON objects with trailing text"""

    def mock_multi_json(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "test --json" in cmd:
            multi_json = (
                '[{"data": 1}]\n'
                '[{"data": 2}]\n'
                '[{"data": 3}]\n'
                "\n\nLegend:\n  * = Current mode\n"
            )
            return make_cmd_result(multi_json)
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_multi_json)

    result = c._run_amd_smi_dict("test")

    assert result is not None
    assert isinstance(result, list)
    assert len(result) == 3
    assert result[0] == [{"data": 1}]
    assert result[1] == [{"data": 2}]
    assert result[2] == [{"data": 3}]


def test_single_json_parsing(conn_mock, system_info, monkeypatch):
    """Test that single JSON parsing still works"""

    def mock_single_json(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "version --json" in cmd:
            return make_cmd_result(make_json_response([{"tool": "amdsmi", "version": "1.0"}]))
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_single_json)

    result = c._run_amd_smi_dict("version")

    assert result is not None
    assert isinstance(result, list)
    assert len(result) == 1
    assert result[0]["tool"] == "amdsmi"


def test_run_amd_smi_dict_appends_json_once(conn_mock, system_info, monkeypatch):
    """Every JSON command receives one --json from the runner."""
    seen = []

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        seen.append(cmd)
        return make_cmd_result(make_json_response({"ok": True}))

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    assert c._run_amd_smi_dict(c.CMD_LIST) == {"ok": True}
    assert c._run_amd_smi_dict(c.CMD_STATIC) == {"ok": True}
    assert c._run_amd_smi_dict(c.CMD_TOPOLOGY) == {"ok": True}
    assert c._run_amd_smi_dict("list --json") == {"ok": True}
    assert seen == [
        "amd-smi list --json",
        "amd-smi static -g all --json",
        "amd-smi topology --json",
        "amd-smi list --json",
    ]


def test_get_cper_afid_success(conn_mock, system_info, monkeypatch):
    """Test successful AFID retrieval from CPER file"""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "ras --afid --cper-file" in cmd:
            return make_cmd_result("12345\n")
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    afid = c._get_cper_afid("/path/to/test.cper")

    assert afid is not None
    assert afid == 12345


def test_get_cper_afid_invalid_output(conn_mock, system_info, monkeypatch):
    """Test AFID retrieval with invalid/non-integer output"""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "ras --afid --cper-file" in cmd:
            return make_cmd_result("not_a_number\n")
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    afid = c._get_cper_afid("/path/to/test.cper")

    assert afid is None
    assert any(event.priority == EventPriority.ERROR for event in c.result.events)


def test_get_cper_afid_table(conn_mock, system_info, monkeypatch):
    """Test AFID retrieval when amd-smi prints a file_name and list of afids table"""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "ras --afid --cper-file" in cmd:
            return make_cmd_result("file_name         list of afids\ncorrected-1.cper  29\n")
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    afid = c._get_cper_afid("/path/to/corrected-1.cper")
    c.result.finalize()

    assert afid == 29
    assert c.result.status == ExecutionStatus.OK
    assert not any(event.priority >= EventPriority.ERROR for event in c.result.events)


def test_get_cper_afid_absent(conn_mock, system_info, monkeypatch):
    """Test a dash or N/A AFID is recorded as none and does not fail the task"""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "ras --afid --cper-file" in cmd:
            if "boot.cper" in cmd:
                return make_cmd_result("file_name         list of afids\nboot.cper  N/A\n")
            return make_cmd_result("-\n")
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    assert c._get_cper_afid("/path/to/boot.cper") is None
    assert c._get_cper_afid("/path/to/other.cper") is None
    c.result.finalize()

    assert c.result.status == ExecutionStatus.OK
    assert not any(event.priority >= EventPriority.ERROR for event in c.result.events)


def test_parse_afid_output():
    """Parse a bare AFID, an AFID table, and an absent marker."""
    assert _parse_afid_output("12345\n") == 12345
    assert _parse_afid_output("file_name         list of afids\ncorrected-1.cper  29\n") == 29
    assert _parse_afid_output("file_name         list of afids\nboot.cper  N/A\n") is None
    assert _parse_afid_output("-\n") is None
    with pytest.raises(ValueError):
        _parse_afid_output("not_a_number\n")


def test_get_cper_afid_command_failure(conn_mock, system_info, monkeypatch):
    """Test AFID retrieval when command fails"""

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "ras --afid --cper-file" in cmd:
            return make_cmd_result("", stderr="Error: file not found", exit_code=1)
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    # _run_amd_smi returns None on non-zero exit code
    afid = c._get_cper_afid("/path/to/test.cper")

    assert afid is None


def test_collect_data_with_cper_file(conn_mock, system_info, mock_commands):
    """Test collect_data with cper_file_path argument"""
    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )

    # Add mock for AFID command
    original_mock = mock_commands

    def extended_mock(cmd: str) -> MagicMock:
        if "ras --afid --cper-file" in cmd:
            return make_cmd_result("99999\n")
        return original_mock(cmd)

    c._run_sut_cmd = extended_mock

    args = AmdSmiCollectorArgs(cper_file_path="/path/to/test.cper")
    result, data = c.collect_data(args)

    assert result is not None
    assert data is not None
    assert "/path/to/test.cper" in data.cper_afids
    assert data.cper_afids["/path/to/test.cper"] == 99999


def test_collect_data_without_cper_file(conn_mock, system_info, mock_commands):
    """Test collect_data without cper_file_path argument"""

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    c._run_sut_cmd = mock_commands

    result, data = c.collect_data()

    assert result is not None
    assert data is not None
    assert isinstance(data.cper_afids, dict)


def test_get_cper_data_with_afids(conn_mock, system_info, monkeypatch):
    """Test get_cper_data returns both CPER files and AFIDs"""

    def mock_run_sut_cmd(cmd: str, sudo: bool = False) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "ras --cper --folder" in cmd:
            return make_cmd_result("Created test1.cper\nCreated test2.cper\n")
        if "mkdir -p" in cmd or "tar -czf" in cmd:
            return make_cmd_result("")
        if "ras --afid --cper-file" in cmd:
            if "test1.cper" in cmd:
                return make_cmd_result("12345\n")
            elif "test2.cper" in cmd:
                return make_cmd_result("67890\n")
        return make_cmd_result("")

    def mock_read_sut_file(path: str, encoding=None, strip=False, log_artifact=False):
        tar_buffer = io.BytesIO()
        with tarfile.open(fileobj=tar_buffer, mode="w:gz") as tar:
            for name in ["test1.cper", "test2.cper"]:
                info = tarfile.TarInfo(name=name)
                info.size = len(b"fake cper data")
                tar.addfile(info, io.BytesIO(b"fake cper data"))

        tar_buffer.seek(0)
        mock_artifact = MagicMock()
        mock_artifact.contents = tar_buffer.read()
        return mock_artifact

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)
    monkeypatch.setattr(c, "_read_sut_file", mock_read_sut_file)

    cper_files, cper_afids = c.get_cper_data()

    assert len(cper_files) == 2
    assert cper_files[0].file_name == "test1.cper"
    assert cper_files[1].file_name == "test2.cper"
    assert cper_afids == {"test1.cper": 12345, "test2.cper": 67890}


def test_get_cper_data_no_cper_files(conn_mock, system_info, monkeypatch):
    """Test get_cper_data returns empty lists when no CPER files created"""

    def mock_run_sut_cmd(cmd: str, sudo: bool = False) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "ras --cper --folder" in cmd:
            return make_cmd_result("No CPER files created\n")
        if "mkdir -p" in cmd:
            return make_cmd_result("")
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)

    cper_files, cper_afids = c.get_cper_data()

    assert cper_files == []
    assert cper_afids == {}


def test_collect_data_with_both_auto_and_custom_cper(conn_mock, system_info, monkeypatch):
    """Test that both auto-collected and custom CPER AFIDs are stored in cper_afids"""

    def mock_run_sut_cmd(cmd: str, sudo: bool = False) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "version --json" in cmd:
            return make_cmd_result(
                make_json_response(
                    [
                        {
                            "tool": "amdsmi",
                            "amdsmi_library_version": "1.2.3",
                            "rocm_version": "6.1.0",
                        }
                    ]
                )
            )
        if "list --json" in cmd:
            return make_cmd_result(make_json_response([{"gpu": 0, "bdf": "0000:0b:00.0"}]))
        if "ras --cper --folder" in cmd:
            return make_cmd_result("Created auto1.cper\n")
        if "ras --afid --cper-file" in cmd:
            if "auto1.cper" in cmd:
                return make_cmd_result("11111\n")
            elif "custom.cper" in cmd:
                return make_cmd_result("99999\n")
        if "mkdir -p" in cmd or "tar -czf" in cmd:
            return make_cmd_result("")
        if "static -g all --json" in cmd:
            return make_cmd_result(make_json_response({"gpu_data": []}))
        return make_cmd_result("")

    def mock_read_sut_file(path: str, encoding=None, strip=False, log_artifact=False):
        tar_buffer = io.BytesIO()
        with tarfile.open(fileobj=tar_buffer, mode="w:gz") as tar:
            info = tarfile.TarInfo(name="auto1.cper")
            info.size = len(b"auto cper data")
            tar.addfile(info, io.BytesIO(b"auto cper data"))
        tar_buffer.seek(0)
        mock_artifact = MagicMock()
        mock_artifact.contents = tar_buffer.read()
        return mock_artifact

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)
    monkeypatch.setattr(c, "_read_sut_file", mock_read_sut_file)

    args = AmdSmiCollectorArgs(cper_file_path="/home/user/custom.cper")
    result, data = c.collect_data(args)

    assert result is not None
    assert data is not None
    assert "auto1.cper" in data.cper_afids
    assert data.cper_afids["auto1.cper"] == 11111
    assert "/home/user/custom.cper" in data.cper_afids
    assert data.cper_afids["/home/user/custom.cper"] == 99999


def fabric_json_entry(gpu: int) -> dict[str, Any]:
    """Build one `amd-smi fabric --json` entry as emitted by the tool."""
    return {
        "gpu": gpu,
        "fabric": {
            "gpu": gpu,
            "bdf": f"{gpu + 1:04d}:01:00.0",
            "fabric_info": {
                "bdf": f"{gpu + 1:04d}:01:00.1",
                "version": 4294967295,
                "accelerator_id": 7 - gpu,
                "fabric_type": "UALOE",
                "bandwidth": {"value": 0, "unit": "Mb/s"},
                "latency": {"value": 0, "unit": "ns"},
                "ppod_id": "4c8fab1c-fb8b-42aa-92ae-ea17ca953bdb",
                "ppod_size": 72,
                "vpod_id": 0,
                "vpod_size": 0,
                "local_accelerators": "0, 0, 0, 0, 0, 0, 0, 0",
                "local_active_accelerators": ["0, 0, 0, 0, 0, 0, 0, 0"],
                "addr_mode": "UNKNOWN",
                "accel_state": "UNKNOWN",
            },
            "fabric_telemetry": "N/A",
        },
    }


def make_fabric_collector(conn_mock, system_info, monkeypatch, fabric_payload) -> AmdSmiCollector:
    """Create a collector whose only mocked amd-smi command is `fabric`."""

    def mock_run_sut_cmd(cmd: str, sudo: bool = False) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "fabric --json" in cmd:
            if fabric_payload is None:
                return make_cmd_result("", "fabric not supported", 1)
            return make_cmd_result(make_json_response(fabric_payload))
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)
    return c


def test_get_fabric(conn_mock, system_info, monkeypatch):
    """Test fabric parsing from the nested {'gpu': n, 'fabric': {...}} output"""
    payload = [fabric_json_entry(0), fabric_json_entry(1)]
    c = make_fabric_collector(conn_mock, system_info, monkeypatch, payload)

    fabric = c.get_fabric()

    assert len(fabric) == 2
    assert [f.gpu for f in fabric] == [0, 1]
    assert fabric[0].bdf == "0001:01:00.0"
    info = fabric[0].fabric_info
    assert info is not None
    assert info.fabric_type == "UALOE"
    assert info.accelerator_id == 7
    assert info.ppod_id == "4c8fab1c-fb8b-42aa-92ae-ea17ca953bdb"
    assert info.ppod_size == 72
    assert info.bandwidth is not None and info.bandwidth.unit == "Mb/s"
    assert info.latency is not None and info.latency.unit == "ns"


def test_get_fabric_drops_fabric_telemetry(conn_mock, system_info, monkeypatch):
    """Test that the large fabric_telemetry payload is not collected"""
    entry = fabric_json_entry(0)
    entry["fabric"]["fabric_telemetry"] = {"links": [{"id": i} for i in range(64)]}
    c = make_fabric_collector(conn_mock, system_info, monkeypatch, [entry])

    fabric = c.get_fabric()

    assert len(fabric) == 1
    assert "fabric_telemetry" not in fabric[0].model_dump()


def test_get_fabric_gpu_data_wrapper(conn_mock, system_info, monkeypatch):
    """Test fabric parsing when output is wrapped in a gpu_data key"""
    payload = {"gpu_data": [fabric_json_entry(0), fabric_json_entry(1), fabric_json_entry(2)]}
    c = make_fabric_collector(conn_mock, system_info, monkeypatch, payload)

    fabric = c.get_fabric()

    assert [f.gpu for f in fabric] == [0, 1, 2]


def test_get_fabric_flat_entry(conn_mock, system_info, monkeypatch):
    """Test fabric parsing when entries are not nested under a fabric key"""
    payload = [fabric_json_entry(0)["fabric"]]
    c = make_fabric_collector(conn_mock, system_info, monkeypatch, payload)

    fabric = c.get_fabric()

    assert len(fabric) == 1
    assert fabric[0].gpu == 0
    assert fabric[0].fabric_info is not None


def test_get_fabric_command_failure(conn_mock, system_info, monkeypatch):
    """Test fabric returns an empty list when amd-smi fabric fails"""
    c = make_fabric_collector(conn_mock, system_info, monkeypatch, None)

    assert c.get_fabric() == []


def test_get_fabric_na_values(conn_mock, system_info, monkeypatch):
    """Test fabric handles N/A values reported by amd-smi"""
    entry = fabric_json_entry(0)
    entry["fabric"]["bdf"] = "N/A"
    entry["fabric"]["fabric_info"] = "N/A"
    c = make_fabric_collector(conn_mock, system_info, monkeypatch, [entry])

    fabric = c.get_fabric()

    assert len(fabric) == 1
    assert fabric[0].bdf is None
    assert fabric[0].fabric_info is None


# NODE


def node_json_entry(include_gtt: bool = True) -> dict[str, Any]:
    """Build one dummy `amd-smi node --json` entry as emitted by the tool."""
    node: dict[str, Any] = {
        "power_management": {"limit": "N/A", "status": "N/A", "threshold": "N/A"},
    }
    if include_gtt:
        node["gtt"] = {"size_gb": 100.0, "size_pages": 1000}
    return {"node": node}


def make_node_collector(conn_mock, system_info, monkeypatch, node_payload) -> AmdSmiCollector:
    """Create a collector whose only mocked amd-smi command is `node`."""

    def mock_run_sut_cmd(cmd: str, sudo: bool = False) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "node --json" in cmd:
            if node_payload is None:
                return make_cmd_result("", "node not supported", 1)
            return make_cmd_result(make_json_response(node_payload))
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)
    return c


def test_get_node(conn_mock, system_info, monkeypatch):
    """Test node parsing from the {"node": {...}} array shape."""
    payload = [node_json_entry()]
    c = make_node_collector(conn_mock, system_info, monkeypatch, payload)

    node = c.get_node()

    assert len(node) == 1
    assert node[0].node.gtt.size_gb == 100.0
    assert node[0].node.gtt.size_pages == 1000
    assert node[0].node.power_management.limit is None
    assert node[0].node.power_management.status is None
    assert node[0].node.power_management.threshold is None


def test_get_node_missing_gtt(conn_mock, system_info, monkeypatch):
    """gtt may be entirely absent from a node entry."""
    payload = [node_json_entry(include_gtt=False)]
    c = make_node_collector(conn_mock, system_info, monkeypatch, payload)

    node = c.get_node()

    assert len(node) == 1
    assert node[0].node.gtt is None


def test_get_node_command_failure(conn_mock, system_info, monkeypatch):
    """Test get_node returns an empty list when the command fails."""
    c = make_node_collector(conn_mock, system_info, monkeypatch, None)

    assert c.get_node() == []


def test_get_node_real_hardware_shape(conn_mock, system_info, monkeypatch):
    """Real amd-smi reports power_management.limit/threshold as value+unit dicts
    (not bare numbers/"N/A" strings), and includes a base_board.temperature block."""
    payload = [
        {
            "node": {
                "power_management": {
                    "limit": {"value": 0, "unit": "W"},
                    "status": "DISABLED",
                    "threshold": "N/A",
                },
                "base_board": {
                    "temperature": {
                        "UBB_FPGA": {"value": -1, "unit": "°C"},
                        "IBC": {"value": -1, "unit": "°C"},
                    }
                },
                "gtt": {"size_gb": 256.000, "size_pages": 65900000},
            }
        }
    ]
    c = make_node_collector(conn_mock, system_info, monkeypatch, payload)

    node = c.get_node()

    assert len(node) == 1
    pm = node[0].node.power_management
    assert pm.limit.value == 0
    assert pm.limit.unit == "W"
    assert pm.status == "DISABLED"
    assert pm.threshold is None

    temps = node[0].node.base_board.temperature
    assert temps["UBB_FPGA"].value == -1
    assert temps["UBB_FPGA"].unit == "°C"
    assert temps["IBC"].value == -1


def test_get_node_base_board_temperature_na(conn_mock, system_info, monkeypatch):
    """Base board sensors amd-smi cannot read ("N/A") are skipped instead of
    failing validation and skipping the whole node entry."""
    payload = [
        {
            "node": {
                "power_management": {"limit": {"value": 0, "unit": "W"}, "status": "DISABLED"},
                "base_board": {
                    "temperature": {
                        "UBB_FPGA": "N/A",
                        "UBB_FRONT": {"value": 30, "unit": "°C"},
                    }
                },
            }
        }
    ]
    collector = make_node_collector(conn_mock, system_info, monkeypatch, payload)

    node = collector.get_node()

    assert len(node) == 1
    temperature_readings = node[0].node.base_board.temperature
    assert "UBB_FPGA" not in temperature_readings
    assert temperature_readings["UBB_FRONT"].value == 30
    assert not [
        event
        for event in collector.result.events
        if "Failed to build NodeInfo" in event.description
    ]


# CPU / CORE METRICS


def cpu_metric_json_entry(cpu: int = 0) -> dict[str, Any]:
    """Build one dummy `amd-smi metric --cpu all --json` entry as emitted by the tool."""
    return {
        "cpu": cpu,
        "power_metrics": {
            "socket power": "100.000 W",
            "socket power limit": "200.000 W",
            "socket max power limit": "200.000 W",
        },
        "prochot": {"prochot_status": 0},
        "freq_metrics": {
            "fclkmemclk": {"fclk": "1000 MHz", "mclk": "2000 MHz"},
            "cclkfreqlimit": "2000 MHz",
            "soc_current_active_freq_limit": {
                "freq": "2000 MHz",
                "freq_src": "['Example']",
            },
            "soc_freq_range": {
                "max_socket_freq": "2000 MHz",
                "min_socket_freq": "500 MHz",
            },
        },
        "c0_residency": {"residency": "1 %"},
        "svi_telemetry_all_rails": {"power": "1000 mW"},
        "pwr_eff_mode": {"mode": "0"},
        "metric_version": {"version": 1},
        "metrics_table": {"cpu_family": 1, "cpu_model": 1, "response": "N/A"},
        "socket_energy": {"response": "1000.0 J"},
        "ddr_bandwidth": {
            "response": {
                "ddr_bw_max_bw": "100 Gbps",
                "ddr_bw_utilized_bw": "0 Gbps",
                "ddr_bw_utilized_pct": "0 %",
            }
        },
        "cpu_temp": {"response": "N/A"},
        "xgmi_pstate_range": {"min_pstate": "N/A", "max_pstate": "N/A"},
        "railisofreq_policy": {"value": 0},
        "dfcstate_ctrl": {"value": 1},
        "pc6_enable": {"value": "N/A"},
        "cc6_enable": {"value": "N/A"},
        "tdelta": {"value": "N/A"},
        "enabled_commands": {
            "READ_ENABLED_COMMANDS_BITMASK0": "N/A",
            "READ_ENABLED_COMMANDS_BITMASK1": "N/A",
            "READ_ENABLED_COMMANDS_BITMASK2": "N/A",
            "WRITE_ENABLED_COMMANDS_BITMASK0": "N/A",
            "WRITE_ENABLED_COMMANDS_BITMASK1": "N/A",
            "WRITE_ENABLED_COMMANDS_BITMASK2": "N/A",
        },
        "sdps_limit": {"value": "N/A"},
    }


def core_metric_json_entry(core: int = 0) -> dict[str, Any]:
    """Build a `amd-smi metric --core all --json` entry as emitted by the tool."""
    return {
        "core": core,
        "boost_limit": {"value": 2000},
        "curr_active_freq_core_limit": {"value": "2000 MHz"},
        "core_energy": {"value": "N/A"},
        "ccd_power": {"value": "N/A"},
        "floor_limit": {"value": "N/A"},
        "eff_floor_limit": {"value": "N/A"},
    }


def make_cpu_core_collector(
    conn_mock, system_info, monkeypatch, cpu_payload=None, core_payload=None
) -> AmdSmiCollector:
    """Create a collector with metric --cpu/--core all commands."""

    def mock_run_sut_cmd(cmd: str, sudo: bool = False) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        if "metric --cpu all --json" in cmd:
            if cpu_payload is None:
                return make_cmd_result("", "cpu metrics not supported", 1)
            return make_cmd_result(make_json_response(cpu_payload))
        if "metric --core all --json" in cmd:
            if core_payload is None:
                return make_cmd_result("", "core metrics not supported", 1)
            return make_cmd_result(make_json_response(core_payload))
        return make_cmd_result("")

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)
    return c


def test_get_cpu_metric(conn_mock, system_info, monkeypatch):
    """Test CPU metric parsing from the amd-smi metric --cpu all --json shape."""
    payload = {"cpu_data": [cpu_metric_json_entry()]}
    c = make_cpu_core_collector(conn_mock, system_info, monkeypatch, cpu_payload=payload)

    cpu_metric = c.get_cpu_metric()

    assert len(cpu_metric) == 1
    entry = cpu_metric[0]
    assert entry.cpu == 0
    assert entry.power_metrics.socket_power.value == 100.0
    assert entry.power_metrics.socket_power_limit.unit == "W"
    assert entry.prochot.prochot_status == 0
    assert entry.freq_metrics.fclkmemclk.fclk.value == 1000
    assert entry.ddr_bandwidth.response.ddr_bw_max_bw.value == 100
    assert entry.cpu_temp.response is None
    assert entry.sdps_limit is None
    assert entry.xgmi_pstate_range.min_pstate is None


def test_get_cpu_metric_command_failure(conn_mock, system_info, monkeypatch):
    """Test get_cpu_metric returns an empty list when the command fails."""
    c = make_cpu_core_collector(conn_mock, system_info, monkeypatch, cpu_payload=None)

    assert c.get_cpu_metric() == []


def test_get_core_metric(conn_mock, system_info, monkeypatch):
    """Test core metric parsing from the amd-smi metric --core all --json shape."""
    payload = {"core_data": [core_metric_json_entry(), core_metric_json_entry(core=1)]}
    c = make_cpu_core_collector(conn_mock, system_info, monkeypatch, core_payload=payload)

    core_metric = c.get_core_metric()

    assert [entry.core for entry in core_metric] == [0, 1]
    assert core_metric[0].boost_limit.value == 2000
    assert core_metric[0].curr_active_freq_core_limit.unit == "MHz"
    assert core_metric[0].core_energy is None
    assert core_metric[0].ccd_power is None
    assert core_metric[0].floor_limit is None


def test_get_core_metric_command_failure(conn_mock, system_info, monkeypatch):
    """Test get_core_metric returns an empty list when the command fails."""
    c = make_cpu_core_collector(conn_mock, system_info, monkeypatch, core_payload=None)

    assert c.get_core_metric() == []


# ---------------------------------------------------------------------------
# CPU metric flags that require an explicit argument (not covered by
# ``metric --cpu all``).
# ---------------------------------------------------------------------------


def make_cpu_arg_collector(
    conn_mock, system_info, monkeypatch, responses: dict[str, Any]
) -> tuple[AmdSmiCollector, list[str]]:
    """Create a collector driven by an exact command -> JSON-payload map."""
    calls: list[str] = []

    def mock_run_sut_cmd(cmd: str) -> MagicMock:
        if "which amd-smi" in cmd:
            return make_cmd_result("/usr/bin/amd-smi")
        assert cmd.startswith("amd-smi ") and cmd.endswith(" --json")
        key = cmd[len("amd-smi ") : -len(" --json")]
        calls.append(key)
        if key not in responses:
            return make_cmd_result("", "not captured in test", 1)
        return make_cmd_result(make_json_response(responses[key]))

    c = AmdSmiCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.PASSIVE,
        connection=conn_mock,
    )
    monkeypatch.setattr(c, "_run_sut_cmd", mock_run_sut_cmd)
    return c, calls


def _dimm_payload(group_key: str, response: Any) -> dict:
    """Build a ``{"cpu_data": [...]}`` payload for a DIMM-flag response group."""
    return {"cpu_data": [{"cpu": 0, group_key: {"response": response}}]}


def test_get_cpu_dimm_pow_consumption_stops_after_na_grace(conn_mock, system_info, monkeypatch):
    """DIMM 0-1 populated, 2-3 N/A (real capture shape): collect the 2 real
    entries and stop after CPU_SEQUENTIAL_NA_GRACE consecutive misses, never
    probing address 4+."""
    responses = {
        "metric --cpu-dimm-pow-consumption 0": _dimm_payload(
            "dimm_pow_consumption",
            {
                "dimm_power_consumed": "3688 mW",
                "dimm_power_update_rate": "0 ms",
                "dimm_dimm_addr": 0,
            },
        ),
        "metric --cpu-dimm-pow-consumption 1": _dimm_payload(
            "dimm_pow_consumption",
            {
                "dimm_power_consumed": "3562 mW",
                "dimm_power_update_rate": "256 ms",
                "dimm_dimm_addr": 0,
            },
        ),
        "metric --cpu-dimm-pow-consumption 2": _dimm_payload("dimm_pow_consumption", "N/A"),
        "metric --cpu-dimm-pow-consumption 3": _dimm_payload("dimm_pow_consumption", "N/A"),
    }
    c, calls = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses)

    entries = c.get_cpu_dimm_pow_consumption()

    assert [e.dimm_addr for e in entries] == [0, 1]
    assert entries[0].dimm_power_consumed.value == 3688
    assert entries[0].dimm_power_consumed.unit == "mW"
    assert entries[1].dimm_power_update_rate.value == 256
    assert calls == [
        "metric --cpu-dimm-pow-consumption 0",
        "metric --cpu-dimm-pow-consumption 1",
        "metric --cpu-dimm-pow-consumption 2",
        "metric --cpu-dimm-pow-consumption 3",
    ]


def test_get_cpu_dimm_pow_consumption_command_failure_stops_immediately(
    conn_mock, system_info, monkeypatch
):
    """A hard command failure at address 0 stops enumeration immediately."""
    c, calls = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses={})

    assert c.get_cpu_dimm_pow_consumption() == []
    assert calls == ["metric --cpu-dimm-pow-consumption 0"]


def test_get_cpu_dimm_thermal_sensor_parses_spaced_unit_temperature(
    conn_mock, system_info, monkeypatch
):
    """``"0.0 Degrees C"`` must parse into value=0.0/unit="Degrees C" (the
    shared ValueUnit regex doesn't allow a space inside the unit, so this
    field needs ``coerce_spaced_unit_value_unit_input``)."""
    responses = {
        "metric --cpu-dimm-thermal-sensor 0": _dimm_payload(
            "dimm_thermal_sensor",
            {
                "dimm_thermal_sensor_value": 0,
                "dimm_thermal_update_rate": "0 ms",
                "dimm_thermal_dimm_addr": 0,
                "dimm_thermal_temperature": "0.0 Degrees C",
            },
        ),
        "metric --cpu-dimm-thermal-sensor 1": _dimm_payload("dimm_thermal_sensor", "N/A"),
        "metric --cpu-dimm-thermal-sensor 2": _dimm_payload("dimm_thermal_sensor", "N/A"),
    }
    c, _ = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses)

    entries = c.get_cpu_dimm_thermal_sensor()

    assert len(entries) == 1
    assert entries[0].dimm_thermal_temperature.value == 0.0
    assert entries[0].dimm_thermal_temperature.unit == "Degrees C"
    assert entries[0].dimm_thermal_sensor_value == 0


def test_get_cpu_dimm_temp_range_rate(conn_mock, system_info, monkeypatch):
    """Plain-int fields (no units) parse directly; N/A collapses the group."""
    responses = {
        "metric --cpu-dimm-temp-range-rate 0": _dimm_payload(
            "dimm_temp_range_rate",
            {"dimm_temperature_range": 0, "dimm_refresh_rate": 0},
        ),
        "metric --cpu-dimm-temp-range-rate 1": _dimm_payload("dimm_temp_range_rate", "N/A"),
        "metric --cpu-dimm-temp-range-rate 2": _dimm_payload("dimm_temp_range_rate", "N/A"),
    }
    c, _ = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses)

    entries = c.get_cpu_dimm_temp_range_rate()

    assert [e.dimm_addr for e in entries] == [0]
    assert entries[0].dimm_temperature_range == 0
    assert entries[0].dimm_refresh_rate == 0


def test_get_cpu_lclk_dpm_level_stops_after_na_grace(conn_mock, system_info, monkeypatch):
    """NBIO 0-3 populated, stop after 2 consecutive N/A."""
    dpm_range = {"nbio_max_dpm_level": 1, "nbio_min_dpm_level": 0}
    responses = {
        f"metric --cpu-lclk-dpm-level {i}": {
            "cpu_data": [{"cpu": 0, "socket_dpm": {"dpml_level_range": dpm_range}}]
        }
        for i in range(4)
    }
    responses["metric --cpu-lclk-dpm-level 4"] = {
        "cpu_data": [{"cpu": 0, "socket_dpm": {"dpml_level_range": "N/A"}}]
    }
    responses["metric --cpu-lclk-dpm-level 5"] = {
        "cpu_data": [{"cpu": 0, "socket_dpm": {"dpml_level_range": "N/A"}}]
    }
    c, calls = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses)

    entries = c.get_cpu_lclk_dpm_level()

    assert [e.nbio_id for e in entries] == [0, 1, 2, 3]
    assert entries[0].nbio_max_dpm_level == 1
    assert entries[0].nbio_min_dpm_level == 0
    assert calls == [f"metric --cpu-lclk-dpm-level {i}" for i in range(6)]


def test_get_cpu_svi3_vr_controller_temp_probes_full_fixed_candidate_set(
    conn_mock, system_info, monkeypatch
):
    """SVI3's candidate set (TYPE 0, TYPE 1 x rail 0-4) is small and fully
    documented by amd-smi --help, so every combination is always probed and
    kept, including all-N/A."""
    na_group = {"RAIL_SELECTION": "N/A", "RAIL_INDEX": "N/A", "TEMPERATURE": "N/A"}
    responses = {
        "metric --cpu-svi3-vr-controller-temp 0": {
            "cpu_data": [{"cpu": 0, "svi3_vr_controller_temp": na_group}]
        },
        **{
            f"metric --cpu-svi3-vr-controller-temp 1 {rail}": {
                "cpu_data": [{"cpu": 0, "svi3_vr_controller_temp": na_group}]
            }
            for rail in range(5)
        },
    }
    c, calls = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses)

    entries = c.get_cpu_svi3_vr_controller_temp()

    assert [(e.rail_type, e.rail_index) for e in entries] == [
        (0, None),
        (1, 0),
        (1, 1),
        (1, 2),
        (1, 3),
        (1, 4),
    ]
    assert all(e.temperature is None for e in entries)
    assert calls == [
        "metric --cpu-svi3-vr-controller-temp 0",
        "metric --cpu-svi3-vr-controller-temp 1 0",
        "metric --cpu-svi3-vr-controller-temp 1 1",
        "metric --cpu-svi3-vr-controller-temp 1 2",
        "metric --cpu-svi3-vr-controller-temp 1 3",
        "metric --cpu-svi3-vr-controller-temp 1 4",
    ]


def test_get_cpu_xgmi_bandwidth_keeps_na_links_and_probes_every_bw(
    conn_mock, system_info, monkeypatch
):
    """Every candidate link is kept (N/A included, no filtering) and
    every XGMI_BW value is probed for every link (no shared-link-id
    optimization across BW values)."""

    def payload(band_width):
        return {"cpu_data": [{"cpu": 0, "xgmi_bandwidth": {"band_width": band_width}}]}

    real_links = {"G0": "37 Mbps", "G1": "37 Mbps", "G2": "92444 Mbps"}
    responses = {}
    for bw in (1, 2, 4):
        for link_id in AmdSmiCollector.CPU_LINK_ID_CANDIDATES:
            responses[f"metric --cpu-xgmi-bandwidth {bw} {link_id}"] = payload(
                real_links.get(link_id, "N/A")
            )
    c, calls = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses)

    entries = c.get_cpu_xgmi_bandwidth()

    assert len(entries) == 3 * len(AmdSmiCollector.CPU_LINK_ID_CANDIDATES)
    assert len(calls) == len(entries)
    by_bw_link = {(e.xgmi_bw, e.link_id): e.band_width for e in entries}
    assert by_bw_link[(1, "G2")].value == 92444
    assert by_bw_link[(1, "G2")].unit == "Mbps"
    assert by_bw_link[(1, "P2")] is None
    assert by_bw_link[(4, "G7")] is None


def test_get_cpu_io_bandwidth_independent_from_xgmi_validity(conn_mock, system_info, monkeypatch):
    """IO bandwidth's valid-link subset does not have to match xgmi-bandwidth's,
    it must be probed and kept independently."""

    def payload(band_width):
        return {"cpu_data": [{"cpu": 0, "io_bandwidth": {"band_width": band_width}}]}

    real_links = {"P2": "0 Mbps", "G0": "0 Mbps", "G1": "1 Mbps", "G2": "0 Mbps"}
    responses = {
        f"metric --cpu-io-bandwidth 1 {link_id}": payload(real_links.get(link_id, "N/A"))
        for link_id in AmdSmiCollector.CPU_LINK_ID_CANDIDATES
    }
    c, calls = make_cpu_arg_collector(conn_mock, system_info, monkeypatch, responses)

    entries = c.get_cpu_io_bandwidth()

    assert len(entries) == len(AmdSmiCollector.CPU_LINK_ID_CANDIDATES)
    assert len(calls) == len(entries)
    by_link = {e.link_id: e.band_width for e in entries}
    assert by_link["P2"].value == 0
    assert by_link["G1"].value == 1
    assert by_link["G3"] is None

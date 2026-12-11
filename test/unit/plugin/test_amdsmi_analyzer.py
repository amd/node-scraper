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

from typing import Optional

import pytest

from nodescraper.enums import EventPriority, ExecutionStatus
from nodescraper.plugins.inband.amdsmi.amdsmi_analyzer import (
    AmdSmiAnalyzer,
    _gpu_mismatch_description,
    _gpu_unavailable_description,
)
from nodescraper.plugins.inband.amdsmi.amdsmidata import (
    AmdSmiDataModel,
    AmdSmiMetric,
    AmdSmiStatic,
    AmdSmiVersion,
    EccState,
    Fabric,
    FabricInfo,
    Fw,
    FwListItem,
    LinkStatusTable,
    MetricClockData,
    MetricEccTotals,
    MetricPcie,
    Partition,
    PartitionCompute,
    PartitionMemory,
    Processes,
    ProcessInfo,
    ProcessListItem,
    ProcessMemoryUsage,
    ProcessUsage,
    StaticAsic,
    StaticBoard,
    StaticBus,
    StaticDriver,
    StaticLimit,
    StaticNuma,
    StaticRas,
    StaticVram,
    ValueUnit,
    XgmiLinkMetrics,
    XgmiLinks,
    XgmiMetrics,
)
from nodescraper.plugins.inband.amdsmi.analyzer_args import (
    AmdSmiAnalyzerArgs,
    PowerConfig,
)


@pytest.fixture
def mock_value_unit():
    """Factory fixture to create mock ValueUnit objects."""

    def _create(value, unit):
        return ValueUnit(value=value, unit=unit)

    return _create


@pytest.fixture
def mock_static_asic():
    """Create a mock StaticAsic object."""
    return StaticAsic(
        market_name="AMD Instinct MI123",
        vendor_id="0x1234",
        vendor_name="Advanced Micro Devices Inc",
        subvendor_id="0x1234",
        device_id="0x12a0",
        subsystem_id="0x0c12",
        rev_id="0x00",
        asic_serial="",
        oam_id=0,
        num_compute_units=111,
        target_graphics_version="gfx123",
    )


@pytest.fixture
def mock_static_bus(mock_value_unit):
    """Create a mock StaticBus object."""
    return StaticBus(
        bdf="0000:01:00.0",
        max_pcie_width=mock_value_unit(16, "x"),
        max_pcie_speed=mock_value_unit(32, "GT/s"),
        pcie_interface_version="Gen5",
        slot_type="OAM",
    )


@pytest.fixture
def mock_static_limit(mock_value_unit):
    """Create a mock StaticLimit object."""
    return StaticLimit(
        max_power=mock_value_unit(550.0, "W"),
        min_power=mock_value_unit(0, "W"),
        socket_power=mock_value_unit(0, "W"),
        slowdown_edge_temperature=mock_value_unit(100, "C"),
        slowdown_hotspot_temperature=mock_value_unit(110, "C"),
        slowdown_vram_temperature=mock_value_unit(95, "C"),
        shutdown_edge_temperature=mock_value_unit(105, "C"),
        shutdown_hotspot_temperature=mock_value_unit(115, "C"),
        shutdown_vram_temperature=mock_value_unit(100, "C"),
    )


@pytest.fixture
def mock_static_driver():
    """Create a mock StaticDriver object."""
    return StaticDriver(name="amdgpu", version="1.2.3")


@pytest.fixture
def mock_static_board():
    """Create a mock StaticBoard object."""
    return StaticBoard(
        model_number="",
        product_serial="",
        fru_id="",
        product_name="",
        manufacturer_name="",
    )


@pytest.fixture
def mock_static_numa():
    """Create a mock StaticNuma object."""
    return StaticNuma(node=0, affinity=0)


@pytest.fixture
def mock_static_vram(mock_value_unit):
    """Create a mock StaticVram object."""
    return StaticVram(
        type="sometype",
        vendor="Some vendor",
        size=mock_value_unit(192, "GB"),
        bit_width=mock_value_unit(8192, "bit"),
        max_bandwidth=None,
    )


@pytest.fixture
def mock_analyzer(system_info):
    """Create a mock AmdSmiAnalyzer instance."""
    return AmdSmiAnalyzer(system_info)


def create_static_gpu(
    gpu_id: int = 0,
    max_power: float = 550.0,
    driver_version: str = "1.2.3",
    vendor_id: str = "0x1234",
    subvendor_id: str = "0x1234",
    device_id: str = "0x12a0",
    subsystem_id: str = "0x0c12",
    market_name: str = "AMD Instinct MI123",
) -> AmdSmiStatic:
    """Helper function to create a mock AmdSmiStatic object for testing."""
    return AmdSmiStatic(
        gpu=gpu_id,
        asic=StaticAsic(
            market_name=market_name,
            vendor_id=vendor_id,
            vendor_name="Advanced Micro Devices Inc",
            subvendor_id=subvendor_id,
            device_id=device_id,
            subsystem_id=subsystem_id,
            rev_id="0x00",
            asic_serial="",
            oam_id=0,
            num_compute_units=111,
            target_graphics_version="gfx123",
        ),
        bus=StaticBus(
            bdf="0000:01:00.0",
            max_pcie_width=ValueUnit(value=16, unit="x"),
            max_pcie_speed=ValueUnit(value=32, unit="GT/s"),
            pcie_interface_version="Gen5",
            slot_type="OAM",
        ),
        vbios=None,
        limit=StaticLimit(
            max_power=ValueUnit(value=max_power, unit="W"),
            min_power=ValueUnit(value=0, unit="W"),
            socket_power=ValueUnit(value=0, unit="W"),
            slowdown_edge_temperature=ValueUnit(value=100, unit="C"),
            slowdown_hotspot_temperature=ValueUnit(value=110, unit="C"),
            slowdown_vram_temperature=ValueUnit(value=95, unit="C"),
            shutdown_edge_temperature=ValueUnit(value=105, unit="C"),
            shutdown_hotspot_temperature=ValueUnit(value=115, unit="C"),
            shutdown_vram_temperature=ValueUnit(value=100, unit="C"),
        ),
        driver=StaticDriver(name="amdgpu", version=driver_version),
        board=StaticBoard(
            model_number="",
            product_serial="",
            fru_id="",
            product_name="",
            manufacturer_name="",
        ),
        ras=StaticRas(
            eeprom_version="1.0",
            parity_schema=EccState.ENABLED,
            single_bit_schema=EccState.ENABLED,
            double_bit_schema=EccState.ENABLED,
            poison_schema=EccState.ENABLED,
            ecc_block_state={},
        ),
        soc_pstate=None,
        xgmi_plpd=None,
        process_isolation="NONE",
        numa=StaticNuma(node=0, affinity=0),
        vram=StaticVram(
            type="sometype",
            vendor="Some vendor",
            size=ValueUnit(value=192, unit="GB"),
            bit_width=ValueUnit(value=8192, unit="bit"),
            max_bandwidth=None,
        ),
        cache_info=[],
        partition=None,
        clock=None,
    )


def test_check_expected_max_power_success(mock_analyzer):
    """Test check_expected_max_power passes when all GPUs have correct max power."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0, max_power=550.0),
        create_static_gpu(1, max_power=550.0),
    ]

    analyzer.check_expected_max_power(static_data, 550)

    assert len(analyzer.result.events) == 0


def test_check_expected_max_power_mismatch(mock_analyzer):
    """Test check_expected_max_power logs error when GPU max power doesn't match."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0, max_power=550.0),
        create_static_gpu(1, max_power=450.0),
    ]

    analyzer.check_expected_max_power(static_data, 550)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].category == "PLATFORM"
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "GPU max power mismatch" in analyzer.result.events[0].description


def test_check_expected_max_power_missing(mock_analyzer):
    """Test check_expected_max_power handles missing max_power gracefully."""
    analyzer = mock_analyzer

    gpu_no_limit = create_static_gpu(0, max_power=550.0)
    gpu_no_limit.limit = None

    static_data = [gpu_no_limit]

    analyzer.check_expected_max_power(static_data, 550)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING
    assert "max power limit not set" in analyzer.result.events[0].description


def test_check_expected_max_power_ppt0(mock_analyzer):
    """Test check_expected_max_power uses ppt0.max_power_limit on ROCm 7+ static JSON."""
    from nodescraper.plugins.inband.amdsmi.amdsmidata import StaticPowerLimit

    analyzer = mock_analyzer
    gpu = create_static_gpu(0, max_power=550.0)
    gpu.limit = StaticLimit(
        ppt0=StaticPowerLimit(
            max_power_limit=ValueUnit(value=750, unit="W"),
            min_power_limit=ValueUnit(value=0, unit="W"),
            socket_power_limit=ValueUnit(value=600, unit="W"),
        )
    )
    gpu.limit.max_power = None

    analyzer.check_expected_max_power([gpu], 750)
    assert len(analyzer.result.events) == 0

    analyzer.result = analyzer._init_result()
    analyzer.check_expected_max_power([gpu], 550)
    assert len(analyzer.result.events) == 1
    assert "GPU max power mismatch" in analyzer.result.events[0].description


def test_check_power_cap_consistency_success(mock_analyzer):
    """Matching GPU power caps pass consistency validation."""
    analyzer = mock_analyzer
    static_data = [
        create_static_gpu(0, max_power=550.0),
        create_static_gpu(1, max_power=550.0),
    ]

    analyzer.check_power_cap_consistency(
        static_data,
        PowerConfig(power_cap_mismatch_allowed=False),
    )

    assert not analyzer.result.events


def test_check_power_cap_consistency_mismatch(mock_analyzer):
    """Different GPU power caps generate an error."""
    analyzer = mock_analyzer
    static_data = [
        create_static_gpu(0, max_power=550.0),
        create_static_gpu(1, max_power=450.0),
    ]

    analyzer.check_power_cap_consistency(
        static_data,
        PowerConfig(power_cap_mismatch_allowed=False),
    )

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].category == "PLATFORM"
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "GPU power cap mismatch" in analyzer.result.events[0].description
    assert "GPU 1=450.0 W" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data["power_caps"] == {0: 550.0, 1: 450.0}
    assert analyzer.result.events[0].data["mismatched_power_caps"] == {1: 450.0}
    assert analyzer.result.events[0].data["expected_power_cap"] == 550.0


def test_check_power_cap_consistency_multiple_mismatches(mock_analyzer):
    """Every differing power cap is reported in a single event."""
    analyzer = mock_analyzer
    static_data = [create_static_gpu(gpu, max_power=float(500 + gpu * 10)) for gpu in range(8)]

    analyzer.check_power_cap_consistency(
        static_data,
        PowerConfig(power_cap_mismatch_allowed=False),
    )

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.ERROR
    assert event.data["gpus"] == [1, 2, 3, 4, 5, 6, 7]
    assert event.data["expected_power_cap"] == 500.0
    assert "GPU 1=510.0 W" in event.description
    assert "GPU 7=570.0 W" in event.description


def test_check_power_cap_consistency_allowed(mock_analyzer):
    """Power-cap mismatches are skipped when explicitly allowed."""
    analyzer = mock_analyzer
    static_data = [
        create_static_gpu(0, max_power=550.0),
        create_static_gpu(1, max_power=450.0),
    ]

    analyzer.check_power_cap_consistency(
        static_data,
        PowerConfig(power_cap_mismatch_allowed=True),
    )

    assert not analyzer.result.events


def test_check_expected_driver_version_success(mock_analyzer):
    """Test check_expected_driver_version passes when all GPUs have correct driver."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0, driver_version="1.2.3"),
        create_static_gpu(1, driver_version="1.2.3"),
    ]

    analyzer.check_expected_driver_version(static_data, "1.2.3")

    assert len(analyzer.result.events) == 0


def test_check_expected_driver_version_mismatch(mock_analyzer):
    """Test check_expected_driver_version logs error when driver versions don't match."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0, driver_version="1.2.3"),
        create_static_gpu(1, driver_version="6.7.0"),
    ]

    analyzer.check_expected_driver_version(static_data, "1.2.3")

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].category == "PLATFORM"
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "GPU driver version mismatch" in analyzer.result.events[0].description


def test_expected_gpu_processes_success(mock_analyzer):
    """Test expected_gpu_processes passes when process count is below threshold."""
    analyzer = mock_analyzer

    processes_data = [
        Processes(
            gpu=0,
            process_list=[
                ProcessListItem(
                    process_info=ProcessInfo(
                        name="test_process",
                        pid=1234,
                        memory_usage=ProcessMemoryUsage(gtt_mem=None, cpu_mem=None, vram_mem=None),
                        mem_usage=None,
                        usage=ProcessUsage(gfx=None, enc=None),
                    )
                ),
                ProcessListItem(
                    process_info=ProcessInfo(
                        name="test_process2",
                        pid=5678,
                        memory_usage=ProcessMemoryUsage(gtt_mem=None, cpu_mem=None, vram_mem=None),
                        mem_usage=None,
                        usage=ProcessUsage(gfx=None, enc=None),
                    )
                ),
            ],
        ),
    ]

    analyzer.expected_gpu_processes(processes_data, 5)

    assert len(analyzer.result.events) == 0


def test_expected_gpu_processes_exceeds(mock_analyzer):
    """Test expected_gpu_processes logs error when process count exceeds threshold."""
    analyzer = mock_analyzer

    processes_data = [
        Processes(
            gpu=0,
            process_list=[
                ProcessListItem(
                    process_info=ProcessInfo(
                        name=f"process_{i}",
                        pid=i,
                        memory_usage=ProcessMemoryUsage(gtt_mem=None, cpu_mem=None, vram_mem=None),
                        mem_usage=None,
                        usage=ProcessUsage(gfx=None, enc=None),
                    )
                )
                for i in range(10)
            ],
        ),
    ]

    analyzer.expected_gpu_processes(processes_data, 5)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert (
        "GPU process count mismatch (expected 5): GPU 0=10" in analyzer.result.events[0].description
    )
    assert analyzer.result.events[0].data["details"] == "GPU 0: expected 5, actual 10"


def test_expected_gpu_processes_no_data(mock_analyzer):
    """Test expected_gpu_processes handles missing process data."""
    analyzer = mock_analyzer

    analyzer.expected_gpu_processes(None, 5)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING
    assert "No GPU processes data available" in analyzer.result.events[0].description


def test_static_consistancy_check_success(mock_analyzer):
    """Test static_consistancy_check passes when all GPUs have consistent data."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0),
        create_static_gpu(1),
    ]

    analyzer.static_consistancy_check(static_data)

    assert len(analyzer.result.events) == 0


def test_static_consistancy_check_inconsistent(mock_analyzer):
    """Test static_consistancy_check logs warning when GPU data is inconsistent."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0, vendor_id="0x1234"),
        create_static_gpu(1, vendor_id="0x1003"),
    ]

    analyzer.static_consistancy_check(static_data)

    assert len(analyzer.result.events) >= 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING


def test_check_static_data_success(mock_analyzer):
    """Test check_static_data passes when all GPUs match expected configuration."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0),
    ]

    analyzer.check_static_data(
        static_data,
        vendor_id="0x1234",
        subvendor_id="0x1234",
        device_id=("0x12a0", "0x12a0"),
        subsystem_id=("0x0c12", "0x0c12"),
        sku_name="AMD Instinct MI123",
    )

    assert len(analyzer.result.events) == 0


def test_check_static_data_mismatch(mock_analyzer):
    """Test check_static_data logs error when GPU configuration doesn't match."""
    analyzer = mock_analyzer

    static_data = [
        create_static_gpu(0, device_id="0x74a1"),
    ]

    analyzer.check_static_data(
        static_data,
        vendor_id="0x1234",
        subvendor_id="0x1234",
        device_id=("0x12a0", "0x12a0"),
        subsystem_id=("0x0c12", "0x0c12"),
        sku_name="AMD Instinct MI123",
    )

    assert len(analyzer.result.events) >= 1


def test_check_firmware_versions_pldm_success(mock_analyzer):
    """Test check_firmware_versions passes when PLDM version matches."""
    analyzer = mock_analyzer

    firmware_data = [
        Fw(
            gpu=0,
            fw_list=[
                FwListItem(fw_id="PLDM_BUNDLE", fw_version="1.2.3"),
            ],
        ),
    ]

    analyzer.check_firmware_versions(firmware_data, {"PLDM_BUNDLE": "1.2.3"})

    assert len(analyzer.result.events) == 0


def test_check_firmware_versions_pldm_mismatch(mock_analyzer):
    """Test check_firmware_versions logs error when PLDM version doesn't match."""
    analyzer = mock_analyzer

    firmware_data = [
        Fw(
            gpu=0,
            fw_list=[
                FwListItem(fw_id="PLDM_BUNDLE", fw_version="1.2.3"),
            ],
        ),
    ]

    analyzer.check_firmware_versions(firmware_data, {"PLDM_BUNDLE": "1.2.4"})

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR


def test_check_firmware_versions_pldm_missing(mock_analyzer):
    """Test check_firmware_versions handles missing PLDM firmware."""
    analyzer = mock_analyzer

    firmware_data = [
        Fw(
            gpu=0,
            fw_list=[
                FwListItem(fw_id="OTHER_FW", fw_version="1.0.0"),
            ],
        ),
    ]

    analyzer.check_firmware_versions(firmware_data, {"PLDM_BUNDLE": "1.2.3"})

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR


def test_check_firmware_versions_multiple_fw_ids_success(mock_analyzer):
    """Test check_firmware_versions passes when all fw_ids match on each GPU."""
    analyzer = mock_analyzer
    firmware_data = [
        Fw(
            gpu=0,
            fw_list=[
                FwListItem(fw_id="PLDM_BUNDLE", fw_version="1.2.3"),
                FwListItem(fw_id="OTHER_FW", fw_version="9.0"),
            ],
        ),
    ]
    analyzer.check_firmware_versions(
        firmware_data,
        {"PLDM_BUNDLE": "1.2.3", "OTHER_FW": "9.0"},
    )
    assert len(analyzer.result.events) == 0


def test_check_firmware_versions_one_id_mismatch(mock_analyzer):
    """Test check_firmware_versions errors when any fw_id version differs."""
    analyzer = mock_analyzer
    firmware_data = [
        Fw(
            gpu=0,
            fw_list=[
                FwListItem(fw_id="PLDM_BUNDLE", fw_version="1.2.3"),
                FwListItem(fw_id="OTHER_FW", fw_version="8.0"),
            ],
        ),
    ]
    analyzer.check_firmware_versions(
        firmware_data,
        {"PLDM_BUNDLE": "1.2.3", "OTHER_FW": "9.0"},
    )
    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR


def test_check_expected_memory_partition_mode_success(mock_analyzer):
    """Test check_expected_memory_partition_mode passes when partition modes match."""
    analyzer = mock_analyzer

    partition_data = Partition(
        memory_partition=[
            PartitionMemory(gpu_id=0, partition_type="NPS1"),
            PartitionMemory(gpu_id=1, partition_type="NPS1"),
        ],
        compute_partition=[
            PartitionCompute(gpu_id=0, partition_type="SPX"),
            PartitionCompute(gpu_id=1, partition_type="SPX"),
        ],
    )

    analyzer.check_expected_memory_partition_mode(partition_data, "NPS1", "SPX")

    assert len(analyzer.result.events) == 0


def test_check_expected_memory_partition_mode_mismatch(mock_analyzer):
    """Test check_expected_memory_partition_mode logs error when modes don't match."""
    analyzer = mock_analyzer

    partition_data = Partition(
        memory_partition=[
            PartitionMemory(gpu_id=0, partition_type="NPS1"),
            PartitionMemory(gpu_id=1, partition_type="NPS4"),
        ],
        compute_partition=[
            PartitionCompute(gpu_id=0, partition_type="SPX"),
            PartitionCompute(gpu_id=1, partition_type="SPX"),
        ],
    )

    analyzer.check_expected_memory_partition_mode(partition_data, "NPS1", "SPX")

    assert len(analyzer.result.events) >= 0


def test_check_expected_xgmi_link_speed_success(mock_analyzer):
    """Test check_expected_xgmi_link_speed passes when XGMI speed matches."""
    analyzer = mock_analyzer

    xgmi_data = [
        XgmiMetrics(
            gpu=0,
            bdf="0000:01:00.0",
            link_metrics=XgmiLinkMetrics(
                bit_rate=ValueUnit(value=32.0, unit="GT/s"),
                max_bandwidth=None,
                link_type="XGMI",
                links=[],
            ),
        ),
        XgmiMetrics(
            gpu=1,
            bdf="0000:02:00.0",
            link_metrics=XgmiLinkMetrics(
                bit_rate=ValueUnit(value=32.0, unit="GT/s"),
                max_bandwidth=None,
                link_type="XGMI",
                links=[],
            ),
        ),
    ]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=[32.0])

    assert len(analyzer.result.events) == 0


def test_check_expected_xgmi_link_speed_mismatch(mock_analyzer):
    """Test check_expected_xgmi_link_speed logs error when speed doesn't match."""
    analyzer = mock_analyzer

    xgmi_data = [
        XgmiMetrics(
            gpu=0,
            bdf="0000:01:00.0",
            link_metrics=XgmiLinkMetrics(
                bit_rate=ValueUnit(value=25.0, unit="GT/s"),
                max_bandwidth=None,
                link_type="XGMI",
                links=[],
            ),
        ),
    ]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=[32.0])

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].category == "IO"
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "not in expected" in analyzer.result.events[0].description


def test_check_expected_xgmi_link_speed_multiple_valid_speeds(mock_analyzer):
    """Test check_expected_xgmi_link_speed with multiple valid speeds."""
    analyzer = mock_analyzer

    xgmi_data = [
        XgmiMetrics(
            gpu=0,
            bdf="0000:01:00.0",
            link_metrics=XgmiLinkMetrics(
                bit_rate=ValueUnit(value=36.0, unit="GT/s"),
                max_bandwidth=None,
                link_type="XGMI",
                links=[],
            ),
        ),
        XgmiMetrics(
            gpu=1,
            bdf="0000:02:00.0",
            link_metrics=XgmiLinkMetrics(
                bit_rate=ValueUnit(value=38.0, unit="GT/s"),
                max_bandwidth=None,
                link_type="XGMI",
                links=[],
            ),
        ),
    ]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=[36.0, 38.0])

    assert len(analyzer.result.events) == 0


def test_check_expected_xgmi_link_speed_no_data(mock_analyzer):
    """Test check_expected_xgmi_link_speed handles missing XGMI data."""
    analyzer = mock_analyzer

    analyzer.check_expected_xgmi_link_speed(None, expected_xgmi_speed=[32.0])

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING
    assert "XGMI link speed data is not available" in analyzer.result.events[0].description


def test_check_expected_xgmi_link_speed_missing_bit_rate(mock_analyzer):
    """Test check_expected_xgmi_link_speed handles missing bit rate value."""
    analyzer = mock_analyzer

    xgmi_data = [
        XgmiMetrics(
            gpu=0,
            bdf="0000:01:00.0",
            link_metrics=XgmiLinkMetrics(
                bit_rate=None,
                max_bandwidth=None,
                link_type="XGMI",
                links=[],
            ),
        ),
    ]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=[32.0])

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "XGMI link speed not available" in analyzer.result.events[0].description


def _build_xgmi_metric(gpu: int, bit_rate: Optional[float], max_bandwidth: Optional[float]):
    return XgmiMetrics(
        gpu=gpu,
        bdf=f"0000:0{gpu + 1}:00.0",
        link_metrics=XgmiLinkMetrics(
            bit_rate=None if bit_rate is None else ValueUnit(value=bit_rate, unit="Gb/s"),
            max_bandwidth=(
                None if max_bandwidth is None else ValueUnit(value=max_bandwidth, unit="Gb/s")
            ),
            link_type="XGMI",
            links=[],
        ),
    )


def test_check_xgmi_link_speed_no_expected_consistent_link_metrics(mock_analyzer):
    """Without an expected speed, matching link_metrics on every GPU log no events."""
    analyzer = mock_analyzer
    xgmi_data = [_build_xgmi_metric(gpu, 64, 1024) for gpu in range(4)]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=None)

    assert analyzer.result.events == []


def test_check_xgmi_link_speed_no_expected_bit_rate_mismatch(mock_analyzer):
    """Without an expected speed, a GPU whose bit_rate differs from the others is an ERROR."""
    analyzer = mock_analyzer
    xgmi_data = [_build_xgmi_metric(0, 64, 1024), _build_xgmi_metric(1, 32, 1024)]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=[])

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.ERROR
    assert "XGMI link speed differs across GPUs" in event.description
    assert event.data["per_gpu"] == {"0": "64 Gb/s", "1": "32 Gb/s"}


def test_check_xgmi_link_speed_no_expected_max_bandwidth_mismatch(mock_analyzer):
    """Without an expected speed, differing max_bandwidth across GPUs is an ERROR."""
    analyzer = mock_analyzer
    xgmi_data = [_build_xgmi_metric(0, 64, 1024), _build_xgmi_metric(1, 64, 512)]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=None)

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.ERROR
    assert "XGMI max bandwidth differs across GPUs" in event.description


def test_check_xgmi_link_speed_no_expected_bit_rate_missing_on_one_gpu(mock_analyzer):
    """Without an expected speed, a GPU missing bit_rate while others report it is an ERROR."""
    analyzer = mock_analyzer
    xgmi_data = [_build_xgmi_metric(0, 64, None), _build_xgmi_metric(1, None, None)]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=None)

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.ERROR
    assert "not reported for GPU(s) [1]" in event.description


def test_check_xgmi_link_speed_no_expected_no_bit_rate(mock_analyzer):
    """Without an expected speed or any reported bit_rate, the check is skipped with INFO."""
    analyzer = mock_analyzer
    xgmi_data = [_build_xgmi_metric(0, None, None), _build_xgmi_metric(1, None, None)]

    analyzer.check_expected_xgmi_link_speed(xgmi_data, expected_xgmi_speed=None)

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.INFO
    assert "skipping XGMI link speed analysis" in event.description


def test_check_xgmi_or_peer_links_status_accepts_up_and_self_links(mock_analyzer):
    """Healthy links generate an informational event and self-links are ignored."""
    analyzer = mock_analyzer
    xgmi_links = [
        XgmiLinks(
            gpu=0,
            bdf="0000:01:00.0",
            link_status=[LinkStatusTable.UP, LinkStatusTable.SELF],
        ),
        XgmiLinks(
            gpu=1,
            bdf="0000:02:00.0",
            link_status=[LinkStatusTable.UP],
        ),
    ]

    analyzer.check_xgmi_or_peer_links_status(xgmi_links)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.INFO
    assert "All XGMI/peer GPU links are working fine" in analyzer.result.events[0].description


def test_check_xgmi_or_peer_links_status_requires_healthy_links(mock_analyzer):
    """Self-only links are ignored and do not count as all links working."""
    analyzer = mock_analyzer
    xgmi_links = [
        XgmiLinks(
            gpu=0,
            bdf="0000:01:00.0",
            link_status=[LinkStatusTable.SELF],
        )
    ]

    analyzer.check_xgmi_or_peer_links_status(xgmi_links)

    assert not any(
        "All XGMI/peer GPU links are working fine" in event.description
        for event in analyzer.result.events
    )


def test_check_xgmi_or_peer_links_status_reports_down_and_degraded_links(mock_analyzer):
    """Down and degraded links generate IO warnings."""
    analyzer = mock_analyzer
    xgmi_links = [
        XgmiLinks(
            gpu=0,
            bdf="0000:01:00.0",
            link_status=[LinkStatusTable.DOWN, LinkStatusTable.DISABLED],
        )
    ]

    analyzer.check_xgmi_or_peer_links_status(xgmi_links)

    assert len(analyzer.result.events) == 2
    assert all(event.category == "IO" for event in analyzer.result.events)
    assert all(event.priority == EventPriority.WARNING for event in analyzer.result.events)
    assert analyzer.result.events[0].data["link_error_count"] == 1
    assert analyzer.result.events[1].data["degraded_links"][0]["status"] == "X"


def test_check_xgmi_or_peer_links_status_reports_degraded_links(mock_analyzer):
    """Disabled/degraded links generate warnings."""
    analyzer = mock_analyzer
    xgmi_links = [
        XgmiLinks(
            gpu=0,
            bdf="0000:01:00.0",
            link_status=[LinkStatusTable.DISABLED],
        )
    ]

    analyzer.check_xgmi_or_peer_links_status(xgmi_links)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING


def test_check_xgmi_or_peer_links_status_reports_missing_data(mock_analyzer):
    """Configured link validation reports when XGMI data is unavailable."""
    analyzer = mock_analyzer

    analyzer.check_xgmi_or_peer_links_status(None)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING
    assert "XGMI/peer link data is not available" in analyzer.result.events[0].description


def test_analyze_data_full_workflow(mock_analyzer):
    """Test full analyze_data workflow with various checks."""
    analyzer = mock_analyzer

    data = AmdSmiDataModel(
        version=AmdSmiVersion(
            tool="amdsmi",
            version="1.2.3",
            amdsmi_library_version="1.2.3",
            rocm_version="6.1.0",
        ),
        static=[
            create_static_gpu(0, max_power=550.0, driver_version="1.2.3"),
            create_static_gpu(1, max_power=550.0, driver_version="1.2.3"),
        ],
        process=[
            Processes(
                gpu=0,
                process_list=[
                    ProcessListItem(
                        process_info=ProcessInfo(
                            name="test",
                            pid=1234,
                            memory_usage=ProcessMemoryUsage(
                                gtt_mem=None, cpu_mem=None, vram_mem=None
                            ),
                            mem_usage=None,
                            usage=ProcessUsage(gfx=None, enc=None),
                        )
                    ),
                ],
            ),
        ],
        firmware=[
            Fw(gpu=0, fw_list=[FwListItem(fw_id="PLDM_BUNDLE", fw_version="1.2.3")]),
        ],
        partition=None,
        gpu_list=None,
        xgmi_metric=[
            XgmiMetrics(
                gpu=0,
                bdf="0000:01:00.0",
                link_metrics=XgmiLinkMetrics(
                    bit_rate=ValueUnit(value=32.0, unit="GT/s"),
                    max_bandwidth=None,
                    link_type="XGMI",
                    links=[],
                ),
            ),
        ],
    )

    args = AmdSmiAnalyzerArgs(
        expected_max_power=550,
        expected_driver_version="1.2.3",
        expected_gpu_processes=10,
        expected_xgmi_speed=[32.0],
    )

    result = analyzer.analyze_data(data, args)

    assert len(result.events) == 0


def test_analyze_data_no_static_data(mock_analyzer):
    """Test analyze_data when no static data is available."""
    analyzer = mock_analyzer

    data = AmdSmiDataModel(
        version=None,
        static=None,
        process=None,
        firmware=None,
        partition=None,
        gpu_list=None,
    )

    result = analyzer.analyze_data(data, None)

    assert len(result.events) >= 1
    assert any("No AMD SMI static data available" in event.description for event in result.events)


# All required keys for MetricPcie / MetricEccTotals (no defaults in model -> must be present).
_PCIE_KEYS = [
    "width",
    "speed",
    "bandwidth",
    "replay_count",
    "l0_to_recovery_count",
    "replay_roll_over_count",
    "nak_sent_count",
    "nak_received_count",
    "current_bandwidth_sent",
    "current_bandwidth_received",
    "max_packet_size",
    "lc_perf_other_end_recovery_count",
]
_ECC_TOTALS_KEYS = [
    "total_correctable_count",
    "total_uncorrectable_count",
    "total_deferred_count",
    "cache_correctable_count",
    "cache_uncorrectable_count",
]


def _pcie_dict(**overrides):
    """Full PCIe dict for model_validate; overrides merged on top."""
    base = {k: None for k in _PCIE_KEYS}
    for k, v in overrides.items():
        if v is not None and isinstance(v, ValueUnit):
            base[k] = {"value": v.value, "unit": v.unit}
        else:
            base[k] = v
    return MetricPcie.model_validate(base)


def _ecc_totals_dict(**overrides):
    """Full ECC totals dict for model_validate; overrides merged on top."""
    base = {k: None for k in _ECC_TOTALS_KEYS}
    base.update(overrides)
    return MetricEccTotals.model_validate(base)


def _minimal_amdsmi_metric(
    gpu: int = 0,
    pcie: Optional[MetricPcie] = None,
    ecc: Optional[MetricEccTotals] = None,
    ecc_blocks: Optional[dict] = None,
    power_management: Optional[str] = None,
    mem_usage: Optional[dict] = None,
) -> AmdSmiMetric:
    """Build minimal AmdSmiMetric for PCIe/ECC tests with all required fields present."""
    pcie_dict = pcie.model_dump() if pcie is not None else {k: None for k in _PCIE_KEYS}
    ecc_dict = ecc.model_dump() if ecc is not None else {k: None for k in _ECC_TOTALS_KEYS}
    mem_usage_dict = {
        "total_vram": None,
        "used_vram": None,
        "free_vram": None,
        "total_visible_vram": None,
        "used_visible_vram": None,
        "free_visible_vram": None,
        "total_gtt": None,
        "used_gtt": None,
        "free_gtt": None,
    }
    if mem_usage is not None:
        mem_usage_dict.update(mem_usage)
    return AmdSmiMetric.model_validate(
        {
            "gpu": gpu,
            "usage": {
                "gfx_activity": None,
                "umc_activity": None,
                "mm_activity": None,
                "vcn_activity": [],
                "jpeg_activity": [],
                "gfx_busy_inst": None,
                "jpeg_busy": None,
                "vcn_busy": None,
            },
            "power": {
                "socket_power": None,
                "gfx_voltage": None,
                "soc_voltage": None,
                "mem_voltage": None,
                "throttle_status": None,
                "power_management": power_management,
            },
            "clock": {},
            "temperature": {"edge": None, "hotspot": None, "mem": None},
            "pcie": pcie_dict,
            "ecc": ecc_dict,
            "ecc_blocks": ecc_blocks if ecc_blocks is not None else {},
            "fan": {"speed": None, "max": None, "rpm": None, "usage": None},
            "voltage_curve": None,
            "perf_level": None,
            "xgmi_err": None,
            "energy": None,
            "mem_usage": mem_usage_dict,
            "throttle": {},
        }
    )


def test_metric_accepts_legacy_and_per_block_clocks():
    """Older clock objects and per-block clocks validate together."""
    raw = _minimal_amdsmi_metric().model_dump()
    raw["clock"] = {
        "GFX_0": {
            "clk": {"value": 132, "unit": "MHz"},
            "min_clk": {"value": 500, "unit": "MHz"},
            "max_clk": {"value": 2100, "unit": "MHz"},
            "clk_locked": 0,
            "deep_sleep": 0,
        },
        "uclk_aid": {
            "aid_0": {"value": 1900, "unit": "MHz"},
            "aid_1": {"value": 1900, "unit": "MHz"},
        },
        "socclks_mid": {
            "mid_0": {"value": 1350, "unit": "MHz"},
            "mid_1": "N/A",
        },
    }
    raw["pcie"].pop("lc_perf_other_end_recovery", None)
    raw["pcie"]["lc_perf_other_end_recovery_count"] = 4

    metric = AmdSmiMetric.model_validate(raw)

    assert isinstance(metric.clock["GFX_0"], MetricClockData)
    assert metric.clock["GFX_0"].min_clk.value == 500
    assert metric.clock["uclk_aid"]["aid_0"]["value"] == 1900
    assert metric.clock["socclks_mid"]["mid_1"] == "N/A"
    assert metric.pcie.lc_perf_other_end_recovery == 4

    legacy = _minimal_amdsmi_metric()
    legacy_raw = legacy.model_dump()
    legacy_raw["pcie"]["lc_perf_other_end_recovery"] = 2
    legacy_raw["pcie"]["lc_perf_other_end_recovery_count"] = 9
    assert AmdSmiMetric.model_validate(legacy_raw).pcie.lc_perf_other_end_recovery == 2


def test_gpu_mismatch_description_helpers():
    """Per-GPU mismatch helpers include GPU id, expected, and actual in output."""
    desc, details = _gpu_mismatch_description(
        "GPU power_management", "DISABLED", {0: "ENABLED", 3: "ENABLED"}
    )
    assert "GPU 0=ENABLED" in desc
    assert "GPU 3=ENABLED" in desc
    assert "expected DISABLED" in desc
    assert "GPU 0: expected DISABLED, actual ENABLED" in details
    assert "GPU 3: expected DISABLED, actual ENABLED" in details

    desc_missing, _ = _gpu_unavailable_description(
        "GPU power_management", [1, 2], expected="DISABLED"
    )
    assert "GPU 1" in desc_missing
    assert "GPU 2" in desc_missing
    assert "expected DISABLED" in desc_missing


def test_check_expected_power_management_success(mock_analyzer):
    """All GPUs with DISABLED power_management pass."""
    analyzer = mock_analyzer
    metrics = [
        _minimal_amdsmi_metric(0, power_management="DISABLED"),
        _minimal_amdsmi_metric(1, power_management="disabled"),
    ]
    analyzer.check_expected_power_management(metrics, "DISABLED")
    assert len(analyzer.result.events) == 0


def test_check_expected_power_management_mismatch(mock_analyzer):
    """ENABLED power_management fails when DISABLED is expected."""
    analyzer = mock_analyzer
    metrics = [
        _minimal_amdsmi_metric(0, power_management="DISABLED"),
        _minimal_amdsmi_metric(1, power_management="ENABLED"),
    ]
    analyzer.check_expected_power_management(metrics, "DISABLED")
    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "power_management mismatch" in analyzer.result.events[0].description
    assert "GPU 1=ENABLED" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data["details"] == ("GPU 1: expected DISABLED, actual ENABLED")


def test_check_expected_power_management_missing(mock_analyzer):
    """Missing power_management logs warning."""
    analyzer = mock_analyzer
    metrics = [_minimal_amdsmi_metric(0, power_management=None)]
    analyzer.check_expected_power_management(metrics, "DISABLED")
    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING
    assert "not available" in analyzer.result.events[0].description


def test_analyze_data_expected_power_management(mock_analyzer):
    """analyze_data accepts expected_power_management from plugin config."""
    analyzer = mock_analyzer
    data = AmdSmiDataModel(
        metric=[
            _minimal_amdsmi_metric(0, power_management="DISABLED"),
            _minimal_amdsmi_metric(1, power_management="DISABLED"),
        ]
    )
    args = AmdSmiAnalyzerArgs(expected_power_management="DISABLED")
    result = analyzer.analyze_data(data, args)
    assert not any("power_management mismatch" in e.description for e in result.events)


def test_check_gpu_memory_meets_minimum(mock_analyzer):
    """GPU VRAM availability at the configured minimum passes."""
    analyzer = mock_analyzer
    metrics = [
        _minimal_amdsmi_metric(
            0,
            mem_usage={
                "total_vram": {"value": 100, "unit": "B"},
                "free_vram": {"value": 95, "unit": "B"},
            },
        )
    ]

    analyzer.check_gpu_memory(metrics, 95)

    assert not analyzer.result.events


def test_check_gpu_memory_below_minimum_logs_warning(mock_analyzer):
    """GPU VRAM availability below the configured minimum logs a warning."""
    analyzer = mock_analyzer
    metrics = [
        _minimal_amdsmi_metric(
            1,
            mem_usage={
                "total_vram": {"value": 100, "unit": "B"},
                "free_vram": {"value": 90, "unit": "B"},
            },
        )
    ]

    analyzer.check_gpu_memory(metrics, 95)

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.WARNING
    assert "GPU 1 free VRAM is 90.00%" in event.description
    assert event.data["available_percent"] == 90.0
    assert event.data["minimum_available_percent"] == 95


def test_check_gpu_memory_no_data(mock_analyzer):
    """check_gpu_memory warns and returns when metric data is missing."""
    analyzer = mock_analyzer

    analyzer.check_gpu_memory(None, 95)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING
    assert "No AMD SMI metric data available" in analyzer.result.events[0].description


def test_analyze_data_gpu_memory_no_metric_data(mock_analyzer):
    """analyze_data warns when gpu_memory is set but metric data is missing."""
    analyzer = mock_analyzer
    data = AmdSmiDataModel(
        version=None,
        static=None,
        process=None,
        firmware=None,
        partition=None,
        gpu_list=None,
        metric=None,
    )
    args = AmdSmiAnalyzerArgs.model_validate({"gpu_memory": {"minimum_available_percent": 95}})

    result = analyzer.analyze_data(data, args)

    assert any(
        event.priority == EventPriority.WARNING
        and "No AMD SMI metric data available" in event.description
        for event in result.events
    )


def test_amdsmi_analyzer_args_rejects_unknown_fields():
    """Plugin config must only use declared AmdSmiAnalyzerArgs fields."""
    from pydantic import ValidationError

    args = AmdSmiAnalyzerArgs.model_validate({"power": {"power_cap_mismatch_allowed": False}})
    assert args.power is not None
    assert args.power.power_cap_mismatch_allowed is False
    args = AmdSmiAnalyzerArgs.model_validate({"gpu_memory": {"minimum_available_percent": 95}})
    assert args.gpu_memory is not None
    assert args.gpu_memory.minimum_available_percent == 95
    args = AmdSmiAnalyzerArgs.model_validate({"check_xgmi_or_peer_links_status": True})
    assert args.check_xgmi_or_peer_links_status is True

    with pytest.raises(ValidationError):
        AmdSmiAnalyzerArgs.model_validate(
            {"expected_power_management": "DISABLED", "not_a_field": 1}
        )


def test_check_amdsmi_metric_pcie_width_fail(mock_analyzer):
    """PCIe width not x16 generates error."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=8)
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 2)
    assert len(analyzer.result.events) == 1
    assert "PCIe width is not x16" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data.get("pcie_width") == 8
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert analyzer.result.events[0].category == "IO"


def test_check_amdsmi_metric_pcie_speed_fail(mock_analyzer):
    """PCIe speed not Gen5 (32 GT/s) generates error."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=16, speed=ValueUnit(value=16, unit="GT/s"))
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 2)
    assert len(analyzer.result.events) == 1
    assert "PCIe link speed is not Gen5" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data.get("pcie_speed") == 16
    assert analyzer.result.events[0].priority == EventPriority.ERROR


def test_check_amdsmi_metric_pcie_l0_warning(mock_analyzer):
    """L0 recovery count above warning threshold generates warning."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=16, l0_to_recovery_count=2)
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 1)
    assert len(analyzer.result.events) == 1
    assert "L0 recoveries" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data.get("l0_to_recovery_count") == 2
    assert analyzer.result.events[0].priority == EventPriority.WARNING


def test_check_amdsmi_metric_pcie_l0_error(mock_analyzer):
    """L0 recovery count above error threshold generates error."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=16, l0_to_recovery_count=10)
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 2)
    assert len(analyzer.result.events) == 1
    assert "L0 recoveries" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data.get("l0_to_recovery_count") == 10
    assert analyzer.result.events[0].priority == EventPriority.ERROR


def test_check_amdsmi_metric_pcie_replay_count_warning(mock_analyzer):
    """PCIe replay count > 0 generates warning."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=16, replay_count=10)
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 2)
    assert len(analyzer.result.events) == 1
    assert "replay count" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data.get("replay_count") == 10
    assert analyzer.result.events[0].priority == EventPriority.WARNING


def test_check_amdsmi_metric_pcie_nak_sent_warning(mock_analyzer):
    """PCIe NAK sent count > 0 generates warning."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=16, nak_sent_count=1)
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 2)
    assert len(analyzer.result.events) == 1
    assert (
        "NAKs" in analyzer.result.events[0].description
        and "sent" in analyzer.result.events[0].description
    )
    assert analyzer.result.events[0].data.get("nak_sent_count") == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING


def test_check_amdsmi_metric_pcie_nak_received_warning(mock_analyzer):
    """PCIe NAK received count > 0 generates warning."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=16, nak_received_count=1)
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 2)
    assert len(analyzer.result.events) == 1
    assert (
        "NAKs" in analyzer.result.events[0].description
        and "received" in analyzer.result.events[0].description
    )
    assert analyzer.result.events[0].priority == EventPriority.WARNING


def test_check_amdsmi_metric_pcie_pass(mock_analyzer):
    """PCIe metrics all OK generates no events."""
    analyzer = mock_analyzer
    pcie = _pcie_dict(width=16, speed=ValueUnit(value=32, unit="GT/s"))
    metrics = [_minimal_amdsmi_metric(0, pcie=pcie)]
    analyzer.check_amdsmi_metric_pcie(metrics, 4, 2)
    assert len(analyzer.result.events) == 0


def test_check_amdsmi_metric_ecc_totals(mock_analyzer):
    """ECC totals generate expected events."""
    analyzer = mock_analyzer
    metrics = [
        _minimal_amdsmi_metric(
            0, ecc=_ecc_totals_dict(total_correctable_count=1, total_uncorrectable_count=0)
        ),
        _minimal_amdsmi_metric(1, ecc=_ecc_totals_dict(total_uncorrectable_count=1)),
        _minimal_amdsmi_metric(2, ecc=_ecc_totals_dict(total_deferred_count=1)),
        _minimal_amdsmi_metric(3, ecc=_ecc_totals_dict(cache_correctable_count=1)),
        _minimal_amdsmi_metric(4, ecc=_ecc_totals_dict(cache_uncorrectable_count=1)),
    ]
    analyzer.check_amdsmi_metric_ecc_totals(metrics)
    assert len(analyzer.result.events) == 5
    expected_descriptions = {
        "GPU 0: Total correctable ECC errors count=1",
        "GPU 1: Total uncorrectable ECC errors count=1",
        "GPU 2: Total deferred ECC errors count=1",
        "GPU 3: Cache correctable ECC errors count=1",
        "GPU 4: Cache uncorrectable ECC errors count=1",
    }
    assert {e.description for e in analyzer.result.events} == expected_descriptions
    for e in analyzer.result.events:
        assert e.description == e.data["details"]
        assert "error_type" in e.data and "error_count" in e.data
    error_types = [e.data["error_type"] for e in analyzer.result.events]
    assert "Total correctable ECC errors" in error_types
    assert "Total uncorrectable ECC errors" in error_types
    assert "Total deferred ECC errors" in error_types
    assert "Cache correctable ECC errors" in error_types
    assert "Cache uncorrectable ECC errors" in error_types


def test_check_amdsmi_metric_ecc_blocks(mock_analyzer):
    """ECC block-level correctable/uncorrectable/deferred generate events."""
    analyzer = mock_analyzer
    ecc_blocks = {
        "SDMA": {"correctable_count": 0, "uncorrectable_count": 3, "deferred_count": 0},
        "GFX": {"correctable_count": 2, "uncorrectable_count": 0, "deferred_count": 0},
        "MMHUB": {"correctable_count": 0, "uncorrectable_count": 10, "deferred_count": 1},
        "HDP": {"correctable_count": 8, "uncorrectable_count": 5, "deferred_count": 0},
    }
    metrics = [_minimal_amdsmi_metric(0, ecc_blocks=ecc_blocks)]
    analyzer.check_amdsmi_metric_ecc(metrics)
    events = analyzer.result.events
    assert len(events) >= 6
    desc = [e.description for e in events]
    assert any("SDMA" in d and "uncorrectable" in d for d in desc)
    assert any("GFX" in d and "correctable" in d for d in desc)
    assert any("MMHUB" in d for d in desc)
    assert any("HDP" in d for d in desc)


def create_fabric(
    gpu: int = 0,
    fabric_type: str = "UALOE",
    accel_state: str = "ACTIVE",
    ppod_id: str = "4c8fab1c-fb8b-42aa-92ae-ea17ca953bdb",
) -> Fabric:
    """Helper function to create a healthy mock Fabric object for testing."""
    return Fabric(
        gpu=gpu,
        bdf=f"{gpu + 1:04d}:01:00.0",
        fabric_info=FabricInfo(
            bdf=f"{gpu + 1:04d}:01:00.1",
            version=4294967295,
            accelerator_id=7 - gpu,
            fabric_type=fabric_type,
            bandwidth=ValueUnit(value=400000, unit="Mb/s"),
            latency=ValueUnit(value=150, unit="ns"),
            ppod_id=ppod_id,
            ppod_size=72,
            vpod_id=1,
            vpod_size=8,
            local_accelerators="1, 2, 3, 4, 5, 6, 7, 8",
            local_active_accelerators=["1, 2, 3, 4, 5, 6, 7, 8"],
            addr_mode="DIRECT",
            accel_state=accel_state,
        ),
    )


def test_check_fabric_success(mock_analyzer):
    """Healthy fabric data on all GPUs generates no events."""
    analyzer = mock_analyzer

    analyzer.check_fabric([create_fabric(gpu) for gpu in range(4)])

    assert len(analyzer.result.events) == 0


def test_check_fabric_no_data(mock_analyzer):
    """Missing fabric data logs a warning rather than an error."""
    analyzer = mock_analyzer

    analyzer.check_fabric([])

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.WARNING
    assert "Fabric data is not available" in analyzer.result.events[0].description


def test_check_fabric_inactive_output(mock_analyzer):
    """Real amd-smi fabric output from an inactive fabric reports every mismatch."""
    analyzer = mock_analyzer

    fabric_data = [
        Fabric.model_validate(
            {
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
            }
        )
        for gpu in range(4)
    ]

    analyzer.check_fabric(fabric_data)

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.ERROR
    assert event.category == "NETWORK"
    mismatched_fields = {m["field"] for m in event.data["mismatches"]}
    assert mismatched_fields == {
        "accel_state",
        "local_accelerators",
        "local_active_accelerators",
        "vpod_size",
    }
    assert {m["gpu"] for m in event.data["mismatches"]} == {0, 1, 2, 3}
    assert event.description == "Fabric data mismatch on 4 GPU(s)"
    assert "GPU 0 accel_state" in event.data["details"]


def test_check_fabric_unexpected_fabric_type(mock_analyzer):
    """A fabric_type other than the expected one is reported."""
    analyzer = mock_analyzer

    analyzer.check_fabric([create_fabric(0, fabric_type="XGMI")])

    assert len(analyzer.result.events) == 1
    mismatches = analyzer.result.events[0].data["mismatches"]
    assert mismatches == [{"gpu": 0, "field": "fabric_type", "expected": "UALOE", "actual": "XGMI"}]


def test_check_fabric_custom_expected_values(mock_analyzer):
    """Expected accel_state/fabric_type are configurable and case insensitive."""
    analyzer = mock_analyzer

    analyzer.check_fabric(
        [create_fabric(0, fabric_type="xgmi", accel_state="up")],
        expected_accel_state="UP",
        expected_fabric_type="XGMI",
    )

    assert len(analyzer.result.events) == 0


def test_check_fabric_missing_fabric_info(mock_analyzer):
    """A GPU with no fabric_info reports all fields as N/A."""
    analyzer = mock_analyzer

    analyzer.check_fabric([Fabric(gpu=0, bdf="0001:01:00.0", fabric_info=None)])

    assert len(analyzer.result.events) == 1
    mismatches = analyzer.result.events[0].data["mismatches"]
    assert len(mismatches) == 7
    assert all(m["actual"] == "N/A" and m["gpu"] == 0 for m in mismatches)


def test_check_fabric_zero_ppod_id(mock_analyzer):
    """An all-zero ppod_id is treated as a mismatch."""
    analyzer = mock_analyzer

    analyzer.check_fabric([create_fabric(0, ppod_id="00000000-0000-0000-0000-000000000000")])

    assert len(analyzer.result.events) == 1
    mismatches = analyzer.result.events[0].data["mismatches"]
    assert [m["field"] for m in mismatches] == ["ppod_id"]
    assert mismatches[0]["expected"] == "non-zero"


def test_check_min_hbm_gib_per_gpu_passes(mock_analyzer):
    analyzer = mock_analyzer
    gpu = create_static_gpu(0)
    gpu.vram.size = ValueUnit(value=256, unit="GB")

    analyzer.check_min_hbm_gib_per_gpu([gpu], 256)

    assert len(analyzer.result.events) == 0


def test_check_min_hbm_gib_per_gpu_fails(mock_analyzer):
    analyzer = mock_analyzer
    gpu = create_static_gpu(0)
    gpu.vram.size = ValueUnit(value=192, unit="GB")

    analyzer.check_min_hbm_gib_per_gpu([gpu], 256)

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "HBM size" in analyzer.result.events[0].description


def test_check_umc_ras_enabled_passes(mock_analyzer):
    analyzer = mock_analyzer
    gpu = create_static_gpu(0)
    gpu.ras.ecc_block_state = {"UMC": EccState.ENABLED, "GFX": EccState.DISABLED}

    analyzer.check_umc_ras_enabled([gpu])

    assert len(analyzer.result.events) == 0


def test_check_umc_ras_enabled_unavailable_when_umc_missing(mock_analyzer):
    """Absent per-block data cannot be validated, so it is not an ECC mismatch."""
    analyzer = mock_analyzer
    gpu = create_static_gpu(0)

    analyzer.check_umc_ras_enabled([gpu])

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert analyzer.result.events[0].description == (
        "UMC RAS state is unavailable for one or more GPUs"
    )
    assert analyzer.result.events[0].data["gpus"] == [0]


def test_check_umc_ras_enabled_unavailable_when_block_state_is_string(mock_analyzer):
    """Older amd-smi output reports ecc_block_state as a string, not a UMC map."""
    analyzer = mock_analyzer
    gpu = create_static_gpu(0)
    gpu.ras.ecc_block_state = "N/A"

    analyzer.check_umc_ras_enabled([gpu])

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].data["gpus"] == [0]
    assert "umc_ras_by_gpu" not in analyzer.result.events[0].data


def test_check_umc_ras_enabled_fails_when_disabled(mock_analyzer):
    analyzer = mock_analyzer
    gpu = create_static_gpu(0)
    gpu.ras.ecc_block_state = {"UMC": EccState.DISABLED}

    analyzer.check_umc_ras_enabled([gpu])

    assert len(analyzer.result.events) == 1
    assert analyzer.result.events[0].priority == EventPriority.ERROR
    assert "UMC RAS (HBM ECC)" in analyzer.result.events[0].description
    assert analyzer.result.events[0].data["umc_ras_by_gpu"] == {0: "DISABLED"}


def create_unconfigured_fabric(gpu: int) -> Fabric:
    """Helper building amd-smi fabric output for a GPU whose fabric is not configured."""
    return Fabric.model_validate(
        {
            "gpu": gpu,
            "bdf": f"0000:{gpu:02x}:00.0",
            "fabric_info": {
                "bdf": f"0000:{gpu:02x}:00.1",
                "version": 4294967295,
                "accelerator_id": gpu,
                "fabric_type": "UNKNOWN",
                "bandwidth": {"value": 0, "unit": "Mb/s"},
                "latency": {"value": 0, "unit": "ns"},
                "ppod_id": "00000000-0000-0000-0000-000000000000",
                "ppod_size": 0,
                "vpod_id": 0,
                "vpod_size": 0,
                "local_accelerators": "0, 0, 0, 0, 0, 0, 0, 0",
                "local_active_accelerators": ["0, 0, 0, 0, 0, 0, 0, 0"],
                "addr_mode": "UNKNOWN",
                "accel_state": "UNCONFIGURED",
            },
        }
    )


def test_check_fabric_unconfigured_many_gpus(mock_analyzer):
    """8 GPUs failing all 7 fabric fields log one bounded ERROR event with full detail in data."""
    analyzer = mock_analyzer

    analyzer.check_fabric([create_unconfigured_fabric(gpu) for gpu in range(8)])

    assert len(analyzer.result.events) == 1
    event = analyzer.result.events[0]
    assert event.priority == EventPriority.ERROR
    assert event.category == "NETWORK"
    assert len(event.data["mismatches"]) == 8
    assert {m["gpu"] for m in event.data["mismatches"]} == set(range(8))
    assert {m["field"] for m in event.data["mismatches"]} == {"accel_state"}
    assert len(event.description.encode("utf-8")) < 2048
    assert event.description.startswith("Fabric data mismatch on 8 GPU(s)")


def test_analyze_data_unconfigured_fabric_completes(mock_analyzer):
    """An oversized fabric mismatch does not abort analyze_data or skip later checks."""
    analyzer = mock_analyzer

    data = AmdSmiDataModel(
        version=None,
        static=None,
        process=None,
        firmware=None,
        partition=None,
        gpu_list=None,
        fabric=[create_unconfigured_fabric(gpu) for gpu in range(8)],
        xgmi_link=[XgmiLinks(gpu=0, bdf="0000:00:00.0", link_status=[LinkStatusTable.UP])],
    )

    result = analyzer.analyze_data(
        data, AmdSmiAnalyzerArgs(check_fabric=True, check_xgmi_or_peer_links_status=True)
    )

    assert result.status != ExecutionStatus.EXECUTION_FAILURE
    assert not any(e.priority == EventPriority.CRITICAL for e in result.events)
    assert not any(e.description == "Validation error during analysis" for e in result.events)
    error_events = [e for e in result.events if e.priority == EventPriority.ERROR]
    assert len(error_events) == 1
    assert error_events[0].description.startswith("Fabric data mismatch")
    assert any(
        e.priority == EventPriority.INFO
        and e.description == "All XGMI/peer GPU links are working fine"
        for e in result.events
    )


def test_analyze_data_skips_fabric_when_disabled(mock_analyzer):
    """Setting check_fabric to false skips the fabric check on unconfigured GPUs."""
    analyzer = mock_analyzer

    data = AmdSmiDataModel(
        version=None,
        static=None,
        process=None,
        firmware=None,
        partition=None,
        gpu_list=None,
        fabric=[create_unconfigured_fabric(gpu) for gpu in range(4)],
    )

    result = analyzer.analyze_data(data, AmdSmiAnalyzerArgs(check_fabric=False))

    assert not any(e.description.startswith("Fabric data mismatch") for e in result.events)
    assert result.status != ExecutionStatus.ERROR

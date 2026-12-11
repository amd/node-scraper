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
"""Unit tests for amd-smi pydantic models (legacy JSON, ROCm 7.2+ / AMD-SMI 26.2+)."""

from typing import Any, Optional

import pytest

from nodescraper.plugins.inband.amdsmi.amdsmidata import (
    AmdSmiDataModel,
    AmdSmiMetric,
    AmdSmiStatic,
    Fabric,
    FabricInfo,
    MetricBaseBoardTemperature,
    MetricClockData,
    MetricClockRails,
    MetricGpuBoardTemperature,
    MetricPcie,
    MetricPower,
    StaticAsic,
    StaticBus,
    StaticCacheInfoItem,
    StaticClockData,
    StaticFrequencyLevels,
    StaticLimit,
    ValueUnit,
    gpu_architecture,
)
from nodescraper.plugins.inband.amdsmi.amdsmidata_guest import GuestStaticBus
from nodescraper.plugins.inband.amdsmi.amdsmidata_host import HostDriverStaticAsic

DUMMY_STATIC_ASIC: dict[str, Any] = {
    "market_name": "AMD Instinct MI350X",
    "vendor_id": "0x1002",
    "vendor_name": "Advanced Micro Devices Inc. [AMD/ATI]",
    "subvendor_id": "0x1002",
    "device_id": "0x75a0",
    "subsystem_id": "0x75a0",
    "rev_id": "0x00",
    "asic_serial": "0xDUMMYASIC00000001",
    "oam_id": 6,
    "num_compute_units": 256,
    "target_graphics_version": "gfx950",
}

DUMMY_STATIC_BUS: dict[str, Any] = {
    "bdf": "0000:05:00.0",
    "max_pcie_width": 16,
    "max_pcie_speed": {"value": 32, "unit": "GT/s"},
    "pcie_interface_version": "Gen 5",
    "slot_type": "OAM",
}

# One ``cache_info`` entry shaped like amd-smi 27.2.0 static JSON (synthetic values).
DUMMY_STATIC_CACHE_ENTRY: dict[str, Any] = {
    "cache": 0,
    "cache_acronym": "L1D",
    "cache_properties": ["DATA_CACHE", "SIMD_CACHE"],
    "cache_size": {"value": 32, "unit": "KB"},
    "cache_level": 1,
    "max_num_cu_shared": 1,
    "num_cache_instance": 256,
    "total_cache_size": {"value": 8192, "unit": "KB"},
}

# Same entry as emitted by older amd-smi builds (no cache_acronym / total_cache_size).
DUMMY_STATIC_CACHE_ENTRY_LEGACY: dict[str, Any] = {
    field_name: field_value
    for field_name, field_value in DUMMY_STATIC_CACHE_ENTRY.items()
    if field_name not in ("cache_acronym", "total_cache_size")
}

DUMMY_STATIC_BOARD: dict[str, str] = {
    "model_number": "DUMMY-MI350X-OAM",
    "product_serial": "DUMMY-SN-000001",
    "fru_id": "DUMMY-FRU",
    "product_name": "AMD Instinct MI350X OAM",
    "manufacturer_name": "AMD",
}

DUMMY_STATIC_DRIVER: dict[str, Optional[str]] = {
    "driver_name": "amdgpu",
    "driver_version": "6.12.12",
    "os_kernel_version": "6.8.0-dummy",
}

DUMMY_STATIC_RAS: dict[str, Any] = {
    "eeprom_version": "N/A",
    "parity_schema": "DISABLED",
    "single_bit_schema": "ENABLED",
    "double_bit_schema": "ENABLED",
    "poison_schema": "ENABLED",
    "ecc_block_state": {},
}

DUMMY_STATIC_VRAM: dict[str, Any] = {
    "type": "HBM3",
    "vendor": "Micron",
    "size": {"value": 192, "unit": "GB"},
    "bit_width": {"value": 4096, "unit": "bit"},
}

DUMMY_LIMIT_LEGACY: dict[str, Any] = {
    "max_power": {"value": 550, "unit": "W"},
    "min_power": {"value": 0, "unit": "W"},
    "socket_power": {"value": 0, "unit": "W"},
}

DUMMY_LIMIT_PPT0: dict[str, Any] = {
    "ppt0": {
        "max_power_limit": {"value": 750, "unit": "W"},
        "min_power_limit": {"value": 0, "unit": "W"},
        "socket_power_limit": {"value": 600, "unit": "W"},
    },
    "ppt1": {
        "max_power_limit": "N/A",
        "min_power_limit": "N/A",
        "socket_power_limit": "N/A",
    },
}

DUMMY_CLOCK_LEGACY_FREQUENCY: dict[str, Any] = {
    "frequency": [500_000_000, 900_000_000, 1_300_000_000],
    "current": 0,
}

DUMMY_CLOCK_FREQUENCY_LEVELS: dict[str, Any] = {
    "GFX_0": {
        "frequency_levels": {
            "Level 0": {"value": 500, "unit": "MHz"},
            "Level 1": "900 MHz",
            "Level 2": "1300 MHz",
        },
        "current level": 0,
    }
}

DUMMY_METRIC_USAGE: dict[str, Any] = {
    "gfx_activity": {"value": 0, "unit": "%"},
    "umc_activity": {"value": 0, "unit": "%"},
    "mm_activity": "N/A",
    "vcn_activity": ["N/A", "N/A", "N/A", "N/A"],
    "jpeg_activity": ["N/A"] * 12,
    "gfx_busy_inst": None,
    "jpeg_busy": None,
    "vcn_busy": None,
}

DUMMY_METRIC_POWER: dict[str, Any] = {
    "socket_power": {"value": 140, "unit": "W"},
    "gfx_voltage": "N/A",
    "soc_voltage": "N/A",
    "mem_voltage": "N/A",
    "ubb_power": {"value": 1200, "unit": "W"},
    "throttle_status": "UNTHROTTLED",
    "power_management": "DISABLED",
}

DUMMY_METRIC_PCIE: dict[str, Any] = {
    "width": 16,
    "speed": {"value": 32, "unit": "GT/s"},
    "bandwidth": {"value": 512, "unit": "Gb/s"},
    "replay_count": 0,
    "l0_to_recovery_count": 0,
    "replay_roll_over_count": 0,
    "nak_sent_count": 0,
    "nak_received_count": 0,
    "current_bandwidth_sent": 0,
    "current_bandwidth_received": 0,
    "max_packet_size": 512,
    "lc_perf_other_end_recovery_count": 1,
}

DUMMY_METRIC_TEMPERATURE: dict[str, Any] = {
    "edge": "N/A",
    "hotspot": {"value": 37, "unit": "C"},
    "mem": {"value": 42, "unit": "C"},
}

DUMMY_METRIC_GPUBOARD: dict[str, Any] = {
    "temperature": {
        "NODE_RETIMER_X": 43,
        "NODE_OAM_X_IBC": 53,
    }
}

DUMMY_METRIC_BASEBOARD: dict[str, Any] = {
    "temperature": {
        "UBB_FRONT": 55,
        "UBB_FPGA": 78,
    }
}

_PCIE_KEYS = list(DUMMY_METRIC_PCIE.keys())


def _deep_update(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Shallow merge with one level of nested dict merge."""
    out = base.copy()
    for key, val in overrides.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            nested = out[key].copy()
            nested.update(val)
            out[key] = nested
        else:
            out[key] = val
    return out


def dummy_static_gpu_dict(
    *,
    gpu: int = 0,
    limit: Optional[dict[str, Any]] = None,
    clock: Optional[dict[str, Any]] = None,
    **overrides: Any,
) -> dict[str, Any]:
    """Build a minimal static GPU dict for ``AmdSmiStatic.model_validate``."""
    base: dict[str, Any] = {
        "gpu": gpu,
        "asic": dict(DUMMY_STATIC_ASIC),
        "bus": dict(DUMMY_STATIC_BUS),
        "driver": dict(DUMMY_STATIC_DRIVER),
        "board": dict(DUMMY_STATIC_BOARD),
        "ras": dict(DUMMY_STATIC_RAS),
        "process_isolation": "",
        "numa": {"node": 0, "affinity": 0},
        "vram": dict(DUMMY_STATIC_VRAM),
        "cache_info": [],
        "limit": limit,
        "clock": clock,
    }
    return _deep_update(base, overrides)


def dummy_metric_dict(
    *,
    gpu: int = 0,
    usage: Any = None,
    power: Optional[dict[str, Any]] = None,
    pcie: Optional[dict[str, Any]] = None,
    **overrides: Any,
) -> dict[str, Any]:
    """Build a minimal metric GPU dict for ``AmdSmiMetric.model_validate``."""
    base: dict[str, Any] = {
        "gpu": gpu,
        "usage": DUMMY_METRIC_USAGE if usage is None else usage,
        "power": dict(DUMMY_METRIC_POWER) if power is None else power,
        "clock": {
            "GFX_0": {
                "clk": {"value": 132, "unit": "MHz"},
                "min_clk": {"value": 500, "unit": "MHz"},
                "max_clk": {"value": 2100, "unit": "MHz"},
            }
        },
        "temperature": dict(DUMMY_METRIC_TEMPERATURE),
        "pcie": dict(DUMMY_METRIC_PCIE) if pcie is None else pcie,
        "ecc": {
            "total_correctable_count": 0,
            "total_uncorrectable_count": 0,
            "total_deferred_count": 0,
            "cache_correctable_count": 0,
            "cache_uncorrectable_count": 0,
        },
        "ecc_blocks": {},
        "fan": {"speed": "N/A", "max": "N/A", "rpm": "N/A", "usage": "N/A"},
        "voltage_curve": None,
        "perf_level": "auto",
        "xgmi_err": "N/A",
        "energy": None,
        "mem_usage": {
            "total_vram": {"value": 192, "unit": "GB"},
            "used_vram": {"value": 0, "unit": "GB"},
            "free_vram": {"value": 192, "unit": "GB"},
            "total_visible_vram": None,
            "used_visible_vram": None,
            "free_visible_vram": None,
            "total_gtt": None,
            "used_gtt": None,
            "free_gtt": None,
        },
        "throttle": {},
        "gpuboard": dict(DUMMY_METRIC_GPUBOARD),
        "baseboard": dict(DUMMY_METRIC_BASEBOARD),
    }
    return _deep_update(base, overrides)


def dummy_amdsmi_data_dict(
    *,
    static: Optional[list[dict[str, Any]]] = None,
    metric: Optional[list[dict[str, Any]]] = None,
    **overrides: Any,
) -> dict[str, Any]:
    """Build top-level ``AmdSmiDataModel`` input with dummy static + metric lists."""
    base: dict[str, Any] = {
        "static": (
            static
            if static is not None
            else [
                dummy_static_gpu_dict(
                    limit=dict(DUMMY_LIMIT_PPT0), clock=dict(DUMMY_CLOCK_FREQUENCY_LEVELS)
                ),
            ]
        ),
        "metric": metric if metric is not None else [dummy_metric_dict(gpu=0)],
    }
    return _deep_update(base, overrides)


def _pcie_dict(**overrides: Any) -> MetricPcie:
    """Full PCIe model from dummy defaults plus overrides."""
    base = dict(DUMMY_METRIC_PCIE)
    base.update(overrides)
    for key, val in list(base.items()):
        if isinstance(val, ValueUnit):
            base[key] = {"value": val.value, "unit": val.unit}
    return MetricPcie.model_validate(base)


@pytest.mark.parametrize(
    "level_input,expected_value,expected_unit",
    [
        ("138 MHz", 138, "MHz"),
        ({"value": 500, "unit": "MHz"}, 500, "MHz"),
        (900, 900, ""),
        (ValueUnit(value=1300, unit="MHz"), 1300, "MHz"),
    ],
)
def test_static_frequency_levels_coerce_to_value_unit(level_input, expected_value, expected_unit):
    """Static frequency levels accept strings, dicts, numbers, and ValueUnit."""
    levels = StaticFrequencyLevels.model_validate(
        {"Level 0": level_input, "Level 1": None, "Level 2": None}
    )
    assert isinstance(levels.Level_0, ValueUnit)
    assert levels.Level_0.value == expected_value
    assert levels.Level_0.unit == expected_unit
    assert levels.Level_1 is None
    assert levels.Level_2 is None


def test_static_frequency_levels_optional_levels():
    """Level 1/2 coerce from amd-smi string and structured JSON forms."""
    levels = StaticFrequencyLevels.model_validate(
        DUMMY_CLOCK_FREQUENCY_LEVELS["GFX_0"]["frequency_levels"]
    )
    assert levels.Level_0.value == 500
    assert levels.Level_1 is not None and levels.Level_1.value == 900
    assert levels.Level_2 is not None and levels.Level_2.value == 1300


def test_static_frequency_levels_accepts_level_three_plus():
    """ROCm 7.2+ / AMD-SMI 26.2+ may expose additional DPM levels (e.g. Level 3)."""
    levels = StaticFrequencyLevels.model_validate(
        {
            "Level 0": "400 MHz",
            "Level 1": "800 MHz",
            "Level 2": "1000 MHz",
            "Level 3": "1143 MHz",
        }
    )
    assert levels.Level_3 is not None
    assert levels.Level_3.value == 1143
    assert levels.Level_3.unit == "MHz"


def test_static_frequency_levels_legacy_amd_smi_three_levels_only():
    """Legacy static JSON: only Level 0–2 (no Level 3+ keys)."""
    levels = StaticFrequencyLevels.model_validate(
        {
            "Level 0": {"value": 500, "unit": "MHz"},
            "Level 1": "900 MHz",
            "Level 2": "1300 MHz",
        }
    )
    assert levels.Level_0.value == 500
    assert levels.Level_2 is not None and levels.Level_2.value == 1300
    assert levels.Level_3 is None
    assert levels.Level_15 is None


def test_static_limit_legacy_max_power():
    """Legacy flat max_power field still resolves."""
    limit = StaticLimit.model_validate(DUMMY_LIMIT_LEGACY)
    resolved = limit.resolved_max_power()
    assert resolved is not None
    assert resolved.value == 550


def test_static_limit_ppt0_max_power():
    """ROCm 7+ ppt0.max_power_limit resolves when flat max_power is absent."""
    limit = StaticLimit.model_validate(DUMMY_LIMIT_PPT0)
    assert limit.max_power is None
    resolved = limit.resolved_max_power()
    assert resolved is not None
    assert resolved.value == 750


def test_ref_max_power_w_prefers_ppt0_when_legacy_missing():
    """Reference snapshot uses ppt0 on newer static JSON."""
    data = AmdSmiDataModel.model_validate(
        dummy_amdsmi_data_dict(
            static=[dummy_static_gpu_dict(limit=dict(DUMMY_LIMIT_PPT0))],
        )
    )
    assert data.ref_max_power_w == 750


def test_ref_max_power_w_legacy_limit():
    """Reference snapshot uses legacy max_power when present."""
    data = AmdSmiDataModel.model_validate(
        dummy_amdsmi_data_dict(
            static=[dummy_static_gpu_dict(limit=dict(DUMMY_LIMIT_LEGACY))],
        )
    )
    assert data.ref_max_power_w == 550


def test_static_clock_frequency_levels_json():
    """Static clock accepts ROCm 7+ frequency_levels object."""
    clock = StaticClockData.model_validate(
        {
            "frequency_levels": DUMMY_CLOCK_FREQUENCY_LEVELS["GFX_0"]["frequency_levels"],
            "current level": 0,
        }
    )
    assert clock.frequency_levels.Level_0.value == 500
    assert clock.frequency_levels.Level_1 is not None
    assert clock.frequency_levels.Level_1.value == 900


def test_static_bus_pcie_levels_na():
    """Bare-metal amd-smi 27.2.0 emits bus.pcie_levels as 'N/A'; it maps to None."""
    static = AmdSmiStatic.model_validate(
        dummy_static_gpu_dict(bus={**DUMMY_STATIC_BUS, "pcie_levels": "N/A"})
    )
    assert static.bus.bdf == DUMMY_STATIC_BUS["bdf"]
    assert static.bus.pcie_levels is None


def test_static_bus_pcie_levels_block_kept():
    """A structured per-link pcie_levels block is accepted and preserved as-is."""
    block = {"Level 0": "2.5 GT/s", "Level 1": "32 GT/s"}
    static = AmdSmiStatic.model_validate(
        dummy_static_gpu_dict(bus={**DUMMY_STATIC_BUS, "pcie_levels": block})
    )
    assert static.bus.pcie_levels == block


def test_static_bus_without_pcie_levels():
    """Older static JSON without bus.pcie_levels still validates (field defaults to None)."""
    assert "pcie_levels" not in DUMMY_STATIC_BUS
    static = AmdSmiStatic.model_validate(dummy_static_gpu_dict())
    assert static.bus.bdf == DUMMY_STATIC_BUS["bdf"]
    assert static.bus.pcie_levels is None


def test_static_cache_info_acronym_and_total_size():
    """amd-smi 27.2.0 cache_info entries with cache_acronym/total_cache_size validate."""
    static = AmdSmiStatic.model_validate(
        dummy_static_gpu_dict(cache_info=[dict(DUMMY_STATIC_CACHE_ENTRY)])
    )
    assert len(static.cache_info) == 1
    item = static.cache_info[0]
    assert item.cache_acronym == "L1D"
    assert item.total_cache_size == ValueUnit(value=8192, unit="KB")
    assert item.cache_size == ValueUnit(value=32, unit="KB")
    assert item.num_cache_instance.value == 256


def test_static_cache_info_legacy_entry():
    """A cache_info entry without the new keys still validates; new fields are None."""
    static = AmdSmiStatic.model_validate(
        dummy_static_gpu_dict(cache_info=[dict(DUMMY_STATIC_CACHE_ENTRY_LEGACY)])
    )
    item = static.cache_info[0]
    assert item.cache_acronym is None
    assert item.total_cache_size is None
    assert item.cache_size == ValueUnit(value=32, unit="KB")


def test_static_cache_info_total_size_na():
    """'N/A' for cache_acronym and total_cache_size normalizes to None."""
    item = StaticCacheInfoItem.model_validate(
        {**DUMMY_STATIC_CACHE_ENTRY, "cache_acronym": "N/A", "total_cache_size": "N/A"}
    )
    assert item.cache_acronym is None
    assert item.total_cache_size is None


def test_static_cache_info_keeps_unknown_keys():
    """Keys a newer amd-smi adds are kept as extras instead of failing validation."""
    item = StaticCacheInfoItem.model_validate(
        {**DUMMY_STATIC_CACHE_ENTRY, "dummy_unknown_cache_key": "x"}
    )
    assert item.model_extra == {"dummy_unknown_cache_key": "x"}
    assert item.model_dump()["dummy_unknown_cache_key"] == "x"


def test_static_gpu_with_unknown_nested_keys_validates():
    """Unknown keys inside nested sections (bus, cache_info) no longer reject the GPU row."""
    static_gpu = AmdSmiStatic.model_validate(
        dummy_static_gpu_dict(
            bus={**DUMMY_STATIC_BUS, "dummy_unknown_bus_key": "x"},
            cache_info=[{**DUMMY_STATIC_CACHE_ENTRY, "dummy_unknown_cache_key": 1}],
        )
    )
    assert static_gpu.bus.model_extra == {"dummy_unknown_bus_key": "x"}
    assert static_gpu.cache_info[0].model_extra == {"dummy_unknown_cache_key": 1}


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("8192 KB", ValueUnit(value=8192, unit="KB")),
        (8192, ValueUnit(value=8192, unit="")),
        ({"value": "N/A", "unit": ""}, None),
    ],
)
def test_static_cache_info_total_size_string_and_number(raw: Any, expected: Optional[ValueUnit]):
    """total_cache_size coerces 'N KB' strings, bare numbers and N/A value dicts.

    String/number inputs are also handled by ValueUnit's own coercion; the N/A-dict
    case (and the 'N/A' tests) only pass because of the field-level before-validator.
    """
    item = StaticCacheInfoItem.model_validate({**DUMMY_STATIC_CACHE_ENTRY, "total_cache_size": raw})
    assert item.total_cache_size == expected


def test_static_kwargs_constructor_leaves_new_fields_none():
    """Kwargs construction (legacy AmdSmiCollector path) omits the new fields -> None."""
    item = StaticCacheInfoItem(**DUMMY_STATIC_CACHE_ENTRY_LEGACY)
    assert item.cache_acronym is None
    assert item.total_cache_size is None
    assert item.cache_size == ValueUnit(value=32, unit="KB")

    bus = StaticBus(**DUMMY_STATIC_BUS)
    assert bus.bdf == DUMMY_STATIC_BUS["bdf"]
    assert bus.pcie_levels is None


def test_static_cache_info_kwargs_total_size_na():
    """Kwargs 'N/A' (wrapped to {'value': 'N/A', 'unit': ''} by __init__) becomes None."""
    item = StaticCacheInfoItem(**DUMMY_STATIC_CACHE_ENTRY_LEGACY, total_cache_size="N/A")
    assert item.total_cache_size is None


def test_guest_static_bus_pcie_levels_list_kept():
    """GuestStaticBus inherits pcie_levels and keeps a list-shaped per-link block."""
    levels = [{"link": 0, "speed": "32 GT/s"}, {"link": 1, "speed": "16 GT/s"}]
    bus = GuestStaticBus.model_validate({**DUMMY_STATIC_BUS, "pcie_levels": levels})
    assert bus.pcie_levels == levels
    assert bus.bdf == DUMMY_STATIC_BUS["bdf"]


def test_amdsmi_data_model_dummy_metric_round_trip():
    """Full dummy metric payload validates and preserves key ROCm 7.13 fields."""
    metric = AmdSmiMetric.model_validate(dummy_metric_dict())
    assert metric.gpu == 0
    assert metric.power.power_management == "DISABLED"
    assert metric.power.ubb_power is not None
    assert metric.power.ubb_power.value == 1200
    assert metric.pcie.width == 16
    assert metric.pcie.lc_perf_other_end_recovery_count == 1
    assert metric.gpuboard is not None
    assert metric.baseboard is not None


def test_metric_pcie_lc_perf_alias():
    """Metric PCIe accepts legacy lc_perf_other_end_recovery JSON key."""
    pcie = _pcie_dict(lc_perf_other_end_recovery=2)
    assert pcie.lc_perf_other_end_recovery_count == 2
    assert pcie.lc_perf_other_end_recovery == 2


def test_metric_pcie_lc_perf_count_key():
    """Metric PCIe accepts renamed lc_perf_other_end_recovery_count key."""
    pcie = _pcie_dict(lc_perf_other_end_recovery_count=3)
    assert pcie.lc_perf_other_end_recovery_count == 3
    assert pcie.lc_perf_other_end_recovery == 3


def test_metric_legacy_mi300_shape():
    """Legacy metric JSON without MI355-only clock/board fields still validates."""
    pcie_legacy = {
        k: v for k, v in DUMMY_METRIC_PCIE.items() if k != "lc_perf_other_end_recovery_count"
    }
    pcie_legacy["lc_perf_other_end_recovery"] = 1
    metric = AmdSmiMetric.model_validate(
        dummy_metric_dict(
            pcie=pcie_legacy,
            gpuboard=None,
            baseboard=None,
        )
    )
    assert metric.gpuboard is None
    assert metric.baseboard is None
    assert isinstance(metric.clock["GFX_0"], MetricClockData)
    assert metric.clock["GFX_0"].clk is not None
    assert metric.pcie.lc_perf_other_end_recovery_count == 1
    assert metric.pcie.lc_perf_other_end_recovery == 1


def test_metric_power_ubb_coercion():
    """Metric power accepts ubb_power as string or ValueUnit."""
    power = MetricPower.model_validate(
        {
            **DUMMY_METRIC_POWER,
            "ubb_power": "1200 W",
        }
    )
    assert power.ubb_power is not None
    assert power.ubb_power.value == 1200
    assert power.ubb_power.unit == "W"


def test_metric_usage_string_na():
    """Whole usage block may be N/A on some platforms."""
    metric = AmdSmiMetric.model_validate(dummy_metric_dict(usage="N/A"))
    assert metric.usage == "N/A"


def test_metric_gpuboard_baseboard_optional():
    """Store gpuboard/baseboard sections from ROCm 7.1+ metric output as typed models."""
    metric = AmdSmiMetric.model_validate(
        dummy_metric_dict(
            gpuboard=DUMMY_METRIC_GPUBOARD,
            baseboard=DUMMY_METRIC_BASEBOARD,
        )
    )
    assert metric.gpuboard.temperature.NODE_RETIMER_X.value == 43
    assert metric.gpuboard.temperature.NODE_OAM_X_IBC.value == 53
    assert metric.gpuboard.temperature.VDDCR_VDD0 is None
    assert metric.baseboard.temperature.UBB_FRONT.value == 55
    assert metric.baseboard.temperature.UBB_FPGA.value == 78


def test_metric_gpuboard_gpu_board_alias():
    """amd-smi may emit gpu_board / base_board instead of gpuboard / baseboard."""
    metric = AmdSmiMetric.model_validate(
        dummy_metric_dict(
            **{
                "gpu_board": DUMMY_METRIC_GPUBOARD,
                "base_board": DUMMY_METRIC_BASEBOARD,
            }
        )
    )
    assert metric.gpuboard.temperature.NODE_RETIMER_X.value == 43
    assert metric.baseboard.temperature.UBB_FRONT.value == 55


def test_metric_gpuboard_all_rails_present():
    """Every known gpuboard rail is parsed when present, numeric or N/A."""
    sample_payload = {
        name: (0 if i % 2 == 0 else "N/A")
        for i, name in enumerate(MetricGpuBoardTemperature.RAIL_NAMES)
    }
    board = MetricGpuBoardTemperature.model_validate(sample_payload)
    for i, name in enumerate(MetricGpuBoardTemperature.RAIL_NAMES):
        rail = getattr(board, name)
        if i % 2 == 0:
            assert rail is not None and rail.value == 0
        else:
            assert rail is None


def test_metric_gpuboard_rail_renamed_or_dropped_is_none_not_absorbed():
    """A rail missing/renamed from the payload surfaces as None on its named field."""
    board = MetricGpuBoardTemperature.model_validate({"NODE_RETIMER_X": {"value": 5, "unit": "C"}})
    assert board.NODE_RETIMER_X.value == 5
    assert board.VDDCR_VDD0 is None
    assert board.VDD_085_HBM is None


def test_metric_gpuboard_unknown_rail_tolerated():
    """An unrecognized rail (future FW addition) does not fail validation."""
    board = MetricGpuBoardTemperature.model_validate(
        {"NODE_RETIMER_X": {"value": 1, "unit": "C"}, "SOME_NEW_RAIL": {"value": 2, "unit": "C"}}
    )
    assert board.NODE_RETIMER_X.value == 1


def test_metric_baseboard_rail_na_and_zero():
    """baseboard rails independently accept N/A and 0 without erroring."""
    board = MetricBaseBoardTemperature.model_validate({"UBB_FRONT": "N/A", "UBB_FPGA": 0})
    assert board.UBB_FRONT is None
    assert board.UBB_FPGA.value == 0


def test_metric_gpuboard_rail_case_insensitive_match():
    """Current amd-smi builds emit lowercase rail names (e.g. node_retimer_x)."""
    board = MetricGpuBoardTemperature.model_validate({"node_retimer_x": {"value": 43, "unit": "C"}})
    assert board.NODE_RETIMER_X is not None
    assert board.NODE_RETIMER_X.value == 43
    assert board.model_extra == {}


def test_metric_baseboard_rail_case_insensitive_match():
    """Current amd-smi builds emit lowercase rail names (e.g. ubb_front)."""
    board = MetricBaseBoardTemperature.model_validate({"ubb_front": {"value": 55, "unit": "C"}})
    assert board.UBB_FRONT is not None
    assert board.UBB_FRONT.value == 55
    assert board.model_extra == {}


def test_metric_clock_per_aid_na_maps():
    """MI355 metric clock may expose per-AID/MID maps instead of MetricClockData leaves."""
    metric = AmdSmiMetric.model_validate(
        dummy_metric_dict(
            clock={
                "GFX_0": {
                    "clk": {"value": 132, "unit": "MHz"},
                    "min_clk": {"value": 500, "unit": "MHz"},
                    "max_clk": {"value": 2100, "unit": "MHz"},
                    "clk_locked": 0,
                    "deep_sleep": 0,
                },
                "uclk_aid": {"AID_0": "N/A", "AID_1": "N/A"},
                "socclks_mid": {"MID_0": "N/A", "MID_1": "N/A"},
            },
            pcie={
                **DUMMY_METRIC_PCIE,
                "current_bandwidth_sent": "N/A",
                "current_bandwidth_received": "N/A",
                "max_packet_size": "N/A",
                "lc_perf_other_end_recovery_count": 0,
            },
        )
    )
    assert isinstance(metric.clock["uclk_aid"], dict)
    assert metric.clock["uclk_aid"]["AID_0"] == "N/A"
    assert isinstance(metric.clock["GFX_0"], MetricClockData)
    assert metric.pcie.lc_perf_other_end_recovery_count == 0

    assert metric.clock_rails.UCLK_AID == {"AID_0": None, "AID_1": None}
    assert metric.clock_rails.SOCCLKS_MID == {"MID_0": None, "MID_1": None}


def test_metric_clock_rails_enumerates_known_rails_and_catches_drop():
    """clock_rails exposes every known rail by name; a dropped one reads None."""
    metric = AmdSmiMetric.model_validate(dummy_metric_dict())
    assert isinstance(metric.clock_rails.GFX_0, MetricClockData)
    assert metric.clock_rails.GFX_0.clk.value == 132
    assert metric.clock_rails.MEM_0 is None
    assert metric.clock_rails.VCLK_0 is None
    assert metric.clock_rails.FCLK_0 is None
    assert metric.clock_rails.UCLK_AID is None
    assert metric.clock_rails.SOCCLKS_MID is None


def test_metric_clock_rails_case_insensitive_match():
    """Current amd-smi builds emit lowercase rail names (e.g. gfx_0, mem_0)."""
    rails = MetricClockRails.model_validate(
        {
            "gfx_0": {"clk": {"value": 2353, "unit": "MHz"}},
            "mem_0": {"clk": {"value": 1200, "unit": "MHz"}},
            "uclk_aid": {"AID_0": "N/A", "AID_1": {"value": 2000, "unit": "MHz"}},
        }
    )
    assert rails.GFX_0 is not None
    assert rails.GFX_0.clk.value == 2353
    assert rails.UCLK_AID["AID_0"] is None
    assert rails.UCLK_AID["AID_1"].value == 2000
    assert rails.UCLK_AID["AID_1"].unit == "MHz"
    assert rails.MEM_0 is not None
    assert rails.MEM_0.clk.value == 1200
    assert rails.model_extra == {}


# FABRIC


def dummy_fabric_entry(gpu: int = 0, **overrides: Any) -> dict[str, Any]:
    """Build one ``amd-smi fabric --json`` entry as emitted by the tool."""
    fabric_info: dict[str, Any] = {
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
        "local_accelerators": "0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0",
        "local_active_accelerators": [
            "0, 0, 0, 0, 0, 0, 0, 0",
            "0, 0, 0, 0, 0, 0, 0, 0",
            "0, 0, 0, 0, 0, 0, 0, 0",
            "0, 0, 0, 0, 0, 0, 0, 0",
        ],
        "addr_mode": "UNKNOWN",
        "accel_state": "UNKNOWN",
    }
    fabric_info.update(overrides)
    return {
        "gpu": gpu,
        "fabric": {
            "gpu": gpu,
            "bdf": f"{gpu + 1:04d}:01:00.0",
            "fabric_info": fabric_info,
            "fabric_telemetry": "N/A",
        },
    }


def test_fabric_model_from_amd_smi_output():
    """Fabric parses the nested ``fabric`` payload from amd-smi fabric --json."""
    fabric = Fabric.model_validate(dummy_fabric_entry(gpu=0)["fabric"])

    assert fabric.gpu == 0
    assert fabric.bdf == "0001:01:00.0"
    info = fabric.fabric_info
    assert info is not None
    assert info.bdf == "0001:01:00.1"
    assert info.version == 4294967295
    assert info.accelerator_id == 7
    assert info.fabric_type == "UALOE"
    assert info.ppod_id == "4c8fab1c-fb8b-42aa-92ae-ea17ca953bdb"
    assert info.ppod_size == 72
    assert info.vpod_id == 0
    assert info.vpod_size == 0
    assert info.addr_mode == "UNKNOWN"
    assert info.accel_state == "UNKNOWN"
    assert len(info.local_active_accelerators) == 4


def test_fabric_ignores_fabric_telemetry():
    """fabric_telemetry is not modelled and must not cause a validation error."""
    entry = dummy_fabric_entry(gpu=1)["fabric"]
    entry["fabric_telemetry"] = {"huge": [1, 2, 3]}

    fabric = Fabric.model_validate(entry)

    assert fabric.gpu == 1
    assert not hasattr(fabric, "fabric_telemetry")


def test_fabric_info_value_unit_coercion():
    """bandwidth/latency accept dicts, bare numbers and number+unit strings."""
    info = FabricInfo.model_validate(
        {
            "bandwidth": {"value": 0, "unit": "Mb/s"},
            "latency": "150 ns",
        }
    )

    assert info.bandwidth == ValueUnit(value=0, unit="Mb/s")
    assert info.latency is not None
    assert info.latency.value == 150
    assert info.latency.unit == "ns"


def test_fabric_na_fields_map_to_none():
    """'N/A' values from amd-smi are normalized to None."""
    fabric = Fabric.model_validate(
        {
            "gpu": 2,
            "bdf": "N/A",
            "fabric_info": {
                "bdf": "N/A",
                "fabric_type": "N/A",
                "ppod_id": "N/A",
                "ppod_size": "N/A",
                "accel_state": "N/A",
                "bandwidth": "N/A",
                "latency": None,
            },
        }
    )

    assert fabric.bdf is None
    info = fabric.fabric_info
    assert info is not None
    assert info.bdf is None
    assert info.fabric_type is None
    assert info.ppod_id is None
    assert info.ppod_size is None
    assert info.accel_state is None
    assert info.bandwidth is None
    assert info.latency is None


def test_fabric_info_na_maps_to_none():
    """A whole fabric_info block reported as 'N/A' becomes None."""
    fabric = Fabric.model_validate({"gpu": 3, "bdf": "0004:01:00.0", "fabric_info": "N/A"})

    assert fabric.fabric_info is None


def test_data_model_get_fabric():
    """AmdSmiDataModel.get_fabric returns the entry for the requested gpu."""
    data = AmdSmiDataModel(
        fabric=[
            Fabric.model_validate(dummy_fabric_entry(gpu=0)["fabric"]),
            Fabric.model_validate(dummy_fabric_entry(gpu=1)["fabric"]),
        ]
    )

    fabric = data.get_fabric(1)
    assert fabric is not None
    assert fabric.gpu == 1
    assert fabric.bdf == "0002:01:00.0"
    assert data.get_fabric(9) is None


def test_data_model_fabric_defaults_to_empty_list():
    """fabric defaults to an empty list when amd-smi fabric is unavailable."""
    assert AmdSmiDataModel().fabric == []


@pytest.mark.parametrize(
    "gfx_id,expected",
    [
        ("gfx900", "GCN5.0"),
        ("gfx906", "GCN5.1"),
        ("gfx908", "CDNA"),
        ("gfx90a", "CDNA2"),
        ("gfx942", "CDNA3"),
        ("gfx950", "CDNA4"),
        ("GFX1250", "CDNA5"),
        ("gfx123", None),
        ("", None),
        (None, None),
    ],
)
def test_gpu_architecture_labels_known_gfx_ids(gfx_id: Optional[str], expected: Optional[str]):
    """Known gfx ids get a generation label and unknown ids stay unlabeled."""
    assert gpu_architecture(gfx_id) == expected


def test_static_asic_architecture_from_target_graphics_version():
    """Static ASIC data reports CDNA4 for the gfx950 id already stored by amd-smi."""
    asic = StaticAsic.model_validate(DUMMY_STATIC_ASIC)

    assert asic.target_graphics_version == "gfx950"
    assert asic.architecture == "CDNA4"
    assert asic.device_id == "0x75a0"


def test_host_static_asic_architecture_empty_without_gfx_id():
    """Host-driver static data leaves the architecture empty when no gfx id is reported."""
    asic = HostDriverStaticAsic.model_validate(
        {
            "market_name": "AMD Instinct MI300X",
            "vendor_id": "0x1002",
            "vendor_name": "Advanced Micro Devices Inc. [AMD/ATI]",
            "subvendor_id": "0x1002",
            "device_id": "0x74a1",
            "subsystem_id": "0x74a1",
            "rev_id": "0x00",
            "asic_serial": "0xDUMMYASIC00000002",
            "oam_id": 0,
            "num_of_compute_units": 304,
        }
    )

    assert asic.target_graphics_version is None
    assert asic.architecture is None

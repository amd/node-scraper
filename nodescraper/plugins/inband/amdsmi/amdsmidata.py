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
import re
from enum import Enum
from typing import Any, ClassVar, Literal, Mapping, Optional, Union

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from nodescraper.models.datamodel import DataModel, FileModel
from nodescraper.utils import find_annotation_in_container

NA_STR = "N/A"
NA_LITERAL = Literal["N/A"]
_NUM_UNIT_RE = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)(?:\s*([A-Za-z%/][A-Za-z0-9%/._-]*))?\s*$")


def _value_unit_is_na(x: Any) -> bool:
    return x is None or (isinstance(x, str) and x.strip().upper() in {NA_STR, "NA", ""})


def _coerce_value_unit_raw(v: Any) -> Any:
    """Normalize raw amd-smi input into ``ValueUnit``-compatible data for validation."""
    if _value_unit_is_na(v):
        return None

    if isinstance(v, dict):
        val = v.get("value")
        unit = v.get("unit", "")
        if _value_unit_is_na(val):
            return None
        if isinstance(val, str):
            m = _NUM_UNIT_RE.match(val.strip())
            if m and not unit:
                num, u = m.groups()
                unit = u or unit or ""
                val = float(num) if "." in num else int(num)
        return {"value": val, "unit": unit}

    if isinstance(v, (int, float)):
        return {"value": v, "unit": ""}

    if isinstance(v, str):
        s = v.strip()
        m = _NUM_UNIT_RE.match(s)
        if m:
            num, unit = m.groups()
            val = float(num) if "." in num else int(num)
            return {"value": val, "unit": unit or ""}
        return {"value": s, "unit": ""}

    return v


def na_to_none(values: Union[int, str]):
    if values == NA_STR:
        return None
    return values


def na_to_none_list(values: list[Union[int, str, None]]) -> list[Union[int, str, None]]:
    ret_list: list[Union[int, str, None]] = values.copy()
    for i in range(len(ret_list)):
        if ret_list[i] == NA_STR:
            ret_list[i] = None
    return ret_list


def na_to_none_dict(values: object) -> Optional[dict[str, Any]]:
    """Normalize mapping-like fields where 'N/A' or empty should become None.
    Accepts None; returns None for 'N/A'/'NA'/'' or non-mapping inputs."""
    if values is None:
        return None
    if isinstance(values, str) and values.strip().upper() in {NA_STR, "NA", ""}:
        return None
    if not isinstance(values, Mapping):
        return None

    out: dict[str, Any] = {}
    for k, v in values.items():
        if isinstance(v, str) and v.strip().upper() in {NA_STR, "NA", ""}:
            out[k] = None
        else:
            out[k] = v
    return out


class AmdSmiBaseModel(BaseModel):
    """Base model for AMD SMI data models.

    This is used to ensure that all AMD SMI data models have the same
    configuration and validation.
    """

    model_config = ConfigDict(
        str_min_length=1,
        str_strip_whitespace=True,
        populate_by_name=True,
        # Keep fields a newer amd-smi adds instead of failing the whole entry
        extra="allow",
    )

    def __init__(self, **data):
        # Convert  Union[int, str, float] -> ValueUnit
        for field_name, field_type in self.__class__.model_fields.items():
            annotation = field_type.annotation
            target_type, container = find_annotation_in_container(annotation, ValueUnit)
            if target_type is None:
                continue

            if field_name in data and isinstance(data[field_name], (int, str, float)):
                # If the field is a primitive type, convert it to ValueUnit dict for validator
                data[field_name] = {
                    "value": data[field_name],
                    "unit": "",
                }

        super().__init__(**data)


class ValueUnit(BaseModel):
    """A model for a value with a unit.

    Accepts:
      - dict: {"value": 123, "unit": "W"}
      - number: 123  -> unit=""
      - string with number+unit: "123 W" -> {"value": 123, "unit": "W"}
      - "N/A" / "NA" / "" / None -> None
    """

    value: Union[int, float, str]
    unit: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, v):
        return _coerce_value_unit_raw(v)

    @field_validator("unit")
    @classmethod
    def _clean_unit(cls, u):
        return "" if u is None else str(u).strip()


def coerce_value_unit_input(v: Any) -> Any:
    """Normalize raw amd-smi values into ``ValueUnit``-compatible input.

    Use as a ``mode='before'`` field validator on ``ValueUnit`` / ``Optional[ValueUnit]`` fields.
    Accepts ``ValueUnit``, dict, number, or strings such as ``"138 MHz"`` / ``"N/A"``.
    Returns ``None`` when the value is not present or is N/A.
    """
    if v is None:
        return None
    if isinstance(v, ValueUnit):
        return v
    return _coerce_value_unit_raw(v)


_SPACED_UNIT_RE = re.compile(r"^\s*([-+]?\d+(?:\.\d+)?)\s+(.+?)\s*$")


def coerce_spaced_unit_value_unit_input(v: Any) -> Any:
    """Similar to ``coerce_value_unit_input``, but for units containing a space
    (e.g. amd-smi's ``"0.0 Degrees C"``).

    ``_NUM_UNIT_RE`` disallows whitespace inside the unit portion
    so a multi-word unit falls through to being stored verbatim as
    ``value``.
    """
    if v is None:
        return None
    if isinstance(v, ValueUnit):
        return v
    if isinstance(v, str) and not _value_unit_is_na(v):
        m = _SPACED_UNIT_RE.match(v.strip())
        if m:
            num, unit = m.groups()
            return {"value": float(num) if "." in num else int(num), "unit": unit}
    return coerce_value_unit_input(v)


# Process
class ProcessMemoryUsage(BaseModel):
    gtt_mem: Optional[ValueUnit]
    cpu_mem: Optional[ValueUnit]
    vram_mem: Optional[ValueUnit]

    na_validator = field_validator("gtt_mem", "cpu_mem", "vram_mem", mode="before")(na_to_none)


class ProcessUsage(BaseModel):
    # AMDSMI reports engine usage in nanoseconds
    gfx: Optional[ValueUnit]
    enc: Optional[ValueUnit]
    na_validator = field_validator("gfx", "enc", mode="before")(na_to_none)


class ProcessInfo(BaseModel):
    name: str
    pid: int
    memory_usage: ProcessMemoryUsage
    mem_usage: Optional[ValueUnit]
    usage: ProcessUsage
    na_validator = field_validator("mem_usage", mode="before")(na_to_none)


class EccState(Enum):
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    NONE = "NONE"
    PARITY = "PARITY"
    SING_C = "SING_C"
    MULT_UC = "MULT_UC"
    POISON = "POISON"
    NA = NA_STR


class ProcessListItem(BaseModel):
    process_info: Union[ProcessInfo, str]


class Processes(BaseModel):
    gpu: int
    process_list: list[ProcessListItem]


# FW
class FwListItem(BaseModel):
    fw_id: str
    fw_version: str


class Fw(BaseModel):
    gpu: int
    fw_list: Union[list[FwListItem], str]


class AmdSmiListItem(BaseModel):
    gpu: int
    bdf: str
    uuid: str
    kfd_id: int
    node_id: int
    partition_id: int


class AmdSmiVersion(BaseModel):
    """Contains the versioning info for amd-smi"""

    tool: Optional[str] = None
    version: Optional[str] = None
    amdsmi_library_version: Optional[str] = None
    rocm_version: Optional[str] = None
    amdgpu_version: Optional[str] = None
    amd_hsmp_driver_version: Optional[str] = None

    @field_validator("*", mode="before")
    @classmethod
    def _stringify(cls, v):
        if v is None or isinstance(v, str):
            return v
        if isinstance(v, (bytes, bytearray)):
            return v.decode("utf-8", "ignore")
        if isinstance(v, (tuple, list)):
            return ".".join(str(x) for x in v)
        return str(v)


class PartitionAccelerator(BaseModel):
    """Accelerator partition data"""

    gpu_id: int
    memory: Optional[str] = None
    accelerator_type: Optional[str] = None
    accelerator_profile_index: Optional[Union[str, int]] = None
    partition_id: Optional[int] = None


class PartitionMemory(BaseModel):
    """Memory Partition data"""

    gpu_id: int
    partition_type: Optional[str] = None


class PartitionCompute(BaseModel):
    """Compute Partition data"""

    gpu_id: int
    partition_type: Optional[str] = None


class Partition(BaseModel):
    """Contains the partition info for amd-smi"""

    memory_partition: list[PartitionMemory] = Field(default_factory=list)
    compute_partition: list[PartitionCompute] = Field(default_factory=list)


_GFX_ARCHITECTURE = {
    "gfx900": "GCN5.0",
    "gfx906": "GCN5.1",
    "gfx908": "CDNA",
    "gfx90a": "CDNA2",
    "gfx942": "CDNA3",
    "gfx950": "CDNA4",
    "gfx1250": "CDNA5",
}


def gpu_architecture(target_graphics_version: Optional[str]) -> Optional[str]:
    """Label a gfx id with its GPU architecture generation.

    Args:
        target_graphics_version: amd-smi target graphics version, such as gfx950.

    Returns:
        The architecture label, or None when the id is missing or unknown.
    """
    if not target_graphics_version:
        return None
    return _GFX_ARCHITECTURE.get(target_graphics_version.strip().casefold())


### STATIC DATA ###
class StaticAsic(BaseModel):
    market_name: str
    vendor_id: str
    vendor_name: str
    subvendor_id: str
    device_id: str
    subsystem_id: str
    rev_id: str
    asic_serial: str
    oam_id: Union[int, str]  # can be N/A
    num_compute_units: Union[int, str]  # can be N/A
    target_graphics_version: str

    @computed_field
    def architecture(self) -> Optional[str]:
        """GPU architecture generation derived from the gfx id.

        Returns:
            The architecture label, or None when the gfx id is unknown.
        """
        return gpu_architecture(self.target_graphics_version)


class StaticBus(AmdSmiBaseModel):
    bdf: str
    max_pcie_width: Optional[ValueUnit] = None
    max_pcie_speed: Optional[ValueUnit] = None
    pcie_interface_version: str = "unknown"
    slot_type: str = "unknown"
    pcie_levels: Optional[Union[dict[str, Any], list[Any], str]] = None
    na_validator = field_validator("pcie_levels", mode="before")(na_to_none)


class StaticVbios(BaseModel):
    name: str
    build_date: str
    part_number: str
    version: str


class StaticPowerLimit(AmdSmiBaseModel):
    """Per-PPT power limits (ROCm 7+ static --limit JSON)."""

    model_config = ConfigDict(
        populate_by_name=True,
        extra="ignore",
    )

    max_power_limit: Optional[ValueUnit] = None
    min_power_limit: Optional[ValueUnit] = None
    socket_power_limit: Optional[ValueUnit] = None
    na_validator = field_validator(
        "max_power_limit", "min_power_limit", "socket_power_limit", mode="before"
    )(na_to_none)
    _ppt_vu = field_validator(
        "max_power_limit", "min_power_limit", "socket_power_limit", mode="before"
    )(coerce_value_unit_input)


class StaticLimit(AmdSmiBaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
        extra="ignore",
    )

    max_power: Optional[ValueUnit] = None
    min_power: Optional[ValueUnit] = None
    socket_power: Optional[ValueUnit] = None
    slowdown_edge_temperature: Optional[ValueUnit] = None
    slowdown_hotspot_temperature: Optional[ValueUnit] = None
    slowdown_vram_temperature: Optional[ValueUnit] = None
    shutdown_edge_temperature: Optional[ValueUnit] = None
    shutdown_hotspot_temperature: Optional[ValueUnit] = None
    shutdown_vram_temperature: Optional[ValueUnit] = None
    ppt0: Optional[StaticPowerLimit] = None
    ppt1: Optional[StaticPowerLimit] = None
    ptl_state: Optional[str] = None
    ptl_format: Optional[str] = None
    na_validator = field_validator(
        "max_power",
        "min_power",
        "socket_power",
        "slowdown_edge_temperature",
        "slowdown_hotspot_temperature",
        "slowdown_vram_temperature",
        "shutdown_edge_temperature",
        "shutdown_hotspot_temperature",
        "shutdown_vram_temperature",
        "ppt0",
        "ppt1",
        "ptl_state",
        "ptl_format",
        mode="before",
    )(na_to_none)
    _limit_value_unit = field_validator(
        "max_power",
        "min_power",
        "socket_power",
        "slowdown_edge_temperature",
        "slowdown_hotspot_temperature",
        "slowdown_vram_temperature",
        "shutdown_edge_temperature",
        "shutdown_hotspot_temperature",
        "shutdown_vram_temperature",
        mode="before",
    )(coerce_value_unit_input)

    def resolved_max_power(self) -> Optional[ValueUnit]:
        """Return max power cap from legacy flat fields or ``ppt0`` (ROCm 7+)."""
        if self.max_power is not None:
            return self.max_power
        if self.ppt0 is not None and self.ppt0.max_power_limit is not None:
            return self.ppt0.max_power_limit
        return None

    @model_validator(mode="before")
    @classmethod
    def _normalize_limit_input(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return normalize_static_limit_dict(data)
        return data


def _normalize_static_ppt_block(val: object) -> object:
    """Drop N/A-only ``ppt0``/``ppt1`` blocks; pass through already-parsed models."""
    if val is None:
        return None
    if isinstance(val, str) and val.strip().upper() in {NA_STR, "NA", ""}:
        return None
    if not isinstance(val, dict):
        return val
    out: dict[str, Any] = {}
    for key, raw in val.items():
        if isinstance(raw, str) and raw.strip().upper() in {NA_STR, "NA", ""}:
            continue
        if raw is not None:
            out[key] = raw
    return out or None


def normalize_static_limit_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize static ``limit`` JSON for ``StaticLimit`` (ROCm 7.13 + legacy)."""
    out = dict(data)
    for ppt_key in ("ppt0", "ppt1"):
        out[ppt_key] = _normalize_static_ppt_block(out.get(ppt_key))
    return out


class StaticDriver(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(validation_alias=AliasChoices("name", "driver_name"))
    version: str = Field(validation_alias=AliasChoices("version", "driver_version"))
    os_kernel_version: Optional[str] = None


class StaticBoard(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
    )

    amdsmi_model_number: str = Field(
        alias="model_number"
    )  # Model number is a reserved keyword for pydantic
    product_serial: str
    fru_id: str
    product_name: str
    manufacturer_name: str


class StaticRas(BaseModel):
    eeprom_version: str
    parity_schema: EccState
    single_bit_schema: EccState
    double_bit_schema: EccState
    poison_schema: EccState
    ecc_block_state: Union[dict[str, EccState], str]


class StaticPartition(BaseModel):
    # The name for compute_partition has changed we will support both for now

    compute_partition: str = Field(
        validation_alias=AliasChoices("compute_partition", "accelerator_partition")
    )
    memory_partition: str
    partition_id: int


class StaticPolicy(BaseModel):
    policy_id: int
    policy_description: str


class StaticSocPstate(BaseModel):
    num_supported: int
    current_id: int
    policies: list[StaticPolicy]


class StaticXgmiPlpd(BaseModel):
    num_supported: int
    current_id: int
    plpds: list[StaticPolicy]


class StaticNuma(BaseModel):
    model_config = ConfigDict(extra="allow")

    node: Union[int, str]  # can be N/A
    affinity: Union[int, str]  # can be N/A


class StaticVram(AmdSmiBaseModel):
    type: str
    vendor: Optional[str]
    size: Optional[ValueUnit]
    bit_width: Optional[ValueUnit]
    max_bandwidth: Optional[ValueUnit] = None
    na_validator = field_validator("vendor", "size", "bit_width", "max_bandwidth", mode="before")(
        na_to_none
    )


class StaticCacheInfoItem(AmdSmiBaseModel):
    cache: ValueUnit
    cache_acronym: Optional[str] = None
    cache_properties: list[str]
    cache_size: Optional[ValueUnit]
    cache_level: ValueUnit
    max_num_cu_shared: ValueUnit
    num_cache_instance: ValueUnit
    total_cache_size: Optional[ValueUnit] = None
    na_validator = field_validator("cache_size", "cache_acronym", mode="before")(na_to_none)
    _total_cache_size_value_unit = field_validator("total_cache_size", mode="before")(
        coerce_value_unit_input
    )


_STATIC_CLOCK_FREQ_LEVEL_VALIDATOR_FIELDS = tuple(f"Level_{i}" for i in range(16))


class StaticFrequencyLevels(AmdSmiBaseModel):
    """Static clock frequency levels; each level is normalized to ``ValueUnit``."""

    model_config = ConfigDict(
        populate_by_name=True,
        extra="allow",
    )

    Level_0: ValueUnit = Field(..., alias="Level 0")
    Level_1: Optional[ValueUnit] = Field(default=None, alias="Level 1")
    Level_2: Optional[ValueUnit] = Field(default=None, alias="Level 2")
    Level_3: Optional[ValueUnit] = Field(default=None, alias="Level 3")
    Level_4: Optional[ValueUnit] = Field(default=None, alias="Level 4")
    Level_5: Optional[ValueUnit] = Field(default=None, alias="Level 5")
    Level_6: Optional[ValueUnit] = Field(default=None, alias="Level 6")
    Level_7: Optional[ValueUnit] = Field(default=None, alias="Level 7")
    Level_8: Optional[ValueUnit] = Field(default=None, alias="Level 8")
    Level_9: Optional[ValueUnit] = Field(default=None, alias="Level 9")
    Level_10: Optional[ValueUnit] = Field(default=None, alias="Level 10")
    Level_11: Optional[ValueUnit] = Field(default=None, alias="Level 11")
    Level_12: Optional[ValueUnit] = Field(default=None, alias="Level 12")
    Level_13: Optional[ValueUnit] = Field(default=None, alias="Level 13")
    Level_14: Optional[ValueUnit] = Field(default=None, alias="Level 14")
    Level_15: Optional[ValueUnit] = Field(default=None, alias="Level 15")

    _level_value_unit = field_validator(*_STATIC_CLOCK_FREQ_LEVEL_VALIDATOR_FIELDS, mode="before")(
        coerce_value_unit_input
    )


class StaticClockData(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True,
    )
    frequency_levels: StaticFrequencyLevels

    current_level: Optional[int] = Field(..., alias="current level")
    na_validator = field_validator("current_level", mode="before")(na_to_none)


class AmdSmiStatic(BaseModel):
    """Contains all static data"""

    gpu: int
    asic: StaticAsic
    bus: StaticBus
    vbios: Optional[StaticVbios] = None
    limit: Optional[StaticLimit] = None
    driver: StaticDriver
    board: StaticBoard
    ras: StaticRas
    soc_pstate: Optional[StaticSocPstate] = None
    xgmi_plpd: Optional[StaticXgmiPlpd] = None
    process_isolation: str
    numa: StaticNuma
    vram: StaticVram
    cache_info: list[StaticCacheInfoItem]
    partition: Optional[StaticPartition] = None  # This has been removed in Amd-smi 26.0.0+d30a0afe+
    clock: Optional[dict[str, Union[StaticClockData, None]]] = None
    na_validator_dict = field_validator("clock", mode="before")(na_to_none_dict)
    na_validator = field_validator("soc_pstate", "xgmi_plpd", "vbios", "limit", mode="before")(
        na_to_none
    )


# PAGES
class PageData(BaseModel):
    page_address: Union[int, str]
    page_size: Union[int, str]
    status: str
    value: Optional[int]


def _bad_pages_retired_list(v: object) -> list[PageData]:
    """Coerce 'No bad pages found.' to empty list."""
    if v == "No bad pages found.":
        return []
    return v  # type: ignore[return-value]


class BadPages(BaseModel):
    gpu: int
    retired: list[PageData]

    _retired_validator = field_validator("retired", mode="before")(_bad_pages_retired_list)


# Metric Data
class MetricUsage(BaseModel):
    gfx_activity: Optional[ValueUnit]
    umc_activity: Optional[ValueUnit]
    mm_activity: Optional[ValueUnit]
    vcn_activity: list[Optional[Union[ValueUnit, str]]]
    jpeg_activity: list[Optional[Union[ValueUnit, str]]]
    gfx_busy_inst: Optional[dict[str, list[Optional[Union[ValueUnit, str]]]]]
    jpeg_busy: Optional[dict[str, list[Optional[Union[ValueUnit, str]]]]]
    vcn_busy: Optional[dict[str, list[Optional[Union[ValueUnit, str]]]]]
    na_validator_list = field_validator("vcn_activity", "jpeg_activity", mode="before")(
        na_to_none_list
    )
    na_validator = field_validator(
        "gfx_activity",
        "umc_activity",
        "mm_activity",
        "gfx_busy_inst",
        "jpeg_busy",
        "vcn_busy",
        mode="before",
    )(na_to_none)


class MetricPower(BaseModel):
    socket_power: Optional[ValueUnit]
    gfx_voltage: Optional[ValueUnit]
    soc_voltage: Optional[ValueUnit]
    mem_voltage: Optional[ValueUnit]
    ubb_power: Optional[ValueUnit] = None
    throttle_status: Optional[str]
    power_management: Optional[str]
    na_validator = field_validator(
        "socket_power",
        "gfx_voltage",
        "soc_voltage",
        "mem_voltage",
        "ubb_power",
        "throttle_status",
        "power_management",
        mode="before",
    )(na_to_none)
    _ubb_power_vu = field_validator("ubb_power", mode="before")(coerce_value_unit_input)


class MetricClockData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    clk: Optional[ValueUnit] = None
    min_clk: Optional[ValueUnit] = None
    max_clk: Optional[ValueUnit] = None
    clk_locked: Optional[Union[int, str, dict]] = None
    deep_sleep: Optional[Union[int, str, dict]] = None
    na_validator = field_validator(
        "clk", "min_clk", "max_clk", "clk_locked", "deep_sleep", mode="before"
    )(na_to_none)


_METRIC_CLOCK_LEAF_KEYS = frozenset({"clk", "min_clk", "max_clk", "clk_locked", "deep_sleep"})


def _looks_like_metric_clock_leaf(value: object) -> bool:
    """True when *value* matches legacy amd-smi per-clock metric JSON."""
    return isinstance(value, dict) and bool(_METRIC_CLOCK_LEAF_KEYS & value.keys())


def _normalize_metric_clock_map(clock: Any) -> Any:
    """Coerce standard clock leaves to ``MetricClockData``; keep nested maps as dicts."""
    if not isinstance(clock, dict):
        return clock
    normalized: dict[str, Any] = {}
    for key, val in clock.items():
        if val is None or (isinstance(val, str) and _value_unit_is_na(val)):
            normalized[key] = None
        elif isinstance(val, MetricClockData):
            normalized[key] = val
        elif _looks_like_metric_clock_leaf(val):
            normalized[key] = MetricClockData.model_validate(val)
        else:
            normalized[key] = val
    return normalized


def normalize_amdsmi_metric_dict(item: dict[str, Any]) -> dict[str, Any]:
    """Normalize raw ``amd-smi metric`` JSON before ``AmdSmiMetric`` validation (ROCm 7.13 + legacy)."""
    out = dict(item)
    if "gpu_board" in out and "gpuboard" not in out:
        out["gpuboard"] = out.pop("gpu_board")
    if "base_board" in out and "baseboard" not in out:
        out["baseboard"] = out.pop("base_board")
    pcie = out.get("pcie")
    if isinstance(pcie, dict):
        pcie_out = dict(pcie)
        count = pcie_out.get("lc_perf_other_end_recovery_count")
        legacy = pcie_out.get("lc_perf_other_end_recovery")
        if legacy is not None:
            pcie_out["lc_perf_other_end_recovery_count"] = legacy
        elif count is not None:
            pcie_out["lc_perf_other_end_recovery"] = count
        out["pcie"] = pcie_out
    clock = out.get("clock")
    if isinstance(clock, dict):
        out["clock"] = _normalize_metric_clock_map(clock)
    return out


class MetricTemperature(BaseModel):
    edge: Optional[ValueUnit]
    hotspot: Optional[ValueUnit]
    mem: Optional[ValueUnit]
    na_validator = field_validator("edge", "hotspot", "mem", mode="before")(na_to_none)


class MetricPcie(BaseModel):
    width: Optional[int] = None
    speed: Optional[ValueUnit] = None
    bandwidth: Optional[ValueUnit] = None
    replay_count: Optional[int] = None
    l0_to_recovery_count: Optional[int] = None
    replay_roll_over_count: Optional[int] = None
    nak_sent_count: Optional[int] = None
    nak_received_count: Optional[int] = None
    current_bandwidth_sent: Optional[int] = None
    current_bandwidth_received: Optional[int] = None
    max_packet_size: Optional[int] = None
    lc_perf_other_end_recovery_count: Optional[int] = None

    @model_validator(mode="before")
    @classmethod
    def _normalize_recovery_count_key(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        count = out.get("lc_perf_other_end_recovery_count")
        legacy = out.get("lc_perf_other_end_recovery")
        if legacy is not None:
            out["lc_perf_other_end_recovery_count"] = legacy
        elif count is not None:
            out["lc_perf_other_end_recovery"] = count
        return out

    @property
    def lc_perf_other_end_recovery(self) -> Optional[int]:
        """Legacy amd-smi JSON / attribute name (alias for ``lc_perf_other_end_recovery_count``)."""
        return self.lc_perf_other_end_recovery_count

    na_validator = field_validator(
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
        mode="before",
    )(na_to_none)


class MetricEccTotals(BaseModel):
    total_correctable_count: Optional[int]
    total_uncorrectable_count: Optional[int]
    total_deferred_count: Optional[int]
    cache_correctable_count: Optional[int]
    cache_uncorrectable_count: Optional[int]
    na_validator = field_validator(
        "total_correctable_count",
        "total_uncorrectable_count",
        "total_deferred_count",
        "cache_correctable_count",
        "cache_uncorrectable_count",
        mode="before",
    )(na_to_none)


class MetricErrorCounts(BaseModel):
    correctable_count: Optional[str]
    uncorrectable_count: Optional[str]
    deferred_count: Optional[str]
    na_validator = field_validator(
        "correctable_count", "uncorrectable_count", "deferred_count", mode="before"
    )(na_to_none)


class MetricFan(BaseModel):
    speed: Optional[ValueUnit]
    max: Optional[ValueUnit]
    rpm: Optional[ValueUnit]
    usage: Optional[ValueUnit]
    na_validator = field_validator("speed", "max", "rpm", "usage", mode="before")(na_to_none)


class MetricVoltageCurve(BaseModel):
    point_0_frequency: Optional[ValueUnit]
    point_0_voltage: Optional[ValueUnit]
    point_1_frequency: Optional[ValueUnit]
    point_1_voltage: Optional[ValueUnit]
    point_2_frequency: Optional[ValueUnit]
    point_2_voltage: Optional[ValueUnit]

    na_validator = field_validator(
        "point_0_frequency",
        "point_0_voltage",
        "point_1_frequency",
        "point_1_voltage",
        "point_2_frequency",
        "point_2_voltage",
        mode="before",
    )(na_to_none)


class MetricEnergy(BaseModel):
    total_energy_consumption: Optional[ValueUnit]
    na_validator = field_validator("total_energy_consumption", mode="before")(na_to_none)


class MetricMemUsage(BaseModel):
    total_vram: Optional[ValueUnit]
    used_vram: Optional[ValueUnit]
    free_vram: Optional[ValueUnit]
    total_visible_vram: Optional[ValueUnit]
    used_visible_vram: Optional[ValueUnit]
    free_visible_vram: Optional[ValueUnit]
    total_gtt: Optional[ValueUnit]
    used_gtt: Optional[ValueUnit]
    free_gtt: Optional[ValueUnit]
    na_validator = field_validator(
        "total_vram",
        "used_vram",
        "free_vram",
        "total_visible_vram",
        "used_visible_vram",
        "free_visible_vram",
        "total_gtt",
        "used_gtt",
        "free_gtt",
        mode="before",
    )(na_to_none)


class MetricThrottleVu(BaseModel):
    xcp_0: Optional[list[Optional[Union[ValueUnit, str]]]] = None
    # Deprecated below
    value: Optional[dict[str, list[Union[int, str]]]] = Field(deprecated=True, default=None)
    unit: str = Field(deprecated=True, default="")

    _value_na = field_validator("value", mode="before")(na_to_none)


class MetricThrottle(AmdSmiBaseModel):
    accumulation_counter: Optional[Union[MetricThrottleVu, ValueUnit]] = None

    gfx_clk_below_host_limit_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    gfx_clk_below_host_limit_power_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    gfx_clk_below_host_limit_power_violation_activity: Optional[
        Union[MetricThrottleVu, ValueUnit]
    ] = None
    gfx_clk_below_host_limit_power_violation_status: Optional[
        Union[MetricThrottleVu, ValueUnit]
    ] = None
    gfx_clk_below_host_limit_violation_activity: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    gfx_clk_below_host_limit_violation_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = (
        None
    )
    gfx_clk_below_host_limit_violation_status: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    gfx_clk_below_host_limit_thermal_violation_accumulated: Optional[
        Union[MetricThrottleVu, ValueUnit]
    ] = None
    gfx_clk_below_host_limit_thermal_violation_activity: Optional[
        Union[MetricThrottleVu, ValueUnit]
    ] = None
    gfx_clk_below_host_limit_thermal_violation_status: Optional[
        Union[MetricThrottleVu, ValueUnit]
    ] = None
    gfx_clk_below_host_limit_thermal_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = (
        None
    )

    hbm_thermal_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    hbm_thermal_violation_activity: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    hbm_thermal_violation_status: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    low_utilization_violation_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    low_utilization_violation_activity: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    low_utilization_violation_status: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    ppt_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    ppt_violation_activity: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    ppt_violation_status: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    prochot_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    prochot_violation_activity: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    prochot_violation_status: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    socket_thermal_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    socket_thermal_violation_activity: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    socket_thermal_violation_status: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    vr_thermal_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    vr_thermal_violation_activity: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    vr_thermal_violation_status: Optional[Union[MetricThrottleVu, ValueUnit]] = None

    total_gfx_clk_below_host_limit_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    low_utilization_accumulated: Optional[Union[MetricThrottleVu, ValueUnit]] = None
    total_gfx_clk_below_host_limit_violation_status: Optional[
        Union[MetricThrottleVu, ValueUnit]
    ] = None
    total_gfx_clk_below_host_limit_violation_activity: Optional[
        Union[MetricThrottleVu, ValueUnit]
    ] = None

    na_validator = field_validator(
        "accumulation_counter",
        "gfx_clk_below_host_limit_accumulated",
        "gfx_clk_below_host_limit_power_accumulated",
        "gfx_clk_below_host_limit_power_violation_activity",
        "gfx_clk_below_host_limit_power_violation_status",
        "gfx_clk_below_host_limit_violation_activity",
        "gfx_clk_below_host_limit_violation_accumulated",
        "gfx_clk_below_host_limit_violation_status",
        "gfx_clk_below_host_limit_thermal_violation_accumulated",
        "gfx_clk_below_host_limit_thermal_violation_activity",
        "gfx_clk_below_host_limit_thermal_violation_status",
        "gfx_clk_below_host_limit_thermal_accumulated",
        "hbm_thermal_accumulated",
        "hbm_thermal_violation_activity",
        "hbm_thermal_violation_status",
        "low_utilization_violation_accumulated",
        "low_utilization_violation_activity",
        "low_utilization_violation_status",
        "ppt_accumulated",
        "ppt_violation_activity",
        "ppt_violation_status",
        "prochot_accumulated",
        "prochot_violation_activity",
        "prochot_violation_status",
        "socket_thermal_accumulated",
        "socket_thermal_violation_activity",
        "socket_thermal_violation_status",
        "vr_thermal_accumulated",
        "vr_thermal_violation_activity",
        "vr_thermal_violation_status",
        "total_gfx_clk_below_host_limit_accumulated",
        "low_utilization_accumulated",
        "total_gfx_clk_below_host_limit_violation_status",
        "total_gfx_clk_below_host_limit_violation_activity",
        mode="before",
    )(na_to_none)


class EccData(BaseModel):
    "ECC counts collected per ecc block"

    correctable_count: Optional[int] = 0
    uncorrectable_count: Optional[int] = 0
    deferred_count: Optional[int] = 0

    na_validator = field_validator(
        "correctable_count", "uncorrectable_count", "deferred_count", mode="before"
    )(na_to_none)


def _match_known_rails_case_insensitive(rail_set: frozenset[str], data: Any) -> Any:
    """Rename dict keys to their canonical-cased rail name when their upper-cased
    form matches an entry in ``rail_set`` (the known, already-uppercase rail names)."""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    for key in list(out.keys()):
        upper_key = key.upper()
        if upper_key in rail_set and upper_key not in out:
            out[upper_key] = out.pop(key)
    return out


class MetricClockRails(BaseModel):
    """Enumerated, typed view of the known ``AmdSmiMetric.clock`` rails."""

    model_config = ConfigDict(extra="allow")

    RAIL_NAMES: ClassVar[tuple[str, ...]] = (
        "GFX_0",
        "GFX_1",
        "GFX_2",
        "GFX_3",
        "GFX_4",
        "GFX_5",
        "GFX_6",
        "GFX_7",
        "MEM_0",
        "VCLK_0",
        "VCLK_1",
        "VCLK_2",
        "VCLK_3",
        "DCLK_0",
        "DCLK_1",
        "DCLK_2",
        "DCLK_3",
        "SOCCLK_0",
        "FCLK_0",
        "UCLK_AID",
        "SOCCLKS_MID",
    )
    _RAIL_SET: ClassVar[frozenset[str]] = frozenset(RAIL_NAMES)

    GFX_0: Optional[MetricClockData] = None
    GFX_1: Optional[MetricClockData] = None
    GFX_2: Optional[MetricClockData] = None
    GFX_3: Optional[MetricClockData] = None
    GFX_4: Optional[MetricClockData] = None
    GFX_5: Optional[MetricClockData] = None
    GFX_6: Optional[MetricClockData] = None
    GFX_7: Optional[MetricClockData] = None
    MEM_0: Optional[MetricClockData] = None
    VCLK_0: Optional[MetricClockData] = None
    VCLK_1: Optional[MetricClockData] = None
    VCLK_2: Optional[MetricClockData] = None
    VCLK_3: Optional[MetricClockData] = None
    DCLK_0: Optional[MetricClockData] = None
    DCLK_1: Optional[MetricClockData] = None
    DCLK_2: Optional[MetricClockData] = None
    DCLK_3: Optional[MetricClockData] = None
    SOCCLK_0: Optional[MetricClockData] = None
    FCLK_0: Optional[MetricClockData] = None
    UCLK_AID: Optional[dict[str, Optional[ValueUnit]]] = None
    SOCCLKS_MID: Optional[dict[str, Optional[ValueUnit]]] = None

    @model_validator(mode="before")
    @classmethod
    def _match_rails(cls, data: Any) -> Any:
        return _match_known_rails_case_insensitive(cls._RAIL_SET, data)

    @field_validator("UCLK_AID", "SOCCLKS_MID", mode="before")
    @classmethod
    def _coerce_submap(cls, v: Any) -> Any:
        if not isinstance(v, dict):
            return v
        return {k: coerce_value_unit_input(val) for k, val in v.items()}


class MetricGpuBoardTemperature(BaseModel):
    """Known ``gpu_board.temperature`` rails (ROCm 7.1+ ``metric`` JSON).

    Each rail is independently optional and N/A-tolerant.
    """

    model_config = ConfigDict(extra="allow")

    RAIL_NAMES: ClassVar[tuple[str, ...]] = (
        "NODE_RETIMER_X",
        "NODE_OAM_X_IBC",
        "NODE_OAM_X_IBC_2",
        "NODE_OAM_X_VDD18_VR",
        "NODE_OAM_X_04_HBM_B_VR",
        "NODE_OAM_X_04_HBM_D_VR",
        "VDDCR_VDD0",
        "VDDCR_VDD1",
        "VDDCR_VDD2",
        "VDDCR_VDD3",
        "VDDCR_SOC_A",
        "VDDCR_SOC_C",
        "VDDCR_SOCIO_A",
        "VDDCR_SOCIO_C",
        "VDD_085_HBM",
        "VDDCR_11_HBM_B",
        "VDDCR_11_HBM_D",
        "VDD_USR",
        "VDDIO_11_E32",
        "VDDIO_04_HBM_B",
        "VDDIO_04_HBM_D",
        "VDDCR_075_HBM_B",
        "VDDCR_075_HBM_D",
        "VDDIO_11_GTA_A",
        "VDDIO_11_GTA_C",
        "VDDAN_075_GTA_A",
        "VDDAN_075_GTA_C",
        "VDDCR_075_UCIE",
        "VDDIO_065_UCIEAA",
        "VDDIO_065_UCIEAM_A",
        "VDDIO_065_UCIEAM_C",
        "VDDAN_075",
    )
    _RAIL_SET: ClassVar[frozenset[str]] = frozenset(RAIL_NAMES)

    NODE_RETIMER_X: Optional[ValueUnit] = None
    NODE_OAM_X_IBC: Optional[ValueUnit] = None
    NODE_OAM_X_IBC_2: Optional[ValueUnit] = None
    NODE_OAM_X_VDD18_VR: Optional[ValueUnit] = None
    NODE_OAM_X_04_HBM_B_VR: Optional[ValueUnit] = None
    NODE_OAM_X_04_HBM_D_VR: Optional[ValueUnit] = None
    VDDCR_VDD0: Optional[ValueUnit] = None
    VDDCR_VDD1: Optional[ValueUnit] = None
    VDDCR_VDD2: Optional[ValueUnit] = None
    VDDCR_VDD3: Optional[ValueUnit] = None
    VDDCR_SOC_A: Optional[ValueUnit] = None
    VDDCR_SOC_C: Optional[ValueUnit] = None
    VDDCR_SOCIO_A: Optional[ValueUnit] = None
    VDDCR_SOCIO_C: Optional[ValueUnit] = None
    VDD_085_HBM: Optional[ValueUnit] = None
    VDDCR_11_HBM_B: Optional[ValueUnit] = None
    VDDCR_11_HBM_D: Optional[ValueUnit] = None
    VDD_USR: Optional[ValueUnit] = None
    VDDIO_11_E32: Optional[ValueUnit] = None
    VDDIO_04_HBM_B: Optional[ValueUnit] = None
    VDDIO_04_HBM_D: Optional[ValueUnit] = None
    VDDCR_075_HBM_B: Optional[ValueUnit] = None
    VDDCR_075_HBM_D: Optional[ValueUnit] = None
    VDDIO_11_GTA_A: Optional[ValueUnit] = None
    VDDIO_11_GTA_C: Optional[ValueUnit] = None
    VDDAN_075_GTA_A: Optional[ValueUnit] = None
    VDDAN_075_GTA_C: Optional[ValueUnit] = None
    VDDCR_075_UCIE: Optional[ValueUnit] = None
    VDDIO_065_UCIEAA: Optional[ValueUnit] = None
    VDDIO_065_UCIEAM_A: Optional[ValueUnit] = None
    VDDIO_065_UCIEAM_C: Optional[ValueUnit] = None
    VDDAN_075: Optional[ValueUnit] = None

    _rail_value_unit = field_validator(*RAIL_NAMES, mode="before")(coerce_value_unit_input)

    @model_validator(mode="before")
    @classmethod
    def _match_rails(cls, data: Any) -> Any:
        return _match_known_rails_case_insensitive(cls._RAIL_SET, data)


class MetricGpuBoard(BaseModel):
    model_config = ConfigDict(extra="allow")

    temperature: Optional[MetricGpuBoardTemperature] = None

    na_validator = field_validator("temperature", mode="before")(na_to_none)


class MetricBaseBoardTemperature(BaseModel):
    """Known ``base_board.temperature`` (UBB) rails (ROCm 7.1+ ``metric`` JSON)."""

    model_config = ConfigDict(extra="allow")

    RAIL_NAMES: ClassVar[tuple[str, ...]] = (
        "UBB_FPGA",
        "UBB_FRONT",
        "UBB_BACK",
        "UBB_OAM1",
        "UBB_OAM7",
        "UBB_IBC",
        "UBB_UFPGA",
        "UBB_FPGA_0V72_VR",
        "UBB_FPGA_3V3_VR",
        "OAM_0_1_HSC",
        "OAM_2_3_HSC",
        "OAM_4_5_HSC",
        "OAM_6_7_HSC",
        "OAM_0_1_2_3_3V3_VR",
        "OAM_4_5_6_7_3V3_VR",
        "IBC",
        "IBC_HSC",
        "RETIMER_0_1_0V9_VR",
        "RETIMER_2_3_0V9_VR",
        "RETIMER_4_5_0V9_VR",
        "RETIMER_6_7_0V9_VR",
        "RETIMER_0_1_2_3_1V2_VR",
        "RETIMER_4_5_6_7_1V2_VR",
    )
    _RAIL_SET: ClassVar[frozenset[str]] = frozenset(RAIL_NAMES)

    UBB_FPGA: Optional[ValueUnit] = None
    UBB_FRONT: Optional[ValueUnit] = None
    UBB_BACK: Optional[ValueUnit] = None
    UBB_OAM1: Optional[ValueUnit] = None
    UBB_OAM7: Optional[ValueUnit] = None
    UBB_IBC: Optional[ValueUnit] = None
    UBB_UFPGA: Optional[ValueUnit] = None
    UBB_FPGA_0V72_VR: Optional[ValueUnit] = None
    UBB_FPGA_3V3_VR: Optional[ValueUnit] = None
    OAM_0_1_HSC: Optional[ValueUnit] = None
    OAM_2_3_HSC: Optional[ValueUnit] = None
    OAM_4_5_HSC: Optional[ValueUnit] = None
    OAM_6_7_HSC: Optional[ValueUnit] = None
    OAM_0_1_2_3_3V3_VR: Optional[ValueUnit] = None
    OAM_4_5_6_7_3V3_VR: Optional[ValueUnit] = None
    IBC: Optional[ValueUnit] = None
    IBC_HSC: Optional[ValueUnit] = None
    RETIMER_0_1_0V9_VR: Optional[ValueUnit] = None
    RETIMER_2_3_0V9_VR: Optional[ValueUnit] = None
    RETIMER_4_5_0V9_VR: Optional[ValueUnit] = None
    RETIMER_6_7_0V9_VR: Optional[ValueUnit] = None
    RETIMER_0_1_2_3_1V2_VR: Optional[ValueUnit] = None
    RETIMER_4_5_6_7_1V2_VR: Optional[ValueUnit] = None

    _rail_value_unit = field_validator(*RAIL_NAMES, mode="before")(coerce_value_unit_input)

    @model_validator(mode="before")
    @classmethod
    def _match_rails(cls, data: Any) -> Any:
        return _match_known_rails_case_insensitive(cls._RAIL_SET, data)


class MetricBaseBoard(BaseModel):
    model_config = ConfigDict(extra="allow")

    temperature: Optional[MetricBaseBoardTemperature] = None

    na_validator = field_validator("temperature", mode="before")(na_to_none)


class AmdSmiMetric(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    gpu: int
    usage: Union[MetricUsage, str]
    power: MetricPower
    clock: dict[str, Union[MetricClockData, dict[str, Any]]]
    temperature: MetricTemperature
    pcie: MetricPcie
    ecc: MetricEccTotals
    ecc_blocks: Union[dict[str, EccData], str]
    fan: MetricFan
    voltage_curve: Optional[MetricVoltageCurve]
    perf_level: Optional[Union[str, dict]]
    xgmi_err: Optional[Union[str, dict]]
    energy: Optional[MetricEnergy]
    mem_usage: MetricMemUsage
    throttle: MetricThrottle
    gpuboard: Optional[Union[MetricGpuBoard, str]] = Field(
        default=None,
        validation_alias=AliasChoices("gpuboard", "gpu_board"),
    )
    baseboard: Optional[Union[MetricBaseBoard, str]] = Field(
        default=None,
        validation_alias=AliasChoices("baseboard", "base_board"),
    )

    na_validator = field_validator("xgmi_err", "perf_level", mode="before")(na_to_none)
    _board_dict_na = field_validator("gpuboard", "baseboard", mode="before")(na_to_none_dict)

    @field_validator("clock", mode="plain")
    @classmethod
    def _normalize_clock(cls, clock: Any) -> Any:
        return _normalize_metric_clock_map(clock)

    @computed_field
    def clock_rails(self) -> MetricClockRails:
        """Enumerated view of clock catching a dropped/renamed known rail."""
        return MetricClockRails.model_validate(self.clock or {})

    @model_validator(mode="before")
    @classmethod
    def _normalize_metric_input(cls, value: object) -> object:
        """Normalize one metric object before field validation.

        Args:
            value: Raw metric input.

        Returns:
            The input, with per-block clocks and the PCIe count alias normalized.
        """
        if isinstance(value, dict):
            return normalize_amdsmi_metric_dict(value)
        return value

    @field_validator("ecc_blocks", mode="before")
    @classmethod
    def validate_ecc_blocks(cls, value: Union[dict[str, EccData], str]) -> dict[str, EccData]:
        """Validate the ecc_blocks field."""
        if isinstance(value, str):
            # If it's a string, we assume it's NA_STR and return an empty dict
            return {}
        return value

    @field_validator("energy", mode="before")
    @classmethod
    def validate_energy(cls, value: Optional[Any]) -> Optional[MetricEnergy]:
        """Validate the energy field."""
        if value == NA_STR or value is None:
            return None
        return value


### LINK DATA ###


class LinkStatusTable(Enum):
    UP = "U"
    DOWN = "D"
    DISABLED = "X"
    SELF = "SELF"
    NA = NA_STR


class BiDirectionalTable(Enum):
    SELF = "SELF"
    TRUE = "T"


class DmaTable(Enum):
    SELF = "SELF"
    TRUE = "T"


class AtomicsTable(Enum):
    SELF = "SELF"
    TRUE = "64,32"
    THIRTY_TWO = "32"
    SIXTY_FOUR = "64"


class LinkTypes(Enum):
    XGMI = "XGMI"
    PCIE = "PCIE"
    SELF = "SELF"


class AccessTable(Enum):
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"


# XGMI


class XgmiLink(BaseModel):
    gpu: int
    bdf: str
    read: Optional[ValueUnit]
    write: Optional[ValueUnit]
    na_validator = field_validator("read", "write", mode="before")(na_to_none)


class XgmiLinkMetrics(BaseModel):
    bit_rate: Optional[ValueUnit]
    max_bandwidth: Optional[ValueUnit]
    link_type: str
    links: list[XgmiLink]
    na_validator = field_validator("max_bandwidth", "bit_rate", mode="before")(na_to_none)


class XgmiMetrics(BaseModel):
    gpu: int
    bdf: str
    link_metrics: XgmiLinkMetrics


class XgmiLinks(BaseModel):
    gpu: int
    bdf: str
    link_status: list[LinkStatusTable]


class CoherentTable(Enum):
    COHERANT = "C"
    NON_COHERANT = "NC"
    SELF = "SELF"


# TOPO


class TopoLink(BaseModel):
    gpu: int
    bdf: str
    weight: int
    link_status: AccessTable
    link_type: LinkTypes
    num_hops: int
    bandwidth: str
    # The below fields are sometimes missing, so we use Optional
    coherent: Optional[CoherentTable] = None
    atomics: Optional[AtomicsTable] = None
    dma: Optional[DmaTable] = None
    bi_dir: Optional[BiDirectionalTable] = None

    @computed_field
    def bandwidth_from(self) -> Optional[int]:
        """Get the bandwidth from the link."""
        bw_split = self.bandwidth.split("-")
        if len(bw_split) == 2:
            return int(bw_split[0])
        else:
            # If the bandwidth is not in the expected format, return None
            return None

    @computed_field
    def bandwidth_to(self) -> Optional[int]:
        """Get the bandwidth to the link."""
        bw_split = self.bandwidth.split("-")
        if len(bw_split) == 2:
            return int(bw_split[1])
        else:
            # If the bandwidth is not in the expected format, return None
            return None


class Topo(BaseModel):
    gpu: int
    bdf: str
    links: list[TopoLink]


# FABRIC


class FabricInfo(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    bdf: Optional[str] = None
    version: Optional[int] = None
    accelerator_id: Optional[int] = None
    fabric_type: Optional[str] = None
    bandwidth: Optional[ValueUnit] = None
    latency: Optional[ValueUnit] = None
    ppod_id: Optional[str] = None
    ppod_size: Optional[int] = None
    vpod_id: Optional[int] = None
    vpod_size: Optional[int] = None
    local_accelerators: Optional[Union[str, list[str]]] = None
    local_active_accelerators: Optional[list[str]] = None
    addr_mode: Optional[str] = None
    accel_state: Optional[str] = None

    na_validator = field_validator(
        "bdf",
        "version",
        "accelerator_id",
        "fabric_type",
        "ppod_id",
        "ppod_size",
        "vpod_id",
        "vpod_size",
        "local_accelerators",
        "local_active_accelerators",
        "addr_mode",
        "accel_state",
        mode="before",
    )(na_to_none)

    value_unit_validator = field_validator("bandwidth", "latency", mode="before")(
        coerce_value_unit_input
    )


class Fabric(BaseModel):
    """Per GPU fabric data from ``amd-smi fabric``.

    ``fabric_telemetry`` is intentionally not collected for now as it is very large.
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    gpu: int
    bdf: Optional[str] = None
    fabric_info: Optional[FabricInfo] = None

    na_validator = field_validator("bdf", "fabric_info", mode="before")(na_to_none)


# NODE


class NodePowerManagement(BaseModel):
    """``node[].node.power_management`` (NODE_TOTAL_POWER)."""

    model_config = ConfigDict(extra="allow")

    limit: Optional[ValueUnit] = None
    status: Optional[str] = None
    threshold: Optional[ValueUnit] = None

    na_validator = field_validator("status", mode="before")(na_to_none)
    _value_unit = field_validator("limit", "threshold", mode="before")(coerce_value_unit_input)


class NodeGtt(BaseModel):
    """``node[].node.gtt`` (GTT_SIZE). Plain numbers, not value+unit dicts."""

    model_config = ConfigDict(extra="allow")

    size_gb: Optional[float] = None
    size_pages: Optional[float] = None

    na_validator = field_validator("size_gb", "size_pages", mode="before")(na_to_none)


class NodeBaseBoard(BaseModel):
    """``node[].node.base_board`` (named chassis temperature sensors)."""

    model_config = ConfigDict(extra="allow")

    temperature: dict[str, ValueUnit] = Field(default_factory=dict)

    _value_unit = field_validator("temperature", mode="before")(
        lambda v: (
            {k: coerce_value_unit_input(val) for k, val in v.items()} if isinstance(v, dict) else v
        )
    )


class NodeData(BaseModel):
    model_config = ConfigDict(extra="allow")

    power_management: Optional[NodePowerManagement] = None
    base_board: Optional[NodeBaseBoard] = None
    gtt: Optional[NodeGtt] = None


class NodeInfo(BaseModel):
    """One entry from ``amd-smi node --json``: a top-level array of
    ``{"node": {...}}`` objects."""

    model_config = ConfigDict(extra="allow")

    node: Optional[NodeData] = None


# CPU / CORE


class CoreMetric(BaseModel):
    """Per-core data from ``amd-smi metric --core all --json``."""

    model_config = ConfigDict(extra="allow")

    core: int
    boost_limit: Optional[ValueUnit] = None
    curr_active_freq_core_limit: Optional[ValueUnit] = None
    core_energy: Optional[ValueUnit] = None
    ccd_power: Optional[ValueUnit] = None
    floor_limit: Optional[ValueUnit] = None
    eff_floor_limit: Optional[ValueUnit] = None

    _value_unit = field_validator(
        "boost_limit",
        "curr_active_freq_core_limit",
        "core_energy",
        "ccd_power",
        "floor_limit",
        "eff_floor_limit",
        mode="before",
    )(coerce_value_unit_input)


class CpuMetricPower(BaseModel):
    """``power_metrics`` group; JSON keys have literal spaces, not underscores."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    socket_power: Optional[ValueUnit] = Field(default=None, alias="socket power")
    socket_power_limit: Optional[ValueUnit] = Field(default=None, alias="socket power limit")
    socket_max_power_limit: Optional[ValueUnit] = Field(
        default=None, alias="socket max power limit"
    )

    _value_unit = field_validator(
        "socket_power", "socket_power_limit", "socket_max_power_limit", mode="before"
    )(coerce_value_unit_input)


class CpuMetricProchot(BaseModel):
    model_config = ConfigDict(extra="allow")

    prochot_status: Optional[int] = None


class CpuMetricFreqFclkMemclk(BaseModel):
    model_config = ConfigDict(extra="allow")

    fclk: Optional[ValueUnit] = None
    mclk: Optional[ValueUnit] = None

    _value_unit = field_validator("fclk", "mclk", mode="before")(coerce_value_unit_input)


class CpuMetricFreqActiveLimit(BaseModel):
    model_config = ConfigDict(extra="allow")

    freq: Optional[ValueUnit] = None
    freq_src: Optional[str] = None

    _value_unit = field_validator("freq", mode="before")(coerce_value_unit_input)


class CpuMetricFreqRange(BaseModel):
    model_config = ConfigDict(extra="allow")

    max_socket_freq: Optional[ValueUnit] = None
    min_socket_freq: Optional[ValueUnit] = None

    _value_unit = field_validator("max_socket_freq", "min_socket_freq", mode="before")(
        coerce_value_unit_input
    )


class CpuMetricFreq(BaseModel):
    """``freq_metrics`` group"""

    model_config = ConfigDict(extra="allow")

    fclkmemclk: Optional[CpuMetricFreqFclkMemclk] = None
    cclkfreqlimit: Optional[ValueUnit] = None
    soc_current_active_freq_limit: Optional[CpuMetricFreqActiveLimit] = None
    soc_freq_range: Optional[CpuMetricFreqRange] = None

    _value_unit = field_validator("cclkfreqlimit", mode="before")(coerce_value_unit_input)


class CpuMetricC0Residency(BaseModel):
    model_config = ConfigDict(extra="allow")

    residency: Optional[ValueUnit] = None

    _value_unit = field_validator("residency", mode="before")(coerce_value_unit_input)


class CpuMetricSviTelemetry(BaseModel):
    model_config = ConfigDict(extra="allow")

    power: Optional[ValueUnit] = None

    _value_unit = field_validator("power", mode="before")(coerce_value_unit_input)


class CpuMetricPwrEffMode(BaseModel):
    model_config = ConfigDict(extra="allow")

    mode: Optional[str] = None


class CpuMetricVersion(BaseModel):
    model_config = ConfigDict(extra="allow")

    version: Optional[int] = None


class CpuMetricTable(BaseModel):
    model_config = ConfigDict(extra="allow")

    cpu_family: Optional[int] = None
    cpu_model: Optional[int] = None
    response: Optional[ValueUnit] = None

    _value_unit = field_validator("response", mode="before")(coerce_value_unit_input)


class CpuMetricSocketEnergy(BaseModel):
    model_config = ConfigDict(extra="allow")

    response: Optional[ValueUnit] = None

    _value_unit = field_validator("response", mode="before")(coerce_value_unit_input)


class CpuMetricDdrBandwidthResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    ddr_bw_max_bw: Optional[ValueUnit] = None
    ddr_bw_utilized_bw: Optional[ValueUnit] = None
    ddr_bw_utilized_pct: Optional[ValueUnit] = None

    _value_unit = field_validator(
        "ddr_bw_max_bw", "ddr_bw_utilized_bw", "ddr_bw_utilized_pct", mode="before"
    )(coerce_value_unit_input)


class CpuMetricDdrBandwidth(BaseModel):
    """``ddr_bandwidth`` nests its payload one level deeper than the other
    ``response``-wrapped groups"""

    model_config = ConfigDict(extra="allow")

    response: Optional[CpuMetricDdrBandwidthResponse] = None

    na_validator = field_validator("response", mode="before")(na_to_none)


class CpuMetricCpuTemp(BaseModel):
    model_config = ConfigDict(extra="allow")

    response: Optional[ValueUnit] = None

    _value_unit = field_validator("response", mode="before")(coerce_value_unit_input)


class CpuMetricXgmiPstateRange(BaseModel):
    model_config = ConfigDict(extra="allow")

    min_pstate: Optional[int] = None
    max_pstate: Optional[int] = None

    na_validator = field_validator("min_pstate", "max_pstate", mode="before")(na_to_none)


class CpuMetricEnabledCommands(BaseModel):
    model_config = ConfigDict(extra="allow")

    READ_ENABLED_COMMANDS_BITMASK0: Optional[Union[int, str]] = None
    READ_ENABLED_COMMANDS_BITMASK1: Optional[Union[int, str]] = None
    READ_ENABLED_COMMANDS_BITMASK2: Optional[Union[int, str]] = None
    WRITE_ENABLED_COMMANDS_BITMASK0: Optional[Union[int, str]] = None
    WRITE_ENABLED_COMMANDS_BITMASK1: Optional[Union[int, str]] = None
    WRITE_ENABLED_COMMANDS_BITMASK2: Optional[Union[int, str]] = None

    na_validator = field_validator(
        "READ_ENABLED_COMMANDS_BITMASK0",
        "READ_ENABLED_COMMANDS_BITMASK1",
        "READ_ENABLED_COMMANDS_BITMASK2",
        "WRITE_ENABLED_COMMANDS_BITMASK0",
        "WRITE_ENABLED_COMMANDS_BITMASK1",
        "WRITE_ENABLED_COMMANDS_BITMASK2",
        mode="before",
    )(na_to_none)


class CpuMetric(BaseModel):
    """Per-CPU-socket data from ``amd-smi metric --cpu all --json``."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    cpu: int
    power_metrics: Optional[CpuMetricPower] = None
    prochot: Optional[CpuMetricProchot] = None
    freq_metrics: Optional[CpuMetricFreq] = None
    c0_residency: Optional[CpuMetricC0Residency] = None
    svi_telemetry_all_rails: Optional[CpuMetricSviTelemetry] = None
    pwr_eff_mode: Optional[CpuMetricPwrEffMode] = None
    metric_version: Optional[CpuMetricVersion] = None
    metrics_table: Optional[CpuMetricTable] = None
    socket_energy: Optional[CpuMetricSocketEnergy] = None
    ddr_bandwidth: Optional[CpuMetricDdrBandwidth] = None
    cpu_temp: Optional[CpuMetricCpuTemp] = None
    xgmi_pstate_range: Optional[CpuMetricXgmiPstateRange] = None
    railisofreq_policy: Optional[ValueUnit] = None
    dfcstate_ctrl: Optional[ValueUnit] = None
    pc6_enable: Optional[ValueUnit] = None
    cc6_enable: Optional[ValueUnit] = None
    tdelta: Optional[ValueUnit] = None
    enabled_commands: Optional[CpuMetricEnabledCommands] = None
    sdps_limit: Optional[ValueUnit] = None

    _value_unit = field_validator(
        "railisofreq_policy",
        "dfcstate_ctrl",
        "pc6_enable",
        "cc6_enable",
        "tdelta",
        "sdps_limit",
        mode="before",
    )(coerce_value_unit_input)


class CpuDimmPowConsumption(BaseModel):
    """Per-DIMM data from ``amd-smi metric --cpu-dimm-pow-consumption DIMM_ADDR --json``.

    ``dimm_addr`` is the address the collector queried with, not the (unreliable) echoed value.
    """

    model_config = ConfigDict(extra="allow")

    cpu: int
    dimm_addr: int
    dimm_power_consumed: Optional[ValueUnit] = None
    dimm_power_update_rate: Optional[ValueUnit] = None

    _value_unit = field_validator("dimm_power_consumed", "dimm_power_update_rate", mode="before")(
        coerce_value_unit_input
    )


class CpuDimmThermalSensor(BaseModel):
    """Per-DIMM data from ``amd-smi metric --cpu-dimm-thermal-sensor DIMM_ADDR --json``."""

    model_config = ConfigDict(extra="allow")

    cpu: int
    dimm_addr: int
    dimm_thermal_sensor_value: Optional[int] = None
    dimm_thermal_update_rate: Optional[ValueUnit] = None
    dimm_thermal_temperature: Optional[ValueUnit] = None

    na_validator = field_validator("dimm_thermal_sensor_value", mode="before")(na_to_none)
    _value_unit = field_validator("dimm_thermal_update_rate", mode="before")(
        coerce_value_unit_input
    )
    _temperature_value_unit = field_validator("dimm_thermal_temperature", mode="before")(
        coerce_spaced_unit_value_unit_input
    )


class CpuDimmTempRangeRate(BaseModel):
    """Per-DIMM data from ``amd-smi metric --cpu-dimm-temp-range-rate DIMM_ADDR --json``."""

    model_config = ConfigDict(extra="allow")

    cpu: int
    dimm_addr: int
    dimm_temperature_range: Optional[int] = None
    dimm_refresh_rate: Optional[int] = None

    na_validator = field_validator("dimm_temperature_range", "dimm_refresh_rate", mode="before")(
        na_to_none
    )


class CpuSvi3VrControllerTemp(BaseModel):
    """Per-rail data from ``amd-smi metric --cpu-svi3-vr-controller-temp TYPE [RAIL_INDEX] --json``.

    ``rail_type``/``rail_index`` are the arguments the collector queried with
    (0=HottestRail/1=IndividualRail; rail 0-4 maps to VDDCR_CPU0, VDDCR_CPU1,
    VDDCR_SOC, VDDIO, VDDIO_MEM_S3).
    """

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    cpu: int
    rail_type: int
    rail_index: Optional[int] = None
    rail_selection: Optional[str] = Field(default=None, alias="RAIL_SELECTION")
    reported_rail_index: Optional[int] = Field(default=None, alias="RAIL_INDEX")
    temperature: Optional[ValueUnit] = Field(default=None, alias="TEMPERATURE")

    na_validator = field_validator("rail_selection", "reported_rail_index", mode="before")(
        na_to_none
    )
    _value_unit = field_validator("temperature", mode="before")(coerce_value_unit_input)


class CpuXgmiBandwidth(BaseModel):
    """Per-link data from ``amd-smi metric --cpu-xgmi-bandwidth XGMI_BW LINKID_NAME --json``."""

    model_config = ConfigDict(extra="allow")

    cpu: int
    xgmi_bw: int
    link_id: str
    band_width: Optional[ValueUnit] = None

    _value_unit = field_validator("band_width", mode="before")(coerce_value_unit_input)


class CpuIoBandwidth(BaseModel):
    """Per-link data from ``amd-smi metric --cpu-io-bandwidth IO_BW LINKID_NAME --json``."""

    model_config = ConfigDict(extra="allow")

    cpu: int
    io_bw: int
    link_id: str
    band_width: Optional[ValueUnit] = None

    _value_unit = field_validator("band_width", mode="before")(coerce_value_unit_input)


class CpuLclkDpmLevel(BaseModel):
    """Per-NBIO data from ``amd-smi metric --cpu-lclk-dpm-level NBIOID --json``."""

    model_config = ConfigDict(extra="allow")

    cpu: int
    nbio_id: int
    nbio_min_dpm_level: Optional[int] = None
    nbio_max_dpm_level: Optional[int] = None

    na_validator = field_validator("nbio_min_dpm_level", "nbio_max_dpm_level", mode="before")(
        na_to_none
    )


class AmdSmiAnalysisRef(BaseModel):
    """Collector-filled summary for reference config"""

    gpu_processes_max: Optional[int] = None
    max_power_w: Optional[int] = None
    amdgpu_drv_version: Optional[str] = None
    mem_part_mode: Optional[str] = None
    compute_part_mode: Optional[str] = None
    firmware_versions: Optional[dict[str, str]] = None
    pldm_version: Optional[str] = None
    ep_vendor_id: Optional[str] = None
    ep_subvendor_id: Optional[str] = None
    ep_device_id: Optional[str] = None
    ep_subsystem_id: Optional[str] = None
    ep_market_name: Optional[str] = None
    xgmi_rates: Optional[list[float]] = None


class AmdSmiDataModel(DataModel):
    """Data model for amd-smi data.

    Optionals are used to allow for the data to be missing,
    This makes the data class more flexible for the analyzer
    which consumes only the required data. If any more data is
    required for the analyzer then they should not be set to
    default.
    """

    model_config = ConfigDict(
        str_min_length=1,
        str_strip_whitespace=True,
        populate_by_name=True,
    )

    version: Optional[AmdSmiVersion] = None
    gpu_list: Optional[list[AmdSmiListItem]] = Field(default_factory=list)
    partition: Optional[Partition] = None
    process: Optional[list[Processes]] = Field(default_factory=list)
    topology: Optional[list[Topo]] = Field(default_factory=list)
    firmware: Optional[list[Fw]] = Field(default_factory=list)
    bad_pages: Optional[list[BadPages]] = Field(default_factory=list)
    static: Optional[list[AmdSmiStatic]] = Field(default_factory=list)
    metric: Optional[list[AmdSmiMetric]] = Field(default_factory=list)
    xgmi_metric: Optional[list[XgmiMetrics]] = Field(default_factory=list)
    xgmi_link: Optional[list[XgmiLinks]] = Field(default_factory=list)
    fabric: Optional[list[Fabric]] = Field(default_factory=list)
    node: Optional[list[NodeInfo]] = Field(default_factory=list)
    cpu_metric: Optional[list[CpuMetric]] = Field(default_factory=list)
    core_metric: Optional[list[CoreMetric]] = Field(default_factory=list)
    cpu_dimm_pow_consumption: Optional[list[CpuDimmPowConsumption]] = Field(default_factory=list)
    cpu_dimm_thermal_sensor: Optional[list[CpuDimmThermalSensor]] = Field(default_factory=list)
    cpu_dimm_temp_range_rate: Optional[list[CpuDimmTempRangeRate]] = Field(default_factory=list)
    cpu_svi3_vr_controller_temp: Optional[list[CpuSvi3VrControllerTemp]] = Field(
        default_factory=list
    )
    cpu_xgmi_bandwidth: Optional[list[CpuXgmiBandwidth]] = Field(default_factory=list)
    cpu_io_bandwidth: Optional[list[CpuIoBandwidth]] = Field(default_factory=list)
    cpu_lclk_dpm_level: Optional[list[CpuLclkDpmLevel]] = Field(default_factory=list)
    cper_data: Optional[list[FileModel]] = Field(default_factory=list)
    cper_afids: dict[str, int] = Field(default_factory=dict)

    analysis_firmware_ids: Optional[list[str]] = Field(
        default=None,
        description="fw_id values used when snapshotting firmware_versions into analysis_ref.",
    )

    analysis_ref: Optional[AmdSmiAnalysisRef] = None

    def get_list(self, gpu: int) -> Optional[AmdSmiListItem]:
        """Get the gpu list item for the given gpu id."""
        if self.gpu_list is None:
            return None
        for item in self.gpu_list:
            if item.gpu == gpu:
                return item
        return None

    def get_process(self, gpu: int) -> Optional[Processes]:
        """Get the process data for the given gpu id."""
        if self.process is None:
            return None
        for item in self.process:
            if item.gpu == gpu:
                return item
        return None

    def get_firmware(self, gpu: int) -> Optional[Fw]:
        """Get the firmware data for the given gpu id."""
        if self.firmware is None:
            return None
        for item in self.firmware:
            if item.gpu == gpu:
                return item
        return None

    def get_static(self, gpu: int) -> Optional[AmdSmiStatic]:
        """Get the static data for the given gpu id."""
        if self.static is None:
            return None
        for item in self.static:
            if item.gpu == gpu:
                return item
        return None

    def get_bad_pages(self, gpu: int) -> Optional[BadPages]:
        """Get the bad pages data for the given gpu id."""
        if self.bad_pages is None:
            return None
        for item in self.bad_pages:
            if item.gpu == gpu:
                return item
        return None

    def get_fabric(self, gpu: int) -> Optional[Fabric]:
        """Get the fabric data for the given gpu id."""
        if self.fabric is None:
            return None
        for item in self.fabric:
            if item.gpu == gpu:
                return item
        return None

    def _sorted_static_gpus(self) -> list[AmdSmiStatic]:
        return sorted(self.static or [], key=lambda s: s.gpu)

    @property
    def ref_gpu_processes_max(self) -> Optional[int]:
        """Max process-list length across GPUs (for analysis reference snapshot)."""
        proc = self.process
        if not proc:
            return None
        counts: list[int] = []
        for p in proc:
            if not p.process_list:
                continue
            if isinstance(p.process_list[0].process_info, str):
                continue
            counts.append(len(p.process_list))
        return max(counts) if counts else None

    @property
    def ref_max_power_w(self) -> Optional[int]:
        """First available max power limit (W) from static data, lowest GPU index first."""
        for gpu in self._sorted_static_gpus():
            lim = gpu.limit
            if lim is None:
                continue
            max_power = lim.resolved_max_power()
            if max_power is None or max_power.value is None:
                continue
            try:
                return int(float(max_power.value))
            except (TypeError, ValueError):
                continue
        return None

    @property
    def ref_amdgpu_drv_version(self) -> Optional[str]:
        """Driver version from the lowest-index GPU with static data."""
        for gpu in self._sorted_static_gpus():
            if gpu.driver and gpu.driver.version:
                return gpu.driver.version
        return None

    @property
    def ref_mem_part_mode(self) -> Optional[str]:
        if self.partition is None:
            return None
        mps = self.partition.memory_partition
        if not mps:
            return None
        return sorted(mps, key=lambda p: p.gpu_id)[0].partition_type

    @property
    def ref_compute_part_mode(self) -> Optional[str]:
        if self.partition is None:
            return None
        cps = self.partition.compute_partition
        if not cps:
            return None
        return sorted(cps, key=lambda p: p.gpu_id)[0].partition_type

    @property
    def ref_firmware_versions(self) -> Optional[dict[str, str]]:
        ids = (
            list(self.analysis_firmware_ids)
            if self.analysis_firmware_ids is not None
            else list(_DEFAULT_ANALYSIS_FW_IDS)
        )
        return _first_observed_fw_versions(self.firmware, ids) or None

    @property
    def ref_pldm_version(self) -> Optional[str]:
        fw = self.ref_firmware_versions
        return fw.get("PLDM_BUNDLE") if fw else None

    @property
    def ref_ep_vendor_id(self) -> Optional[str]:
        ss = self._sorted_static_gpus()
        return ss[0].asic.vendor_id if ss else None

    @property
    def ref_ep_subvendor_id(self) -> Optional[str]:
        ss = self._sorted_static_gpus()
        return ss[0].asic.subvendor_id if ss else None

    @property
    def ref_ep_device_id(self) -> Optional[str]:
        ss = self._sorted_static_gpus()
        return ss[0].asic.device_id if ss else None

    @property
    def ref_ep_subsystem_id(self) -> Optional[str]:
        ss = self._sorted_static_gpus()
        return ss[0].asic.subsystem_id if ss else None

    @property
    def ref_ep_market_name(self) -> Optional[str]:
        ss = self._sorted_static_gpus()
        return ss[0].asic.market_name if ss else None

    @property
    def ref_xgmi_rates(self) -> Optional[list[float]]:
        xm = self.xgmi_metric
        if not xm:
            return None
        rates: set[float] = set()
        for m in xm:
            br = m.link_metrics.bit_rate
            if br is None or br.value is None:
                continue
            try:
                rates.add(float(br.value))
            except (TypeError, ValueError):
                continue
        return sorted(rates) if rates else None

    def build_analysis_ref(self) -> AmdSmiAnalysisRef:
        """Build ``AmdSmiAnalysisRef`` from current field values"""
        return AmdSmiAnalysisRef(
            gpu_processes_max=self.ref_gpu_processes_max,
            max_power_w=self.ref_max_power_w,
            amdgpu_drv_version=self.ref_amdgpu_drv_version,
            mem_part_mode=self.ref_mem_part_mode,
            compute_part_mode=self.ref_compute_part_mode,
            firmware_versions=self.ref_firmware_versions,
            pldm_version=self.ref_pldm_version,
            ep_vendor_id=self.ref_ep_vendor_id,
            ep_subvendor_id=self.ref_ep_subvendor_id,
            ep_device_id=self.ref_ep_device_id,
            ep_subsystem_id=self.ref_ep_subsystem_id,
            ep_market_name=self.ref_ep_market_name,
            xgmi_rates=self.ref_xgmi_rates,
        )


_DEFAULT_ANALYSIS_FW_IDS: tuple[str, ...] = ("PLDM_BUNDLE",)


def _first_observed_fw_versions(firmware: Optional[list[Fw]], fw_ids: list[str]) -> dict[str, str]:
    """For each ``fw_id``, take the version from the lowest GPU index that reports it."""
    out: dict[str, str] = {}
    if not firmware or not fw_ids:
        return out
    need = set(fw_ids)
    for fw in sorted(firmware, key=lambda f: f.gpu):
        if isinstance(fw.fw_list, str):
            continue
        for item in fw.fw_list:
            if item.fw_id in need and item.fw_id not in out:
                out[item.fw_id] = item.fw_version
                need.discard(item.fw_id)
        if not need:
            break
    return out

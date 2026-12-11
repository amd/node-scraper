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
import re
from tarfile import TarFile
from typing import Any, Dict, List, Optional, TypeVar, Union

from pydantic import BaseModel, ValidationError

from nodescraper.base.inbandcollectortask import InBandDataCollector
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus, OSFamily
from nodescraper.models import TaskResult
from nodescraper.models.datamodel import FileModel
from nodescraper.plugins.inband.amdsmi.amdsmidata import (
    AmdSmiDataModel,
    AmdSmiListItem,
    AmdSmiMetric,
    AmdSmiStatic,
    AmdSmiVersion,
    BadPages,
    CoreMetric,
    CpuDimmPowConsumption,
    CpuDimmTempRangeRate,
    CpuDimmThermalSensor,
    CpuIoBandwidth,
    CpuLclkDpmLevel,
    CpuMetric,
    CpuSvi3VrControllerTemp,
    CpuXgmiBandwidth,
    EccState,
    Fabric,
    Fw,
    FwListItem,
    NodeInfo,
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
    StaticCacheInfoItem,
    StaticClockData,
    StaticDriver,
    StaticFrequencyLevels,
    StaticLimit,
    StaticNuma,
    StaticPolicy,
    StaticRas,
    StaticSocPstate,
    StaticVbios,
    StaticVram,
    StaticXgmiPlpd,
    Topo,
    ValueUnit,
    XgmiLinks,
    XgmiMetrics,
    normalize_amdsmi_metric_dict,
    normalize_static_limit_dict,
)
from nodescraper.plugins.inband.amdsmi.collector_args import AmdSmiCollectorArgs
from nodescraper.utils import get_exception_traceback, shell_quote

T = TypeVar("T", bound=BaseModel)

_AFID_ABSENT = {"-", "n/a", "na"}
# First integer in the AFID column. The file name can contain digits.
_AFID_VALUE_RE = re.compile(r"\d+")


def _parse_afid_output(output: str) -> Optional[int]:
    """Return the AFID from amd-smi output, or None when the value is absent.

    Args:
        output: stdout from ras --afid --cper-file.

    Returns:
        The AFID integer, or None for a dash or N/A.
    """
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        raise ValueError("empty AFID output")
    header_index = next(
        (index for index, line in enumerate(lines) if line.lower().startswith("file_name")),
        None,
    )
    if header_index is None:
        data_line = lines[0]
    elif header_index + 1 >= len(lines):
        raise ValueError("AFID table has no data row")
    else:
        data_line = lines[header_index + 1]
    tokens = data_line.split()
    cell = tokens[0] if len(tokens) == 1 else " ".join(tokens[1:])
    if cell.lower() in _AFID_ABSENT:
        return None
    match = _AFID_VALUE_RE.search(cell)
    if match is None:
        raise ValueError(f"no AFID in {cell!r}")
    return int(match.group(0))


class AmdSmiCollector(InBandDataCollector[AmdSmiDataModel, AmdSmiCollectorArgs]):
    """Class for collection of inband tool amd-smi data."""

    AMD_SMI_EXE = "amd-smi"

    AMD_SMI_FALLBACK_PATHS: tuple[str, ...] = (
        "/opt/rocm/bin/amd-smi",
        "/opt/rocm-*/bin/amd-smi",
        "/usr/local/bin/amd-smi",
    )

    SUPPORTED_OS_FAMILY: set[OSFamily] = {OSFamily.LINUX}

    DATA_MODEL = AmdSmiDataModel

    CMD_VERSION = "version"
    CMD_LIST = "list"
    CMD_PROCESS = "process"
    CMD_PARTITION = "partition"
    CMD_FIRMWARE = "firmware"
    CMD_STATIC = "static -g all"
    CMD_STATIC_GPU = "static -g {gpu_id}"
    CMD_TOPOLOGY = "topology"
    CMD_METRIC = "metric -g all"
    CMD_BAD_PAGES = "bad-pages"
    CMD_XGMI_METRIC = "xgmi -m"
    CMD_XGMI_LINK = "xgmi -l"
    CMD_RAS = "ras --cper --folder={folder}"
    CMD_RAS_AFID = "ras --afid --cper-file {cper_file}"
    CMD_FABRIC = "fabric"
    CMD_NODE = "node"
    CMD_METRIC_CPU = "metric --cpu all"
    CMD_METRIC_CORE = "metric --core all"
    CMD_CPU_DIMM_POW = "metric --cpu-dimm-pow-consumption {dimm_addr}"
    CMD_CPU_DIMM_THERMAL = "metric --cpu-dimm-thermal-sensor {dimm_addr}"
    CMD_CPU_DIMM_TEMP_RANGE_RATE = "metric --cpu-dimm-temp-range-rate {dimm_addr}"
    CMD_CPU_SVI3_HOTTEST = "metric --cpu-svi3-vr-controller-temp 0"
    CMD_CPU_SVI3_RAIL = "metric --cpu-svi3-vr-controller-temp 1 {rail_index}"
    CMD_CPU_XGMI_BANDWIDTH = "metric --cpu-xgmi-bandwidth {bw} {link_id}"
    CMD_CPU_IO_BANDWIDTH = "metric --cpu-io-bandwidth {bw} {link_id}"
    CMD_CPU_LCLK_DPM_LEVEL = "metric --cpu-lclk-dpm-level {nbio_id}"
    CPU_LINK_ID_CANDIDATES: tuple[str, ...] = (
        "P2",
        "P3",
        "G0",
        "G1",
        "G2",
        "G3",
        "G4",
        "G5",
        "G6",
        "G7",
    )
    CPU_XGMI_BW_VALUES: tuple[int, ...] = (1, 2, 4)
    CPU_IO_BW_VALUES: tuple[int, ...] = (1,)
    CPU_SVI3_RAIL_CANDIDATES: tuple[int, ...] = (0, 1, 2, 3, 4)
    MAX_DIMM_ADDR = 24
    MAX_NBIO_ID = 8
    CPU_SEQUENTIAL_NA_GRACE = 2

    def _check_amdsmi_installed(self) -> bool:
        """Check if amd-smi is installed

        When amd-smi is not on PATH, AMD_SMI_FALLBACK_PATHS is searched and AMD_SMI_EXE is
        rebound on this instance to the resolved absolute path.

        Returns:
            bool: True if amd-smi is installed, False otherwise
        """
        cmd_ret = self._run_sut_cmd("which amd-smi")
        if cmd_ret.exit_code == 0 and "no amd-smi in" not in cmd_ret.stdout:
            return True

        # Some images omit /opt/rocm/bin from the non-interactive SSH PATH; left unquoted so
        # the shell expands the versioned-install glob.
        search_paths = " ".join(self.AMD_SMI_FALLBACK_PATHS)
        cmd_ret = self._run_sut_cmd(f'for p in {search_paths}; do command -v "$p" && break; done')
        resolved = cmd_ret.stdout.strip().splitlines()
        if not resolved:
            return False

        self.AMD_SMI_EXE = resolved[0].strip()
        return True

    def _run_amd_smi(self, cmd: str) -> Optional[str]:
        """Run amd-smi command

        Args:
            cmd (str): command arguments to pass to amd-smi

        Returns:
            Optional[str]: stdout from command or None on error
        """
        cmd_ret = self._run_sut_cmd(f"{self.AMD_SMI_EXE} {cmd}")

        # Check for known warnings and errors that can be handled
        is_group_warning = (
            "User is missing the following required groups" in cmd_ret.stderr
            or "User is missing the following required groups" in cmd_ret.stdout
        )

        # Check for known amd-smi internal errors
        is_amdsmi_internal_error = any(
            pattern in cmd_ret.stderr for pattern in ["KeyError:", "AttributeError:", "IndexError:"]
        )

        # Log warning if user is missing group
        if cmd_ret.stderr != "" or cmd_ret.exit_code != 0:
            if is_amdsmi_internal_error:
                self._log_event(
                    category=EventCategory.SW_DRIVER,
                    description="amd-smi internal error detected",
                    data={
                        "command": cmd,
                        "exit_code": cmd_ret.exit_code,
                        "stderr": cmd_ret.stderr,
                        "stdout": cmd_ret.stdout,
                    },
                    priority=EventPriority.WARNING,
                    console_log=True,
                )
                return None
            elif not is_group_warning:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Error running amd-smi command",
                    data={
                        "command": cmd,
                        "exit_code": cmd_ret.exit_code,
                        "stderr": cmd_ret.stderr,
                        "stdout": cmd_ret.stdout,
                    },
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
                return None
            else:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="amd-smi warning (continuing): User missing required groups",
                    data={
                        "command": cmd,
                        "warning": cmd_ret.stderr or cmd_ret.stdout,
                    },
                    priority=EventPriority.WARNING,
                    console_log=False,
                )

        stdout = cmd_ret.stdout
        if is_group_warning and stdout:
            lines = stdout.split("\n")
            cleaned_lines = [
                line
                for line in lines
                if not any(
                    warn in line
                    for warn in [
                        "RuntimeError:",
                        "WARNING: User is missing",
                        "Please add user to these groups",
                    ]
                )
            ]
            stdout = "\n".join(cleaned_lines).strip()

        return stdout

    @staticmethod
    def _back_to_back_json_list_loader(cmd_data: str) -> Union[dict, list[dict]]:
        """Load back-to-back JSON arrays from amd-smi output, e.g. the GPU list followed by
        the AI-NIC list: ``[json_data_1...]\\n[json_data_2...]``.

        Each illegal ``][`` (with any whitespace between) is replaced by ``],[`` and the
        output wrapped in ``[...]``, giving a list with one entry per document.
        """

        cmd_data_fixed = "[" + re.sub(r"\]\s*\[", "],[", cmd_data.strip()) + "]"

        return json.loads(cmd_data_fixed)

    @staticmethod
    def _remove_extra_characters_from_json(cmd_ret: str) -> str:
        """Removes characters after the last } or ] in an amd-smi output to make json parsing work"""
        for index in range(len(cmd_ret) - 1, -1, -1):
            if cmd_ret[index] in ("}", "]"):
                cmd_ret = cmd_ret[: index + 1]
                break
        return cmd_ret

    def _run_amd_smi_dict(self, cmd: str) -> Optional[Union[dict, list[dict]]]:
        """Run amd-smi command with json output

        Args:
            cmd (str): command arguments to pass to amd-smi

        Returns:
            Optional[Union[dict, list[dict]]]: parsed JSON output or None on error
        """
        if "--json" not in cmd.split():
            cmd += " --json"
        cmd_ret = self._run_amd_smi(cmd)
        # Remove cmd data which is after the last } or ], sometimes amd-smi will add extra data after the json data.
        if cmd_ret:
            cmd_ret = self._remove_extra_characters_from_json(cmd_ret)
            try:
                # Try to parse as single JSON first
                return json.loads(cmd_ret)
            except json.JSONDecodeError:
                # Output may be several concatenated JSON documents (e.g. GPU list
                # followed by AI-NIC list); return them as a list of documents.
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="amdsmi command returned an invalid JSON document.",
                    priority=EventPriority.WARNING,
                    console_log=True,
                )
            except Exception as e:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description=f"Error parsing command: `{cmd}` json data",
                    data={
                        "cmd": cmd,
                        "exception": get_exception_traceback(e),
                    },
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
                return None
            try:
                return self._back_to_back_json_list_loader(cmd_ret)
            except Exception as e:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description=f"Error parsing command: `{cmd}` json data",
                    data={
                        "cmd": cmd,
                        "exception": get_exception_traceback(e),
                    },
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
                return None
        return None

    def _to_number(self, v: object) -> Optional[Union[int, float]]:
        """Helper function to return number from str, float or "N/A"

        Args:
            v (object): non number object

        Returns:
            Optional[Union[int, float]]: number version of input
        """
        if v in (None, "", "N/A"):
            return None
        try:
            if isinstance(v, (int, float)):
                return v
            if isinstance(v, str):
                s = v.strip()
                try:
                    return int(s)
                except Exception:
                    return float(s)
            return float(str(v))
        except Exception:
            return None

    def _valueunit(self, v: object, unit: str, *, required: bool = False) -> Optional[ValueUnit]:
        """Build ValueUnit instance from object

        Args:
            v (object): object to be turned into ValueUnit
            unit (str): unit of measurement
            required (bool, optional): bool to force instance creation. Defaults to False.

        Returns:
            Optional[ValueUnit]: ValueUnit Instance
        """
        n = self._to_number(v)
        if n is None:
            return ValueUnit(value=0, unit=unit) if required else None
        return ValueUnit(value=n, unit=unit)

    def _valueunit_req(self, v: object, unit: str) -> ValueUnit:
        """Helper function to force ValueUnit instance creation

        Args:
            v (object): object
            unit (str): unit of measurement

        Returns:
            ValueUnit: instance of ValueUnit
        """
        vu = self._valueunit(v, unit, required=True)
        assert vu is not None
        return vu

    def _static_vram_size(self, vram: dict) -> Optional[ValueUnit]:
        """Read VRAM capacity from current or older amd-smi static JSON.

        Current amd-smi reports ``size: {value, unit}``. Older output reports
        ``vram_size_mb`` as a number of megabytes.
        """
        raw_size = vram.get("size")
        if isinstance(raw_size, dict):
            value = raw_size.get("value")
            if value in (None, "", "N/A"):
                return None
            unit = str(raw_size.get("unit") or "B")
            return self._valueunit(value, unit)

        if vram.get("vram_size_mb") is not None:
            try:
                nbytes = int(vram["vram_size_mb"]) * 1024 * 1024
            except (TypeError, ValueError):
                return None
            return self._valueunit(nbytes, "B")
        return None

    def _normalize(self, val: object, default: str = "unknown", slot_type: bool = False) -> str:
        """Normalize strings

        Args:
            val (object): object
            default (str, optional): default option. Defaults to "unknown".
            slot_type (bool, optional): map to one of {'OAM','PCIE','CEM','Unknown'}. Defaults to False.

        Returns:
            str: normalized string
        """
        s = str(val).strip() if val is not None else ""
        if not s or s.upper() == "N/A":
            return "Unknown" if slot_type else default

        if slot_type:
            u = s.upper().replace(" ", "").replace("-", "")
            if u == "OAM":
                return "OAM"
            if u in {"PCIE", "PCIEXPRESS", "PCIEXP"} or u.startswith("PCIE"):
                return "PCIE"
            if u == "CEM":
                return "CEM"
            return "Unknown"
        return s

    def _build_amdsmi_sub_data(
        self,
        model_class: type[BaseModel],
        json_data: Optional[Union[dict, list]],
        *,
        model_name: Optional[str] = None,
    ) -> Optional[Union[list, Any]]:
        """Build list or single instance from amd-smi JSON using a Pydantic model.

        Args:
            model_class: Pydantic model class (e.g. Topo, BadPages, AmdSmiMetric).
            json_data: Raw dict or list from amd-smi --json.
            model_name: Optional name for logging (defaults to model_class.__name__).

        Returns:
            List of model instances, single instance, or None on error.
        """
        name = model_name or model_class.__name__
        if json_data is None:
            return None
        try:
            if isinstance(json_data, list):
                out: List[Any] = []
                for item in json_data:
                    if not isinstance(item, dict):
                        continue
                    try:
                        out.append(model_class.model_validate(item))
                    except ValidationError as err:
                        self._log_event(
                            category=EventCategory.APPLICATION,
                            description=f"Failed to build {name} entry; skipping",
                            data={
                                "errors": err.errors(include_url=False),
                                "item_keys": list(item.keys()),
                            },
                            priority=EventPriority.WARNING,
                        )
                return out
            if isinstance(json_data, dict):
                return model_class.model_validate(json_data)
            return None
        except ValidationError as err:
            self._log_event(
                category=EventCategory.APPLICATION,
                description=f"Failed to build {name}",
                data={"errors": err.errors(include_url=False)},
                priority=EventPriority.WARNING,
            )
            return None

    def get_topology(self) -> Optional[List[Topo]]:
        """Get topology from amd-smi topology --json."""
        ret = self._run_amd_smi_dict(self.CMD_TOPOLOGY)
        if ret is None:
            return []
        if isinstance(ret, dict) and "gpu_data" in ret:
            ret = ret["gpu_data"]
        data = ret if isinstance(ret, list) else [ret]
        built = self._build_amdsmi_sub_data(Topo, data)
        return built if isinstance(built, list) else ([built] if built else [])

    def get_bad_pages(self) -> Optional[List[BadPages]]:
        """Get bad pages from amd-smi bad-pages --json."""
        ret = self._run_amd_smi_dict(self.CMD_BAD_PAGES)
        if ret is None:
            return []
        data = ret if isinstance(ret, list) else [ret]
        built = self._build_amdsmi_sub_data(BadPages, data)
        return built if isinstance(built, list) else ([built] if built else [])

    def get_metric(self) -> Optional[List[AmdSmiMetric]]:
        """Get metrics from amd-smi metric -g all --json."""
        ret = self._run_amd_smi_dict(self.CMD_METRIC)
        if ret is None:
            return []
        if isinstance(ret, dict) and "gpu_data" in ret:
            ret = ret["gpu_data"]
        data = ret if isinstance(ret, list) else [ret]
        normalized = [
            normalize_amdsmi_metric_dict(item) if isinstance(item, dict) else item for item in data
        ]
        built = self._build_amdsmi_sub_data(AmdSmiMetric, normalized)
        return built if isinstance(built, list) else ([built] if built else [])

    def get_xgmi_data(
        self,
    ) -> tuple[List[XgmiMetrics], List[XgmiLinks]]:
        """Get XGMI metric and link data from amd-smi xgmi -m and xgmi -l."""
        xgmi_metric_raw = self._run_amd_smi_dict(self.CMD_XGMI_METRIC)
        xgmi_metrics: Optional[List[XgmiMetrics]] = []
        if xgmi_metric_raw is not None:
            if isinstance(xgmi_metric_raw, dict) and "xgmi_metric" in xgmi_metric_raw:
                xgmi_metric_raw = xgmi_metric_raw["xgmi_metric"]
            if isinstance(xgmi_metric_raw, list) and len(xgmi_metric_raw) == 1:
                xgmi_metric_raw = xgmi_metric_raw[0]
            data_m = (
                xgmi_metric_raw
                if isinstance(xgmi_metric_raw, list)
                else ([xgmi_metric_raw] if isinstance(xgmi_metric_raw, dict) else [])
            )
            built_m = self._build_amdsmi_sub_data(XgmiMetrics, data_m)
            xgmi_metrics = built_m if isinstance(built_m, list) else ([built_m] if built_m else [])

        xgmi_link_raw = self._run_amd_smi_dict(self.CMD_XGMI_LINK)
        xgmi_links: Optional[List[XgmiLinks]] = []
        if isinstance(xgmi_link_raw, dict) and "link_status" in xgmi_link_raw:
            link_list = xgmi_link_raw.get("link_status")
            if isinstance(link_list, list):
                xgmi_links = self._build_amdsmi_sub_data(XgmiLinks, link_list)
                xgmi_links = xgmi_links if isinstance(xgmi_links, list) else []
        elif isinstance(xgmi_link_raw, list):
            xgmi_links = self._build_amdsmi_sub_data(XgmiLinks, xgmi_link_raw)
            xgmi_links = xgmi_links if isinstance(xgmi_links, list) else []

        return xgmi_metrics or [], xgmi_links or []

    def get_fabric(self) -> List[Fabric]:
        """Get fabric data from amd-smi fabric --json.

        ``fabric_telemetry`` is not collected as the payload is very large.
        """
        ret = self._run_amd_smi_dict(self.CMD_FABRIC)
        if ret is None:
            return []
        if isinstance(ret, dict) and "gpu_data" in ret:
            ret = ret["gpu_data"]
        data = ret if isinstance(ret, list) else [ret]

        fabric_entries: List[dict] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            # each entry is {"gpu": <id>, "fabric": {...}}
            entry = item.get("fabric") if isinstance(item.get("fabric"), dict) else item
            if not isinstance(entry, dict):
                continue
            entry = {k: v for k, v in entry.items() if k != "fabric_telemetry"}
            entry.setdefault("gpu", item.get("gpu", 0))
            fabric_entries.append(entry)

        built = self._build_amdsmi_sub_data(Fabric, fabric_entries)
        return built if isinstance(built, list) else ([built] if built else [])

    def get_node(self) -> List[NodeInfo]:
        """Get node-level data from amd-smi node --json."""
        ret = self._run_amd_smi_dict(self.CMD_NODE)
        if ret is None:
            return []
        if isinstance(ret, dict) and "node_data" in ret:
            ret = ret["node_data"]
        data = ret if isinstance(ret, list) else [ret]
        for entry in data:
            self._skip_unreadable_base_board_temps(entry)
        built = self._build_amdsmi_sub_data(NodeInfo, data)
        return built if isinstance(built, list) else ([built] if built else [])

    @staticmethod
    def _skip_unreadable_base_board_temps(entry: Any) -> None:
        """Skip ``node.base_board.temperature`` sensors amd-smi reports as "N/A".

        ``NodeBaseBoard.temperature`` holds only readable ValueUnit sensors; without this
        a single unreadable sensor fails validation and the whole node entry is skipped.
        """
        if not isinstance(entry, dict):
            return
        node = entry.get("node")
        base_board = node.get("base_board") if isinstance(node, dict) else None
        if not isinstance(base_board, dict):
            return
        temperature_readings = base_board.get("temperature")
        if not isinstance(temperature_readings, dict):
            return
        base_board["temperature"] = {
            sensor_name: sensor_reading
            for sensor_name, sensor_reading in temperature_readings.items()
            if not (
                isinstance(sensor_reading, str)
                and sensor_reading.strip().upper() in {"N/A", "NA", ""}
            )
        }

    def get_cpu_metric(self) -> List[CpuMetric]:
        """Get per-CPU-socket metrics from amd-smi metric --cpu all --json."""
        ret = self._run_amd_smi_dict(self.CMD_METRIC_CPU)
        if ret is None:
            return []
        if isinstance(ret, dict) and "cpu_data" in ret:
            ret = ret["cpu_data"]
        data = ret if isinstance(ret, list) else [ret]
        built = self._build_amdsmi_sub_data(CpuMetric, data)
        return built if isinstance(built, list) else ([built] if built else [])

    def get_core_metric(self) -> List[CoreMetric]:
        """Get per-core metrics from amd-smi metric --core all --json."""
        ret = self._run_amd_smi_dict(self.CMD_METRIC_CORE)
        if ret is None:
            return []
        if isinstance(ret, dict) and "core_data" in ret:
            ret = ret["core_data"]
        data = ret if isinstance(ret, list) else [ret]
        built = self._build_amdsmi_sub_data(CoreMetric, data)
        return built if isinstance(built, list) else ([built] if built else [])

    def _amdsmi_cpu_entries(self, cmd: str) -> List[dict]:
        """Run an amd-smi ``metric --cpu-*`` command and return its ``cpu_data`` list.

        Returns an empty list on any hard failure so callers can treat "no
        cpu_data at all" as a definitive stop signal.
        """
        ret = self._run_amd_smi_dict(cmd)
        if not isinstance(ret, dict):
            return []
        data = ret.get("cpu_data")
        return data if isinstance(data, list) else []

    def _append_amdsmi_model(
        self,
        entries: list,
        model_cls: type[BaseModel],
        data: dict,
        context: str,
    ) -> None:
        """Validate ``data`` against ``model_cls`` and append; log+skip on failure."""
        try:
            entries.append(model_cls.model_validate(data))
        except ValidationError as err:
            self._log_event(
                category=EventCategory.APPLICATION,
                description=f"Failed to build {model_cls.__name__} entry; skipping",
                data={"errors": err.errors(include_url=False), "context": context},
                priority=EventPriority.WARNING,
            )

    def _collect_cpu_sequential_metric(
        self,
        cmd_template: str,
        path: tuple[str, ...],
        model_cls: type[T],
        max_value: int,
        id_field: str,
    ) -> list[T]:
        """Probe a sequential CPU metric argument (DIMM_ADDR, NBIOID) per host.

        Calls ``cmd_template`` for ``id_field`` values ``0, 1, 2, ...`` and
        descends ``path`` into each returned ``cpu_data`` entry. Stops once
        ``CPU_SEQUENTIAL_NA_GRACE`` consecutive values produce no dict at
        ``path``, or immediately if the command itself hard-fails.
        """
        entries: list[T] = []
        consecutive_na = 0
        for value in range(max_value):
            try:
                cpu_entries = self._amdsmi_cpu_entries(cmd_template.format(**{id_field: value}))
                if not cpu_entries:
                    break
            except Exception:
                break

            found_any = False
            for cpu_entry in cpu_entries:
                node: Any = cpu_entry
                for key in path:
                    node = node.get(key) if isinstance(node, dict) else None
                if not isinstance(node, dict):
                    continue
                found_any = True
                self._append_amdsmi_model(
                    entries,
                    model_cls,
                    {"cpu": cpu_entry.get("cpu", 0), id_field: value, **node},
                    context=f"{id_field}={value}",
                )

            if found_any:
                consecutive_na = 0
            else:
                consecutive_na += 1
                if consecutive_na >= self.CPU_SEQUENTIAL_NA_GRACE:
                    break

        return entries

    def get_cpu_dimm_pow_consumption(self) -> List[CpuDimmPowConsumption]:
        """Get per-DIMM power consumption from amd-smi metric --cpu-dimm-pow-consumption."""
        return self._collect_cpu_sequential_metric(
            self.CMD_CPU_DIMM_POW,
            ("dimm_pow_consumption", "response"),
            CpuDimmPowConsumption,
            self.MAX_DIMM_ADDR,
            "dimm_addr",
        )

    def get_cpu_dimm_thermal_sensor(self) -> List[CpuDimmThermalSensor]:
        """Get per-DIMM thermal sensor data from amd-smi metric --cpu-dimm-thermal-sensor."""
        return self._collect_cpu_sequential_metric(
            self.CMD_CPU_DIMM_THERMAL,
            ("dimm_thermal_sensor", "response"),
            CpuDimmThermalSensor,
            self.MAX_DIMM_ADDR,
            "dimm_addr",
        )

    def get_cpu_dimm_temp_range_rate(self) -> List[CpuDimmTempRangeRate]:
        """Get per-DIMM temp range/refresh rate from amd-smi metric --cpu-dimm-temp-range-rate."""
        return self._collect_cpu_sequential_metric(
            self.CMD_CPU_DIMM_TEMP_RANGE_RATE,
            ("dimm_temp_range_rate", "response"),
            CpuDimmTempRangeRate,
            self.MAX_DIMM_ADDR,
            "dimm_addr",
        )

    def get_cpu_lclk_dpm_level(self) -> List[CpuLclkDpmLevel]:
        """Get per-NBIO LCLK DPM level range from amd-smi metric --cpu-lclk-dpm-level."""
        return self._collect_cpu_sequential_metric(
            self.CMD_CPU_LCLK_DPM_LEVEL,
            ("socket_dpm", "dpml_level_range"),
            CpuLclkDpmLevel,
            self.MAX_NBIO_ID,
            "nbio_id",
        )

    def get_cpu_svi3_vr_controller_temp(self) -> List[CpuSvi3VrControllerTemp]:
        """Get SVI3 VR controller temp from amd-smi metric --cpu-svi3-vr-controller-temp.

        Always probes the hottest-rail reading (TYPE=0, no rail index) plus
        every documented individual rail (TYPE=1, RAIL_INDEX 0-4).
        """
        entries: List[CpuSvi3VrControllerTemp] = []
        try:
            for cpu_entry in self._amdsmi_cpu_entries(self.CMD_CPU_SVI3_HOTTEST):
                group = cpu_entry.get("svi3_vr_controller_temp")
                if isinstance(group, dict):
                    self._append_amdsmi_model(
                        entries,
                        CpuSvi3VrControllerTemp,
                        {
                            "cpu": cpu_entry.get("cpu", 0),
                            "rail_type": 0,
                            "rail_index": None,
                            **group,
                        },
                        context="rail_type=0",
                    )

            for rail_index in self.CPU_SVI3_RAIL_CANDIDATES:
                cmd = self.CMD_CPU_SVI3_RAIL.format(rail_index=rail_index)
                for cpu_entry in self._amdsmi_cpu_entries(cmd):
                    group = cpu_entry.get("svi3_vr_controller_temp")
                    if isinstance(group, dict):
                        self._append_amdsmi_model(
                            entries,
                            CpuSvi3VrControllerTemp,
                            {
                                "cpu": cpu_entry.get("cpu", 0),
                                "rail_type": 1,
                                "rail_index": rail_index,
                                **group,
                            },
                            context=f"rail_type=1 rail_index={rail_index}",
                        )
        except Exception as e:
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Failed to build CpuSvi3VrControllerTemp",
                data={"exception": get_exception_traceback(e)},
                priority=EventPriority.ERROR,
            )
        return entries

    def get_cpu_xgmi_bandwidth(self) -> List[CpuXgmiBandwidth]:
        """Get per-link XGMI bandwidth from amd-smi metric --cpu-xgmi-bandwidth.

        Probes every candidate LINKID_NAME at every candidate XGMI_BW; gaps
        are architectural, so every combination is kept.
        """
        entries: List[CpuXgmiBandwidth] = []
        for bw in self.CPU_XGMI_BW_VALUES:
            for link_id in self.CPU_LINK_ID_CANDIDATES:
                cmd = self.CMD_CPU_XGMI_BANDWIDTH.format(bw=bw, link_id=link_id)
                for cpu_entry in self._amdsmi_cpu_entries(cmd):
                    group = cpu_entry.get("xgmi_bandwidth")
                    if isinstance(group, dict):
                        self._append_amdsmi_model(
                            entries,
                            CpuXgmiBandwidth,
                            {
                                "cpu": cpu_entry.get("cpu", 0),
                                "xgmi_bw": bw,
                                "link_id": link_id,
                                **group,
                            },
                            context=f"xgmi_bw={bw} link_id={link_id}",
                        )
        return entries

    def get_cpu_io_bandwidth(self) -> List[CpuIoBandwidth]:
        """Get per-link IO bandwidth from amd-smi metric --cpu-io-bandwidth.

        Same mechanism as ``get_cpu_xgmi_bandwidth``. valid link ids are not
        assumed to match those found for xgmi-bandwidth, so this probes the
        full candidate set independently.
        """
        entries: List[CpuIoBandwidth] = []
        for bw in self.CPU_IO_BW_VALUES:
            for link_id in self.CPU_LINK_ID_CANDIDATES:
                cmd = self.CMD_CPU_IO_BANDWIDTH.format(bw=bw, link_id=link_id)
                for cpu_entry in self._amdsmi_cpu_entries(cmd):
                    group = cpu_entry.get("io_bandwidth")
                    if isinstance(group, dict):
                        self._append_amdsmi_model(
                            entries,
                            CpuIoBandwidth,
                            {
                                "cpu": cpu_entry.get("cpu", 0),
                                "io_bw": bw,
                                "link_id": link_id,
                                **group,
                            },
                            context=f"io_bw={bw} link_id={link_id}",
                        )
        return entries

    def _get_amdsmi_data(
        self, args: Optional[AmdSmiCollectorArgs] = None
    ) -> Optional[AmdSmiDataModel]:
        """Fill in information for AmdSmi data model

        Returns:
            Optional[AmdSmiDataModel]: instance of the AmdSmi data model
        """
        try:
            version = self._get_amdsmi_version()
            processes = self.get_process()
            partition = self.get_partition()
            firmware = self.get_firmware()
            gpu_list = self.get_gpu_list()
            statics = self.get_static()
            topology = self.get_topology()
            metric = self.get_metric()
            bad_pages = self.get_bad_pages()
            xgmi_metric, xgmi_link = self.get_xgmi_data()
            fabric = self.get_fabric()
            node = self.get_node()
            cpu_metric = self.get_cpu_metric()
            core_metric = self.get_core_metric()
            cpu_dimm_pow_consumption = self.get_cpu_dimm_pow_consumption()
            cpu_dimm_thermal_sensor = self.get_cpu_dimm_thermal_sensor()
            cpu_dimm_temp_range_rate = self.get_cpu_dimm_temp_range_rate()
            cpu_svi3_vr_controller_temp = self.get_cpu_svi3_vr_controller_temp()
            cpu_xgmi_bandwidth = self.get_cpu_xgmi_bandwidth()
            cpu_io_bandwidth = self.get_cpu_io_bandwidth()
            cpu_lclk_dpm_level = self.get_cpu_lclk_dpm_level()
            cper_data, cper_afids = self.get_cper_data()
        except Exception as e:
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Error running amd-smi sub commands",
                data={"exception": get_exception_traceback(e)},
                priority=EventPriority.ERROR,
                console_log=True,
            )
            self.result.status = ExecutionStatus.EXECUTION_FAILURE
            return None

        try:
            fw_ids = args.analysis_firmware_ids if args and args.analysis_firmware_ids else None
            base = AmdSmiDataModel(
                version=version,
                gpu_list=gpu_list,
                process=processes,
                partition=partition,
                firmware=firmware,
                static=statics,
                topology=topology or [],
                metric=metric or [],
                bad_pages=bad_pages or [],
                xgmi_metric=xgmi_metric or [],
                xgmi_link=xgmi_link or [],
                fabric=fabric or [],
                node=node or [],
                cpu_metric=cpu_metric or [],
                core_metric=core_metric or [],
                cpu_dimm_pow_consumption=cpu_dimm_pow_consumption or [],
                cpu_dimm_thermal_sensor=cpu_dimm_thermal_sensor or [],
                cpu_dimm_temp_range_rate=cpu_dimm_temp_range_rate or [],
                cpu_svi3_vr_controller_temp=cpu_svi3_vr_controller_temp or [],
                cpu_xgmi_bandwidth=cpu_xgmi_bandwidth or [],
                cpu_io_bandwidth=cpu_io_bandwidth or [],
                cpu_lclk_dpm_level=cpu_lclk_dpm_level or [],
                cper_data=cper_data,
                cper_afids=cper_afids,
                analysis_firmware_ids=fw_ids,
                analysis_ref=None,
            )
            return base.model_copy(update={"analysis_ref": base.build_analysis_ref()})
        except ValidationError as err:
            self.logger.warning("Validation err: %s", err)
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Failed to build AmdSmiDataModel",
                data={"errors": err.errors(include_url=False)},
                priority=EventPriority.ERROR,
            )
            return None

    def _get_amdsmi_version(self) -> Optional[AmdSmiVersion]:
        """Get amdsmi version and data

        Returns:
            Optional[AmdSmiVersion]: version information or None on error
        """
        ret = self._run_amd_smi_dict(self.CMD_VERSION)
        if not ret or not isinstance(ret, list) or len(ret) == 0:
            return None

        version_data = ret[0] if isinstance(ret, list) else ret
        if not isinstance(version_data, dict):
            return None

        try:
            amdgpu_ver = version_data.get("amdgpu_version") or version_data.get("amdgpu")
            hsmp_ver = version_data.get("amd_hsmp_driver_version") or version_data.get(
                "amd_hsmp_version"
            )
            return AmdSmiVersion(
                tool="amdsmi",
                version=version_data.get("amdsmi_library_version", ""),
                amdsmi_library_version=version_data.get("amdsmi_library_version", ""),
                rocm_version=version_data.get("rocm_version", ""),
                amdgpu_version=str(amdgpu_ver) if amdgpu_ver not in (None, "") else None,
                amd_hsmp_driver_version=str(hsmp_ver) if hsmp_ver not in (None, "") else None,
            )
        except ValidationError as err:
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Failed to build AmdSmiVersion",
                data={"errors": err.errors(include_url=False)},
                priority=EventPriority.WARNING,
            )
            return None

    def get_gpu_list(self) -> Optional[list[AmdSmiListItem]]:
        """Get GPU information from amd-smi list command

        Returns:
            Optional[list[AmdSmiListItem]]: list of GPU info items
        """
        ret = self._run_amd_smi_dict(self.CMD_LIST)
        if not ret:
            return []

        # Multi-document output (e.g. GPU list followed by AI-NIC list) arrives as a list
        # of lists; flatten one level so every row is considered.
        gpu_data: list[Any] = []
        for entry in ret if isinstance(ret, list) else [ret]:
            if isinstance(entry, list):
                gpu_data.extend(entry)
            else:
                gpu_data.append(entry)
        out: list[AmdSmiListItem] = []

        def _to_int(x: Any, default: int = 0) -> int:
            try:
                return int(x)
            except Exception:
                return default

        for item in gpu_data:
            # Rows without a "gpu" key (e.g. AI-NIC entries) are not GPUs.
            if not isinstance(item, dict) or "gpu" not in item:
                continue

            try:
                out.append(
                    AmdSmiListItem(
                        gpu=_to_int(item.get("gpu", 0)),
                        bdf=str(item.get("bdf", "")),
                        uuid=str(item.get("uuid", "")),
                        kfd_id=_to_int(item.get("kfd_id", 0)),
                        node_id=_to_int(item.get("node_id", 0)),
                        partition_id=_to_int(item.get("partition_id", 0)),
                    )
                )
            except ValidationError as err:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Failed to build AmdSmiListItem",
                    data={"errors": err.errors(include_url=False), "item": item},
                    priority=EventPriority.WARNING,
                )

        return out

    def get_process(self) -> Optional[list[Processes]]:
        """Get process information

        Returns:
            Optional[list[Processes]]: list of GPU processes
        """
        ret = self._run_amd_smi_dict(self.CMD_PROCESS)
        if not ret:
            return []

        process_data = ret if isinstance(ret, list) else [ret]
        out: list[Processes] = []

        for item in process_data:
            if not isinstance(item, dict):
                continue

            gpu_idx = int(item.get("gpu", 0)) if item.get("gpu") not in (None, "") else 0
            process_list_raw = item.get("process_list", [])
            if not isinstance(process_list_raw, list):
                continue

            plist: list[ProcessListItem] = []

            for entry in process_list_raw:
                if not isinstance(entry, dict):
                    plist.append(ProcessListItem(process_info=str(entry)))
                    continue

                name = entry.get("name", "N/A")
                pid_val = entry.get("pid", 0)
                try:
                    pid = int(pid_val) if pid_val not in (None, "") else 0
                except Exception:
                    pid = 0

                mem_vu = self._valueunit(entry.get("mem"), "B")

                mu = entry.get("memory_usage") or {}
                mem_usage = ProcessMemoryUsage(
                    gtt_mem=self._valueunit(mu.get("gtt_mem"), "B"),
                    cpu_mem=self._valueunit(mu.get("cpu_mem"), "B"),
                    vram_mem=self._valueunit(mu.get("vram_mem"), "B"),
                )

                eu = entry.get("engine_usage") or {}
                usage = ProcessUsage(
                    gfx=self._valueunit(eu.get("gfx"), "ns"),
                    enc=self._valueunit(eu.get("enc"), "ns"),
                )

                try:
                    plist.append(
                        ProcessListItem(
                            process_info=ProcessInfo(
                                name=str(name),
                                pid=pid,
                                memory_usage=mem_usage,
                                mem_usage=mem_vu,
                                usage=usage,
                            )
                        )
                    )
                except ValidationError as err:
                    self._log_event(
                        category=EventCategory.APPLICATION,
                        description="Failed to build ProcessListItem; skipping entry",
                        data={
                            "errors": err.errors(include_url=False),
                            "gpu_index": gpu_idx,
                            "entry": repr(entry),
                        },
                        priority=EventPriority.WARNING,
                    )
                    continue

            try:
                out.append(Processes(gpu=gpu_idx, process_list=plist))
            except ValidationError as err:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Failed to build Processes",
                    data={
                        "errors": err.errors(include_url=False),
                        "gpu_index": gpu_idx,
                    },
                    priority=EventPriority.WARNING,
                )

        return out

    def get_partition(self) -> Optional[Partition]:
        """Check partition information

        Returns:
            Optional[Partition]: Partition data if available
        """
        ret = self._run_amd_smi_dict(self.CMD_PARTITION)
        if not ret:
            return None

        partition_data = ret if isinstance(ret, list) else [ret]
        memparts: list[PartitionMemory] = []
        computeparts: list[PartitionCompute] = []

        # Flatten multi-JSON results (partition command returns multiple JSON arrays)
        flattened_data = []
        for item in partition_data:
            if isinstance(item, list):
                flattened_data.extend(item)
            elif isinstance(item, dict):
                flattened_data.append(item)

        for item in flattened_data:
            if not isinstance(item, dict):
                continue

            gpu_idx = int(item.get("gpu", 0)) if item.get("gpu") not in (None, "") else 0
            mem_pt = item.get("memory_partition")
            comp_pt = item.get("compute_partition")

            try:
                memparts.append(
                    PartitionMemory(gpu_id=gpu_idx, partition_type=str(mem_pt) if mem_pt else None)
                )
            except ValidationError as err:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Failed to build PartitionMemory",
                    data={
                        "errors": err.errors(include_url=False),
                        "gpu_index": gpu_idx,
                        "data": mem_pt,
                    },
                    priority=EventPriority.WARNING,
                )

            try:
                computeparts.append(
                    PartitionCompute(
                        gpu_id=gpu_idx, partition_type=str(comp_pt) if comp_pt else None
                    )
                )
            except ValidationError as err:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Failed to build PartitionCompute",
                    data={
                        "errors": err.errors(include_url=False),
                        "gpu_index": gpu_idx,
                        "data": comp_pt,
                    },
                    priority=EventPriority.WARNING,
                )

        try:
            return Partition(memory_partition=memparts, compute_partition=computeparts)
        except ValidationError as err:
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Failed to build Partition",
                data={"errors": err.errors(include_url=False)},
                priority=EventPriority.WARNING,
            )
            return None

    def get_firmware(self) -> Optional[list[Fw]]:
        """Get firmware information

        Returns:
            Optional[list[Fw]]: List of firmware info per GPU
        """
        ret = self._run_amd_smi_dict(self.CMD_FIRMWARE)
        if not ret:
            return []

        firmware_data = ret if isinstance(ret, list) else [ret]
        out: list[Fw] = []

        for item in firmware_data:
            if not isinstance(item, dict):
                continue

            gpu_idx = int(item.get("gpu", 0)) if item.get("gpu") not in (None, "") else 0
            fw_list_raw = item.get("fw_list", [])

            if not isinstance(fw_list_raw, list):
                continue

            normalized: list[FwListItem] = []
            for e in fw_list_raw:
                if isinstance(e, dict):
                    fid = e.get("fw_id")
                    if fid is None:
                        fid = e.get("fw_name")
                    ver = e.get("fw_version")
                    normalized.append(
                        FwListItem(
                            fw_id="" if fid is None else str(fid),
                            fw_version="" if ver is None else str(ver),
                        )
                    )
                else:
                    self._log_event(
                        category=EventCategory.APPLICATION,
                        description="Unrecognized firmware entry shape",
                        data={"entry_shape": repr(e)},
                        priority=EventPriority.INFO,
                    )

            try:
                out.append(Fw(gpu=gpu_idx, fw_list=normalized))
            except ValidationError as err:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Failed to build Fw",
                    data={
                        "errors": err.errors(include_url=False),
                        "gpu_index": gpu_idx,
                    },
                    priority=EventPriority.WARNING,
                )

        return out

    def get_static(self) -> Optional[list[AmdSmiStatic]]:
        """Get Static info from amd-smi static command

        Returns:
            Optional[list[AmdSmiStatic]]: list of AmdSmiStatic instances or empty list
        """
        ret = self._run_amd_smi_dict(self.CMD_STATIC)
        if not ret:
            self.logger.info("Bulk static query failed, attempting per-GPU fallback")
            gpu_list = self.get_gpu_list()
            if gpu_list:
                fallback_data: list[dict] = []
                for gpu in gpu_list:
                    gpu_data = self._run_amd_smi_dict(self.CMD_STATIC_GPU.format(gpu_id=gpu.gpu))
                    if gpu_data:
                        if isinstance(gpu_data, dict):
                            fallback_data.append(gpu_data)
                        elif isinstance(gpu_data, list):
                            fallback_data.extend(gpu_data)
                if fallback_data:
                    ret = fallback_data
                else:
                    return []
            else:
                return []

        if isinstance(ret, dict) and "gpu_data" in ret:
            ret = ret["gpu_data"]

        static_data = ret if isinstance(ret, list) else [ret]
        out: list[AmdSmiStatic] = []

        for item in static_data:
            if not isinstance(item, dict) or "gpu" not in item:
                continue

            gpu_idx = int(item.get("gpu", 0)) if item.get("gpu") not in (None, "") else 0

            asic = item.get("asic", {}) or {}
            board = item.get("board", {}) or {}
            bus = item.get("bus", {}) or {}
            vbios = item.get("vbios", {}) or {}
            driver = item.get("driver", {}) or {}
            numa = item.get("numa", {}) or {}
            vram = item.get("vram", {}) or {}
            ras = item.get("ras", {}) or {}
            cache = item.get("cache", {}) or {}
            clock = item.get("clock", {}) or {}
            soc_pstate = item.get("soc_pstate", {}) or {}
            xgmi_plpd = item.get("xgmi_plpd", {}) or {}

            # Bus / PCIe
            bus_model = StaticBus(
                bdf=str(bus.get("bdf", "")),
                max_pcie_width=self._valueunit(bus.get("max_pcie_width"), "x"),
                max_pcie_speed=self._valueunit(bus.get("max_pcie_speed"), "GT/s"),
                pcie_interface_version=self._normalize(bus.get("pcie_interface_version")),
                slot_type=self._normalize(bus.get("slot_type"), slot_type=True),
                pcie_levels=bus.get("pcie_levels") or None,
            )

            # ASIC
            oam_id_raw = asic.get("oam_id")
            if oam_id_raw in (None, "", "N/A"):
                oam_id_val: Union[int, str] = "N/A"
            elif isinstance(oam_id_raw, str):
                oam_id_val = oam_id_raw
            else:
                oam_id_val = int(oam_id_raw) if oam_id_raw is not None else "N/A"

            num_cu_raw = asic.get("num_compute_units")
            if num_cu_raw in (None, "", "N/A"):
                num_cu_val: Union[int, str] = "N/A"
            elif isinstance(num_cu_raw, str):
                num_cu_val = num_cu_raw
            else:
                num_cu_val = int(num_cu_raw) if num_cu_raw is not None else "N/A"

            asic_model = StaticAsic(
                market_name=self._normalize(
                    asic.get("market_name") or asic.get("asic_name"), default=""
                ),
                vendor_id=str(asic.get("vendor_id", "")),
                vendor_name=str(asic.get("vendor_name", "")),
                subvendor_id=str(asic.get("subvendor_id", "")),
                device_id=str(asic.get("device_id", "")),
                subsystem_id=str(asic.get("subsystem_id", "")),
                rev_id=str(asic.get("rev_id", "")),
                asic_serial=str(asic.get("asic_serial", "")),
                oam_id=oam_id_val,
                num_compute_units=num_cu_val,
                target_graphics_version=str(asic.get("target_graphics_version", "")),
            )

            # Board
            board_model = StaticBoard(
                model_number=str(
                    board.get("model_number", "") or board.get("amdsmi_model_number", "")
                ),
                product_serial=str(board.get("product_serial", "")),
                fru_id=str(board.get("fru_id", "")),
                product_name=str(board.get("product_name", "")),
                manufacturer_name=str(board.get("manufacturer_name", "")),
            )

            # Driver
            os_kernel = driver.get("os_kernel_version") if driver else None
            driver_model = StaticDriver(
                name=self._normalize(
                    (driver.get("driver_name") or driver.get("name")) if driver else None,
                    default="unknown",
                ),
                version=self._normalize(
                    (driver.get("driver_version") or driver.get("version")) if driver else None,
                    default="unknown",
                ),
                os_kernel_version=(
                    None if os_kernel in (None, "", "N/A") else str(os_kernel).strip()
                ),
            )

            # VBIOS
            vbios_model: Optional[StaticVbios] = None
            if vbios:
                vbios_model = StaticVbios(
                    name=str(vbios.get("vbios_name", "")),
                    build_date=str(vbios.get("vbios_build_date", "")),
                    part_number=str(vbios.get("vbios_part_number", "")),
                    version=str(vbios.get("vbios_version", "")),
                )

            # NUMA
            numa_node_raw = numa.get("node")
            if numa_node_raw in (None, "", "N/A"):
                numa_node: Union[int, str] = "N/A"
            elif isinstance(numa_node_raw, str):
                numa_node = numa_node_raw
            else:
                numa_node = int(numa_node_raw) if numa_node_raw is not None else "N/A"
            affinity_raw = numa.get("affinity")
            if affinity_raw in (None, "", "N/A"):
                affinity_val: Union[int, str] = "N/A"
            elif isinstance(affinity_raw, str):
                affinity_val = affinity_raw
            else:
                affinity_val = int(affinity_raw) if affinity_raw is not None else "N/A"

            numa_model = StaticNuma(node=numa_node, affinity=affinity_val)

            # VRAM
            vram_type = str(vram.get("vram_type", "") or "unknown")
            vram_vendor = vram.get("vram_vendor")
            vram_bits = vram.get("vram_bit_width")
            vram_model = StaticVram(
                type=vram_type,
                vendor=None if vram_vendor in (None, "", "N/A") else str(vram_vendor),
                size=self._static_vram_size(vram),
                bit_width=self._valueunit(vram_bits, "bit"),
                max_bandwidth=None,
            )

            # SOC P-state
            soc_pstate_model = self._parse_soc_pstate(soc_pstate)

            # XGMI PLPD
            xgmi_plpd_model = self._parse_xgmi_plpd(xgmi_plpd)

            # RAS
            ras_model = self._parse_ras(ras)

            # Cache info: newer amd-smi emits a top-level cache_info list, older builds
            # nest the entries under cache.cache
            cache_info_entries = item.get("cache_info")
            cache_info_model = self._parse_cache_info(
                cache_info_entries if isinstance(cache_info_entries, list) else cache
            )

            limit_model = self._parse_limit(item.get("limit"))

            # Clock
            clock_dict_model = self._parse_clock_dict(clock)

            try:
                out.append(
                    AmdSmiStatic(
                        gpu=gpu_idx,
                        asic=asic_model,
                        bus=bus_model,
                        vbios=vbios_model,
                        limit=limit_model,
                        driver=driver_model,
                        board=board_model,
                        ras=ras_model,
                        soc_pstate=soc_pstate_model,
                        xgmi_plpd=xgmi_plpd_model,
                        process_isolation="",
                        numa=numa_model,
                        vram=vram_model,
                        cache_info=cache_info_model,
                        partition=None,
                        clock=clock_dict_model,
                    )
                )
            except ValidationError as err:
                self.logger.error(err)
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Failed to build AmdSmiStatic",
                    data={
                        "errors": err.errors(include_url=False),
                        "gpu_index": gpu_idx,
                    },
                    priority=EventPriority.WARNING,
                )

        return out

    def _parse_limit(self, data: Optional[object]) -> Optional[StaticLimit]:
        """Parse static power/limit block (legacy flat or ROCm 7+ ``ppt0``/``ppt1``)."""
        if data is None or not isinstance(data, dict) or not data:
            return None
        try:
            return StaticLimit.model_validate(normalize_static_limit_dict(data))
        except ValidationError as err:
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Failed to build StaticLimit; skipping limit data",
                data={"errors": err.errors(include_url=False)},
                priority=EventPriority.WARNING,
            )
            return None

    def _parse_current_level(self, data: dict) -> Optional[int]:
        """Extract current DPM level index from static clock JSON."""
        cur_raw = data.get("current")
        if cur_raw is None:
            cur_raw = data.get("current level")
        if isinstance(cur_raw, (int, float)):
            return int(cur_raw)
        if isinstance(cur_raw, str) and cur_raw.strip() and cur_raw.upper() != "N/A":
            try:
                return int(cur_raw.strip())
            except ValueError:
                return None
        return None

    def _parse_soc_pstate(self, data: dict) -> Optional[StaticSocPstate]:
        """Parse SOC P-state data

        Args:
            data (dict): SOC P-state data from amd-smi

        Returns:
            Optional[StaticSocPstate]: StaticSocPstate instance or None
        """
        if not isinstance(data, dict):
            return None

        try:
            num_supported = int(data.get("num_supported", 0) or 0)
        except Exception:
            num_supported = 0
        try:
            current_id = int(data.get("current_id", 0) or 0)
        except Exception:
            current_id = 0

        policies_raw = data.get("policies") or []
        policies: list[StaticPolicy] = []
        if isinstance(policies_raw, list):
            for p in policies_raw:
                if not isinstance(p, dict):
                    continue
                pid = p.get("policy_id", 0)
                desc = p.get("policy_description", "")
                try:
                    policies.append(
                        StaticPolicy(
                            policy_id=int(pid) if pid not in (None, "") else 0,
                            policy_description=str(desc),
                        )
                    )
                except ValidationError:
                    continue

        if not num_supported and not current_id and not policies:
            return None

        try:
            return StaticSocPstate(
                num_supported=num_supported,
                current_id=current_id,
                policies=policies,
            )
        except ValidationError:
            return None

    def _parse_xgmi_plpd(self, data: dict) -> Optional[StaticXgmiPlpd]:
        """Parse XGMI PLPD data

        Args:
            data (dict): XGMI PLPD data from amd-smi

        Returns:
            Optional[StaticXgmiPlpd]: StaticXgmiPlpd instance or None
        """
        if not isinstance(data, dict):
            return None

        try:
            num_supported = int(data.get("num_supported", 0) or 0)
        except Exception:
            num_supported = 0
        try:
            current_id = int(data.get("current_id", 0) or 0)
        except Exception:
            current_id = 0

        plpds_raw = data.get("plpds") or []
        plpds: list[StaticPolicy] = []
        if isinstance(plpds_raw, list):
            for p in plpds_raw:
                if not isinstance(p, dict):
                    continue
                pid = p.get("policy_id", 0)
                desc = p.get("policy_description", "")
                try:
                    plpds.append(
                        StaticPolicy(
                            policy_id=int(pid) if pid not in (None, "") else 0,
                            policy_description=str(desc),
                        )
                    )
                except ValidationError:
                    continue

        if not num_supported and not current_id and not plpds:
            return None

        try:
            return StaticXgmiPlpd(
                num_supported=num_supported,
                current_id=current_id,
                plpds=plpds,
            )
        except ValidationError:
            return None

    def _parse_ras(self, data: dict) -> StaticRas:
        """Parse RAS/ECC data

        Args:
            data (dict): RAS data from amd-smi

        Returns:
            StaticRas: StaticRas instance with default values if data is missing
        """
        if not isinstance(data, dict):
            # Return default RAS data
            return StaticRas(
                eeprom_version="N/A",
                parity_schema=EccState.NA,
                single_bit_schema=EccState.NA,
                double_bit_schema=EccState.NA,
                poison_schema=EccState.NA,
                ecc_block_state={},
            )

        def _to_ecc_state(value: Any) -> EccState:
            """Convert string to EccState enum"""
            if not value or not isinstance(value, str):
                return EccState.NA
            try:
                return EccState(value.upper())
            except (ValueError, AttributeError):
                return EccState.NA

        eeprom_version = str(data.get("eeprom_version", "N/A") or "N/A")
        parity_schema = _to_ecc_state(data.get("parity_schema"))
        single_bit_schema = _to_ecc_state(data.get("single_bit_schema"))
        double_bit_schema = _to_ecc_state(data.get("double_bit_schema"))
        poison_schema = _to_ecc_state(data.get("poison_schema"))

        ecc_block_state = data.get("ecc_block_state", {})
        ecc_block_state_final: Union[Dict[str, EccState], str]
        if isinstance(ecc_block_state, dict):
            parsed_blocks = {}
            for block_name, block_state in ecc_block_state.items():
                parsed_blocks[block_name] = _to_ecc_state(block_state)
            ecc_block_state_final = parsed_blocks
        elif isinstance(ecc_block_state, str):
            ecc_block_state_final = ecc_block_state
        else:
            ecc_block_state_final = {}

        try:
            return StaticRas(
                eeprom_version=eeprom_version,
                parity_schema=parity_schema,
                single_bit_schema=single_bit_schema,
                double_bit_schema=double_bit_schema,
                poison_schema=poison_schema,
                ecc_block_state=ecc_block_state_final,
            )
        except ValidationError:
            # Return default if validation fails
            return StaticRas(
                eeprom_version="N/A",
                parity_schema=EccState.NA,
                single_bit_schema=EccState.NA,
                double_bit_schema=EccState.NA,
                poison_schema=EccState.NA,
                ecc_block_state={},
            )

    def _parse_cache_info(self, cache_data: Union[dict, list]) -> list[StaticCacheInfoItem]:
        """Parse cache info data

        Args:
            cache_data (Union[dict, list]): the ``cache_info`` entry list from newer amd-smi,
                or the older ``cache`` block holding the entries under ``cache``

        Returns:
            list[StaticCacheInfoItem]: list of StaticCacheInfoItem instances
        """
        if isinstance(cache_data, list):
            cache_entries = cache_data
        elif isinstance(cache_data, dict) and isinstance(cache_data.get("cache"), list):
            cache_entries = cache_data["cache"]
        else:
            return []

        def _split_cache_properties(raw_properties: Any) -> list[str]:
            if isinstance(raw_properties, list):
                return [str(cache_property) for cache_property in raw_properties]
            if isinstance(raw_properties, str):
                property_names = [
                    property_name.strip()
                    for property_name in raw_properties.replace(";", ",").split(",")
                ]
                return [property_name for property_name in property_names if property_name]
            return []

        out: list[StaticCacheInfoItem] = []
        for cache_entry in cache_entries:
            if not isinstance(cache_entry, dict):
                continue

            cache_level = self._valueunit_req(cache_entry.get("cache_level"), "")
            max_num_cu_shared = self._valueunit_req(cache_entry.get("max_num_cu_shared"), "")
            num_cache_instance = self._valueunit_req(cache_entry.get("num_cache_instance"), "")
            raw_cache_size = cache_entry.get("cache_size")
            cache_properties = _split_cache_properties(cache_entry.get("cache_properties"))
            cache_acronym = cache_entry.get("cache_acronym")
            total_cache_size = cache_entry.get("total_cache_size")

            level_value = cache_level.value
            level_label = int(level_value) if isinstance(level_value, (int, float)) else level_value
            cache_label = ValueUnit(value=f"Label_{level_label}", unit="")

            try:
                # Newer amd-smi reports sizes as {"value", "unit"}; keep the unit
                cache_size = (
                    ValueUnit.model_validate(raw_cache_size)
                    if isinstance(raw_cache_size, dict)
                    else self._valueunit(raw_cache_size, "", required=False)
                )
                out.append(
                    StaticCacheInfoItem(
                        cache=cache_label,
                        cache_acronym=cache_acronym if cache_acronym else None,
                        cache_properties=cache_properties,
                        cache_size=cache_size,
                        cache_level=cache_level,
                        max_num_cu_shared=max_num_cu_shared,
                        num_cache_instance=num_cache_instance,
                        total_cache_size=total_cache_size if total_cache_size else None,
                    )
                )
            except ValidationError as err:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Bad cache info entry from amd-smi; skipping",
                    data={"entry": repr(cache_entry), "errors": err.errors(include_url=False)},
                    priority=EventPriority.WARNING,
                )
                continue

        return out

    def _parse_clock(self, data: dict) -> Optional[StaticClockData]:
        """Parse clock data

        Args:
            data (dict): Clock data from amd-smi

        Returns:
            Optional[StaticClockData]: StaticClockData instance or None
        """
        if not isinstance(data, dict):
            return None

        current = self._parse_current_level(data)
        freq_levels_raw = data.get("frequency_levels")
        if isinstance(freq_levels_raw, dict) and freq_levels_raw:
            try:
                levels = StaticFrequencyLevels.model_validate(freq_levels_raw)
                return StaticClockData.model_validate(
                    {"frequency_levels": levels, "current level": current}
                )
            except ValidationError as err:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Failed to parse static clock frequency_levels",
                    data={"errors": err.errors(include_url=False)},
                    priority=EventPriority.WARNING,
                )

        freqs_raw = data.get("frequency")
        if not isinstance(freqs_raw, list) or not freqs_raw:
            return None

        def _to_mhz(v: object) -> Optional[int]:
            x = self._to_number(v)
            if x is None:
                return None
            xf = float(x)
            if xf >= 1e7:
                return int(round(xf / 1_000_000.0))
            if xf >= 1e4:
                return int(round(xf / 1_000.0))
            return int(round(xf))

        freqs_mhz: list[int] = []
        for v in freqs_raw:
            mhz = _to_mhz(v)
            if mhz is not None:
                freqs_mhz.append(mhz)

        if not freqs_mhz:
            return None

        def _fmt(n: Optional[int]) -> Optional[str]:
            return None if n is None else f"{n} MHz"

        level0: str = _fmt(freqs_mhz[0]) or "0 MHz"
        level1: Optional[str] = _fmt(freqs_mhz[1]) if len(freqs_mhz) > 1 else None
        level2: Optional[str] = _fmt(freqs_mhz[2]) if len(freqs_mhz) > 2 else None

        try:
            levels = StaticFrequencyLevels.model_validate(
                {"Level 0": level0, "Level 1": level1, "Level 2": level2}
            )

            # Use the alias "current level" as defined in the model
            return StaticClockData.model_validate(
                {"frequency_levels": levels, "current level": current}
            )
        except ValidationError:
            return None

    def _parse_clock_dict(self, data: dict) -> Optional[dict[str, Union[StaticClockData, None]]]:
        """Parse clock data into dictionary structure

        Args:
            data (dict): Clock data from amd-smi

        Returns:
            Optional[dict[str, Union[StaticClockData, None]]]: dictionary of clock data or None
        """
        if not isinstance(data, dict):
            return None

        clock_dict: dict[str, Union[StaticClockData, None]] = {}

        for key, val in data.items():
            if val is None or (isinstance(val, str) and val.strip().upper() in {"N/A", "NA", ""}):
                clock_dict[str(key)] = None
                continue
            if isinstance(val, dict):
                parsed = self._parse_clock(val)
                if parsed is not None:
                    clock_dict[str(key)] = parsed

        if not clock_dict and (data.get("frequency") or data.get("frequency_levels")):
            parsed = self._parse_clock(data)
            if parsed is not None:
                clock_dict["clk"] = parsed

        return clock_dict if clock_dict else None

    def get_cper_data(self) -> tuple[List[FileModel], Dict[str, int]]:
        """Collect CPER data from amd-smi ras command and extract AFID for each file

        Returns:
            tuple[list[FileModel], dict[str, int]]: Tuple of (list of CPER files, dict mapping filenames to AFIDs)
                                                     Returns empty list and dict if not supported/available
        """
        try:
            AMD_SMI_CPER_FOLDER = "/tmp/amd_smi_cper"
            # Ensure the cper folder exists but is empty
            self._run_sut_cmd(
                f"mkdir -p {AMD_SMI_CPER_FOLDER} && rm -f {AMD_SMI_CPER_FOLDER}/*.cper && rm -f {AMD_SMI_CPER_FOLDER}/*.json",
                sudo=False,
            )
            # Run amd-smi ras command with sudo to collect CPER data
            cper_cmd_ret = self._run_sut_cmd(
                f"{self.AMD_SMI_EXE} {self.CMD_RAS.format(folder=AMD_SMI_CPER_FOLDER)}",
                sudo=True,
            )
            if cper_cmd_ret.exit_code != 0:
                # Command failed, return empty list and dict
                return [], {}
            cper_cmd = cper_cmd_ret.stdout
            # search that a CPER is actually created here
            regex_cper_search = re.findall(r"(\w+\.cper)", cper_cmd)
            if not regex_cper_search:
                # Early exit if no CPER files were created
                return [], {}
            # tar the cper folder
            self._run_sut_cmd(
                f"tar -czf {AMD_SMI_CPER_FOLDER}.tar.gz -C {AMD_SMI_CPER_FOLDER} .",
                sudo=True,
            )
            # Load the tar files
            cper_zip = self._read_sut_file(
                f"{AMD_SMI_CPER_FOLDER}.tar.gz",
                encoding=None,
                strip=False,
                log_artifact=True,
            )
            # Since encoding=None, this returns BinaryFileArtifact which has contents: bytes
            if hasattr(cper_zip, "contents"):
                io_bytes = io.BytesIO(cper_zip.contents)  # type: ignore[attr-defined]
            else:
                return [], {}
            del cper_zip  # Free memory after reading the file
            try:
                with TarFile.open(fileobj=io_bytes, mode="r:gz") as tar_file:
                    cper_data = []
                    cper_afids = {}
                    for member in tar_file.getmembers():
                        if member.isfile() and member.name.endswith(".cper"):
                            file_content = tar_file.extractfile(member)
                            if file_content is not None:
                                # Decode the content, ignoring errors to avoid issues with binary data
                                # that may not be valid UTF-8
                                file_content_bytes = file_content.read()
                            else:
                                file_content_bytes = b""
                            cper_data.append(
                                FileModel(
                                    file_contents=file_content_bytes,
                                    file_name=member.name,
                                )
                            )

                            cper_file_path = f"{AMD_SMI_CPER_FOLDER}/{member.name}"
                            afid = self._get_cper_afid(cper_file_path)
                            if afid is not None:
                                cper_afids[member.name] = afid

                # Since we do not log the cper data in the data model create an event informing the user if CPER created
                if cper_data:
                    self._log_event(
                        category=EventCategory.APPLICATION,
                        description="CPER data has been extracted from amd-smi",
                        data={
                            "cper_count": len(cper_data),
                            "afid_count": len(cper_afids),
                        },
                        priority=EventPriority.INFO,
                        console_log=True,
                    )
                return cper_data, cper_afids
            except Exception as e:
                self._log_event(
                    category=EventCategory.APPLICATION,
                    description="Error extracting cper data",
                    data={
                        "exception": get_exception_traceback(e),
                    },
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
                return [], {}
        except Exception as e:
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Error collecting CPER data",
                data={
                    "exception": get_exception_traceback(e),
                },
                priority=EventPriority.WARNING,
                console_log=False,
            )
            return [], {}

    def _get_cper_afid(self, cper_file_path: str) -> Optional[int]:
        """Get AFID from a CPER file using amd-smi ras --afid --cper-file command

        Args:
            cper_file_path (str): Path to the CPER file

        Returns:
            Optional[int]: AFID value or None if command fails or no value found
        """
        cmd = self.CMD_RAS_AFID.format(cper_file=shell_quote(cper_file_path))
        result = self._run_amd_smi(cmd)

        if result is None:
            self._log_event(
                category=EventCategory.APPLICATION,
                description=f"Failed to get AFID from CPER file: {cper_file_path}",
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return None

        try:
            afid = _parse_afid_output(result)
        except ValueError:
            self._log_event(
                category=EventCategory.APPLICATION,
                description=f"Failed to parse AFID value from output: {result}",
                data={"output": result, "cper_file": cper_file_path},
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return None
        if afid is None:
            self._log_event(
                category=EventCategory.APPLICATION,
                description=f"No AFID reported for CPER file: {cper_file_path}",
                data={"output": result, "cper_file": cper_file_path},
                priority=EventPriority.INFO,
                console_log=True,
            )
            return None
        self._log_event(
            category=EventCategory.APPLICATION,
            description=f"Successfully retrieved AFID from CPER file: {cper_file_path}",
            data={"afid": afid, "cper_file": cper_file_path},
            priority=EventPriority.INFO,
            console_log=True,
        )
        return afid

    def collect_data(
        self,
        args: Optional[AmdSmiCollectorArgs] = None,
    ) -> tuple[TaskResult, Optional[AmdSmiDataModel]]:
        """Collect AmdSmi data from system

        Args:
            args: Optional collector arguments. If cper_file_path is provided,
                  AFID will be extracted and stored in cper_afids dict.

        Returns:
            tuple[TaskResult, Optional[AmdSmiDataModel]]: task result and data model
        """

        if not self._check_amdsmi_installed():
            self._log_event(
                category=EventCategory.APPLICATION,
                description="amd-smi is not installed",
                priority=EventPriority.WARNING,
                console_log=True,
            )
            self.result.status = ExecutionStatus.NOT_RAN
            return self.result, None

        try:
            version = self._get_amdsmi_version()
            if version is not None:
                self.logger.info("amd-smi version: %s", version.version)
                self.logger.info("ROCm version: %s", version.rocm_version)

            amd_smi_data = self._get_amdsmi_data(args)

            if amd_smi_data is None:
                return self.result, None

            if args and args.cper_file_path:
                afid = self._get_cper_afid(args.cper_file_path)
                if afid is not None:
                    amd_smi_data.cper_afids[args.cper_file_path] = afid

            return self.result, amd_smi_data
        except Exception as e:
            self._log_event(
                category=EventCategory.APPLICATION,
                description="Error running amd-smi collector",
                data={"exception": get_exception_traceback(e)},
                priority=EventPriority.ERROR,
                console_log=True,
            )
            self.result.status = ExecutionStatus.EXECUTION_FAILURE
            return self.result, None

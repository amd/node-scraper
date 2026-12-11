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
import math
from collections import defaultdict
from typing import Any, Mapping, Optional, Union

from nodescraper.enums import EventCategory, EventPriority
from nodescraper.interfaces import DataAnalyzer
from nodescraper.models import TaskResult
from nodescraper.utils import unit_size_to_bytes

from .amdsmidata import (
    AmdSmiDataModel,
    AmdSmiMetric,
    AmdSmiStatic,
    EccData,
    EccState,
    Fabric,
    Fw,
    LinkStatusTable,
    Partition,
    Processes,
    ValueUnit,
    XgmiLinks,
    XgmiMetrics,
)
from .analyzer_args import AmdSmiAnalyzerArgs, PowerConfig
from .cper import CperAnalysisTaskMixin


def _gpu_mismatch_description(
    check_name: str,
    expected: object,
    actual_by_gpu: Mapping[int, object],
    *,
    unit: str = "",
) -> tuple[str, str]:
    """Return (event description, console details) for per-GPU expected vs actual."""
    gpu_ids = sorted(actual_by_gpu.keys())
    exp = f"{expected}{unit}" if unit else str(expected)
    per_gpu_short = ", ".join(f"GPU {gpu}={actual_by_gpu[gpu]}{unit}" for gpu in gpu_ids)
    description = f"{check_name} mismatch (expected {exp}): {per_gpu_short}"
    details = "; ".join(
        f"GPU {gpu}: expected {exp}, actual {actual_by_gpu[gpu]}{unit}" for gpu in gpu_ids
    )
    return description, details


def _gpu_unavailable_description(
    check_name: str,
    gpu_ids: list[int],
    *,
    expected: Optional[object] = None,
) -> tuple[str, str]:
    """Return (event description, console details) when a metric is missing per GPU."""
    gpus = sorted(gpu_ids)
    gpu_text = ", ".join(f"GPU {g}" for g in gpus)
    if expected is not None:
        description = f"{check_name} not available on {gpu_text} (expected {expected})"
    else:
        description = f"{check_name} not available on {gpu_text}"
    return description, description


def _umc_ecc_state(ecc_block_state: Union[dict, str]) -> Optional[EccState]:
    """Return the UMC block state from amd-smi static RAS data."""
    if not isinstance(ecc_block_state, dict):
        return None
    for name, state in ecc_block_state.items():
        if str(name).strip().upper() == "UMC":
            return state if isinstance(state, EccState) else None
    return None


def _vram_size_gib(size: ValueUnit) -> Optional[float]:
    """Convert an amd-smi VRAM size to GiB."""
    nbytes = unit_size_to_bytes(size.value, size.unit)
    if nbytes is None:
        return None
    return nbytes / (1024**3)


def _is_all_zeros(value: Union[str, list[str]]) -> bool:
    """Return True if every comma or space separated entry is zero."""
    values = value if isinstance(value, list) else [value]
    tokens = [tok for item in values for tok in str(item).replace(",", " ").split()]
    if not tokens:
        return False
    return all(set(tok) == {"0"} for tok in tokens)


def _static_mismatch_description(payload: dict[str, Any]) -> tuple[str, str]:
    """Build description/details from ``check_static_data`` per-GPU payload."""
    per_gpu = payload.get("per_gpu") or []
    if not per_gpu:
        return "amd-smi static data mismatch", "amd-smi static data mismatch"
    parts: list[str] = []
    for entry in per_gpu:
        gpu = entry["gpu"]
        for mm in entry.get("mismatches") or []:
            parts.append(
                f"GPU {gpu} {mm['field']}: expected {mm['expected']!s}, actual {mm['actual']!s}"
            )
    details = "; ".join(parts)
    summary = payload.get("summary") or {}
    gpus_affected = summary.get("gpus_affected", len(per_gpu))
    description = f"amd-smi static data mismatch on {gpus_affected} GPU(s): {details}"
    return description, details


class AmdSmiAnalyzer(CperAnalysisTaskMixin, DataAnalyzer[AmdSmiDataModel, None]):
    """Check AMD SMI Application data for PCIe, ECC errors, and CPER data."""

    DATA_MODEL = AmdSmiDataModel

    def check_expected_power_management(
        self,
        amdsmi_metric_data: list[AmdSmiMetric],
        expected_power_management: str,
    ) -> None:
        """Check amd-smi metric ``power_management`` matches the expected value per GPU.

        Args:
            amdsmi_metric_data: Per-GPU metric data from ``amd-smi metric``.
            expected_power_management: Expected value (e.g. ``DISABLED``).
        """
        expected = expected_power_management.strip().upper()
        mismatches: dict[int, str] = {}
        missing: list[int] = []

        for metric in amdsmi_metric_data:
            gpu = metric.gpu
            actual_raw = metric.power.power_management
            if actual_raw is None:
                missing.append(gpu)
                continue
            actual_str = str(actual_raw).strip()
            if actual_str.upper() in {"N/A", "NA", ""}:
                missing.append(gpu)
                continue
            if actual_str.upper() != expected:
                mismatches[gpu] = actual_str

        if missing:
            desc, details = _gpu_unavailable_description(
                "GPU power_management",
                missing,
                expected=expected_power_management,
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.WARNING,
                data={
                    "gpus": missing,
                    "expected_power_management": expected_power_management,
                    "details": details,
                },
                console_log=True,
            )

        if mismatches:
            desc, details = _gpu_mismatch_description(
                "GPU power_management",
                expected_power_management,
                mismatches,
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "gpus": list(mismatches.keys()),
                    "power_management_values": mismatches,
                    "expected_power_management": expected_power_management,
                    "details": details,
                },
                console_log=True,
            )

    def check_expected_max_power(
        self,
        amdsmi_static_data: list[AmdSmiStatic],
        expected_max_power: int,
    ):
        """Check against expected max power

        Args:
            amdsmi_static_data (list[AmdSmiStatic]): AmdSmiStatic data model
            expected_max_power (int): expected max power
        """
        incorrect_max_power_gpus: dict[int, Union[int, str, float]] = {}
        for gpu in amdsmi_static_data:
            limit = gpu.limit
            max_power_vu = limit.resolved_max_power() if limit is not None else None
            if max_power_vu is None or max_power_vu.value is None:
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=f"GPU {gpu.gpu}: max power limit not set (expected {expected_max_power} W)",
                    priority=EventPriority.WARNING,
                    data={
                        "gpu": gpu.gpu,
                        "expected_max_power": expected_max_power,
                        "details": (
                            f"GPU {gpu.gpu}: max power limit not set "
                            f"(expected {expected_max_power} W)"
                        ),
                    },
                    console_log=True,
                )
                continue
            max_power_value = max_power_vu.value
            try:
                max_power_float = float(max_power_value)
            except ValueError:
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=f"GPU: {gpu.gpu} has an invalid max power limit",
                    priority=EventPriority.ERROR,
                    data={
                        "gpu": gpu.gpu,
                        "max_power_value": max_power_value,
                    },
                )
                continue
            if max_power_float != expected_max_power:
                incorrect_max_power_gpus[gpu.gpu] = max_power_float
        if incorrect_max_power_gpus:
            desc, details = _gpu_mismatch_description(
                "GPU max power",
                expected_max_power,
                incorrect_max_power_gpus,
                unit=" W",
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "gpus": list(incorrect_max_power_gpus.keys()),
                    "max_power_values": incorrect_max_power_gpus,
                    "expected_max_power": expected_max_power,
                    "details": details,
                },
                console_log=True,
            )

    def check_power_cap_consistency(
        self,
        amdsmi_static_data: list[AmdSmiStatic],
        power_config: PowerConfig,
    ) -> None:
        """Check that all GPUs have the same resolved maximum power cap."""
        if power_config.power_cap_mismatch_allowed:
            return

        power_caps: dict[int, float] = {}
        for gpu in amdsmi_static_data:
            limit = gpu.limit
            max_power_vu = limit.resolved_max_power() if limit is not None else None
            if max_power_vu is None or max_power_vu.value is None:
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=f"GPU {gpu.gpu}: power cap is not available",
                    priority=EventPriority.WARNING,
                    data={"gpu": gpu.gpu},
                    console_log=True,
                )
                continue

            try:
                power_caps[gpu.gpu] = float(max_power_vu.value)
            except (TypeError, ValueError):
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=f"GPU {gpu.gpu}: power cap is invalid",
                    priority=EventPriority.WARNING,
                    data={"gpu": gpu.gpu, "power_cap": max_power_vu.value},
                    console_log=True,
                )

        if len(power_caps) < 2:
            return

        expected_power_cap = next(iter(power_caps.values()))
        mismatched_power_caps = {
            gpu: power_cap
            for gpu, power_cap in power_caps.items()
            if power_cap != expected_power_cap
        }
        if mismatched_power_caps:
            desc, details = _gpu_mismatch_description(
                "GPU power cap",
                expected_power_cap,
                mismatched_power_caps,
                unit=" W",
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "gpus": list(mismatched_power_caps.keys()),
                    "power_caps": power_caps,
                    "mismatched_power_caps": mismatched_power_caps,
                    "expected_power_cap": expected_power_cap,
                    "details": details,
                },
                console_log=True,
            )

    def check_expected_driver_version(
        self,
        amdsmi_static_data: list[AmdSmiStatic],
        expected_driver_version: str,
    ) -> None:
        """Check expectecd driver version

        Args:
            amdsmi_static_data (list[AmdSmiStatic]): AmdSmiStatic data model
            expected_driver_version (str): expected driver version
        """
        bad_driver_gpus: list[int] = []

        versions_by_gpu: dict[int, Optional[str]] = {}
        for gpu in amdsmi_static_data:
            ver: Optional[str] = None
            if gpu.driver is not None:
                ver = gpu.driver.version
            versions_by_gpu[gpu.gpu] = ver
            if ver != expected_driver_version:
                bad_driver_gpus.append(gpu.gpu)

        if bad_driver_gpus:
            bad_versions = {g: versions_by_gpu[g] for g in bad_driver_gpus}
            desc, details = _gpu_mismatch_description(
                "GPU driver version",
                expected_driver_version,
                bad_versions,
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "gpus": bad_driver_gpus,
                    "driver_version": bad_versions,
                    "expected_driver_version": expected_driver_version,
                    "details": details,
                },
                console_log=True,
            )

    def check_amdsmi_metric_pcie(
        self,
        amdsmi_metric_data: list[AmdSmiMetric],
        l0_to_recovery_count_error_threshold: int,
        l0_to_recovery_count_warning_threshold: int,
    ):
        """Check PCIe metrics for link errors

        Checks for PCIe link width, speed, replays, recoveries, and NAKs.
        Expected width/speeds should come from SKU info.

        Args:
            amdsmi_metric_data (list[AmdSmiMetric]): AmdSmiMetric data model
            l0_to_recovery_count_error_threshold (int): Threshold for error events
            l0_to_recovery_count_warning_threshold (int): Threshold for warning events
        """
        for metric in amdsmi_metric_data:
            pcie_data = metric.pcie
            gpu = metric.gpu

            if pcie_data.width is not None and pcie_data.width != 16:
                self._log_event(
                    category=EventCategory.IO,
                    description=f"GPU: {gpu} PCIe width is not x16",
                    priority=EventPriority.ERROR,
                    data={"gpu": gpu, "pcie_width": pcie_data.width, "expected": 16},
                    console_log=True,
                )

            if pcie_data.speed is not None and pcie_data.speed.value is not None:
                try:
                    speed_val = float(pcie_data.speed.value)
                    if speed_val != 32.0:
                        self._log_event(
                            category=EventCategory.IO,
                            description=f"GPU: {gpu} PCIe link speed is not Gen5 (32 GT/s)",
                            priority=EventPriority.ERROR,
                            data={
                                "gpu": gpu,
                                "pcie_speed": speed_val,
                                "expected": 32.0,
                            },
                            console_log=True,
                        )
                except (ValueError, TypeError):
                    pass

            if pcie_data.replay_count is not None and pcie_data.replay_count > 0:
                self._log_event(
                    category=EventCategory.IO,
                    description=f"GPU: {gpu} has PCIe replay count: {pcie_data.replay_count}",
                    priority=EventPriority.WARNING,
                    data={"gpu": gpu, "replay_count": pcie_data.replay_count},
                    console_log=True,
                )

            if (
                pcie_data.replay_roll_over_count is not None
                and pcie_data.replay_roll_over_count > 0
            ):
                self._log_event(
                    category=EventCategory.IO,
                    description=f"GPU: {gpu} has PCIe replay rollover count: {pcie_data.replay_roll_over_count}",
                    priority=EventPriority.WARNING,
                    data={
                        "gpu": gpu,
                        "replay_roll_over_count": pcie_data.replay_roll_over_count,
                    },
                    console_log=True,
                )

            if pcie_data.l0_to_recovery_count is not None:
                if pcie_data.l0_to_recovery_count > l0_to_recovery_count_error_threshold:
                    self._log_event(
                        category=EventCategory.IO,
                        description=f"GPU: {gpu} has {pcie_data.l0_to_recovery_count} L0 recoveries",
                        priority=EventPriority.ERROR,
                        data={
                            "gpu": gpu,
                            "l0_to_recovery_count": pcie_data.l0_to_recovery_count,
                            "error_threshold": l0_to_recovery_count_error_threshold,
                        },
                        console_log=True,
                    )
                elif pcie_data.l0_to_recovery_count > l0_to_recovery_count_warning_threshold:
                    self._log_event(
                        category=EventCategory.IO,
                        description=f"GPU: {gpu} has {pcie_data.l0_to_recovery_count} L0 recoveries",
                        priority=EventPriority.WARNING,
                        data={
                            "gpu": gpu,
                            "l0_to_recovery_count": pcie_data.l0_to_recovery_count,
                            "warning_threshold": l0_to_recovery_count_warning_threshold,
                        },
                        console_log=True,
                    )

            if pcie_data.nak_sent_count is not None and pcie_data.nak_sent_count > 0:
                self._log_event(
                    category=EventCategory.IO,
                    description=f"GPU: {gpu} has sent {pcie_data.nak_sent_count} PCIe NAKs",
                    priority=EventPriority.WARNING,
                    data={"gpu": gpu, "nak_sent_count": pcie_data.nak_sent_count},
                    console_log=True,
                )

            if pcie_data.nak_received_count is not None and pcie_data.nak_received_count > 0:
                self._log_event(
                    category=EventCategory.IO,
                    description=f"GPU: {gpu} has received {pcie_data.nak_received_count} PCIe NAKs",
                    priority=EventPriority.WARNING,
                    data={
                        "gpu": gpu,
                        "nak_received_count": pcie_data.nak_received_count,
                    },
                    console_log=True,
                )

    def check_amdsmi_metric_ecc_totals(self, amdsmi_metric_data: list[AmdSmiMetric]):
        """Check ECC totals for all GPUs

        Raises errors for uncorrectable errors, warnings for correctable and deferred.

        Args:
            amdsmi_metric_data (list[AmdSmiMetric]): AmdSmiMetric data model
        """
        for metric in amdsmi_metric_data:
            ecc_totals = metric.ecc
            gpu = metric.gpu

            ecc_checks: list[tuple[EventPriority, Optional[int], str]] = [
                (
                    EventPriority.WARNING,
                    ecc_totals.total_correctable_count,
                    "Total correctable ECC errors",
                ),
                (
                    EventPriority.ERROR,
                    ecc_totals.total_uncorrectable_count,
                    "Total uncorrectable ECC errors",
                ),
                (
                    EventPriority.WARNING,
                    ecc_totals.total_deferred_count,
                    "Total deferred ECC errors",
                ),
                (
                    EventPriority.WARNING,
                    ecc_totals.cache_correctable_count,
                    "Cache correctable ECC errors",
                ),
                (
                    EventPriority.ERROR,
                    ecc_totals.cache_uncorrectable_count,
                    "Cache uncorrectable ECC errors",
                ),
            ]

            for priority, count, desc in ecc_checks:
                if count is not None and count > 0:
                    details = f"GPU {gpu}: {desc} count={count}"
                    self._log_event(
                        category=EventCategory.RAS,
                        description=details,
                        priority=priority,
                        data={
                            "gpu": gpu,
                            "error_count": count,
                            "error_type": desc,
                            "details": details,
                        },
                        console_log=True,
                    )

    def check_gpu_memory(
        self,
        amdsmi_metric_data: Optional[list[AmdSmiMetric]],
        minimum_available_percent: float,
    ) -> None:
        """Check the minimum free VRAM percentage for each GPU."""
        if amdsmi_metric_data is None or len(amdsmi_metric_data) == 0:
            self._log_event(
                category=EventCategory.PLATFORM,
                description="No AMD SMI metric data available",
                priority=EventPriority.WARNING,
                data={"amdsmi_metric_data": amdsmi_metric_data},
            )
            return
        for metric in amdsmi_metric_data:
            memory = metric.mem_usage
            total_vram = memory.total_vram if memory is not None else None
            free_vram = memory.free_vram if memory is not None else None
            values = {
                "gpu": metric.gpu,
                "total_vram": total_vram.value if total_vram is not None else None,
                "free_vram": free_vram.value if free_vram is not None else None,
                "unit": total_vram.unit if total_vram is not None else None,
                "minimum_available_percent": minimum_available_percent,
            }

            if total_vram is None or free_vram is None:
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=f"GPU {metric.gpu} VRAM information is unavailable",
                    priority=EventPriority.WARNING,
                    data=values,
                    console_log=True,
                )
                continue

            try:
                total_value = float(total_vram.value)
                free_value = float(free_vram.value)
            except (TypeError, ValueError):
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=(
                        f"GPU {metric.gpu} was not able to parse available VRAM from memory usage"
                    ),
                    priority=EventPriority.WARNING,
                    data=values,
                    console_log=True,
                )
                continue

            if (
                not math.isfinite(total_value)
                or not math.isfinite(free_value)
                or total_value <= 0
                or free_value < 0
                or total_vram.unit != free_vram.unit
            ):
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=(
                        f"GPU {metric.gpu} VRAM values are invalid "
                        f"(total={total_vram.value} {total_vram.unit}, "
                        f"free={free_vram.value} {free_vram.unit})"
                    ),
                    priority=EventPriority.WARNING,
                    data=values,
                    console_log=True,
                )
                continue

            available_percent = free_value / total_value * 100
            if available_percent < minimum_available_percent:
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=(
                        f"GPU {metric.gpu} free VRAM is {available_percent:.2f}% "
                        f"(minimum {minimum_available_percent:.2f}%)"
                    ),
                    priority=EventPriority.WARNING,
                    data={
                        **values,
                        "available_percent": available_percent,
                    },
                    console_log=True,
                )

    def check_min_hbm_gib_per_gpu(
        self, amdsmi_static_data: list[AmdSmiStatic], minimum_gib: float
    ) -> None:
        """Require each GPU's static VRAM size to be at least minimum_gib."""
        short: dict[int, float] = {}
        unavailable: list[int] = []
        for gpu_data in amdsmi_static_data:
            size = gpu_data.vram.size if gpu_data.vram is not None else None
            gib = _vram_size_gib(size) if size is not None else None
            if gib is None:
                unavailable.append(gpu_data.gpu)
            elif gib < minimum_gib:
                short[gpu_data.gpu] = round(gib, 2)

        if unavailable:
            desc, details = _gpu_unavailable_description(
                "HBM size",
                unavailable,
                expected=f"{minimum_gib} GiB",
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "gpus": unavailable,
                    "min_hbm_gib_per_gpu": minimum_gib,
                    "details": details,
                },
                console_log=True,
            )
        if short:
            desc, details = _gpu_mismatch_description(
                "HBM size",
                minimum_gib,
                short,
                unit=" GiB",
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "hbm_gib_by_gpu": short,
                    "min_hbm_gib_per_gpu": minimum_gib,
                    "details": details,
                },
                console_log=True,
            )

    def check_umc_ras_enabled(self, amdsmi_static_data: list[AmdSmiStatic]) -> None:
        """Require UMC RAS to be enabled when per-block data is available.

        Args:
            amdsmi_static_data: Static amd-smi data for each GPU.

        Returns:
            None.
        """
        unavailable: list[int] = []
        not_enabled: dict[int, str] = {}
        for gpu_data in amdsmi_static_data:
            block_states = gpu_data.ras.ecc_block_state
            if not isinstance(block_states, dict):
                unavailable.append(gpu_data.gpu)
                continue
            umc_state = _umc_ecc_state(block_states)
            if umc_state is None:
                unavailable.append(gpu_data.gpu)
            elif umc_state != EccState.ENABLED:
                not_enabled[gpu_data.gpu] = umc_state.value

        if unavailable:
            self._log_event(
                category=EventCategory.RAS,
                description="UMC RAS state is unavailable for one or more GPUs",
                priority=EventPriority.ERROR,
                data={"gpus": unavailable},
                console_log=True,
            )
        if not_enabled:
            desc, details = _gpu_mismatch_description(
                "UMC RAS (HBM ECC)",
                "ENABLED",
                not_enabled,
            )
            self._log_event(
                category=EventCategory.RAS,
                description=desc,
                priority=EventPriority.ERROR,
                data={"umc_ras_by_gpu": not_enabled, "details": details},
                console_log=True,
            )

    def check_amdsmi_metric_ecc(self, amdsmi_metric_data: list[AmdSmiMetric]):
        """Check ECC counts in all blocks for all GPUs

        Raises errors for uncorrectable errors, warnings for correctable and deferred.

        Args:
            amdsmi_metric_data (list[AmdSmiMetric]): AmdSmiMetric data model
        """
        for metric in amdsmi_metric_data:
            gpu = metric.gpu
            ecc_blocks = metric.ecc_blocks

            # Skip if ecc_blocks is a string (e.g., "N/A") or empty
            if isinstance(ecc_blocks, str) or not ecc_blocks:
                continue

            for block_name, ecc_data in ecc_blocks.items():
                if not isinstance(ecc_data, EccData):
                    continue

                if ecc_data.correctable_count is not None and ecc_data.correctable_count > 0:
                    self._log_event(
                        category=EventCategory.RAS,
                        description=f"GPU: {gpu} has correctable ECC errors in block {block_name}",
                        priority=EventPriority.WARNING,
                        data={
                            "gpu": gpu,
                            "block": block_name,
                            "correctable_count": ecc_data.correctable_count,
                        },
                        console_log=True,
                    )

                if ecc_data.uncorrectable_count is not None and ecc_data.uncorrectable_count > 0:
                    self._log_event(
                        category=EventCategory.RAS,
                        description=f"GPU: {gpu} has uncorrectable ECC errors in block {block_name}",
                        priority=EventPriority.ERROR,
                        data={
                            "gpu": gpu,
                            "block": block_name,
                            "uncorrectable_count": ecc_data.uncorrectable_count,
                        },
                        console_log=True,
                    )

                if ecc_data.deferred_count is not None and ecc_data.deferred_count > 0:
                    self._log_event(
                        category=EventCategory.RAS,
                        description=f"GPU: {gpu} has deferred ECC errors in block {block_name}",
                        priority=EventPriority.WARNING,
                        data={
                            "gpu": gpu,
                            "block": block_name,
                            "deferred_count": ecc_data.deferred_count,
                        },
                        console_log=True,
                    )

    def expected_gpu_processes(
        self, processes_data: Optional[list[Processes]], max_num_processes: int
    ):
        """Check the number of GPU processes running

        Args:
            processes_data (Optional[list[Processes]]): list of processes per GPU
            max_num_processes (int): max number of expected processes
        """
        gpu_exceeds_num_processes: dict[int, int] = {}
        if processes_data is None or len(processes_data) == 0:
            self._log_event(
                category=EventCategory.PLATFORM,
                description="No GPU processes data available",
                priority=EventPriority.WARNING,
                data={"processes_data": processes_data},
                console_log=True,
            )
            return
        for process in processes_data:
            if len(process.process_list) == 0 or isinstance(
                process.process_list[0].process_info, str
            ):
                # Skip if there are no processes
                continue

            process_count = len(process.process_list)
            if process_count > max_num_processes:
                gpu_exceeds_num_processes[process.gpu] = process_count

        if gpu_exceeds_num_processes:
            desc, details = _gpu_mismatch_description(
                "GPU process count",
                max_num_processes,
                gpu_exceeds_num_processes,
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "gpu_exceeds_num_processes": gpu_exceeds_num_processes,
                    "expected_max_processes": max_num_processes,
                    "details": details,
                },
                console_log=True,
            )

    def static_consistancy_check(self, amdsmi_static_data: list[AmdSmiStatic]):
        """Check consistency of expected data

        Args:
            amdsmi_static_data (list[AmdSmiStatic]): AmdSmiStatic data model
        """
        consistancy_data: dict[str, Union[set[str], set[int]]] = {
            "market_name": {gpu.asic.market_name for gpu in amdsmi_static_data},
            "vendor_id": {gpu.asic.vendor_id for gpu in amdsmi_static_data},
            "vendor_name": {gpu.asic.vendor_name for gpu in amdsmi_static_data},
            "subvendor_id": {gpu.asic.subvendor_id for gpu in amdsmi_static_data},
            "subsystem_id": {gpu.asic.subsystem_id for gpu in amdsmi_static_data},
            "device_id": {gpu.asic.device_id for gpu in amdsmi_static_data},
            "rev_id": {gpu.asic.rev_id for gpu in amdsmi_static_data},
            "num_compute_units": {str(gpu.asic.num_compute_units) for gpu in amdsmi_static_data},
            "target_graphics_version": {
                gpu.asic.target_graphics_version for gpu in amdsmi_static_data
            },
        }
        for key, value in consistancy_data.items():
            if len(value) > 1:
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description=f"{key} is not consistent across all GPUs",
                    priority=EventPriority.WARNING,
                    data={
                        "field": key,
                        "non_consistent_values": value,
                    },
                )

    def check_static_data(
        self,
        amdsmi_static_data: list[AmdSmiStatic],
        vendor_id: Optional[str],
        subvendor_id: Optional[str],
        device_id: tuple[Optional[str], Optional[str]],
        subsystem_id: tuple[Optional[str], Optional[str]],
        sku_name: Optional[str],
    ) -> None:
        """Check expected static data

        Args:
            amdsmi_static_data (list[AmdSmiStatic]): AmdSmiStatic data
            vendor_id (Optional[str]): expected vendor_id
            subvendor_id (Optional[str]): expected subvendor_id
            device_id (tuple[Optional[str], Optional[str]]): expected device_id
            subsystem_id (tuple[Optional[str], Optional[str]]): expected subsystem_id
            sku_name (Optional[str]): expected sku_name
        """

        mismatches: list[tuple[int, str, str, str]] = []

        expected_data: dict[str, Optional[str]] = {
            "vendor_id": vendor_id,
            "subvendor_id": subvendor_id,
            "vendor_name": "Advanced Micro Devices Inc",
            "market_name": sku_name,
        }

        for gpu_data in amdsmi_static_data:
            collected_data: dict[str, str] = {
                "vendor_id": gpu_data.asic.vendor_id,
                "subvendor_id": gpu_data.asic.subvendor_id,
                "vendor_name": gpu_data.asic.vendor_name,
                "market_name": gpu_data.asic.market_name,
            }

            for key, expected in expected_data.items():
                if expected is None:
                    continue
                actual = collected_data[key]
                if expected not in actual:
                    mismatches.append((gpu_data.gpu, key, expected, actual))
                    break

            if device_id[0] is not None and device_id[1] is not None:
                dev_actual = gpu_data.asic.device_id
                if (
                    device_id[0].upper() not in dev_actual.upper()
                    and device_id[1].upper() not in dev_actual.upper()
                ):
                    mismatches.append(
                        (
                            gpu_data.gpu,
                            "device_id",
                            f"{device_id[0]}|{device_id[1]}",
                            dev_actual,
                        )
                    )

            if subsystem_id[0] is not None and subsystem_id[1] is not None:
                subsys_actual = gpu_data.asic.subsystem_id
                if (
                    subsystem_id[0].upper() not in subsys_actual.upper()
                    and subsystem_id[1].upper() not in subsys_actual.upper()
                ):
                    mismatches.append(
                        (
                            gpu_data.gpu,
                            "subsystem_id",
                            f"{subsystem_id[0]}|{subsystem_id[1]}",
                            subsys_actual,
                        )
                    )

        if mismatches:
            payload = self._format_static_mismatch_payload(mismatches)
            desc, details = _static_mismatch_description(payload)
            payload["details"] = details
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data=payload,
                console_log=True,
            )

    def _format_static_mismatch_payload(
        self,
        mismatches: list[tuple[int, str, str, str]],
    ) -> dict[str, Any]:
        """Helper function for pretty printing mismatch in expected data

        Args:
            mismatches (list[tuple[int, str, str, str]]): mismatched data per GPU

        Returns:
            dict[str, Any]: dict of mismatched data per GPU
        """
        per_gpu: dict[int, list[dict[str, str]]] = defaultdict(list)
        field_set: set[str] = set()

        for gpu, field, expected, actual in mismatches:
            field_set.add(field)
            per_gpu[gpu].append({"field": field, "expected": expected, "actual": actual})

        per_gpu_list: list[dict[str, Any]] = [
            {"gpu": gpu, "mismatches": entries}
            for gpu, entries in sorted(per_gpu.items(), key=lambda kv: kv[0])
        ]

        return {
            "summary": {
                "gpus_affected": len(per_gpu),
                "fields": sorted(field_set),
                "total_mismatches": sum(len(v) for v in per_gpu.values()),
            },
            "per_gpu": per_gpu_list,
        }

    def check_firmware_versions(
        self,
        amdsmi_fw_data: Optional[list[Fw]],
        expected_firmware_versions: dict[str, str],
    ) -> None:
        """Check that each GPU reports the expected version for each ``fw_id``."""
        if not expected_firmware_versions:
            return
        if amdsmi_fw_data is None or len(amdsmi_fw_data) == 0:
            self._log_event(
                category=EventCategory.PLATFORM,
                description="No AMD SMI firmware data available",
                priority=EventPriority.WARNING,
                data={"amdsmi_fw_data": amdsmi_fw_data},
            )
            return
        mismatches: list[dict[str, object]] = []
        missing: list[dict[str, object]] = []
        for fw_data in amdsmi_fw_data:
            gpu = fw_data.gpu
            if isinstance(fw_data.fw_list, str):
                for fw_id in expected_firmware_versions:
                    missing.append({"gpu": gpu, "fw_id": fw_id})
                continue
            actual_by_id = {item.fw_id: item.fw_version for item in fw_data.fw_list}
            for fw_id, expected_ver in expected_firmware_versions.items():
                if fw_id not in actual_by_id:
                    missing.append({"gpu": gpu, "fw_id": fw_id})
                elif actual_by_id[fw_id] != expected_ver:
                    mismatches.append(
                        {
                            "gpu": gpu,
                            "fw_id": fw_id,
                            "expected": expected_ver,
                            "actual": actual_by_id[fw_id],
                        }
                    )

        if mismatches or missing:
            detail_parts: list[str] = []
            for item in mismatches:
                detail_parts.append(
                    f"GPU {item['gpu']} {item['fw_id']}: "
                    f"expected {item['expected']!s}, actual {item['actual']!s}"
                )
            for item in missing:
                detail_parts.append(f"GPU {item['gpu']} {item['fw_id']}: missing")
            details = "; ".join(detail_parts)
            description = f"GPU firmware version mismatch: {details}"
            self._log_event(
                category=EventCategory.FW,
                description=description,
                priority=EventPriority.ERROR,
                data={
                    "expected_firmware_versions": expected_firmware_versions,
                    "mismatches": mismatches,
                    "missing": missing,
                    "details": details,
                },
                console_log=True,
            )

    def check_expected_memory_partition_mode(
        self,
        partition_data: Optional[Partition],
        expected_memory_partition_mode: Optional[str],
        expected_compute_partition_mode: Optional[str],
    ):
        """Check expected mem partition mode

        Args:
            partition_data (Optional[Partition]): data model
            expected_memory_partition_mode (Optional[str]): expected mem partition mode
            expected_compute_partition_mode (Optional[str]): expected compute partition mode
        """
        if partition_data is None:
            self._log_event(
                category=EventCategory.PLATFORM,
                description="No AMD SMI Partition data not available",
                priority=EventPriority.WARNING,
            )
            return
        bad_memory_partition_mode_gpus = []
        for partition_current in partition_data.memory_partition:
            if (
                expected_memory_partition_mode is not None
                and partition_current.partition_type != expected_memory_partition_mode
            ):
                bad_memory_partition_mode_gpus.append(
                    {
                        "gpu_id": partition_current.gpu_id,
                        "memory_partition_mode": partition_current.partition_type,
                    }
                )

        for compute_current in partition_data.compute_partition:
            if (
                expected_compute_partition_mode is not None
                and compute_current.partition_type != expected_compute_partition_mode
            ):
                bad_memory_partition_mode_gpus.append(
                    {
                        "gpu_id": compute_current.gpu_id,
                        "compute_partition_mode": compute_current.partition_type,
                    }
                )

        if bad_memory_partition_mode_gpus:
            mismatch_by_gpu: dict[int, str] = {}
            for entry in bad_memory_partition_mode_gpus:
                gpu_id = int(entry["gpu_id"])  # type: ignore[arg-type]
                if "memory_partition_mode" in entry:
                    mismatch_by_gpu[gpu_id] = (
                        f"memory={entry['memory_partition_mode']!s} "
                        f"(expected {expected_memory_partition_mode!s})"
                    )
                if "compute_partition_mode" in entry:
                    compute_detail = (
                        f"compute={entry['compute_partition_mode']!s} "
                        f"(expected {expected_compute_partition_mode!s})"
                    )
                    mismatch_by_gpu[gpu_id] = (
                        f"{mismatch_by_gpu[gpu_id]}; {compute_detail}"
                        if gpu_id in mismatch_by_gpu
                        else compute_detail
                    )
            desc, details = _gpu_mismatch_description(
                "GPU partition mode",
                f"memory={expected_memory_partition_mode!s}, "
                f"compute={expected_compute_partition_mode!s}",
                mismatch_by_gpu,
            )
            self._log_event(
                category=EventCategory.PLATFORM,
                description=desc,
                priority=EventPriority.ERROR,
                data={
                    "actual_partition_data": bad_memory_partition_mode_gpus,
                    "expected_memory_partition_mode": expected_memory_partition_mode,
                    "expected_compute_partition_mode": expected_compute_partition_mode,
                    "details": details,
                },
                console_log=True,
            )

    def check_expected_xgmi_link_speed(
        self,
        xgmi_metric: Optional[list[XgmiMetrics]],
        expected_xgmi_speed: Optional[list[float]] = None,
    ):
        """Check the XGMI link speed for all GPUs

        Args:
            xgmi_metric (Optional[list[XgmiMetrics]]): XGMI metrics data
            expected_xgmi_speed (Optional[list[float]]): List of expected XGMI speeds (GT/s)
        """
        if xgmi_metric is None or len(xgmi_metric) == 0:
            self._log_event(
                category=EventCategory.IO,
                description="XGMI link speed data is not available and cannot be checked",
                priority=EventPriority.WARNING,
                data={"xgmi_metric": xgmi_metric},
            )
            return

        if expected_xgmi_speed is None or len(expected_xgmi_speed) == 0:
            self._check_xgmi_link_metrics_consistency(xgmi_metric)
            return

        for xgmi_data in xgmi_metric:
            link_metric = xgmi_data.link_metrics
            try:
                if link_metric.bit_rate is None or link_metric.bit_rate.value is None:
                    details = (
                        f"GPU {xgmi_data.gpu}: XGMI link speed not available "
                        f"(expected {expected_xgmi_speed} GT/s)"
                    )
                    self._log_event(
                        category=EventCategory.IO,
                        description=details,
                        priority=EventPriority.ERROR,
                        data={
                            "gpu": xgmi_data.gpu,
                            "expected_xgmi_speed": expected_xgmi_speed,
                            "xgmi_bit_rate": (
                                link_metric.bit_rate.unit if link_metric.bit_rate else "N/A"
                            ),
                            "details": details,
                        },
                        console_log=True,
                    )
                    continue

                xgmi_float = float(link_metric.bit_rate.value)
            except (ValueError, TypeError):
                details = (
                    f"GPU {xgmi_data.gpu}: XGMI link speed is not a valid number "
                    f"(expected {expected_xgmi_speed} GT/s)"
                )
                self._log_event(
                    category=EventCategory.IO,
                    description=details,
                    priority=EventPriority.ERROR,
                    data={
                        "gpu": xgmi_data.gpu,
                        "expected_xgmi_speed": expected_xgmi_speed,
                        "xgmi_bit_rate": (
                            link_metric.bit_rate.value if link_metric.bit_rate else "N/A"
                        ),
                        "details": details,
                    },
                    console_log=True,
                )
                continue

            expected_floats = [float(e) for e in expected_xgmi_speed]
            if xgmi_float not in expected_floats:
                details = (
                    f"GPU {xgmi_data.gpu}: XGMI link speed {xgmi_float} GT/s "
                    f"not in expected {expected_xgmi_speed} GT/s"
                )
                self._log_event(
                    category=EventCategory.IO,
                    description=details,
                    priority=EventPriority.ERROR,
                    data={
                        "expected_xgmi_speed": expected_xgmi_speed,
                        "xgmi_bit_rate": xgmi_float,
                        "gpu": xgmi_data.gpu,
                        "details": details,
                    },
                    console_log=True,
                )

    @staticmethod
    def _format_xgmi_value_unit(value_unit: Optional[ValueUnit]) -> Optional[str]:
        """Format an XGMI ValueUnit as a comparable "<float> <unit>" string.

        Args:
            value_unit (Optional[ValueUnit]): bit_rate or max_bandwidth value

        Returns:
            Optional[str]: formatted string, or None when the value is missing or non-numeric
        """
        if value_unit is None or value_unit.value is None:
            return None
        try:
            return f"{float(value_unit.value):g} {value_unit.unit}".strip()
        except (TypeError, ValueError):
            return None

    def _check_xgmi_link_metrics_consistency(self, xgmi_metric: list[XgmiMetrics]) -> None:
        """Check XGMI link_metrics (bit_rate, max_bandwidth) agree across all GPUs.

        Used when no expected XGMI speed is configured: the collected link_metrics
        are compared against each other instead of against a reference value.

        Args:
            xgmi_metric (list[XgmiMetrics]): XGMI metrics data
        """
        bit_rates: dict[int, Optional[str]] = {}
        max_bandwidths: dict[int, Optional[str]] = {}
        for xgmi_data in xgmi_metric:
            bit_rates[xgmi_data.gpu] = self._format_xgmi_value_unit(xgmi_data.link_metrics.bit_rate)
            max_bandwidths[xgmi_data.gpu] = self._format_xgmi_value_unit(
                xgmi_data.link_metrics.max_bandwidth
            )

        if all(bit_rate is None for bit_rate in bit_rates.values()):
            self._log_event(
                category=EventCategory.IO,
                description=(
                    "Expected XGMI link speed not set and no XGMI bit rate reported; "
                    "skipping XGMI link speed analysis"
                ),
                priority=EventPriority.INFO,
            )
            return

        for metric_name, per_gpu in (
            ("link speed", bit_rates),
            ("max bandwidth", max_bandwidths),
        ):
            missing = sorted(gpu for gpu, metric_value in per_gpu.items() if metric_value is None)
            distinct = sorted(
                {metric_value for metric_value in per_gpu.values() if metric_value is not None}
            )
            if metric_name == "max bandwidth" and not distinct:
                # max_bandwidth is optional in amd-smi output; nothing to compare
                continue
            if len(distinct) > 1 or missing:
                details = f"XGMI {metric_name} differs across GPUs: values {distinct}" + (
                    f", not reported for GPU(s) {missing}" if missing else ""
                )
                self._log_event(
                    category=EventCategory.IO,
                    description=details,
                    priority=EventPriority.ERROR,
                    data={
                        "metric": metric_name,
                        "per_gpu": {
                            str(gpu): metric_value for gpu, metric_value in sorted(per_gpu.items())
                        },
                        "details": details,
                    },
                )

    def check_fabric(
        self,
        fabric_data: Optional[list[Fabric]],
        expected_accel_state: str = "ACTIVE",
        expected_fabric_type: str = "UALOE",
    ) -> None:
        """Check fabric state, type, pod IDs and accelerator maps for all GPUs

        Args:
            fabric_data (Optional[list[Fabric]]): fabric data from amd-smi fabric
            expected_accel_state (str): expected accel_state value
            expected_fabric_type (str): expected fabric_type value
        """
        if not fabric_data:
            self._log_event(
                category=EventCategory.NETWORK,
                description="Fabric data is not available and cannot be checked",
                priority=EventPriority.WARNING,
                data={"fabric": fabric_data},
            )
            return

        expected_state = expected_accel_state.strip().upper()
        expected_type = expected_fabric_type.strip().upper()
        issues: list[dict[str, Any]] = []

        def _add(gpu: int, field: str, expected: object, actual: object) -> None:
            issues.append(
                {
                    "gpu": gpu,
                    "field": field,
                    "expected": str(expected),
                    "actual": str(actual),
                }
            )

        for entry in fabric_data:
            info = entry.fabric_info
            gpu = entry.gpu
            accel_state = info.accel_state if info else None
            if accel_state is None or accel_state.strip().upper() != expected_state:
                _add(gpu, "accel_state", expected_state, accel_state or "N/A")
                if accel_state == "UNCONFIGURED":
                    # Skip all other fabric checks for this GPU if it is unconfigured
                    continue

            fabric_type = info.fabric_type if info else None
            if fabric_type is None or fabric_type.strip().upper() != expected_type:
                _add(gpu, "fabric_type", expected_type, fabric_type or "N/A")

            ppod_id = info.ppod_id if info else None
            if ppod_id is None or set(ppod_id) <= {"0", "-"}:
                _add(gpu, "ppod_id", "non-zero", ppod_id or "N/A")

            for field in ("local_accelerators", "local_active_accelerators"):
                value = getattr(info, field) if info else None
                if value is None or _is_all_zeros(value):
                    _add(gpu, field, "non-zero", value if value is not None else "N/A")

            for field in ("ppod_size", "vpod_size"):
                value = getattr(info, field) if info else None
                if not value:
                    _add(gpu, field, "non-zero", value if value is not None else "N/A")

        if issues:
            gpus_affected = len({i["gpu"] for i in issues})
            details = "; ".join(
                f"GPU {item['gpu']} {item['field']}: expected {item['expected']}, "
                f"actual {item['actual']}"
                for item in issues
            )
            self._log_event(
                category=EventCategory.NETWORK,
                description=f"Fabric data mismatch on {gpus_affected} GPU(s)",
                priority=EventPriority.ERROR,
                data={
                    "expected_accel_state": expected_state,
                    "expected_fabric_type": expected_type,
                    "mismatches": issues,
                    "details": details,
                },
                console_log=True,
            )

    def check_xgmi_or_peer_links_status(self, xgmi_links: Optional[list[XgmiLinks]]) -> None:
        """Check XGMI or peer-link status: U passes, SELF is ignored, D/X warn."""
        if not xgmi_links:
            self._log_event(
                category=EventCategory.IO,
                description="XGMI/peer link data is not available and cannot be checked",
                priority=EventPriority.WARNING,
                data={"xgmi_links": xgmi_links},
                console_log=True,
            )
            return

        down_links: list[dict[str, Any]] = []
        degraded_links: list[dict[str, Any]] = []
        healthy_link_count = 0
        for gpu_links in xgmi_links:
            for link_index, status in enumerate(gpu_links.link_status):
                if status == LinkStatusTable.SELF:
                    continue
                link_data = {
                    "gpu": gpu_links.gpu,
                    "link_index": link_index,
                    "status": status.value,
                }
                if status == LinkStatusTable.DOWN:
                    down_links.append(link_data)
                elif status == LinkStatusTable.DISABLED:
                    degraded_links.append(link_data)
                elif status == LinkStatusTable.UP:
                    healthy_link_count += 1

        if not down_links and not degraded_links and healthy_link_count > 0:
            self._log_event(
                category=EventCategory.IO,
                description="All XGMI/peer GPU links are working fine",
                priority=EventPriority.INFO,
                data={"healthy_link_count": healthy_link_count},
                console_log=True,
            )

        if down_links:
            self._log_event(
                category=EventCategory.IO,
                description=(f"XGMI/peer links contain {len(down_links)} down/error links"),
                priority=EventPriority.WARNING,
                data={
                    "down_links": down_links,
                    "link_error_count": len(down_links),
                },
                console_log=True,
            )

        if degraded_links:
            self._log_event(
                category=EventCategory.IO,
                description=(
                    f"XGMI/peer links contain {len(degraded_links)} " "disabled/degraded links"
                ),
                priority=EventPriority.WARNING,
                data={
                    "degraded_links": degraded_links,
                },
                console_log=True,
            )

    def analyze_data(
        self, data: AmdSmiDataModel, args: Optional[AmdSmiAnalyzerArgs] = None
    ) -> TaskResult:
        """Analyze the amdsmi data against expected data

        Args:
            data (AmdSmiDataModel): the AmdSmi data model
            args (_type_, optional): optional AmdSmi analyzer args. Defaults to None.

        Returns:
            TaskResult: the result of the analysis indicating weather the AmdSmi data model
            matched the expected data
        """

        if args is None:
            args = AmdSmiAnalyzerArgs()

        if data.metric is not None and len(data.metric) > 0:
            if args.expected_power_management:
                self.check_expected_power_management(data.metric, args.expected_power_management)
            if args.l0_to_recovery_count_error_threshold is not None:
                self.check_amdsmi_metric_pcie(
                    data.metric,
                    args.l0_to_recovery_count_error_threshold,
                    args.l0_to_recovery_count_warning_threshold or 1,
                )
            self.check_amdsmi_metric_ecc_totals(data.metric)
            self.check_amdsmi_metric_ecc(data.metric)

        if args.gpu_memory:
            self.check_gpu_memory(
                data.metric,
                args.gpu_memory.minimum_available_percent,
            )

        if args.expected_gpu_processes:
            self.expected_gpu_processes(data.process, args.expected_gpu_processes)

        if data.static is None or len(data.static) == 0:
            self._log_event(
                category=EventCategory.PLATFORM,
                description="No AMD SMI static data available",
                priority=EventPriority.WARNING,
                data={"amdsmi_static_data": data.static},
            )
            if args.min_hbm_gib_per_gpu is not None or args.ecc_required:
                self._log_event(
                    category=EventCategory.PLATFORM,
                    description="AMD SMI static data is required for HBM size and ECC gates",
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
        else:
            if args.expected_max_power:
                self.check_expected_max_power(data.static, args.expected_max_power)
            if args.power:
                self.check_power_cap_consistency(data.static, args.power)
            if args.expected_driver_version:
                self.check_expected_driver_version(data.static, args.expected_driver_version)

            self.static_consistancy_check(data.static)
            if (
                self.system_info.sku
                and args.devid_ep
                and args.devid_ep_vf
                and args.vendorid_ep
                and args.check_static_data
            ) or args.check_static_data:
                self.check_static_data(
                    data.static,
                    args.vendorid_ep,
                    args.vendorid_ep,
                    (args.devid_ep, args.devid_ep),
                    (args.devid_ep, args.devid_ep),
                    sku_name=args.sku_name,
                )
            if args.min_hbm_gib_per_gpu is not None:
                self.check_min_hbm_gib_per_gpu(data.static, args.min_hbm_gib_per_gpu)
            if args.ecc_required:
                self.check_umc_ras_enabled(data.static)

        if args.expected_memory_partition_mode or args.expected_compute_partition_mode:
            self.check_expected_memory_partition_mode(
                data.partition,
                args.expected_memory_partition_mode,
                args.expected_compute_partition_mode,
            )

        if args.expected_firmware_versions:
            self.check_firmware_versions(data.firmware, args.expected_firmware_versions)

        if data.cper_data:
            self.analyzer_cpers(
                {
                    file_model_obj.file_name: io.BytesIO(file_model_obj.file_contents)
                    for file_model_obj in data.cper_data
                },
                analysis_range_start=args.analysis_range_start,
                analysis_range_end=args.analysis_range_end,
            )

        if data.xgmi_metric and len(data.xgmi_metric) > 0:
            self.check_expected_xgmi_link_speed(
                data.xgmi_metric, expected_xgmi_speed=args.expected_xgmi_speed
            )

        if data.fabric and args.check_fabric:
            self.check_fabric(
                data.fabric,
                expected_accel_state=args.expected_accel_state,
                expected_fabric_type=args.expected_fabric_type,
            )

        if args.check_xgmi_or_peer_links_status:
            self.check_xgmi_or_peer_links_status(data.xgmi_link)

        return self.result

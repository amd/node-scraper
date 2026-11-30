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
from typing import Optional

from nodescraper.base import InBandDataCollector
from nodescraper.connection.inband import TextFileArtifact
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus, OSFamily
from nodescraper.models import TaskResult

from .sysctldata import SysctlDataModel

# sysctl -a lines are "key = value"; the value may contain "=".
_SYSCTL_LINE = re.compile(r"^(\S+)\s*=\s*(.*)$")


class SysctlCollector(InBandDataCollector[SysctlDataModel, None]):
    """Collect sysctl kernel VM settings and the full sysctl -a dump."""

    DATA_MODEL = SysctlDataModel
    CMD = "sysctl -n"
    CMD_ALL = "sysctl -a"

    def _checked_fields(self) -> list[str]:
        """Return the integer sysctl fields the analyzer compares.

        Returns:
            Model field names, excluding the full settings map.
        """
        return [name for name in SysctlDataModel.model_fields if name != "settings"]

    def _parse_sysctl_a(self, stdout: str) -> dict[str, str]:
        """Parse sysctl -a output into key and value pairs.

        Args:
            stdout: Raw sysctl -a stdout.

        Returns:
            Setting name to value. A repeated name keeps the later value.
        """
        settings: dict[str, str] = {}
        for line in stdout.splitlines():
            match = _SYSCTL_LINE.match(line.strip())
            if match:
                settings[match.group(1)] = match.group(2).strip()
        return settings

    def _apply_checked_fields(self, settings: dict[str, str]) -> dict:
        """Copy integer analyzer fields out of a sysctl map.

        Args:
            settings: Setting name to raw value.

        Returns:
            Model field values, including the settings map.
        """
        values: dict = {"settings": settings}
        for field_name in self._checked_fields():
            sysctl_key = field_name.replace("_", ".", 1)
            raw = settings.get(sysctl_key)
            if raw is None:
                self._log_event(
                    category=EventCategory.OS,
                    description=f"Error checking Linux system setting : {sysctl_key}",
                    data={"system_setting": sysctl_key, "exit_code": None},
                    priority=EventPriority.WARNING,
                    console_log=True,
                )
                continue
            try:
                values[field_name] = int(raw)
            except ValueError:
                self._log_event(
                    category=EventCategory.OS,
                    description=f"Invalid integer value for {sysctl_key}",
                    data={"stdout": raw},
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
        return values

    def _read_checked_fields(self) -> dict:
        """Read each analyzer field with sysctl -n.

        Returns:
            Model field values for the keys that returned an integer.
        """
        values: dict = {}
        settings: dict[str, str] = {}
        for field_name in self._checked_fields():
            sysctl_key = field_name.replace("_", ".", 1)
            res = self._run_sut_cmd(f"{self.CMD} {sysctl_key}")
            if res.exit_code == 0:
                raw = res.stdout.strip()
                settings[sysctl_key] = raw
                try:
                    values[field_name] = int(raw)
                except ValueError:
                    self._log_event(
                        category=EventCategory.OS,
                        description=f"Invalid integer value for {sysctl_key}",
                        data={"stdout": res.stdout},
                        priority=EventPriority.ERROR,
                        console_log=True,
                    )
            else:
                self._log_event(
                    category=EventCategory.OS,
                    description=f"Error checking Linux system setting : {sysctl_key}",
                    data={"system_setting": sysctl_key, "exit_code": res.exit_code},
                    priority=EventPriority.WARNING,
                    console_log=True,
                )
        if settings:
            values["settings"] = settings
        return values

    def _store(
        self, values: dict, artifact_text: str
    ) -> tuple[TaskResult, Optional[SysctlDataModel]]:
        """Save a successful sysctl read.

        Args:
            values: Model field values.
            artifact_text: Text written to the sysctl log artifact.

        Returns:
            Task result and the sysctl data model.
        """
        sysctl_data = SysctlDataModel(**values)
        self.result.artifacts.append(
            TextFileArtifact(filename="sysctl_a.txt", contents=artifact_text)
        )
        self._log_event(
            category="OS",
            description="Sysctl settings read",
            data=sysctl_data.model_dump(exclude={"settings"}),
            priority=EventPriority.INFO,
        )
        self.result.message = "SYSCTL data collected"
        self.result.status = (
            ExecutionStatus.ERROR
            if any(event.priority >= EventPriority.ERROR for event in self.result.events)
            else ExecutionStatus.OK
        )
        return self.result, sysctl_data

    def collect_data(
        self,
        args=None,
    ) -> tuple[TaskResult, Optional[SysctlDataModel]]:
        """Collect sysctl VM tuning values and the full sysctl -a dump."""
        if self.system_info.os_family == OSFamily.WINDOWS:
            self._log_event(
                category=EventCategory.OS,
                description="Windows is not supported for sysctl collection.",
                priority=EventPriority.WARNING,
                console_log=True,
            )
            return self.result, None

        dump = self._run_sut_cmd(self.CMD_ALL)
        settings = self._parse_sysctl_a(dump.stdout)
        if settings:
            if dump.exit_code != 0:
                self._log_event(
                    category=EventCategory.OS,
                    description="sysctl -a exited nonzero; keeping stdout",
                    data={"exit_code": dump.exit_code},
                    priority=EventPriority.WARNING,
                    console_log=True,
                )
            return self._store(self._apply_checked_fields(settings), dump.stdout)

        values = self._read_checked_fields()
        if values:
            artifact_text = "\n".join(
                f"{key} = {value}" for key, value in values["settings"].items()
            )
            return self._store(values, artifact_text + "\n")

        self._log_event(
            category=EventCategory.OS,
            description="Sysctl settings not read",
            priority=EventPriority.CRITICAL,
        )
        self.result.message = "Sysctl settings not read"
        self.result.status = ExecutionStatus.ERROR
        return self.result, None

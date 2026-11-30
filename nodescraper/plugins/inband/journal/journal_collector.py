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
import json
from typing import Optional

from pydantic import ValidationError

from nodescraper.base import InBandDataCollector
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus, OSFamily
from nodescraper.models import TaskResult
from nodescraper.utils import get_exception_details, shell_quote

from .collector_args import JournalCollectorArgs
from .journaldata import JournalData, JournalJsonEntry


def _entry_sort_key(entry: JournalJsonEntry) -> tuple[bool, float]:
    """Order entries by realtime timestamp, with untimed entries last.

    Args:
        entry: Journal entry to order.

    Returns:
        Tuple of missing-timestamp flag and epoch seconds.
    """
    if entry.REALTIME_TIMESTAMP is None:
        return (True, 0.0)
    return (False, entry.REALTIME_TIMESTAMP.timestamp())


class JournalCollector(InBandDataCollector[JournalData, JournalCollectorArgs]):
    """Read journal log via journalctl."""

    SUPPORTED_OS_FAMILY = {OSFamily.LINUX}
    DATA_MODEL = JournalData
    CMD = "journalctl --no-pager --system --output=short-iso"
    CMD_JSON = "journalctl --no-pager --system --output=json"

    def _boot_offsets(self, args: Optional[JournalCollectorArgs]) -> list[Optional[int]]:
        """Return the boot offsets to read.

        Args:
            args: Collector arguments.

        Returns:
            Offsets for journalctl -b. None means the current boot with no -b flag.
        """
        if args is None or not args.boot:
            return [None]
        return list(args.boot)

    def _journal_command(self, base: str, boot: Optional[int]) -> str:
        """Build a journalctl command for one boot.

        Args:
            base: journalctl command without a boot selector.
            boot: Boot offset. None omits -b.

        Returns:
            The command string.
        """
        if boot is None:
            return base
        return f"{base} -b {shell_quote(str(boot))}"

    def _read_with_journalctl(
        self, boot: Optional[int] = None, *, failure_priority: EventPriority = EventPriority.ERROR
    ):
        """Read journal logs using journalctl.

        Args:
            boot: Boot offset. None reads the current boot.
            failure_priority: Priority used when journalctl fails.

        Returns:
            Journal text, or None when the command fails.
        """

        cmd = self._journal_command(self.CMD, boot)
        try:
            res = self._run_sut_cmd(cmd, sudo=True, log_artifact=False, strip=False)

        except ValidationError as val_err:
            self._log_event(
                category=EventCategory.OS,
                description="Exception while running journalctl",
                data=get_exception_details(val_err),
                priority=EventPriority.ERROR,
                console_log=True,
            )
            self.result.message = "Could not read journalctl data"
            self.result.status = ExecutionStatus.ERROR
            return None

        if res.exit_code != 0:
            self._log_event(
                category=EventCategory.OS,
                description="Error reading journalctl",
                data={"command": res.command, "exit_code": res.exit_code, "boot": boot},
                priority=failure_priority,
                console_log=True,
            )
            self.result.message = "Could not read journalctl data"
            if failure_priority >= EventPriority.ERROR:
                self.result.status = ExecutionStatus.ERROR
            return None

        return res.stdout

    def _read_with_journalctl_json(
        self, boot: Optional[int] = None, *, failure_priority: EventPriority = EventPriority.ERROR
    ) -> Optional[list[JournalJsonEntry]]:
        """Read journal logs in JSON format using journalctl.

        Args:
            boot: Boot offset. None reads the current boot.
            failure_priority: Priority used when journalctl fails.

        Returns:
            Parsed journal entries, or None when the command fails.
        """

        cmd = self._journal_command(self.CMD_JSON, boot)
        try:
            res = self._run_sut_cmd(cmd, sudo=True, log_artifact=False, strip=False)

        except ValidationError as val_err:
            self._log_event(
                category=EventCategory.OS,
                description="Exception while running journalctl JSON",
                data=get_exception_details(val_err),
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return None

        if res.exit_code != 0:
            self._log_event(
                category=EventCategory.OS,
                description="Error reading journalctl JSON",
                data={"command": res.command, "exit_code": res.exit_code, "boot": boot},
                priority=failure_priority,
                console_log=True,
            )
            return None

        # Parse JSON entries
        json_entries: list[JournalJsonEntry] = []
        for line in res.stdout.splitlines():
            if not line.strip():
                continue
            try:
                entry_dict = json.loads(line)
                json_entries.append(JournalJsonEntry(**entry_dict))
            except (json.JSONDecodeError, ValidationError) as e:
                self._log_event(
                    category=EventCategory.OS,
                    description="Failed to parse journal JSON entry",
                    data={"error": str(e), "line": line[:200]},
                    priority=EventPriority.WARNING,
                    console_log=False,
                )
                continue

        return json_entries

    def collect_data(
        self,
        args: Optional[JournalCollectorArgs] = None,
    ) -> tuple[TaskResult, Optional[JournalData]]:
        """Collect journal logs

        Args:
            args (_type_, optional): Collection args. Defaults to None.

        Returns:
            tuple[TaskResult, Optional[JournalData]]: Tuple of results and data model or none.
        """
        if args is None:
            args = JournalCollectorArgs()

        offsets = self._boot_offsets(args)
        failure_priority = EventPriority.ERROR if len(offsets) == 1 else EventPriority.WARNING
        logs: list[str] = []
        journal_logs: dict[str, str] = {}
        json_entries: list[JournalJsonEntry] = []
        failures = 0
        for boot in offsets:
            journal_log = self._read_with_journalctl(boot, failure_priority=failure_priority)
            journal_json = self._read_with_journalctl_json(boot, failure_priority=failure_priority)
            if not journal_log:
                failures += 1
                continue
            label = "current" if boot is None else str(boot)
            journal_logs[label] = journal_log
            if len(offsets) > 1:
                logs.append(f"===== boot {label} =====\n{journal_log}")
            else:
                logs.append(journal_log)
            if journal_json:
                json_entries.extend(journal_json)

        if not logs:
            self.result.status = ExecutionStatus.ERROR
            self.result.message = "Could not read journalctl data"
            return self.result, None

        if failures:
            self.result.status = ExecutionStatus.WARNING
            self.result.message = f"Journal data collected for {len(logs)} of {len(offsets)} boots"
        else:
            self.result.message = self.result.message or "Journal data collected"
        json_entries.sort(key=_entry_sort_key)
        return self.result, JournalData(
            journal_log="\n".join(logs),
            journal_logs=journal_logs,
            journal_content_json=json_entries,
        )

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
from typing import Optional

from nodescraper.base import InBandDataCollector
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus, OSFamily
from nodescraper.models import TaskResult
from nodescraper.utils import shell_quote

from .collector_args import DmesgTriageCollectorArgs
from .dmesg_triage_data import DmesgTriageDataModel, KfdProcessDump

KFD_PROC_PATH = "/sys/class/kfd/kfd/proc"

# Same pattern used by DmesgPlugin's hung-task ErrorRegex.
_HANG_SIGNATURE = r"INFO:\s+task \S+:\d+ blocked for more than \d+ seconds"


def _parse_kfd_pids(ls_output: str) -> list[str]:
    return [entry.strip() for entry in ls_output.split() if entry.strip().isdigit()]


class DmesgTriageCollector(InBandDataCollector[DmesgTriageDataModel, DmesgTriageCollectorArgs]):
    """Collect KFD queue state and backtraces for processes with open KFD file descriptors."""

    DATA_MODEL = DmesgTriageDataModel
    SUPPORTED_OS_FAMILY: set[OSFamily] = {OSFamily.LINUX}

    CMD_LIST_PROCS = f"ls {KFD_PROC_PATH} 2>/dev/null"
    CMD_HANG_CHECK = f"dmesg 2>/dev/null | grep -iE '{_HANG_SIGNATURE}'"

    def collect_data(
        self, args: Optional[DmesgTriageCollectorArgs] = None
    ) -> tuple[TaskResult, Optional[DmesgTriageDataModel]]:
        if args is None:
            args = DmesgTriageCollectorArgs()

        if args.skip_sudo:
            self.result.message = "Skipping sudo plugin"
            self.result.status = ExecutionStatus.NOT_RAN
            return self.result, None

        hang_check = self._run_sut_cmd(self.CMD_HANG_CHECK, sudo=True)
        if not hang_check.stdout.strip():
            self.result.status = ExecutionStatus.OK
            self.result.message = "No hang signature found in dmesg; skipping KFD dump"
            return self.result, DmesgTriageDataModel()

        list_result = self._run_sut_cmd(self.CMD_LIST_PROCS)
        pids = _parse_kfd_pids(list_result.stdout)[: args.max_pids]

        if not pids:
            self.result.status = ExecutionStatus.OK
            self.result.message = "No KFD processes found"
            return self.result, DmesgTriageDataModel()

        dumps: list[KfdProcessDump] = []
        for pid in pids:
            queues_res = self._run_sut_cmd(
                f"timeout -k 5 {shell_quote(str(args.timeout_seconds))} {shell_quote(args.rocgdb_path)}"
                f" -batch -p {shell_quote(pid)} -ex 'info queues' 2>&1 || true",
                sudo=True,
                timeout=args.timeout_seconds + 15,
            )
            backtrace_res = self._run_sut_cmd(
                f"timeout {shell_quote(str(args.timeout_seconds))} gdb"
                f" -batch -p {shell_quote(pid)} -ex 'thread apply all bt 15' 2>&1 | tail -80 || true"
            )
            dumps.append(
                KfdProcessDump(
                    pid=pid,
                    queues=queues_res.stdout,
                    backtrace=backtrace_res.stdout,
                )
            )

        self._log_event(
            category=EventCategory.OS,
            description=f"KFD hang dump collected for {len(dumps)} process(es)",
            data={"pids": pids},
            priority=EventPriority.INFO,
        )
        self.result.status = ExecutionStatus.OK
        self.result.message = f"KFD hang dump collected for {len(dumps)} process(es)"
        return self.result, DmesgTriageDataModel(dumps=dumps)

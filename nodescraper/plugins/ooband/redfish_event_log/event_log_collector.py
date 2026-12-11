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
from datetime import datetime, timezone
from typing import Optional

from nodescraper.base import RedfishDataCollector
from nodescraper.connection.redfish.redfish_clear_log import (
    _parse_clear_endpoint,
    clear_redfish_logs,
)
from nodescraper.enums import (
    EventCategory,
    EventPriority,
    ExecutionStatus,
    SystemInteractionLevel,
)
from nodescraper.models import TaskResult
from nodescraper.plugins.ooband.log_service_entries import read_log_service_entries

from .collector_args import RedfishEventLogCollectorArgs
from .event_log_data import EventLogEntry, RedfishEventLogDataModel, parse_created

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)


class RedfishEventLogCollector(
    RedfishDataCollector[RedfishEventLogDataModel, RedfishEventLogCollectorArgs]
):
    """Reads every entry from a Redfish LogService's Entries collection."""

    DATA_MODEL = RedfishEventLogDataModel

    DOCUMENTATION_COLLECTION_ITEMS: tuple[str, ...] = (
        "Redfish GET of <collection_args.log_service_path>/Entries, paged with $skip until "
        "Members@odata.count is reached; each page is saved as an artifact.",
        "Entries are sorted newest first by Created; collection_args.max_entries keeps only the newest N.",
        "Optional LogService.ClearLog after collection (collection_args.clear_logs_after_collection).",
    )

    def collect_data(
        self, args: Optional[RedfishEventLogCollectorArgs] = None
    ) -> tuple[TaskResult, Optional[RedfishEventLogDataModel]]:
        """Read the LogService entries and return them newest first."""
        if args is None:
            args = RedfishEventLogCollectorArgs()
        entries_path = f"{args.log_service_path.rstrip('/')}/Entries"

        read = read_log_service_entries(self._run_redfish_get, entries_path, args.max_pages)
        for warning in read.warnings:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=warning,
                priority=EventPriority.WARNING,
                console_log=True,
            )
        if read.error is not None:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Could not read {entries_path}: {read.error}",
                priority=EventPriority.ERROR,
                console_log=True,
            )
            self.result.message = f"EventLog: could not read {entries_path}"
            self.result.status = ExecutionStatus.EXECUTION_FAILURE
            return self.result, None

        entries = sorted(
            (EventLogEntry.from_redfish(m) for m in read.members),
            key=lambda e: parse_created(e.created) or _OLDEST,
            reverse=True,
        )
        if args.max_entries:
            entries = entries[: args.max_entries]
        total = read.reported_count or len(read.members)

        self.result.message = f"EventLog: {len(entries)} of {total} entries from {entries_path}"
        self.result.status = ExecutionStatus.OK
        if not read.complete:
            self.result.status = ExecutionStatus.WARNING
            self.result.message += f" (read {len(read.members)}; pagination stopped early)"

        if args.clear_logs_after_collection:
            if self.system_interaction_level >= SystemInteractionLevel.INTERACTIVE:
                self._clear_log_service(args.log_service_path)
            else:
                self.logger.debug(
                    "Skipping log clear: system_interaction_level is %s (requires INTERACTIVE)",
                    self.system_interaction_level.name,
                )

        return self.result, RedfishEventLogDataModel(
            log_service_path=args.log_service_path,
            total_count=total,
            entries=entries,
        )

    def _clear_log_service(self, log_service_path: str) -> None:
        """POST LogService.ClearLog to the log service if it advertises the action.

        Args:
            log_service_path: Redfish path to the LogService.
        """
        svc_res = self._run_redfish_get(log_service_path, log_artifact=False)
        if not svc_res.success or not svc_res.data:
            self.logger.debug("Skipping log clear: could not GET log service %s", log_service_path)
            return
        endpoint = _parse_clear_endpoint(svc_res.data)
        if endpoint is None:
            self.logger.debug("LogService %s does not advertise ClearLog action", log_service_path)
            return
        clear_results = clear_redfish_logs(self.connection, [endpoint], self.logger)
        if clear_results and clear_results[0].success:
            self.result.message += "; cleared log store"
        elif clear_results:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Failed to clear log store {endpoint.path}: {clear_results[0].error}",
                priority=EventPriority.WARNING,
                console_log=True,
            )
            if self.result.status == ExecutionStatus.OK:
                self.result.status = ExecutionStatus.WARNING
                self.result.message += "; log clear failed"

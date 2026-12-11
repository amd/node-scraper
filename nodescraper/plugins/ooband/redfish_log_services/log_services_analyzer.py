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
import fnmatch
from typing import Optional

from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.interfaces import DataAnalyzer
from nodescraper.models import TaskResult

from .analyzer_args import LogServicesAnalyzerArgs
from .log_service_data import LogServiceResult, LogServicesDataModel


def _matches_any_pattern(service_id: str, patterns: list[str]) -> bool:
    """Return True when the service Id matches at least one case-insensitive glob pattern.

    Args:
        service_id: LogService Id to test.
        patterns: Glob patterns to match against.

    Returns:
        True when any pattern matches.
    """
    return any(
        fnmatch.fnmatchcase(service_id.casefold(), pattern.casefold()) for pattern in patterns
    )


class LogServicesAnalyzer(DataAnalyzer[LogServicesDataModel, LogServicesAnalyzerArgs]):
    """Report collection completeness without interpreting LogEntry contents."""

    DATA_MODEL = LogServicesDataModel

    DOCUMENTATION_ANALYSIS_ITEMS: tuple[str, ...] = (
        "Report ERROR when no LogService was collected, when a service matching "
        "required_non_empty_service_ids holds zero entries, or when a pattern in "
        "required_non_empty_service_ids matches no collected LogService.",
        "Report WARNING for incomplete entry reads, incomplete discovery, unmatched selectors, "
        "or failed services.",
        "Do not decode PostCodes or interpret LogEntry severity.",
    )

    def analyze_data(
        self,
        data: LogServicesDataModel,
        args: Optional[LogServicesAnalyzerArgs] = None,
    ) -> TaskResult:
        """Check collection completeness and set the status from the collected data.

        Args:
            data: LogServices collection output.
            args: Expectations for which services must hold entries. Defaults are used when None.

        Returns:
            The task result with status and message set.
        """
        if args is None:
            args = LogServicesAnalyzerArgs()
        required_empty = self._find_required_empty_services(data, args)
        required_unmatched = self._find_unmatched_required_patterns(data, args)
        incomplete = [service for service in data.services.values() if not service.complete]

        for service in required_empty:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"LogService {service.path} is required to hold entries but returned zero",
                data={"path": service.path},
                priority=EventPriority.ERROR,
                console_log=True,
            )
        for pattern in required_unmatched:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"No collected LogService matches required pattern {pattern}",
                data={"pattern": pattern},
                priority=EventPriority.ERROR,
                console_log=True,
            )
        for service in incomplete:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=(
                    f"LogService {service.path} was read incompletely "
                    f"({service.read_count} of {service.reported_count or '?'} read)"
                ),
                data={"path": service.path},
                priority=EventPriority.WARNING,
                console_log=True,
            )

        counts = ", ".join(
            f"{service.path}={service.read_count}" for service in data.services.values()
        )
        self.result.message = f"LogServices completeness: {counts or 'no services collected'}"
        self.result.status = self._determine_status(
            data, required_empty, required_unmatched, incomplete
        )
        return self.result

    def _find_unmatched_required_patterns(
        self, data: LogServicesDataModel, args: LogServicesAnalyzerArgs
    ) -> list[str]:
        """Return the required_non_empty_service_ids patterns that match no collected service.

        Args:
            data: LogServices collection output.
            args: Analyzer args with required_non_empty_service_ids.

        Returns:
            The patterns that no collected service Id matches.
        """
        collected_ids = [service.service_id for service in data.services.values()]
        return [
            pattern
            for pattern in args.required_non_empty_service_ids
            if not any(_matches_any_pattern(service_id, [pattern]) for service_id in collected_ids)
        ]

    def _find_required_empty_services(
        self, data: LogServicesDataModel, args: LogServicesAnalyzerArgs
    ) -> list[LogServiceResult]:
        """Return the complete services that must hold entries but read zero.

        Args:
            data: LogServices collection output.
            args: Analyzer args with required_non_empty_service_ids.

        Returns:
            The services that break a required_non_empty_service_ids pattern.
        """
        return [
            service
            for service in data.services.values()
            if service.complete
            and service.read_count == 0
            and _matches_any_pattern(service.service_id, args.required_non_empty_service_ids)
        ]

    def _determine_status(
        self,
        data: LogServicesDataModel,
        required_empty: list[LogServiceResult],
        required_unmatched: list[str],
        incomplete: list[LogServiceResult],
    ) -> ExecutionStatus:
        """Pick the status: ERROR for missing required data, WARNING for gaps, else OK.

        Args:
            data: LogServices collection output.
            required_empty: Services that must hold entries but read zero.
            required_unmatched: Required patterns that match no collected service.
            incomplete: Services that were not read completely.

        Returns:
            The execution status for the analysis.
        """
        if not data.services or required_empty or required_unmatched:
            return ExecutionStatus.ERROR
        if (
            incomplete
            or data.incomplete_discovery_messages
            or data.unmatched_selectors
            or data.failed_services
        ):
            return ExecutionStatus.WARNING
        return ExecutionStatus.OK

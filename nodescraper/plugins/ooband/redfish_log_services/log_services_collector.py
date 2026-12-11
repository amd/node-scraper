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
from __future__ import annotations

import fnmatch
from datetime import datetime, timezone
from typing import Any, Optional, Union

from pydantic import ValidationError

from nodescraper.base import RedfishDataCollector
from nodescraper.connection.redfish import (
    DiscoveredLogService,
    discover_log_services_with_status,
    is_reference_only,
    normalize_redfish_path,
)
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.models import TaskResult
from nodescraper.plugins.ooband.log_service_entries import read_log_service_entries
from nodescraper.plugins.ooband.redfish_event_log.event_log_data import parse_created

from .collector_args import LogServicesCollectorArgs
from .log_service_data import (
    LogServiceFailure,
    LogServiceResult,
    LogServicesDataModel,
    PostCodeEntry,
    StandardLogEntry,
)

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)
_DISCOVERY_INCOMPLETE_MESSAGE = "LogService discovery was incomplete; some services may be missing"


def _service_id(path: str, data: dict[str, Any]) -> str:
    return str(data.get("Id") or path.rstrip("/").rsplit("/", 1)[-1])


def _numeric_id(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


class LogServicesCollector(RedfishDataCollector[LogServicesDataModel, LogServicesCollectorArgs]):
    """Discover selected Redfish LogServices and read every Entries page."""

    DATA_MODEL = LogServicesDataModel

    DOCUMENTATION_COLLECTION_ITEMS: tuple[str, ...] = (
        "Discover LogServices below Systems and Managers only when service_selectors is set, "
        "and select them by case-insensitive Id glob.",
        "Read each selected <LogService>/Entries collection with $skip pagination; preserve each "
        "raw page as an artifact.",
        "Resolve bare @odata.id entries with single GETs, up to max_reference_reads per service.",
        "Parse PostCode MessageArgs as boot count, time offset, and raw PostCode without decoding "
        "the PostCode.",
        "Sort entries newest first and retain at most collection_args.max_entries typed entries "
        "per service.",
    )

    def collect_data(
        self, args: Optional[LogServicesCollectorArgs] = None
    ) -> tuple[TaskResult, Optional[LogServicesDataModel]]:
        """Read the selected LogServices and return their entries and completeness.

        Args:
            args: Selectors, explicit paths and read limits. Defaults are used when None.

        Returns:
            The task result and the collected data, or None when no service was collected.
        """
        if args is None:
            args = LogServicesCollectorArgs()
        discovered, incomplete_discovery_messages = self._discover_log_services(args)
        selected, unmatched = self._select_services(discovered, args)
        for selector in unmatched:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"No discovered LogService matched required selector {selector!r}",
                priority=EventPriority.WARNING,
                console_log=True,
            )

        services: dict[str, LogServiceResult] = {}
        failed_services: dict[str, LogServiceFailure] = {}
        for path, service_id in selected.items():
            outcome = self._read_service(path, service_id, args)
            if isinstance(outcome, LogServiceFailure):
                failed_services[path] = outcome
            else:
                services[path] = outcome

        self._summarize_collection(
            services, failed_services, unmatched, incomplete_discovery_messages
        )
        if not services:
            return self.result, None
        return self.result, LogServicesDataModel(
            services=services,
            failed_services=failed_services,
            unmatched_selectors=unmatched,
            incomplete_discovery_messages=incomplete_discovery_messages,
        )

    def _discover_log_services(
        self, args: LogServicesCollectorArgs
    ) -> tuple[list[DiscoveredLogService], list[str]]:
        """Walk Systems and Managers for LogServices, or skip discovery when no selector is set.

        Args:
            args: Collector args whose service_selectors decide whether discovery runs.

        Returns:
            The discovered services, and a message list that is empty when discovery was complete.
        """
        if not args.service_selectors:
            return [], []
        discovery = discover_log_services_with_status(self.connection, logger=self.logger)
        if discovery.complete:
            return discovery.services, []
        self._log_event(
            category=EventCategory.RUNTIME,
            description=_DISCOVERY_INCOMPLETE_MESSAGE,
            priority=EventPriority.WARNING,
            console_log=True,
        )
        return discovery.services, [_DISCOVERY_INCOMPLETE_MESSAGE]

    def _select_services(
        self, discovered: list[DiscoveredLogService], args: LogServicesCollectorArgs
    ) -> tuple[dict[str, str], list[str]]:
        """Match discovered services to selectors and add the explicit service paths.

        Args:
            discovered: LogService resources found by discovery.
            args: Collector args with service_selectors and service_paths.

        Returns:
            A map of LogService path to Id, and the selectors that matched nothing.
        """
        by_path = {item.path.strip("/"): item for item in discovered}
        selected: dict[str, str] = {}
        unmatched: list[str] = []

        for selector in args.service_selectors:
            matches = [
                item
                for item in discovered
                if fnmatch.fnmatchcase(
                    _service_id(item.path, item.data).casefold(),
                    selector.casefold(),
                )
            ]
            if not matches:
                unmatched.append(selector)
            for item in matches:
                path = item.path.strip("/")
                selected[path] = _service_id(path, item.data)

        for configured_path in args.service_paths:
            path = configured_path.strip("/")
            explicit_item = by_path.get(path)
            service_data = explicit_item.data if explicit_item is not None else {}
            selected[path] = _service_id(path, service_data)

        return selected, unmatched

    def _read_service(
        self, path: str, service_id: str, args: LogServicesCollectorArgs
    ) -> Union[LogServiceResult, LogServiceFailure]:
        """Read one Entries collection and log each problem the read hits.

        Args:
            path: LogService path without a leading slash.
            service_id: Id used in events and the summary.
            args: Collector args with max_pages, max_reference_reads and max_entries.

        Returns:
            The read result, or a LogServiceFailure when the first page could not be read.
        """
        entries_path = f"{path}/Entries"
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
            return LogServiceFailure(path=path, service_id=service_id, error=read.error)

        members, unresolved = self._resolve_reference_members(
            read.members, args.max_reference_reads
        )
        if unresolved:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"{entries_path}: {unresolved} referenced entries could not be read",
                priority=EventPriority.WARNING,
                console_log=True,
            )

        is_post_code = service_id.casefold().startswith("postcode")
        entries, unparsed = self._parse_entries(members, is_post_code)
        if unparsed:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"{entries_path}: {unparsed} entries could not be parsed and were skipped",
                priority=EventPriority.WARNING,
                console_log=True,
            )
        entries.sort(key=self._entry_sort_key, reverse=True)
        retained = entries[: args.max_entries] if args.max_entries else entries
        return LogServiceResult(
            path=path,
            service_id=service_id,
            kind="post_code" if is_post_code else "log_entry",
            reported_count=read.reported_count or len(read.members),
            read_count=len(entries),
            complete=read.complete and not unresolved and not unparsed,
            unresolved_entries=unresolved + unparsed,
            entries=retained,
        )

    def _parse_entries(
        self, members: list[dict[str, Any]], is_post_code: bool
    ) -> tuple[list[Union[StandardLogEntry, PostCodeEntry]], int]:
        """Parse each member on its own so one malformed entry cannot discard the others.

        Args:
            members: Resolved LogEntry objects from one Entries collection.
            is_post_code: True when the service holds PostCode entries.

        Returns:
            The entries that parsed, and the number of members that failed validation.
        """
        parsed_entries: list[Union[StandardLogEntry, PostCodeEntry]] = []
        unparsed_count = 0
        for member in members:
            try:
                if is_post_code:
                    parsed_entries.append(PostCodeEntry.from_redfish(member))
                else:
                    parsed_entries.append(StandardLogEntry.from_redfish(member))
            except ValidationError:
                unparsed_count += 1
        return parsed_entries, unparsed_count

    def _resolve_reference_members(
        self, members: list[dict[str, Any]], max_reads: int
    ) -> tuple[list[dict[str, Any]], int]:
        """GET bare @odata.id Entries members, up to max_reads, and count the rest as unresolved.

        Args:
            members: Entries members, some of which may be references only.
            max_reads: Maximum number of single-entry GET requests to make.

        Returns:
            The resolved members, and the number of members that could not be resolved.
        """
        resolved: list[dict[str, Any]] = []
        unresolved = 0
        reads_made = 0
        for member in members:
            if not is_reference_only(member):
                resolved.append(member)
                continue
            raw_uri = member.get("@odata.id")
            uri = normalize_redfish_path(raw_uri).lstrip("/") if isinstance(raw_uri, str) else ""
            if not uri or reads_made >= max_reads:
                unresolved += 1
                continue
            reads_made += 1
            response = self._run_redfish_get(uri, log_artifact=False)
            if (
                not response.success
                or not isinstance(response.data, dict)
                or is_reference_only(response.data)
            ):
                unresolved += 1
                continue
            resolved.append(response.data)
        return resolved, unresolved

    def _summarize_collection(
        self,
        services: dict[str, LogServiceResult],
        failed_services: dict[str, LogServiceFailure],
        unmatched: list[str],
        incomplete_discovery_messages: list[str],
    ) -> None:
        """Set the result message and status from what was collected and what failed.

        Args:
            services: Services that were read, keyed by path.
            failed_services: Services whose first page could not be read, keyed by path.
            unmatched: Selectors that matched no discovered service.
            incomplete_discovery_messages: Discovery problems, empty when discovery was complete.
        """
        if services:
            details = ", ".join(
                f"{service.path}: {len(service.entries)}/{service.reported_count}"
                for service in services.values()
            )
        else:
            details = "no services collected"
        message = f"LogServices: {details}"
        if unmatched:
            message += f"; unmatched selectors: {', '.join(unmatched)}"
        if incomplete_discovery_messages:
            message += "; LogService discovery incomplete"
        if failed_services:
            failed_paths = ", ".join(failure.path for failure in failed_services.values())
            message += f"; failed services: {failed_paths}"
        self.result.message = message

        if not services:
            self.result.status = ExecutionStatus.EXECUTION_FAILURE
        elif (
            unmatched
            or failed_services
            or incomplete_discovery_messages
            or any(not service.complete for service in services.values())
        ):
            self.result.status = ExecutionStatus.WARNING
        else:
            self.result.status = ExecutionStatus.OK

    @staticmethod
    def _entry_sort_key(entry: Union[StandardLogEntry, PostCodeEntry]) -> tuple[Any, ...]:
        """Sort newest first by Created, then by boot count, offset and Id for PostCodes.

        Args:
            entry: A parsed LogEntry.

        Returns:
            A tuple that orders entries by time and then by identity.
        """
        created = parse_created(entry.created) or _OLDEST
        if isinstance(entry, PostCodeEntry):
            return (
                created,
                entry.boot_count if entry.boot_count is not None else -1,
                entry.time_offset if entry.time_offset is not None else -1.0,
                _numeric_id(entry.id),
            )
        return (created, _numeric_id(entry.id))

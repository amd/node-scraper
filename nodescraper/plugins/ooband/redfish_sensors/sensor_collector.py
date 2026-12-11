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
from typing import Any, Optional

from nodescraper.base import RedfishDataCollector
from nodescraper.connection.redfish import (
    RF_MEMBERS,
    RF_ODATA_ID,
    RedfishGetResult,
    collection_members,
    is_reference_only,
    normalize_redfish_path,
)
from nodescraper.enums import EventCategory, EventPriority
from nodescraper.models import TaskResult, bounded_description

from .sensor_collector_args import SensorCollectorArgs
from .sensor_data import SensorDataModel, SensorRecord
from .sensor_parser import RF_CHASSIS_SENSORS, SensorParseError, parse_sensor


class RedfishSensorCollector(RedfishDataCollector[SensorDataModel, SensorCollectorArgs]):
    """Discover and read the Sensors collection of every chassis."""

    DATA_MODEL = SensorDataModel
    SOURCE = "redfish"
    EXPAND_QUERY = "?$expand=.($levels=1)"
    DOCUMENTATION_COLLECTION_ITEMS: tuple[str, ...] = (
        "Without collection_args.uris: Redfish GET of the Chassis collection, then the Sensors "
        "link of each chassis.",
        "Each Sensors collection is read with $expand when collection_args.use_expand is set; "
        "if that read fails, the plain collection is read and each member without an inline "
        "body is fetched on its own.",
        "With collection_args.uris: only those sensor URIs are read, and chassis discovery is "
        "skipped.",
        "Pages per collection are capped by collection_args.max_pages; each individual sensor "
        "GET uses collection_args.member_timeout_seconds.",
    )
    _member_conn: Optional[Any] = None
    _expand_unsupported = False

    def _report_get_failure(self, what: str, uri: str, result: RedfishGetResult) -> None:
        self._log_event(
            category=EventCategory.RUNTIME,
            description=bounded_description(
                f"Could not read {what} {uri}: {result.error or 'no response body'}"
            ),
            data={"uri": uri, "error": result.error, "status_code": result.status_code},
            priority=EventPriority.ERROR,
            console_log=True,
        )

    def _member_connection(self, args: SensorCollectorArgs):
        """Return a connection copy with the per-sensor timeout, created on first use."""
        if self._member_conn is None:
            self._member_conn = self.connection.copy()
            self._member_conn.timeout = args.member_timeout_seconds
        return self._member_conn

    def _get_member(self, path: str, args: SensorCollectorArgs) -> RedfishGetResult:
        result = self._member_connection(args).run_get(path)
        result.log_html = self._effective_html_view(None)
        self.result.artifacts.append(result)
        return result

    def _get_collection(self, uri: str, args: SensorCollectorArgs) -> RedfishGetResult:
        """GET a collection, expanded when enabled, plain when that fails."""
        result: Optional[RedfishGetResult] = None
        if args.use_expand and not self._expand_unsupported:
            expanded = self._run_redfish_get_paged(
                uri + self.EXPAND_QUERY, max_pages=args.max_pages
            )
            if expanded.success and expanded.data is not None:
                result = expanded
            else:
                self._expand_unsupported = True
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=bounded_description(
                        f"Expanded read of {uri} failed ({expanded.error}); "
                        "reading its members one at a time"
                    ),
                    data={
                        "uri": uri,
                        "error": expanded.error,
                        "status_code": expanded.status_code,
                    },
                    priority=EventPriority.WARNING,
                )
        if result is None:
            result = self._run_redfish_get_paged(uri, max_pages=args.max_pages)
        if result.success and result.data is not None and not result.pages_complete:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=bounded_description(
                    f"Only part of {uri} was read: paging stopped after "
                    f"{result.pages_fetched} page(s), so some members may be missing"
                ),
                data={
                    "uri": uri,
                    "pages_fetched": result.pages_fetched,
                    "max_pages": args.max_pages,
                },
                priority=EventPriority.WARNING,
                console_log=True,
            )
        return result

    def _discover_collections(
        self, args: SensorCollectorArgs, raw_responses: dict[str, dict]
    ) -> list[str]:
        """Return the Sensors collection of every chassis that links one."""
        chassis_uri = self._default_discovery_root() + "/Chassis"
        result = self._get_collection(chassis_uri, args)
        if not result.success or result.data is None:
            self._report_get_failure("the chassis collection", chassis_uri, result)
            return []
        raw_responses[chassis_uri] = result.data

        collections = []
        for member_uri, inline_body in collection_members(result.data):
            chassis_path = normalize_redfish_path(member_uri)
            if not chassis_path:
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=bounded_description(
                        f"Skipped chassis link {member_uri} outside this Redfish service"
                    ),
                    data={"uri": member_uri},
                    priority=EventPriority.WARNING,
                )
                continue
            body = inline_body
            if body is None:
                chassis = self._run_redfish_get(chassis_path)
                if not chassis.success or chassis.data is None:
                    self._report_get_failure("chassis", chassis_path, chassis)
                    continue
                raw_responses[chassis_path] = chassis.data
                body = chassis.data
            link = body.get(RF_CHASSIS_SENSORS)
            if isinstance(link, dict):
                sensors_uri = normalize_redfish_path(str(link.get(RF_ODATA_ID) or ""))
                if sensors_uri and sensors_uri not in collections:
                    collections.append(sensors_uri)
        if not collections:
            self._log_event(
                category=EventCategory.RUNTIME,
                description="No chassis exposes a Sensors collection",
                data={"chassis_uri": chassis_uri},
                priority=EventPriority.WARNING,
                console_log=True,
            )
        return collections

    def _parse_sensor(self, sensor_path: str, body: dict[str, Any]) -> Optional[SensorRecord]:
        try:
            return parse_sensor(body)
        except SensorParseError as error:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=bounded_description(
                    f"Sensor {sensor_path} does not match the Redfish Sensor schema: {error}"
                ),
                data={"uri": sensor_path, "error": str(error)},
                priority=EventPriority.ERROR,
                console_log=True,
            )
            return None

    def _collect_members(
        self,
        collection: str,
        payload: dict,
        args: SensorCollectorArgs,
        raw_responses: dict[str, dict],
    ) -> list[SensorRecord]:
        sensors = []
        for item in payload.get(RF_MEMBERS) or []:
            member_uri = item.get(RF_ODATA_ID) if isinstance(item, dict) else None
            if not isinstance(member_uri, str):
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=bounded_description(
                        f"Sensor collection {collection} has a member without {RF_ODATA_ID}"
                    ),
                    data={"uri": collection, "member": item},
                    priority=EventPriority.ERROR,
                    console_log=True,
                )
                continue
            inline_body = None if is_reference_only(item) else item
            sensor_path = normalize_redfish_path(member_uri).rstrip("/")
            if not sensor_path:
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=bounded_description(
                        f"Skipped sensor link {member_uri} outside this Redfish service"
                    ),
                    data={"uri": member_uri},
                    priority=EventPriority.WARNING,
                )
                continue
            body = inline_body
            if body is None:
                member_result = self._get_member(sensor_path, args)
                if not member_result.success or member_result.data is None:
                    self._report_get_failure("sensor", sensor_path, member_result)
                    continue
                raw_responses[sensor_path] = member_result.data
                body = member_result.data
            sensor = self._parse_sensor(sensor_path, body)
            if sensor is not None:
                sensors.append(sensor)
        return sensors

    def collect_data(
        self, args: Optional[SensorCollectorArgs] = None
    ) -> tuple[TaskResult, Optional[SensorDataModel]]:
        if isinstance(args, str):
            args = SensorCollectorArgs.model_validate_json(args)
        args = args or SensorCollectorArgs()
        platform = str(self.system_info.platform or "").strip().lower().replace("-", "_")
        raw_responses: dict[str, dict] = {}
        sensors: list[SensorRecord] = []

        collections: list[str] = []
        self._member_conn = None
        self._expand_unsupported = False
        try:
            if args.uris:
                for uri in args.uris:
                    result = self._get_member(uri, args)
                    if not result.success or result.data is None:
                        self._report_get_failure("sensor", uri, result)
                        continue
                    raw_responses[uri] = result.data
                    sensor = self._parse_sensor(uri, result.data)
                    if sensor is not None:
                        sensors.append(sensor)
            else:
                collections = self._discover_collections(args, raw_responses)
                for uri in collections:
                    result = self._get_collection(uri, args)
                    if not result.success or result.data is None:
                        self._report_get_failure("sensor collection", uri, result)
                        continue
                    raw_responses[uri] = result.data
                    sensors.extend(self._collect_members(uri, result.data, args, raw_responses))
        finally:
            if self._member_conn is not None:
                self._member_conn.close()
                self._member_conn = None

        if args.uris:
            self.result.message = (
                f"Collected {len(sensors)} {self.SOURCE} sensor(s)"
                f" from {len(args.uris)} configured URI(s)"
            )
        else:
            self.result.message = (
                f"Collected {len(sensors)} {self.SOURCE} sensor(s)"
                f" from {len(collections)} collection(s)"
            )
        return self.result, SensorDataModel(
            platform=platform,
            source=self.SOURCE,
            sensors=sensors,
            raw_responses=raw_responses,
        )

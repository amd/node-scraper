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
import operator
from collections import Counter
from typing import Optional

from nodescraper.enums import EventCategory, EventPriority
from nodescraper.interfaces import DataAnalyzer
from nodescraper.models import TaskResult

from .sensor_analyzer_args import SensorAnalyzerArgs
from .sensor_data import (
    RedfishHealth,
    RedfishState,
    SensorDataModel,
    SensorRecord,
    SensorThreshold,
)

HEALTH_PRIORITY = {
    RedfishHealth.WARNING: EventPriority.WARNING,
    RedfishHealth.CRITICAL: EventPriority.ERROR,
}

# Most severe first on each side, so only the worst threshold reached is reported.
THRESHOLD_SIDES = (
    (
        "at or below",
        operator.le,
        (
            (SensorThreshold.LOWER_FATAL, EventPriority.ERROR),
            (SensorThreshold.LOWER_CRITICAL, EventPriority.ERROR),
            (SensorThreshold.LOWER_CRITICAL_USER, EventPriority.ERROR),
            (SensorThreshold.LOWER_CAUTION, EventPriority.WARNING),
            (SensorThreshold.LOWER_CAUTION_USER, EventPriority.WARNING),
        ),
    ),
    (
        "at or above",
        operator.ge,
        (
            (SensorThreshold.UPPER_FATAL, EventPriority.ERROR),
            (SensorThreshold.UPPER_CRITICAL, EventPriority.ERROR),
            (SensorThreshold.UPPER_CRITICAL_USER, EventPriority.ERROR),
            (SensorThreshold.UPPER_CAUTION, EventPriority.WARNING),
            (SensorThreshold.UPPER_CAUTION_USER, EventPriority.WARNING),
        ),
    ),
)


class RedfishSensorAnalyzer(DataAnalyzer[SensorDataModel, SensorAnalyzerArgs]):
    """Check sensor state, health, reading, BMC thresholds, and user thresholds."""

    DATA_MODEL = SensorDataModel

    @staticmethod
    def _reading_expected(sensor: SensorRecord) -> bool:
        return sensor.state in (None, RedfishState.ENABLED) and sensor.enabled is not False

    def _report(
        self,
        description: str,
        sensor: Optional[SensorRecord] = None,
        priority: EventPriority = EventPriority.ERROR,
        **data,
    ) -> None:
        if sensor is not None:
            data.update(
                uri=sensor.uri,
                name=sensor.name,
                reading=sensor.reading,
                reading_type=sensor.reading_type,
                reading_units=sensor.reading_units,
                state=sensor.state,
                health=sensor.health,
            )
        self._log_event(
            category=EventCategory.TELEMETRY,
            description=description,
            data=data,
            priority=priority,
            console_log=True,
        )

    def _check_sensor(self, sensor: SensorRecord, has_user_threshold: bool = False) -> None:
        if sensor.state is not None and sensor.state is not RedfishState.ENABLED:
            self._report(
                f"Sensor {sensor.uri} state is {sensor.state.value}, expected Enabled",
                sensor,
                (
                    EventPriority.WARNING
                    if sensor.state is RedfishState.UNAVAILABLE_OFFLINE
                    else EventPriority.ERROR
                ),
            )
        if sensor.health in HEALTH_PRIORITY:
            self._report(
                f"Sensor {sensor.uri} reports {sensor.health.value} health",
                sensor,
                HEALTH_PRIORITY[sensor.health],
            )
        reading_expected = self._reading_expected(sensor)
        if reading_expected and sensor.reading is None and not has_user_threshold:
            self._report(f"Sensor {sensor.uri} is enabled but returned no Reading", sensor)
        if reading_expected and sensor.reading is not None:
            self._check_thresholds(sensor, sensor.reading)

    @staticmethod
    def _units(sensor: SensorRecord) -> str:
        return f" {sensor.reading_units}" if sensor.reading_units else ""

    def _check_thresholds(self, sensor: SensorRecord, reading: float) -> None:
        units = self._units(sensor)
        for wording, reached, thresholds in THRESHOLD_SIDES:
            for threshold, priority in thresholds:
                limit = sensor.thresholds.get(threshold)
                if limit is not None and reached(reading, limit):
                    self._report(
                        f"Sensor {sensor.uri} reading {reading:g}{units} is {wording} "
                        f"its {threshold.value} threshold of {limit:g}{units}",
                        sensor,
                        priority,
                        threshold=threshold.value,
                        threshold_reading=limit,
                    )
                    break

    def _check_user_thresholds(
        self, by_uri: dict[str, SensorRecord], args: SensorAnalyzerArgs
    ) -> None:
        for uri, limits in sorted(args.user_thresholds.items()):
            sensor = by_uri.get(uri)
            if sensor is None or sensor.reading is None:
                if sensor is None and uri not in args.expected_sensors:
                    self._report(
                        f"Sensor {uri} has a user threshold but was not found in any "
                        "sensor collection",
                        uri=uri,
                    )
                elif sensor is not None:
                    self._report(
                        f"Sensor {uri} has a user threshold but returned no Reading",
                        sensor,
                    )
                continue
            units = self._units(sensor)
            if limits.min is not None and sensor.reading < limits.min:
                self._report(
                    f"Sensor {uri} reading {sensor.reading:g}{units} is below its user "
                    f"minimum of {limits.min:g}{units}",
                    sensor,
                    user_min=limits.min,
                    user_max=limits.max,
                )
            elif limits.max is not None and sensor.reading > limits.max:
                self._report(
                    f"Sensor {uri} reading {sensor.reading:g}{units} is above its user "
                    f"maximum of {limits.max:g}{units}",
                    sensor,
                    user_min=limits.min,
                    user_max=limits.max,
                )

    def analyze_data(
        self,
        data: SensorDataModel,
        args: Optional[SensorAnalyzerArgs] = None,
    ) -> TaskResult:
        args = args or SensorAnalyzerArgs()
        for uri, count in sorted(Counter(sensor.uri for sensor in data.sensors).items()):
            if count > 1:
                self._report(f"Sensor {uri} was returned {count} times", uri=uri)

        by_uri = {sensor.uri: sensor for sensor in data.sensors}
        if args.expected_sensors:
            for uri in args.expected_sensors:
                if uri not in by_uri:
                    self._report(
                        f"Expected sensor {uri} was not found in any sensor collection", uri=uri
                    )
            checked = [by_uri[uri] for uri in args.expected_sensors if uri in by_uri]
            self.result.message = (
                f"Checked {len(checked)} of {len(args.expected_sensors)} expected sensor(s)"
            )
        else:
            checked = list(data.sensors)
            if not checked:
                self._report("No sensors were collected, so no sensor could be checked")
            self.result.message = f"Checked {len(checked)} sensor(s)"

        for sensor in checked:
            self._check_sensor(sensor, sensor.uri in args.user_thresholds)
        self._check_user_thresholds(by_uri, args)
        return self.result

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
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from nodescraper.connection.redfish import RF_ODATA_ID

from .sensor_data import SensorRecord, SensorThreshold

RF_ID = "Id"
RF_NAME = "Name"
RF_STATUS = "Status"
RF_CHASSIS_SENSORS = "Sensors"
RF_SENSOR_THRESHOLDS = "Thresholds"
RF_THRESHOLD_READING = "Reading"
RF_THRESHOLD_ACTIVATION = "Activation"
RF_THRESHOLD_ACTIVATION_DISABLED = "Disabled"

REQUIRED_SENSOR_PROPERTIES = (RF_ODATA_ID, RF_ID, RF_NAME)


class SensorParseError(ValueError):
    """A Sensor resource lacks a property the schema requires or holds an invalid value."""


def _active_thresholds(sensor: dict[str, Any]) -> dict[SensorThreshold, Any]:
    """Return each defined Thresholds entry's Reading, skipping disabled or unset ones."""
    thresholds = sensor.get(RF_SENSOR_THRESHOLDS) or {}
    if not isinstance(thresholds, dict):
        raise SensorParseError(f"{RF_SENSOR_THRESHOLDS} is not an object")
    active = {}
    for threshold in SensorThreshold:
        entry = thresholds.get(threshold.value)
        if entry is None:
            continue
        if not isinstance(entry, dict):
            raise SensorParseError(f"{RF_SENSOR_THRESHOLDS}.{threshold.value} is not an object")
        if entry.get(RF_THRESHOLD_ACTIVATION) == RF_THRESHOLD_ACTIVATION_DISABLED:
            continue
        if entry.get(RF_THRESHOLD_READING) is not None:
            active[threshold] = entry[RF_THRESHOLD_READING]
    return active


def parse_sensor(sensor: dict[str, Any]) -> SensorRecord:
    """Convert one Redfish Sensor resource into a SensorRecord.

    Raises:
        SensorParseError: a required property is missing, or a value does not match the schema
            (for example a State or Health that is not a defined enum value, or a threshold
            Reading that is not a number).
    """
    missing = [key for key in REQUIRED_SENSOR_PROPERTIES if not sensor.get(key)]
    if missing:
        raise SensorParseError(f"missing required {', '.join(missing)}")
    status = sensor.get(RF_STATUS) or {}
    if not isinstance(status, dict):
        raise SensorParseError(f"{RF_STATUS} is not an object")
    try:
        return SensorRecord.model_validate(
            {
                **sensor,
                "thresholds": _active_thresholds(sensor),
                "raw": sensor,
            }
        )
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
            for item in error.errors()
        )
        raise SensorParseError(problems) from error

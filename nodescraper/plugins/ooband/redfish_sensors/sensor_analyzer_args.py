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

from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from nodescraper.connection.redfish import normalize_redfish_path
from nodescraper.models import AnalyzerArgs

from .sensor_data import SensorDataModel


def _sensor_uri(entry: str) -> str:
    uri = normalize_redfish_path(entry).rstrip("/")
    if not uri or not uri.rpartition("/")[0].endswith("/Sensors"):
        raise ValueError(
            f"{entry!r} is not a sensor URI; expected /redfish/v1/Chassis/<Id>/Sensors/<Id>"
        )
    return uri


class SensorUserThreshold(BaseModel):
    """An allowed reading range for one sensor; either end may be left open."""

    min: Optional[float] = None
    max: Optional[float] = None

    @model_validator(mode="after")
    def _validate_range(self) -> SensorUserThreshold:
        if self.min is None and self.max is None:
            raise ValueError("set min, max, or both")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"min {self.min:g} is greater than max {self.max:g}")
        return self


class SensorAnalyzerArgs(AnalyzerArgs):
    """Which sensors to check, and any user-defined reading limits."""

    expected_sensors: list[str] = Field(
        default_factory=list,
        description=(
            "Sensors to check, one string per sensor, each the sensor's full Redfish URI "
            '(its @odata.id), for example "/redfish/v1/Chassis/MB/Sensors/temperature_MB_INLET". '
            "Use the path only, without scheme or host. When empty, every collected sensor is "
            "checked. When set, only these sensors are checked, and any that were not collected "
            "are reported as missing."
        ),
    )

    user_thresholds: dict[str, SensorUserThreshold] = Field(
        default_factory=dict,
        description=(
            "User-defined reading limits, keyed by the sensor's full Redfish URI (the same form "
            "as expected_sensors), each with a min, a max, or both, for example "
            '{"/redfish/v1/Chassis/MB/Sensors/temperature_MB_INLET": {"min": 10, "max": 45}}. '
            "Both limits are inclusive. A reading outside its range is an error, and so is a "
            "sensor with a limit that was not collected. These are checked in addition to the "
            "thresholds the BMC reports."
        ),
    )

    @field_validator("expected_sensors")
    @classmethod
    def _validate_sensor_uris(cls, value: list[str]) -> list[str]:
        return sorted({_sensor_uri(entry) for entry in value})

    @field_validator("user_thresholds")
    @classmethod
    def _validate_threshold_uris(
        cls, value: dict[str, SensorUserThreshold]
    ) -> dict[str, SensorUserThreshold]:
        return {_sensor_uri(entry): limits for entry, limits in value.items()}

    @classmethod
    def build_from_model(cls, datamodel: SensorDataModel) -> SensorAnalyzerArgs:
        """Expect every sensor that was collected, for --reference-config."""
        return cls(expected_sensors=[sensor.uri for sensor in datamodel.sensors])

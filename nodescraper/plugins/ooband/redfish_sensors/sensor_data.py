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

from enum import Enum
from typing import Any, Optional

from pydantic import (
    AliasPath,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from nodescraper.models import DataModel


class RedfishHealth(str, Enum):
    """Resource.Health values from the DMTF Resource schema."""

    OK = "OK"
    WARNING = "Warning"
    CRITICAL = "Critical"


class RedfishState(str, Enum):
    """Resource.State values from the DMTF Resource schema."""

    ENABLED = "Enabled"
    DISABLED = "Disabled"
    STANDBY_OFFLINE = "StandbyOffline"
    STANDBY_SPARE = "StandbySpare"
    IN_TEST = "InTest"
    STARTING = "Starting"
    ABSENT = "Absent"
    UNAVAILABLE_OFFLINE = "UnavailableOffline"
    DEFERRING = "Deferring"
    QUIESCED = "Quiesced"
    UPDATING = "Updating"
    QUALIFIED = "Qualified"
    DEGRADED = "Degraded"


class SensorThreshold(str, Enum):
    """Sensor.Thresholds properties from the DMTF Sensor schema."""

    LOWER_CAUTION = "LowerCaution"
    LOWER_CAUTION_USER = "LowerCautionUser"
    LOWER_CRITICAL = "LowerCritical"
    LOWER_CRITICAL_USER = "LowerCriticalUser"
    LOWER_FATAL = "LowerFatal"
    UPPER_CAUTION = "UpperCaution"
    UPPER_CAUTION_USER = "UpperCautionUser"
    UPPER_CRITICAL = "UpperCritical"
    UPPER_CRITICAL_USER = "UpperCriticalUser"
    UPPER_FATAL = "UpperFatal"


class SensorRecord(BaseModel):
    """The Sensor resource properties the checks use."""

    model_config = ConfigDict(validate_by_alias=True, validate_by_name=True)

    sensor_id: str = Field(validation_alias="Id")
    name: str = Field(validation_alias="Name")
    uri: str = Field(validation_alias="@odata.id")
    reading: Optional[float] = Field(default=None, validation_alias="Reading")
    reading_type: Optional[str] = Field(default=None, validation_alias="ReadingType")
    reading_units: Optional[str] = Field(default=None, validation_alias="ReadingUnits")
    enabled: Optional[bool] = Field(default=None, validation_alias="Enabled")
    state: Optional[RedfishState] = Field(
        default=None, validation_alias=AliasPath("Status", "State")
    )
    health: Optional[RedfishHealth] = Field(
        default=None, validation_alias=AliasPath("Status", "Health")
    )
    thresholds: dict[SensorThreshold, float] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)

    @field_validator("uri")
    @classmethod
    def _normalize_uri(cls, value: str) -> str:
        return value.rstrip("/")


class SensorDataModel(DataModel):
    """Sensors read from every collection that was collected."""

    platform: str
    source: str
    sensors: list[SensorRecord] = Field(default_factory=list)
    raw_responses: dict[str, dict[str, Any]] = Field(default_factory=dict)

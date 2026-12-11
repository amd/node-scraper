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

from typing import Optional

from pydantic import BaseModel, Field

from nodescraper.enums import OSFamily, SystemLocation

# Kill switch for the deprecated system location concept (--sys-location, the
# connection-config "sys_location" key and SystemInfo.location). While True, an
# explicit location still decides local vs remote in-band execution. Set to False
# to ignore it entirely, so that only the connection config decides.
SYSTEM_LOCATION_ENABLED: bool = True

SYSTEM_LOCATION_DEPRECATION_MSG: str = (
    "--sys-location / SystemInfo.location is deprecated and will be removed. "
    "Remote vs local in-band execution is now chosen by --connection-config: "
    "an InBandConnectionManager entry means SSH, no entry means local shell."
)

MI3XX_TRAY_GPU_COUNT = 8
MI4XX_TRAY_GPU_COUNT = 4

TRAY_GPU_COUNT_BY_SKU: dict[str, int] = {
    "MI300X": MI3XX_TRAY_GPU_COUNT,
    "MI308": MI3XX_TRAY_GPU_COUNT,
    "MI325": MI3XX_TRAY_GPU_COUNT,
    "MI350": MI3XX_TRAY_GPU_COUNT,
    "MI350_AID": MI3XX_TRAY_GPU_COUNT,
    "MI355": MI3XX_TRAY_GPU_COUNT,
    "MI450": MI4XX_TRAY_GPU_COUNT,
    "MI455": MI4XX_TRAY_GPU_COUNT,
}


def tray_gpu_count(sku: Optional[str]) -> Optional[int]:
    """Return the GPU count for a tray SKU name.

    Args:
        sku (Optional[str]): SKU name such as MI300X or MI450.

    Returns:
        Optional[int]: GPU count for the tray, or None if the SKU is not listed.
    """
    if sku is None:
        return None
    return TRAY_GPU_COUNT_BY_SKU.get(sku)


class SystemInfo(BaseModel):
    """System object used to store data about System

    Attributes:
        name (Optional[str]): Name of the target system. None when the user did not supply one.
        location (Optional[SystemLocation]): Deprecated. Explicit LOCAL/REMOTE override for
            in-band execution. None means not specified, so the connection config decides
            (see ``resolve_in_band_location``). Ignored when ``SYSTEM_LOCATION_ENABLED`` is
            False. Not marked with pydantic ``Field(deprecated=...)`` because that emits a
            DeprecationWarning on every attribute read, including internal ones.
    """

    name: Optional[str] = None
    os_family: OSFamily = OSFamily.UNKNOWN
    sku: Optional[str] = None
    platform: Optional[str] = None
    gpu_count: Optional[int] = None
    cpu_count: Optional[int] = None
    metadata: dict = Field(default_factory=dict)
    location: Optional[SystemLocation] = None
    vendorid_ep: int = 0x1002

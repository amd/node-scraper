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

import platform
from typing import Optional

from pydantic import BaseModel, Field

from nodescraper.enums import OSFamily, SystemLocation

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
    """System object used to store data about System"""

    name: str = platform.node()
    os_family: OSFamily = OSFamily.UNKNOWN
    sku: Optional[str] = None
    platform: Optional[str] = None
    gpu_count: Optional[int] = None
    cpu_count: Optional[int] = None
    metadata: dict = Field(default_factory=dict)
    location: Optional[SystemLocation] = SystemLocation.LOCAL
    vendorid_ep: int = 0x1002

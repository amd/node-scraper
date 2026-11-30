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

import pytest

from nodescraper.models import tray_gpu_count
from nodescraper.models.systeminfo import (
    MI3XX_TRAY_GPU_COUNT,
    MI4XX_TRAY_GPU_COUNT,
    TRAY_GPU_COUNT_BY_SKU,
)


def test_tray_gpu_counts_match_public_values():
    """MI3XX trays carry 8 GPUs and MI4XX (Helios) trays carry 4 GPUs."""
    assert MI3XX_TRAY_GPU_COUNT == 8
    assert MI4XX_TRAY_GPU_COUNT == 4


@pytest.mark.parametrize(
    "sku, expected",
    [
        ("MI300X", 8),
        ("MI325", 8),
        ("MI350", 8),
        ("MI355", 8),
        ("MI450", 4),
        ("MI455", 4),
        ("MI300A", None),
        ("UNKNOWN", None),
        (None, None),
    ],
)
def test_tray_gpu_count_by_sku(sku, expected):
    """tray_gpu_count returns the public tray GPU count for listed SKUs only."""
    assert tray_gpu_count(sku) == expected


def test_every_listed_sku_maps_to_a_tray_count():
    """Every SKU in the table maps to one of the two public tray sizes."""
    assert set(TRAY_GPU_COUNT_BY_SKU.values()) <= {8, 4}

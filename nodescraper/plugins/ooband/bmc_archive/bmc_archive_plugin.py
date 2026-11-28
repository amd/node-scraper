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
from nodescraper.base import OOBSSHDataPlugin
from nodescraper.connection.oob_ssh import (
    AmcInBandConnectionManager,
    AmcInBandConnectionParams,
    AmcShellHopConnectionManager,
)
from nodescraper.interfaces import DataPlugin

from .bmc_archive_collector import BmcArchiveCollector
from .bmc_archive_data import BmcArchiveDataModel
from .collector_args import BmcArchiveCollectorArgs


class OobBmcArchivePlugin(
    OOBSSHDataPlugin[
        BmcArchiveDataModel,
        BmcArchiveCollectorArgs,
        None,
    ]
):
    """Archive remote directories over BMC SSH using tar czf - <path>."""

    DATA_MODEL = BmcArchiveDataModel
    COLLECTOR = BmcArchiveCollector
    COLLECTOR_ARGS = BmcArchiveCollectorArgs


class OobAmcArchivePlugin(
    DataPlugin[
        AmcInBandConnectionManager,
        AmcInBandConnectionParams,
        BmcArchiveDataModel,
        BmcArchiveCollectorArgs,
        None,
    ]
):
    """Archive remote directories over AMC SSH using tar czf - <path>.

    Uses AmcInBandConnectionManager first. When that tunnel does not connect, collection
    falls back to AmcShellHopConnectionManager. Same collector as OobBmcArchivePlugin, so
    both plugins can run in the same node-scraper invocation.
    """

    CONNECTION_TYPE = AmcInBandConnectionManager
    FALLBACK_CONNECTION_TYPE = AmcShellHopConnectionManager
    DATA_MODEL = BmcArchiveDataModel
    COLLECTOR = BmcArchiveCollector
    COLLECTOR_ARGS = BmcArchiveCollectorArgs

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

from .analyzer_args import OobCperAnalyzerArgs
from .collector_args import OobCperCollectorArgs
from .oob_cper_analyzer import OobCperAnalyzer
from .oob_cper_collector import OobCperCollector
from .oob_cper_data import OobCperDataModel


class OobCperPlugin(OOBSSHDataPlugin[OobCperDataModel, OobCperCollectorArgs, OobCperAnalyzerArgs]):
    """Collect CPER files from the BMC and from the AMC behind it.

    Uses the BMC host and credentials from the RedfishConnectionManager connection config.
    The AMC is reached by tunneling SSH through the BMC (collection_args.amc_*).
    Collected files are written to cpers/<BMC|AMC>/<source>/ in the collector log folder.
    """

    DATA_MODEL = OobCperDataModel
    COLLECTOR = OobCperCollector
    COLLECTOR_ARGS = OobCperCollectorArgs
    ANALYZER = OobCperAnalyzer
    ANALYZER_ARGS = OobCperAnalyzerArgs

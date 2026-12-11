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
from nodescraper.connection.redfish import (
    AmcRedfishSshProxyConnectionManager,
    RedfishSshProxyConnectionParams,
)
from nodescraper.interfaces import DataPlugin
from nodescraper.plugins.ooband.redfish_oem_diag.oem_diag_data import (
    RedfishOemDiagDataModel,
)

from .amc_diag_analyzer import AmcDiagAnalyzer
from .amc_diag_collector import AmcRedfishDiagCollector
from .analyzer_args import AmcDiagAnalyzerArgs
from .collector_args import AmcRedfishDiagCollectorArgs


class AmcRedfishDiagPlugin(
    DataPlugin[
        AmcRedfishSshProxyConnectionManager,
        RedfishSshProxyConnectionParams,
        RedfishOemDiagDataModel,
        AmcRedfishDiagCollectorArgs,
        AmcDiagAnalyzerArgs,
    ]
):
    """AMC CollectDiagnosticData over SSH-proxy Redfish for manager and system diagnostic bundles.

    Collects Managers Manager dump and Systems OEM AllLogs by default. The analyzer
    extracts tarball contents in-memory and scans dmesg and journal files for kernel
    errors, amdgpu faults, APML failures, I2C errors, and FATAL/ASSERT patterns.

    Configure AmcRedfishSshProxyConnectionManager: ssh to the BMC, host/port of the AMC Redfish
    URL reachable from that BMC. A targets list collects once per BMC. When that block is
    absent, the RedfishSshProxyConnectionManager block is used.
    """

    CONNECTION_TYPE = AmcRedfishSshProxyConnectionManager
    DATA_MODEL = RedfishOemDiagDataModel
    COLLECTOR = AmcRedfishDiagCollector
    COLLECTOR_ARGS = AmcRedfishDiagCollectorArgs
    ANALYZER = AmcDiagAnalyzer
    ANALYZER_ARGS = AmcDiagAnalyzerArgs

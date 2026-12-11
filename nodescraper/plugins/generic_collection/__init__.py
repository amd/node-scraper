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
"""Generic command collection plugins (in-band and BMC/AMC SSH)."""

from .amc_plugin import AmcOobGenericCollectionPlugin
from .analyzer_args import CommandCheck, GenericAnalyzerArgs
from .collector_args import CommandSpec, GenericCollectionCollectorArgs
from .generic_analyzer import GenericAnalyzer
from .generic_collection_collector import GenericCollectionCollector
from .generic_collection_data import CommandCollectionResult, GenericCollectionDataModel
from .generic_collection_plugin_mixin import GenericCollectionPluginMixin
from .inband_plugin import GenericCollectionPlugin
from .oob_plugin import OobGenericCollectionPlugin

__all__ = [
    "CommandCheck",
    "CommandCollectionResult",
    "CommandSpec",
    "GenericAnalyzer",
    "GenericAnalyzerArgs",
    "GenericCollectionCollector",
    "GenericCollectionCollectorArgs",
    "GenericCollectionDataModel",
    "GenericCollectionPlugin",
    "GenericCollectionPluginMixin",
    "OobGenericCollectionPlugin",
    "AmcOobGenericCollectionPlugin",
]

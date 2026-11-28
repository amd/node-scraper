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
"""Analyzer for CPERs collected from the BMC and AMC."""
from __future__ import annotations

import io
from collections import Counter
from typing import Optional

from nodescraper.enums import EventCategory, EventPriority
from nodescraper.interfaces import DataAnalyzer
from nodescraper.models import TaskResult
from nodescraper.plugins.inband.amdsmi.cper import (
    MAX_EVENT_CPER_FILES,
    CperAnalysisTaskMixin,
)

from .analyzer_args import OobCperAnalyzerArgs
from .oob_cper_data import OobCperDataModel


class OobCperAnalyzer(CperAnalysisTaskMixin, DataAnalyzer[OobCperDataModel, OobCperAnalyzerArgs]):
    """Report CPERs found on the BMC/AMC and hand them to the CPER decode mixin."""

    DATA_MODEL = OobCperDataModel

    def analyze_data(
        self, data: OobCperDataModel, args: Optional[OobCperAnalyzerArgs] = None
    ) -> TaskResult:
        """Warn about empty CPER files, then decode or count the rest by source."""
        if args is None:
            args = OobCperAnalyzerArgs()

        cpers = [f for f in data.cper_files if f.contents]
        unreadable = [f.log_relpath for f in data.cper_files if not f.contents]
        if unreadable:
            self._log_event(
                category=EventCategory.RAS,
                description=f"{len(unreadable)} collected CPER file(s) are empty",
                data={
                    "file_count": len(unreadable),
                    "files": unreadable[:MAX_EVENT_CPER_FILES],
                },
                priority=EventPriority.WARNING,
            )

        if not cpers:
            self.result.message = "No CPER files found on the BMC or AMC"
            return self.result

        by_source = Counter(f"{f.controller}/{f.source}" for f in cpers)
        breakdown = ", ".join(f"{name}={count}" for name, count in sorted(by_source.items()))

        if args.decode_cpers:
            # Keys are the paths inside the log folder, so every event names the CPER's source.
            self.analyzer_cpers(
                {f.log_relpath: io.BytesIO(f.contents) for f in cpers},
                analysis_range_start=args.analysis_range_start,
                analysis_range_end=args.analysis_range_end,
            )
            self.result.message = f"Analyzed {len(cpers)} CPER file(s) ({breakdown})"
        else:
            self._log_event(
                category=EventCategory.RAS,
                description=f"{len(cpers)} CPER file(s) found on the BMC/AMC (decoding disabled)",
                data={
                    "by_source": dict(by_source),
                    "file_count": len(cpers),
                    "files": [f.log_relpath for f in cpers[:MAX_EVENT_CPER_FILES]],
                },
                priority=EventPriority.WARNING,
            )
            self.result.message = f"Found {len(cpers)} CPER file(s) ({breakdown}); not decoded"
        return self.result

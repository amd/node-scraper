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
from typing import Optional, Union

from nodescraper.base import InBandDataPlugin
from nodescraper.enums import EventPriority
from nodescraper.models import CollectorArgs, TaskResult

from .analyzer_args import RegexSearchAnalyzerArgs
from .regex_search_analyzer import RegexSearchAnalyzer
from .regex_search_data import RegexSearchData


def _analysis_requested(
    analysis_args: Optional[Union[RegexSearchAnalyzerArgs, dict]],
) -> bool:
    """Return True when the caller asked for a pattern search or the garbled-text check.

    Args:
        analysis_args: Analyzer model, a raw dict, or None.

    Returns:
        True when error_regex is non-empty or check_garbled is true.
    """
    if isinstance(analysis_args, RegexSearchAnalyzerArgs):
        return bool(analysis_args.error_regex) or analysis_args.check_garbled
    if isinstance(analysis_args, dict):
        return bool(analysis_args.get("error_regex")) or bool(analysis_args.get("check_garbled"))
    return False


class RegexSearchPlugin(InBandDataPlugin[RegexSearchData, CollectorArgs, RegexSearchAnalyzerArgs]):
    """Analyzer-only plugin: search user regexes against a file or directory (--data)."""

    DATA_MODEL = RegexSearchData
    ANALYZER = RegexSearchAnalyzer
    ANALYZER_ARGS = RegexSearchAnalyzerArgs

    DOCUMENTATION_COLLECTION_ITEMS: tuple[str, ...] = (
        "No collector step: reads local text from the CLI --data path (file or directory).",
        "Directory scans load each file's contents into RegexSearchData for analysis.",
    )

    DOCUMENTATION_ANALYSIS_ITEMS: tuple[str, ...] = (
        "Runs RegexSearchAnalyzer: user-defined patterns via analysis_args.error_regex (same shape as Dmesg).",
        "Set requires_host_down on a pattern to search it only when host_alive is false.",
        "check_garbled reports NUL or replacement-character text when host_alive is false.",
        "Emits regex match events with optional per-file source in the description when scanning directories.",
    )

    def analyze(
        self,
        max_event_priority_level: Optional[Union[EventPriority, str]] = EventPriority.CRITICAL,
        analysis_args: Optional[Union[RegexSearchAnalyzerArgs, dict]] = None,
        data: Optional[Union[str, dict, RegexSearchData]] = None,
    ) -> TaskResult:
        """Run the regex search, warning when no pattern or garbled check was requested.

        Args:
            max_event_priority_level: Highest event priority the analyzer may record.
            analysis_args: Patterns, host_alive, and the optional garbled-text check.
            data: File or directory path, a dict, or loaded RegexSearchData.

        Returns:
            Analyzer task result.
        """
        if not _analysis_requested(analysis_args):
            self.logger.warning(
                "RegexSearchPlugin: analysis args need to be provided for the analyzer to run "
                "(e.g. --error-regex for each pattern)."
            )
        return super().analyze(
            max_event_priority_level=max_event_priority_level,
            analysis_args=analysis_args,
            data=data,
        )

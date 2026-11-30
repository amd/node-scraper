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
import os
from typing import Any, Optional, Union

from nodescraper.base.regexanalyzer import ErrorRegex, RegexAnalyzer, RegexEvent
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.models import TaskResult

from .analyzer_args import RegexSearchAnalyzerArgs
from .regex_search_data import RegexSearchData

GARBLED_CHARS = "\ufffd\x00"


def _is_garbled(text: str, min_chars: int, min_ratio: float) -> bool:
    """Return True when NUL or replacement characters exceed both limits.

    Args:
        text: Log text to measure.
        min_chars: Garbage count the text must exceed.
        min_ratio: Garbage ratio of the text the count must also exceed.

    Returns:
        True when the garbage count is above the stricter of the two limits.
    """
    garbage = sum(ch in GARBLED_CHARS for ch in text)
    return bool(text) and garbage > max(min_chars, len(text) * min_ratio)


class RegexSearchAnalyzer(RegexAnalyzer[RegexSearchData, RegexSearchAnalyzerArgs]):
    """Run user-provided regexes against text loaded from --data (file or directory)."""

    DATA_MODEL = RegexSearchData

    ERROR_REGEX: list[ErrorRegex] = []

    def _build_regex_event(
        self, regex_obj: ErrorRegex, match: Union[str, list[str]], source: str
    ) -> RegexEvent:
        """Augment the default event text with a file path when the origin is a concrete path.

        Args:
            regex_obj: Metadata for the rule that produced the match.
            match: Substring or grouped capture text from the pattern.
            source: Origin label, or an absolute path when matching per file.

        Returns:
            Match record with an extended description when a path-like source is present.
        """
        event = super()._build_regex_event(regex_obj, match, source)
        if source and source != "regex_search":
            event.description = f"{regex_obj.message} [file: {source}]"
        return event

    def analyze_data(
        self,
        data: RegexSearchData,
        args: Optional[RegexSearchAnalyzerArgs] = None,
    ) -> TaskResult:
        """Scan loaded inputs with the given patterns, or mark the task not run if inputs are incomplete.

        Args:
            data: Aggregated and per-file text loaded from the user data path.
            args: Patterns, host reachability, and the optional garbled-text check.

        Returns:
            Work outcome with match events, or a not-run status when no check was requested.
        """
        if args is None or (not args.error_regex and not args.check_garbled):
            self.result.status = ExecutionStatus.NOT_RAN
            self.result.message = "Analysis args need to be provided for the analyzer to run"
            return self.result

        active, unevaluated = self._patterns_for_host(args.error_regex or [], args.host_alive)
        final_regex = self._convert_and_extend_error_regex(active, []) if active else []
        texts = self._texts(data)

        if final_regex:
            for content, source in texts:
                self.result.events += self.check_all_regexes(
                    content=content,
                    source=source,
                    error_regex=final_regex,
                    num_timestamps=args.num_timestamps,
                    interval_to_collapse_event=args.interval_to_collapse_event,
                )

        if args.check_garbled:
            if args.host_alive is None:
                unevaluated.append("garbled")
            elif args.host_alive is False:
                for content, source in texts:
                    self._report_garbled(content, source, args)

        if unevaluated:
            self.result.message = "not evaluated (host_alive not set): " + ", ".join(unevaluated)
        return self.result

    def _patterns_for_host(
        self,
        patterns: list[dict[str, Any]],
        host_alive: Optional[bool],
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Drop host-down patterns that do not apply to this host state.

        Args:
            patterns: User error_regex dicts. requires_host_down is removed before matching.
            host_alive: False runs host-down patterns, True skips them, None leaves them unevaluated.

        Returns:
            Patterns to match, and labels of patterns skipped because host_alive was not set.
        """
        active: list[dict[str, Any]] = []
        unevaluated: list[str] = []
        for item in patterns:
            raw = dict(item)
            requires_host_down = bool(raw.pop("requires_host_down", False))
            label = str(raw.get("message") or raw.get("regex") or "requires_host_down")
            if requires_host_down and host_alive is None:
                unevaluated.append(label)
                continue
            if requires_host_down and host_alive is not False:
                continue
            active.append(raw)
        return active, unevaluated

    def _texts(self, data: RegexSearchData) -> list[tuple[str, str]]:
        """Return each loaded file, or the single content body when no file map is present.

        Args:
            data: Loaded search input.

        Returns:
            Pairs of text and the source label stored on match events.
        """
        if data.files:
            return [
                (
                    data.files[rel_path],
                    os.path.normpath(os.path.join(data.data_root, rel_path)),
                )
                for rel_path in sorted(data.files.keys())
            ]
        return [(data.content, data.data_root or "regex_search")]

    def _report_garbled(self, content: str, source: str, args: RegexSearchAnalyzerArgs) -> None:
        """Log one event when this text exceeds the garbage-character limits.

        Args:
            content: Text to measure.
            source: File path or content label stored on the event.
            args: Limits for the garbage count and ratio.

        Returns:
            None.
        """
        if not _is_garbled(content, args.garbled_min_chars, args.garbled_min_ratio):
            return
        description = "Host down and console output is garbled"
        if source and source != "regex_search":
            description = f"{description} [file: {source}]"
        self._log_event(
            category=EventCategory.PLATFORM,
            description=description,
            priority=EventPriority.ERROR,
            data={"rule": "host-wedged", "source": source},
            console_log=True,
        )

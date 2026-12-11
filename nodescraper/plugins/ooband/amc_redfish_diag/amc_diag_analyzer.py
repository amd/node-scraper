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
"""Analyzer for AMC diagnostic archives (AllLogs tarballs)."""
from __future__ import annotations

import os
import re
import tarfile
from typing import Optional, Union

from nodescraper.base.regexanalyzer import RegexAnalyzer
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.interfaces import DataAnalyzer
from nodescraper.models import TaskResult
from nodescraper.plugins.ooband.redfish_oem_diag.oem_diag_data import (
    RedfishOemDiagDataModel,
)

from .analyzer_args import AmcDiagAnalyzerArgs

DMESG_PATTERNS: list[tuple[re.Pattern, str, EventPriority]] = [
    (
        re.compile(r"(?P<message>[Kk]ernel panic.*)", re.MULTILINE),
        "Kernel panic",
        EventPriority.ERROR,
    ),
    (
        re.compile(r"(?P<message>Call Trace:.*)", re.MULTILINE),
        "Kernel call trace",
        EventPriority.ERROR,
    ),
    (
        re.compile(r"(?P<message>(?<![A-Za-z])BUG:.*)", re.MULTILINE),
        "Kernel BUG",
        EventPriority.ERROR,
    ),
    (
        re.compile(
            r"(?P<message>amdgpu.*(?:error|fault|failed|reset).*)", re.MULTILINE | re.IGNORECASE
        ),
        "amdgpu error/fault",
        EventPriority.WARNING,
    ),
    (
        re.compile(r"(?P<message>APML.*(?:error|fail|timeout).*)", re.MULTILINE | re.IGNORECASE),
        "APML error",
        EventPriority.WARNING,
    ),
    (
        re.compile(
            r"(?P<message>i2c.*(?:error|failed|timeout|arbitration lost).*)",
            re.MULTILINE | re.IGNORECASE,
        ),
        "I2C/SMBus failure",
        EventPriority.WARNING,
    ),
]

JOURNAL_PATTERNS: list[tuple[re.Pattern, str, EventPriority]] = [
    (
        re.compile(r"(?P<message>.*(?<![A-Za-z])FATAL(?![A-Za-z]).*)", re.MULTILINE),
        "FATAL in journal",
        EventPriority.WARNING,
    ),
    (
        re.compile(r"(?P<message>.*(?<![A-Za-z])ASSERT(?![A-Za-z]).*)", re.MULTILINE),
        "ASSERT in journal",
        EventPriority.WARNING,
    ),
    (
        re.compile(r"(?P<message>.*[Kk]ernel panic.*)", re.MULTILINE),
        "Kernel panic in journal",
        EventPriority.ERROR,
    ),
    (
        re.compile(r"(?P<message>.*Oops:.*)", re.MULTILINE),
        "Kernel Oops in journal",
        EventPriority.ERROR,
    ),
    (
        re.compile(r"(?P<message>.*(?<![A-Za-z])BUG:.*)", re.MULTILINE),
        "Kernel BUG in journal",
        EventPriority.ERROR,
    ),
]

DMESG_FILE_PATTERNS = [re.compile(r"(?:^|/)dmesg(?:\.log)?$")]
JOURNAL_FILE_PATTERNS = [
    re.compile(r"(?:^|/)journal-current\.log$"),
    re.compile(r"(?:^|/)journal-unfiltered\.log$"),
    re.compile(r"(?:^|/)journal\.log$"),
    re.compile(r"(?:^|/)system-journal\.log$"),
]

MAX_EXCERPT_LEN = 120


class AmcDiagAnalyzer(DataAnalyzer[RedfishOemDiagDataModel, AmcDiagAnalyzerArgs]):
    """Analyze AMC diagnostic archives by scanning dmesg and journal files for error patterns."""

    DATA_MODEL = RedfishOemDiagDataModel

    DOCUMENTATION_ANALYSIS_ITEMS: tuple[str, ...] = (
        "Summarizes collection success/failure per diagnostic type.",
        "Extracts dmesg and journal files from AllLogs tarballs and scans for error patterns.",
        "Reports kernel panics, BUG/Oops, amdgpu errors, APML errors, I2C failures, FATAL/ASSERT.",
    )

    def analyze_data(
        self,
        data: RedfishOemDiagDataModel,
        args: Optional[AmcDiagAnalyzerArgs] = None,
    ) -> TaskResult:
        if args is None:
            args = AmcDiagAnalyzerArgs()

        if not data.results:
            self.result.message = "No diagnostic results to analyze"
            self.result.status = ExecutionStatus.NOT_RAN
            return self.result

        failed = [key for key, r in data.results.items() if not r.success]
        for key in failed:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Diagnostic collection failed: {key} ({data.results[key].error})",
                priority=EventPriority.WARNING,
            )

        if args.scan_archives:
            for key, result in data.results.items():
                if result.archive_path and os.path.isfile(result.archive_path):
                    self._scan_archive(result.archive_path, key, args.group)
                elif result.archive_path:
                    self._log_event(
                        category=EventCategory.RUNTIME,
                        description=f"Archive not found for {key}: {result.archive_path}",
                        priority=EventPriority.WARNING,
                    )

        success_count = len(data.results) - len(failed)
        error_count = sum(1 for e in self.result.events if e.priority == EventPriority.ERROR)
        warning_count = sum(1 for e in self.result.events if e.priority == EventPriority.WARNING)

        parts = [f"{success_count}/{len(data.results)} collections succeeded"]
        if error_count:
            parts.append(f"{error_count} errors")
        if warning_count:
            parts.append(f"{warning_count} warnings")
        self.result.message = "; ".join(parts)

        if error_count:
            self.result.status = ExecutionStatus.ERROR
        elif warning_count or failed:
            self.result.status = ExecutionStatus.WARNING
        else:
            self.result.status = ExecutionStatus.OK

        return self.result

    def _scan_archive(self, archive_path: str, collection_key: str, group: bool) -> None:
        try:
            with tarfile.open(archive_path, "r:*") as tf:
                members = tf.getmembers()
                for member in members:
                    if not member.isfile():
                        continue
                    if self._matches_any(member.name, DMESG_FILE_PATTERNS):
                        content = self._read_member(tf, member)
                        if content:
                            source = f"{collection_key}:{member.name}"
                            self._scan_content(content, source, DMESG_PATTERNS, group)
                    elif self._matches_any(member.name, JOURNAL_FILE_PATTERNS):
                        content = self._read_member(tf, member)
                        if content:
                            source = f"{collection_key}:{member.name}"
                            self._scan_content(content, source, JOURNAL_PATTERNS, group)
        except (tarfile.TarError, EOFError, OSError) as exc:
            self._log_event(
                category=EventCategory.RUNTIME,
                description=f"Failed to open archive {collection_key}: {exc}",
                priority=EventPriority.WARNING,
            )

    @staticmethod
    def _matches_any(name: str, patterns: list[re.Pattern]) -> bool:
        return any(p.search(name) for p in patterns)

    @staticmethod
    def _read_member(tf: tarfile.TarFile, member: tarfile.TarInfo) -> Optional[str]:
        f = tf.extractfile(member)
        if f is None:
            return None
        try:
            return f.read().decode("utf-8", errors="ignore")
        finally:
            f.close()

    @staticmethod
    def _extract_timestamp(content: str, match_start: int) -> Optional[str]:
        line_start = content.rfind("\n", 0, match_start) + 1
        line_end = content.find("\n", match_start)
        if line_end == -1:
            line_end = len(content)
        line = content[line_start:line_end]
        ts_match = RegexAnalyzer.TIMESTAMP_PATTERN.search(line) or re.search(
            r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:\d{2}))",
            line,
        )
        return ts_match.group(1) if ts_match else None

    def _scan_content(
        self,
        content: str,
        source_file: str,
        patterns: list[tuple[re.Pattern, str, EventPriority]],
        group: bool,
    ) -> None:
        hits: dict[str, tuple[str, EventPriority, int, list[str]]] = {}
        for pattern, label, priority in patterns:
            for match in pattern.finditer(content):
                message = match.group("message").strip()
                if not message:
                    continue
                timestamp = self._extract_timestamp(content, match.start())
                key = f"{label}:{message}" if group else f"{label}:{match.start()}"
                if key in hits:
                    desc, pri, count, timestamps = hits[key]
                    if timestamp:
                        timestamps.append(timestamp)
                    hits[key] = (desc, max(pri, priority), count + 1, timestamps)
                else:
                    excerpt = message[:MAX_EXCERPT_LEN]
                    if len(message) > MAX_EXCERPT_LEN:
                        excerpt += "..."
                    timestamps = [timestamp] if timestamp else []
                    hits[key] = (f"{label}: {excerpt}", priority, 1, timestamps)

        for _key, (description, priority, count, timestamps) in hits.items():
            if group and count > 1:
                description = f"{description} (x{count})"
            data: dict[str, Union[str, int, list[str]]] = {
                "source": source_file,
                "count": count,
            }
            if timestamps:
                data["timestamps"] = timestamps
            self._log_event(
                category=EventCategory.FW,
                description=description,
                priority=priority,
                data=data,
            )

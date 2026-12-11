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
import re
from typing import Any, Optional

from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.interfaces import DataAnalyzer
from nodescraper.models import TaskResult

from .analyzer_args import ConstraintKey, RedfishConstraint, RedfishEndpointAnalyzerArgs
from .endpoint_data import RedfishEndpointDataModel
from .known_defect import (
    KnownDefect,
    match_known_reading,
    normalize_redfish_uri,
    recorded_http_status,
)


def _get_by_path(obj: Any, path: str) -> Any:
    """Get a value from a nested dict/list."""
    if not path.strip():
        return obj
    current: Any = obj
    for segment in path.strip().split("/"):
        if not segment:
            continue
        if current is None:
            return None
        if isinstance(current, list):
            try:
                idx = int(segment)
                current = current[idx] if 0 <= idx < len(current) else None
            except ValueError:
                return None
        elif isinstance(current, dict):
            current = current.get(segment)
        else:
            return None
    return current


def _path_state(obj: Any, path: str) -> tuple[str, Any]:
    """Classify a JSON path as missing, null, or a present value.

    Args:
        obj: Redfish JSON body.
        path: Slash-separated property path.

    Returns:
        A state of missing, null, or value, and the value when one is present.
    """
    segments = [segment for segment in path.strip().split("/") if segment]
    current: Any = obj
    if not segments:
        if current is None:
            return "null", None
        return "value", current
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if isinstance(current, list):
            try:
                item_index = int(segment)
            except ValueError:
                return "missing", None
            if item_index < 0 or item_index >= len(current):
                return "missing", None
            item = current[item_index]
        elif isinstance(current, dict):
            if segment not in current:
                return "missing", None
            item = current[segment]
        else:
            return "missing", None
        if last:
            if item is None:
                return "null", None
            return "value", item
        if item is None:
            return "missing", None
        current = item
    return "missing", None


def _tolerated_http_status(
    defects: list[KnownDefect], uri: str, http_statuses: dict[str, int]
) -> Optional[int]:
    """Return a known HTTP status when this missing URI should not fail analysis.

    Args:
        defects: Configured known defects.
        uri: Check URI that was not in the collected responses.
        http_statuses: Statuses recorded by collection.

    Returns:
        The tolerated status, or None.
    """
    recorded = recorded_http_status(http_statuses, uri)
    target = normalize_redfish_uri(uri)
    for defect in defects:
        if defect.http_status is None:
            continue
        if normalize_redfish_uri(defect.uri) != target:
            continue
        if recorded == defect.http_status:
            return defect.http_status
    return None


def _check_constraint(actual: Any, constraint: RedfishConstraint) -> tuple[bool, str]:
    """Compare actual value to constraint."""
    if isinstance(constraint, dict):
        if ConstraintKey.EXISTS in constraint:
            want = bool(constraint[ConstraintKey.EXISTS])
            ok = (actual is not None) == want
            return ok, f"expected {'present' if want else 'absent'}, got {actual!r}"
        if ConstraintKey.REGEX in constraint:
            pattern = constraint[ConstraintKey.REGEX]
            if not isinstance(actual, str):
                return False, f"expected string matching {pattern!r}, got {actual!r}"
            try:
                ok = re.search(pattern, actual) is not None
            except re.error as exc:
                return False, f"invalid regex {pattern!r}: {exc}"
            return ok, f"expected match for {pattern!r}, got {actual!r}"
        if ConstraintKey.EQ in constraint:
            ok = actual == constraint[ConstraintKey.EQ]
            return ok, f"expected eq {constraint[ConstraintKey.EQ]}, got {actual!r}"
        if ConstraintKey.MIN in constraint or ConstraintKey.MAX in constraint:
            try:
                val = float(actual) if actual is not None else None
                if val is None:
                    return False, f"expected numeric, got {actual!r}"
                if ConstraintKey.MIN in constraint and val < constraint[ConstraintKey.MIN]:
                    return False, f"value {val} below min {constraint[ConstraintKey.MIN]}"
                if ConstraintKey.MAX in constraint and val > constraint[ConstraintKey.MAX]:
                    return False, f"value {val} above max {constraint[ConstraintKey.MAX]}"
                return True, ""
            except (TypeError, ValueError):
                return False, f"expected numeric, got {actual!r}"
        if ConstraintKey.ANY_OF in constraint:
            allowed = constraint[ConstraintKey.ANY_OF]
            if not isinstance(allowed, list):
                return False, "anyOf must be a list"
            ok = actual in allowed
            return ok, f"expected any of {allowed}, got {actual!r}"
    ok = actual == constraint
    return ok, f"expected {constraint!r}, got {actual!r}"


class RedfishEndpointAnalyzer(DataAnalyzer[RedfishEndpointDataModel, RedfishEndpointAnalyzerArgs]):
    """Checks Redfish endpoint responses against configured thresholds and key/value rules."""

    DATA_MODEL = RedfishEndpointDataModel

    DOCUMENTATION_ANALYSIS_ITEMS: tuple[str, ...] = (
        "For each entry in analysis_args.checks, reads JSON paths in collected responses and "
        "compares values to constraints (eq, min/max, anyOf, regex, exists).",
        "URI key `*` runs checks against every collected response body.",
        "analysis_args.known_defects reports a null value, a missing property, or a "
        "listed HTTP status as a warning instead of a failed check.",
    )

    def analyze_data(
        self,
        data: RedfishEndpointDataModel,
        args: Optional[RedfishEndpointAnalyzerArgs] = None,
    ) -> TaskResult:
        """Evaluate checks and report configured known defects.

        Args:
            data: Collected Redfish responses.
            args: Checks and known defects. None skips checks.

        Returns:
            Task result. Known defects are warnings. Other failed checks are errors.
        """
        if not args or not args.checks:
            self.result.status = ExecutionStatus.OK
            self.result.message = "No checks configured"
            return self.result

        failed: list[dict[str, Any]] = []
        known_hits: list[dict[str, Any]] = []
        defects = args.known_defects
        for uri, path_constraints in args.checks.items():
            if uri == "*":
                items = list(data.responses.items())
            else:
                body = data.responses.get(uri)
                items = [(uri, body)] if body is not None else []
            if not items:
                if uri != "*":
                    status = _tolerated_http_status(defects, uri, data.http_statuses)
                    if status is not None:
                        self._log_event(
                            category=EventCategory.RUNTIME,
                            description=f"Redfish GET returned HTTP {status} for {uri}",
                            priority=EventPriority.WARNING,
                            data={"uri": uri, "http_status": status, "known_defect": True},
                            console_log=True,
                        )
                        known_hits.append({"uri": uri, "http_status": status})
                        continue
                    failed.append(
                        {"uri": uri, "path": None, "reason": "URI not in collected responses"}
                    )
                continue
            for response_uri, resp in items:
                for path, constraint in path_constraints.items():
                    state, actual = _path_state(resp, path)
                    kind = match_known_reading(defects, response_uri, path, state)
                    if kind:
                        self._log_event(
                            category=EventCategory.TELEMETRY,
                            description=f"Known defect: {path} on {response_uri} is {kind}",
                            data={"uri": response_uri, "path": path, "known_defect": kind},
                            priority=EventPriority.WARNING,
                            console_log=True,
                        )
                        known_hits.append({"uri": response_uri, "path": path, "known_defect": kind})
                        continue
                    ok, msg = _check_constraint(actual, constraint)
                    if not ok:
                        failed.append(
                            {
                                "uri": response_uri,
                                "path": path,
                                "expected": constraint,
                                "actual": actual,
                                "reason": msg,
                            }
                        )

        if failed:
            description = f"Redfish endpoint checks failed: {len(failed)} failure(s)"
            self._log_event(
                category=EventCategory.TELEMETRY,
                description=description,
                data={"failures": failed},
                priority=EventPriority.WARNING,
                console_log=True,
            )
            self.result.status = ExecutionStatus.ERROR
            self.result.message = f"{len(failed)} check(s) failed"
        elif known_hits:
            self.result.status = ExecutionStatus.WARNING
            self.result.message = f"Known defect(s) reported: {len(known_hits)}"
        else:
            self.result.status = ExecutionStatus.OK
            self.result.message = "All Redfish endpoint checks passed"
        return self.result

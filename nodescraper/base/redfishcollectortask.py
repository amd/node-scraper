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
import logging
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Generic, Iterable, Optional, Union

from requests.status_codes import codes

from nodescraper.connection.redfish import (
    AUTH_STATUS_CODES,
    MultiTargetRedfishConnection,
    RedfishConnection,
    RedfishGetResult,
    RedfishTemplateNode,
    collection_members,
    normalize_redfish_path,
)
from nodescraper.connection.redfish.redfish_connection import RedfishPostResult
from nodescraper.constants import DEFAULT_EVENT_REPORTER
from nodescraper.enums import EventCategory, EventPriority, ExecutionStatus
from nodescraper.generictypes import TCollectArg, TDataModel
from nodescraper.interfaces import DataCollector, TaskResultHook
from nodescraper.interfaces.dataplugin import DataPlugin
from nodescraper.models import SystemInfo, TaskResult, bounded_description
from nodescraper.taskresulthooks.filesystemloghook import hooks_for_fixed_directory

_HARD_FAIL = {ExecutionStatus.ERROR, ExecutionStatus.EXECUTION_FAILURE}
_TARGET_SUCCESS = {ExecutionStatus.OK, ExecutionStatus.WARNING}


class _TargetPrefixAdapter(logging.LoggerAdapter):
    """Prepend ``[target_key]`` to every log message emitted by a per-target collector thread."""

    def __init__(self, logger: logging.Logger, extra: dict[str, Any]) -> None:
        super().__init__(logger, extra)
        self._target_key: str = extra["target_key"]

    def process(self, msg: str, kwargs: Any) -> tuple[str, Any]:
        return f"[{self._target_key}] {msg}", kwargs


def _target_dir_name(target_key: str) -> str:
    """Return a filesystem-safe directory name for a target key.

    Args:
        target_key: Target identifier from the connection config.

    Returns:
        str: Directory name containing only letters, numbers, dot, underscore, and dash.
    """
    # Collapse characters that are unsafe in a log directory name.
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", target_key).strip("._")
    return cleaned or "target"


def combine_target_results(parent: str, results: list[TaskResult]) -> TaskResult:
    """Merge per-target task results.

    Args:
        parent: Parent name stored on the combined result.
        results: Per-target task results.

    Returns:
        TaskResult: Combined result. Mixed success and failure stays at warning.
    """
    aggregated = DataPlugin._aggregate_collection_results(parent, results)
    hard_fail = any(result.status in _HARD_FAIL for result in results)
    succeeded = any(result.status in _TARGET_SUCCESS for result in results)

    # Display one line per target so the summary table is easy to read.
    messages = [r.message for r in results if r.message]
    if messages:
        prefix = (
            "One or more targets failed; continuing with the rest.\n"
            if (hard_fail and succeeded)
            else ""
        )
        aggregated.message = prefix + "\n".join(messages)
        if hard_fail and succeeded:
            aggregated.status = ExecutionStatus.WARNING
    aggregated.details["per_target_messages"] = True

    return aggregated


class RedfishDataCollector(
    DataCollector[RedfishConnection, TDataModel, TCollectArg],
    Generic[TDataModel, TCollectArg],
):
    """Base class for data collectors that use a Redfish connection."""

    # Shared state for _get()/_finalize_get() below. A subclass that tracks its own paginated,
    # budget-bounded collection run (resetting these at the start of collect_data()) gets
    # consistent "did this run fully complete" bookkeeping for free; one that never touches them
    # simply never sets _collection_incomplete and never calls _get() with a custom max_pages.
    _collection_incomplete: bool = False
    _max_pages: int = 200

    def __init__(
        self,
        system_info: SystemInfo,
        connection: RedfishConnection,
        logger: Optional[logging.Logger] = None,
        max_event_priority_level: Union[EventPriority, str] = EventPriority.CRITICAL,
        parent: Optional[str] = None,
        task_result_hooks: Optional[list[TaskResultHook]] = None,
        event_reporter: str = DEFAULT_EVENT_REPORTER,
        session_id: Optional[str] = None,
        **kwargs,
    ):
        """Creates a RedfishDataCollector instance.

        Args:
            system_info (SystemInfo): system info object for target system for data collection
            connection (TConnection): connection object for the data collector
            logger (Optional[logging.Logger], optional): python logger object. Defaults to None.
            max_event_priority_level (Union[EventPriority, str], optional): priority limit for events. Defaults to EventPriority.CRITICAL.
            parent (Optional[str], optional): parent task identifier. Defaults to None.
            task_result_hooks (Optional[list[TaskResultHook]], optional): list of task result hooks. Defaults to None.
            event_reporter (str, optional): Reporter string stored on emitted events. Defaults to DEFAULT_EVENT_REPORTER.
            session_id (Optional[str], optional): session identifier. Defaults to None.
        """
        super().__init__(
            system_info=system_info,
            connection=connection,
            logger=logger,
            max_event_priority_level=max_event_priority_level,
            parent=parent,
            task_result_hooks=task_result_hooks,
            event_reporter=event_reporter,
            session_id=session_id,
            **kwargs,
        )

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Wrap each concrete collector's collect_data with multi-target detection.

        Execution order when collect_data is called:
        1. _multi_target_wrapper (outermost) — checks for MultiTargetRedfishConnection
        2. collect_decorator (from DataCollector) — handles hooks, finalization
        3. Concrete collect_data implementation (innermost)

        In multi-target mode a fresh collector instance is created per target so that
        concurrent threads never share mutable state.
        """
        super().__init_subclass__(**kwargs)  # applies collect_decorator via DataCollector
        if "collect_data" not in vars(cls):
            return
        inner = cls.collect_data  # already wrapped by collect_decorator at this point

        @wraps(inner)
        def _multi_target_wrapper(
            collector: "RedfishDataCollector",
            args: Any = None,
            *,
            _fn: Any = inner,
        ) -> tuple[TaskResult, Any]:
            if not isinstance(collector.connection, MultiTargetRedfishConnection):
                return _fn(collector, args)

            multi_conn: MultiTargetRedfishConnection = collector.connection  # type: ignore[assignment]
            parent_name = collector.parent or type(collector).__name__
            all_results: list[TaskResult] = []
            collected_data: dict[str, Any] = {}
            target_count = len(multi_conn.target_connections)
            configured_workers = multi_conn.max_workers or target_count
            max_workers = min(configured_workers, target_count, 32) if target_count else 1

            def _run_for_target(
                target_key: str, conn: RedfishConnection
            ) -> tuple[str, TaskResult, Any]:
                safe_key = _target_dir_name(target_key)
                collector_log = getattr(collector, "log_path", None)
                target_log = str(Path(collector_log) / safe_key) if collector_log else None
                per_target_hooks = (
                    hooks_for_fixed_directory(collector.task_result_hooks, target_log)
                    if target_log
                    else list(collector.task_result_hooks)
                )

                target_collector = type(collector)(
                    system_info=collector.system_info.model_copy(),
                    connection=conn,
                    logger=_TargetPrefixAdapter(collector.logger, {"target_key": target_key}),  # type: ignore[arg-type]
                    max_event_priority_level=getattr(
                        collector, "max_event_priority_level", EventPriority.CRITICAL
                    ),
                    parent=safe_key,
                    task_result_hooks=per_target_hooks,
                    event_reporter=collector.event_reporter,
                    session_id=collector.session_id,
                    log_path=target_log,
                    system_interaction_level=getattr(collector, "system_interaction_level", None),
                )
                collector.logger.info(
                    "Starting collection for target %r using %s", target_key, parent_name
                )
                result, data = _fn(target_collector, args)
                collector.logger.info("Finished collection for target %r", target_key)

                # Prefix result message with target key for attribution in the summary table.
                if result.message:
                    result.message = f"[{target_key}] {result.message}"

                return target_key, result, data

            if multi_conn.target_connections:
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    futures = {
                        executor.submit(_run_for_target, tk, conn): tk
                        for tk, conn in multi_conn.target_connections.items()
                    }
                    for future in as_completed(futures):
                        target_key = futures[future]
                        try:
                            tk, result, data = future.result()
                            all_results.append(result)
                            if data is not None:
                                multi_conn.multi_target_data[tk] = data
                                collected_data[tk] = data
                        except Exception as exc:
                            collector.logger.error(
                                "Collection failed for target %r: %s", target_key, exc
                            )
                            all_results.append(
                                TaskResult(
                                    status=ExecutionStatus.EXECUTION_FAILURE,
                                    parent=f"{parent_name}[{target_key}]",
                                    message=f"Collection failed for target {target_key!r}: {exc}",
                                )
                            )

            if not all_results:
                return (
                    TaskResult(
                        status=ExecutionStatus.NOT_RAN,
                        parent=parent_name,
                        message="No Redfish targets were collected",
                    ),
                    None,
                )
            merged_data = None
            temp_owners: list[Any] = []
            for target_key, target_data in collected_data.items():
                owner = getattr(target_data, "_temp_dir", None)
                if owner is not None:
                    temp_owners.append(owner)
                if merged_data is None:
                    merged_data = target_data.model_copy(deep=True)
                    for field_name in type(target_data).model_fields:
                        value = getattr(merged_data, field_name, None)
                        if isinstance(value, dict):
                            setattr(
                                merged_data,
                                field_name,
                                {f"{target_key}:{key}": item for key, item in value.items()},
                            )
                else:
                    for field_name in type(target_data).model_fields:
                        existing = getattr(merged_data, field_name, None)
                        incoming = getattr(target_data, field_name, None)
                        if isinstance(existing, dict) and isinstance(incoming, dict):
                            existing.update(
                                {f"{target_key}:{key}": item for key, item in incoming.items()}
                            )
                        elif isinstance(existing, list) and isinstance(incoming, list):
                            existing.extend(incoming)
                        elif incoming is not None and existing is None:
                            if isinstance(incoming, dict):
                                incoming = {
                                    f"{target_key}:{key}": item for key, item in incoming.items()
                                }
                            setattr(merged_data, field_name, incoming)
            if merged_data is not None and temp_owners:
                merged_data._temp_owners = temp_owners
            return combine_target_results(parent_name, all_results), merged_data

        cls.collect_data = _multi_target_wrapper  # type: ignore[method-assign, assignment]

    def _default_discovery_root(self) -> str:
        """Fall back to the active connection's configured Redfish service root, as an absolute
        path (leading slash, no trailing slash), regardless of how api_root happens to be
        configured (with or without slashes). Any collector that walks the resource graph from a
        discovery root can use this when the caller did not supply its own discovery_roots.
        """
        api_root = getattr(self.connection, "api_root", "redfish/v1")
        return "/" + str(api_root).strip("/")

    def _run_redfish_get(
        self,
        path: str,
        log_artifact: bool = True,
        html_view: Optional[bool] = None,
    ) -> RedfishGetResult:
        """Run a Redfish GET request and return the result.

        Args:
            path: Redfish URI path
            log_artifact: If True, append the result to self.result.artifacts.
            html_view: When set, controls HTML artifact output. When omitted, uses
                collection_args.html_view.

        Returns:
            RedfishGetResult: path, success, data (or error), status_code.
        """
        res = self.connection.run_get(path)
        effective_html_view = self._effective_html_view(html_view)
        if log_artifact or effective_html_view:
            res.log_html = effective_html_view
            self.result.artifacts.append(res)
        return res

    def _run_redfish_get_paged(
        self,
        path: str,
        max_pages: int = 200,
        log_artifact: bool = True,
        html_view: Optional[bool] = None,
    ) -> RedfishGetResult:
        """
        Run a Redfish GET and follow Members@odata.nextLink pagination, merging all pages into a single response.

        Args:
            path (str): Redfish URI path.
            max_pages (int, optional): safety cap on the number of pages to follow. Defaults to 200.
            log_artifact (bool, optional): whether we should log the merged result. Defaults to True.
            html_view (Optional[bool], optional): whether to include this request in HTML artifacts.
                When omitted, uses collection_args.html_view.

        Returns:
            RedfishGetResult: path, success, merged data (or error), status_code.
        """
        res = self.connection.run_get_paged(path, max_pages=max_pages)
        effective_html_view = self._effective_html_view(html_view)
        if log_artifact or effective_html_view:
            res.log_html = effective_html_view
            self.result.artifacts.append(res)
        return res

    def _log_redfish_get_failure(
        self, path: str, res: RedfishGetResult, quiet: bool = False
    ) -> bool:
        """Log one categorized event for a Redfish GET result that did not return usable data.

        Differentiates the logged event so a connection-level transport failure (no HTTP
        response at all -- timeout, connection refused, DNS failure, ...), an authentication/
        permission failure (401/403, which likely affects every subsequent request on this
        connection too), a BMC server error (5xx, often transient), and a resource that was
        simply not found are never all reported identically.

        Args:
            path: The Redfish path that was requested (used in the event description).
            res: The GET result to log a failure for (expected to not already be a success with
                data; callers should check that themselves first).
            quiet: When True, an expected 404 "not found" (for example during auto-discovery,
                where most platforms only implement a subset of the standard resource graph) is
                logged at debug level only, with no event.

        Returns:
            True if a WARNING/ERROR event was logged (callers that track their own run
            completeness should treat this as "not a complete OK"); False when the failure was
            quietly swallowed (an expected 404 while quiet=True).
        """
        if quiet and res.status_code == codes.not_found:
            self.logger.debug("Redfish GET skipped for %s: %s", path, res.error or "unknown")
            return False

        status = res.status_code
        # res.error can echo arbitrary, arbitrarily long server/exception text; bounded below.
        error = res.error or "unknown"
        if status is None:
            priority, detail = EventPriority.ERROR, f"transport error: {error}"
        elif status in AUTH_STATUS_CODES:
            priority, detail = (
                EventPriority.ERROR,
                f"authentication/permission error ({status}): {error}",
            )
        elif status == codes.not_found:
            priority, detail = EventPriority.WARNING, f"resource not found (404): {error}"
        elif status >= codes.internal_server_error:
            priority, detail = EventPriority.WARNING, f"BMC server error ({status}): {error}"
        else:
            priority, detail = EventPriority.WARNING, f"{error} (status {status})"

        self._log_event(
            category=EventCategory.RUNTIME,
            description=bounded_description(f"Redfish GET failed for {path}: {detail}"),
            priority=priority,
            console_log=True,
        )
        return True

    def _finalize_get(
        self, path: str, res: RedfishGetResult, quiet: bool
    ) -> tuple[Optional[dict], int]:
        """Apply the shared success/failure bookkeeping to one GET's result.

        Returns (body, pages_fetched). pages_fetched is the actual number of GET requests that
        produced res, so a caller enforcing its own total-request budget (e.g. a discovery walk)
        can charge the real cost instead of a flat 1.
        """
        if res.success and res.data is not None:
            if not res.pages_complete:
                # A later page failed, a continuation link left the authenticated origin, or
                # max_pages was exhausted: this GET "succeeded" but only returned a truncated
                # partial merge, so the run cannot be reported as a complete OK.
                self._collection_incomplete = True
            return res.data, res.pages_fetched
        # _log_redfish_get_failure differentiates the logged event by status code -- a quiet,
        # expected 404 during discovery logs nothing; anything else (auth failure, server error,
        # transport error, ...) means real data may have been missed -- whether this was an
        # explicitly configured URI, a referenced member, or a discovery hop -- so the run cannot
        # be reported as a complete OK.
        if self._log_redfish_get_failure(path, res, quiet=quiet):
            self._collection_incomplete = True
        return None, res.pages_fetched

    def _get(
        self, path: str, quiet: bool = False, max_pages: Optional[int] = None
    ) -> tuple[Optional[dict], int]:
        """GET path, merging Members@odata.nextLink continuation pages (so a paginated
        collection is not silently truncated to its first page) up to max_pages (defaults to
        self._max_pages), and apply the shared success/failure bookkeeping (see _finalize_get).

        Returns (body, pages_fetched); see _finalize_get.
        """
        page_cap = self._max_pages if max_pages is None else max_pages
        res = self._run_redfish_get_paged(path, max_pages=page_cap, log_artifact=True)
        return self._finalize_get(path, res, quiet)

    def _walk_redfish_templates(
        self,
        tree: RedfishTemplateNode,
        roots: Iterable[str],
        visited: set[str],
        max_requests: int,
        max_depth: int,
        fetch_collection: Callable[[str, int], tuple[Optional[dict], int]],
        on_leaf: Callable[[str, Optional[dict], int], int],
    ) -> bool:
        """Walk a merged RedfishTemplateNode tree, enumerating each collection along the way to
        discover real instance paths under a fixed set of standard schema paths (see
        nodescraper.connection.redfish.build_template_tree), rather than reading whatever links
        a body happens to advertise.

        This only implements the generic traversal mechanics (BFS over the tree, request/depth
        budget bookkeeping, and the foreign-origin-URI safety check on every discovered member).
        Fetching a collection and deciding what a discovered "leaf" instance needs (which
        sub-resources to fetch, how to store results) are left entirely to the caller via the
        fetch_collection / on_leaf callbacks, so different collectors can reuse this for their
        own template trees and their own notion of what a discovered resource requires -- for
        example BmcFruCollector walking fru_templates.ASSEMBLY_TEMPLATE_TREE to also fetch each
        leaf's Assembly sub-resource.

        Args:
            tree: Root of the merged template tree to walk (see build_template_tree).
            roots: Absolute Redfish paths to start walking from. Entries that fail
                normalize_redfish_path (empty, or resolve to an absolute/foreign-origin URL) are
                skipped.
            visited: Paths already discovered/processed (mutated in place), shared with any
                other collection the caller already did (for example explicit uris), so a path
                reached both ways is only ever fetched once.
            max_requests: Safety cap on the total number of GET requests this walk issues
                (collection GETs plus whatever fetch_collection/on_leaf report consuming).
            max_depth: Safety cap on how many nested collection levels are followed from a root.
            fetch_collection: fetch_collection(path, remaining_budget) -> (body, pages_fetched).
                Issues one (possibly multi-page) GET of a collection resource; pages_fetched is
                charged against max_requests.
            on_leaf: on_leaf(member_path, inline_body, remaining_budget) -> pages_fetched. Called
                once for each discovered instance whose template node is a leaf (is_leaf=True).
                inline_body is the member's own body when a $expand query already inlined it,
                else None. remaining_budget lets the callback decide how much further fetching it
                can still afford; pages_fetched (however many GETs it actually issued) is charged
                against max_requests.

        Returns:
            True if the walk was incomplete: the request budget ran out before a collection or
            leaf could be fetched, or the depth cap blocked traversal of a nested collection a
            discovered resource actually has. (fetch_collection/on_leaf may separately report
            their own incompleteness to the caller however they see fit; this only covers what
            the walk itself decided not to attempt.)
        """
        incomplete = False
        budget = max_requests
        stack: deque[tuple[str, RedfishTemplateNode, int]] = deque(
            (root, tree, 0) for root in (normalize_redfish_path(r) for r in roots) if root
        )
        while stack:
            base, node, depth = stack.popleft()
            for segment, child in node.children.items():
                if budget <= 0:
                    incomplete = True
                    continue
                collection_path = base.rstrip("/") + "/" + segment
                body, pages_fetched = fetch_collection(collection_path, budget)
                budget -= pages_fetched
                if body is None:
                    continue

                for member_uri, inline_body in collection_members(body):
                    member_path = normalize_redfish_path(member_uri)
                    if not member_path or member_path in visited:
                        continue
                    visited.add(member_path)

                    if child.is_leaf:
                        if budget <= 0:
                            incomplete = True
                        else:
                            pages_fetched = on_leaf(member_path, inline_body, budget)
                            budget -= pages_fetched

                    if child.children:
                        if depth >= max_depth:
                            # The depth cap is blocking traversal of a nested collection this
                            # resource type actually has: the walk did not finish exploring the
                            # resource graph.
                            incomplete = True
                        else:
                            stack.append((member_path, child, depth + 1))
        return incomplete

    def _append_redfish_artifact(
        self,
        res: RedfishGetResult,
        *,
        log_artifact: bool = True,
        html_view: Optional[bool] = None,
    ) -> RedfishGetResult:
        """Append a Redfish GET result to task artifacts with log flags applied."""
        effective_html_view = self._effective_html_view(html_view)
        if log_artifact or effective_html_view:
            res.log_html = effective_html_view
            self.result.artifacts.append(res)
        return res

    def _run_redfish_post(
        self,
        path: str,
        payload: Optional[dict] = None,
        log_artifact: bool = True,
    ) -> RedfishPostResult:
        """Run a Redfish POST request and return the result.

        Args:
            path: Redfish URI path.
            payload: JSON payload body. Defaults to an empty dict.
            log_artifact: If True, append the result to self.result.artifacts.

        Returns:
            RedfishPostResult: path, success, data (or error), status_code.
        """
        path_norm = path.strip()
        if not path_norm.startswith("/"):
            path_norm = "/" + path_norm
        try:
            resp = self.connection.post(path_norm, json=payload or {})
            success = resp.ok
            status_code = resp.status_code
            try:
                data = resp.json() if resp.content else None
                if not isinstance(data, dict):
                    data = None
            except Exception:
                data = None
            error = (
                None if success else f"POST {path_norm} failed: {resp.status_code} {resp.reason}"
            )
            result = RedfishPostResult(
                path=path_norm,
                success=success,
                data=data,
                error=error,
                status_code=status_code,
            )
        except Exception as exc:
            result = RedfishPostResult(
                path=path_norm,
                success=False,
                error=str(exc),
                status_code=None,
            )
        if log_artifact:
            self.result.artifacts.append(result)
        return result

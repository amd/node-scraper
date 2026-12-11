###############################################################################
#
# MIT License
#
# Copyright (c) 2025 Advanced Micro Devices, Inc.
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
import abc
import inspect
import logging
from enum import Enum
from functools import wraps
from typing import Callable, ClassVar, Generic, Optional, Type, Union

from pydantic import BaseModel, ValidationError

from nodescraper.constants import DEFAULT_EVENT_REPORTER
from nodescraper.enums import (
    EventCategory,
    EventPriority,
    ExecutionStatus,
    SystemInteractionLevel,
)
from nodescraper.generictypes import TCollectArg, TDataModel
from nodescraper.interfaces.task import SystemCompatibilityError, Task
from nodescraper.models import DataModel, SystemInfo, TaskResult
from nodescraper.typeutils import TypeUtils
from nodescraper.utils import get_exception_traceback

from .connectionmanager import TConnection
from .taskresulthook import TaskResultHook


def _supported_sku_name_set(
    supported: Optional[set[Union[str, Enum]]],
) -> Optional[set[str]]:
    """Map ``SUPPORTED_SKUS`` to string names for comparison with ``SystemInfo.sku``."""
    if not supported:
        return None
    names: set[str] = set()
    for item in supported:
        if isinstance(item, Enum):
            names.add(item.name)
        elif isinstance(item, str):
            names.add(item)
        else:
            names.add(str(item))
    return names


def collect_decorator(
    func: Callable[..., tuple[TaskResult, Optional[TDataModel]]],
) -> Callable[..., tuple[TaskResult, Optional[TDataModel]]]:
    @wraps(func)
    def wrapper(
        collector: "DataCollector", args: Optional[TCollectArg] = None
    ) -> tuple[TaskResult, Optional[TDataModel]]:
        collector.logger.info("Running data collector: %s", collector.__class__.__name__)
        collector.result = collector._init_result()
        try:
            if isinstance(args, dict):
                arg_types = TypeUtils.get_func_arg_types(func)
                collection_arg_model = next(
                    (
                        type_class.type_class
                        for type_class in arg_types["args"].type_classes
                        if issubclass(type_class.type_class, BaseModel)
                    ),
                    None,
                )
                if not collection_arg_model:
                    raise ValueError("No model defined for analysis args")
                args = collection_arg_model(**args)  # type: ignore
            collector.apply_collection_html_view(args)
            result, data = func(collector, args)
        except Exception as exception:
            if isinstance(exception, ValidationError):
                collector._log_event(
                    category=EventCategory.RUNTIME,
                    description="Pydantic validation error",
                    data={"errors": exception.errors(include_url=False)},
                    priority=EventPriority.CRITICAL,
                    console_log=True,
                )
                collector.logger.error(
                    "Pydantic validation error in data collector %s: %s",
                    collector.__class__.__name__,
                    exception.errors(include_url=False),
                )
            else:
                collector._log_event(
                    category=EventCategory.RUNTIME,
                    description=f"Exception: {str(exception)}",
                    data=get_exception_traceback(exception),
                    priority=EventPriority.CRITICAL,
                    console_log=True,
                )
                collector.logger.exception(
                    "Exception in data collector %s", collector.__class__.__name__
                )
            collector.result.status = ExecutionStatus.EXECUTION_FAILURE
            result = collector.result
            data = None

        if data is None and result.status in {ExecutionStatus.OK, ExecutionStatus.UNSET}:
            # If the collector doesn't set the result status but no data was collected, mark it as a failure
            # If a collector does not want to return data it should be under NOT_RAN, OK must return a data model.
            if result.message == "":
                result.message = "Data Model was not collected and collection failed without specific error message"
            result.status = ExecutionStatus.EXECUTION_FAILURE

        result.finalize(collector.logger)

        collector._run_hooks(result, data=data)

        return result, data

    return wrapper


class DataCollector(Task, abc.ABC, Generic[TConnection, TDataModel, TCollectArg]):
    """Parent class for all data collectors"""

    TASK_TYPE = "DATA_COLLECTOR"

    DATA_MODEL: Type[TDataModel]

    # A set of supported SKUs for this data collector (strings or enum members; enum uses .name)
    SUPPORTED_SKUS: ClassVar[Optional[set[Union[str, Enum]]]] = None

    # A set of supported Platforms for this data collector,
    SUPPORTED_PLATFORMS: ClassVar[Optional[set[str]]] = None

    def __init__(
        self,
        system_info: SystemInfo,
        connection: TConnection,
        logger: Optional[logging.Logger] = None,
        system_interaction_level: Optional[
            Union[SystemInteractionLevel, str]
        ] = SystemInteractionLevel.INTERACTIVE,
        max_event_priority_level: Union[EventPriority, str] = EventPriority.CRITICAL,
        parent: Optional[str] = None,
        task_result_hooks: Optional[list[TaskResultHook]] = None,
        event_reporter: str = DEFAULT_EVENT_REPORTER,
        session_id: Optional[str] = None,
        log_path: Optional[str] = None,
        **kwargs,
    ):
        """data collector init function

        Args:
            system_info (SystemInfo): system info object for target system for data collection
            connection (TConnection): connection object for the data collector
            logger (Optional[logging.Logger], optional): python logger object. Defaults to None.
            system_interaction_level (SystemInteractionLevel | str | None): The interaction level which the collector will use
                determine which commands it can run and how invasive the interactions can be when running those commands. None means SystemInteractionLevel.INTERACTIVE. Defaults to SystemInteractionLevel.INTERACTIVE.
            max_event_priority_level (Union[EventPriority, str], optional): priority limit for events. Defaults to EventPriority.CRITICAL.
            parent (Optional[str], optional): parent task identifier. Defaults to None.
            task_result_hooks (Optional[list[TaskResultHook]], optional): list of task result hooks. Defaults to None.
            event_reporter (str, optional): Reporter string stored on emitted events. Defaults to DEFAULT_EVENT_REPORTER.
            session_id (Optional[str], optional): session identifier. Defaults to None.
            log_path (Optional[str], optional): file system log path. Defaults to None.
        """
        super().__init__(
            system_info=system_info,
            logger=logger,
            max_event_priority_level=max_event_priority_level,
            parent=parent,
            task_result_hooks=task_result_hooks,
            event_reporter=event_reporter,
            session_id=session_id,
        )
        if system_interaction_level is None:
            system_interaction_level = SystemInteractionLevel.INTERACTIVE
        if isinstance(system_interaction_level, str):
            system_interaction_level = getattr(SystemInteractionLevel, system_interaction_level)

        self.log_path: str | None = log_path
        self.system_interaction_level: SystemInteractionLevel = system_interaction_level
        self.connection: TConnection = connection
        self._html_view: bool = False

        allowed_skus = _supported_sku_name_set(self.SUPPORTED_SKUS)
        if (
            allowed_skus is not None
            and self.system_info.sku is not None
            and self.system_info.sku not in allowed_skus
        ):
            raise SystemCompatibilityError(
                f"{self.system_info.sku} SKU is not supported for this collector"
            )
        if self.SUPPORTED_PLATFORMS and self.system_info.platform not in self.SUPPORTED_PLATFORMS:
            raise SystemCompatibilityError(
                f"{self.system_info.platform} platform is not supported for this collector"
            )

    def apply_collection_html_view(self, args: Optional[TCollectArg]) -> None:
        """Apply collection_args.html_view for this collector run."""
        if args is not None and hasattr(args, "html_view"):
            self._html_view = bool(args.html_view)
        else:
            self._html_view = False

    def _effective_html_view(self, html_view: Optional[bool]) -> bool:
        """Resolve per-call html_view override against collection_args.html_view."""
        if html_view is not None:
            return html_view
        return self._html_view

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        if not inspect.isabstract(cls):
            if not hasattr(cls, "DATA_MODEL"):
                raise TypeError(f"No data model set for {cls.__name__}")
            if not issubclass(cls.DATA_MODEL, DataModel):
                raise TypeError(f"DATA_MODEL must be a subclass of DataModel in {cls.__name__}")
        if hasattr(cls, "collect_data"):
            if "collect_data" in vars(cls):
                cls.collect_data = collect_decorator(cls.collect_data)
        else:
            raise TypeError(f"Data collector {cls.__name__} must implement collect_data")

    @abc.abstractmethod
    def collect_data(
        self, args: Optional[TCollectArg] = None
    ) -> tuple[TaskResult, Optional[TDataModel]]:
        """Collect data from a target system

        Args:
            args (Optional[TCollectArg], optional): collection arguments for this data collection run. Defaults to None.

        Returns:
            tuple[TaskResult, Optional[TDataModel]]: tuple containing result and data model. No DataModel for collection failure cases therefore
            it is optional.
        """

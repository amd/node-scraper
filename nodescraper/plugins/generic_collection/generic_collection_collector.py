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
from typing import Optional

from nodescraper.base import InBandDataCollector
from nodescraper.enums import (
    EventCategory,
    EventPriority,
    ExecutionStatus,
    OSFamily,
    SystemInteractionLevel,
)
from nodescraper.models import TaskResult

from .collector_args import CommandSpec, GenericCollectionCollectorArgs
from .generic_collection_data import CommandCollectionResult, GenericCollectionDataModel


class GenericCollectionCollector(
    InBandDataCollector[GenericCollectionDataModel, GenericCollectionCollectorArgs]
):
    """Run user-configured shell commands and report per-command success."""

    DATA_MODEL = GenericCollectionDataModel
    SUPPORTED_OS_FAMILY: set[OSFamily] = {OSFamily.WINDOWS, OSFamily.LINUX, OSFamily.UNKNOWN}

    DOCUMENTATION_COLLECTION_ITEMS: tuple[str, ...] = (
        "Runs each command from collection_args.commands on the target (in-band host, BMC, or AMC over OOB SSH).",
        "Commands are user-configured; there are no fixed CMD_* class fields.",
    )

    @staticmethod
    def _resolve_required_interaction_level(
        command_specification: CommandSpec, args: GenericCollectionCollectorArgs
    ) -> SystemInteractionLevel:
        """Return the interaction level a configured command needs.

        Args:
            command_specification: The configured command.
            args: Collector args that carry the default level.

        Returns:
            The level named by the command, or the collector default when the command sets none.
        """
        if command_specification.required_interaction_level is not None:
            return command_specification.required_interaction_level
        return args.required_interaction_level

    def collect_data(
        self, args: Optional[GenericCollectionCollectorArgs] = None
    ) -> tuple[TaskResult, Optional[GenericCollectionDataModel]]:
        if args is None:
            args = GenericCollectionCollectorArgs()

        if not args.commands:
            self.result.message = "No commands configured"
            self.result.status = ExecutionStatus.NOT_RAN
            return self.result, None

        results: list[CommandCollectionResult] = []
        for command_specification in args.commands:
            command = command_specification.command.strip()
            if not command:
                continue

            sudo = (
                command_specification.sudo if command_specification.sudo is not None else args.sudo
            )
            timeout = (
                command_specification.timeout
                if command_specification.timeout is not None
                else args.timeout
            )
            include_stdout = (
                command_specification.include_stdout
                if command_specification.include_stdout is not None
                else args.include_stdout
            )

            required_level = self._resolve_required_interaction_level(command_specification, args)
            if self.system_interaction_level < required_level:
                skip_reason = (
                    f"system_interaction_level is {self.system_interaction_level.name} "
                    f"(requires {required_level.name})"
                )
                results.append(
                    CommandCollectionResult(
                        name=command_specification.name,
                        command=command,
                        success=False,
                        sudo=sudo,
                        skipped=True,
                        skip_reason=skip_reason,
                    )
                )
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=f"Skipped command: {skip_reason}: {command!r}",
                    data={
                        "name": command_specification.name,
                        "command": command,
                        "required_interaction_level": required_level.name,
                        "system_interaction_level": self.system_interaction_level.name,
                    },
                    priority=EventPriority.WARNING,
                    console_log=True,
                )
                continue

            command_artifact = self._run_sut_cmd(
                command,
                sudo=sudo,
                timeout=timeout,
            )
            success = command_artifact.exit_code == 0
            command_collection_result = CommandCollectionResult(
                name=command_specification.name,
                command=command,
                success=success,
                exit_code=command_artifact.exit_code,
                sudo=sudo,
                stdout=command_artifact.stdout if include_stdout else None,
                stderr=command_artifact.stderr or None,
            )
            results.append(command_collection_result)

            if success:
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=f"Command succeeded: {command!r}",
                    data={
                        "name": command_specification.name,
                        "command": command,
                        "exit_code": command_artifact.exit_code,
                        "sudo": sudo,
                    },
                    priority=EventPriority.INFO,
                )
            else:
                self._log_event(
                    category=EventCategory.RUNTIME,
                    description=f"Command failed: {command!r}",
                    data={
                        "name": command_specification.name,
                        "command": command,
                        "exit_code": command_artifact.exit_code,
                        "sudo": sudo,
                        "stderr": command_artifact.stderr,
                    },
                    priority=EventPriority.ERROR,
                    console_log=True,
                )

        if not results:
            self.result.message = "No commands configured"
            self.result.status = ExecutionStatus.NOT_RAN
            return self.result, None

        success_count = sum(1 for result in results if result.success)
        skipped_count = sum(1 for result in results if result.skipped)
        failed_count = len(results) - success_count - skipped_count
        self.result.message = (
            f"Generic collection: {success_count}/{len(results)} commands succeeded"
        )
        if skipped_count:
            self.result.message += f", {skipped_count} skipped"
        if failed_count:
            self.result.status = ExecutionStatus.ERROR
        elif skipped_count:
            self.result.status = ExecutionStatus.WARNING
        else:
            self.result.status = ExecutionStatus.OK
        return self.result, GenericCollectionDataModel(results=results)

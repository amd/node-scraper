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

from pydantic import Field, model_validator

from nodescraper.models import DataModel


class CommandCollectionResult(DataModel):
    """Outcome of running one configured shell command."""

    command: str
    name: str
    success: bool
    exit_code: Optional[int] = None
    sudo: bool = False
    stdout: Optional[str] = None
    stderr: Optional[str] = None
    skipped: bool = False
    skip_reason: Optional[str] = None

    @model_validator(mode="after")
    def _require_exit_code_unless_skipped(self) -> "CommandCollectionResult":
        if self.exit_code is None and not self.skipped:
            raise ValueError("exit_code is required unless the command was skipped")
        return self


class GenericCollectionDataModel(DataModel):
    """Results for each command configured in collection_args."""

    results: list[CommandCollectionResult] = Field(default_factory=list)

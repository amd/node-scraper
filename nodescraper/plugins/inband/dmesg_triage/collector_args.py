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
from pydantic import Field

from nodescraper.models import CollectorArgs


class DmesgTriageCollectorArgs(CollectorArgs):
    max_pids: int = Field(
        default=3,
        ge=1,
        le=50,
        description="Maximum number of KFD processes to dump.",
    )
    rocgdb_path: str = Field(
        default="/opt/rocm/bin/rocgdb",
        description="Path to the rocgdb binary.",
    )
    timeout_seconds: int = Field(
        default=30,
        ge=1,
        le=300,
        description="Per-process timeout in seconds for each rocgdb and gdb invocation.",
    )
    skip_sudo: bool = Field(
        default=False,
        description="Skip this plugin when sudo is unavailable; exits with NOT_RAN.",
    )

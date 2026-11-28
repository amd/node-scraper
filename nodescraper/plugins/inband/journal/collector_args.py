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

from typing import Optional, Union

from pydantic import Field, field_validator

from nodescraper.models import CollectorArgs


class JournalCollectorArgs(CollectorArgs):
    boot: Optional[list[int]] = Field(
        default=None,
        description=(
            "journalctl -b offsets to collect. One integer or a list of integers. "
            "0 is the current boot and -1 is the previous boot. Omit to read the current boot."
        ),
    )

    @field_validator("boot", mode="before")
    @classmethod
    def normalize_boot(cls, value: Union[int, list[int], None]) -> Optional[list[int]]:
        """Store one boot offset or many as a list.

        Args:
            value: Omitted, one offset, or a list of offsets.

        Returns:
            None when omitted, otherwise the offsets to collect.
        """
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("boot must be an integer offset or a list of offsets")
        if isinstance(value, int):
            return [value]
        if isinstance(value, list) and not value:
            raise ValueError("boot list is empty")
        return value

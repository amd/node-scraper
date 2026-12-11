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
"""A field annotation that masks any value in JSON dumps, like SecretStr, for data of any type."""

from typing import Annotated, Any, Optional, TypeVar

from pydantic import PlainSerializer

# Same mask pydantic emits when it dumps a SecretStr
REDACTED = "**********"

T = TypeVar("T")


def _mask(value: Any) -> Optional[str]:
    """Mask a sensitive value for a JSON dump.

    Args:
        value: The field value.

    Returns:
        Optional[str]: REDACTED for any value that is not None, else None.
    """
    return None if value is None else REDACTED


Sensitive = Annotated[T, PlainSerializer(_mask, when_used="json")]
"""Mark a field of any type as sensitive, e.g. ``Sensitive[PKey]``, ``Optional[Sensitive[dict]]``.

In python mode (``model_dump()``, attribute access) the value is untouched, so code reads the real
value and nothing is wrapped; that is the difference from ``SecretStr`` / ``pydantic.Secret``.
In JSON mode (``model_dump(mode="json")``, ``model_dump_json()``) the value is dumped as
``"**********"`` (None stays None), including where the model is nested in another model.
"""

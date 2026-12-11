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
import json
from typing import Optional

from pydantic import BaseModel, ConfigDict

from nodescraper.models import Sensitive
from nodescraper.models.sensitive import REDACTED

SENTINEL = "sentinel-secret"


class _Opaque:
    """Arbitrary object whose str/repr is the secret."""

    def __str__(self) -> str:
        return SENTINEL

    __repr__ = __str__


class SensitiveModel(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "test_host"
    token: Sensitive[str]
    extra: Sensitive[dict]
    pin: Optional[Sensitive[int]] = None
    blob: Sensitive[_Opaque]


class OuterModel(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    inner: SensitiveModel
    items: list[SensitiveModel] = []


def _model(pin: Optional[int] = 1234) -> SensitiveModel:
    return SensitiveModel(token=SENTINEL, extra={"tenant": SENTINEL}, pin=pin, blob=_Opaque())


def test_redacted_matches_secretstr_mask():
    assert REDACTED == "**********"


def test_python_mode_keeps_real_values():
    model = _model()

    assert model.token == SENTINEL
    assert model.extra == {"tenant": SENTINEL}
    assert model.pin == 1234
    assert isinstance(model.blob, _Opaque)
    dumped = model.model_dump()
    assert dumped["token"] == SENTINEL
    assert dumped["extra"] == {"tenant": SENTINEL}
    assert dumped["pin"] == 1234
    assert dumped["blob"] is model.blob


def test_json_mode_masks_each_value():
    dumped = _model().model_dump(mode="json")

    assert dumped == {
        "name": "test_host",
        "token": REDACTED,
        "extra": REDACTED,
        "pin": REDACTED,
        "blob": REDACTED,
    }
    assert SENTINEL not in json.dumps(dumped)


def test_unset_optional_stays_none():
    dumped = _model(pin=None).model_dump(mode="json")

    assert dumped["pin"] is None
    assert dumped["token"] == REDACTED


def test_nested_model_masked():
    outer = OuterModel(inner=_model(), items=[_model(pin=None)])

    dumped = outer.model_dump(mode="json")

    assert dumped["inner"]["token"] == REDACTED
    assert dumped["inner"]["blob"] == REDACTED
    assert dumped["items"][0]["extra"] == REDACTED
    assert dumped["items"][0]["pin"] is None
    assert SENTINEL not in json.dumps(dumped)
    # python mode of the outer model keeps the real values
    assert outer.model_dump()["inner"]["token"] == SENTINEL


def test_model_dump_json_has_no_sentinel():
    outer = OuterModel(inner=_model(), items=[_model()])

    assert SENTINEL not in outer.model_dump_json()
    assert SENTINEL not in _model().model_dump_json()

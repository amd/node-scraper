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

import json
from typing import Optional

import pytest
from pydantic import SecretStr

from nodescraper.models import AnalyzerArgs


class MyArgs(AnalyzerArgs):
    args_foo: int

    @classmethod
    def build_from_model(cls, datamodel):
        return cls(args_foo=datamodel.foo)


def test_build_from_model(dummy_data_model):
    dummy = dummy_data_model(foo=1)
    args = MyArgs.build_from_model(dummy)
    assert isinstance(args, MyArgs)
    assert args.args_foo == dummy.foo
    dump = args.model_dump(mode="json", exclude_none=True)
    assert dump == {"args_foo": 1}


def test_base_build_from_model_not_implemented():
    with pytest.raises(NotImplementedError):
        AnalyzerArgs.build_from_model("anything")


class SecretAnalyzerArgs(AnalyzerArgs):
    pattern: str = "error"
    api_token: Optional[SecretStr] = None


def test_analyzer_args_json_dump_keeps_values():
    assert MyArgs(args_foo=3).model_dump(mode="json") == {"args_foo": 3}


def test_analyzer_args_json_dump_masks_secret_fields():
    args = SecretAnalyzerArgs(api_token="sentinel-secret")

    scrubbed = args.model_dump(mode="json")

    assert scrubbed == {"pattern": "error", "api_token": "**********"}
    assert "sentinel-secret" not in json.dumps(scrubbed)
    assert args.api_token is not None and args.api_token.get_secret_value() == "sentinel-secret"


def test_analyzer_args_json_dump_drops_unset_secret():
    # AnalyzerArgs' serializer drops None values in JSON mode too
    assert SecretAnalyzerArgs().model_dump(mode="json") == {"pattern": "error"}

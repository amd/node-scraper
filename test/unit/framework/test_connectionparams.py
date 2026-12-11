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
from __future__ import annotations

import json
from typing import Optional

from pydantic import BaseModel, SecretStr

from nodescraper.models import ConnectionParams


class MyConnectionParams(ConnectionParams):
    host: str
    password: Optional[SecretStr] = None


def test_connection_params_is_base_model():
    assert issubclass(ConnectionParams, BaseModel)


def test_json_dump_masks_secret_and_keeps_plain_field():
    params = MyConnectionParams(host="test_host", password="sentinel-secret")

    scrubbed = params.model_dump(mode="json")

    assert scrubbed == {"host": "test_host", "password": "**********"}
    assert "sentinel-secret" not in json.dumps(scrubbed)
    # the model itself keeps the real value
    assert params.password is not None
    assert params.password.get_secret_value() == "sentinel-secret"


def test_json_dump_keeps_unset_secret_as_none():
    scrubbed = MyConnectionParams(host="test_host").model_dump(mode="json")

    assert scrubbed == {"host": "test_host", "password": None}
    json.dumps(scrubbed)

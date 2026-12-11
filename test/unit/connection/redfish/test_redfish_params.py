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

from nodescraper.connection.redfish.redfish_params import RedfishConnectionParams

MASK = "**********"
SENTINEL = "sentinel-secret"


def test_redfish_params_json_dump_masks_top_level_and_target_passwords():
    params = RedfishConnectionParams(
        username="admin",
        password=SENTINEL,
        targets=[
            RedfishConnectionParams(target_key="node-a", host="bmc.example.com", password=SENTINEL),
            RedfishConnectionParams(target_key="node-b", host="bmc-b.example.com"),
        ],
    )

    scrubbed = params.model_dump(mode="json")

    assert SENTINEL not in json.dumps(scrubbed)
    assert scrubbed["password"] == MASK
    assert scrubbed["username"] == "admin"
    assert scrubbed["targets"][0]["password"] == MASK
    assert scrubbed["targets"][0]["host"] == "bmc.example.com"
    assert scrubbed["targets"][0]["target_key"] == "node-a"
    assert scrubbed["targets"][1]["password"] is None
    assert scrubbed["targets"][1]["host"] == "bmc-b.example.com"
    assert scrubbed["use_session_auth"] is True


def test_redfish_params_json_dump_keeps_unset_password_as_none():
    scrubbed = RedfishConnectionParams(host="bmc.example.com", username="admin").model_dump(
        mode="json"
    )

    assert scrubbed["password"] is None
    assert scrubbed["host"] == "bmc.example.com"
    assert scrubbed["targets"] is None

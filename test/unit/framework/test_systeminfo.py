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
from nodescraper.enums import SystemLocation
from nodescraper.models import SystemInfo
from nodescraper.models import systeminfo as systeminfo_mod


def test_system_info_name_defaults_to_none():
    assert SystemInfo().name is None


def test_system_info_location_defaults_to_none():
    assert SystemInfo().location is None


def test_system_info_explicit_name_and_location_kept():
    info = SystemInfo(name="test_host", location=SystemLocation.REMOTE)
    assert info.name == "test_host"
    assert info.location == SystemLocation.REMOTE


def test_system_info_dump_omits_unset_name_and_location():
    dumped = SystemInfo().model_dump(exclude_none=True)
    assert "name" not in dumped
    assert "location" not in dumped


def test_system_location_switch_enabled_by_default():
    assert systeminfo_mod.SYSTEM_LOCATION_ENABLED is True


def test_system_location_deprecation_msg_points_to_connection_config():
    msg = systeminfo_mod.SYSTEM_LOCATION_DEPRECATION_MSG
    assert "deprecated" in msg
    assert "--sys-location" in msg
    assert "--connection-config" in msg
    assert "InBandConnectionManager" in msg

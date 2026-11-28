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
import pytest

from nodescraper.enums import EventPriority
from nodescraper.helpers import decode_event_utils


@pytest.mark.parametrize(
    "severity, expected",
    [
        ("Fatal", EventPriority.CRITICAL),
        ("Uncorrected", EventPriority.ERROR),
        ("Non-Fatal", EventPriority.ERROR),
        ("fail to init", EventPriority.ERROR),
        ("Corrected", EventPriority.WARNING),
        ("Informational", EventPriority.INFO),
        ("something new", EventPriority.WARNING),
    ],
)
def test_severity_priority(severity, expected):
    assert decode_event_utils.severity_priority(severity) == expected


def test_normalize_severity():
    assert decode_event_utils.normalize_severity(" Non-Fatal ") == "non_fatal"
    assert decode_event_utils.normalize_severity("Fail To Init") == "fail_to_init"


def test_event_severities_reads_both_key_names():
    assert decode_event_utils.event_severities({"event_report": {"severity": "Fatal"}}) == ["Fatal"]
    assert decode_event_utils.event_severities(
        {"event_report": {"error_severity": "Corrected"}}
    ) == ["Corrected"]


def test_event_severities_reads_a_list_of_reports():
    event = {"event_report": [{"severity": "Corrected"}, {"severity": "Fatal"}]}
    assert decode_event_utils.event_severities(event) == ["Corrected", "Fatal"]
    assert decode_event_utils.event_severity_text(event) == "Corrected | Fatal"


def test_event_severities_falls_back_to_metadata():
    event = {"event_report": {}, "metadata": {"severity": "Recoverable"}}
    assert decode_event_utils.event_severities(event) == ["Recoverable"]


def test_event_severity_text_without_severity():
    assert decode_event_utils.event_severity_text({}) is None


def test_event_priority_uses_the_highest_severity():
    event = {"event_report": [{"severity": "Corrected"}, {"severity": "Fatal"}]}
    assert decode_event_utils.event_priority(event) == EventPriority.CRITICAL


def test_event_priority_for_corrupted_record():
    event = {"validation": {"corrupted": True}, "event_report": {"severity": "Corrected"}}
    assert decode_event_utils.event_priority(event) == EventPriority.ERROR


def test_event_priority_without_severity():
    assert decode_event_utils.event_priority({}) == EventPriority.WARNING


def test_event_description_order():
    assert (
        decode_event_utils.event_description(
            {"event_report": {"error_type": "LINK", "name": "ignored"}}
        )
        == "LINK"
    )
    assert (
        decode_event_utils.event_description({"metadata": {"event_class": "mpx_tracelog"}})
        == "mpx_tracelog"
    )
    assert decode_event_utils.event_description({}) == "Decoded event"
    assert (
        decode_event_utils.event_description(
            {"event_report": [{"severity": "Fatal"}, {"name": "LINK"}]}
        )
        == "LINK"
    )
    assert (
        decode_event_utils.event_description(
            {"event_report": [{"error_type": "first"}, {"error_type": "second"}]}
        )
        == "first"
    )
    assert (
        decode_event_utils.event_description(
            {"event_report": [], "metadata": {"event_class": "mpx_tracelog"}}
        )
        == "mpx_tracelog"
    )
    assert decode_event_utils.event_description({}, default="CPER event") == "CPER event"


def test_first_afid():
    assert decode_event_utils.first_afid({"events": [{"analysis": {"afid": [12, 34]}}]}) == 12
    assert decode_event_utils.first_afid({"analysis": {"afid": [7]}}) == 7
    assert decode_event_utils.first_afid({"analysis": {"afid": []}}) is None
    assert decode_event_utils.first_afid({}) is None
    assert (
        decode_event_utils.first_afid(
            {"events": [{"analysis": {"afid": []}}, {}, {"analysis": {"afid": [7, 8]}}]}
        )
        == 7
    )
    assert decode_event_utils.first_afid({"events": [{"analysis": {"afid": []}}]}) is None

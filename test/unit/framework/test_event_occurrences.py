###############################################################################
#
# MIT License
#
# Copyright (c) 2026 Advanced Micro Devices, Inc.
#
###############################################################################
"""Tests for Event.occurrences property."""
import datetime

from nodescraper.enums import EventPriority
from nodescraper.models.event import Event


def _utc(year, month, day, hour=0, minute=0, second=0):
    return datetime.datetime(year, month, day, hour, minute, second, tzinfo=datetime.timezone.utc)


def _event(**kwargs):
    defaults = {
        "category": "TEST",
        "description": "test event",
        "priority": EventPriority.ERROR,
    }
    defaults.update(kwargs)
    return Event(**defaults)


def test_non_grouped_event_returns_creation_timestamp():
    event = _event()
    assert event.occurrences == [event.timestamp]


def test_non_grouped_event_with_no_data_returns_creation_timestamp():
    event = _event(data={})
    assert event.occurrences == [event.timestamp]
    assert len(event.occurrences) == 1


def test_grouped_event_with_iso_timestamps():
    t1 = "2026-01-01T10:00:00+00:00"
    t2 = "2026-01-01T11:00:00+00:00"
    t3 = "2026-01-01T12:00:00+00:00"
    event = _event(data={"timestamps": [t1, t2, t3], "count": 3})

    assert event.occurrences == [_utc(2026, 1, 1, 10), _utc(2026, 1, 1, 11), _utc(2026, 1, 1, 12)]


def test_grouped_event_with_comma_form_timestamps():
    t1 = "2026-01-01T10:00:00,000000+00:00"
    t2 = "2026-01-01T11:00:00,000000+00:00"
    event = _event(data={"timestamps": [t1, t2], "count": 2})

    assert event.occurrences == [_utc(2026, 1, 1, 10), _utc(2026, 1, 1, 11)]


def test_grouped_event_with_datetime_objects():
    t1 = _utc(2026, 1, 1, 10)
    t2 = _utc(2026, 1, 1, 11)
    event = _event(data={"timestamps": [t1, t2], "count": 2})

    assert event.occurrences == [t1, t2]


def test_ungrouped_event_with_single_timestamp_string():
    event = _event(data={"timestamp": "2026-01-01T10:00:00,000000+00:00"})

    assert event.occurrences == [_utc(2026, 1, 1, 10)]


def test_ungrouped_event_with_single_timestamp_datetime():
    t = _utc(2026, 6, 15, 8, 30)
    event = _event(data={"timestamp": t})

    assert event.occurrences == [t]


def test_empty_timestamps_list_falls_back_to_creation():
    event = _event(data={"timestamps": []})
    assert event.occurrences == [event.timestamp]


def test_unparseable_timestamps_skipped():
    event = _event(data={"timestamps": ["not-a-date", "2026-01-01T10:00:00+00:00"]})

    assert event.occurrences == [_utc(2026, 1, 1, 10)]


def test_all_unparseable_timestamps_falls_back_to_creation():
    event = _event(data={"timestamps": ["garbage", "also-garbage"]})
    assert event.occurrences == [event.timestamp]


def test_unparseable_single_timestamp_falls_back_to_creation():
    event = _event(data={"timestamp": "not-a-date"})
    assert event.occurrences == [event.timestamp]


def test_timestamps_takes_precedence_over_timestamp():
    single = "2026-06-01T00:00:00+00:00"
    multi = ["2026-01-01T10:00:00+00:00", "2026-01-01T11:00:00+00:00"]
    event = _event(data={"timestamp": single, "timestamps": multi})

    assert len(event.occurrences) == 2
    assert event.occurrences[0] == _utc(2026, 1, 1, 10)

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
import types
from datetime import datetime, timezone
from pathlib import Path

from nodescraper.enums import ExecutionStatus
from nodescraper.enums.systeminteraction import SystemInteractionLevel
from nodescraper.plugins.inband.journal.analyzer_args import JournalAnalyzerArgs
from nodescraper.plugins.inband.journal.collector_args import JournalCollectorArgs
from nodescraper.plugins.inband.journal.journal_analyzer import JournalAnalyzer
from nodescraper.plugins.inband.journal.journal_collector import JournalCollector
from nodescraper.plugins.inband.journal.journaldata import JournalData, JournalJsonEntry


class DummyRes:
    def __init__(self, command="", stdout="", exit_code=0, stderr=""):
        self.command = command
        self.stdout = stdout
        self.exit_code = exit_code
        self.stderr = stderr


def get_collector(monkeypatch, run_map, system_info, conn_mock):
    c = JournalCollector(
        system_info=system_info,
        system_interaction_level=SystemInteractionLevel.INTERACTIVE,
        connection=conn_mock,
    )
    c.result = types.SimpleNamespace(artifacts=[], message=None, status=ExecutionStatus.UNSET)
    c._events = []

    def _log_event(**kw):
        c._events.append(kw)

    def _run_sut_cmd(cmd, *args, **kwargs):
        return run_map(cmd, *args, **kwargs)

    monkeypatch.setattr(c, "_log_event", _log_event, raising=True)
    monkeypatch.setattr(c, "_run_sut_cmd", _run_sut_cmd, raising=True)

    return c


def test_collect_data_integration(monkeypatch, system_info, conn_mock):
    def run_map(cmd, **kwargs):
        return DummyRes(command=cmd, stdout='{"MESSAGE":"hello"}\n', exit_code=0)

    c = get_collector(monkeypatch, run_map, system_info, conn_mock)

    result, data = c.collect_data()
    assert isinstance(data, JournalData)

    assert data.journal_log == '{"MESSAGE":"hello"}\n'


def test_collect_data_boot_list(monkeypatch, system_info, conn_mock):
    commands = []

    def run_map(cmd, **kwargs):
        commands.append(cmd)
        if "output=json" in cmd:
            return DummyRes(command=cmd, stdout='{"MESSAGE":"from-json"}\n', exit_code=0)
        return DummyRes(command=cmd, stdout=f"log for {cmd}\n", exit_code=0)

    c = get_collector(monkeypatch, run_map, system_info, conn_mock)
    result, data = c.collect_data(JournalCollectorArgs(boot=[-1, -2, -3]))

    assert result.status != ExecutionStatus.ERROR
    assert data is not None
    assert "===== boot -1 =====" in data.journal_log
    assert "===== boot -2 =====" in data.journal_log
    assert "===== boot -3 =====" in data.journal_log
    assert data.journal_logs["-1"].startswith("log for")
    assert set(data.journal_logs) == {"-1", "-2", "-3"}
    assert sum("-b '-1'" in cmd for cmd in commands) == 2
    assert sum("-b '-2'" in cmd for cmd in commands) == 2
    assert sum("-b '-3'" in cmd for cmd in commands) == 2
    assert len(data.journal_content_json) == 3


def test_collect_data_boot_integer_still_selects_one_boot(monkeypatch, system_info, conn_mock):
    commands = []

    def run_map(cmd, **kwargs):
        commands.append(cmd)
        return DummyRes(command=cmd, stdout='{"MESSAGE":"hello"}\n', exit_code=0)

    c = get_collector(monkeypatch, run_map, system_info, conn_mock)
    result, data = c.collect_data(JournalCollectorArgs(boot=-1))

    assert data is not None
    assert data.journal_log == '{"MESSAGE":"hello"}\n'
    assert all("-b '-1'" in cmd for cmd in commands)
    assert "===== boot" not in data.journal_log
    assert result.message == "Journal data collected"


def test_collect_data_keeps_boots_that_exist(monkeypatch, system_info, conn_mock):
    def run_map(cmd, **kwargs):
        if "-b '-3'" in cmd:
            return DummyRes(command=cmd, stdout="", exit_code=1, stderr="missing boot")
        return DummyRes(command=cmd, stdout='{"MESSAGE":"kept"}\n', exit_code=0)

    c = get_collector(monkeypatch, run_map, system_info, conn_mock)
    result, data = c.collect_data(JournalCollectorArgs(boot=[0, -3]))

    assert result.status == ExecutionStatus.WARNING
    assert data is not None
    assert "===== boot 0 =====" in data.journal_log
    assert "===== boot -3 =====" not in data.journal_log
    assert result.message == "Journal data collected for 1 of 2 boots"


def test_log_model_writes_one_file_per_boot(tmp_path: Path):
    """Each boot offset is written to journal_<digits>.log without the sign."""
    data = JournalData(
        journal_log="combined",
        journal_logs={"0": "current boot\n", "-1": "previous boot\n"},
    )

    data.log_model(str(tmp_path))

    assert (tmp_path / "journal_0.log").read_text(encoding="utf-8") == "current boot\n"
    assert (tmp_path / "journal_1.log").read_text(encoding="utf-8") == "previous boot\n"
    assert not (tmp_path / "journal_-1.log").exists()
    assert not (tmp_path / "journal.log").exists()
    saved = json.loads((tmp_path / "journaldata.json").read_text(encoding="utf-8"))
    assert saved["journal_logs"] == {"0": "current boot\n", "-1": "previous boot\n"}


def test_log_model_keeps_positive_and_negative_offsets_distinct(tmp_path: Path):
    """Positive and negative offsets with the same digits get different files."""
    data = JournalData(
        journal_log="combined",
        journal_logs={"1": "oldest boot\n", "-1": "previous boot\n"},
    )

    data.log_model(str(tmp_path))

    assert (tmp_path / "journal_plus_1.log").read_text(encoding="utf-8") == "oldest boot\n"
    assert (tmp_path / "journal_1.log").read_text(encoding="utf-8") == "previous boot\n"


def test_log_model_keeps_single_boot_in_journal_log(tmp_path: Path):
    """A single boot stays in journal.log."""
    data = JournalData(journal_log="only boot\n", journal_logs={"current": "only boot\n"})

    data.log_model(str(tmp_path))

    assert (tmp_path / "journal.log").read_text(encoding="utf-8") == "only boot\n"
    assert not (tmp_path / "journal_current.log").exists()


def test_journal_entry_timestamps_are_utc_aware():
    entry = JournalJsonEntry(
        **{
            "_SOURCE_REALTIME_TIMESTAMP": "0",
            "__REALTIME_TIMESTAMP": "2025-02-23T21:03:46.685975",
        }
    )

    assert entry.SOURCE_REALTIME_TIMESTAMP == datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert entry.REALTIME_TIMESTAMP == datetime(2025, 2, 23, 21, 3, 46, 685975, tzinfo=timezone.utc)


def test_journal_entry_decodes_non_utf8_message_byte_array():
    entry = JournalJsonEntry(MESSAGE=[104, 195, 169, 255])

    assert entry.MESSAGE == "hé�"


def test_journal_entry_joins_repeated_message_values():
    strings = JournalJsonEntry(MESSAGE=["first", "second"])
    mixed = JournalJsonEntry(MESSAGE=[[104, 105], "x"])
    with_null = JournalJsonEntry(MESSAGE=["first line", [104, 105], None])

    assert strings.MESSAGE == "first second"
    assert mixed.MESSAGE == "hi x"
    assert with_null.MESSAGE == "first line hi "


def test_journal_entry_converts_offset_and_datetime_inputs_to_utc():
    offset = JournalJsonEntry(**{"__REALTIME_TIMESTAMP": "2025-02-23T21:03:46+05:00"})
    assert offset.REALTIME_TIMESTAMP == datetime(2025, 2, 23, 16, 3, 46, tzinfo=timezone.utc)

    naive = JournalJsonEntry(**{"__REALTIME_TIMESTAMP": datetime(2025, 2, 23, 21, 3, 46)})
    assert naive.REALTIME_TIMESTAMP == datetime(2025, 2, 23, 21, 3, 46, tzinfo=timezone.utc)

    aware = datetime(2025, 2, 23, 16, 3, 46, tzinfo=timezone.utc)
    from_aware = JournalJsonEntry(**{"__REALTIME_TIMESTAMP": aware})
    assert from_aware.REALTIME_TIMESTAMP == aware


def test_journal_filter():
    """Test filtering journal entries based on timestamp range."""
    journal_data = [
        {
            "TRANSPORT": "kernel",
            "MACHINE_ID": "dummy-machine-id-123456789abcdef",
            "HOSTNAME": "test-hostname-001",
            "SYSLOG_IDENTIFIER": "kernel",
            "CURSOR": "dummy-cursor-s1234;i=1000;b=dummy-boot-abc123;m=100;t=1000;x=dummy-x1",
            "SYSLOG_FACILITY": 0,
            "SOURCE_REALTIME_TIMESTAMP": None,
            "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.685975",
            "PRIORITY": 1,
            "BOOT_ID": "dummy-boot-id-aabbccdd11223344",
            "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
            "MONOTONIC_TIMESTAMP": 11418011.0,
            "MESSAGE": "Test kernel message - alert level",
        },
        {
            "TRANSPORT": "kernel",
            "MACHINE_ID": "dummy-machine-id-123456789abcdef",
            "HOSTNAME": "test-hostname-001",
            "SYSLOG_IDENTIFIER": "kernel",
            "CURSOR": "dummy-cursor-s1234;i=1001;b=dummy-boot-abc123;m=101;t=1001;x=dummy-x2",
            "SYSLOG_FACILITY": 0,
            "SOURCE_REALTIME_TIMESTAMP": None,
            "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.686007",
            "PRIORITY": 5,
            "BOOT_ID": "dummy-boot-id-aabbccdd11223344",
            "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
            "MONOTONIC_TIMESTAMP": 11418043.0,
            "MESSAGE": "Test kernel message - notice level",
        },
        {
            "TRANSPORT": "kernel",
            "MACHINE_ID": "dummy-machine-id-123456789abcdef",
            "HOSTNAME": "test-hostname-001",
            "SYSLOG_IDENTIFIER": "kernel",
            "CURSOR": "dummy-cursor-s1234;i=1002;b=dummy-boot-abc123;m=102;t=1002;x=dummy-x3",
            "SYSLOG_FACILITY": 0,
            "SOURCE_REALTIME_TIMESTAMP": None,
            "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.686019",
            "PRIORITY": 2,
            "BOOT_ID": "dummy-boot-id-aabbccdd11223344",
            "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
            "MONOTONIC_TIMESTAMP": 11418056.0,
            "MESSAGE": "Test kernel message - critical level",
        },
        {
            "TRANSPORT": "kernel",
            "MACHINE_ID": "dummy-machine-id-123456789abcdef",
            "HOSTNAME": "test-hostname-001",
            "SYSLOG_IDENTIFIER": "kernel",
            "CURSOR": "dummy-cursor-s1234;i=1003;b=dummy-boot-abc123;m=103;t=1003;x=dummy-x4",
            "SYSLOG_FACILITY": 0,
            "SOURCE_REALTIME_TIMESTAMP": None,
            "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.686027",
            "PRIORITY": 7,
            "BOOT_ID": "dummy-boot-id-aabbccdd11223344",
            "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
            "MONOTONIC_TIMESTAMP": 11418064.0,
            "MESSAGE": "Test kernel message - debug level",
        },
    ]

    journal_content_json = [JournalJsonEntry(**entry) for entry in journal_data]

    start_range = datetime.fromisoformat("2025-02-23T21:03:46.686006").replace(tzinfo=timezone.utc)
    end_range = datetime.fromisoformat("2025-02-23T21:03:46.686020").replace(tzinfo=timezone.utc)

    filtered_journal = JournalAnalyzer.filter_journal(journal_content_json, start_range, end_range)
    assert filtered_journal == [JournalJsonEntry(**entry) for entry in journal_data[1:3]]

    filtered_journal = JournalAnalyzer.filter_journal(journal_content_json, start_range, None)
    assert filtered_journal == [JournalJsonEntry(**entry) for entry in journal_data[1:]]

    filtered_journal = JournalAnalyzer.filter_journal(journal_content_json, None, end_range)
    assert filtered_journal == [JournalJsonEntry(**entry) for entry in journal_data[:3]]

    naive_start = datetime.fromisoformat("2025-02-23T21:03:46.686006")
    naive_end = datetime.fromisoformat("2025-02-23T21:03:46.686020")
    filtered_journal = JournalAnalyzer.filter_journal(journal_content_json, naive_start, naive_end)
    assert filtered_journal == [JournalJsonEntry(**entry) for entry in journal_data[1:3]]


def test_check_priority(system_info):
    """Test checking priority of journal entries."""
    journal_data_dict = {
        "journal_log": "",
        "journal_content_json": [
            {
                "TRANSPORT": "kernel",
                "MACHINE_ID": "dummy-machine-id-123456789abcdef",
                "HOSTNAME": "test-hostname-002",
                "SYSLOG_IDENTIFIER": "kernel",
                "CURSOR": "dummy-cursor-s2000;i=2000;b=dummy-boot-def456;m=200;t=2000;x=dummy-y1",
                "SYSLOG_FACILITY": 0,
                "SOURCE_REALTIME_TIMESTAMP": None,
                "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.685975",
                "PRIORITY": 1,
                "BOOT_ID": "dummy-boot-id-11223344aabbccdd",
                "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
                "MONOTONIC_TIMESTAMP": 11418011.0,
                "MESSAGE": "Test system alert message",
            },
            {
                "TRANSPORT": "kernel",
                "MACHINE_ID": "dummy-machine-id-123456789abcdef",
                "HOSTNAME": "test-hostname-002",
                "SYSLOG_IDENTIFIER": "kernel",
                "CURSOR": "dummy-cursor-s2000;i=2001;b=dummy-boot-def456;m=201;t=2001;x=dummy-y2",
                "SYSLOG_FACILITY": 0,
                "SOURCE_REALTIME_TIMESTAMP": None,
                "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.686007",
                "PRIORITY": 5,
                "BOOT_ID": "dummy-boot-id-11223344aabbccdd",
                "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
                "MONOTONIC_TIMESTAMP": 11418043.0,
                "MESSAGE": "Test notice level message",
            },
            {
                "TRANSPORT": "kernel",
                "MACHINE_ID": "dummy-machine-id-123456789abcdef",
                "HOSTNAME": "test-hostname-002",
                "SYSLOG_IDENTIFIER": "kernel",
                "CURSOR": "dummy-cursor-s2000;i=2002;b=dummy-boot-def456;m=202;t=2002;x=dummy-y3",
                "SYSLOG_FACILITY": 0,
                "SOURCE_REALTIME_TIMESTAMP": None,
                "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.686019",
                "PRIORITY": 2,
                "BOOT_ID": "dummy-boot-id-11223344aabbccdd",
                "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
                "MONOTONIC_TIMESTAMP": 11418056.0,
                "MESSAGE": "Test critical level message",
            },
            {
                "TRANSPORT": "kernel",
                "MACHINE_ID": "dummy-machine-id-123456789abcdef",
                "HOSTNAME": "test-hostname-002",
                "SYSLOG_IDENTIFIER": "kernel",
                "CURSOR": "dummy-cursor-s2000;i=2003;b=dummy-boot-def456;m=203;t=2003;x=dummy-y4",
                "SYSLOG_FACILITY": 0,
                "SOURCE_REALTIME_TIMESTAMP": None,
                "REALTIME_TIMESTAMP": "2025-02-23T21:03:46.686027",
                "PRIORITY": 7,
                "BOOT_ID": "dummy-boot-id-11223344aabbccdd",
                "SOURCE_MONOTONIC_TIMESTAMP": 0.0,
                "MONOTONIC_TIMESTAMP": 11418064.0,
                "MESSAGE": "Test debug level message",
            },
        ],
    }

    journal_data = JournalData(**journal_data_dict)
    analyzer = JournalAnalyzer(system_info=system_info)
    args = JournalAnalyzerArgs(check_priority=5)
    res = analyzer.analyze_data(data=journal_data, args=args)

    assert res.status == ExecutionStatus.ERROR
    assert len(res.events) == 3


def test_grouped_missing_timestamp_uses_utc_epoch(system_info):
    journal_data = JournalData(
        journal_log="",
        journal_content_json=[
            JournalJsonEntry(MESSAGE="no time", PRIORITY=3, REALTIME_TIMESTAMP=None)
        ],
    )
    analyzer = JournalAnalyzer(system_info=system_info)
    res = analyzer.analyze_data(data=journal_data, args=JournalAnalyzerArgs(check_priority=5))

    assert res.status == ExecutionStatus.ERROR
    assert res.events[0].data["first_occurrence"] == datetime(1970, 1, 1, tzinfo=timezone.utc)
    assert res.events[0].data["last_occurrence"] == datetime(1970, 1, 1, tzinfo=timezone.utc)


def test_grouped_events_include_timestamps_list(system_info):
    ts1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
    ts2 = datetime(2026, 1, 1, 11, 0, 0, tzinfo=timezone.utc)
    ts3 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    journal_data = JournalData(
        journal_log="",
        journal_content_json=[
            JournalJsonEntry(MESSAGE="repeated error", PRIORITY=3, REALTIME_TIMESTAMP=ts1),
            JournalJsonEntry(MESSAGE="repeated error", PRIORITY=3, REALTIME_TIMESTAMP=ts2),
            JournalJsonEntry(MESSAGE="repeated error", PRIORITY=3, REALTIME_TIMESTAMP=ts3),
        ],
    )
    analyzer = JournalAnalyzer(system_info=system_info)
    res = analyzer.analyze_data(data=journal_data, args=JournalAnalyzerArgs(check_priority=5))

    assert len(res.events) == 1
    event = res.events[0]
    assert event.data["count"] == 3
    assert event.data["timestamps"] == [ts1.isoformat(), ts2.isoformat(), ts3.isoformat()]
    assert event.occurrences == [ts1, ts2, ts3]


def test_grouped_events_timestamps_missing_entries_omitted(system_info):
    ts1 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
    journal_data = JournalData(
        journal_log="",
        journal_content_json=[
            JournalJsonEntry(MESSAGE="repeated error", PRIORITY=3, REALTIME_TIMESTAMP=ts1),
            JournalJsonEntry(MESSAGE="repeated error", PRIORITY=3, REALTIME_TIMESTAMP=None),
        ],
    )
    analyzer = JournalAnalyzer(system_info=system_info)
    res = analyzer.analyze_data(data=journal_data, args=JournalAnalyzerArgs(check_priority=5))

    assert len(res.events) == 1
    event = res.events[0]
    assert event.data["count"] == 2
    assert len(event.data["timestamps"]) == 1
    assert event.data["timestamps"][0] == ts1.isoformat()


def test_oversized_group_truncates_oldest_timestamps(system_info):
    entries = [
        JournalJsonEntry(
            MESSAGE="repeated error",
            PRIORITY=3,
            REALTIME_TIMESTAMP=datetime(
                2026, 1, 1, i // 3600, (i // 60) % 60, i % 60, tzinfo=timezone.utc
            ),
        )
        for i in range(5000)
    ]
    journal_data = JournalData(journal_log="", journal_content_json=entries)
    analyzer = JournalAnalyzer(system_info=system_info)
    res = analyzer.analyze_data(data=journal_data, args=JournalAnalyzerArgs(check_priority=5))

    assert res.status == ExecutionStatus.ERROR
    assert len(res.events) == 1
    event = res.events[0]
    assert event.data["count"] == 5000
    assert event.data["timestamps_omitted"] == 2500
    assert len(event.data["timestamps"]) == 2500
    all_input_ts = sorted(e.REALTIME_TIMESTAMP.isoformat() for e in entries if e.REALTIME_TIMESTAMP)
    newest_half = all_input_ts[len(all_input_ts) // 2 :]
    assert event.data["timestamps"] == newest_half


def test_very_large_group_requires_multiple_reductions(system_info):
    entries = [
        JournalJsonEntry(
            MESSAGE="repeated error",
            PRIORITY=3,
            REALTIME_TIMESTAMP=datetime(
                2026, 1, 1, i // 3600, (i // 60) % 60, i % 60, tzinfo=timezone.utc
            ),
        )
        for i in range(10000)
    ]
    journal_data = JournalData(journal_log="", journal_content_json=entries)
    analyzer = JournalAnalyzer(system_info=system_info)
    res = analyzer.analyze_data(data=journal_data, args=JournalAnalyzerArgs(check_priority=5))

    assert res.status == ExecutionStatus.ERROR
    assert len(res.events) == 1
    event = res.events[0]
    assert event.data["count"] == 10000
    assert len(event.data["timestamps"]) < 10000
    assert event.data["timestamps_omitted"] == 10000 - len(event.data["timestamps"])
    assert event.data["timestamps_omitted"] > 5000

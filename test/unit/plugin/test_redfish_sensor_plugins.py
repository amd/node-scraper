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
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from nodescraper.connection.redfish import (
    AmcRedfishSshProxyConnectionManager,
    RedfishConnectionManager,
    RedfishGetResult,
)
from nodescraper.enums import EventPriority, ExecutionStatus
from nodescraper.plugins.ooband.redfish_sensors import (
    AmcRedfishSensorPlugin,
    BmcRedfishSensorPlugin,
    RedfishHealth,
    RedfishSensorAnalyzer,
    RedfishState,
    SensorAnalyzerArgs,
    SensorCollectorArgs,
    SensorDataModel,
    SensorRecord,
    SensorThreshold,
)
from nodescraper.plugins.ooband.redfish_sensors.bmc_sensor_collector import (
    BmcRedfishSensorCollector,
)
from nodescraper.plugins.ooband.redfish_sensors.sensor_parser import (
    SensorParseError,
    parse_sensor,
)

EXPAND = "?$expand=.($levels=1)"
CHASSIS = "/redfish/v1/Chassis"
BOARD = "/redfish/v1/Chassis/Board/Sensors"
GPU = "/redfish/v1/Chassis/GPU_0/Sensors"
MISSING = object()


def _ok(path, data):
    return RedfishGetResult(path=path, success=True, data=data, status_code=200)


def _fail(path, status_code=500):
    return RedfishGetResult(
        path=path, success=False, error=f"GET failed: {status_code}", status_code=status_code
    )


def _sensor(uri, **fields):
    name = uri.rsplit("/", 1)[-1]
    body = {
        "@odata.id": uri,
        "@odata.type": "#Sensor.v1_14_0.Sensor",
        "Id": name,
        "Name": name,
        "Reading": 42.0,
        "ReadingType": "Temperature",
        "ReadingUnits": "Cel",
        "Status": {"State": "Enabled", "Health": "OK"},
    }
    for key, value in fields.items():
        if value is MISSING:
            body.pop(key, None)
        else:
            body[key] = value
    return body


def _chassis(name, sensors=True):
    body = {"@odata.id": f"{CHASSIS}/{name}", "Id": name}
    if sensors:
        body["Sensors"] = {"@odata.id": f"{CHASSIS}/{name}/Sensors"}
    return body


@pytest.fixture
def conn(redfish_conn_mock: MagicMock) -> MagicMock:
    redfish_conn_mock.api_root = "redfish/v1"
    return redfish_conn_mock


def _serve(conn, responses):
    conn.run_get_paged.side_effect = lambda path, max_pages: responses.get(path, _fail(path, 404))


def _collect(system_info, conn, **args):
    collector = BmcRedfishSensorCollector(system_info=system_info, connection=conn)
    return collector.collect_data(SensorCollectorArgs(**args))


def _events(result, priority=None):
    return [
        event.description
        for event in result.events
        if priority is None or event.priority == priority
    ]


def _one_board_collection(*members):
    return {
        CHASSIS + EXPAND: _ok(CHASSIS, {"Members": [_chassis("Board")]}),
        BOARD + EXPAND: _ok(BOARD, {"Members": list(members)}),
    }


def test_plugins_use_expected_connections():
    assert BmcRedfishSensorPlugin.CONNECTION_TYPE is RedfishConnectionManager
    assert AmcRedfishSensorPlugin.CONNECTION_TYPE is AmcRedfishSshProxyConnectionManager


def test_discovers_every_chassis_sensor_collection(system_info, conn):
    _serve(
        conn,
        {
            CHASSIS
            + EXPAND: _ok(
                CHASSIS,
                {"Members": [_chassis("Board"), _chassis("GPU_0"), _chassis("Fan", sensors=False)]},
            ),
            BOARD + EXPAND: _ok(BOARD, {"Members": [_sensor(BOARD + "/temp_inlet")]}),
            GPU + EXPAND: _ok(GPU, {"Members": [_sensor(GPU + "/power", ReadingType="Power")]}),
        },
    )

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.OK
    assert result.message == "Collected 2 bmc sensor(s) from 2 collection(s)"
    assert [sensor.uri for sensor in data.sensors] == [BOARD + "/temp_inlet", GPU + "/power"]
    assert data.sensors[1].reading_type == "Power"
    assert set(data.raw_responses) == {CHASSIS, BOARD, GPU}
    conn.copy.assert_not_called()


def test_collects_only_configured_sensor_uris(system_info, conn):
    first = BOARD + "/temp_inlet"
    second = GPU + "/power"
    member_conn = MagicMock()
    member_conn.run_get.side_effect = lambda path: _ok(path, _sensor(path))
    conn.copy.return_value = member_conn

    result, data = _collect(system_info, conn, uris=[second + "/", first, first])

    assert result.status == ExecutionStatus.OK
    assert result.message == "Collected 2 bmc sensor(s) from 2 configured URI(s)"
    assert [sensor.uri for sensor in data.sensors] == [first, second]
    assert set(data.raw_responses) == {first, second}
    assert [call.args[0] for call in member_conn.run_get.call_args_list] == [first, second]
    conn.run_get_paged.assert_not_called()
    member_conn.close.assert_called_once()


def test_reads_chassis_and_members_one_at_a_time_without_expand(system_info, conn):
    _serve(
        conn,
        {
            CHASSIS: _ok(CHASSIS, {"Members": [{"@odata.id": CHASSIS + "/Board"}]}),
            BOARD: _ok(BOARD, {"Members": [{"@odata.id": BOARD + "/temp_inlet"}]}),
        },
    )
    conn.run_get.return_value = _ok(CHASSIS + "/Board", _chassis("Board"))
    member_conn = MagicMock()
    member_conn.run_get.return_value = _ok(BOARD + "/temp_inlet", _sensor(BOARD + "/temp_inlet"))
    conn.copy.return_value = member_conn

    result, data = _collect(system_info, conn, use_expand=False, member_timeout_seconds=2)

    assert result.status == ExecutionStatus.OK
    assert [sensor.sensor_id for sensor in data.sensors] == ["temp_inlet"]
    assert set(data.raw_responses) == {
        CHASSIS,
        CHASSIS + "/Board",
        BOARD,
        BOARD + "/temp_inlet",
    }
    assert [call.args[0] for call in conn.run_get_paged.call_args_list] == [CHASSIS, BOARD]
    assert member_conn.timeout == 2
    member_conn.close.assert_called_once()


def test_chassis_collection_failure_is_an_error(system_info, conn):
    _serve(conn, {})

    result, data = _collect(system_info, conn, use_expand=False)

    assert result.status == ExecutionStatus.ERROR
    assert data.sensors == []
    assert _events(result, EventPriority.ERROR) == [
        "Could not read the chassis collection /redfish/v1/Chassis: GET failed: 404"
    ]


def test_unreadable_chassis_is_an_error_and_others_are_still_collected(system_info, conn):
    _serve(
        conn,
        {
            CHASSIS: _ok(
                CHASSIS,
                {
                    "Members": [
                        {"@odata.id": CHASSIS + "/Broken"},
                        {"@odata.id": CHASSIS + "/Board"},
                    ]
                },
            ),
            BOARD: _ok(BOARD, {"Members": [_sensor(BOARD + "/temp_inlet")]}),
        },
    )
    conn.run_get.side_effect = lambda path: (
        _ok(path, _chassis("Board")) if path.endswith("/Board") else _fail(path, 503)
    )

    result, data = _collect(system_info, conn, use_expand=False)

    assert result.status == ExecutionStatus.ERROR
    assert [sensor.sensor_id for sensor in data.sensors] == ["temp_inlet"]
    assert _events(result, EventPriority.ERROR) == [
        "Could not read chassis /redfish/v1/Chassis/Broken: GET failed: 503"
    ]


def test_unreadable_sensor_collection_is_an_error(system_info, conn):
    _serve(conn, {CHASSIS + EXPAND: _ok(CHASSIS, {"Members": [_chassis("Board")]})})

    result, _data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.ERROR
    assert _events(result, EventPriority.WARNING) == [
        f"Expanded read of {BOARD} failed (GET failed: 404); reading its members one at a time"
    ]
    assert _events(result, EventPriority.ERROR) == [
        f"Could not read sensor collection {BOARD}: GET failed: 404"
    ]


def test_falls_back_to_plain_read_when_expand_fails(system_info, conn):
    _serve(
        conn,
        {
            CHASSIS + EXPAND: _ok(CHASSIS, {"Members": [_chassis("Board")]}),
            BOARD: _ok(BOARD, {"Members": [_sensor(BOARD + "/temp_inlet")]}),
        },
    )

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.WARNING
    assert [sensor.sensor_id for sensor in data.sensors] == ["temp_inlet"]
    assert _events(result, EventPriority.ERROR) == []


def test_expand_failure_disables_expand_for_remaining_collections(system_info, conn):
    _serve(
        conn,
        {
            CHASSIS
            + EXPAND: _ok(
                CHASSIS,
                {"Members": [_chassis("Board"), _chassis("GPU_0")]},
            ),
            BOARD: _ok(BOARD, {"Members": [_sensor(BOARD + "/a")]}),
            GPU: _ok(GPU, {"Members": [_sensor(GPU + "/a")]}),
        },
    )

    result, data = _collect(system_info, conn)

    assert [sensor.uri for sensor in data.sensors] == [BOARD + "/a", GPU + "/a"]
    assert set(data.raw_responses) == {CHASSIS, BOARD, GPU}
    assert [call.args[0] for call in conn.run_get_paged.call_args_list] == [
        CHASSIS + EXPAND,
        BOARD + EXPAND,
        BOARD,
        GPU,
    ]
    assert _events(result, EventPriority.WARNING) == [
        f"Expanded read of {BOARD} failed (GET failed: 404); reading its members one at a time"
    ]


def test_server_error_is_bounded_in_event_description(system_info, conn):
    error = "x" * 3000
    expanded_failure = _fail(BOARD + EXPAND)
    expanded_failure.error = error
    _serve(
        conn,
        {
            CHASSIS + EXPAND: _ok(CHASSIS, {"Members": [_chassis("Board")]}),
            BOARD + EXPAND: expanded_failure,
            BOARD: _ok(BOARD, {"Members": []}),
        },
    )

    result, _data = _collect(system_info, conn)

    warning = _events(result, EventPriority.WARNING)[0]
    assert len(warning.encode("utf-8")) <= 1024
    assert warning.endswith("...(truncated)")


def test_truncated_collection_is_a_warning_and_read_sensors_are_kept(system_info, conn):
    responses = _one_board_collection()
    responses[BOARD + EXPAND] = RedfishGetResult(
        path=BOARD,
        success=True,
        data={"Members": [_sensor(BOARD + "/a")]},
        status_code=200,
        pages_complete=False,
        pages_fetched=3,
    )
    _serve(conn, responses)

    result, data = _collect(system_info, conn, max_pages=3)

    assert result.status == ExecutionStatus.WARNING
    assert [sensor.sensor_id for sensor in data.sensors] == ["a"]
    assert _events(result, EventPriority.WARNING) == [
        f"Only part of {BOARD} was read: paging stopped after 3 page(s), "
        "so some members may be missing"
    ]


def test_sensors_collection_linked_by_two_chassis_is_read_once(system_info, conn):
    aggregate = {
        "@odata.id": CHASSIS + "/Aggregate",
        "Id": "Aggregate",
        "Sensors": {"@odata.id": BOARD},
    }
    _serve(
        conn,
        {
            CHASSIS + EXPAND: _ok(CHASSIS, {"Members": [_chassis("Board"), aggregate]}),
            BOARD + EXPAND: _ok(BOARD, {"Members": [_sensor(BOARD + "/a")]}),
        },
    )

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.OK
    assert [call.args[0] for call in conn.run_get_paged.call_args_list] == [
        CHASSIS + EXPAND,
        BOARD + EXPAND,
    ]
    analysis = RedfishSensorAnalyzer(system_info=system_info, logger=None).analyze_data(data)
    assert analysis.status == ExecutionStatus.OK


def test_unreadable_sensor_is_an_error(system_info, conn):
    _serve(conn, _one_board_collection({"@odata.id": BOARD + "/temp_inlet"}))
    member_conn = MagicMock()
    member_conn.run_get.return_value = _fail(BOARD + "/temp_inlet", 404)
    conn.copy.return_value = member_conn

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.ERROR
    assert data.sensors == []
    assert _events(result, EventPriority.ERROR) == [
        f"Could not read sensor {BOARD}/temp_inlet: GET failed: 404"
    ]
    member_conn.close.assert_called_once()


def test_member_without_odata_id_is_an_error(system_info, conn):
    _serve(conn, _one_board_collection({"Id": "temp_inlet"}, "not-an-object"))

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.ERROR
    assert data.sensors == []
    assert (
        _events(result, EventPriority.ERROR)
        == [f"Sensor collection {BOARD} has a member without @odata.id"] * 2
    )


def test_sensor_link_outside_the_service_is_skipped(system_info, conn):
    _serve(conn, _one_board_collection({"@odata.id": "https://evil.example/redfish/v1/x"}))

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.WARNING
    assert data.sensors == []
    assert _events(result, EventPriority.WARNING) == [
        "Skipped sensor link https://evil.example/redfish/v1/x outside this Redfish service"
    ]
    conn.copy.assert_not_called()


def test_chassis_link_outside_the_service_is_skipped(system_info, conn):
    _serve(
        conn,
        {CHASSIS + EXPAND: _ok(CHASSIS, {"Members": [{"@odata.id": "https://evil.example/c"}]})},
    )

    result, data = _collect(system_info, conn)

    assert data.sensors == []
    assert _events(result, EventPriority.WARNING) == [
        "Skipped chassis link https://evil.example/c outside this Redfish service",
        "No chassis exposes a Sensors collection",
    ]
    conn.run_get.assert_not_called()


def test_no_chassis_sensor_collection_is_a_warning(system_info, conn):
    _serve(
        conn,
        {CHASSIS + EXPAND: _ok(CHASSIS, {"Members": [_chassis("Fan", sensors=False)]})},
    )

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.WARNING
    assert data.sensors == []
    assert _events(result, EventPriority.WARNING) == ["No chassis exposes a Sensors collection"]
    assert result.events[0].data["chassis_uri"] == CHASSIS


def test_collector_accepts_json_string_args(system_info, conn):
    _serve(
        conn,
        {
            CHASSIS: _ok(CHASSIS, {"Members": [_chassis("Board")]}),
            BOARD: _ok(BOARD, {"Members": [_sensor(BOARD + "/a")]}),
        },
    )
    collector = BmcRedfishSensorCollector(system_info=system_info, connection=conn)

    result, data = collector.collect_data('{"use_expand": false}')  # type: ignore[arg-type]

    assert result.status == ExecutionStatus.OK
    assert [call.args[0] for call in conn.run_get_paged.call_args_list] == [CHASSIS, BOARD]


@pytest.mark.parametrize(
    "fields, problem",
    [
        ({"Id": MISSING}, "missing required Id"),
        ({"Name": MISSING}, "missing required Name"),
        ({"Status": ["Enabled"]}, "Status is not an object"),
        ({"Status": {"State": "Sleeping"}}, "Status.State:"),
        ({"Status": {"Health": "Fine"}}, "Status.Health:"),
        ({"Reading": "hot"}, "Reading:"),
        ({"Thresholds": ["UpperCritical"]}, "Thresholds is not an object"),
        ({"Thresholds": {"UpperCritical": 80}}, "Thresholds.UpperCritical is not an object"),
        ({"Thresholds": {"UpperCritical": {"Reading": "hot"}}}, "thresholds.UpperCritical:"),
    ],
)
def test_sensor_that_breaks_the_schema_is_an_error(system_info, conn, fields, problem):
    uri = BOARD + "/temp_inlet"
    _serve(conn, _one_board_collection(_sensor(uri, **fields)))

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.ERROR
    assert data.sensors == []
    errors = _events(result, EventPriority.ERROR)
    assert len(errors) == 1
    assert errors[0].startswith(f"Sensor {uri} does not match the Redfish Sensor schema: ")
    assert problem in errors[0]


def test_reading_type_is_kept_as_reported(system_info, conn):
    _serve(
        conn,
        _one_board_collection(
            _sensor(BOARD + "/coolant", ReadingType="PressurekPa"),
            _sensor(BOARD + "/status_code", ReadingType=MISSING),
        ),
    )

    result, data = _collect(system_info, conn)

    assert result.status == ExecutionStatus.OK
    assert [sensor.reading_type for sensor in data.sensors] == ["PressurekPa", None]


def test_parse_sensor_reads_spec_fields():
    record = parse_sensor(
        _sensor(
            BOARD + "/fan_1",
            ReadingType="Rotational",
            ReadingUnits="{rev}/min",
            Enabled=True,
            **{"@odata.id": BOARD + "/fan_1/"},
        )
    )

    assert record.uri == BOARD + "/fan_1"
    assert record.reading_type == "Rotational"
    assert record.reading_units == "{rev}/min"
    assert record.enabled is True
    assert record.state is RedfishState.ENABLED
    assert record.health is RedfishHealth.OK


def test_sensor_record_validates_redfish_aliases_directly():
    record = SensorRecord.model_validate(
        _sensor(
            BOARD + "/fan_1",
            Enabled=True,
            **{"@odata.id": BOARD + "/fan_1/"},
        )
    )

    assert record.sensor_id == "fan_1"
    assert record.uri == BOARD + "/fan_1"
    assert record.state is RedfishState.ENABLED


def test_sensor_record_can_reload_its_serialized_field_names():
    record = _record(
        BOARD + "/fan_1",
        thresholds={SensorThreshold.UPPER_CRITICAL: 80.0},
    )

    reloaded = SensorRecord.model_validate(record.model_dump())

    assert reloaded == record


def test_parse_sensor_keeps_only_active_thresholds():
    record = parse_sensor(
        _sensor(
            BOARD + "/temp",
            Thresholds={
                "LowerCritical": {"Reading": 5},
                "UpperCaution": {"Reading": 70, "Activation": "Increasing"},
                "UpperCritical": {"Reading": 80, "Activation": "Disabled"},
                "UpperFatal": {"Reading": None},
                "OemLimit": {"Reading": 1},
            },
        )
    )

    assert record.thresholds == {
        SensorThreshold.LOWER_CRITICAL: 5.0,
        SensorThreshold.UPPER_CAUTION: 70.0,
    }


def test_parse_sensor_requires_odata_id():
    with pytest.raises(SensorParseError, match="missing required @odata.id"):
        parse_sensor(_sensor(BOARD + "/temp", **{"@odata.id": MISSING}))


def _record(uri, **fields):
    values = {
        "reading": 42.0,
        "state": RedfishState.ENABLED,
        "health": RedfishHealth.OK,
        **fields,
    }
    name = uri.rsplit("/", 1)[-1]
    return SensorRecord(sensor_id=name, name=name, uri=uri, **values)


def _analyze(system_info, sensors, **args):
    data = SensorDataModel(platform="helios_r", source="bmc", sensors=sensors)
    return RedfishSensorAnalyzer(system_info=system_info, logger=None).analyze_data(
        data, SensorAnalyzerArgs(**args)
    )


def test_analyzer_passes_healthy_sensors(system_info):
    result = _analyze(system_info, [_record(BOARD + "/a"), _record(GPU + "/a")])

    assert result.status == ExecutionStatus.OK
    assert result.message == "Checked 2 sensor(s)"


def test_analyzer_fails_when_nothing_was_collected(system_info):
    result = _analyze(system_info, [])

    assert result.status == ExecutionStatus.ERROR
    assert _events(result) == ["No sensors were collected, so no sensor could be checked"]


@pytest.mark.parametrize(
    "fields, status, description",
    [
        (
            {"health": RedfishHealth.WARNING},
            ExecutionStatus.WARNING,
            f"Sensor {BOARD}/a reports Warning health",
        ),
        (
            {"health": RedfishHealth.CRITICAL},
            ExecutionStatus.ERROR,
            f"Sensor {BOARD}/a reports Critical health",
        ),
        (
            {"state": RedfishState.UNAVAILABLE_OFFLINE, "reading": None},
            ExecutionStatus.WARNING,
            f"Sensor {BOARD}/a state is UnavailableOffline, expected Enabled",
        ),
        (
            {"state": RedfishState.ABSENT, "reading": None},
            ExecutionStatus.ERROR,
            f"Sensor {BOARD}/a state is Absent, expected Enabled",
        ),
        (
            {"reading": None},
            ExecutionStatus.ERROR,
            f"Sensor {BOARD}/a is enabled but returned no Reading",
        ),
    ],
)
def test_analyzer_reports_one_event_per_problem(system_info, fields, status, description):
    result = _analyze(system_info, [_record(BOARD + "/a", **fields)])

    assert result.status == status
    assert _events(result) == [description]


LIMITS = {
    SensorThreshold.LOWER_CAUTION: 10.0,
    SensorThreshold.LOWER_CRITICAL: 5.0,
    SensorThreshold.LOWER_FATAL: 0.0,
    SensorThreshold.UPPER_CAUTION: 80.0,
    SensorThreshold.UPPER_CRITICAL: 90.0,
    SensorThreshold.UPPER_FATAL: 95.0,
}


@pytest.mark.parametrize(
    "reading, status, description",
    [
        (50.0, ExecutionStatus.OK, None),
        (8.0, ExecutionStatus.WARNING, "is at or below its LowerCaution threshold of 10 Cel"),
        (5.0, ExecutionStatus.ERROR, "is at or below its LowerCritical threshold of 5 Cel"),
        (-1.0, ExecutionStatus.ERROR, "is at or below its LowerFatal threshold of 0 Cel"),
        (85.0, ExecutionStatus.WARNING, "is at or above its UpperCaution threshold of 80 Cel"),
        (91.5, ExecutionStatus.ERROR, "is at or above its UpperCritical threshold of 90 Cel"),
        (99.0, ExecutionStatus.ERROR, "is at or above its UpperFatal threshold of 95 Cel"),
    ],
)
def test_analyzer_reports_the_worst_threshold_reached(system_info, reading, status, description):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a", reading=reading, reading_units="Cel", thresholds=LIMITS)],
    )

    assert result.status == status
    expected = (
        [] if description is None else [f"Sensor {BOARD}/a reading {reading:g} Cel {description}"]
    )
    assert _events(result) == expected


def test_analyzer_checks_user_thresholds(system_info):
    result = _analyze(
        system_info,
        [
            _record(
                BOARD + "/a", reading=60.0, thresholds={SensorThreshold.UPPER_CRITICAL_USER: 55.0}
            )
        ],
    )

    assert result.status == ExecutionStatus.ERROR
    assert _events(result) == [
        f"Sensor {BOARD}/a reading 60 is at or above its UpperCriticalUser threshold of 55"
    ]


def test_analyzer_skips_thresholds_for_offline_sensor(system_info):
    result = _analyze(
        system_info,
        [
            _record(
                BOARD + "/a",
                reading=0.0,
                state=RedfishState.UNAVAILABLE_OFFLINE,
                thresholds={SensorThreshold.LOWER_CRITICAL: 5.0},
            )
        ],
    )

    assert _events(result) == [f"Sensor {BOARD}/a state is UnavailableOffline, expected Enabled"]


def test_analyzer_accepts_disabled_sensor_without_reading(system_info):
    result = _analyze(system_info, [_record(BOARD + "/a", enabled=False, state=None, reading=None)])

    assert result.status == ExecutionStatus.OK


def test_analyzer_reports_duplicate_sensor(system_info):
    result = _analyze(system_info, [_record(BOARD + "/a"), _record(BOARD + "/a")])

    assert result.status == ExecutionStatus.ERROR
    assert _events(result) == [f"Sensor {BOARD}/a was returned 2 times"]


def test_analyzer_checks_only_expected_sensors(system_info):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a"), _record(BOARD + "/other", health=RedfishHealth.CRITICAL)],
        expected_sensors=[BOARD + "/a", BOARD + "/b"],
    )

    assert result.status == ExecutionStatus.ERROR
    assert result.message.startswith("Checked 1 of 2 expected sensor(s)")
    assert _events(result) == [f"Expected sensor {BOARD}/b was not found in any sensor collection"]


def test_analyzer_accepts_dict_args(system_info):
    data = SensorDataModel(platform="helios_r", source="bmc", sensors=[_record(BOARD + "/a")])

    result = RedfishSensorAnalyzer(system_info=system_info, logger=None).analyze_data(
        data, {"expected_sensors": [BOARD + "/a"]}  # type: ignore[arg-type]
    )

    assert result.status == ExecutionStatus.OK


def test_expected_sensors_are_normalized():
    args = SensorAnalyzerArgs(expected_sensors=[GPU + "/a/", BOARD + "/a", BOARD + "/a"])

    assert args.expected_sensors == [BOARD + "/a", GPU + "/a"]


@pytest.mark.parametrize(
    "entry",
    [
        BOARD,
        CHASSIS + "/Board",
        "https://bmc.example" + BOARD + "/a",
        "",
    ],
)
def test_expected_sensors_reject_non_sensor_uris(entry):
    with pytest.raises(ValidationError, match="is not a sensor URI"):
        SensorAnalyzerArgs(expected_sensors=[entry])


def test_collector_uris_are_normalized_and_validated():
    args = SensorCollectorArgs(uris=[GPU + "/a/", BOARD + "/a", BOARD + "/a"])

    assert args.uris == [BOARD + "/a", GPU + "/a"]
    with pytest.raises(ValidationError, match="is not a sensor URI"):
        SensorCollectorArgs(uris=[BOARD])


@pytest.mark.parametrize(
    "reading, limits, status, description",
    [
        (30.0, {"min": 10, "max": 45}, ExecutionStatus.OK, None),
        (0.0, {"min": 0, "max": 0}, ExecutionStatus.OK, None),
        (10.0, {"min": 10, "max": 45}, ExecutionStatus.OK, None),
        (45.0, {"min": 10, "max": 45}, ExecutionStatus.OK, None),
        (9.5, {"min": 10, "max": 45}, ExecutionStatus.ERROR, "is below its user minimum of 10 Cel"),
        (
            46.0,
            {"min": 10, "max": 45},
            ExecutionStatus.ERROR,
            "is above its user maximum of 45 Cel",
        ),
        (99.0, {"min": 10}, ExecutionStatus.OK, None),
        (-5.0, {"max": 45}, ExecutionStatus.OK, None),
    ],
)
def test_analyzer_checks_user_thresholds_by_uri(system_info, reading, limits, status, description):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a", reading=reading, reading_units="Cel")],
        user_thresholds={BOARD + "/a": limits},
    )

    assert result.status == status
    expected = (
        [] if description is None else [f"Sensor {BOARD}/a reading {reading:g} Cel {description}"]
    )
    assert _events(result) == expected


def test_user_threshold_applies_outside_the_expected_list(system_info):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a"), _record(GPU + "/power", reading=900.0)],
        expected_sensors=[BOARD + "/a"],
        user_thresholds={GPU + "/power": {"max": 800}},
    )

    assert _events(result) == [f"Sensor {GPU}/power reading 900 is above its user maximum of 800"]


def test_user_threshold_for_missing_sensor_is_an_error(system_info):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a")],
        user_thresholds={BOARD + "/typo": {"max": 45}},
    )

    assert result.status == ExecutionStatus.ERROR
    assert _events(result) == [
        f"Sensor {BOARD}/typo has a user threshold but was not found in any sensor collection"
    ]


def test_user_threshold_for_missing_expected_sensor_is_reported_once(system_info):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a")],
        expected_sensors=[BOARD + "/a", BOARD + "/b"],
        user_thresholds={BOARD + "/b": {"max": 45}},
    )

    assert _events(result) == [f"Expected sensor {BOARD}/b was not found in any sensor collection"]


def test_user_threshold_without_reading_is_an_error(system_info):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a", reading=None)],
        user_thresholds={BOARD + "/a": {"min": 10}},
    )

    assert _events(result) == [f"Sensor {BOARD}/a has a user threshold but returned no Reading"]


def test_user_threshold_without_required_reading_is_an_error(system_info):
    result = _analyze(
        system_info,
        [_record(BOARD + "/a", enabled=False, state=None, reading=None)],
        user_thresholds={BOARD + "/a": {"min": 0, "max": 0}},
    )

    assert _events(result) == [f"Sensor {BOARD}/a has a user threshold but returned no Reading"]


@pytest.mark.parametrize(
    "user_thresholds, message",
    [
        ({BOARD + "/a": {}}, "set min, max, or both"),
        ({BOARD + "/a": {"min": 50, "max": 10}}, "min 50 is greater than max 10"),
        ({BOARD + "/a": {"min": "cold"}}, "valid number"),
        ({BOARD: {"max": 45}}, "is not a sensor URI"),
    ],
)
def test_user_thresholds_are_validated(user_thresholds, message):
    with pytest.raises(ValidationError, match=message):
        SensorAnalyzerArgs(user_thresholds=user_thresholds)


def test_user_threshold_uris_are_normalized():
    args = SensorAnalyzerArgs(user_thresholds={BOARD + "/a/": {"max": 45}})

    assert list(args.user_thresholds) == [BOARD + "/a"]


def test_build_from_model_expects_every_collected_sensor():
    data = SensorDataModel(
        platform="helios_r", source="bmc", sensors=[_record(GPU + "/a"), _record(BOARD + "/a")]
    )

    assert SensorAnalyzerArgs.build_from_model(data).expected_sensors == [BOARD + "/a", GPU + "/a"]

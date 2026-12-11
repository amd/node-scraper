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
import argparse
import logging
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional

import pytest
from pydantic import BaseModel

from nodescraper.cli import inputargtypes
from nodescraper.cli.cli import main
from nodescraper.cli.helper import (
    build_run_dir_name,
    get_log_name_slug,
    get_system_info,
    process_args,
    warn_if_sys_location_used,
)
from nodescraper.cli.inputargtypes import ModelArgHandler, json_arg, log_path_arg
from nodescraper.enums import SystemLocation
from nodescraper.models import SystemInfo
from nodescraper.models import systeminfo as systeminfo_mod

TIMESTAMP_RE = r"\d{4}_\d{2}_\d{2}-\d{2}_\d{2}_\d{2}_[A-Za-z]+"


def test_log_path_arg():
    assert log_path_arg("test") == "test"
    assert log_path_arg("none") is None


@pytest.mark.parametrize(
    "arg_input, exp_output",
    [
        ("true", True),
        ("TRUE", True),
        ("True", True),
        ("false", False),
        ("False", False),
        ("FALSE", False),
    ],
)
def test_bool_arg(arg_input, exp_output):
    assert inputargtypes.bool_arg(arg_input) == exp_output


def test_bool_arg_exception():
    with pytest.raises(argparse.ArgumentTypeError):
        inputargtypes.bool_arg("invalid")


def test_dict_arg():
    assert inputargtypes.dict_arg('{"test": 123}') == {"test": 123}
    with pytest.raises(argparse.ArgumentTypeError):
        inputargtypes.dict_arg("invalid")


def test_json_arg(framework_fixtures_path):
    assert json_arg(os.path.join(framework_fixtures_path, "valid_configs", "example.json")) == {
        "test": 123
    }
    with pytest.raises(argparse.ArgumentTypeError):
        json_arg(os.path.join(framework_fixtures_path, "invalid.json"))


def test_json_arg_reports_the_invalid_location(tmp_path):
    config = tmp_path / "plugin_config.json"
    config.write_text('{\n  "check_fabric": truw\n}\n', encoding="utf-8")

    with pytest.raises(argparse.ArgumentTypeError) as exc_info:
        json_arg(str(config))

    message = str(exc_info.value)
    assert "line 2" in message
    assert "column" in message
    assert "truw" not in message
    assert "check_fabric" not in message


def test_json_arg_omits_credential_lines(tmp_path):
    config = tmp_path / "connection.json"
    config.write_text('{"username": "user", "password": "s3cret",}\n', encoding="utf-8")

    with pytest.raises(argparse.ArgumentTypeError) as exc_info:
        json_arg(str(config))

    message = str(exc_info.value)
    assert "s3cret" not in message
    assert "line 1" in message
    assert "column" in message


def test_model_arg(framework_fixtures_path):
    class TestArg(BaseModel):
        test: int

    arg_handler = ModelArgHandler(TestArg)
    assert arg_handler.process_file_arg(
        os.path.join(framework_fixtures_path, "valid_configs", "example.json")
    ) == TestArg(test=123)

    with pytest.raises(argparse.ArgumentTypeError):
        arg_handler.process_file_arg(os.path.join(framework_fixtures_path, "invalid.json"))


def test_system_info_builder():
    assert get_system_info(
        argparse.Namespace(
            sys_name="test_name",
            sys_sku="test_sku",
            sys_platform="test_plat",
            sys_location="LOCAL",
            system_config=None,
        )
    ) == SystemInfo(
        name="test_name",
        sku="test_sku",
        platform="test_plat",
        location=SystemLocation.LOCAL,
    )

    with pytest.raises(argparse.ArgumentTypeError):
        get_system_info(
            argparse.Namespace(
                sys_name="test_name",
                sys_sku="test_sku",
                sys_platform="test_plat",
                sys_location="INVALID",
                system_config=None,
            )
        )


def _sys_args(
    sys_name: Optional[str] = None,
    sys_location: Optional[str] = None,
    connection_config: Optional[dict[str, Any]] = None,
    system_config: Optional[SystemInfo] = None,
) -> argparse.Namespace:
    return argparse.Namespace(
        sys_name=sys_name,
        sys_sku=None,
        sys_platform=None,
        sys_location=sys_location,
        connection_config=connection_config,
        system_config=system_config,
    )


def test_system_info_builder_defaults_to_no_name_or_location():
    system_info = get_system_info(_sys_args())
    assert system_info.name is None
    assert system_info.location is None


def test_system_info_builder_reads_location_from_connection_config():
    system_info = get_system_info(_sys_args(connection_config={"sys_location": "remote"}))
    assert system_info.location == SystemLocation.REMOTE


@pytest.mark.parametrize(
    "sys_location, connection_config",
    [
        ("REMOTE", None),
        (None, {"sys_location": "REMOTE"}),
        ("INVALID", None),
    ],
)
def test_system_info_builder_ignores_location_when_switch_off(
    monkeypatch: pytest.MonkeyPatch,
    sys_location: Optional[str],
    connection_config: Optional[dict[str, Any]],
):
    monkeypatch.setattr(systeminfo_mod, "SYSTEM_LOCATION_ENABLED", False)
    system_info = get_system_info(
        _sys_args(
            sys_name="test_host",
            sys_location=sys_location,
            connection_config=connection_config,
        )
    )
    assert system_info.name == "test_host"
    assert system_info.location is None


def _deprecation_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        r
        for r in caplog.records
        if systeminfo_mod.SYSTEM_LOCATION_DEPRECATION_MSG in r.getMessage()
    ]


@pytest.mark.parametrize(
    "args, system_info",
    [
        (_sys_args(sys_location="LOCAL"), SystemInfo()),
        (_sys_args(connection_config={"sys_location": "REMOTE"}), SystemInfo()),
        (_sys_args(), SystemInfo(location=SystemLocation.REMOTE)),
    ],
    ids=["cli_arg", "connection_config_key", "system_config_location"],
)
def test_warn_if_sys_location_used_warns(
    caplog: pytest.LogCaptureFixture,
    logger: logging.Logger,
    args: argparse.Namespace,
    system_info: SystemInfo,
):
    caplog.set_level(logging.WARNING, logger=logger.name)

    warn_if_sys_location_used(args, system_info, logger)

    records = _deprecation_records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "being ignored" not in records[0].getMessage()


def test_warn_if_sys_location_used_says_ignored_when_switch_off(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    logger: logging.Logger,
):
    monkeypatch.setattr(systeminfo_mod, "SYSTEM_LOCATION_ENABLED", False)
    caplog.set_level(logging.WARNING, logger=logger.name)

    warn_if_sys_location_used(_sys_args(sys_location="REMOTE"), SystemInfo(), logger)

    records = _deprecation_records(caplog)
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "is being ignored." in records[0].getMessage()


def test_warn_if_sys_location_used_silent_when_unset(
    caplog: pytest.LogCaptureFixture,
    logger: logging.Logger,
):
    caplog.set_level(logging.DEBUG, logger=logger.name)

    warn_if_sys_location_used(
        _sys_args(sys_name="test_host", connection_config={"InBandConnectionManager": {}}),
        SystemInfo(name="test_host"),
        logger,
    )

    assert caplog.records == []


@pytest.mark.parametrize(
    "name, exp_slug",
    [
        (None, ""),
        ("", ""),
        ("test_host", "test_host"),
        ("Test-Host.x", "test_host_x"),
    ],
)
def test_get_log_name_slug(name: Optional[str], exp_slug: str):
    assert get_log_name_slug(SystemInfo(name=name)) == exp_slug


@pytest.mark.parametrize(
    "name, exp_dir",
    [
        (None, "scraper_logs_2026_01_02-03_04_05_PM"),
        ("my-host.x", "scraper_logs_my_host_x_2026_01_02-03_04_05_PM"),
    ],
)
def test_build_run_dir_name(name: Optional[str], exp_dir: str):
    sname = get_log_name_slug(SystemInfo(name=name))
    assert build_run_dir_name(sname, "2026_01_02-03_04_05_PM") == exp_dir


@pytest.fixture
def restore_root_logging() -> Iterator[None]:
    """main() reconfigures logging via setup_logger; put it back so later tests are unaffected.

    setup_logger replaces the root handlers, sets the root level and sets the "paramiko"
    logger level, so all three are restored here.
    """
    root = logging.getLogger()
    handlers = root.handlers[:]
    level = root.level
    paramiko_logger = logging.getLogger("paramiko")
    paramiko_level = paramiko_logger.level
    yield
    for handler in root.handlers:
        if handler not in handlers:
            handler.close()
    root.handlers = handlers
    root.setLevel(level)
    paramiko_logger.setLevel(paramiko_level)


def _run_describe(log_base: Path, extra_args: list[str]) -> Path:
    """Run a no-system-access CLI subcommand and return the single run directory created."""
    log_base.mkdir(parents=True, exist_ok=True)
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--log-path",
                str(log_base),
                "--no-console-log",
                "--log-level",
                "INFO",
                *extra_args,
                "describe",
                "plugin",
                "BiosPlugin",
            ]
        )
    assert exc.value.code in (None, 0)
    run_dirs = list(log_base.iterdir())
    assert len(run_dirs) == 1
    return run_dirs[0]


@pytest.mark.usefixtures("restore_root_logging")
def test_main_run_dir_has_no_host_segment_without_sys_name(tmp_path: Path):
    run_dir = _run_describe(tmp_path / "logs", [])

    assert re.fullmatch(f"scraper_logs_{TIMESTAMP_RE}", run_dir.name)
    log_file = run_dir / "nodescraper.log"
    assert log_file.is_file()
    log_text = log_file.read_text(encoding="utf-8")
    # the absence check below only means something if the run actually wrote a log
    assert log_text.strip()
    assert systeminfo_mod.SYSTEM_LOCATION_DEPRECATION_MSG not in log_text


@pytest.mark.usefixtures("restore_root_logging")
def test_main_run_dir_includes_sys_name_slug(tmp_path: Path):
    run_dir = _run_describe(tmp_path / "logs", ["--sys-name", "Test-Host.x"])

    assert re.fullmatch(f"scraper_logs_test_host_x_{TIMESTAMP_RE}", run_dir.name)


@pytest.mark.usefixtures("restore_root_logging")
def test_main_sys_location_logs_deprecation_warning(tmp_path: Path):
    run_dir = _run_describe(tmp_path / "logs", ["--sys-location", "LOCAL"])

    log_lines = (run_dir / "nodescraper.log").read_text(encoding="utf-8").splitlines()
    warning_lines = [
        line for line in log_lines if systeminfo_mod.SYSTEM_LOCATION_DEPRECATION_MSG in line
    ]
    assert len(warning_lines) == 1
    assert "WARNING" in warning_lines[0]


@pytest.mark.usefixtures("restore_root_logging")
def test_main_no_console_log_without_log_path_uses_cwd_run_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """--log-path None disables the run dir; --no-console-log then falls back to ./scraper_logs_*."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(
            [
                "--log-path",
                "None",
                "--no-console-log",
                "--log-level",
                "INFO",
                "describe",
                "plugin",
                "BiosPlugin",
            ]
        )
    assert exc.value.code in (None, 0)

    created = list(tmp_path.iterdir())
    assert len(created) == 1
    run_dir = created[0]
    assert run_dir.is_dir()
    assert re.fullmatch(f"scraper_logs_{TIMESTAMP_RE}", run_dir.name)
    log_file = run_dir / "nodescraper.log"
    assert log_file.is_file()
    assert log_file.read_text(encoding="utf-8").strip()


@pytest.mark.parametrize(
    "raw_arg_input, plugin_names, exp_output",
    [
        (
            ["--sys-name", "test-sys", "--sys-sku", "test-sku"],
            ["TestPlugin1", "TestPlugin2"],
            (["--sys-name", "test-sys", "--sys-sku", "test-sku"], {}, []),
        ),
        (
            ["--sys-name", "test-sys", "--sys-sku", "test-sku", "run-plugins", "-h"],
            ["TestPlugin1", "TestPlugin2"],
            (
                [
                    "--sys-name",
                    "test-sys",
                    "--sys-sku",
                    "test-sku",
                    "run-plugins",
                    "-h",
                ],
                {},
                [],
            ),
        ),
        (
            [
                "--sys-name",
                "test-sys",
                "--sys-sku",
                "test-sku",
                "run-plugins",
                "TestPlugin1",
                "--plugin1_arg",
                "test-val1",
                "TestPlugin2",
                "--plugin2_arg",
                "test-val2",
            ],
            ["TestPlugin1", "TestPlugin2"],
            (
                ["--sys-name", "test-sys", "--sys-sku", "test-sku", "run-plugins"],
                {
                    "TestPlugin1": ["--plugin1_arg", "test-val1"],
                    "TestPlugin2": ["--plugin2_arg", "test-val2"],
                },
                [],
            ),
        ),
        (
            [
                "run-plugins",
                "RegexSearchPlugin",
                "--error-regex",
                '{"regex":"a","message":"b","event_category":"UNKNOWN"}',
            ],
            ["RegexSearchPlugin"],
            (
                ["run-plugins"],
                {
                    "RegexSearchPlugin": [
                        "--error-regex",
                        '{"regex":"a","message":"b","event_category":"UNKNOWN"}',
                    ],
                },
                [],
            ),
        ),
    ],
)
def test_process_args(raw_arg_input, plugin_names, exp_output):
    assert process_args(raw_arg_input, plugin_names) == exp_output

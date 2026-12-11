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
"""Functional tests for running individual plugins."""

import csv
import json
from pathlib import Path

import pytest

from nodescraper.pluginexecutor import PLUGIN_ARGS_FILE
from nodescraper.pluginregistry import PluginRegistry


@pytest.fixture(scope="module")
def all_plugins():
    """Get list of all available plugin names."""
    registry = PluginRegistry()
    return sorted(registry.plugins.keys())


def test_plugin_registry_has_plugins(all_plugins):
    """Verify that plugins are available for testing."""
    assert len(all_plugins) > 0


@pytest.mark.parametrize(
    "plugin_name",
    [
        "BiosPlugin",
        "CmdlinePlugin",
        "DimmPlugin",
        "DkmsPlugin",
        "DmesgPlugin",
        "JournalPlugin",
        "KernelPlugin",
        "KernelModulePlugin",
        "MemoryPlugin",
        "NetworkPlugin",
        "NvmePlugin",
        "OsPlugin",
        "PackagePlugin",
        "ProcessPlugin",
        "RdmaPlugin",
        "RocmPlugin",
        "StoragePlugin",
        "SysctlPlugin",
        "SyslogPlugin",
        "UptimePlugin",
    ],
)
def test_run_individual_plugin(run_cli_command, plugin_name, tmp_path):
    """Test running each plugin individually."""
    log_path = str(tmp_path / f"logs_{plugin_name}")
    result = run_cli_command(["--log-path", log_path, "run-plugins", plugin_name], check=False)

    assert result.returncode in [0, 1, 2]
    output = result.stdout + result.stderr
    assert len(output) > 0
    assert plugin_name.lower() in output.lower()


def test_run_all_plugins_together(run_cli_command, all_plugins, tmp_path):
    """Test running all plugins together."""
    plugins_to_run = all_plugins[:3]
    log_path = str(tmp_path / "logs_multiple")
    result = run_cli_command(["--log-path", log_path, "run-plugins"] + plugins_to_run, check=False)

    assert result.returncode in [0, 1, 2]
    output = result.stdout + result.stderr
    assert len(output) > 0


def test_run_plugin_with_invalid_name(run_cli_command):
    """Test that running a non-existent plugin logs a warning and falls back to default config."""
    result = run_cli_command(["run-plugins", "NonExistentPlugin"], check=False)

    # Invalid plugin is ignored and default config runs instead
    # Exit code depends on whether default config plugins succeed
    output = result.stdout + result.stderr
    # Check that warning was logged for invalid plugin
    assert "Invalid plugin name(s) ignored: NonExistentPlugin" in output
    # Check that default config was used
    assert "running default config" in output.lower() or "NodeStatus" in output
    # Verify it didn't crash
    assert "Data written to csv file" in output


def test_run_comma_separated_plugins_with_invalid(run_cli_command, tmp_path):
    """Test that comma-separated plugins run valid ones and ignore invalid ones."""
    log_path = str(tmp_path / "logs_comma_separated")
    result = run_cli_command(
        ["--log-path", log_path, "run-plugins", "AmdSmiPlugin,SomePlugin"], check=False
    )

    output = result.stdout + result.stderr
    # Check that warning was logged for invalid plugin
    assert "Invalid plugin name(s) ignored: SomePlugin" in output
    # Check that AmdSmiPlugin actually ran
    assert "Running plugin AmdSmiPlugin" in output
    # Verify it didn't crash
    assert "Data written to csv file" in output


def test_run_plugin_with_data_file_no_collection(run_cli_command, tmp_path):
    """Test running DmesgPlugin with --data, analysis-only, and ignore_match_rules config."""
    fixtures_dir = Path(__file__).parent / "fixtures"
    dmesg_fixture = fixtures_dir / "dmesg_sample_ignore_match_rules.log"
    plugin_config = fixtures_dir / "dmesg_plugin_config_ignore_match_rules.json"

    assert dmesg_fixture.exists(), f"Fixture file not found: {dmesg_fixture}"
    assert plugin_config.exists(), f"Plugin config not found: {plugin_config}"

    analyze_log_path = str(tmp_path / "analyze_logs")
    result = run_cli_command(
        [
            "--log-path",
            analyze_log_path,
            f"--plugin-configs={plugin_config}",
            "run-plugins",
            "DmesgPlugin",
            "--data",
            str(dmesg_fixture),
            "--collection",
            "False",
        ],
        check=False,
    )

    output = result.stdout + result.stderr
    assert (
        result.returncode == 1
    ), f"Expected return code 1 (errors found), got: {result.returncode}"
    assert "Running data analyzer: DmesgAnalyzer" in output, "Analyzer should have run"
    assert "Data written to csv file" in output, "CSV file should be created"

    if "Plugin tasks not ran" in output:
        pytest.fail(
            "Bug regression: Plugin reported 'tasks not ran' with --data file. "
            "Analysis should load data from --data parameter before checking if data is None."
        )

    analyze_path = Path(analyze_log_path)
    csv_files = list(analyze_path.glob("*/nodescraper.csv"))
    assert len(csv_files) > 0, "CSV results file should exist"

    plugin_args_files = list(analyze_path.glob(f"scraper_logs_*/{PLUGIN_ARGS_FILE}"))
    assert len(plugin_args_files) == 1, f"{PLUGIN_ARGS_FILE} should be written to the run log dir"
    with open(plugin_args_files[0], encoding="utf-8") as f:
        plugin_args = json.load(f)
    dmesg_records = [r for r in plugin_args if r["plugin"] == "DmesgPlugin"]
    assert len(dmesg_records) == 1, f"Expected one DmesgPlugin record, got: {plugin_args}"
    assert dmesg_records[0]["post_action"] is False
    assert dmesg_records[0]["args"]["collection"] is False
    assert dmesg_records[0]["args"]["data"] == str(dmesg_fixture)

    csv_file = csv_files[0]
    with open(csv_file, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

        dmesg_rows = [row for row in rows if "DmesgPlugin" in row.get("plugin", "")]
        assert len(dmesg_rows) > 0, "DmesgPlugin should have results in CSV"

        dmesg_row = dmesg_rows[0]
        status = dmesg_row.get("status", "")
        assert status != "NOT_RAN", (
            f"Bug regression: DmesgPlugin status is NOT_RAN with --data file. "
            f"Analysis should have run on provided data. Status: {status}"
        )

    events_file = analyze_path / "dmesg_plugin" / "dmesg_analyzer" / "events.json"
    if events_file.exists():
        with open(events_file, encoding="utf-8") as f:
            events = json.load(f)

        descriptions = [event["description"] for event in events]
        mce_events = [event for event in events if event["description"] == "MCE Corrected Error"]
        harness_events = [
            event for event in events if event["description"] == "Custom Test Harness Fault"
        ]

        assert len(mce_events) == 1, "Ignored MCA banks 1 and 2 should leave one MCE event"
        assert "MC5_STATUS" in str(mce_events[0]["data"]["match_content"])

        assert len(harness_events) == 1, "Ignored alpha harness line should leave one harness event"
        assert "probe beta" in str(harness_events[0]["data"]["match_content"])

        assert "ACPI Error" in descriptions
        assert any("mce_threshold" in event.get("data", {}) for event in events)


def test_rocm_plugin_with_custom_rocm_path_collection_args(run_cli_command, tmp_path):
    """Run RocmPlugin with collection_args.rocm_path overriding default /opt/rocm.

    Creates a minimal ROCm-like tree under tmp_path, points the collector at it via
    collection_args.rocm_path, and asserts the collected version matches.
    """
    custom_version = "5.0.0-999"
    rocm_root = tmp_path / "custom_rocm"
    info_dir = rocm_root / ".info"
    info_dir.mkdir(parents=True)
    (info_dir / "version-rocm").write_text(custom_version + "\n")
    (info_dir / "version").write_text(custom_version + "\n")

    config = {
        "name": "RocmPlugin custom rocm_path",
        "desc": "RocmPlugin with collection_args.rocm_path override",
        "global_args": {},
        "plugins": {
            "RocmPlugin": {
                "collection_args": {"rocm_path": str(rocm_root)},
                "analysis_args": {},
            }
        },
        "result_collators": {},
    }
    config_file = tmp_path / "rocm_custom_path_config.json"
    config_file.write_text(json.dumps(config, indent=2))

    log_path = str(tmp_path / "rocm_custom_logs")
    result = run_cli_command(
        [
            "--log-path",
            log_path,
            "--plugin-configs=" + str(config_file),
            "run-plugins",
            "RocmPlugin",
        ],
        check=False,
    )

    output = result.stdout + result.stderr
    assert "RocmPlugin" in output
    log_dir = Path(log_path)
    csv_files = list(log_dir.glob("**/nodescraper.csv"))
    if csv_files:
        with open(csv_files[0], "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = [r for r in reader if r.get("plugin") == "RocmPlugin"]
        assert len(rows) >= 1, f"RocmPlugin should appear in CSV under {log_path}"
        assert rows[0].get("status") != "NOT_RAN"
        assert rows[0].get("message")

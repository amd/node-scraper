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
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest
from framework.common.shared_utils import MockConnectionManager

from nodescraper import utils
from nodescraper.enums import (
    EventCategory,
    EventPriority,
    ExecutionStatus,
    SystemInteractionLevel,
)
from nodescraper.interfaces.dataanalyzertask import DataAnalyzer
from nodescraper.interfaces.datacollectortask import DataCollector
from nodescraper.interfaces.dataplugin import DataPlugin
from nodescraper.interfaces.task import SystemCompatibilityError
from nodescraper.models import CollectorArgs, DataModel, DataPluginResult, TaskResult


class StandardDataModel(DataModel):
    value: str = "test"


class BaseDataCollector(DataCollector):
    DATA_MODEL = StandardDataModel

    def collect_data(self, args=None):
        return TaskResult(status=ExecutionStatus.OK), StandardDataModel()


class StandardAnalyzer(DataAnalyzer):
    DATA_MODEL = StandardDataModel

    def analyze_data(self, data, args=None):
        return TaskResult(status=ExecutionStatus.OK)


class CoreDataPlugin(DataPlugin):
    DATA_MODEL = StandardDataModel
    CONNECTION_TYPE = MockConnectionManager
    COLLECTOR = BaseDataCollector
    ANALYZER = StandardAnalyzer


@pytest.fixture(autouse=True)
def setup_mock_connector(conn_mock):
    # Set the class variable to the conn_mock fixture
    MockConnectionManager.mock_connector = conn_mock
    yield
    # Reset after the test
    MockConnectionManager.mock_connector = None


@pytest.fixture
def mock_connection_manager(system_info, logger, conn_mock):
    manager = MockConnectionManager(system_info=system_info, logger=logger)
    manager.connection = conn_mock
    return manager


@pytest.fixture
def plugin(system_info, logger):
    return CoreDataPlugin(system_info=system_info, logger=logger)


@pytest.fixture
def plugin_with_conn(system_info, logger, mock_connection_manager):
    return CoreDataPlugin(
        system_info=system_info, logger=logger, connection_manager=mock_connection_manager
    )


class TestDataPluginCore:
    """Tests for the DataPlugin interface"""

    def test_init(self, system_info, logger, mock_connection_manager):
        # Test initialization without connection manager
        plugin = CoreDataPlugin(system_info=system_info, logger=logger)

        # Verify basic initialization
        assert plugin.system_info == system_info
        assert plugin.logger == logger
        assert plugin.data is None
        assert plugin.collection_result.status == ExecutionStatus.NOT_RAN
        assert plugin.analysis_result.status == ExecutionStatus.NOT_RAN
        assert plugin.connection_manager is None

        # Test initialization with connection manager
        plugin_with_conn = CoreDataPlugin(
            system_info=system_info, logger=logger, connection_manager=mock_connection_manager
        )
        assert plugin_with_conn.connection_manager is mock_connection_manager

    def test_data_property(self, plugin):
        # Test setting with model instance
        data = StandardDataModel(value="test_value")
        plugin.data = data
        assert plugin.data == data
        assert plugin.data.value == "test_value"

        # Test setting with dictionary
        plugin.data = {"value": "dict_value"}
        assert isinstance(plugin.data, StandardDataModel)
        assert plugin.data.value == "dict_value"

    def test_default_analysis_result_is_poplulated(self, plugin):
        assert plugin.analysis_result.status == ExecutionStatus.NOT_RAN
        assert "not ran" in plugin.analysis_result.message
        assert "analysis" in plugin.analysis_result.message
        assert plugin.analysis_result.parent is not None
        assert plugin.analysis_result.task is not None

    def test_default_collection_result_is_poplulated(self, plugin):
        assert plugin.collection_result.status == ExecutionStatus.NOT_RAN
        assert "not ran" in plugin.collection_result.message
        assert "collection" in plugin.collection_result.message
        assert plugin.collection_result.parent is not None
        assert plugin.collection_result.task is not None

    def test_data_setter_error_names_expected_model(self, plugin):
        """Invalid data should report the expected DATA_MODEL name, not its metaclass."""
        with pytest.raises(ValueError) as exc_info:
            plugin.data = 12345

        assert "StandardDataModel" in str(exc_info.value)

    def test_collect_creates_connection_manager(self, plugin, conn_mock, system_info, logger):
        assert plugin.connection_manager is None

        # Create a mock connection manager that will be returned by the mocked CONNECTION_TYPE
        mock_conn_manager = MagicMock(spec=MockConnectionManager)
        mock_conn_manager.connection = conn_mock
        mock_conn_manager.result = TaskResult(status=ExecutionStatus.OK)

        # Create a mock CONNECTION_TYPE that returns our mock_conn_manager
        mock_connection_type = MagicMock(return_value=mock_conn_manager)

        # Patch CoreDataPlugin.CONNECTION_TYPE to use our mock_connection_type
        with patch.object(CoreDataPlugin, "CONNECTION_TYPE", mock_connection_type):
            # Patch the collect_data method
            with patch.object(BaseDataCollector, "collect_data") as mock_collect:
                mock_collect.return_value = (
                    TaskResult(status=ExecutionStatus.OK),
                    StandardDataModel(),
                )

                # Call collect which should create a connection manager
                result = plugin.collect()

                # Verify the connection manager was created
                assert plugin.connection_manager is mock_conn_manager
                mock_connection_type.assert_called_once_with(
                    system_info=plugin.system_info,
                    logger=plugin.logger,
                    parent=plugin.__class__.__name__,
                    task_result_hooks=plugin.task_result_hooks,
                    event_reporter=plugin.event_reporter,
                    session_id=plugin.session_id,
                )
                mock_collect.assert_called_once()
                assert result.status == ExecutionStatus.OK

    def test_collect_with_connection_manager(self, plugin_with_conn):
        with patch.object(BaseDataCollector, "collect_data") as mock_collect:
            mock_collect.return_value = (TaskResult(status=ExecutionStatus.OK), StandardDataModel())
            result = plugin_with_conn.collect()

            mock_collect.assert_called_once()
            assert result.status == ExecutionStatus.OK

    def test_analyze(self, plugin_with_conn):
        plugin_with_conn.data = StandardDataModel(value="test_data")

        with patch.object(StandardAnalyzer, "analyze_data") as mock_analyze:
            mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)
            result = plugin_with_conn.analyze()

            mock_analyze.assert_called_once()
            assert result.status == ExecutionStatus.OK

    def test_analyze_with_args_and_data(self, plugin_with_conn):
        plugin_with_conn.data = StandardDataModel(value="internal_data")

        test_cases = [
            # (analysis_args, data, description)
            ("test_args", None, "with args only"),
            (None, StandardDataModel(value="external_data"), "with data only"),
            ("test_args", StandardDataModel(value="external_data"), "with both args and data"),
        ]

        for args, data, _desc in test_cases:
            with patch.object(StandardAnalyzer, "analyze_data") as mock_analyze:
                mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)

                kwargs = {}
                if args:
                    kwargs["analysis_args"] = args
                if data:
                    kwargs["data"] = data

                result = plugin_with_conn.analyze(**kwargs)

                mock_analyze.assert_called_once()
                assert result.status == ExecutionStatus.OK

    def test_run_creates_connection_manager(self, plugin):
        assert plugin.connection_manager is None

        with (
            patch.object(CoreDataPlugin, "collect") as mock_collect,
            patch.object(CoreDataPlugin, "analyze") as mock_analyze,
        ):

            mock_collect.return_value = TaskResult(status=ExecutionStatus.OK)
            mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)

            def collect_side_effect(*args, **kwargs):
                result = TaskResult(status=ExecutionStatus.OK)
                plugin.collection_result = result
                plugin.data = StandardDataModel(value="collected")
                return result

            def analyze_side_effect(*args, **kwargs):
                result = TaskResult(status=ExecutionStatus.OK)
                plugin.analysis_result = result
                return result

            mock_collect.side_effect = collect_side_effect
            mock_analyze.side_effect = analyze_side_effect

            result = plugin.run()

            mock_collect.assert_called_once()
            mock_analyze.assert_called_once()
            assert result.status == ExecutionStatus.OK
            assert result.result_data.system_data == plugin.data
            assert result.result_data.collection_result == plugin.collection_result
            assert result.result_data.analysis_result == plugin.analysis_result

    @pytest.mark.parametrize(
        "collection,analysis,expected_calls",
        [
            (True, False, (1, 0)),  # collection only
            (False, True, (0, 1)),  # analysis only
            (True, True, (1, 1)),  # both
        ],
    )
    def test_run_execution_modes(self, plugin_with_conn, collection, analysis, expected_calls):
        if analysis:
            plugin_with_conn.data = StandardDataModel()  # Set data so analysis can run

        with (
            patch.object(CoreDataPlugin, "collect") as mock_collect,
            patch.object(CoreDataPlugin, "analyze") as mock_analyze,
        ):

            mock_collect.return_value = TaskResult(status=ExecutionStatus.OK)
            mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)

            plugin_with_conn.run(collection=collection, analysis=analysis)

            assert mock_collect.call_count == expected_calls[0]
            assert mock_analyze.call_count == expected_calls[1]

    def test_run_reports_collection_and_analysis_errors(self, plugin_with_conn):
        plugin_with_conn.data = StandardDataModel()

        collection_error = TaskResult(
            status=ExecutionStatus.ERROR,
            message="Generic collection: 2/3 commands succeeded",
        )
        analysis_error = TaskResult(
            status=ExecutionStatus.ERROR,
            message="Generic analysis: 1/3 checks passed",
        )

        with (
            patch.object(CoreDataPlugin, "collect") as mock_collect,
            patch.object(CoreDataPlugin, "analyze") as mock_analyze,
        ):

            def collect_side_effect(*args, **kwargs):
                plugin_with_conn.collection_result = collection_error
                return collection_error

            def analyze_side_effect(*args, **kwargs):
                plugin_with_conn.analysis_result = analysis_error
                return analysis_error

            mock_collect.side_effect = collect_side_effect
            mock_analyze.side_effect = analyze_side_effect

            result = plugin_with_conn.run(collection=True, analysis=True)

            assert result.status == ExecutionStatus.ERROR
            assert "Collection error: Generic collection: 2/3 commands succeeded" in result.message
            assert "Analysis error: Generic analysis: 1/3 checks passed" in result.message

    def test_run_with_parameters(self, plugin_with_conn):
        collection_args = {"param": "value"}
        analysis_args = {"threshold": 0.5}
        data = StandardDataModel(value="external_data")

        with (
            patch.object(CoreDataPlugin, "collect") as mock_collect,
            patch.object(CoreDataPlugin, "analyze") as mock_analyze,
        ):

            mock_collect.return_value = TaskResult(status=ExecutionStatus.OK)
            mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)

            plugin_with_conn.run(
                collection=True,
                analysis=True,
                max_event_priority_level=EventPriority.ERROR,
                system_interaction_level=SystemInteractionLevel.PASSIVE,
                preserve_connection=False,
                data=data,
                collection_args=collection_args,
                analysis_args=analysis_args,
            )

            mock_collect.assert_called_once_with(
                max_event_priority_level=EventPriority.ERROR,
                system_interaction_level=SystemInteractionLevel.PASSIVE,
                preserve_connection=False,
                collection_args=collection_args,
            )

            mock_analyze.assert_called_once_with(
                max_event_priority_level=EventPriority.ERROR, analysis_args=analysis_args, data=data
            )

    def test_collect_leaves_externally_owned_connection_open(self, plugin_with_conn):
        """A connection manager passed in by the caller is closed by its owner, not the plugin."""
        with patch.object(BaseDataCollector, "collect_data") as mock_collect:
            with patch.object(MockConnectionManager, "disconnect") as mock_disconnect:
                mock_collect.return_value = (
                    TaskResult(status=ExecutionStatus.OK),
                    StandardDataModel(),
                )

                result = plugin_with_conn.collect()

                mock_collect.assert_called_once()
                assert result.status == ExecutionStatus.OK
                mock_disconnect.assert_not_called()

    def test_collect_closes_passed_in_connection_when_preserve_connection_false(
        self, plugin_with_conn
    ):
        with patch.object(MockConnectionManager, "disconnect") as mock_disconnect:
            result = plugin_with_conn.collect(preserve_connection=False)

        assert result.status == ExecutionStatus.OK
        mock_disconnect.assert_called_once()

    def test_collect_reports_an_invalid_interaction_level_and_still_closes_the_connection(
        self, plugin_with_conn
    ):
        with patch.object(BaseDataCollector, "collect_data") as mock_collect:
            with patch.object(MockConnectionManager, "disconnect") as mock_disconnect:
                result = plugin_with_conn.collect(
                    system_interaction_level="NOT_A_LEVEL", preserve_connection=False
                )

        assert result.status == ExecutionStatus.EXECUTION_FAILURE
        assert "NOT_A_LEVEL" in result.message
        assert "PASSIVE" in result.message
        mock_collect.assert_not_called()
        mock_disconnect.assert_called_once()

    def test_run_forwards_preserve_connection_to_collect(self, plugin_with_conn):
        with patch.object(MockConnectionManager, "disconnect") as mock_disconnect:
            plugin_with_conn.run(analysis=False, preserve_connection=False)
            assert mock_disconnect.call_count == 1

            plugin_with_conn.run(analysis=False)
            assert mock_disconnect.call_count == 1

    def test_collect_closes_connection_it_created(self, plugin):
        """A connection manager created by the plugin itself is closed after collection."""
        with patch.object(BaseDataCollector, "collect_data") as mock_collect:
            with patch.object(MockConnectionManager, "disconnect") as mock_disconnect:
                mock_collect.return_value = (
                    TaskResult(status=ExecutionStatus.OK),
                    StandardDataModel(),
                )

                result = plugin.collect()

                mock_collect.assert_called_once()
                assert result.status == ExecutionStatus.OK
                mock_disconnect.assert_called_once()

    def test_run_with_data_file_no_collection(self, plugin_with_conn, tmp_path):
        """Test running plugin with data file and collection=False."""
        data_file = tmp_path / "test_data.json"
        data_file.write_text('{"value": "from_file"}')

        with (
            patch.object(CoreDataPlugin, "collect") as mock_collect,
            patch.object(StandardAnalyzer, "analyze_data") as mock_analyze,
        ):
            mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)

            result = plugin_with_conn.run(collection=False, analysis=True, data=str(data_file))

            mock_collect.assert_not_called()
            mock_analyze.assert_called_once()

            call_args = mock_analyze.call_args
            analyzed_data = call_args[0][0]
            assert isinstance(analyzed_data, StandardDataModel)
            assert analyzed_data.value == "from_file"
            assert result.status == ExecutionStatus.OK
            assert plugin_with_conn.analysis_result.status == ExecutionStatus.OK

    def test_run_with_data_dict_no_collection(self, plugin_with_conn):
        """Test running plugin with data dict and collection=False."""
        data_dict = {"value": "from_dict"}

        with (
            patch.object(CoreDataPlugin, "collect") as mock_collect,
            patch.object(StandardAnalyzer, "analyze_data") as mock_analyze,
        ):
            mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)

            result = plugin_with_conn.run(collection=False, analysis=True, data=data_dict)

            mock_collect.assert_not_called()
            mock_analyze.assert_called_once()

            call_args = mock_analyze.call_args
            analyzed_data = call_args[0][0]
            assert isinstance(analyzed_data, StandardDataModel)
            assert analyzed_data.value == "from_dict"
            assert result.status == ExecutionStatus.OK

    def test_run_with_data_model_no_collection(self, plugin_with_conn):
        """Test running plugin with data model instance and collection=False."""
        data_model = StandardDataModel(value="from_model")

        with (
            patch.object(CoreDataPlugin, "collect") as mock_collect,
            patch.object(StandardAnalyzer, "analyze_data") as mock_analyze,
        ):
            mock_analyze.return_value = TaskResult(status=ExecutionStatus.OK)

            result = plugin_with_conn.run(collection=False, analysis=True, data=data_model)

            mock_collect.assert_not_called()
            mock_analyze.assert_called_once()

            call_args = mock_analyze.call_args
            analyzed_data = call_args[0][0]
            assert analyzed_data is data_model
            assert analyzed_data.value == "from_model"
            assert result.status == ExecutionStatus.OK

    def test_analyze_no_data_available(self, plugin_with_conn):
        """Test analyze returns NOT_RAN when no data is available."""
        plugin_with_conn._data = None

        result = plugin_with_conn.analyze()

        assert result.status == ExecutionStatus.NOT_RAN
        assert "No data available" in result.message


class ContentModel(StandardDataModel):
    def get_compare_content(self) -> str:
        return self.value


class ErrMatchAnalyzer(DataAnalyzer):
    DATA_MODEL = ContentModel

    def analyze_data(self, data, args=None):
        return TaskResult(status=ExecutionStatus.OK)

    @staticmethod
    def get_error_matches(content: str) -> list[str]:
        return ["z", "a"] if content else []


class ContentCollector(DataCollector):
    DATA_MODEL = ContentModel

    def collect_data(self, args=None):
        return TaskResult(status=ExecutionStatus.OK), ContentModel(value="x")


class ExtractPlugin(DataPlugin):
    DATA_MODEL = ContentModel
    CONNECTION_TYPE = MockConnectionManager
    COLLECTOR = ContentCollector
    ANALYZER = ErrMatchAnalyzer


class LogImportModel(ContentModel):
    @classmethod
    def import_model(cls, model_input):
        if isinstance(model_input, str) and model_input.endswith(".log"):
            return cls(value=Path(model_input).read_text(encoding="utf-8"))
        return super().import_model(model_input)


class LogImportPlugin(DataPlugin):
    DATA_MODEL = LogImportModel
    CONNECTION_TYPE = MockConnectionManager
    COLLECTOR = ContentCollector
    ANALYZER = ErrMatchAnalyzer


class TestDataPluginRunPaths:
    def test_find_datamodel_path_requires_directory(self) -> None:
        assert CoreDataPlugin.find_datamodel_path_in_run("/no/such/run") is None

    def test_find_datamodel_path_success(self, tmp_path: Path) -> None:
        collector_dir = tmp_path / "extract_plugin" / "content_collector"
        collector_dir.mkdir(parents=True)
        (collector_dir / "result.json").write_text(
            json.dumps({"parent": "ExtractPlugin"}), encoding="utf-8"
        )
        (collector_dir / "contentmodel.json").write_text(
            json.dumps({"value": "from_run"}), encoding="utf-8"
        )

        found = ExtractPlugin.find_datamodel_path_in_run(str(tmp_path))
        assert found is not None
        assert found.endswith("contentmodel.json")

    def test_find_datamodel_path_prefers_datamodel_json_over_log(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """A collector dir holding both files must yield the datamodel json, not the .log."""
        import os

        collector_dir = tmp_path / "extract_plugin" / "content_collector"
        collector_dir.mkdir(parents=True)
        (collector_dir / "result.json").write_text(
            json.dumps({"parent": "ExtractPlugin"}), encoding="utf-8"
        )
        (collector_dir / "contentmodel.json").write_text(
            json.dumps({"value": "from_run"}), encoding="utf-8"
        )
        (collector_dir / "capture.log").write_text("raw log", encoding="utf-8")

        # make directory listing order deterministic: "capture.log" sorts first
        real_listdir = os.listdir
        monkeypatch.setattr(os, "listdir", lambda path: sorted(real_listdir(path)))

        found = ExtractPlugin.find_datamodel_path_in_run(str(tmp_path))
        assert found is not None
        assert found.endswith("contentmodel.json")

    def test_find_datamodel_path_wrong_parent(self, tmp_path: Path) -> None:
        collector_dir = tmp_path / "extract_plugin" / "content_collector"
        collector_dir.mkdir(parents=True)
        (collector_dir / "result.json").write_text(
            json.dumps({"parent": "OtherPlugin"}), encoding="utf-8"
        )
        (collector_dir / "contentmodel.json").write_text("{}", encoding="utf-8")

        assert ExtractPlugin.find_datamodel_path_in_run(str(tmp_path)) is None

    def test_find_datamodel_path_invalid_result_json(self, tmp_path: Path) -> None:
        collector_dir = tmp_path / "extract_plugin" / "content_collector"
        collector_dir.mkdir(parents=True)
        (collector_dir / "result.json").write_text("{not json", encoding="utf-8")
        (collector_dir / "contentmodel.json").write_text("{}", encoding="utf-8")

        assert ExtractPlugin.find_datamodel_path_in_run(str(tmp_path)) is None

    def test_load_datamodel_from_path_json(self, tmp_path: Path) -> None:
        p = tmp_path / "dm.json"
        p.write_text(json.dumps({"value": "file"}), encoding="utf-8")
        m = ExtractPlugin.load_datamodel_from_path(str(p))
        assert isinstance(m, ContentModel)
        assert m.value == "file"

    def test_load_datamodel_from_path_missing(self) -> None:
        assert ExtractPlugin.load_datamodel_from_path("/nonexistent/x.json") is None

    def test_load_datamodel_from_path_log_with_custom_import(self, tmp_path: Path) -> None:
        log = tmp_path / "capture.log"
        log.write_text("from_log", encoding="utf-8")
        m = LogImportPlugin.load_datamodel_from_path(str(log))
        assert isinstance(m, LogImportModel)
        assert m.value == "from_log"

    def test_load_datamodel_from_path_log_without_override_returns_none(
        self, tmp_path: Path
    ) -> None:
        log = tmp_path / "plain.log"
        log.write_text("{}", encoding="utf-8")
        assert ExtractPlugin.load_datamodel_from_path(str(log)) is None

    def test_get_extracted_errors_sorted(self) -> None:
        dm = ContentModel(value="has text")
        out = ExtractPlugin.get_extracted_errors(dm)
        assert out == ["a", "z"]

    def test_get_extracted_errors_without_hooks(self) -> None:
        assert CoreDataPlugin.get_extracted_errors(StandardDataModel()) is None

    def test_load_run_data_from_run_dir(self, tmp_path: Path) -> None:
        collector_dir = tmp_path / "extract_plugin" / "content_collector"
        collector_dir.mkdir(parents=True)
        (collector_dir / "result.json").write_text(
            json.dumps({"parent": "ExtractPlugin"}), encoding="utf-8"
        )
        (collector_dir / "contentmodel.json").write_text(
            json.dumps({"value": "run"}), encoding="utf-8"
        )

        loaded = ExtractPlugin.load_run_data(str(tmp_path))
        assert loaded is not None
        assert loaded["value"] == "run"
        assert loaded["extracted_errors"] == ["a", "z"]

    def test_load_run_data_direct_file(self, tmp_path: Path) -> None:
        p = tmp_path / "direct.json"
        p.write_text(json.dumps({"value": "direct"}), encoding="utf-8")
        loaded = ExtractPlugin.load_run_data(str(p))
        assert loaded is not None
        assert loaded["value"] == "direct"


class MultiPartDataModel(DataModel):
    alpha: Optional[str] = None
    beta: Optional[str] = None


class AlphaCollector(DataCollector):
    DATA_MODEL = MultiPartDataModel

    def collect_data(self, args=None):
        return TaskResult(status=ExecutionStatus.OK, task="AlphaCollector"), MultiPartDataModel(
            alpha="alpha-value"
        )


class BetaCollector(DataCollector):
    DATA_MODEL = MultiPartDataModel

    def collect_data(self, args=None):
        return TaskResult(status=ExecutionStatus.OK, task="BetaCollector"), MultiPartDataModel(
            beta="beta-value"
        )


class AlphaCollectorArgs(CollectorArgs):
    alpha_path: str = "/alpha"


class BetaCollectorArgs(CollectorArgs):
    beta_path: str = "/beta"


class MultiCollectorPlugin(DataPlugin):
    DATA_MODEL = MultiPartDataModel
    CONNECTION_TYPE = MockConnectionManager
    COLLECTOR = (AlphaCollector, BetaCollector)
    ANALYZER = StandardAnalyzer


class TestMultiCollectorDataPlugin:
    def test_get_collector_classes_accepts_collector_tuple(self):
        assert MultiCollectorPlugin.get_collector_classes() == (AlphaCollector, BetaCollector)

    def test_get_collector_classes_accepts_single_collector(self):
        assert CoreDataPlugin.get_collector_classes() == (BaseDataCollector,)

    def test_collector_args_class_accepts_args_map(self):
        class MappedArgsPlugin(DataPlugin):
            DATA_MODEL = MultiPartDataModel
            CONNECTION_TYPE = MockConnectionManager
            COLLECTOR = (AlphaCollector, BetaCollector)
            COLLECTOR_ARGS = {
                "AlphaCollector": AlphaCollectorArgs,
                "BetaCollector": BetaCollectorArgs,
            }
            ANALYZER = StandardAnalyzer

        assert MappedArgsPlugin._collector_args_class(AlphaCollector) is AlphaCollectorArgs
        assert MappedArgsPlugin._collector_args_class(BetaCollector) is BetaCollectorArgs

    def test_collect_runs_all_collectors_and_merges_data(self, plugin_with_conn):
        multi_plugin = MultiCollectorPlugin(
            system_info=plugin_with_conn.system_info,
            logger=plugin_with_conn.logger,
            connection_manager=plugin_with_conn.connection_manager,
        )

        with (
            patch.object(AlphaCollector, "collect_data") as alpha_collect,
            patch.object(BetaCollector, "collect_data") as beta_collect,
        ):
            alpha_collect.return_value = (
                TaskResult(status=ExecutionStatus.OK, task="AlphaCollector"),
                MultiPartDataModel(alpha="alpha-value"),
            )
            beta_collect.return_value = (
                TaskResult(status=ExecutionStatus.OK, task="BetaCollector"),
                MultiPartDataModel(beta="beta-value"),
            )

            result = multi_plugin.collect()

            alpha_collect.assert_called_once()
            beta_collect.assert_called_once()
            assert result.status == ExecutionStatus.OK
            assert multi_plugin.data.alpha == "alpha-value"
            assert multi_plugin.data.beta == "beta-value"
            assert "AlphaCollector" in result.task
            assert "BetaCollector" in result.task

    def test_find_datamodel_path_in_run_checks_all_collectors(self, tmp_path: Path) -> None:
        beta_dir = tmp_path / "multi_collector_plugin" / "beta_collector"
        beta_dir.mkdir(parents=True)
        (beta_dir / "result.json").write_text(
            json.dumps({"parent": "MultiCollectorPlugin"}), encoding="utf-8"
        )
        (beta_dir / "multipartdatamodel.json").write_text(
            json.dumps({"alpha": "a", "beta": "b"}), encoding="utf-8"
        )

        found = MultiCollectorPlugin.find_datamodel_path_in_run(str(tmp_path))
        assert found is not None
        assert found.endswith("multipartdatamodel.json")

    def test_log_path_creates_collector_subdirectories(self, plugin_with_conn, tmp_path):
        """Test that log_path creates subdirectories for each collector."""
        log_path = tmp_path / "test_logs"

        # Create plugin with log_path
        multi_plugin = MultiCollectorPlugin(
            system_info=plugin_with_conn.system_info,
            logger=plugin_with_conn.logger,
            connection_manager=plugin_with_conn.connection_manager,
            log_path=str(log_path),
        )

        with (
            patch.object(AlphaCollector, "__init__", return_value=None) as alpha_init,
            patch.object(BetaCollector, "__init__", return_value=None) as beta_init,
            patch.object(AlphaCollector, "collect_data") as alpha_collect,
            patch.object(BetaCollector, "collect_data") as beta_collect,
        ):
            alpha_collect.return_value = (
                TaskResult(status=ExecutionStatus.OK, task="AlphaCollector"),
                MultiPartDataModel(alpha="alpha-value"),
            )
            beta_collect.return_value = (
                TaskResult(status=ExecutionStatus.OK, task="BetaCollector"),
                MultiPartDataModel(beta="beta-value"),
            )

            multi_plugin.collect()

            # Verify that AlphaCollector was initialized with correct log_path
            alpha_call_kwargs = alpha_init.call_args[1]
            assert "log_path" in alpha_call_kwargs
            alpha_log_path = Path(alpha_call_kwargs["log_path"])
            assert alpha_log_path.parent.parent == log_path
            assert alpha_log_path.parent.name == "multi_collector_plugin"
            assert alpha_log_path.name == "alpha_collector"

            # Verify that BetaCollector was initialized with correct log_path
            beta_call_kwargs = beta_init.call_args[1]
            assert "log_path" in beta_call_kwargs
            beta_log_path = Path(beta_call_kwargs["log_path"])
            assert beta_log_path.parent.parent == log_path
            assert beta_log_path.parent.name == "multi_collector_plugin"
            assert beta_log_path.name == "beta_collector"

            # Verify directories were created
            assert alpha_log_path.exists()
            assert beta_log_path.exists()

    def test_log_path_none_does_not_create_directories(self, plugin_with_conn):
        """Test that when log_path is None, no directories are created."""
        multi_plugin = MultiCollectorPlugin(
            system_info=plugin_with_conn.system_info,
            logger=plugin_with_conn.logger,
            connection_manager=plugin_with_conn.connection_manager,
            log_path=None,
        )

        with (
            patch.object(AlphaCollector, "__init__", return_value=None) as alpha_init,
            patch.object(BetaCollector, "__init__", return_value=None) as beta_init,
            patch.object(AlphaCollector, "collect_data") as alpha_collect,
            patch.object(BetaCollector, "collect_data") as beta_collect,
        ):
            alpha_collect.return_value = (
                TaskResult(status=ExecutionStatus.OK, task="AlphaCollector"),
                MultiPartDataModel(alpha="alpha-value"),
            )
            beta_collect.return_value = (
                TaskResult(status=ExecutionStatus.OK, task="BetaCollector"),
                MultiPartDataModel(beta="beta-value"),
            )

            multi_plugin.collect()

            # Verify that collectors were initialized with log_path=None
            alpha_call_kwargs = alpha_init.call_args[1]
            assert alpha_call_kwargs["log_path"] is None

            beta_call_kwargs = beta_init.call_args[1]
            assert beta_call_kwargs["log_path"] is None


class OverrideDataModel(DataModel):
    value: str = "test"


class OverrideCollector(DataCollector):
    DATA_MODEL = OverrideDataModel

    def collect_data(self, args=None):
        self.result.status = ExecutionStatus.OK
        return self.result, OverrideDataModel(value="collected")


class OverrideAnalyzer(DataAnalyzer):
    DATA_MODEL = OverrideDataModel

    def analyze_data(self, data, args=None):
        return TaskResult(status=ExecutionStatus.OK)


class OverrideLogDirPlugin(DataPlugin):
    DATA_MODEL = OverrideDataModel
    CONNECTION_TYPE = MockConnectionManager
    COLLECTOR = OverrideCollector
    ANALYZER = OverrideAnalyzer


class TestDataPluginLogDirNameOverride:
    """find_datamodel_path_in_run must read from the dirs collect() actually writes to."""

    @pytest.fixture(autouse=True)
    def registered_overrides(self, monkeypatch):
        monkeypatch.setitem(
            utils._LOG_DIR_NAME_OVERRIDES, "OverrideLogDirPlugin", "override_LOGDIR_plugin"
        )
        monkeypatch.setitem(
            utils._LOG_DIR_NAME_OVERRIDES, "OverrideCollector", "override_LOGDIR_collector"
        )

    def test_find_datamodel_path_honors_registered_log_dir_name(
        self, plugin_with_conn, tmp_path: Path
    ) -> None:
        run_path = tmp_path / "scraper_logs_run"
        plugin = OverrideLogDirPlugin(
            system_info=plugin_with_conn.system_info,
            logger=plugin_with_conn.logger,
            connection_manager=plugin_with_conn.connection_manager,
            log_path=str(run_path),
        )

        assert plugin.collect().status == ExecutionStatus.OK

        # collect() wrote the collector output under the registered override names
        collector_dir = run_path / "override_LOGDIR_plugin" / "override_LOGDIR_collector"
        assert (collector_dir / "result.json").is_file()
        assert (collector_dir / "overridedatamodel.json").is_file()

        found = OverrideLogDirPlugin.find_datamodel_path_in_run(str(run_path))
        assert found is not None
        assert Path(found).parent == collector_dir

    def test_load_run_data_honors_registered_log_dir_name(
        self, plugin_with_conn, tmp_path: Path
    ) -> None:
        run_path = tmp_path / "scraper_logs_run"
        plugin = OverrideLogDirPlugin(
            system_info=plugin_with_conn.system_info,
            logger=plugin_with_conn.logger,
            connection_manager=plugin_with_conn.connection_manager,
            log_path=str(run_path),
        )
        plugin.collect()

        loaded = OverrideLogDirPlugin.load_run_data(str(run_path))
        assert loaded is not None
        assert loaded["value"] == "collected"


class TestDataPluginConnectionResult:
    def test_run_includes_connection_result_when_connection_initiated(self, plugin_with_conn):
        plugin_with_conn.connection_manager.result.status = ExecutionStatus.EXECUTION_FAILURE
        plugin_with_conn.connection_manager.connection = None

        result = plugin_with_conn.run(analysis=False)

        assert result.result_data.connection_result is not None
        assert result.result_data.connection_result.status == ExecutionStatus.EXECUTION_FAILURE
        assert result.result_data.collection_result.status == ExecutionStatus.NOT_RAN

    def test_run_has_no_connection_result_without_connection_attempt(self, plugin):
        with patch.object(CoreDataPlugin, "CONNECTION_TYPE", None):
            result = plugin.run(analysis=False)

        assert result.result_data.connection_result is None


class FailingConnectionManager(MockConnectionManager):
    """Connection manager whose connect() fails without producing a connection."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = None
        self.result = TaskResult(task=self.__class__.__name__, parent=self.parent)

    def connect(self):
        self._log_event(
            category=EventCategory.SSH,
            description="Unable to reach host",
            priority=EventPriority.CRITICAL,
        )
        self.result.status = ExecutionStatus.EXECUTION_FAILURE
        return self.result


class FailingConnectionPlugin(CoreDataPlugin):
    CONNECTION_TYPE = FailingConnectionManager


class SilentFailingConnectionManager(FailingConnectionManager):
    """Connection manager that returns without a connection, status or event."""

    def connect(self):
        return self.result


class SilentFailingConnectionPlugin(CoreDataPlugin):
    CONNECTION_TYPE = SilentFailingConnectionManager


class TestDataPluginResultConnection:
    """connection_result is saved in DataPluginResult whenever a connection is initiated."""

    def test_default_is_none(self):
        assert DataPluginResult().connection_result is None

    def test_successful_connection_saved_after_disconnect(self, plugin):
        result = plugin.run()

        connection_result = result.result_data.connection_result
        assert connection_result is not None
        assert connection_result.status == ExecutionStatus.OK
        assert result.status == ExecutionStatus.OK

    def test_connection_result_reported_for_externally_owned_connection(self, plugin_with_conn):
        result = plugin_with_conn.run()

        assert result.result_data.connection_result.status == ExecutionStatus.OK

    def test_failed_connection_saved_with_event(self, system_info, logger):
        plugin = FailingConnectionPlugin(system_info=system_info, logger=logger)

        result = plugin.run()

        connection_result = result.result_data.connection_result
        assert connection_result is not None
        assert connection_result.status == ExecutionStatus.EXECUTION_FAILURE
        assert any(e.description == "Unable to reach host" for e in connection_result.events)
        assert result.result_data.collection_result.status == ExecutionStatus.NOT_RAN
        assert result.result_data.collection_result.message == (
            "Connection not available, data collection skipped"
        )

    def test_failed_connection_not_reset_by_disconnect(self, system_info, logger):
        plugin = FailingConnectionPlugin(system_info=system_info, logger=logger)

        plugin.collect()
        plugin.connection_manager.disconnect()

        assert plugin.connection_manager.result.status == ExecutionStatus.EXECUTION_FAILURE

    def test_failed_connection_is_not_retried(self, system_info, logger):
        plugin = FailingConnectionPlugin(system_info=system_info, logger=logger)

        with patch.object(
            FailingConnectionManager, "connect", autospec=True, side_effect=lambda s: s.result
        ) as mock_connect:
            plugin.collect()
            plugin.connection_manager.result.status = ExecutionStatus.EXECUTION_FAILURE
            plugin.collect()
            plugin.collect()

        assert mock_connect.call_count == 1

    def test_silent_connect_failure_gets_status_and_event(self, system_info, logger):
        plugin = SilentFailingConnectionPlugin(system_info=system_info, logger=logger)

        result = plugin.run()

        connection_result = result.result_data.connection_result
        assert connection_result.status == ExecutionStatus.EXECUTION_FAILURE
        assert len(connection_result.events) >= 1

    def test_reconnects_after_successful_disconnect(self, plugin_with_conn):
        manager = plugin_with_conn.connection_manager
        manager.connection = None
        manager.result.status = ExecutionStatus.OK

        with patch.object(MockConnectionManager, "connect", autospec=True) as mock_connect:
            mock_connect.side_effect = lambda s: setattr(s, "connection", MagicMock()) or s.result
            plugin_with_conn.collect()

        mock_connect.assert_called_once()

    def test_connection_result_is_a_snapshot(self, plugin_with_conn):
        result = plugin_with_conn.run(analysis=False)

        plugin_with_conn.connection_manager.result.status = ExecutionStatus.EXECUTION_FAILURE

        assert result.result_data.connection_result.status == ExecutionStatus.OK

    def test_connection_result_serializes(self, plugin_with_conn):
        result = plugin_with_conn.run(analysis=False)

        dumped = result.result_data.model_dump(mode="json")

        assert dumped["connection_result"]["status"] == "OK"


class WarningConnectionManager(MockConnectionManager):
    """Connection manager whose successful connect() reports one warning event."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = None
        self.result = TaskResult(task=self.__class__.__name__, parent=self.parent)

    def connect(self):
        self._log_event(
            category=EventCategory.SSH,
            description="Slow handshake",
            priority=EventPriority.WARNING,
        )
        self.connection = MagicMock()
        self.result.status = ExecutionStatus.OK
        return self.result


class WarningConnectionPlugin(CoreDataPlugin):
    CONNECTION_TYPE = WarningConnectionManager


class TestDataPluginSavesConnectionResult:
    """The plugin saves the connection result when it closes the connection itself."""

    @staticmethod
    def _conn_dir(log_path: Path) -> Path:
        # manager created by the plugin: <plugin>/<primary collector>/connection
        return (
            log_path
            / utils.resolve_log_dir_name("WarningConnectionPlugin")
            / utils.resolve_log_dir_name("BaseDataCollector")
            / "connection"
        )

    def test_successful_connection_saved_when_plugin_owns_connection(
        self, system_info, logger, tmp_path
    ):
        plugin = WarningConnectionPlugin(
            system_info=system_info, logger=logger, log_path=str(tmp_path)
        )

        plugin.run(analysis=False)

        conn_dir = self._conn_dir(tmp_path)
        assert json.loads((conn_dir / "result.json").read_text())["status"] == "OK"
        # connect() already saved the warning; closing the connection must not save it again
        events = json.loads((conn_dir / "events.json").read_text())
        assert [e["description"] for e in events] == ["Slow handshake"]

    def test_failed_connection_result_saved_when_plugin_owns_connection(
        self, system_info, logger, tmp_path
    ):
        plugin = FailingConnectionPlugin(
            system_info=system_info, logger=logger, log_path=str(tmp_path)
        )

        plugin.run(analysis=False)

        conn_dir = (
            tmp_path
            / utils.resolve_log_dir_name("FailingConnectionPlugin")
            / utils.resolve_log_dir_name("BaseDataCollector")
            / "connection"
        )
        assert json.loads((conn_dir / "result.json").read_text())["status"] == "EXECUTION_FAILURE"
        events = json.loads((conn_dir / "events.json").read_text())
        assert [e["description"] for e in events] == ["Unable to reach host"]


class LifecycleConnectionManager(MockConnectionManager):
    """Starts disconnected, connects on demand and counts disconnects per instance."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = None
        self.result = self._init_result()
        self.disconnect_calls = 0

    def connect(self):
        self.connection = MagicMock()
        self.result.status = ExecutionStatus.OK
        return self.result

    def disconnect(self):
        self.disconnect_calls += 1
        self.connection = None


class RaisingConnectManager(LifecycleConnectionManager):
    def connect(self):
        raise RuntimeError("connect boom")


class RaisingInitManager(LifecycleConnectionManager):
    def __init__(self, *args, **kwargs):
        raise ValueError("bad connection args")


class RaisingDisconnectManager(LifecycleConnectionManager):
    def disconnect(self):
        super().disconnect()
        raise OSError("close boom")


class InitRaisingCollector(BaseDataCollector):
    def __init__(self, *args, **kwargs):
        raise RuntimeError("collector init boom")


class CollectRaisingCollector(BaseDataCollector):
    def collect_data(self, args=None):
        raise RuntimeError("collect boom")


class IncompatibleCollector(BaseDataCollector):
    def __init__(self, *args, **kwargs):
        raise SystemCompatibilityError("unsupported system")


def _own_connection_plugin(manager_cls, collector_cls=BaseDataCollector):
    class OwnConnectionPlugin(DataPlugin):
        DATA_MODEL = StandardDataModel
        CONNECTION_TYPE = manager_cls
        COLLECTOR = collector_cls
        ANALYZER = StandardAnalyzer

    return OwnConnectionPlugin


class TestDataPluginOwnConnection:
    """The DataPlugin creates the connection manager itself and must clean it up."""

    @staticmethod
    def _conn_dir(log_path: Path, collector_cls=BaseDataCollector) -> Path:
        return (
            log_path
            / utils.resolve_log_dir_name("OwnConnectionPlugin")
            / utils.resolve_log_dir_name(collector_cls.__name__)
            / "connection"
        )

    @staticmethod
    def _external_conn_dir(log_path: Path) -> Path:
        # a manager supplied by the caller keeps the caller's hooks: <plugin>/<manager>
        return (
            log_path
            / utils.resolve_log_dir_name("OwnConnectionPlugin")
            / utils.resolve_log_dir_name("LifecycleConnectionManager")
        )

    @staticmethod
    def _saved_result(conn_dir: Path) -> dict:
        return json.loads((conn_dir / "result.json").read_text())

    @staticmethod
    def _assert_only_plugin_folder(log_path: Path):
        # nothing may be written next to (or outside) the plugin's own folder
        assert {p.name for p in log_path.iterdir() if p.is_dir()} == {
            utils.resolve_log_dir_name("OwnConnectionPlugin")
        }

    def _build(self, system_info, logger, tmp_path, manager_cls, collector_cls=BaseDataCollector):
        plugin = _own_connection_plugin(manager_cls, collector_cls)(
            system_info=system_info, logger=logger, log_path=str(tmp_path)
        )
        assert plugin.connection_manager is None
        return plugin

    def test_created_connection_is_closed_and_saved_in_plugin_folder(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, LifecycleConnectionManager)

        result = plugin.run()

        manager = plugin.connection_manager
        assert isinstance(manager, LifecycleConnectionManager)
        assert manager.disconnect_calls == 1
        assert manager.connection is None
        conn_dir = self._conn_dir(tmp_path)
        saved = self._saved_result(conn_dir)
        assert saved["status"] == "OK"
        assert saved["task"] == "LifecycleConnectionManager"
        assert saved["parent"] == "OwnConnectionPlugin"
        assert not (conn_dir / "events.json").exists()
        self._assert_only_plugin_folder(tmp_path)
        assert result.result_data.connection_result.status == ExecutionStatus.OK

    def test_connection_result_is_kept_apart_from_collector_files(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, LifecycleConnectionManager)

        plugin.collect()

        collector_dir = (
            tmp_path
            / utils.resolve_log_dir_name("OwnConnectionPlugin")
            / utils.resolve_log_dir_name("BaseDataCollector")
        )
        conn_dir = collector_dir / "connection"
        assert json.loads((conn_dir / "result.json").read_text())["task"] == (
            "LifecycleConnectionManager"
        )
        # the connection's files are not mixed into the collector folder itself
        assert not (collector_dir / "result.json").exists()
        assert not (collector_dir / "events.json").exists()
        # nothing is written under a per-manager folder next to the collector
        assert not (
            tmp_path
            / utils.resolve_log_dir_name("OwnConnectionPlugin")
            / utils.resolve_log_dir_name("LifecycleConnectionManager")
        ).exists()

    def test_externally_owned_connection_is_left_open_for_its_owner(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, LifecycleConnectionManager)
        manager = LifecycleConnectionManager(
            system_info=system_info,
            logger=logger,
            parent="OwnConnectionPlugin",
            task_result_hooks=plugin.task_result_hooks,
        )
        plugin.connection_manager = manager

        plugin.collect()

        # the plugin did not create the manager, so it must not close it
        assert manager.disconnect_calls == 0
        assert manager.connection is not None
        conn_dir = self._external_conn_dir(tmp_path)
        assert self._saved_result(conn_dir)["status"] == "OK"

        # the owner closes its own connection
        manager.disconnect()
        assert manager.disconnect_calls == 1
        assert self._saved_result(conn_dir)["status"] == "OK"
        self._assert_only_plugin_folder(tmp_path)

    def test_passed_in_connection_closed_and_saved_when_preserve_connection_false(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, LifecycleConnectionManager)
        manager = LifecycleConnectionManager(
            system_info=system_info,
            logger=logger,
            parent="OwnConnectionPlugin",
            task_result_hooks=plugin.task_result_hooks,
        )
        plugin.connection_manager = manager

        plugin.collect(preserve_connection=False)

        assert manager.disconnect_calls == 1
        assert manager.connection is None
        saved = self._saved_result(self._external_conn_dir(tmp_path))
        assert saved["status"] == "OK"
        self._assert_only_plugin_folder(tmp_path)

    def test_owned_connection_closed_even_when_preserve_connection_true(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, LifecycleConnectionManager)

        plugin.collect(preserve_connection=True)

        assert plugin.connection_manager.disconnect_calls == 1

    def test_externally_owned_failed_connection_is_not_closed_by_plugin(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, RaisingConnectManager)
        manager = RaisingConnectManager(
            system_info=system_info,
            logger=logger,
            parent="OwnConnectionPlugin",
            task_result_hooks=plugin.task_result_hooks,
        )
        plugin.connection_manager = manager

        plugin.collect()

        assert manager.disconnect_calls == 0

    def test_manager_built_from_connection_args_is_owned_and_closed(
        self, system_info, logger, tmp_path
    ):
        plugin = _own_connection_plugin(LifecycleConnectionManager)(
            system_info=system_info,
            logger=logger,
            log_path=str(tmp_path),
            connection_args={"host": "example"},
        )
        manager = plugin.connection_manager
        assert isinstance(manager, LifecycleConnectionManager)

        plugin.collect()

        assert manager.disconnect_calls == 1
        saved = self._saved_result(self._conn_dir(tmp_path))
        assert saved["status"] == "OK"

    @pytest.mark.parametrize(
        "collector_cls, expected_status",
        [
            (InitRaisingCollector, ExecutionStatus.EXECUTION_FAILURE),
            (CollectRaisingCollector, ExecutionStatus.EXECUTION_FAILURE),
            (IncompatibleCollector, ExecutionStatus.NOT_RAN),
        ],
    )
    def test_collector_exception_still_closes_and_saves_connection(
        self, system_info, logger, tmp_path, collector_cls, expected_status
    ):
        plugin = self._build(
            system_info, logger, tmp_path, LifecycleConnectionManager, collector_cls
        )

        result = plugin.collect()

        assert result.status == expected_status
        manager = plugin.connection_manager
        assert manager.disconnect_calls == 1
        assert manager.connection is None
        # the connection itself was fine, so it is saved as OK in the plugin folder
        saved = self._saved_result(self._conn_dir(tmp_path, collector_cls))
        assert saved["status"] == "OK"
        self._assert_only_plugin_folder(tmp_path)

    def test_connect_exception_is_saved_as_failure_and_connection_closed(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, RaisingConnectManager)

        result = plugin.run(analysis=False)

        assert result.result_data.collection_result.status == ExecutionStatus.NOT_RAN
        manager = plugin.connection_manager
        assert manager.disconnect_calls == 1
        conn_dir = self._conn_dir(tmp_path)
        assert self._saved_result(conn_dir)["status"] == "EXECUTION_FAILURE"
        events = json.loads((conn_dir / "events.json").read_text())
        # reported once by connect(); closing the connection must not repeat it
        assert len(events) == 1
        assert events[0]["priority"] == "CRITICAL"
        assert events[0]["data"]["exception_type"] == "RuntimeError"
        assert "connect boom" in events[0]["description"]
        self._assert_only_plugin_folder(tmp_path)

    def test_connection_manager_creation_failure_does_not_raise(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, RaisingInitManager)

        result = plugin.collect()

        assert result.status == ExecutionStatus.EXECUTION_FAILURE
        assert "bad connection args" in result.message
        assert plugin.connection_manager is None
        assert list(tmp_path.iterdir()) == []

    def test_disconnect_exception_still_saves_result_and_does_not_raise(
        self, system_info, logger, tmp_path
    ):
        plugin = self._build(system_info, logger, tmp_path, RaisingDisconnectManager)

        result = plugin.collect()

        assert result.status == ExecutionStatus.OK
        assert plugin.connection_manager.disconnect_calls == 1
        saved = self._saved_result(self._conn_dir(tmp_path))
        assert saved["status"] == "OK"

    def test_without_log_path_connection_is_closed_and_nothing_written(
        self, system_info, logger, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        plugin = _own_connection_plugin(LifecycleConnectionManager)(
            system_info=system_info, logger=logger
        )

        result = plugin.collect()

        assert result.status == ExecutionStatus.OK
        assert plugin.connection_manager.disconnect_calls == 1
        assert list(tmp_path.iterdir()) == []

    def test_reconnects_and_saves_again_on_second_collect(self, system_info, logger, tmp_path):
        plugin = self._build(system_info, logger, tmp_path, LifecycleConnectionManager)

        plugin.collect()
        plugin.collect()

        assert plugin.connection_manager.disconnect_calls == 2
        saved = self._saved_result(self._conn_dir(tmp_path))
        assert saved["status"] == "OK"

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
import copy
import json
import unittest
from pathlib import Path
from typing import Any, get_args, get_origin
from unittest.mock import MagicMock

from paramiko import PKey
from pydantic import BaseModel, SecretStr

from nodescraper.connection.inband.inbandmanager import InBandConnectionManager
from nodescraper.connection.inband.inbandremote import RemoteShell
from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.oob_rest.oob_rest_params import OobRestConnectionParams
from nodescraper.connection.oob_ssh.amc_params import AmcInBandConnectionParams
from nodescraper.connection.oob_ssh.oob_ssh_connection_manager import (
    OobSshConnectionManager,
)
from nodescraper.connection.redfish.redfish_connection import RedfishConnection
from nodescraper.connection.redfish.redfish_manager import RedfishConnectionManager
from nodescraper.connection.redfish.redfish_params import RedfishConnectionParams
from nodescraper.connection.redfish.ssh_proxy_manager import (
    AmcRedfishSshProxyConnectionManager,
    RedfishSshProxyConnectionManager,
)
from nodescraper.connection.redfish.ssh_proxy_params import (
    RedfishSshProxyConnectionParams,
)
from nodescraper.enums import ExecutionStatus, SystemLocation
from nodescraper.interfaces.connectionmanager import ConnectionManager
from nodescraper.models import ConnectionParams, SystemInfo, TaskResult
from nodescraper.pluginregistry import default_registry


class DummyConnection:
    """Simple test connection class for testing ConnectionManager base behavior"""

    pass


class DummyConnectionManager(ConnectionManager[DummyConnection, None]):
    """Concrete implementation of ConnectionManager for testing base class behavior"""

    CONNECTION_ARGS_MODEL = None

    def connect(self) -> TaskResult:
        """Minimal connect implementation for testing"""
        self.connection = DummyConnection()
        return self.result


class TestConnectionManagerBase(unittest.TestCase):
    """Test suite for ConnectionManager base behavior"""

    def test_disconnect_clears_connection(self):
        """Test that disconnect clears the connection attribute"""
        system_info = SystemInfo(
            name="test_system",
            location=SystemLocation.LOCAL,
        )
        manager = DummyConnectionManager(system_info=system_info)
        manager.connection = DummyConnection()

        manager.disconnect()

        self.assertIsNone(manager.connection)

    def test_disconnect_preserves_status(self):
        """Test that disconnect keeps the result of the connection attempt"""
        system_info = SystemInfo(
            name="test_system",
            location=SystemLocation.LOCAL,
        )
        manager = DummyConnectionManager(system_info=system_info)
        manager.connection = DummyConnection()
        manager.result.status = ExecutionStatus.OK

        manager.disconnect()

        self.assertEqual(manager.result.status, ExecutionStatus.OK)

    def test_connect_success_sets_ok_and_survives_disconnect(self):
        manager = DummyConnectionManager(
            system_info=SystemInfo(name="test_system", location=SystemLocation.LOCAL)
        )

        result = manager.connect()
        manager.disconnect()

        self.assertEqual(result.status, ExecutionStatus.OK)
        self.assertEqual(manager.result.status, ExecutionStatus.OK)

    def test_connect_exception_sets_failure_with_event(self):
        class FailingManager(DummyConnectionManager):
            def connect(self) -> TaskResult:
                raise RuntimeError("boom")

        manager = FailingManager(
            system_info=SystemInfo(name="test_system", location=SystemLocation.LOCAL)
        )

        result = manager.connect()
        manager.disconnect()

        self.assertEqual(result.status, ExecutionStatus.EXECUTION_FAILURE)
        self.assertEqual(manager.result.status, ExecutionStatus.EXECUTION_FAILURE)
        self.assertGreaterEqual(len(result.events), 1)

    def test_connect_without_connection_reports_failure_event(self):
        class NoConnectionManager(DummyConnectionManager):
            def connect(self) -> TaskResult:
                return self.result

        manager = NoConnectionManager(
            system_info=SystemInfo(name="test_system", location=SystemLocation.LOCAL)
        )

        result = manager.connect()

        self.assertEqual(result.status, ExecutionStatus.EXECUTION_FAILURE)
        self.assertEqual(len(result.events), 1)

    def test_context_manager_calls_disconnect(self):
        """Test that using connection manager as context manager calls disconnect on exit"""
        system_info = SystemInfo(
            name="test_system",
            location=SystemLocation.LOCAL,
        )
        manager = DummyConnectionManager(system_info=system_info)

        with manager:
            manager.connection = DummyConnection()
            self.assertIsNotNone(manager.connection)

        # After exiting context, disconnect should have been called
        self.assertIsNone(manager.connection)

    def test_connect_decorator_initializes_result(self):
        """Test that the connect decorator properly initializes the result"""
        system_info = SystemInfo(
            name="test_system",
            location=SystemLocation.LOCAL,
        )
        manager = DummyConnectionManager(system_info=system_info)

        result = manager.connect()

        self.assertIsNotNone(result)
        self.assertIsInstance(manager.connection, DummyConnection)

    def test_context_manager_handles_disconnect_exception(self):
        """BUG: __exit__ doesn't handle exceptions from disconnect()"""
        system_info = SystemInfo(
            name="test_system",
            location=SystemLocation.LOCAL,
        )
        manager = DummyConnectionManager(system_info=system_info)

        # Mock disconnect to raise an exception
        def bad_disconnect():
            raise RuntimeError("Disconnect failed")

        manager.disconnect = bad_disconnect

        # If disconnect raises an exception in __exit__, it could mask original exceptions
        with self.assertRaises(RuntimeError) as context:
            with manager:
                manager.connection = DummyConnection()

        self.assertIn("Disconnect failed", str(context.exception))


class TestInBandConnectionManagerDisconnect(unittest.TestCase):
    """Test suite specifically for InBandConnectionManager disconnect behavior"""

    def test_disconnect_remote_closes_ssh_client(self):
        """Test that disconnect properly closes SSH client for remote connections"""
        system_info = SystemInfo(
            name="test_system",
            location=SystemLocation.REMOTE,
        )
        manager = InBandConnectionManager(system_info=system_info)

        # Mock a RemoteShell with a client
        mock_client = MagicMock()
        mock_remote_shell = MagicMock(spec=RemoteShell)
        mock_remote_shell.client = mock_client

        manager.connection = mock_remote_shell

        manager.disconnect()

        # Verify client.close() was called
        mock_client.close.assert_called_once()
        # Verify connection was cleared by parent class
        self.assertIsNone(manager.connection)


class TestRedfishConnectionManagerDisconnect(unittest.TestCase):
    """Test suite for RedfishConnectionManager disconnect behavior"""

    def test_disconnect_closes_redfish_connection(self):
        """Test that disconnect properly closes Redfish connection"""
        system_info = SystemInfo(
            name="test_system",
            location=SystemLocation.REMOTE,
        )

        # Create manager without actual connection
        manager = RedfishConnectionManager(system_info=system_info)

        # Mock the connection with a close method
        mock_connection = MagicMock(spec=RedfishConnection)

        manager.connection = mock_connection

        manager.disconnect()

        # Verify connection.close() was called
        mock_connection.close.assert_called_once()
        # Verify connection was cleared by parent class
        self.assertIsNone(manager.connection)


class TestConnectionArgsModelClassVar(unittest.TestCase):
    """CONNECTION_ARGS_MODEL classvar drives dict -> model conversion of connection_args."""

    def setUp(self):
        self.system_info = SystemInfo(name="test_system", location=SystemLocation.REMOTE)

    def test_subclasses_declare_expected_models(self):
        expected = {
            InBandConnectionManager: SSHConnectionParams,
            RedfishConnectionManager: RedfishConnectionParams,
            RedfishSshProxyConnectionManager: RedfishSshProxyConnectionParams,
            AmcRedfishSshProxyConnectionManager: RedfishSshProxyConnectionParams,
            OobSshConnectionManager: RedfishConnectionParams,
        }
        for manager_cls, model in expected.items():
            with self.subTest(manager=manager_cls.__name__):
                self.assertIs(manager_cls.CONNECTION_ARGS_MODEL, model)

    def test_classvar_not_set_on_instance(self):
        manager = InBandConnectionManager(system_info=self.system_info)
        self.assertNotIn("CONNECTION_ARGS_MODEL", vars(manager))

    def test_dict_args_converted_to_model(self):
        manager = InBandConnectionManager(
            system_info=self.system_info,
            connection_args={"hostname": "host1", "username": "user1"},
        )
        self.assertIsInstance(manager.connection_args, SSHConnectionParams)
        self.assertEqual(manager.connection_args.hostname, "host1")
        self.assertEqual(manager.connection_args.username, "user1")

    def test_redfish_dict_args_converted_to_model(self):
        manager = RedfishConnectionManager(
            system_info=self.system_info,
            connection_args={"host": "bmc1", "username": "admin"},
        )
        self.assertIsInstance(manager.connection_args, RedfishConnectionParams)
        self.assertEqual(manager.connection_args.host, "bmc1")

    def test_oob_ssh_dict_args_converted_to_model(self):
        manager = OobSshConnectionManager(
            system_info=self.system_info,
            connection_args={"host": "bmc1", "username": "admin"},
        )
        self.assertIsInstance(manager.connection_args, RedfishConnectionParams)

    def test_ssh_proxy_dict_args_converted_to_model(self):
        manager = RedfishSshProxyConnectionManager(
            system_info=self.system_info,
            connection_args={"host": "", "ssh": {"hostname": "", "username": ""}, "max_workers": 2},
        )
        self.assertIsInstance(manager.connection_args, RedfishSshProxyConnectionParams)
        self.assertEqual(manager.connection_args.max_workers, 2)

    def test_amc_ssh_proxy_dict_args_converted_to_model(self):
        manager = AmcRedfishSshProxyConnectionManager(
            system_info=self.system_info,
            connection_args={"host": "", "ssh": {"hostname": "", "username": ""}, "max_workers": 2},
        )
        self.assertIsInstance(manager, RedfishSshProxyConnectionManager)
        self.assertIsInstance(manager.connection_args, RedfishSshProxyConnectionParams)
        self.assertEqual(manager.connection_args.max_workers, 2)

    def test_amc_ssh_proxy_registered_under_its_own_name(self):
        connection_managers = default_registry().connection_managers
        self.assertIs(
            connection_managers["AmcRedfishSshProxyConnectionManager"],
            AmcRedfishSshProxyConnectionManager,
        )
        self.assertIs(
            connection_managers["RedfishSshProxyConnectionManager"],
            RedfishSshProxyConnectionManager,
        )

    def test_model_instance_passed_through_unchanged(self):
        params = SSHConnectionParams(hostname="host1", username="user1")
        manager = InBandConnectionManager(system_info=self.system_info, connection_args=params)
        self.assertIs(manager.connection_args, params)

    def test_none_args_stay_none(self):
        manager = InBandConnectionManager(system_info=self.system_info)
        self.assertIsNone(manager.connection_args)

    def test_custom_subclass_classvar_is_used(self):
        class CustomManager(ConnectionManager[DummyConnection, SSHConnectionParams]):
            CONNECTION_ARGS_MODEL = SSHConnectionParams

            def connect(self) -> TaskResult:
                return self.result

        manager = CustomManager(
            system_info=self.system_info,
            connection_args={"hostname": "h", "username": "u"},
        )
        self.assertIsInstance(manager.connection_args, SSHConnectionParams)

    def test_invalid_dict_args_raise_validation_error(self):
        with self.assertRaises(ValueError):
            InBandConnectionManager(system_info=self.system_info, connection_args={"port": 22})


class TestConnectionManagerAnnotations(unittest.TestCase):
    """Type annotations on the base connection manager must be resolvable."""

    def test_init_type_hints_are_resolvable(self):
        """get_type_hints must work on ConnectionManager.__init__ for introspection tooling"""
        import typing

        hints = typing.get_type_hints(ConnectionManager.__init__)

        self.assertIn("task_result_hooks", hints)


MASK = "**********"
SENTINEL = "sentinel-secret"
CONNECTION_ALL = Path(__file__).resolve().parents[3] / "examples" / "connection_all.json"

# (manager, path) of every secret in examples/connection_all.json
EXAMPLE_SECRET_PATHS = {
    ("RedfishConnectionManager", ("password",)),
    ("RedfishConnectionManager", ("targets", 0, "password")),
    ("RedfishConnectionManager", ("targets", 1, "password")),
    ("RedfishSshProxyConnectionManager", ("targets", 0, "ssh", "password")),
    ("RedfishSshProxyConnectionManager", ("targets", 1, "ssh", "password")),
    ("AmcInBandConnectionManager", ("bmc_ssh", "password")),
    ("AmcInBandConnectionManager", ("amc_password",)),
    ("OobRestConnectionManager", ("password",)),
}


def _lookup(value: Any, path: tuple) -> Any:
    for part in path:
        value = value[part]
    return value


def _assert_input_values_kept(original: Any, scrubbed: Any, path: tuple, secrets: set) -> None:
    """Every value set in the example file is kept in the JSON dump, except the secret paths."""
    if path in secrets:
        return
    if isinstance(original, dict):
        for key, value in original.items():
            _assert_input_values_kept(value, scrubbed[key], path + (key,), secrets)
    elif isinstance(original, list):
        assert len(scrubbed) == len(original), path
        for idx, value in enumerate(original):
            _assert_input_values_kept(value, scrubbed[idx], path + (idx,), secrets)
    else:
        assert scrubbed == original, f"{path}: {scrubbed!r} != {original!r}"


def test_example_connection_config_json_dump_masks_secrets():
    with open(CONNECTION_ALL, encoding="utf-8") as f:
        example = json.load(f)
    original = copy.deepcopy(example)
    managers = default_registry().connection_managers

    scrubbed = {
        name: managers[name].CONNECTION_ARGS_MODEL.model_validate(cfg).model_dump(mode="json")
        for name, cfg in example.items()
    }

    assert "placeholder" not in json.dumps(scrubbed)
    for manager, path in EXAMPLE_SECRET_PATHS:
        assert _lookup(scrubbed[manager], path) == MASK, (manager, path)
    for name, cfg in original.items():
        secrets = {path for manager, path in EXAMPLE_SECRET_PATHS if manager == name}
        if name == "OobRestConnectionManager":
            # login_payload_extra is Sensitive: the whole value is masked
            secrets.add(("login_payload_extra",))
        _assert_input_values_kept(cfg, scrubbed[name], (), secrets)
    assert scrubbed["OobRestConnectionManager"]["login_payload_extra"] == MASK
    assert scrubbed["InBandConnectionManager"]["key_filename"] == "/path/to/private/key"
    assert example == original


def _ssh_kwargs() -> dict:
    return {
        "hostname": "bmc.example.com",
        "username": "admin",
        "password": SENTINEL,
        "pkey": MagicMock(spec=PKey),
    }


# A minimal instance per connection args model, with every secret field (nested ones too) set
MINIMAL_ARGS_FACTORIES = {
    SSHConnectionParams: lambda: SSHConnectionParams(**_ssh_kwargs()),
    RedfishConnectionParams: lambda: RedfishConnectionParams(
        host="bmc.example.com",
        password=SecretStr(SENTINEL),
        targets=[RedfishConnectionParams(host="bmc-b.example.com", password=SecretStr(SENTINEL))],
    ),
    RedfishSshProxyConnectionParams: lambda: RedfishSshProxyConnectionParams(
        targets=[
            RedfishSshProxyConnectionParams(
                host="test_host", ssh=SSHConnectionParams(**_ssh_kwargs())
            )
        ]
    ),
    AmcInBandConnectionParams: lambda: AmcInBandConnectionParams(
        bmc_ssh=SSHConnectionParams(**_ssh_kwargs()),
        amc_username="admin",
        amc_password=SecretStr(SENTINEL),
    ),
    OobRestConnectionParams: lambda: OobRestConnectionParams(
        host="controller.example.com",
        username="admin",
        password=SecretStr(SENTINEL),
        login_payload_extra={"tenant": SENTINEL},
    ),
}


def _has_secret(annotation: Any) -> bool:
    if isinstance(annotation, type) and issubclass(annotation, SecretStr):
        return True
    return (
        any(_has_secret(arg) for arg in get_args(annotation)) if get_origin(annotation) else False
    )


def _assert_secret_fields_masked(model: BaseModel, scrubbed: Any, path: str) -> None:
    """Walk the model and its JSON-mode dump together.

    Every SecretStr field that is set must be masked.
    """
    for name, field in type(model).model_fields.items():
        value = getattr(model, name)
        if value is None:
            continue
        if _has_secret(field.annotation) and isinstance(value, SecretStr):
            assert scrubbed[name] == MASK, f"{path}.{name}"
        elif isinstance(value, BaseModel):
            _assert_secret_fields_masked(value, scrubbed[name], f"{path}.{name}")
        elif isinstance(value, list):
            for idx, item in enumerate(value):
                if isinstance(item, BaseModel):
                    _assert_secret_fields_masked(item, scrubbed[name][idx], f"{path}.{name}[{idx}]")


def test_every_registered_connection_args_model_json_dump_masks_secrets():
    checked = set()
    for name, manager in default_registry().connection_managers.items():
        model_cls = getattr(manager, "CONNECTION_ARGS_MODEL", None)
        if model_cls is None:
            continue
        assert (
            model_cls in MINIMAL_ARGS_FACTORIES
        ), f"{name}: add a minimal {model_cls.__name__} to MINIMAL_ARGS_FACTORIES"
        model = MINIMAL_ARGS_FACTORIES[model_cls]()
        assert isinstance(model, ConnectionParams), name

        scrubbed = model.model_dump(mode="json")

        assert isinstance(scrubbed, dict)
        dumped = json.dumps(scrubbed)
        assert SENTINEL not in dumped, f"{name}: secret leaked in {dumped}"
        _assert_secret_fields_masked(model, scrubbed, model_cls.__name__)
        checked.add(model_cls)
    assert checked


def test_registered_connection_args_models_subclass_connection_params():
    # The five params classes are imported at the top of this module from their original
    # module paths, which keeps those import paths covered.
    for model_cls in (
        SSHConnectionParams,
        RedfishConnectionParams,
        RedfishSshProxyConnectionParams,
        AmcInBandConnectionParams,
        OobRestConnectionParams,
    ):
        assert issubclass(model_cls, ConnectionParams), model_cls
        assert issubclass(model_cls, BaseModel), model_cls

    checked = 0
    for name, manager in default_registry().connection_managers.items():
        model_cls = getattr(manager, "CONNECTION_ARGS_MODEL", None)
        if model_cls is None:
            continue
        assert issubclass(model_cls, ConnectionParams), name
        assert issubclass(model_cls, BaseModel), name
        checked += 1
    assert checked > 0


if __name__ == "__main__":
    unittest.main()

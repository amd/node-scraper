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
import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from paramiko import PKey, RSAKey
from pydantic import ValidationError

from nodescraper.connection.inband.sshparams import SSHConnectionParams
from nodescraper.connection.redfish.ssh_proxy_params import (
    RedfishSshProxyConnectionParams,
)

MASK = "**********"
SENTINEL = "sentinel-secret"


def test_json_dump_masks_password_and_pkey():
    pkey = MagicMock(spec=PKey)
    params = SSHConnectionParams(
        hostname="test_host",
        username="test_user",
        password=SENTINEL,
        pkey=pkey,
        key_filename="/path/to/key",
        port=2222,
    )

    scrubbed = params.model_dump(mode="json")

    assert scrubbed == {
        "hostname": "test_host",
        "username": "test_user",
        "password": MASK,
        "pkey": MASK,
        "key_filename": "/path/to/key",
        "port": 2222,
        "allow_unknown_hosts": False,
    }
    assert SENTINEL not in json.dumps(scrubbed)
    # the model itself keeps the real values
    assert params.password.get_secret_value() == SENTINEL
    # pkey stays the real key object in python mode (backwards compatible)
    assert params.pkey is pkey
    assert params.model_dump()["pkey"] is pkey


def test_json_dump_keeps_unset_secrets_as_none():
    scrubbed = SSHConnectionParams(hostname="test_host", username="test_user").model_dump(
        mode="json"
    )

    assert scrubbed["password"] is None
    assert scrubbed["pkey"] is None
    assert scrubbed["port"] == 22
    json.dumps(scrubbed)


def test_pkey_masked_when_nested_in_ssh_proxy_params():
    ssh = SSHConnectionParams(
        hostname="bmc.example.com",
        username="admin",
        password=SENTINEL,
        pkey=MagicMock(spec=PKey),
    )
    params = RedfishSshProxyConnectionParams(
        targets=[
            RedfishSshProxyConnectionParams(target_key="node-a", host="test_host", ssh=ssh),
            RedfishSshProxyConnectionParams(
                target_key="node-b",
                host="test_host",
                ssh=SSHConnectionParams(hostname="bmc-b.example.com", username="admin"),
            ),
        ]
    )

    scrubbed = params.model_dump(mode="json")

    dumped = json.dumps(scrubbed)
    assert SENTINEL not in dumped
    first_ssh = scrubbed["targets"][0]["ssh"]
    assert first_ssh["password"] == MASK
    assert first_ssh["pkey"] == MASK
    assert first_ssh["hostname"] == "bmc.example.com"
    second_ssh = scrubbed["targets"][1]["ssh"]
    assert second_ssh["password"] is None
    assert second_ssh["pkey"] is None


# Keys are generated at runtime only; no key material is stored in the repo.
KEY_PASSWORD = "placeholder-passphrase"


@pytest.fixture(scope="module")
def rsa_key() -> RSAKey:
    return RSAKey.generate(2048)


@pytest.fixture(scope="module")
def key_dir(tmp_path_factory, rsa_key) -> Path:
    directory = tmp_path_factory.mktemp("ssh_keys")
    rsa_key.write_private_key_file(str(directory / "id_test"))
    rsa_key.write_private_key_file(str(directory / "id_encrypted"), password=KEY_PASSWORD)
    return directory


@pytest.fixture(scope="module")
def pem_text(rsa_key) -> str:
    buffer = io.StringIO()
    rsa_key.write_private_key(buffer)
    return buffer.getvalue()


def _params(pkey) -> SSHConnectionParams:
    return SSHConnectionParams(hostname="test_host", username="test_user", pkey=pkey)


def test_pkey_loaded_from_path(key_dir, rsa_key):
    params = _params(str(key_dir / "id_test"))

    assert isinstance(params.pkey, PKey)
    assert params.pkey.get_fingerprint() == rsa_key.get_fingerprint()


def test_pkey_loaded_from_home_relative_path(key_dir, rsa_key, monkeypatch):
    monkeypatch.setenv("HOME", str(key_dir))

    params = _params("~/id_test")

    assert isinstance(params.pkey, PKey)
    assert params.pkey.get_fingerprint() == rsa_key.get_fingerprint()


def test_pkey_loaded_from_pem_text(pem_text, rsa_key):
    params = _params(pem_text)

    assert isinstance(params.pkey, PKey)
    assert params.pkey.get_fingerprint() == rsa_key.get_fingerprint()


def test_pkey_instance_returned_unchanged(rsa_key):
    assert _params(rsa_key).pkey is rsa_key


def test_encrypted_key_file_rejected_with_key_filename_hint(key_dir):
    with pytest.raises(ValidationError) as excinfo:
        _params(str(key_dir / "id_encrypted"))

    assert "key_filename" in str(excinfo.value)


def test_encrypted_pem_text_rejected_without_echoing_it(rsa_key):
    buffer = io.StringIO()
    rsa_key.write_private_key(buffer, password=KEY_PASSWORD)
    encrypted_pem = buffer.getvalue()

    with pytest.raises(ValidationError) as excinfo:
        _params(encrypted_pem)

    message = str(excinfo.value)
    assert "key_filename" in message
    assert _pem_body(encrypted_pem) not in message
    assert "input_value" not in message


def test_encrypted_pkey_loaded_from_dict_with_password(key_dir, rsa_key):
    params = _params({"pkey": str(key_dir / "id_encrypted"), "password": KEY_PASSWORD})

    assert params.pkey.get_fingerprint() == rsa_key.get_fingerprint()
    assert params.model_dump(mode="json")["pkey"] == MASK


def test_pkey_dict_with_wrong_password_rejected(key_dir):
    with pytest.raises(ValidationError) as excinfo:
        _params({"pkey": str(key_dir / "id_encrypted"), "password": "wrong-passphrase"})

    assert "wrong-passphrase" not in str(excinfo.value)


def test_missing_key_path_rejected_naming_the_path(tmp_path):
    missing = tmp_path / "no_such_key"

    with pytest.raises(ValidationError) as excinfo:
        _params(str(missing))

    assert str(missing) in str(excinfo.value)


def test_non_pem_garbage_text_treated_as_path():
    with pytest.raises(ValidationError) as excinfo:
        _params("not-a-key-or-a-path")

    assert "not-a-key-or-a-path" in str(excinfo.value)
    assert "could not be read" in str(excinfo.value)


def _pem_body(pem: str) -> str:
    """The base64 body of PEM text, without its BEGIN/END lines."""
    return "\n".join(line for line in pem.strip().splitlines() if not line.startswith("-----"))


def test_pem_looking_garbage_rejected_without_echoing_it(pem_text):
    lines = pem_text.strip().splitlines()
    # real BEGIN/END lines from the generated key around a body that is not a key
    garbage_body = "c2VudGluZWwtc2VjcmV0LW5vdC1hLWtleQ=="
    garbage_pem = "\n".join([lines[0], garbage_body, lines[-1]]) + "\n"

    with pytest.raises(ValidationError) as excinfo:
        _params(garbage_pem)

    message = str(excinfo.value)
    assert garbage_body not in message
    assert "input_value" not in message
    assert "could not be loaded as a private key" in message


def test_pem_text_never_echoed_on_other_validation_errors(pem_text):
    # a valid pkey next to an invalid field: the error must not echo the key either
    with pytest.raises(ValidationError) as excinfo:
        SSHConnectionParams(hostname="test_host", username="test_user", pkey=pem_text, port=0)

    message = str(excinfo.value)
    assert _pem_body(pem_text) not in message
    assert "input_value" not in message


def test_non_str_pkey_rejected():
    with pytest.raises(ValidationError) as excinfo:
        _params(1234)

    assert "pkey must be a paramiko PKey" in str(excinfo.value)


def test_pkey_from_path_masked_in_json_and_real_in_python_mode(key_dir, rsa_key):
    params = _params(str(key_dir / "id_test"))

    assert params.model_dump(mode="json")["pkey"] == MASK
    assert isinstance(params.pkey, PKey)
    assert params.model_dump()["pkey"] is params.pkey
    assert params.pkey.get_fingerprint() == rsa_key.get_fingerprint()

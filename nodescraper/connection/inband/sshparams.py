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
import io
from pathlib import Path
from typing import Annotated, Any, Optional, Union

from paramiko import ECDSAKey, Ed25519Key, PasswordRequiredException, PKey, RSAKey
from pydantic import ConfigDict, Field, SecretStr, field_validator
from pydantic.networks import IPvAnyAddress

from nodescraper.models.connectionparams import ConnectionParams
from nodescraper.models.sensitive import Sensitive

_ENCRYPTED_PKEY_MESSAGE = (
    'pkey is an encrypted private key; give it as {"pkey": ..., "password": ...} '
    "or use key_filename"
)


class SSHConnectionParams(ConnectionParams):
    """Class which holds info for an SSH connection"""

    # hide_input_in_errors keeps a PEM pkey (or any other input) out of ValidationError text
    model_config = ConfigDict(arbitrary_types_allowed=True, hide_input_in_errors=True)

    hostname: Union[IPvAnyAddress, str]
    username: str
    password: Optional[SecretStr] = None
    pkey: Optional[Sensitive[PKey]] = None
    key_filename: Optional[str] = None
    port: Annotated[int, Field(strict=True, gt=0, le=65535)] = 22
    allow_unknown_hosts: bool = Field(
        default=False,
        description="Accept SSH host keys not present in known_hosts (logs a warning instead of failing).",
    )

    @field_validator("pkey", mode="before")
    @classmethod
    def _load_pkey(cls, value: Any) -> Optional[PKey]:
        """Load pkey from a JSON-friendly value.

        Accepts a paramiko ``PKey`` (returned unchanged), PEM private key text (a str starting
        with "-----BEGIN"), a path to a private key file, or a dict
        ``{"pkey": <PEM text or path>, "password": <passphrase>}`` for an encrypted key. Error
        messages never include the key text, the passphrase or paramiko's own exception text.

        Args:
            value: The raw pkey value.

        Raises:
            ValueError: If value is of another type, or cannot be loaded as a private key.

        Returns:
            Optional[PKey]: The loaded key, or None.
        """
        if value is None or isinstance(value, PKey):
            return value
        password: Optional[str] = None
        if isinstance(value, dict):
            if set(value) - {"pkey", "password"} or not isinstance(value.get("pkey"), str):
                raise ValueError('pkey dict must be {"pkey": <PEM text or path>, "password": ...}')
            password = value.get("password")
            if password is not None and not isinstance(password, str):
                raise ValueError("pkey password must be a string")
            value = value["pkey"]
        if not isinstance(value, str):
            raise ValueError(
                "pkey must be a paramiko PKey, a path to a private key file, "
                'PEM private key text, or {"pkey": ..., "password": ...}'
            )
        if value.strip().startswith("-----BEGIN"):
            return cls._load_pem_pkey(value, password)
        path = Path(value).expanduser()
        if password:
            # PKey.from_path needs the passphrase as bytes but its type stubs declare str; the key
            # classes take a str passphrase, so read the file and use the text loader instead
            try:
                text = path.read_text()
            except (OSError, UnicodeDecodeError) as e:
                raise ValueError(
                    f"pkey file {path} could not be read ({type(e).__name__})"
                ) from None
            return cls._load_pem_pkey(text, password)
        try:
            return PKey.from_path(path)
        except PasswordRequiredException:
            raise ValueError(_ENCRYPTED_PKEY_MESSAGE) from None
        except TypeError as e:
            # from_path loads through cryptography, which raises TypeError for an encrypted key
            if "password" in str(e).lower():
                raise ValueError(_ENCRYPTED_PKEY_MESSAGE) from None
            raise ValueError(
                f"pkey could not be loaded as a private key ({type(e).__name__})"
            ) from None
        except OSError as e:
            raise ValueError(f"pkey file {path} could not be read ({type(e).__name__})") from None
        except Exception as e:
            raise ValueError(
                f"pkey could not be loaded as a private key ({type(e).__name__})"
            ) from None

    @staticmethod
    def _load_pem_pkey(text: str, password: Optional[str] = None) -> PKey:
        """Load PEM private key text, trying RSA, ECDSA and Ed25519 in that order.

        Args:
            text: PEM private key text.
            password: Passphrase for an encrypted key.

        Raises:
            ValueError: If the key is encrypted or no key type can parse it.

        Returns:
            PKey: The first key type that parses the text.
        """
        last_error: Optional[Exception] = None
        for key_cls in (RSAKey, ECDSAKey, Ed25519Key):
            try:
                return key_cls.from_private_key(io.StringIO(text.strip()), password=password)
            except PasswordRequiredException:
                raise ValueError(_ENCRYPTED_PKEY_MESSAGE) from None
            except Exception as e:
                # Wrong key type for this class; the next one may parse it
                last_error = e
        raise ValueError(
            f"pkey could not be loaded as a private key ({type(last_error).__name__})"
        ) from None

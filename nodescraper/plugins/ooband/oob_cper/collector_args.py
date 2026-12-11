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
"""Collection arguments for OOB CPER collection from the BMC and the AMC behind it."""
from __future__ import annotations

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator

from nodescraper.connection.oob_ssh.amc_params import DEFAULT_AMC_HOST
from nodescraper.models import CollectorArgs

from .oob_cper_data import CperController, is_safe_folder_name

DEFAULT_AMC_USERNAME = "root"
DTB_SOURCE_NAME = "DTB_CPERs"
DEFAULT_AMC_PASSWORD = "0penBmc"


class CperSourceSpec(BaseModel):
    """One remote directory that holds CPER files."""

    name: str = Field(
        description="Folder name for this source in the log directory (cpers/<controller>/<name>/)."
    )
    controller: CperController = Field(
        description="Controller that holds the directory: BMC (direct SSH) or AMC (SSH through the BMC)."
    )
    path: str = Field(description="Absolute directory path on the controller.")
    fallback_paths: list[str] = Field(
        default_factory=list,
        description=(
            "Older absolute directory paths, tried in order when path is missing or holds no "
            "files to collect. For firmware that moved its CPER store."
        ),
    )

    @field_validator("name", "path", mode="before")
    @classmethod
    def _strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("fallback_paths", mode="before")
    @classmethod
    def _strip_paths(cls, value: object) -> object:
        if isinstance(value, list):
            return [item.strip() if isinstance(item, str) else item for item in value]
        return value

    @model_validator(mode="after")
    def _validate(self) -> "CperSourceSpec":
        if not is_safe_folder_name(self.name):
            raise ValueError("name must be a non-empty folder name without path separators")
        if not self.path.startswith("/"):
            raise ValueError("path must be an absolute path")
        if any(not p.startswith("/") for p in self.fallback_paths):
            raise ValueError("fallback_paths must be absolute paths")
        tried = [p.rstrip("/") or "/" for p in self.search_paths]
        if len(set(tried)) != len(tried):
            raise ValueError("path and fallback_paths must not repeat a directory")
        return self

    @property
    def search_paths(self) -> list[str]:
        """The main path followed by the fallback paths, in the order they are tried."""
        return [self.path, *self.fallback_paths]


def default_cper_sources() -> list[CperSourceSpec]:
    """CPER locations collected by oob_query (DTB tracelog CPERs are not included)."""
    return [
        CperSourceSpec(name="CPU_CPERs", controller="BMC", path="/var/lib/amd-bmc-ras"),
        # Newer BMC firmware stores NIC CPERs received over PLDM in /var/lib/pldm-cper. Older
        # firmware used /var/cper.
        CperSourceSpec(
            name="NIC_CPERs",
            controller="BMC",
            path="/var/lib/pldm-cper",
            fallback_paths=["/var/cper"],
        ),
        # AMC moved its CPER store between PLDM bundles; both are checked, whichever exists is used.
        CperSourceSpec(
            name="amd-amc-ras_var_lib", controller="AMC", path="/var/lib/amd-amc-ras"
        ),  # PLDM_BUNDLE <= 26.11
        CperSourceSpec(
            name="amd-amc-ras_run_initramfs",
            controller="AMC",
            path="/run/initramfs/cper/amd-amc-ras",
        ),  # PLDM_BUNDLE >= 26.12
    ]


class OobCperCollectorArgs(CollectorArgs):
    """Arguments for OobCperCollector."""

    sources: list[CperSourceSpec] = Field(
        default_factory=default_cper_sources,
        description=(
            "Directories to copy CPERs from. Defaults: BMC /var/lib/amd-bmc-ras (CPU_CPERs), "
            "BMC /var/lib/pldm-cper falling back to /var/cper (NIC_CPERs), AMC "
            "/var/lib/amd-amc-ras and AMC /run/initramfs/cper/amd-amc-ras."
        ),
    )
    cper_files_only: bool = Field(
        default=True,
        description="Copy only *.cper files. When false, every regular file under each source is copied.",
    )
    amc_host: str = Field(
        default=DEFAULT_AMC_HOST,
        description="AMC address as seen from the BMC (internal USB network).",
    )
    amc_port: int = Field(default=22, ge=1, le=65535, description="AMC SSH port.")
    amc_username: str = Field(default=DEFAULT_AMC_USERNAME, description="AMC SSH username.")
    amc_password: SecretStr = Field(
        default=SecretStr(DEFAULT_AMC_PASSWORD),
        description="AMC SSH password. Defaults to the OpenBMC factory default.",
    )
    amc_connect_timeout: int = Field(
        default=15,
        ge=1,
        le=300,
        description="Seconds to wait for the BMC to open the tunnel to the AMC.",
    )
    verify_amc_host_key: bool = Field(
        default=False,
        description=(
            "Require the AMC host key to be in known_hosts. Off by default because every AMC uses "
            "the same internal address and is only reachable through the already-authenticated BMC."
        ),
    )
    sudo: bool = Field(
        default=False,
        description=(
            "Run BMC listing commands with sudo, and fall back to 'sudo base64' when SFTP cannot "
            "read a file. For BMC logins that are not root."
        ),
    )
    collect_dtb_cpers: bool = Field(
        default=False,
        description=(
            "Generate and collect DTB (debug trace buffer) CPERs from the AMC. Off by default "
            "because, unlike the other sources, this runs a firmware script on the AMC "
            "(tbai-dbus-interface-test.sh SOC_<n>_ALL) and waits for it to write a new file to "
            "/var/lib/amd-dts. Needs AMC firmware with DTB CPER support and powered GPUs. "
            "Requires system_interaction_level >= INTERACTIVE."
        ),
    )
    dtb_socs: list[int] = Field(
        default_factory=lambda: [0, 1, 2, 3],
        description="SOC indexes to generate a DTB CPER for when collect_dtb_cpers is true.",
    )
    dtb_poll_timeout: int = Field(
        default=60,
        ge=1,
        le=600,
        description="Seconds to wait for each SOC's DTB CPER file to appear on the AMC.",
    )
    dtb_remove_after_collect: bool = Field(
        default=True,
        description=(
            "Delete each DTB CPER from the AMC once it has been copied, so repeated runs do not "
            "fill /var/lib/amd-dts. Only files generated by this run are deleted."
        ),
    )
    timeout: int = Field(default=120, ge=1, description="Per-command timeout in seconds.")

    @model_validator(mode="after")
    def _validate_unique_sources(self) -> "OobCperCollectorArgs":
        seen: set[tuple[str, str]] = set()
        for source in self.sources:
            key = (source.controller, source.name)
            if key in seen:
                raise ValueError(f"Duplicate source name {source.name!r} for {source.controller}")
            seen.add(key)
        if self.collect_dtb_cpers and ("AMC", DTB_SOURCE_NAME) in seen:
            raise ValueError(
                f"Source name {DTB_SOURCE_NAME!r} on the AMC is reserved when collect_dtb_cpers is true"
            )
        if any(n < 0 for n in self.dtb_socs) or len(set(self.dtb_socs)) != len(self.dtb_socs):
            raise ValueError("dtb_socs must be unique, non-negative SOC indexes")
        return self

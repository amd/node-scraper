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
"""Data model for CPER files collected from the BMC and AMC."""
from __future__ import annotations

import os
from pathlib import PurePosixPath
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field, PrivateAttr, field_validator

from nodescraper.models import DataModel

CPER_LOG_DIR = "cpers"
MANIFEST_FILENAME = "oobcperdatamodel.json"

SourceStatus = Literal["collected", "empty", "missing", "error", "skipped"]
CperController = Literal["BMC", "AMC"]


def is_safe_folder_name(name: str) -> bool:
    """True when ``name`` is a single path component that cannot leave its parent directory."""
    return bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name


def _safe_parts(relative_path: str) -> list[str]:
    """Split a remote relative path into parts that cannot escape the log directory."""
    return [p for p in PurePosixPath(relative_path).parts if p not in ("/", ".", "..", "")]


class CperSourceResult(BaseModel):
    """Outcome of collecting one source directory."""

    name: str
    controller: str
    path: str = Field(description="Directory the result describes: the one collected from, if any.")
    status: SourceStatus
    file_count: int = 0
    cper_count: int = 0
    error: Optional[str] = None
    paths_tried: list[str] = Field(
        default_factory=list,
        description="Every directory checked for this source, in order, including fallbacks.",
    )


class CollectedCperFile(BaseModel):
    """One file copied from a controller. Contents are stored as files, not in the JSON manifest."""

    # controller and source become directory names under the log folder (see log_relpath). They
    # are validated because a manifest loaded with import_model can contain any value.
    controller: CperController
    source: str
    remote_path: str
    relative_path: str = Field(description="Path relative to the source directory.")
    size_bytes: int = 0
    contents: bytes = Field(default=b"", exclude=True, repr=False)

    @field_validator("source")
    @classmethod
    def _validate_source(cls, value: str) -> str:
        if not is_safe_folder_name(value):
            raise ValueError("source must be a single folder name without path separators")
        return value

    @property
    def is_cper(self) -> bool:
        return self.remote_path.lower().endswith(".cper")

    @property
    def log_relpath(self) -> str:
        """Location inside the collector log directory, e.g. cpers/BMC/CPU_CPERs/x.cper."""
        return "/".join(
            [CPER_LOG_DIR, self.controller, self.source, *_safe_parts(self.relative_path)]
        )


class OobCperDataModel(DataModel):
    """CPER files collected out-of-band, grouped by controller and source directory."""

    sources: list[CperSourceResult] = Field(default_factory=list)
    files: list[CollectedCperFile] = Field(default_factory=list)

    # Set once the file contents have been written, so the analyzer's log hook
    # (which logs the same model instance again) does not store a second copy.
    _contents_logged: bool = PrivateAttr(default=False)

    @property
    def cper_files(self) -> list[CollectedCperFile]:
        return [f for f in self.files if f.is_cper]

    def log_model(self, log_path: str) -> None:
        """Write each file to cpers/<controller>/<source>/... and a JSON manifest without contents.

        File contents are written only the first time this instance is logged (normally the
        collector's log directory); later calls write just the manifest.
        """
        if not self._contents_logged:
            for item in self.files:
                write_path = os.path.join(log_path, *item.log_relpath.split("/"))
                os.makedirs(os.path.dirname(write_path), exist_ok=True)
                with open(write_path, "wb") as handle:
                    handle.write(item.contents)
            self._contents_logged = True

        with open(os.path.join(log_path, MANIFEST_FILENAME), "w", encoding="utf-8") as handle:
            handle.write(self.model_dump_json(indent=2))

    def load_contents(self, base_dir: str) -> None:
        """Fill file contents from a directory previously written by log_model."""
        for item in self.files:
            file_path = os.path.join(base_dir, *item.log_relpath.split("/"))
            if os.path.isfile(file_path):
                with open(file_path, "rb") as handle:
                    item.contents = handle.read()

    @classmethod
    def import_model(cls, model_input: Union[dict[str, Any], str]) -> "OobCperDataModel":
        """Load from a dict, a collector log directory, or the manifest JSON next to cpers/."""
        if isinstance(model_input, str):
            if os.path.isdir(model_input):
                return cls.build_from_folder(model_input)
            if model_input.lower().endswith(".json") and os.path.isfile(model_input):
                with open(model_input, "r", encoding="utf-8") as handle:
                    model = cls.model_validate_json(handle.read())
                model.load_contents(os.path.dirname(os.path.abspath(model_input)))
                return model
        return super().import_model(model_input)

    @classmethod
    def build_from_folder(cls, folder_path: str) -> "OobCperDataModel":
        manifest = os.path.join(folder_path, MANIFEST_FILENAME)
        if not os.path.isfile(manifest):
            raise FileNotFoundError(f"{MANIFEST_FILENAME} not found in {folder_path}")
        return cls.import_model(manifest)

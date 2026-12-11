# Copyright (C) 2025 Advanced Micro Devices, Inc.

from __future__ import annotations

from typing import Optional

import pytest
from pydantic import SecretStr

from nodescraper.models.collectorargs import CollectorArgs


class MyCollectorArgs(CollectorArgs):
    opt_arg: Optional[str] = None
    set_arg: Optional[str] = None


def test_collector_args_forbids_extra():
    """Baseline: extra="forbid" from model_config is honored."""
    with pytest.raises(ValueError):
        MyCollectorArgs(not_a_field=1)


def test_collector_args_dumps_none():
    """model_config declares should serialize all args."""
    args = MyCollectorArgs(set_arg="abc")
    assert args.model_dump() == {
        "html_view": False,
        "set_arg": "abc",
        "opt_arg": None,
    }


class SecretCollectorArgs(CollectorArgs):
    host: str = "test_host"
    token: Optional[SecretStr] = None


def test_collector_args_json_dump_keeps_values():
    args = MyCollectorArgs(set_arg="abc")
    assert args.model_dump(mode="json") == {"html_view": False, "set_arg": "abc", "opt_arg": None}


def test_collector_args_json_dump_masks_secret_fields():
    args = SecretCollectorArgs(token="sentinel-secret")

    scrubbed = args.model_dump(mode="json")

    assert scrubbed == {"html_view": False, "host": "test_host", "token": "**********"}
    assert args.token is not None and args.token.get_secret_value() == "sentinel-secret"


def test_collector_args_json_dump_keeps_unset_secret_as_none():
    assert SecretCollectorArgs().model_dump(mode="json")["token"] is None

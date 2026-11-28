# Copyright (C) 2026 Advanced Micro Devices, Inc.

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[3] / ".github" / "scripts" / "plugin_convention_warnings.py"
)
_spec = importlib.util.spec_from_file_location("plugin_convention_warnings", _SCRIPT)
assert _spec is not None and _spec.loader is not None
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)


def _findings(body: str, params: str = "self, args, url", async_def: bool = False) -> list[str]:
    kind = "async def" if async_def else "def"
    src = f"class FooCollector:\n    {kind} run({params}):\n" + "".join(
        f"        {line}\n" for line in body.strip().splitlines()
    )
    return checker._check_shell_quoting(Path("foo_collector.py"), ast.parse(src), src.splitlines())


def _previews(body: str, params: str = "self, args, url", async_def: bool = False) -> list[str]:
    previews = []
    for finding in _findings(body, params, async_def):
        marker = "user-controlled value "
        start = finding.index(marker) + len(marker)
        end = finding.index(" in shell command")
        previews.append(finding[start:end])
    return previews


@pytest.mark.parametrize(
    "body",
    [
        "self._run_sut_cmd(f'{self.CMD_PING} {url} -c 1')",
        "self._run_sut_cmd(f'{self.CMD_WGET} {args.url}')",
        "self._run_sut_cmd(self.CMD_X.format(rocm_path=args.rocm_path))",
        "self._run_sut_cmd(self.CMD_X.format(args.rocm_path))",
        "self._run_sut_cmd('ls ' + args.path)",
        "self._run_sut_cmd('ls %s' % args.path)",
        "self._run_sut_cmd(' '.join(['ls', args.path]))",
        "self.connection.run_command(f'ls {args.path}')",
        "self._run_sut_cmd(command=f'ls {args.path}')",
        "self._run_sut_cmd(f'ls {self.args.path}')",
        "path = args.path\nself._run_sut_cmd(f'ls {path}')",
        "cmd = self.CMD_X.format(cper_file=args.cper_file_path)\nself._run_amd_smi(cmd)",
        "self._run_dmidecode(f'-t {args.kind}')",
        "cmd = f'ls {args.path}'\nalias = cmd\nself._run_sut_cmd(alias)",
        "self._run_sut_cmd('ls ' + ' '.join(path for path in args.paths))",
        "cmd = 'ls '\ncmd += args.path\nself._run_sut_cmd(cmd)",
        "count = args.count\nself._run_sut_cmd(f'head -n {count}')\ncount = int(count)",
        "value = args.path\ncmd = f'ls {value}'\nvalue = '/tmp'\nself._run_sut_cmd(cmd)",
        "path = '/tmp'\nfor _ in range(2):\n    self._run_sut_cmd(f'ls {path}')\n    path = args.path",
        "path = '/tmp'\nwhile ready:\n    self._run_sut_cmd(f'ls {path}')\n    path = args.path",
        "try:\n    value = args.path\nfinally:\n    self._run_sut_cmd(f'ls {value}')",
        "try:\n    value = args.path\nexcept Exception:\n    pass\nelse:\n    self._run_sut_cmd(f'ls {value}')",
    ],
)
def test_unquoted_user_value_is_reported(body):
    assert len(_findings(body)) >= 1


@pytest.mark.parametrize(
    "body",
    [
        "self._run_sut_cmd(f'{self.CMD_PING} {shell_quote(url)} -c 1')",
        "self._run_sut_cmd(self.CMD_X.format(rocm_path=shell_quote(args.rocm_path)))",
        "self._run_sut_cmd(self.CMD_X.format(shell_quote(args.rocm_path)))",
        "self._run_sut_cmd('ls ' + shell_quote(args.path))",
        "self._run_sut_cmd(' '.join(['ls', shell_quote(args.path)]))",
        "quoted = shell_quote(args.path)\nself._run_sut_cmd(f'ls {quoted}')",
        "self._run_sut_cmd(f'head -n {int(args.count)}')",
        "self._run_sut_cmd(f'ls {args.path}')  # shell-quote: ignore",
        "cmd = f'ls {args.path}'  # shell-quote: ignore\nself._run_sut_cmd(cmd)",
        "self._run_sut_cmd('ls ' + ' '.join(shell_quote(path) for path in args.paths))",
        "count = args.count\ncount = int(count)\nself._run_sut_cmd(f'head -n {count} /tmp/log')",
        "self._run_sut_cmd(self.CMD_STATIC)",
        "self._run_sut_cmd('ls /tmp')",
        "value = '/tmp'\ncmd = f'ls {value}'\nvalue = args.path\nself._run_sut_cmd(cmd)",
        "path = '/tmp'\nfor _ in range(2):\n    self._run_sut_cmd(f'ls {path}')\n    path = '/var'",
        "try:\n    value = '/tmp'\nfinally:\n    self._run_sut_cmd(f'ls {value}')",
        "try:\n    value = args.path\nfinally:\n    value = '/tmp'\nself._run_sut_cmd(f'ls {value}')",
    ],
)
def test_quoted_or_constant_value_is_not_reported(body):
    assert _findings(body) == []


@pytest.mark.parametrize(
    ("body", "preview"),
    [
        (
            "value = shell_quote(args.path)\nvalue = args.path\nself._run_sut_cmd(f'ls {value}')",
            "value",
        ),
        (
            "value = shell_quote(args.path)\nvalue = args.path\nself._run_sut_cmd(value)",
            "args.path",
        ),
        (
            "value = args.path\nself._run_sut_cmd(f'ls {value}')\nvalue = shell_quote(args.path)",
            "value",
        ),
        (
            "value = args.path\nself._run_sut_cmd(value)\nvalue = shell_quote(args.path)",
            "args.path",
        ),
        (
            "if ready:\n    value = shell_quote(args.path)\nelse:\n    value = args.path\n"
            "self._run_sut_cmd(value)",
            "args.path",
        ),
        (
            "if ready:\n    value = shell_quote(args.path)\nelse:\n    value = args.path\n"
            "self._run_sut_cmd(f'ls {value}')",
            "value",
        ),
        (
            "cmd = 'echo safe'\nfor cmd in args.commands:\n    self._run_sut_cmd(cmd)",
            "args.commands",
        ),
        (
            "cmd = 'echo safe'\nfor cmd in args.commands:\n    self._run_sut_cmd(f'echo {cmd}')",
            "cmd",
        ),
        (
            "for cmd, flag in args.pairs:\n    self._run_sut_cmd(cmd)",
            "args.pairs",
        ),
        (
            "cmd = 'echo safe'\nfor cmd in args.commands:\n    pass\nself._run_sut_cmd(cmd)",
            "args.commands",
        ),
        (
            "url = int(url)\nurl = args.url\nself._run_sut_cmd(f'echo {url}')",
            "url",
        ),
    ],
)
def test_taint_is_reported_for_the_reaching_value(body, preview):
    assert _previews(body) == [preview]


def test_async_for_target_reaches_the_sink():
    body = "cmd = 'echo safe'\nasync for cmd in args.commands:\n    self._run_sut_cmd(cmd)"
    assert _previews(body, async_def=True) == ["args.commands"]


def test_reassignment_does_not_clear_a_different_quoted_name():
    body = (
        "kept = shell_quote(args.path)\n"
        "value = shell_quote(args.path)\n"
        "value = args.path\n"
        "self._run_sut_cmd(f'ls {kept}')\n"
        "self._run_sut_cmd(f'ls {value}')"
    )
    assert _previews(body) == ["value"]


@pytest.mark.parametrize(
    "body",
    [
        "value = shell_quote(args.path)\nself._run_sut_cmd(f'ls {value}')",
        "value = shell_quote(args.path)\nself._run_sut_cmd(value)",
        "cmd = args.path\nfor cmd in ('a', 'b'):\n    self._run_sut_cmd(cmd)",
        "cmd = 'echo safe'\nfor cmd in ('a', 'b'):\n    pass\nself._run_sut_cmd(cmd)",
        "url = int(url)\nself._run_sut_cmd(f'echo {url}')",
        "url = float(url)\nself._run_sut_cmd(f'echo {url}')",
        "url = bool(url)\nself._run_sut_cmd(url)",
        "url = len(url)\nself._run_sut_cmd(f'echo {url}')",
        "url = 'safe'\nself._run_sut_cmd(f'echo {url}')",
        "url: str = 'safe'\nself._run_sut_cmd(f'echo {url}')",
        "url = shell_quote(url)\nself._run_sut_cmd(url)",
    ],
)
def test_sanitized_or_rebound_value_is_not_reported(body):
    assert _findings(body) == []


@pytest.mark.parametrize(
    "params",
    [
        "self, boot",
        "self, folder",
        "self, hostname",
        "self, host",
        "self, log_path",
        "self, input_file",
    ],
)
def test_sensitive_parameter_is_reported_until_reassigned(params):
    name = params.split(", ")[1]
    assert _previews(f"self._run_sut_cmd(f'echo {{{name}}}')", params=params) == [name]
    assert _findings(f"{name} = 'safe'\nself._run_sut_cmd(f'echo {{{name}}}')", params=params) == []


def test_ordinary_parameter_is_not_seeded_as_tainted():
    assert _findings("self._run_sut_cmd(f'echo {count}')", params="self, count") == []


def test_generic_collection_collector_is_skipped():
    src = "class GenericCollectionCollector:\n    def run(self, args):\n        self._run_sut_cmd(args.cmd)\n"
    assert checker._check_shell_quoting(Path("g.py"), ast.parse(src), src.splitlines()) == []


def test_shell_quote_mode_passes_on_repository():
    result = subprocess.run(
        [sys.executable, str(_SCRIPT), "--mode", "shell-quote"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr

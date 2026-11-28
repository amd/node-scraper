#!/usr/bin/env python3
"""Check conventions under nodescraper/plugins.

Convention warnings cover nodescraper/plugins only.

1. **Command strings in collectors/analyzers** , for  ``Collector``
   or ``Analyzer`` classes: a *class-level* assignment to a string (or f-string) that
   looks like a shell/CLI invocation must use the name ``CMD`` or
   ``CMD_<suffix>`` (e.g. ``CMD_LIST``). Names starting with ``_`` and names
   listed in ``_CMD_CHECK_SKIP_NAMES`` are ignored; see
   ``_looks_like_shell_command_literal`` for what counts as command-like.

2. **Args models** — In ``collector_args.py`` and ``analyzer_args.py``,
   for classes named ``*Args`` that subclass ``BaseModel``, ``CollectorArgs``,
   ``AnalyzerArgs``, or another ``*Args``: each public field should assign
   ``pydantic.Field(...)`` with a non-empty ``description=`` (for help/CLI
   text). ``ClassVar`` fields, ``_``-prefixed names, and ``model_config`` are
   skipped.

3. **Shell quoting (blocking)** — In ``Collector`` / ``Analyzer`` methods, values
   from ``args.*``, ``self.args.*``, ``cmd_spec.*``, local variables assigned
   from those, or sensitive function parameters (names ending in ``_path`` /
   ``_file``, or ``url``, ``boot``, ``folder``, ``host``) that are interpolated
   into shell commands (any ``run_command`` / ``_run_*cmd`` / ``_run_*command``
   / ``_run_amd_smi*`` / ``_run_dmidecode`` / ``_run_arista_*`` call) via
   f-strings, ``str.format`` (keyword or positional), ``%``, ``+`` or
   ``str.join`` must be wrapped in ``shell_quote(...)`` or assigned from a prior
   ``shell_quote(...)`` call in the same function. Aliases and ``+=`` are
   followed. A command name is checked with the taint from the assignment
   that reached the call. Values wrapped in ``int``, ``float``, ``bool`` or
   ``len`` are safe, including a later assignment that replaces an unquoted
   value; uses before that assignment are still reported. A line ending in
   ``# shell-quote: ignore`` is skipped, including the assignment a command
   name resolves to. ``GenericCollectionCollector`` is excluded (user commands
   are intentional).

Run with ``--mode warn`` (default, rules 1-2, never fails) or
``--mode shell-quote`` (rule 3, exits 1 on any finding).
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

_AST_MATCH = getattr(ast, "Match", None)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PLUGIN_ROOT = _REPO_ROOT / "nodescraper" / "plugins"

# Class-level names in collectors/analyzers that are not shell-command strings.
_CMD_CHECK_SKIP_NAMES = frozenset(
    {
        "AMD_SMI_EXE",
        "DATA_MODEL",
        "SUPPORTED_OS_FAMILY",
        "COLLECTOR",
        "ANALYZER",
        "COLLECTOR_ARGS",
        "ANALYZER_ARGS",
        "TYPE_CHECKING",
    }
)

_SHELL_RUN_METHOD_RE = re.compile(
    r"^(run_command|_run_\w*cmd|_run_\w*command|_run_amd_smi\w*|_run_dmidecode|_run_arista_\w+)$"
)
_SKIP_SHELL_QUOTE_CLASSES = frozenset({"GenericCollectionCollector"})
_SHELL_QUOTE_IGNORE_RE = re.compile(r"#\s*shell-quote:\s*ignore\b")
_SAFE_CAST_FUNCS = frozenset({"int", "float", "bool", "len"})
_COMMAND_KWARGS = frozenset({"cmd", "command"})


def _is_stringish(expr: ast.expr) -> bool:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return True
    if isinstance(expr, ast.JoinedStr):
        return True
    return False


def _stringish_preview(expr: ast.expr) -> str | None:
    """Best-effort static string for command-like heuristics (f-strings may be partial)."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, ast.JoinedStr):
        parts: list[str] = []
        for elt in expr.values:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                parts.append(elt.value)
            else:
                parts.append("\x00")  # dynamic segment
        return "".join(parts) if parts else ""
    return None


def _looks_like_shell_command_literal(s: str) -> bool:
    """True if this class-level string is plausibly a shell/CLI invocation (not IDs, tokens, paths)."""
    s = s.strip()
    if not s:
        return False
    if re.fullmatch(r"0x[0-9a-fA-F]+", s):
        return False
    # OS / config tokens such as PRETTY_NAME, VERSION_ID
    if re.fullmatch(r"[A-Z][A-Z0-9_]+", s):
        return False
    # Filenames / simple paths (no shell metacharacters)
    if "." in s and not re.search(r"[\s|;&$`]", s):
        return False
    if re.search(r"[\s|;&$`<>]", s):
        return True
    # Typical one-word inband commands: uptime, sysctl, dmesg, amd-smi, etc.
    if re.fullmatch(r"[a-z][a-z0-9_.-]*", s, flags=re.IGNORECASE):
        return True
    return False


def _base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Subscript):
        return _base_name(node.value)
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_collector_or_analyzer_class(cls: ast.ClassDef) -> bool:
    return cls.name.endswith("Collector") or cls.name.endswith("Analyzer")


def _field_call_name(func: ast.expr) -> bool:
    if isinstance(func, ast.Name) and func.id == "Field":
        return True
    if isinstance(func, ast.Attribute) and func.attr == "Field":
        return True
    return False


def _field_has_nonempty_description(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg != "description" or kw.value is None:
            continue
        v = kw.value
        if isinstance(v, ast.Constant) and isinstance(v.value, str) and v.value.strip():
            return True
    return False


def _check_cmd_prefixes(path: Path, tree: ast.Module) -> list[str]:
    """Rule #1: warn when a command-like class attr is not ``CMD`` / ``CMD_*``."""
    msgs: list[str] = []
    for node in tree.body:
        # Keeps only classes whose names end with Collector or Analyzer (e.g. ProcessCollector, PcieAnalyzer).
        if not isinstance(node, ast.ClassDef) or not _is_collector_or_analyzer_class(node):
            continue
        for stmt in node.body:
            if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                continue
            t = stmt.targets[0]
            if not isinstance(t, ast.Name):
                continue
            name = t.id
            if name.startswith("_") or name in _CMD_CHECK_SKIP_NAMES:
                continue
            if not _is_stringish(stmt.value):
                continue
            preview = _stringish_preview(stmt.value)
            if preview is None or not _looks_like_shell_command_literal(preview):
                continue
            if name == "CMD" or name.startswith("CMD_"):
                continue
            msgs.append(
                f"{path}:{stmt.lineno}: [{node.name}] command-like class attribute {name!r} "
                "should be renamed to CMD or to start with CMD_."
            )
    return msgs


def _is_args_class(cls: ast.ClassDef) -> bool:
    if not cls.name.endswith("Args"):
        return False
    if not cls.bases:
        return False
    for b in cls.bases:
        bn = _base_name(b)
        if bn in ("BaseModel", "CollectorArgs", "AnalyzerArgs"):
            return True
        if bn and bn.endswith("Args"):
            return True
    return False


def _annotation_mentions_classvar(ann: ast.expr | None) -> bool:
    if ann is None:
        return False
    if isinstance(ann, ast.Name) and ann.id == "ClassVar":
        return True
    if isinstance(ann, ast.Subscript):
        return _annotation_mentions_classvar(ann.value)
    if isinstance(ann, ast.Attribute) and ann.attr == "ClassVar":
        return True
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        return _annotation_mentions_classvar(ann.left) or _annotation_mentions_classvar(ann.right)
    return False


def _check_args_fields(path: Path, tree: ast.Module) -> list[str]:
    """Rule #2: warn when Args fields lack ``Field`` with a non-empty ``description``."""
    msgs: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or not _is_args_class(node):
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign):
                if _annotation_mentions_classvar(stmt.annotation):
                    continue
                if not isinstance(stmt.target, ast.Name):
                    continue
                field_name = stmt.target.id
                if field_name.startswith("_") or field_name in ("model_config",):
                    continue
                if stmt.value is None:
                    msgs.append(
                        f"{path}:{stmt.lineno}: [{node.name}] {field_name}: "
                        "use Field(..., description='...') for every Args field."
                    )
                    continue
                if isinstance(stmt.value, ast.Call) and _field_call_name(stmt.value.func):
                    if not _field_has_nonempty_description(stmt.value):
                        msgs.append(
                            f"{path}:{stmt.lineno}: [{node.name}] {field_name}: "
                            "Field(...) must include a non-empty description= for help text."
                        )
                else:
                    msgs.append(
                        f"{path}:{stmt.lineno}: [{node.name}] {field_name}: "
                        "must assign pydantic Field(...) with description=."
                    )
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                t = stmt.targets[0]
                if not isinstance(t, ast.Name):
                    continue
                field_name = t.id
                if field_name.startswith("_") or field_name in ("model_config",):
                    continue
                val = stmt.value
                if isinstance(val, ast.Call) and _field_call_name(val.func):
                    if not _field_has_nonempty_description(val):
                        msgs.append(
                            f"{path}:{stmt.lineno}: [{node.name}] {field_name}: "
                            "Field(...) must include a non-empty description= for help text."
                        )
    return msgs


def _is_shell_quote_call(expr: ast.expr) -> bool:
    if not isinstance(expr, ast.Call):
        return False
    func = expr.func
    if isinstance(func, ast.Name) and func.id == "shell_quote":
        return True
    return isinstance(func, ast.Attribute) and func.attr == "shell_quote"


def _func_param_names(func: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    names: set[str] = set()
    for arg in func.args.args + func.args.kwonlyargs:
        if arg.arg != "self":
            names.add(arg.arg)
    if func.args.vararg:
        names.add(func.args.vararg.arg)
    return names


def _expr_preview(expr: ast.expr) -> str:
    try:
        return ast.unparse(expr)
    except Exception:
        return "<expr>"


def _is_sensitive_param_name(name: str) -> bool:
    if name in {"url", "boot", "folder", "hostname", "host"}:
        return True
    return name.endswith("_path") or name.endswith("_file")


def _is_self_args_attribute(expr: ast.expr) -> bool:
    """Return True for self.args.<name> attribute access.

    Args:
        expr (ast.expr): expression to inspect

    Returns:
        bool: True when expr is self.args.<name>
    """
    if not isinstance(expr, ast.Attribute):
        return False
    inner = expr.value
    return (
        isinstance(inner, ast.Attribute)
        and inner.attr == "args"
        and isinstance(inner.value, ast.Name)
        and inner.value.id == "self"
    )


def _is_safe_cast_call(expr: ast.expr) -> bool:
    """Return True for int(...), float(...), bool(...) and len(...) calls.

    Args:
        expr (ast.expr): expression to inspect

    Returns:
        bool: True when expr is a cast that cannot carry shell metacharacters
    """
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id in _SAFE_CAST_FUNCS
    )


def _is_user_controlled_leaf(expr: ast.expr, tainted_names: set[str] | None = None) -> bool:
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        base = expr.value.id
        if base in ("args", "cmd_spec"):
            return True
    if _is_self_args_attribute(expr):
        return True
    if isinstance(expr, ast.Name):
        return tainted_names is not None and expr.id in tainted_names
    return False


def _target_names(target: ast.expr) -> list[str]:
    """Return the names bound by an assignment or comprehension target.

    Args:
        target (ast.expr): assignment target

    Returns:
        list[str]: bound names
    """
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for elt in target.elts:
            names.extend(_target_names(elt))
        return names
    return []


def _comprehension_bound_names(
    generators: list[ast.comprehension],
    param_names: set[str],
    tainted_names: set[str] | None,
) -> set[str]:
    """Return comprehension targets bound from user-controlled iterables.

    Args:
        generators (list[ast.comprehension]): generators of one comprehension
        param_names (set[str]): parameter names of the enclosing function
        tainted_names (set[str] | None): names already known to carry unquoted input

    Returns:
        set[str]: targets whose emitted value is user-controlled
    """
    bound: set[str] = set()
    base = set(tainted_names or ())
    for generator in generators:
        if _contains_user_controlled(generator.iter, param_names, base | bound):
            bound.update(_target_names(generator.target))
    return bound


def _contains_user_controlled(
    expr: ast.expr, param_names: set[str], tainted_names: set[str] | None = None
) -> bool:
    if _is_shell_quote_call(expr) or _is_safe_cast_call(expr):
        return False
    if _is_user_controlled_leaf(expr, tainted_names):
        return True
    if isinstance(expr, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
        bound = _comprehension_bound_names(expr.generators, param_names, tainted_names)
        local = set(tainted_names or ()) | bound
        outputs = [expr.key, expr.value] if isinstance(expr, ast.DictComp) else [expr.elt]
        return any(_contains_user_controlled(output, param_names, local) for output in outputs)
    if isinstance(expr, ast.Call) and _is_shell_run_call(expr):
        command = _sink_command_expr(expr)
        return command is not None and _contains_user_controlled(
            command, param_names, tainted_names
        )
    for child in ast.iter_child_nodes(expr):
        if isinstance(child, ast.keyword):
            child = child.value
        if isinstance(child, ast.expr) and _contains_user_controlled(
            child, param_names, tainted_names
        ):
            return True
    return False


def _is_trivially_safe_expr(expr: ast.expr) -> bool:
    if _is_shell_quote_call(expr):
        return True
    if isinstance(expr, ast.Constant):
        return True
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        base = expr.value.id
        if base == "self" and (
            expr.attr == "CMD" or expr.attr.startswith("CMD_") or expr.attr in ("AMD_SMI_EXE",)
        ):
            return True
    return False


def _command_insert_issues(
    expr: ast.expr,
    param_names: set[str],
    tainted_names: set[str] | None = None,
) -> list[tuple[int, str]]:
    issues: list[tuple[int, str]] = []

    def note(value: ast.expr) -> None:
        if _is_trivially_safe_expr(value):
            return
        if _contains_user_controlled(value, param_names, tainted_names):
            issues.append((getattr(value, "lineno", 0), _expr_preview(value)))

    if isinstance(expr, ast.Name):
        note(expr)
    elif isinstance(expr, ast.JoinedStr):
        for part in expr.values:
            if isinstance(part, ast.FormattedValue):
                note(part.value)
    elif isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        if expr.func.attr == "format":
            for arg in expr.args:
                note(arg.value if isinstance(arg, ast.Starred) else arg)
            for kw in expr.keywords:
                if kw.value is not None:
                    note(kw.value)
        elif expr.func.attr == "join" and expr.args:
            joined = expr.args[0]
            if isinstance(joined, (ast.List, ast.Tuple, ast.Set)):
                for elt in joined.elts:
                    note(elt)
            else:
                note(joined)
    elif isinstance(expr, ast.BinOp):
        if isinstance(expr.left, (ast.BinOp, ast.JoinedStr)):
            issues.extend(_command_insert_issues(expr.left, param_names, tainted_names))
        else:
            note(expr.left)
        note(expr.right)
    elif _is_user_controlled_leaf(expr, tainted_names):
        note(expr)

    return issues


def _stmt_blocks(stmt: ast.stmt) -> list[list[ast.stmt]]:
    """Return statement lists nested directly inside stmt.

    Args:
        stmt (ast.stmt): statement that may contain blocks

    Returns:
        list[list[ast.stmt]]: nested blocks, excluding nested functions and classes
    """
    blocks: list[list[ast.stmt]] = []
    for name in ("body", "orelse", "finalbody"):
        block = getattr(stmt, name, None)
        if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
            blocks.append(block)
    if isinstance(stmt, ast.Try):
        blocks.extend(handler.body for handler in stmt.handlers)
    if _AST_MATCH is not None and isinstance(stmt, _AST_MATCH):
        blocks.extend(case.body for case in stmt.cases)
    return blocks


class _Flow:
    """Taint set and reaching assignment ids at one program point."""

    def __init__(self) -> None:
        """Create an empty flow state.

        Returns:
            None
        """
        self.tainted: set[str] = set()
        self.reaching: dict[str, set[int]] = {}

    def copy(self) -> "_Flow":
        """Return a detached copy of this flow state.

        Returns:
            _Flow: copy of the taint set and reaching definitions
        """
        other = _Flow()
        other.tainted = set(self.tainted)
        other.reaching = {name: set(ids) for name, ids in self.reaching.items()}
        return other

    def update_from(self, other: "_Flow") -> None:
        """Union another flow state into this one.

        Args:
            other (_Flow): state to merge

        Returns:
            None
        """
        self.tainted.update(other.tainted)
        for name, ids in other.reaching.items():
            self.reaching.setdefault(name, set()).update(ids)

    def take(self, other: "_Flow") -> None:
        """Replace this flow state with a copy of other.

        Args:
            other (_Flow): state to copy

        Returns:
            None
        """
        self.tainted = set(other.tainted)
        self.reaching = {name: set(ids) for name, ids in other.reaching.items()}

    def fingerprint(self) -> tuple:
        """Return a value that compares equal for identical flow states.

        Returns:
            tuple: taint names and reaching assignment ids
        """
        return (
            frozenset(self.tainted),
            tuple(sorted((name, frozenset(ids)) for name, ids in self.reaching.items())),
        )


def _is_shell_run_call(node: ast.Call) -> bool:
    """Return True when the call invokes a command-running method.

    Args:
        node (ast.Call): call node to inspect

    Returns:
        bool: True when the called attribute name matches a shell-running method
    """
    return isinstance(node.func, ast.Attribute) and bool(_SHELL_RUN_METHOD_RE.match(node.func.attr))


def _sink_command_expr(node: ast.Call) -> ast.expr | None:
    """Return the command expression passed to a shell-running call.

    Args:
        node (ast.Call): call node to inspect

    Returns:
        ast.expr | None: positional or cmd/command keyword argument, or None if absent
    """
    if node.args:
        return node.args[0]
    for kw in node.keywords:
        if kw.arg in _COMMAND_KWARGS:
            return kw.value
    return None


def _has_ignore_pragma(node: ast.AST, src_lines: list[str]) -> bool:
    """Return True when any line spanned by node carries the shell-quote ignore pragma.

    Args:
        node (ast.AST): node whose source lines are checked
        src_lines (list[str]): source file split into lines

    Returns:
        bool: True when a shell-quote ignore comment is present
    """
    start = getattr(node, "lineno", 0)
    end = getattr(node, "end_lineno", start) or start
    return any(_SHELL_QUOTE_IGNORE_RE.search(src_lines[i - 1]) for i in range(start, end + 1))


def _check_function_shell_quoting(
    path: Path,
    class_name: str,
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    src_lines: list[str] | None = None,
) -> list[str]:
    """Report shell calls that still contain unquoted user input.

    Args:
        path (Path): file being checked
        class_name (str): collector or analyzer class name
        func (ast.FunctionDef | ast.AsyncFunctionDef): method to analyze
        src_lines (list[str] | None): source lines used to honor ignore pragmas

    Returns:
        list[str]: finding messages
    """
    msgs: list[str] = []
    param_names = _func_param_names(func)
    # value, taint at the assignment, and the assignment statement
    defs: dict[int, tuple[ast.expr, frozenset[str], ast.AST]] = {}

    def emit(expr: ast.expr, tainted_names: set[str], anchor: ast.AST) -> None:
        """Append findings for one command expression.

        Args:
            expr (ast.expr): command expression to check
            tainted_names (set[str]): taint that applies to this expression
            anchor (ast.AST): node whose line is used when expr has none

        Returns:
            None
        """
        for lineno, preview in _command_insert_issues(expr, param_names, tainted_names):
            line = lineno or getattr(anchor, "lineno", 0)
            msgs.append(
                f"{path}:{line}: [{class_name}.{func.name}] user-controlled value "
                f"{preview} in shell command must use shell_quote(...)."
            )

    def ignored(node: ast.AST) -> bool:
        """Return whether node carries a shell-quote ignore pragma.

        Args:
            node (ast.AST): node whose source lines are checked

        Returns:
            bool: True when the ignore pragma is present
        """
        return bool(src_lines) and _has_ignore_pragma(node, src_lines or [])

    def report_command(command_expr: ast.expr, flow: _Flow, call: ast.Call, report: bool) -> None:
        """Check one shell command, using assignment-time taint for names.

        Args:
            command_expr (ast.expr): command argument
            flow (_Flow): taint and reaching definitions at the call
            call (ast.Call): shell-running call
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        if not report or ignored(call):
            return
        reaching = (
            flow.reaching.get(command_expr.id) if isinstance(command_expr, ast.Name) else None
        )
        if reaching:
            for def_id in reaching:
                value, tainted_at, stmt = defs[def_id]
                if ignored(stmt) or ignored(value):
                    continue
                emit(value, set(tainted_at), call)
            return
        emit(command_expr, set(flow.tainted), call)

    def check_expr(expr: ast.expr, flow: _Flow, report: bool) -> None:
        """Find shell calls nested in an expression.

        Args:
            expr (ast.expr): expression to walk
            flow (_Flow): flow state at this expression
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        if isinstance(expr, ast.Lambda):
            return
        if isinstance(expr, ast.Call) and _is_shell_run_call(expr):
            command_expr = _sink_command_expr(expr)
            if command_expr is not None:
                report_command(command_expr, flow, expr, report)
        for child in ast.iter_child_nodes(expr):
            if isinstance(child, ast.keyword):
                child = child.value
            if isinstance(child, ast.expr):
                check_expr(child, flow, report)

    def remember(
        stmt: ast.stmt, value: ast.expr, flow: _Flow, names: list[str], replace: bool
    ) -> None:
        """Record an assignment and point its targets at that definition.

        Args:
            stmt (ast.stmt): assignment statement
            value (ast.expr): assigned expression
            flow (_Flow): flow state before the assignment updates taint
            names (list[str]): targets this definition reaches
            replace (bool): drop older definitions of each target when True

        Returns:
            None
        """
        if not names:
            return
        def_id = id(stmt)
        previous = defs.get(def_id)
        tainted_now = frozenset(flow.tainted)
        if previous is None:
            defs[def_id] = (value, tainted_now, stmt)
        else:
            defs[def_id] = (value, previous[1] | tainted_now, stmt)
        for name in names:
            if replace:
                flow.reaching[name] = {def_id}
            else:
                flow.reaching.setdefault(name, set()).add(def_id)

    def bind_targets(targets: list[ast.expr], value: ast.expr, flow: _Flow) -> None:
        """Mark names assigned from value as tainted or clear them when the value is safe.

        Args:
            targets (list[ast.expr]): assignment targets
            value (ast.expr): assigned expression
            flow (_Flow): flow state updated in place

        Returns:
            None
        """
        introduces = _contains_user_controlled(value, param_names, flow.tainted)
        for target in targets:
            for name in _target_names(target):
                if introduces:
                    flow.tainted.add(name)
                else:
                    flow.tainted.discard(name)

    def join_blocks(
        blocks: list[list[ast.stmt]], flow: _Flow, keep_before: bool, report: bool
    ) -> None:
        """Run each block from the same incoming state and union the results.

        Args:
            blocks (list[list[ast.stmt]]): alternative blocks
            flow (_Flow): flow state updated to the union
            keep_before (bool): keep incoming taint even if every block clears it
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        before = flow.copy()
        merged = before.copy() if keep_before else _Flow()
        for block in blocks:
            state = before.copy()
            exec_block(block, state, report)
            merged.update_from(state)
        if not keep_before and not blocks:
            flow.take(before)
            return
        flow.take(merged)

    def iterate_header(seed: _Flow, step) -> _Flow:
        """Repeat step from seed until the header state stops changing.

        Args:
            seed (_Flow): state on entry to the loop
            step: function that applies one iteration to a flow state

        Returns:
            _Flow: header state that repeating the body does not change
        """
        header = seed.copy()
        seen: set[tuple] = set()
        for _ in range(16):
            fingerprint = header.fingerprint()
            if fingerprint in seen:
                return header
            seen.add(fingerprint)
            nxt = header.copy()
            step(nxt)
            header = seed.copy()
            header.update_from(nxt)
        return header

    def exec_block(stmts: list[ast.stmt], flow: _Flow, report: bool) -> None:
        """Apply statements in order, tracking sanitizing reassignments.

        Args:
            stmts (list[ast.stmt]): statements to apply
            flow (_Flow): flow state updated in place
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        for stmt in stmts:
            exec_stmt(stmt, flow, report)

    def exec_for(stmt: ast.For | ast.AsyncFor, flow: _Flow, report: bool) -> None:
        """Repeat a for loop to a fixed point, then report from that state.

        Args:
            stmt (ast.For | ast.AsyncFor): loop to analyze
            flow (_Flow): flow state updated to the state after the loop
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        entry = flow.copy()

        def bind(state: _Flow) -> None:
            """Bind the loop target to the current iteration value.

            Args:
                state (_Flow): flow state updated in place

            Returns:
                None
            """
            names = _target_names(stmt.target)
            remember(stmt, stmt.iter, state, names, replace=True)
            bind_targets([stmt.target], stmt.iter, state)

        def step(state: _Flow) -> None:
            """Apply one silent for-loop iteration.

            Args:
                state (_Flow): header state for this iteration

            Returns:
                None
            """
            bind(state)
            exec_block(stmt.body, state, report=False)

        header = iterate_header(entry, step)
        check_expr(stmt.iter, entry, report)
        body_state = header.copy()
        bind(body_state)
        exec_block(stmt.body, body_state, report)
        else_state = header.copy()
        exec_block(stmt.orelse, else_state, report)
        flow.take(entry)
        flow.update_from(body_state)
        flow.update_from(else_state)

    def exec_while(stmt: ast.While, flow: _Flow, report: bool) -> None:
        """Repeat a while loop to a fixed point, then report from that state.

        Args:
            stmt (ast.While): loop to analyze
            flow (_Flow): flow state updated to the state after the loop
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        entry = flow.copy()

        def step(state: _Flow) -> None:
            """Apply one silent while-loop iteration.

            Args:
                state (_Flow): header state for this iteration

            Returns:
                None
            """
            check_expr(stmt.test, state, report=False)
            exec_block(stmt.body, state, report=False)

        header = iterate_header(entry, step)
        check_expr(stmt.test, header, report)
        body_state = header.copy()
        exec_block(stmt.body, body_state, report)
        else_state = header.copy()
        exec_block(stmt.orelse, else_state, report)
        flow.take(entry)
        flow.update_from(body_state)
        flow.update_from(else_state)

    def exec_try(stmt: ast.Try, flow: _Flow, report: bool) -> None:
        """Run try, else, and finally with the state that reaches each one.

        Args:
            stmt (ast.Try): try statement to analyze
            flow (_Flow): flow state updated to the state after the statement
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        incoming = flow.copy()
        body_state = incoming.copy()
        boundaries = [incoming.copy()]
        for sub in stmt.body:
            exec_stmt(sub, body_state, report)
            boundaries.append(body_state.copy())
        normal = body_state.copy()
        exceptional = incoming.copy()
        for boundary in boundaries:
            exceptional.update_from(boundary)

        handler_exits: list[_Flow] = []
        for handler in stmt.handlers:
            if handler.type is not None:
                check_expr(handler.type, exceptional, report)
            handler_state = exceptional.copy()
            exec_block(handler.body, handler_state, report)
            handler_exits.append(handler_state)

        else_state = normal.copy()
        exec_block(stmt.orelse, else_state, report)
        finally_in = else_state.copy()
        finally_in.update_from(exceptional)
        for handler_state in handler_exits:
            finally_in.update_from(handler_state)
        final_state = finally_in.copy()
        exec_block(stmt.finalbody, final_state, report)

        if stmt.finalbody:
            flow.take(final_state)
            return
        if handler_exits:
            merged = else_state.copy()
            for handler_state in handler_exits:
                merged.update_from(handler_state)
            flow.take(merged)
            return
        flow.take(else_state)

    def exec_stmt(stmt: ast.stmt, flow: _Flow, report: bool) -> None:
        """Apply one statement and report sinks it contains.

        Args:
            stmt (ast.stmt): statement to apply
            flow (_Flow): flow state updated in place
            report (bool): emit diagnostics when True

        Returns:
            None
        """
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(stmt, ast.Assign):
            check_expr(stmt.value, flow, report)
            names: list[str] = []
            for target in stmt.targets:
                names.extend(_target_names(target))
            remember(stmt, stmt.value, flow, names, replace=True)
            bind_targets(stmt.targets, stmt.value, flow)
            return
        if isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                check_expr(stmt.value, flow, report)
                names = _target_names(stmt.target)
                remember(stmt, stmt.value, flow, names, replace=True)
                bind_targets([stmt.target], stmt.value, flow)
            return
        if isinstance(stmt, ast.AugAssign):
            check_expr(stmt.value, flow, report)
            if isinstance(stmt.target, ast.Name):
                remember(stmt, stmt.value, flow, [stmt.target.id], replace=False)
                if _contains_user_controlled(stmt.value, param_names, flow.tainted):
                    flow.tainted.add(stmt.target.id)
            return
        if isinstance(stmt, ast.If):
            check_expr(stmt.test, flow, report)
            join_blocks([stmt.body, stmt.orelse], flow, keep_before=False, report=report)
            return
        if isinstance(stmt, (ast.For, ast.AsyncFor)):
            exec_for(stmt, flow, report)
            return
        if isinstance(stmt, ast.While):
            exec_while(stmt, flow, report)
            return
        if isinstance(stmt, ast.Try):
            exec_try(stmt, flow, report)
            return
        if _AST_MATCH is not None and isinstance(stmt, _AST_MATCH):
            check_expr(stmt.subject, flow, report)
            join_blocks(_stmt_blocks(stmt), flow, keep_before=True, report=report)
            return
        for child in ast.iter_child_nodes(stmt):
            if isinstance(child, ast.expr):
                check_expr(child, flow, report)
            elif isinstance(child, ast.stmt):
                exec_stmt(child, flow, report)

    initial = _Flow()
    initial.tainted.update(name for name in param_names if _is_sensitive_param_name(name))
    exec_block(func.body, initial, report=True)
    return msgs


def _check_shell_quoting(
    path: Path, tree: ast.Module, src_lines: list[str] | None = None
) -> list[str]:
    """Rule #3: report config/param values that reach shell commands without shell_quote."""
    msgs: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or not _is_collector_or_analyzer_class(node):
            continue
        if node.name in _SKIP_SHELL_QUOTE_CLASSES:
            continue
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                msgs.extend(_check_function_shell_quoting(path, node.name, stmt, src_lines))
    return msgs


def main(argv: list[str] | None = None) -> int:
    """Run the plugin convention checks.

    Args:
        argv (list[str] | None): command line arguments, defaults to sys.argv

    Returns:
        int: process exit code, 1 when shell-quote findings exist, otherwise 0
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--mode",
        choices=("warn", "shell-quote"),
        default="warn",
        help="warn: rules 1-2 (never fails); shell-quote: rule 3 (fails on findings)",
    )
    mode = parser.parse_args(argv).mode

    all_msgs: list[str] = []
    if not PLUGIN_ROOT.is_dir():
        sys.stderr.write(f"warning: plugins directory not found: {PLUGIN_ROOT}\n")
    else:
        all_msgs.extend(_collect_convention_warnings(mode))

    if mode == "shell-quote":
        if all_msgs:
            sys.stderr.write("shell_quote check failed (commit blocked):\n")
            for message in all_msgs:
                sys.stderr.write(f"  ERROR: {message}\n")
            sys.stderr.write(
                "Wrap user-controlled values with shell_quote(...) from nodescraper.utils.\n"
            )
            return 1
        sys.stdout.write("Success: no unquoted user-controlled shell command values.\n")
        return 0

    if all_msgs:
        sys.stderr.write("plugin convention warnings (commit not blocked):\n")
        for message in all_msgs:
            sys.stderr.write(f"  WARNING: {message}\n")
    else:
        sys.stderr.write("Success: no plugin convention warnings.\n")
    return 0


def _collect_convention_warnings(mode: str = "warn") -> list[str]:
    """Return the findings for one check mode.

    Args:
        mode (str): warn for rules 1-2, shell-quote for rule 3

    Returns:
        list[str]: finding messages, empty when every checked file follows the conventions
    """
    all_msgs: list[str] = []
    for path in sorted(PLUGIN_ROOT.rglob("*.py")):
        rel = path.relative_to(_REPO_ROOT)
        name = path.name
        try:
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(path))
        except (OSError, SyntaxError) as e:
            all_msgs.append(f"{rel}: could not parse: {e}")
            continue

        is_collector_or_analyzer = name.endswith(".py") and (
            "collector" in name or "analyzer" in name
        )
        if mode == "shell-quote":
            if is_collector_or_analyzer:
                all_msgs.extend(_check_shell_quoting(rel, tree, src.splitlines()))
            continue

        if is_collector_or_analyzer:
            all_msgs.extend(_check_cmd_prefixes(rel, tree))
        if name == "collector_args.py" or name == "analyzer_args.py":
            all_msgs.extend(_check_args_fields(rel, tree))
    return all_msgs


if __name__ == "__main__":
    sys.exit(main())

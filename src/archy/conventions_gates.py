"""Which findings fail a build, and which exits are bad input: the gate and error census."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator

from archy.conventions_collect import _ModuleFacts
from archy.conventions_models import Gate
from archy.conventions_namespace import _dotted

# Call/raise targets that end the process non-zero. `ctx.exit` and a bare
# `exit` are matched on their last dotted segment so any Click context
# variable name works, not just the conventional `ctx`.
_EXIT_CALLS = frozenset({"sys.exit", "os._exit", "exit"})


_EXIT_RAISES = frozenset({"SystemExit", "ClickException", "Refusal", "UsageError", "Abort", "Exit"})


# `--name`, `--on/--no-on` (click allows spaces round the slash) or `--name/-n`,
# and a bare argument name.
_FLAG_SHAPED = re.compile(r"(--)?[\w-]+( ?/ ?-{1,2}[\w-]+)?")


def _click_flags(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, str]:
    """Map parameter name -> the CLI flag that fills it, from Click decorators."""
    return dict(filter(None, map(_click_parameter, fn.decorator_list)))


def _click_parameter(dec: ast.expr) -> tuple[str, str] | None:
    """`(parameter name, flag)` for a Click option or argument decorator, else None.

    An explicit destination wins. Otherwise Click prefers the first long
    option to short ones and derives the name from the positive flag only.
    """
    if not isinstance(dec, ast.Call):
        return None
    if _dotted(dec.func).rsplit(".", 1)[-1] not in {"option", "argument"}:
        return None
    literals = _string_args(dec)
    flags = [s for s in literals if s.startswith("-")]
    explicit = next((s for s in literals if not s.startswith("-")), None)
    display = max(flags, key=lambda s: s.startswith("--"), default=explicit or "")
    # The text reaches source headers and agents, so only flag-shaped text is
    # repeated; anything else is reported by parameter name instead.
    if not _FLAG_SHAPED.fullmatch(display):
        return None
    primary = display.partition("/")[0].rstrip()
    dest = explicit or primary.lstrip("-").replace("-", "_").lower()
    return dest, display


def _string_args(call: ast.Call) -> list[str]:
    return [
        arg.value
        for arg in call.args
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
    ]


def _is_command(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        _dotted(dec.func if isinstance(dec, ast.Call) else dec).endswith(("command", "group"))
        for dec in fn.decorator_list
    )


def _literal_code(call: ast.expr | None) -> int | None:
    """The literal exit status of an exit call, or None when it is computed.

    `sys.exit(0 if ok else 1)` deliberately returns None: two codes are
    possible and reporting either one would be a lie. Multiple arguments
    (`SystemExit(0, "x")`) become a tuple and exit 1, never `args[0]`.
    """
    if not isinstance(call, ast.Call) or len(call.args) != 1:
        return None
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, int):
        return first.value
    return None


def _is_success_exit(call: ast.expr | None) -> bool:
    """True when the exit states status 0: `sys.exit(0)`, `sys.exit()`, a bare `raise SystemExit`.

    A success exit (a `--version` command's) says nothing failed, so it is
    not a gate. A keyword argument (`ctx.exit(code=2)`) is not read here and
    counts as not-success.
    """
    if call is None:
        return True
    if not isinstance(call, ast.Call) or call.keywords:
        return False
    if not call.args:
        return True
    # `SystemExit(0, "x")` carries a tuple, which exits 1.
    return len(call.args) == 1 and _is_zero_status(call.args[0])


def _is_zero_status(arg: ast.expr) -> bool:
    if not isinstance(arg, ast.Constant):
        return False
    # Only an int (bool included) sets the status: `sys.exit(0.0)` prints the
    # float and exits 1.
    return arg.value is None or (isinstance(arg.value, int) and arg.value == 0)


def _exit_site(node: ast.stmt) -> tuple[str, str, int | None] | None:
    """`(category, kind, code)` for an exiting statement, else None.

    A raised framework exception is the ERROR channel (the framework picks
    the code); an explicit exit call or `SystemExit` is the GATE channel
    (the code is the result). See `Gate` for why the split matters.
    """
    if isinstance(node, ast.Raise) and node.exc is not None:
        return _raise_site(node.exc)
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        return _call_site(node.value)
    return None


def _raise_site(exc: ast.expr) -> tuple[str, str, int | None] | None:
    """`_exit_site` for what a `raise` raises, called or bare."""
    call = exc if isinstance(exc, ast.Call) else None
    name = _dotted(exc.func if isinstance(exc, ast.Call) else exc).rsplit(".", 1)[-1]
    if name == "SystemExit":
        return _gate_site(name, call)
    return ("error", name, None) if name in _EXIT_RAISES else None


def _call_site(call: ast.Call) -> tuple[str, str, int | None] | None:
    """`_exit_site` for a call made as a statement."""
    dotted = _dotted(call.func)
    if dotted in _EXIT_CALLS or dotted.rsplit(".", 1)[-1] == "exit":
        return _gate_site(dotted, call)
    return None


def _gate_site(kind: str, call: ast.expr | None) -> tuple[str, str, int | None] | None:
    return None if _is_success_exit(call) else ("gate", kind, _literal_code(call))


def _control_for(condition: ast.expr | None, params: set[str], flags: dict[str, str]) -> str:
    """Name the lever that decides whether the innermost guard fires."""
    if condition is None:
        return "hardcoded"
    names = [n.id for n in ast.walk(condition) if isinstance(n, ast.Name)]
    lever = _flag_lever(names, flags) or _config_lever(condition) or _param_lever(names, params)
    return lever or "hardcoded"


def _flag_lever(names: list[str], flags: dict[str, str]) -> str | None:
    return next((f"flag:{flags[name]}" for name in names if name in flags), None)


def _config_lever(condition: ast.expr) -> str | None:
    """The first attribute read in the condition, by name.

    An attribute read beats a bare parameter: `config.fail_on_error` names
    the field a caller sets, where `param:config` only names the object it
    is reached through, which is not a lever anybody can turn.
    """
    attrs = [_dotted(n) for n in ast.walk(condition) if isinstance(n, ast.Attribute) and _dotted(n)]
    return f"config:{min(attrs)}" if attrs else None


def _param_lever(names: list[str], params: set[str]) -> str | None:
    return next((f"param:{name}" for name in names if name in params), None)


def _scan_gates(
    body: Iterable[ast.stmt],
    *,
    condition: ast.expr | None,
    out: list[tuple[tuple[str, str, int | None], ast.expr | None]],
) -> None:
    """Walk statements, remembering the innermost `if` test above each exit."""
    pending: list[tuple[Iterator[ast.stmt], ast.expr | None]] = [(iter(body), condition)]
    while pending:
        statements, current_condition = pending[-1]
        try:
            node = next(statements)
        except StopIteration:
            pending.pop()
            continue
        site = _exit_site(node)
        if site is not None:
            out.append((site, current_condition))
            continue
        for block, guard in reversed(list(_nested_blocks(node, current_condition))):
            pending.append((iter(block), guard))


def _nested_blocks(
    node: ast.stmt, condition: ast.expr | None
) -> Iterator[tuple[list[ast.stmt], ast.expr | None]]:
    """Each statement list inside `node`, with the condition that guards it."""
    if isinstance(node, ast.If):
        yield node.body, node.test
        # The same test decides the `else:` branch; `_control_for` reads
        # its names and attributes, not its polarity, so the lever is
        # named either way.
        yield node.orelse, node.test
    elif isinstance(node, ast.Match):
        yield from _match_blocks(node)
    # A nested def is scanned as its own function by the caller's `ast.walk`;
    # descending here would double-count it. A class body, though, executes
    # directly inside the enclosing function while its methods are scanned on
    # their own.
    elif isinstance(node, ast.ClassDef):
        yield node.body, condition
    elif not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        for block in _statement_lists(node):
            yield block, condition


def _statement_lists(node: ast.stmt) -> Iterator[list[ast.stmt]]:
    """The `body`, `orelse`, `finalbody` and handler bodies `node` has."""
    for field in ("body", "orelse", "finalbody"):
        nested = getattr(node, field, None)
        if isinstance(nested, list):
            yield nested
    for handler in getattr(node, "handlers", []) or []:
        yield handler.body


def _match_blocks(node: ast.Match) -> Iterator[tuple[list[ast.stmt], ast.expr]]:
    """Each `case` body; `ast.Match` keeps no `body` the generic walk reads.

    The condition is the case guard and the subject together, guard first, so
    a lever in either one is named.
    """
    for case in node.cases:
        condition: ast.expr = node.subject
        if case.guard is not None:
            condition = ast.BoolOp(op=ast.And(), values=[case.guard, node.subject])
        yield case.body, condition


def _function_exits(module: str, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[Gate]:
    """Every exit site in one function body."""
    found: list[tuple[tuple[str, str, int | None], ast.expr | None]] = []
    _scan_gates(fn.body, condition=None, out=found)
    if not found:
        return []
    flags = _click_flags(fn)
    args = fn.args
    params = {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
    return [
        Gate(
            module=module,
            function=fn.name,
            category=category,
            kind=kind,
            code=code,
            control=_control_for(condition, params, flags),
            is_command=_is_command(fn),
        )
        for (category, kind, code), condition in found
    ]


def _gates(facts: Iterable[_ModuleFacts]) -> tuple[tuple[Gate, ...], tuple[Gate, ...]]:
    """`(gates, errors)`.

    Only FUNCTION bodies are scanned, which is also what drops the
    `if __name__ == "__main__": sys.exit(main())` entry point: it is
    module-level, and it forwards a return value rather than stating a
    verdict, so counting it as a gate would inflate every Click project by
    exactly one.
    """
    sites = [
        site for f in facts for fn in f.all_functions for site in _function_exits(f.qualname, fn)
    ]
    sites.sort(key=lambda g: (g.module, g.function, g.kind, g.control))
    return (
        tuple(site for site in sites if site.category == "gate"),
        tuple(site for site in sites if site.category != "gate"),
    )

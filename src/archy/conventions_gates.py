"""Which findings fail a build, and which exits are bad input: the gate and error census."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import TypeGuard

from archy.conventions_collect import _ModuleFacts
from archy.conventions_models import Gate
from archy.conventions_namespace import _dotted

# Call/raise targets that end the process non-zero. `ctx.exit` and a bare
# `exit` are matched on their last dotted segment so any Click context
# variable name works, not just the conventional `ctx`. `parser.error(...)`
# (argparse, exits 2) is left out on purpose: `.error` is what a logger's
# method is called too, and that is far the more common call.
_EXIT_CALLS = frozenset({"sys.exit", "os._exit", "exit", "quit"})

# A site and the condition its own expression puts on it, if any.
_Site = tuple[tuple[str, str, int | None], ast.expr | None]


_ERROR_RAISES = frozenset({"ClickException", "Refusal", "UsageError", "Abort"})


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


def _status_argument(kind: str, call: ast.Call) -> ast.expr | None:
    """Read a single status, including Click's and Typer's `code=` spelling.

    Multiple arguments to `SystemExit(0, "x")` become a tuple, so the first
    argument alone cannot tell us whether the exit succeeded.
    """
    if len(call.args) == 1 and not call.keywords:
        return call.args[0]
    if kind == "SystemExit" or kind in _EXIT_CALLS:
        return None
    if not call.args and len(call.keywords) == 1 and call.keywords[0].arg == "code":
        return call.keywords[0].value
    return None


def _is_zero_status(arg: ast.expr | None) -> bool:
    if not isinstance(arg, ast.Constant):
        return False
    # Only an int (bool included) sets the status: `sys.exit(0.0)` prints the
    # float and exits 1.
    return arg.value is None or (isinstance(arg.value, int) and arg.value == 0)


def _exit_sites(node: ast.stmt) -> Iterator[_Site]:
    """`((category, kind, code), condition)` for each exit `node` itself makes.

    Framework errors delegate the status to the framework. Explicit exits
    (including Click's `Exit`, re-exported by Typer) carry the result instead.
    See `Gate` for why the split matters. The condition is the one the
    statement's own expression states (`ok or sys.exit(1)`), None when the
    exit is the whole statement.
    """
    if isinstance(node, ast.Raise) and node.exc is not None:
        site = _raise_site(node.exc)
        if site is not None:
            yield site, None
    elif isinstance(node, ast.Expr | ast.Return) and node.value is not None:
        yield from _expression_sites(node.value)


def _expression_sites(value: ast.expr) -> Iterator[_Site]:
    """The exit calls a statement's expression makes: whole, short-circuited or chosen."""
    for operand, condition in _operands(value):
        site = _call_site(operand) if isinstance(operand, ast.Call) else None
        if site is not None:
            yield site, condition


def _operands(value: ast.expr) -> list[tuple[ast.expr, ast.expr | None]]:
    """Each expression `value` may evaluate, with what decides whether it does.

    `return sys.exit(4)` exits like the bare call. In `ok or sys.exit(5)` the
    operands before the call decide whether it runs, and in
    `sys.exit(1) if bad else None` the test does.
    """
    if isinstance(value, ast.BoolOp):
        return [(operand, _all_of(value.values[:i])) for i, operand in enumerate(value.values)]
    if isinstance(value, ast.IfExp):
        return [(branch, value.test) for branch in (value.body, value.orelse)]
    return [(value, None)]


def _all_of(conditions: list[ast.expr]) -> ast.expr | None:
    """One expression holding every condition, nearest first; None for none.

    `_control_for` reads names and attributes, never the operator, so `and`
    only carries them.
    """
    if len(conditions) < 2:
        return conditions[0] if conditions else None
    return ast.BoolOp(op=ast.And(), values=conditions)


def _raise_site(exc: ast.expr) -> tuple[str, str, int | None] | None:
    """`_exit_site` for what a `raise` raises, called or bare."""
    call = exc if isinstance(exc, ast.Call) else None
    name = _dotted(exc.func if isinstance(exc, ast.Call) else exc).rsplit(".", 1)[-1]
    if name in {"SystemExit", "Exit"}:
        return _gate_site(name, call)
    return ("error", name, None) if name in _ERROR_RAISES else None


def _call_site(call: ast.Call) -> tuple[str, str, int | None] | None:
    """`_exit_site` for a call made as a statement."""
    dotted = _dotted(call.func)
    # `os.abort()` takes no status: the process dies on SIGABRT, never clean.
    if dotted == "os.abort":
        return "gate", dotted, None
    if dotted in _EXIT_CALLS or dotted.rsplit(".", 1)[-1] == "exit":
        return _gate_site(dotted, call)
    return None


def _gate_site(kind: str, call: ast.Call | None) -> tuple[str, str, int | None] | None:
    # Raising the class itself (e.g. `raise SystemExit`) also uses the default status.
    if call is None or not (call.args or call.keywords):
        return None
    status = _status_argument(kind, call)
    if _is_zero_status(status):
        return None
    code = (
        status.value if isinstance(status, ast.Constant) and isinstance(status.value, int) else None
    )
    return "gate", kind, code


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


@dataclass
class _Block:
    """One statement list being walked, and the condition on its next statement."""

    statements: Iterator[ast.stmt]
    condition: ast.expr | None


def _scan_gates(body: Iterable[ast.stmt], *, condition: ast.expr | None, out: list[_Site]) -> None:
    """Walk statements, remembering the innermost `if` test above each exit.

    A guard clause (`if not strict: return`) is a condition of every statement
    after it in its list, exactly as if they sat in its `else:`.
    """
    pending = [_Block(iter(body), condition)]
    while pending:
        block = pending[-1]
        node = next(block.statements, None)
        if node is None:
            pending.pop()
            continue
        sites = list(_exit_sites(node))
        out.extend((site, _nearest(own, block.condition)) for site, own in sites)
        if sites:
            continue
        for nested, guard in reversed(list(_nested_blocks(node, block.condition))):
            pending.append(_Block(iter(nested), guard))
        if _is_guard_clause(node):
            block.condition = _nearest(node.test, block.condition)


def _nearest(own: ast.expr | None, enclosing: ast.expr | None) -> ast.expr | None:
    """`own` and `enclosing` together, `own` first; whichever exists when one is None."""
    return _all_of([c for c in (own, enclosing) if c is not None])


def _is_guard_clause(node: ast.stmt) -> TypeGuard[ast.If]:
    """An `if` whose body ends by leaving quietly: `return`, `continue` or `break`.

    A body that ends in `raise` or an exit is not one. The statements after it
    do run only when its test is false, but turning that test on trades one
    failure for another, so it is no lever on the exit below.
    """
    return isinstance(node, ast.If) and isinstance(
        node.body[-1], ast.Return | ast.Continue | ast.Break
    )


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
    found: list[_Site] = []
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

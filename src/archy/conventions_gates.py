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
_NO_CODE_KEYWORD = frozenset({"SystemExit", "sys.exit", "os._exit"})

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
    # `sys.exit`, `os._exit` and `SystemExit` take no `code=`; the builtins do.
    if kind in _NO_CODE_KEYWORD:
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
    """The exit calls a statement's expression makes: whole, short-circuited or chosen.

    `return sys.exit(4)` exits like the bare call. In `ok or sys.exit(5)` the
    operands before the call decide whether it runs, and in
    `sys.exit(1) if bad else None` the test does.
    """
    if isinstance(value, ast.BoolOp):
        yield from _first_exit(value.values)
    elif isinstance(value, ast.IfExp):
        for branch in (value.body, value.orelse):
            yield from _site_under(branch, value.test)
    else:
        yield from _site_under(value, None)


def _site_under(value: ast.expr, condition: ast.expr | None) -> Iterator[_Site]:
    site = _call_site(value) if isinstance(value, ast.Call) else None
    if site is not None:
        yield site, condition


def _first_exit(operands: list[ast.expr]) -> Iterator[_Site]:
    """The first operand that exits, under the operands before it.

    Nothing after it is evaluated, so `a and sys.exit(2) and sys.exit(3)` has
    one exit, and `a and sys.exit(0) and sys.exit(3)` has none that fails.
    """
    first = next((i for i, operand in enumerate(operands) if _is_exit_call(operand)), None)
    if first is not None:
        yield from _site_under(operands[first], _all_of(operands[:first]))


def _all_of(conditions: list[ast.expr]) -> ast.expr | None:
    """One expression holding every condition; None for none.

    A lever is read from names and attributes, never the operator, so `and`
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


def _is_exit_call(value: ast.expr) -> bool:
    """A call that ends the process, whatever status it gives."""
    if not isinstance(value, ast.Call):
        return False
    dotted = _dotted(value.func)
    return dotted == "os.abort" or dotted in _EXIT_CALLS or dotted.rsplit(".", 1)[-1] == "exit"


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


def _flag_lever(names: list[str], flags: dict[str, str]) -> str | None:
    return next((f"flag:{flags[name]}" for name in names if name in flags), None)


def _config_lever(condition: ast.expr, roots: set[str] | None = None) -> str | None:
    """The first attribute read in the condition, by name.

    An attribute read beats a bare parameter: `config.fail_on_error` names
    the field a caller sets, where `param:config` only names the object it
    is reached through, which is not a lever anybody can turn.

    With `roots`, only an attribute of one of those names counts, and only one
    that is read: `path.exists()` and `log.warning("x")` are calls, and name
    no field a caller sets.
    """
    reads = [n for n in ast.walk(condition) if isinstance(n, ast.Attribute)]
    if roots is not None:
        called = {id(n.func) for n in ast.walk(condition) if isinstance(n, ast.Call)}
        reads = [n for n in reads if id(n) not in called]
    attrs = [_dotted(n) for n in reads if _dotted(n)]
    if roots is not None:
        attrs = [attr for attr in attrs if attr.partition(".")[0] in roots]
    return f"config:{min(attrs)}" if attrs else None


def _param_lever(names: list[str], params: set[str]) -> str | None:
    return next((f"param:{name}" for name in names if name in params), None)


class _Levers:
    """Reads the lever a test gives a caller, for one function."""

    def __init__(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        args = fn.args
        self._flags = _click_flags(fn)
        self._params = {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]}
        # What a caller passes. `self._done` is the object's own state.
        self._passed = self._params - {"self", "cls"}

    def enclosing(self, test: ast.expr) -> str | None:
        """The lever in the test of an `if` or a `case` the exit sits under."""
        names = [n.id for n in ast.walk(test) if isinstance(n, ast.Name)]
        return (
            _flag_lever(names, self._flags)
            or _config_lever(test)
            or _param_lever(names, self._params)
        )

    def beside(self, test: ast.expr | None) -> str | None:
        """The lever in a test the exit does not sit under: a guard clause above it,
        the operands that short-circuit it, or a conditional expression's test.

        Read more strictly than an enclosing test, because there are more of
        these and most are about something local. `if item.skipped: return`
        and `isinstance(x, collections.abc.Sequence)` name no lever: only an
        attribute of something the caller passes does.
        """
        if test is None:
            return None
        names = [n.id for n in ast.walk(test) if isinstance(n, ast.Name)]
        return (
            _flag_lever(names, self._flags)
            or _config_lever(test, self._passed)
            or _param_lever(names, self._passed)
        )


@dataclass
class _Block:
    """One statement list being walked, and what governs its next statement.

    `lever` is the one the enclosing `if` or `case` names, `guard` the one the
    nearest guard clause above names. They are kept apart because the first
    wins: a guard inside `if strict:` does not take the exit from `--strict`.
    """

    statements: Iterator[ast.stmt]
    lever: str | None
    guard: str | None = None


def _scan_gates(
    body: Iterable[ast.stmt], levers: _Levers
) -> list[tuple[tuple[str, str, int | None], str]]:
    """Each exit in `body` with its control: the nearest test that names a lever.

    Nearest is the exit's own short-circuit, then the `if` or `case` it sits
    under, then the guard clauses above it from the last one up. An enclosing
    `if` or `case` starts over with its own test alone, so one that names no
    lever leaves the exit `hardcoded` whatever stands above it.

    A guard clause (`if not strict: return`) governs every statement after it
    in its list and in the loops, `try` and `with` blocks there. It is read
    more strictly than an `else:` would be (see `_Levers.beside`).
    """
    found: list[tuple[tuple[str, str, int | None], str]] = []
    pending = [_Block(iter(body), None)]
    while pending:
        block = pending[-1]
        node = next(block.statements, None)
        if node is None:
            pending.pop()
        elif sites := list(_exit_sites(node)):
            found.extend(_controlled(sites, block.lever or block.guard, levers))
        else:
            pending.extend(reversed(list(_nested_blocks(node, block, levers))))
            block.guard = _guard_after(node, block.guard, levers)
    return found


def _controlled(
    sites: list[_Site], lever: str | None, levers: _Levers
) -> Iterator[tuple[tuple[str, str, int | None], str]]:
    """Each site with its control: its own short-circuit's lever, else the block's."""
    for site, own in sites:
        yield site, levers.beside(own) or lever or "hardcoded"


def _guard_after(node: ast.stmt, guard: str | None, levers: _Levers) -> str | None:
    """The guard's lever on the statements that follow `node` in its list."""
    if not _is_guard_clause(node):
        return guard
    return levers.beside(node.test) or guard


def _is_guard_clause(node: ast.stmt) -> TypeGuard[ast.If]:
    """An `if` whose body ends by returning, and not by returning an exit.

    A body that ends in `raise` or an exit is not one. The statements after it
    do run only when its test is false, but turning that test on trades one
    failure for another, so it is no lever on the exit below. Nor is one that
    ends in `continue` or `break`: that test picks which items a loop works on,
    not whether the function fails.
    """
    if not isinstance(node, ast.If):
        return False
    last = node.body[-1]
    return isinstance(last, ast.Return) and not list(_exit_sites(last))


def _nested_blocks(node: ast.stmt, outer: _Block, levers: _Levers) -> Iterator[_Block]:
    """Each statement list inside `node`, with what governs it."""
    if isinstance(node, ast.If):
        # The same test decides the `else:` branch; a lever is read from its
        # names and attributes, not its polarity, so it is named either way.
        inner = levers.enclosing(node.test)
        yield _Block(iter(node.body), inner)
        yield _Block(iter(node.orelse), inner)
    elif isinstance(node, ast.Match):
        yield from _match_blocks(node, levers)
    # A nested def is scanned as its own function by the caller's `ast.walk`;
    # descending here would double-count it. A class body, though, executes
    # directly inside the enclosing function while its methods are scanned on
    # their own.
    elif isinstance(node, ast.ClassDef):
        yield _Block(iter(node.body), outer.lever, outer.guard)
    elif not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        for block in _statement_lists(node):
            yield _Block(iter(block), outer.lever, outer.guard)


def _statement_lists(node: ast.stmt) -> Iterator[list[ast.stmt]]:
    """The `body`, `orelse`, `finalbody` and handler bodies `node` has."""
    for field in ("body", "orelse", "finalbody"):
        nested = getattr(node, field, None)
        if isinstance(nested, list):
            yield nested
    for handler in getattr(node, "handlers", []) or []:
        yield handler.body


def _match_blocks(node: ast.Match, levers: _Levers) -> Iterator[_Block]:
    """Each `case` body; `ast.Match` keeps no `body` the generic walk reads.

    The test is the case guard and the subject together, guard first, so a
    lever in either one is named.
    """
    for case in node.cases:
        test: ast.expr = node.subject
        if case.guard is not None:
            test = ast.BoolOp(op=ast.And(), values=[case.guard, node.subject])
        yield _Block(iter(case.body), levers.enclosing(test))


def _function_exits(module: str, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[Gate]:
    """Every exit site in one function body."""
    return [
        Gate(
            module=module,
            function=fn.name,
            category=category,
            kind=kind,
            code=code,
            control=control,
            is_command=_is_command(fn),
        )
        for (category, kind, code), control in _scan_gates(fn.body, _Levers(fn))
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

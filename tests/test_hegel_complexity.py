"""Per-function cyclomatic complexity against a reference count over CPython's `ast`.

The rule, from the `archy.complexity` docstring: 1 plus one per `if`/`elif`,
loop, `except`, refutable or guarded `case`, conditional expression, extra
`and`/`or` operand, and comprehension `for` and `if`. An unguarded `case _:` or
bare capture `case name:` adds nothing, like `else:`. A `case` guard is an `if`
clause and counts too.
A nested `def` or `class` contributes nothing to the function around it, apart
from the decorators written above it, which run there.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Callable

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.complexity import compute_function_complexity
from tests.hegel_support import hegel_test

EXPRESSIONS = (
    "name",
    "and",
    "or",
    "ternary",
    "listcomp",
    "genexp",
    "dictcomp",
    "lambda",
    "call",
    "fstring",
    "fspec",
    "string",
    "not",
)
STATEMENTS = (
    "expr",
    "assert",
    "if",
    "for",
    "async_for",
    "while",
    "try",
    "try_star",
    "match",
    "with",
    "def",
    "decorated_def",
    "class",
)


FSTRINGS = ("fstring", "fspec")
# Kinds that are one fixed piece of text around at most one inner expression.
WRAPPERS = {
    "lambda": "(lambda: {})",
    "fstring": 'f"a {{ {} }} if and or for"',
    "fspec": 'f"{{x:{{ {} }}}}"',
    "not": "(not {})",
}
ATOMS = {"name": "x", "string": "'if a and b else c'"}

Sub = Callable[[], str]


def indent(lines: list[str]) -> list[str]:
    return ["    " + line for line in lines]


class Expressions:
    """Draws source text, counting in `shapes` what it drew."""

    def __init__(self, tc: hegel.TestCase, shapes: Counter[str]) -> None:
        self.tc = tc
        self.shapes = shapes

    def expression(self, depth: int, in_fstring: bool = False) -> str:
        kind = self.tc.draw(gs.sampled_from(EXPRESSIONS)) if depth else "name"
        # Python 3.11 cannot nest one `"` f-string inside another.
        if in_fstring and kind in FSTRINGS:
            kind = "name"
        self.shapes[kind] += 1
        inner = in_fstring or kind in FSTRINGS
        return self._render(kind, lambda: self.expression(depth - 1, inner))

    def _render(self, kind: str, sub: Sub) -> str:
        if kind in ATOMS:
            return ATOMS[kind]
        if kind in WRAPPERS:
            return WRAPPERS[kind].format(sub())
        return self._compound(kind, sub)

    def _compound(self, kind: str, sub: Sub) -> str:
        if kind in ("and", "or"):
            parts = [sub() for _ in range(self.tc.draw(gs.integers(2, 4)))]
            return "(" + f" {kind} ".join(parts) + ")"
        if kind == "ternary":
            return f"({sub()} if {sub()} else {sub()})"
        if kind == "call":
            return f"f({sub()}, key={sub()})"
        return self._comprehension(kind, sub)

    def _comprehension(self, kind: str, sub: Sub) -> str:
        clauses = ""
        for i in range(self.tc.draw(gs.integers(1, 2))):
            clauses += f" for v{i} in {sub()}"
            clauses += "".join(f" if {sub()}" for _ in range(self.tc.draw(gs.integers(0, 2))))
        if kind == "dictcomp":
            return f"{{{sub()}: 1{clauses}}}"
        left, right = "[]" if kind == "listcomp" else "()"
        return f"{left}{sub()}{clauses}{right}"


class Statements(Expressions):
    def block(self, depth: int) -> list[str]:
        out: list[str] = []
        for _ in range(self.tc.draw(gs.integers(1, 2))):
            out += self.statement(depth)
        return out

    def statement(self, depth: int) -> list[str]:
        kind = self.tc.draw(gs.sampled_from(STATEMENTS)) if depth else "expr"
        self.shapes[kind] += 1
        render = {
            "expr": self._expr,
            "assert": self._assert,
            "if": self._if,
            "for": self._for,
            "async_for": self._async_for,
            "while": self._while,
            "try": self._try,
            "try_star": self._try_star,
            "match": self._match,
            "with": self._with,
            "def": self._def,
            "decorated_def": self._decorated_def,
            "class": self._class,
        }[kind]
        return render(depth)

    def _value(self) -> str:
        return self.expression(2)

    def _body(self, depth: int) -> list[str]:
        return indent(self.block(depth - 1))

    def _maybe(self, header: str, depth: int) -> list[str]:
        if not self.tc.draw(gs.booleans()):
            return []
        self.shapes[header] += 1
        return [header, *self._body(depth)]

    def _expr(self, depth: int) -> list[str]:
        return [f"y = {self._value()}  # if and or"]

    def _assert(self, depth: int) -> list[str]:
        return [f"assert {self._value()}, {self._value()}"]

    def _if(self, depth: int) -> list[str]:
        out = [f"if {self._value()}:", *self._body(depth)]
        for _ in range(self.tc.draw(gs.integers(0, 2))):
            self.shapes["elif"] += 1
            out += [f"elif {self._value()}:", *self._body(depth)]
        return out + self._maybe("else:", depth)

    def _loop(self, header: str, depth: int) -> list[str]:
        return [header, *self._body(depth), *self._maybe("else:", depth)]

    def _for(self, depth: int) -> list[str]:
        return self._loop(f"for i in {self._value()}:", depth)

    def _async_for(self, depth: int) -> list[str]:
        return self._loop(f"async for i in {self._value()}:", depth)

    def _while(self, depth: int) -> list[str]:
        return self._loop(f"while {self._value()}:", depth)

    def _handled(self, star: str, depth: int) -> list[str]:
        out = ["try:", *self._body(depth)]
        handlers = self.tc.draw(gs.integers(1, 2))
        for _ in range(handlers):
            out += [f"except{star} ValueError:", *self._body(depth)]
        return out + self._maybe("else:", depth) + self._maybe("finally:", depth)

    def _try(self, depth: int) -> list[str]:
        return self._handled("", depth)

    def _try_star(self, depth: int) -> list[str]:
        return self._handled("*", depth)

    def _match(self, depth: int) -> list[str]:
        out = [f"match {self._value()}:"]
        for i in range(self.tc.draw(gs.integers(1, 3))):
            out += indent(self._case(i, depth))
        return out

    def _case(self, i: int, depth: int) -> list[str]:
        guard = f" if {self._value()}" if self.tc.draw(gs.booleans()) else ""
        self.shapes["guard"] += bool(guard)
        pattern = self.tc.draw(gs.sampled_from((f"{i}", "_", f"[a, {i}]", f"{i} | 9")))
        return [f"case {pattern}{guard}:", *self._body(depth)]

    def _with(self, depth: int) -> list[str]:
        return [f"with {self._value()} as w:", *self._body(depth)]

    def _class(self, depth: int) -> list[str]:
        attributes = self._body(depth)
        method = indent(["def method(self):", *self._body(depth)])
        return ["class Inner:", *attributes, *method]

    def _def(self, depth: int) -> list[str]:
        keyword = "async def" if self.tc.draw(gs.booleans()) else "def"
        return [f"{keyword} nested(a={self._value()}):", *self._body(depth)]

    def _decorated_def(self, depth: int) -> list[str]:
        decorator = f"@deco({self._value()})"
        return [decorator, *self._def(depth)]


@hegel.composite
def modules(tc: hegel.TestCase, shapes: Counter[str]) -> str:
    draw = Statements(tc, shapes)
    out: list[str] = []
    for index in range(tc.draw(gs.integers(1, 2))):
        function = [
            f"def top{index}(a={draw.expression(1)}):",
            *indent(draw.block(3)),
        ]
        if tc.draw(gs.booleans()):
            function = ["class Outer:", *indent(function)]
        out += function
    return "\n".join(out) + "\n"


SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def own_branches(node: ast.AST) -> int:
    """What `node` itself adds, not counting its children."""
    if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp)):
        return 1
    if isinstance(node, ast.ExceptHandler):
        return 1
    if isinstance(node, ast.match_case):
        if (
            node.guard is None
            and isinstance(node.pattern, ast.MatchAs)
            and node.pattern.pattern is None
        ):
            return 0
        return 1 + bool(node.guard)
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    return 0


def branches(node: ast.AST) -> int:
    if isinstance(node, SCOPES):
        return sum(branches(d) for d in node.decorator_list)
    return own_branches(node) + sum(branches(child) for child in ast.iter_child_nodes(node))


def reference(source: str) -> dict[tuple[int, str], int]:
    """(line, qualified name) -> complexity, from CPython's tree."""
    out: dict[tuple[int, str], int] = {}

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        if isinstance(node, SCOPES):
            record(node, scope)
            scope = (*scope, node.name)
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    def record(node: ast.AST, scope: tuple[str, ...]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = ".".join((*scope, node.name))
            out[node.lineno, name] = 1 + sum(branches(child) for child in node.body)

    visit(ast.parse(source), ())
    return out


def test_complexity_matches_the_reference_count() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        source = tc.draw(modules(shapes))
        rows = compute_function_complexity(source.encode())
        assert {(f.line, f.qualified_name): f.cyclomatic for f in rows} == reference(source), source

    run()
    wanted = {*EXPRESSIONS, *STATEMENTS, "elif", "else:", "finally:", "guard"}
    assert wanted <= {k for k, v in shapes.items() if v}, shapes

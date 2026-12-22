"""Per-function cyclomatic complexity against a reference count over CPython's `ast`.

The rule, from the `archy.complexity` docstring: 1 plus one per `if`/`elif`,
loop, `except`, `case`, conditional expression, extra `and`/`or` operand, and
comprehension `for` and `if`. A `case` guard is an `if` clause and counts too.
A nested `def` or `class` contributes nothing to the function around it, apart
from the decorators written above it, which run there.
"""

from __future__ import annotations

import ast
from collections import Counter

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


def expression(
    tc: hegel.TestCase, shapes: Counter[str], depth: int, in_fstring: bool = False
) -> str:
    kind = tc.draw(gs.sampled_from(EXPRESSIONS)) if depth else "name"
    # Python 3.11 cannot nest one `"` f-string inside another.
    if in_fstring and kind in ("fstring", "fspec"):
        kind = "name"
    shapes[kind] += 1

    def sub() -> str:
        return expression(tc, shapes, depth - 1, in_fstring or kind in ("fstring", "fspec"))

    if kind in ("and", "or"):
        parts = [sub() for _ in range(tc.draw(gs.integers(2, 4)))]
        return "(" + f" {kind} ".join(parts) + ")"
    if kind == "ternary":
        return f"({sub()} if {sub()} else {sub()})"
    if kind in ("listcomp", "genexp", "dictcomp"):
        clauses = ""
        for i in range(tc.draw(gs.integers(1, 2))):
            clauses += f" for v{i} in {sub()}"
            clauses += "".join(f" if {sub()}" for _ in range(tc.draw(gs.integers(0, 2))))
        if kind == "dictcomp":
            return f"{{{sub()}: 1{clauses}}}"
        left, right = "[]" if kind == "listcomp" else "()"
        return f"{left}{sub()}{clauses}{right}"
    if kind == "lambda":
        return f"(lambda: {sub()})"
    if kind == "call":
        return f"f({sub()}, key={sub()})"
    if kind == "fstring":
        return f'f"a {{ {sub()} }} if and or for"'
    if kind == "fspec":
        return f'f"{{x:{{ {sub()} }}}}"'
    if kind == "string":
        return "'if a and b else c'"
    if kind == "not":
        return f"(not {sub()})"
    return "x"


def indent(lines: list[str]) -> list[str]:
    return ["    " + line for line in lines]


def block(tc: hegel.TestCase, shapes: Counter[str], depth: int) -> list[str]:
    out: list[str] = []
    for _ in range(tc.draw(gs.integers(1, 2))):
        out += statement(tc, shapes, depth)
    return out


def statement(tc: hegel.TestCase, shapes: Counter[str], depth: int) -> list[str]:
    kind = tc.draw(gs.sampled_from(STATEMENTS)) if depth else "expr"
    shapes[kind] += 1

    def expr() -> str:
        return expression(tc, shapes, 2)

    def body() -> list[str]:
        return indent(block(tc, shapes, depth - 1))

    def maybe(header: str) -> list[str]:
        if not tc.draw(gs.booleans()):
            return []
        shapes[header] += 1
        return [header, *body()]

    if kind == "expr":
        return [f"y = {expr()}  # if and or"]
    if kind == "assert":
        return [f"assert {expr()}, {expr()}"]
    if kind == "if":
        out = [f"if {expr()}:", *body()]
        for _ in range(tc.draw(gs.integers(0, 2))):
            shapes["elif"] += 1
            out += [f"elif {expr()}:", *body()]
        return out + maybe("else:")
    if kind in ("for", "async_for"):
        keyword = "async for" if kind == "async_for" else "for"
        return [f"{keyword} i in {expr()}:", *body(), *maybe("else:")]
    if kind == "while":
        return [f"while {expr()}:", *body(), *maybe("else:")]
    if kind in ("try", "try_star"):
        star = "*" if kind == "try_star" else ""
        out = ["try:", *body()]
        handlers = tc.draw(gs.integers(1, 2))
        for _ in range(handlers):
            out += [f"except{star} ValueError:", *body()]
        return out + maybe("else:") + maybe("finally:")
    if kind == "match":
        out = [f"match {expr()}:"]
        for i in range(tc.draw(gs.integers(1, 3))):
            guard = f" if {expr()}" if tc.draw(gs.booleans()) else ""
            shapes["guard"] += bool(guard)
            pattern = tc.draw(gs.sampled_from((f"{i}", "_", f"[a, {i}]", f"{i} | 9")))
            out += indent([f"case {pattern}{guard}:", *body()])
        return out
    if kind == "with":
        return [f"with {expr()} as w:", *body()]
    if kind == "class":
        return ["class Inner:", *body(), *indent(["def method(self):", *body()])]
    prefix = [f"@deco({expr()})"] if kind == "decorated_def" else []
    keyword = "async def" if tc.draw(gs.booleans()) else "def"
    return [*prefix, f"{keyword} nested(a={expr()}):", *body()]


@hegel.composite
def modules(tc: hegel.TestCase, shapes: Counter[str]) -> str:
    out: list[str] = []
    for index in range(tc.draw(gs.integers(1, 2))):
        function = [
            f"def top{index}(a={expression(tc, shapes, 1)}):",
            *indent(block(tc, shapes, 3)),
        ]
        if tc.draw(gs.booleans()):
            function = ["class Outer:", *indent(function)]
        out += function
    return "\n".join(out) + "\n"


def reference(source: str) -> dict[tuple[int, str], int]:
    """(line, qualified name) -> complexity, from CPython's tree."""
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    out: dict[tuple[int, str], int] = {}

    def branches(node: ast.AST) -> int:
        if isinstance(node, scopes):
            return sum(branches(d) for d in node.decorator_list)
        own = 0
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp)):
            own = 1
        elif isinstance(node, (ast.ExceptHandler, ast.match_case)):
            own = 1 + bool(getattr(node, "guard", None))
        elif isinstance(node, ast.BoolOp):
            own = len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            own = 1 + len(node.ifs)
        return own + sum(branches(child) for child in ast.iter_child_nodes(node))

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        if isinstance(node, scopes):
            if not isinstance(node, ast.ClassDef):
                name = ".".join((*scope, node.name))
                out[node.lineno, name] = 1 + sum(branches(child) for child in node.body)
            scope = (*scope, node.name)
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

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

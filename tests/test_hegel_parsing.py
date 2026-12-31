"""Import extraction against CPython's `ast`, over generated source.

The oracle is `ast.parse`: what CPython says each `import` statement names, on
which line, and whether it sits inside a function or under `if TYPE_CHECKING:`.
Source is generated with the spellings a hand-written fixture tends to miss
(parentheses, backslash continuations, spaces between dots, `;`, CR line ends,
import text inside strings and comments).
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.parser import parse_source
from tests.hegel_support import hegel_test

NAMES = ("alpha", "beta", "gamma")
# (header lines, what follows the body) for every block a statement can sit in.
BLOCKS = (
    ("if flag:", ""),
    ("if TYPE_CHECKING:", ""),
    ("if typing.TYPE_CHECKING:", ""),
    ("if not TYPE_CHECKING:", ""),
    ("if TYPE_CHECKING:\n{pad}    pass\n{pad}else:", ""),
    ("if flag:\n{pad}    pass\n{pad}elif TYPE_CHECKING:", ""),
    ("if not TYPE_CHECKING:\n{pad}    pass\n{pad}else:", ""),
    ("if flag:\n{pad}    pass\n{pad}else:", ""),
    ("try:", "except ImportError:\n{pad}    pass"),
    ("try:\n{pad}    pass\nX{pad}except ImportError:", ""),
    ("class Holder:", ""),
    ("def run():", ""),
    ("async def run():", ""),
    ("for item in ():", ""),
    ("while flag:", ""),
    ("with flag:", ""),
    ("match flag:\n{pad}    case 1:", ""),
)


def dotted(tc: hegel.TestCase) -> str:
    return ".".join(tc.draw(gs.lists(gs.sampled_from(NAMES), min_size=1, max_size=3)))


def alias(tc: hegel.TestCase, name: str) -> str:
    return f"{name} as al_{tc.draw(gs.sampled_from(NAMES))}" if tc.draw(gs.booleans()) else name


def plain_import(tc: hegel.TestCase) -> str:
    parts = [alias(tc, dotted(tc)) for _ in range(tc.draw(gs.integers(1, 3)))]
    return "import " + ", ".join(parts)


def from_head(tc: hegel.TestCase, shapes: Counter[str]) -> str:
    """`from <dots><module> import `, with the spellings the dots and module allow."""
    level = tc.draw(gs.integers(0, 3))
    spaced = level > 1 and tc.draw(gs.booleans())
    dots = (" " if spaced else "").join("." * level)
    module = from_module(tc, shapes, level)
    shapes["relative" if level else "absolute_from"] += 1
    return f"from {dots}{module} import "


def from_module(tc: hegel.TestCase, shapes: Counter[str], level: int) -> str:
    module = dotted(tc) if level == 0 or tc.draw(gs.booleans()) else ""
    if module and tc.draw(gs.booleans()):
        shapes["spaced_dots"] += 1
        module = " . ".join(module.split("."))
    return module


def import_line(tc: hegel.TestCase, shapes: Counter[str]) -> str:
    if tc.draw(gs.booleans()):
        shapes["plain"] += 1
        return plain_import(tc)
    head = from_head(tc, shapes)
    if tc.draw(gs.integers(0, 4)) == 0:
        shapes["star"] += 1
        return head + "*"
    names = [
        alias(tc, n) for n in tc.draw(gs.lists(gs.sampled_from(NAMES), min_size=1, max_size=3))
    ]
    layout = tc.draw(gs.sampled_from(("flat", "parens", "backslash")))
    shapes[layout] += 1
    if layout == "parens":
        return head + "(\n    " + ",  # note\n    ".join(names) + ",\n)"
    return head + (", \\\n    " if layout == "backslash" else ", ").join(names)


@hegel.composite
def sources(tc: hegel.TestCase, shapes: Counter[str]) -> bytes:
    chunks = ["flag = 0", '"""\nimport not_an_import\n"""', "# from nowhere import nothing"]
    for _ in range(tc.draw(gs.integers(1, 4))):
        blocks = tc.draw(gs.lists(gs.sampled_from(BLOCKS), max_size=2))
        statement = import_line(tc, shapes)
        if tc.draw(gs.integers(0, 3)) == 0:
            shapes["semicolon"] += 1
            statement = f"x = 1; {statement}"
        shapes.update(head for head, _ in blocks)
        chunks.append(nest(blocks, statement))
    newline = tc.draw(gs.sampled_from(("\n", "\r\n", "\r")))
    shapes[repr(newline)] += 1
    return ("\n".join(chunks) + "\n").replace("\n", newline).encode()


def nest(blocks: list[tuple[str, str]], statement: str) -> str:
    """`statement` inside `blocks`, outermost first, indented consistently."""
    if not blocks:
        return statement
    (head, tail), rest = blocks[0], blocks[1:]
    step = "        " if head.startswith("match") else "    "
    inner = "\n".join(step + line for line in nest(rest, statement).split("\n"))
    # An `X` marks a line that must be dedented back to the block's own level.
    head = head.replace("\nX", "\n").format(pad="")
    text = f"{head}\n{inner}"
    return f"{text}\n{tail.format(pad='')}" if tail else text


class ImportWalk:
    """Every import in a tree, with whether it is guarded and whether it is deferred."""

    def __init__(self, source: str) -> None:
        self.lines = source.splitlines()
        self.out: list[tuple] = []

    def never_true(self, test: ast.expr) -> bool:
        return ast.unparse(test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING")

    def walk(self, node: ast.AST, deferred: bool, guarded: bool) -> None:
        self.record(node, deferred, guarded)
        for field, child in children(node):
            self.walk(child, *self.flags_of(node, field, deferred, guarded))

    def flags_of(
        self, node: ast.AST, field: str, deferred: bool, guarded: bool
    ) -> tuple[bool, bool]:
        """(deferred, guarded) for the statements under `field` of `node`."""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # A `def` under a guard is never made, so its body never runs either (#1827).
            return True, guarded
        return deferred, guarded or self.guards(node, field)

    def guards(self, node: ast.AST, field: str) -> bool:
        """Whether the branch `field` of `node` never runs. An `elif` is an `ast.If`
        in the `orelse` of the one above, so its body is judged like any `if` (#1827)."""
        if not isinstance(node, ast.If):
            return False
        if field == "body":
            return self.never_true(node.test)
        always = isinstance(node.test, ast.UnaryOp) and isinstance(node.test.op, ast.Not)
        return field == "orelse" and always and self.never_true(node.test.operand)

    def record(self, node: ast.AST, deferred: bool, guarded: bool) -> None:
        if isinstance(node, ast.Import):
            for a in node.names:
                aliases = (a.asname,) if a.asname else ()
                self.out.append((node.lineno, a.name, (), aliases, False, guarded, deferred))
        elif isinstance(node, ast.ImportFrom):
            names, aliases = from_names(node)
            module = "." * node.level + (node.module or "")
            row = (node.lineno, module, names, aliases, node.level > 0, guarded, deferred)
            self.out.append(row)


def children(node: ast.AST) -> Iterator[tuple[str, ast.AST]]:
    for field, value in ast.iter_fields(node):
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST):
                yield field, child


def from_names(node: ast.ImportFrom) -> tuple[tuple, tuple]:
    """(names, aliases); a star import names neither."""
    if [a.name for a in node.names] == ["*"]:
        return (), ()
    return tuple(a.name for a in node.names), tuple(a.asname for a in node.names)


def expected_imports(source: str) -> list[tuple]:
    """What CPython's parser says, with archy's two flags worked out from the tree."""
    walk = ImportWalk(source)
    walk.walk(ast.parse(source), False, False)
    return sorted(walk.out, key=repr)


def found_imports(result) -> list[tuple]:
    rows = (
        (
            r.line,
            r.module,
            r.imported_names,
            r.imported_aliases,
            r.is_relative,
            r.type_checking,
            r.deferred,
        )
        for r in result.imports
    )
    return sorted(rows, key=repr)


def test_imports_match_cpython_ast() -> None:
    shapes: Counter[str] = Counter()
    flags: Counter[tuple[bool, bool]] = Counter()

    @hegel_test(test_cases=250)
    def run(tc: hegel.TestCase) -> None:
        source = tc.draw(sources(shapes))
        text = source.decode().replace("\r\n", "\n").replace("\r", "\n")
        expected = expected_imports(text)
        result = parse_source(source)
        assert found_imports(result) == expected, text
        assert not result.has_errors, text
        flags.update((row[5], row[6]) for row in expected)

    run()
    wanted = {"plain", "relative", "absolute_from", "star", "parens", "backslash", "semicolon"}
    wanted |= {"spaced_dots", repr("\n"), repr("\r\n"), repr("\r")}
    assert wanted | {head for head, _ in BLOCKS} <= set(shapes), shapes
    # (True, True) is an import in a `def` under a guard: deferred and never run (#1827).
    assert set(flags) == {(False, False), (True, False), (False, True), (True, True)}, flags


def check_lazy(tc: hegel.TestCase, shapes: Counter[str]) -> None:
    statement = import_line(tc, shapes)
    tc.assume("*" not in statement)  # a lazy star import is not legal
    nested = tc.draw(gs.booleans())
    shapes["nested" if nested else "top"] += 1
    head = "if flag:\n    " if nested else ""
    expected = [(*row[:6], True) for row in expected_imports(head + statement)]
    result = parse_source(f"{head}lazy {statement}\n".encode())
    assert found_imports(result) == sorted(expected, key=repr), statement
    assert not result.has_errors, statement


def test_lazy_imports_are_deferred() -> None:
    """PEP 810: `lazy import x` names what `import x` names, and does not run yet.

    CPython here cannot parse `lazy`, so the oracle reads the same line without it.
    """
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=60)
    def run(tc: hegel.TestCase) -> None:
        check_lazy(tc, shapes)

    run()
    assert all(shapes[k] for k in ("top", "nested", "plain", "relative")), shapes

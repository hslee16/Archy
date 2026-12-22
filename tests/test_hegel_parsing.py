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


def import_line(tc: hegel.TestCase, shapes: Counter[str]) -> str:
    if tc.draw(gs.booleans()):
        shapes["plain"] += 1
        parts = [alias(tc, dotted(tc)) for _ in range(tc.draw(gs.integers(1, 3)))]
        return "import " + ", ".join(parts)
    level = tc.draw(gs.integers(0, 3))
    spaced = level > 1 and tc.draw(gs.booleans())
    dots = (" " if spaced else "").join("." * level)
    module = dotted(tc) if level == 0 or tc.draw(gs.booleans()) else ""
    if module and tc.draw(gs.booleans()):
        shapes["spaced_dots"] += 1
        module = " . ".join(module.split("."))
    shapes["relative" if level else "absolute_from"] += 1
    head = f"from {dots}{module} import "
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


def expected_imports(source: str) -> list[tuple]:
    """What CPython's parser says, with archy's two flags worked out from the tree."""
    tree = ast.parse(source)
    lines = source.splitlines()
    out: list[tuple] = []

    def is_guard(node: ast.If) -> bool:
        # An `elif` is an `ast.If` too; only a written `if` is a guard.
        if not lines[node.lineno - 1].encode()[node.col_offset :].startswith(b"if "):
            return False
        return ast.unparse(node.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING")

    def walk(node: ast.AST, deferred: bool, guarded: bool) -> None:
        if isinstance(node, ast.Import):
            for a in node.names:
                aliases = (a.asname,) if a.asname else ()
                out.append((node.lineno, a.name, (), aliases, False, guarded, deferred))
        elif isinstance(node, ast.ImportFrom):
            star = [a.name for a in node.names] == ["*"]
            names = () if star else tuple(a.name for a in node.names)
            aliases = () if star else tuple(a.asname for a in node.names)
            module = "." * node.level + (node.module or "")
            out.append((node.lineno, module, names, aliases, node.level > 0, guarded, deferred))
        in_function = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        for field, value in ast.iter_fields(node):
            for child in value if isinstance(value, list) else [value]:
                if not isinstance(child, ast.AST):
                    continue
                if in_function:
                    walk(child, True, False)
                elif isinstance(node, ast.If) and field == "body" and is_guard(node):
                    walk(child, deferred, True)
                else:
                    walk(child, deferred, guarded)

    walk(tree, False, False)
    return sorted(out, key=repr)


def test_imports_match_cpython_ast() -> None:
    shapes: Counter[str] = Counter()
    flags: Counter[tuple[bool, bool]] = Counter()

    @hegel_test(test_cases=250)
    def run(tc: hegel.TestCase) -> None:
        source = tc.draw(sources(shapes))
        text = source.decode().replace("\r\n", "\n").replace("\r", "\n")
        expected = expected_imports(text)
        result = parse_source(source)
        actual = sorted(
            (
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
            ),
            key=repr,
        )
        assert actual == expected, text
        assert not result.has_errors, text
        flags.update((row[5], row[6]) for row in expected)

    run()
    wanted = {"plain", "relative", "absolute_from", "star", "parens", "backslash", "semicolon"}
    wanted |= {"spaced_dots", repr("\n"), repr("\r\n"), repr("\r")}
    assert wanted | {head for head, _ in BLOCKS} <= set(shapes), shapes
    assert set(flags) == {(False, False), (True, False), (False, True)}, flags


def test_lazy_imports_are_deferred() -> None:
    """PEP 810: `lazy import x` names what `import x` names, and does not run yet.

    CPython here cannot parse `lazy`, so the oracle reads the same line without it.
    """
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=60)
    def run(tc: hegel.TestCase) -> None:
        statement = import_line(tc, shapes)
        tc.assume("*" not in statement)  # a lazy star import is not legal
        nested = tc.draw(gs.booleans())
        shapes["nested" if nested else "top"] += 1
        head = "if flag:\n    " if nested else ""
        expected = [(*row[:6], True) for row in expected_imports(head + statement)]
        result = parse_source(f"{head}lazy {statement}\n".encode())
        actual = [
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
        ]
        assert sorted(actual, key=repr) == sorted(expected, key=repr), statement
        assert not result.has_errors, statement

    run()
    assert all(shapes[k] for k in ("top", "nested", "plain", "relative")), shapes

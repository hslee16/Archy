"""The operator catalogue of `bench/mutate.py`: where a source file can be broken.

Sites come from the syntax tree, so strings and comments are never mutated, and
each mutant is one span replacement:

- comparisons: `==`/`!=` swapped, `>=`/`>` and `<=`/`<` swapped, `in`/`not in` swapped
- `and`/`or` swapped, and a `not` removed
- constants: `True`/`False` flipped, a number raised by one
- returns: `return <expr>` becomes `return None` (a `True`, `False` or `None` return
  is left to the constant flip)

Annotations are skipped: a plain one under `from __future__ import annotations` is
never evaluated, so a mutant of it would be equivalent. The skip is wider than that:
pydantic and the MCP tool signatures do evaluate theirs, so a bound written there
(`Field(ge=0)`) is not mutated. No other equivalent mutant is detected; whether two
operands can differ at a site depends on run-time values, which the tree does not
carry, and a guess would hide real gaps (#894).

archy:owns        Mutant, NotApplied, apply, mutants
"""

from __future__ import annotations

import ast
import io
import itertools
import tokenize
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, ConfigDict

COMPARISONS = {
    "==": ("!=", "equality flipped"),
    "!=": ("==", "inequality flipped"),
    ">=": (">", "boundary loosened"),
    "<=": ("<", "boundary loosened"),
    ">": (">=", "boundary widened"),
    "<": ("<=", "boundary widened"),
    "in": ("not in", "membership flipped"),
    "not in": ("in", "membership flipped"),
}
BOOLEANS = {"and": ("or", "and -> or"), "or": ("and", "or -> and")}
_ANNOTATIONS = ("annotation", "returns")  # the fields that hold one


class Mutant(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: Path
    line: int  # 0-based first line of the replaced span
    last: int  # 0-based last line of it
    start: int  # character offsets into the source
    end: int
    old: str
    new: str
    label: str


class NotApplied(Exception):
    """The mutant would leave the program as it was, or not a program at all."""


class _Source:
    def __init__(self, path: Path, text: str) -> None:
        self.path = path
        self.text = text
        # Split on `\n` only, as the parser counts lines; `splitlines` also splits on form feeds.
        self.lines = io.StringIO(text).readlines()
        self.starts = list(itertools.accumulate(map(len, self.lines), initial=0))
        self.tokens = [
            (self.offset(t.start), self.offset(t.end), t.string)
            for t in tokenize.generate_tokens(io.StringIO(text).readline)
            if t.type in (tokenize.OP, tokenize.NAME)
        ]

    def offset(self, position: tuple[int, int]) -> int:
        row, column = position
        return self.starts[row - 1] + column

    def span(self, node: ast.expr) -> tuple[int, int]:
        """Character offsets of `node`; the tree's columns count UTF-8 bytes."""

        def at(row: int, column: int) -> int:
            return self.offset((row, len(self.lines[row - 1].encode()[:column].decode())))

        assert node.end_lineno is not None and node.end_col_offset is not None
        return at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset)

    def mutant(self, start: int, end: int, new: str, label: str) -> Mutant:
        line = self.text.count("\n", 0, start)
        last = line + self.text.count("\n", start, end)
        return Mutant(
            path=self.path,
            line=line,
            last=last,
            start=start,
            end=end,
            old=self.text[start:end],
            new=new,
            label=label,
        )

    def operator(
        self, left: ast.expr, right: ast.expr, table: dict[str, tuple[str, str]]
    ) -> Iterator[Mutant]:
        """The operator written between two operands, if `table` names it."""
        low, high = self.span(left)[1], self.span(right)[0]
        words = ("not", "in", *table)
        found = [t for t in self.tokens if low <= t[0] and t[1] <= high and t[2] in words]
        if found and (entry := table.get(" ".join(t[2] for t in found))):
            yield self.mutant(found[0][0], found[-1][1], *entry)


def _children(node: ast.AST) -> Iterator[ast.AST]:
    """The direct child nodes, annotations left out."""
    fields = (value for name, value in ast.iter_fields(node) if name not in _ANNOTATIONS)
    for value in fields:
        items = value if isinstance(value, list) else [value]
        yield from (item for item in items if isinstance(item, ast.AST))


def _walk(node: ast.AST) -> Iterator[ast.AST]:
    """`ast.walk` without annotations."""
    yield node
    for child in _children(node):
        yield from _walk(child)


def _compare(source: _Source, node: ast.Compare) -> Iterator[Mutant]:
    for left, right in itertools.pairwise([node.left, *node.comparators]):
        yield from source.operator(left, right, COMPARISONS)


def _boolean(source: _Source, node: ast.BoolOp) -> Iterator[Mutant]:
    for left, right in itertools.pairwise(node.values):
        yield from source.operator(left, right, BOOLEANS)


def _negation(source: _Source, node: ast.UnaryOp) -> Iterator[Mutant]:
    start = source.span(node)[0]
    # Of the unary operators only `not` starts with these letters.
    if source.text.startswith("not", start):
        end = start + 3
        while source.text[end] in " \t":
            end += 1
        yield source.mutant(start, end, "", "not removed")


def _constant(source: _Source, node: ast.Constant) -> Iterator[Mutant]:
    value = node.value
    if isinstance(value, bool):
        new = repr(not value)
    elif isinstance(value, int | float) and value + 1 != value:
        new = repr(value + 1)
    else:
        return
    start, end = source.span(node)
    # Before 3.12 positions inside an f-string can point elsewhere; take only a
    # span that reads back as the constant.
    try:
        same = ast.literal_eval(source.text[start:end]) == value
    except (SyntaxError, ValueError):
        same = False
    if same:
        yield source.mutant(start, end, new, "constant changed")


def _is_none_or_bool(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, bool | None)


def _returned(source: _Source, node: ast.Return) -> Iterator[Mutant]:
    value = node.value
    if value is None or _is_none_or_bool(value):
        return
    yield source.mutant(*source.span(value), "None", "return value -> None")


_SITES = (
    (ast.Compare, _compare),
    (ast.BoolOp, _boolean),
    (ast.UnaryOp, _negation),
    (ast.Constant, _constant),
    (ast.Return, _returned),
)


def mutants(path: Path, text: str) -> list[Mutant]:
    """Every mutant of one file's `text`, in source order."""
    source = _Source(path, text)
    found = [
        mutant
        for node in _walk(ast.parse(text))
        for kind, sites in _SITES
        if isinstance(node, kind)
        for mutant in sites(source, node)
    ]
    return sorted(found, key=lambda m: (m.start, m.end, m.label))


def apply(text: str, mutant: Mutant) -> str:
    """`text` with the mutant in it. Raises NotApplied rather than return a no-op."""
    if text[mutant.start : mutant.end] != mutant.old:
        raise NotApplied(f"{mutant.old!r} is no longer where it was found")
    changed = text[: mutant.start] + mutant.new + text[mutant.end :]
    try:
        tree = ast.parse(changed)
    except SyntaxError as exc:
        raise NotApplied(f"the mutant does not parse: {exc.msg}") from exc
    if ast.dump(tree) == ast.dump(ast.parse(text)):
        raise NotApplied("the mutant is the same program")
    return changed

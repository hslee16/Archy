"""`_collection_fields`: tuples and lists, under every spelling (#889)."""

from __future__ import annotations

import ast

import pytest

from archy.conventions_families import _collection_fields


@pytest.mark.parametrize(
    ("annotation", "counts"),
    [
        ("tuple[int, ...]", (1, 0)),
        ("typing.Tuple[int]", (1, 0)),
        ("Tuple[int]", (1, 0)),
        ("list[str]", (0, 1)),
        ("typing.List[str]", (0, 1)),
        # Comparison case: a sequence is neither.
        ("Sequence[int]", (0, 0)),
    ],
)
def test_each_spelling_is_counted_once(annotation: str, counts: tuple[int, int]):
    cls = ast.parse(f"class M:\n    field: {annotation}\n").body[0]
    assert isinstance(cls, ast.ClassDef)
    assert _collection_fields(cls) == counts

"""A star in a subscript must not cost the imports after it (#1937)."""

from __future__ import annotations

import pytest

from archy.complexity import compute_function_complexity
from archy.parse_stars import without_subscript_stars
from archy.parser import parse_file_bytes, parse_source


@pytest.mark.parametrize(
    "construct",
    [
        "x = a[*(b)]",
        "x = match[*(b)]",
        "x = self.case[*(b)]",
        "x = a[*[1, 2]]",
        "x = a[*{1}]",
        "x = a[*(b or c)]",
        "x = a[*not c]",
        "x = a[*lambda: a]",
        "x = Union[*args, *(kw.values())]",
        "x = a[\n    *(b),  # why\n]",
        "é = 'é'; x = a['é', *(b)]",
        "type A[*Ts = *tuple[int, ...]] = tuple[*Ts]",
        "class A[T = int,]: pass",
        "class A[\n    T = int,\n    U = str,\n]:\n    pass",
        "def f[T = int,](): pass",
    ],
)
def test_the_imports_after_it_are_read(construct: str) -> None:
    result = parse_source(f"import aaa\n{construct}\nimport bbb\nimport ccc\n".encode())

    assert [ref.module for ref in result.imports] == ["aaa", "bbb", "ccc"]
    assert not result.has_errors


def test_a_broken_file_with_a_star_is_still_flagged() -> None:
    result = parse_source(b"import aaa\nx = a[*(b)]\nimport bbb\ndef (:\n")

    assert result.has_errors
    assert "bbb" in [ref.module for ref in result.imports]


def test_a_name_in_a_string_is_left_as_written() -> None:
    result = parse_source(b"__all__ = ['[*x]']\ny = a[*(b)]\n")

    assert result.star_names == ("[*x]",)


@pytest.mark.parametrize(
    "source",
    [
        # A BOM is three bytes that no column counts.
        b"\xef\xbb\xbfx = a[*(b)]\nimport bbb\n",
        # Re-encoded to UTF-8, with the cookie still saying latin-1.
        b"# -*- coding: latin-1 -*-\ny = a[*(b)]\nt = ['\xe9\xe9\xe9\xe9', *x]; import bbb\n",
        b"# -*- coding: latin-1 -*-\nx = '\xe9\xe9\xe9\xe9', a[*(b)]\nimport bbb\n",
    ],
    ids=["bom", "latin-1-list", "latin-1-subscript"],
)
def test_the_star_is_found_at_its_byte(source: bytes) -> None:
    result = parse_file_bytes(source)

    assert [ref.module for ref in result.imports] == ["bbb"]
    assert not result.has_errors


@pytest.mark.parametrize(
    "display",
    ["[*a, 1]", "x = [*a]", "return [*a]", "f([*a])", "a[[*b]]", "case [*rest]:", "x = 1, [*a]"],
)
def test_a_star_in_a_list_display_is_kept(display: str) -> None:
    assert without_subscript_stars(display.encode()) == display.encode()


def test_the_function_readers_read_past_it_too() -> None:
    source = b"x = a[*(b)]\ndef f(a):\n    return a\n"

    assert [found.name for found in compute_function_complexity(source)] == ["f"]

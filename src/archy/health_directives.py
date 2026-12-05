"""`# archy: disable=<smell>` comments for `archy health` (#873, phase 1).

One directive per comment line, on the lines directly above a function (its
decorators included). The smell is spelled as the report spells it, whole, because
two smells contain commas. A suppression is never silent: the report lists every
suppressed finding, a directive that suppresses nothing is named, a directive that
follows code on its line is named as unsupported, and a smell name that matches
none is an error naming the nearest ones, wherever the directive sits, where
CodeScene ignores a misspelled directive. Directive-shaped text inside a string is
text, not a directive.

archy:owns        Directive, DirectiveError, directives_above, inline_directives,
                  stray_directives, string_lines
"""

from __future__ import annotations

import difflib
import io
import re
import tokenize
from collections.abc import Collection

from pydantic import BaseModel, ConfigDict

_DIRECTIVE = re.compile(r"^\s*#\s*archy:\s*disable\s*=\s*(\S.*?)\s*$")
_INLINE = re.compile(r"\S\s*#\s*archy:\s*disable\s*=\s*(\S.*?)\s*$")
_HINT = "archy: disable"


class DirectiveError(ValueError):
    """A directive that names no smell: a refusal, never a comment to skip over."""


class Directive(BaseModel):
    """One disable comment: the line it is on and the smell it names."""

    model_config = ConfigDict(frozen=True)

    line: int
    smell: str


def string_lines(source: str) -> set[int]:
    """The 1-based lines a string literal spans, docstrings included.

    A directive-shaped line inside one is text the author is quoting, not a
    directive. Source with no directive-shaped substring is not tokenized at all,
    so the common file costs nothing here.
    """
    if _HINT not in source:
        return set()
    spanned: set[int] = set()
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.STRING:
                spanned.update(range(token.start[0], token.end[0] + 1))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass  # the caller parses with ast first, and that error is the one worth raising
    return spanned


def _smell_in(text: str) -> str | None:
    match = _DIRECTIVE.match(text)
    return match.group(1) if match else None


def _checked(smell: str, known: Collection[str], path: str, line: int) -> str:
    """`smell` if the report can name it, else DirectiveError listing the nearest names."""
    if smell in known:
        return smell
    near = difflib.get_close_matches(smell, known, n=3, cutoff=0.5)
    hint = (
        f"did you mean {', '.join(repr(n) for n in near)}?"
        if near
        else (f"known smells: {', '.join(sorted(known))}")
    )
    raise DirectiveError(f"{path}:{line}: unknown smell {smell!r} in an archy directive; {hint}")


def directives_above(
    start: int,
    lines: list[str],
    known: Collection[str],
    path: str,
    strings: Collection[int] = (),
) -> list[Directive]:
    """The directives on the comment lines directly above line `start` (1-based).

    A line a string spans is not a directive and ends the walk. Raises
    DirectiveError for a smell name not in `known`, with the nearest names.
    """
    found: list[Directive] = []
    index = start - 2
    while index >= 0:
        line = index + 1
        if line in strings:
            break
        smell = _smell_in(lines[index])
        if smell is None:
            break
        found.append(Directive(line=line, smell=_checked(smell, known, path, line)))
        index -= 1
    return found[::-1]


def stray_directives(
    lines: list[str],
    used: Collection[int],
    known: Collection[str],
    path: str,
    strings: Collection[int] = (),
) -> list[int]:
    """Lines (1-based) holding a directive that sits above no function, so it does nothing.

    Raises DirectiveError for a smell name not in `known`, wherever the line sits,
    which is what makes the refusal independent of whether a function follows.
    """
    stray: list[int] = []
    for number, text in enumerate(lines, 1):
        if number in used or number in strings:
            continue
        smell = _smell_in(text)
        if smell is None:
            continue
        _checked(smell, known, path, number)
        stray.append(number)
    return stray


def inline_directives(
    lines: list[str],
    known: Collection[str],
    path: str,
    strings: Collection[int] = (),
) -> list[int]:
    """Lines (1-based) where a directive follows code instead of standing on its own.

    Phase 1 reads one directive per own line, so these are reported as unsupported
    rather than dropped without a word. An unknown name is still refused.
    """
    inline: list[int] = []
    for number, text in enumerate(lines, 1):
        if number in strings or _smell_in(text) is not None:
            continue
        match = _INLINE.search(text)
        if match is None:
            continue
        _checked(match.group(1), known, path, number)
        inline.append(number)
    return inline

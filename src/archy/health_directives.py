"""`# archy: disable=<smell>` comments for `archy health` (#873, phase 1).

One directive per comment line, on the lines directly above a function (its
decorators included). The smell is spelled as the report spells it, whole, because
two smells contain commas. A suppression is never silent: the report lists every
suppressed finding, a directive that suppresses nothing is named, a directive that
follows code on its line is named as unsupported, and a smell name that matches
none is an error naming the nearest ones, wherever the directive sits, where
CodeScene ignores a misspelled directive.

Directives are read from `tokenize` COMMENT tokens. The comment has to start with
`# archy: disable=`, or follow another pragma on the same comment, as in
`# noqa  # archy: disable=<smell>`; prose that quotes the syntax puts it after a
backtick, and directive-shaped text inside a string or an f-string is text rather
than a directive. A trailing reason is allowed after `#` or `--`, so
`# archy: disable=<smell>  # why` names the smell and not the reason.

archy:owns        Directive, DirectiveError, Directives, directives_above,
                  directives_in, stray_directives
"""

from __future__ import annotations

import difflib
import io
import re
import tokenize
from collections.abc import Collection, Iterator, Mapping

from pydantic import BaseModel, ConfigDict

_DIRECTIVE = re.compile(r"(?:^|(?<=\s))#\s*archy:\s*disable\s*=\s*(.+)$")
_REASON = re.compile(r"\s*(?:#|--).*$")
# What every source holding a directive contains: how `_DIRECTIVE` starts, unanchored.
_MAYBE_DIRECTIVE = re.compile(r"#\s*archy:\s*disable")


class DirectiveError(ValueError):
    """A directive that names no smell: a refusal, never a comment to skip over."""


class Directive(BaseModel):
    """One disable comment: the line it is on and the smell it names."""

    model_config = ConfigDict(frozen=True)

    line: int
    smell: str


class Directives(BaseModel):
    """Every directive in one source: the own-line ones by line, the inline ones by line.

    A directive counts as inline when code precedes it on its line, which phase 1
    does not support. Both are already checked against the smell names.
    """

    model_config = ConfigDict(frozen=True)

    own: dict[int, str]
    inline: list[int]


def _comments(source: str) -> Iterator[tokenize.TokenInfo]:
    """The COMMENT tokens of `source`; a source that will not tokenize yields none.

    The caller parses with ast first, so its error is the one worth raising. A
    source that cannot hold a directive is not tokenized, which was about a seventh
    of the time to measure a tree for smells.
    """
    if not _MAYBE_DIRECTIVE.search(source):
        return
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                yield token
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return


def _smell(text: str) -> str | None:
    """The smell a comment names, or None for a comment that is not a directive.

    A directive chained after another pragma is found anywhere a `#` follows
    whitespace, and everything from a following `#` or `--` is the reason, not the
    name.
    """
    match = _DIRECTIVE.search(text)
    return _REASON.sub("", match.group(1)) if match else None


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


def directives_in(source: str, known: Collection[str], path: str) -> Directives:
    """Read every directive comment in `source`, refusing a smell name not in `known`.

    Line numbers come from the token, and the own-line/inline split from the code
    before the token on its own line, so a form feed or a U+2028 cannot move them.
    """
    lines = source.split("\n")
    own: dict[int, str] = {}
    inline: list[int] = []
    for token in _comments(source):
        smell = _smell(token.string)
        if smell is None:
            continue
        line = token.start[0]
        _checked(smell, known, path, line)
        before = lines[line - 1][: token.start[1]] if line <= len(lines) else ""
        if before.strip():
            inline.append(line)
        else:
            own[line] = smell
    return Directives(own=own, inline=sorted(inline))


def directives_above(start: int, own: Mapping[int, str]) -> list[Directive]:
    """The own-line directives on the comment lines directly above line `start` (1-based)."""
    found: list[Directive] = []
    line = start - 1
    while line in own:
        found.append(Directive(line=line, smell=own[line]))
        line -= 1
    return found[::-1]


def stray_directives(own: Mapping[int, str], used: Collection[int]) -> list[int]:
    """Lines holding an own-line directive that sits above no function, so it does nothing."""
    return sorted(line for line in own if line not in used)

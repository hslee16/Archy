"""Blank the subscript stars the grammar cannot read, keeping every byte offset (#1937).

For `a[*(b)]` (PEP 646) the pinned tree-sitter-python leaves an ERROR node that
runs on over the statements after it, so their imports give no edge. A star in a
subscript imports nothing and binds nothing, so a space reads the same here.

archy:owns        without_subscript_stars
"""

from __future__ import annotations

import io
import keyword
import tokenize
from collections.abc import Iterator

_OPENERS = {"[": "]", "(": ")", "{": "}"}
_LAYOUT = (tokenize.NL, tokenize.COMMENT)
_SUBSCRIPT = "subscript"
_CONSTANTS = ("True", "False", "None")
_BOM = b"\xef\xbb\xbf"


def without_subscript_stars(source: bytes) -> bytes:
    """`source` with each `*` that opens an item or a default in a subscript turned into a space.

    A type-parameter list counts. A list display does not: `[*a, 1]` and
    `[a, 1]` are different code to the readers of the tree.
    """
    mark = _BOM if source.startswith(_BOM) else b""
    # The text the byte offsets index, whatever a PEP 263 cookie in it still says.
    text = source[len(mark) :].decode("utf-8", "surrogateescape")
    lines = text.split("\n")
    for row, column in _star_sites(text):
        lines[row] = lines[row][:column] + " " + lines[row][column + 1 :]
    return mark + "\n".join(lines).encode("utf-8", "surrogateescape")


def _star_sites(text: str) -> list[tuple[int, int]]:
    """The (line index, character column) of each such star."""
    sites: list[tuple[int, int]] = []
    brackets: list[str] = []
    before: tokenize.TokenInfo | None = None
    for token in _code_tokens(text):
        if token.string == "*" and _opens_here(before, brackets):
            row, column = token.start
            sites.append((row - 1, column))
        _follow(brackets, before, token)
        before = token
    return sites


def _code_tokens(text: str) -> Iterator[tokenize.TokenInfo]:
    """The tokens that are code; a file broken further on still gives those before it."""
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type not in _LAYOUT:
                yield token
    except (SyntaxError, ValueError, tokenize.TokenError):
        return


def _opens_here(before: tokenize.TokenInfo | None, brackets: list[str]) -> bool:
    if before is None or brackets[-1:] != [_SUBSCRIPT]:
        return False
    return before.string in ("[", ",", "=")


def _follow(
    brackets: list[str], before: tokenize.TokenInfo | None, token: tokenize.TokenInfo
) -> None:
    """Keep the stack of open brackets; a bracket inside a string is not an `OP`."""
    if token.type != tokenize.OP:
        return
    if token.string == "[" and _ends_a_value(before):
        brackets.append(_SUBSCRIPT)
    elif token.string in _OPENERS:
        brackets.append(token.string)
    elif token.string in _OPENERS.values():
        del brackets[-1:]


def _opens_a_pattern(token: tokenize.TokenInfo) -> bool:
    """`case [*rest]:` leads its line; anywhere else `match` and `case` are names."""
    first = len(token.line) - len(token.line.lstrip())
    return token.string in ("case", "match") and token.start[1] == first


def _ends_a_value(token: tokenize.TokenInfo | None) -> bool:
    """Is a `[` after `token` a subscript (or a type-parameter list), not a display?"""
    if token is None:
        return False
    if token.type == tokenize.NAME:
        word = token.string
        return word in _CONSTANTS or not (keyword.iskeyword(word) or _opens_a_pattern(token))
    return token.type == tokenize.STRING or token.string in _OPENERS.values()

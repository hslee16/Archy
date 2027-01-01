"""Newer syntax the pinned grammar cannot read, and what is done about each gap.

Most leave an ERROR node in front of the construct and recover the rest. A star
in a subscript does not: its ERROR runs on over the statements after it, so
`readable` blanks the star and parses again (#1937).

archy:owns        has_real_errors, readable
archy:mirrored-by readable -> archy.complexity, archy.parser
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from tree_sitter import Node, Tree

from archy.parse_stars import without_subscript_stars

# Newer syntax the pinned tree-sitter-python (0.25.0) cannot parse yet. It leaves an ERROR
# node in front of the construct and recovers the rest, so the edges are right but the
# file would be flagged as a parse failure. Delete the matching branch once a grammar bump
# parses it (tree-sitter-python #335, #336).
_LAZY_IMPORTS = ("import_statement", "import_from_statement")


def _is_pep810_lazy(node) -> bool:
    """`lazy import x` / `lazy from x import y`: an ERROR holding only the word `lazy`."""
    if node.text != b"lazy":  # one child that is the word `lazy`, so no `len` check needed
        return False
    follower = node.next_named_sibling
    if follower is None:
        return False
    if follower.type == "block":  # `if x:` then `lazy import y`: the import is in the block
        follower = follower.named_children[0] if follower.named_children else follower
    return follower.type in _LAZY_IMPORTS


def _is_pep696_default(node) -> bool:
    """A type parameter default, `class C[T = int]`: a gap the pinned grammar still reports."""
    param = node.parent
    while param is not None and param.type != "type_parameter":
        param = param.parent
    if param is None or param.text is None:
        return False
    return _has_only_complete_type_parameter_defaults(param.text.decode("utf-8", "replace"))


def _has_only_complete_type_parameter_defaults(text: str) -> bool:
    """Check the whole `[...]` list, not just the ERROR node the grammar left behind."""
    inner = text.strip()
    if not (inner.startswith("[") and inner.endswith("]")):
        return False
    parts = _split_top_level(inner[1:-1], ",")
    if len(parts) > 1 and not parts[-1].strip():
        parts.pop()  # a trailing comma, which is how formatters wrap a long list (#1937)
    return all(map(_is_complete_type_parameter, parts)) and any(
        _split_top_level_default(part) is not None for part in parts
    )


def _is_complete_type_parameter(part: str) -> bool:
    """A bare name, or a name with a complete default."""
    split = _split_top_level_default(part)
    if split is None:
        return _is_type_parameter_name(part)
    name, default = split
    return _is_type_parameter_name(name) and _is_complete_expression(default)


def _split_top_level(text: str, separator: str) -> list[str]:
    """Split on `separator` outside brackets and string literals."""
    parts: list[str] = []
    start = 0
    for index, char, depth in _unquoted_chars(text):
        if char == separator and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return parts


def _split_top_level_default(text: str) -> tuple[str, str] | None:
    """Split `name = default` on the top-level `=`, ignoring comparisons."""
    equals = (i for i, char, depth in _unquoted_chars(text) if char == "=" and depth == 0)
    index = next((i for i in equals if _is_default_equals(text, i)), None)
    return None if index is None else (text[:index], text[index + 1 :])


def _unquoted_chars(text: str) -> Iterator[tuple[int, str, int]]:
    """`(index, character, bracket depth after it)` for each character outside a string."""
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in "\"'":
            index = _skip_quoted(text, index)
            continue
        depth += _depth_delta(char)
        yield index, char, depth
        index += 1


def _skip_quoted(text: str, index: int) -> int:
    """Return the index just after the string literal opening at `index`."""
    quote = text[index]
    index += 1
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == quote:
            return index + 1
        index += 1
    return index


def _depth_delta(char: str) -> int:
    """One for an opening bracket, minus one for a closing one, else zero."""
    if char in "([{":
        return 1
    if char in ")]}":
        return -1
    return 0


def _is_default_equals(text: str, index: int) -> bool:
    """True for `=` but not for `==`, `!=`, `<=`, `>=` or `:=`."""
    before = text[index - 1] if index else ""
    after = text[index + 1] if index + 1 < len(text) else ""
    return before not in "=!<>:" and after != "="


def _is_type_parameter_name(text: str) -> bool:
    """`T`, `*Ts`, `**P`, with an optional non-empty bound after `:`."""
    body = text.strip()
    if body.startswith("**"):
        body = body[2:]
    elif body.startswith("*"):
        body = body[1:]
    name, colon, bound = body.partition(":")
    if not name.strip().isidentifier():
        return False
    return not colon or bool(bound.strip())


def _is_complete_expression(text: str) -> bool:
    """Non-empty, balanced, and not ending on a binary operator."""
    body = text.strip()
    if not body:
        return False
    depth = 0
    index = 0
    while index < len(body):
        char = body[index]
        if char in "\"'":
            index = _skip_quoted(body, index)
            continue
        depth += _depth_delta(char)
        if depth < 0:
            return False
        index += 1
    return depth == 0 and body[-1] not in "+-*/%&|^<>=,.@:"


def _is_known_gap(node) -> bool:
    return _is_pep810_lazy(node) or _is_pep696_default(node)


def _error_sites(root):
    """Every ERROR or MISSING node under `root`, not descending into one."""
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "ERROR" or node.is_missing:
            yield node
        elif node.has_error:
            stack.extend(node.children)


def has_real_errors(root) -> bool:
    """Does the tree hold a syntax error other than the known grammar gaps above?"""
    return any(not _is_known_gap(node) for node in _error_sites(root))


def readable(source: bytes, parse: Callable[[bytes], Tree]) -> tuple[bytes, Tree]:
    """The tree of `source`, without the subscript stars if that loses errors (#1937)."""
    tree = parse(source)
    if not has_real_errors(tree.root_node):
        return source, tree
    plain = without_subscript_stars(source)
    retried = parse(plain)
    if _error_bytes(retried.root_node) < _error_bytes(tree.root_node):
        return plain, retried
    return source, tree


def _error_bytes(root: Node) -> int:
    """How much of the file is unread; a file broken elsewhere keeps its other errors."""
    return sum(
        node.end_byte - node.start_byte for node in _error_sites(root) if not _is_known_gap(node)
    )

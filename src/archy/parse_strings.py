"""Read plain strings and conservative prefix hints from Python syntax trees.

archy:owns        opaque_prefix, str_value
archy:mirrored-by _node_text -> archy.complexity, archy.parse_bindings,
                  archy.parse_deferred, archy.parse_plain, archy.parser,
                  str_value -> archy.parse_bindings, archy.parse_deferred, archy.parser
"""

from __future__ import annotations

import tree_sitter_python as tsp
from tree_sitter import Language

PY_LANGUAGE = Language(tsp.language())


def _node_text(node, source: bytes) -> str:
    """The source a node spans. Undecodable bytes are replaced, never raised."""
    return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def str_value(node, source: bytes) -> str | None:
    """The text of a literal that is a `str` at runtime and has nothing computed in it.

    Bytes, f- and t-strings are not, so only no prefix, `r` or `u` qualifies.
    """
    if node.type != "string":
        return None
    parts = node.children
    if len(parts) != 3 or parts[1].type != "string_content":
        return None
    prefix = _node_text(parts[0], source).rstrip("'\"").lower()
    return _node_text(parts[1], source) if set(prefix) <= {"r", "u"} else None


def opaque_prefix(value, source: bytes) -> str | None:
    """A written absolute name prefix for ranking unreadable imports, not an edge."""
    prefix = _written_prefix(value, source)
    if not prefix or prefix.startswith("."):
        return None
    # Escapes and other expressions are unknown, not excluded from the report.
    return prefix if all(c.isalnum() or c in "_." for c in prefix) else None


def _written_prefix(value, source: bytes) -> str | None:
    if value.type == "binary_operator":
        return _concat_prefix(value, source)
    if value.type == "string":
        return _fstring_prefix(value, source)
    return None


def _concat_prefix(value, source: bytes) -> str | None:
    operator = value.child_by_field_name("operator")
    if operator is None or operator.type != "+":
        return None
    left = value.child_by_field_name("left")
    return str_value(left, source) if left is not None else None


def _fstring_prefix(value, source: bytes) -> str | None:
    parts = value.children
    if len(parts) <= 3:
        return None
    marker = _node_text(parts[0], source).lower().rstrip("'\"")
    if "f" not in marker:
        return None
    if parts[1].type != "string_content" or parts[2].type != "interpolation":
        return None
    return _node_text(parts[1], source)

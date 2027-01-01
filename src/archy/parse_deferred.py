"""Whether an import waits for something other than its module being imported.

archy:owns        is_deferred, runs_only_as_script
"""

from __future__ import annotations

from archy.parse_main_guard import tests_for_main


def is_deferred(node, source: bytes) -> bool:
    """True if the import at `node` does not run when its module is imported.

    That is one inside a function or lambda body, a PEP 810 `lazy import`, or one
    in the body of the `__main__` guard (#1941).

    A class body runs at import time, so it does not defer. Unsure answers False,
    so a doubtful import still counts as an import-time edge (#1191).
    """
    parent = node.parent
    while parent is not None:
        if parent.type in ("function_definition", "lambda"):
            return True
        parent = parent.parent
    return _follows_lazy_marker(node) or runs_only_as_script(node, source)


def _follows_lazy_marker(node) -> bool:
    """The grammar leaves `lazy` as an ERROR node just before the import it modifies."""
    if _is_first_in_block(node):
        node = node.parent  # `if x:` then `lazy import y`: the marker precedes the block
    marker = node.prev_named_sibling
    if marker is None:
        return False
    return marker.type == "ERROR" and marker.text == b"lazy"


def _is_first_in_block(node) -> bool:
    return (
        node.parent is not None and node.parent.type == "block" and node.prev_named_sibling is None
    )


def runs_only_as_script(node, source: bytes) -> bool:
    """True if `node` is in the body of an `if __name__ == "__main__":`.

    Only the body: an `elif` or `else` runs on import. Run as a script the body
    does execute, but the module is then `__main__`, so nothing imports into a
    half-built copy of it.
    """
    while node.parent is not None:
        parent = node.parent
        if parent.type == "if_statement" and node == parent.child_by_field_name("consequence"):
            cond = parent.child_by_field_name("condition")
            if cond is not None and tests_for_main(cond, source):
                return True
        node = parent
    return False

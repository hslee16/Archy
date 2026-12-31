"""Tree-sitter-based extraction of import statements from Python source.

Robust to syntax errors: tree-sitter produces a partial tree with ERROR nodes,
and we still recover whatever imports parsed cleanly.

archy:owns        parse_file, parse_file_bytes, parse_source
archy:mirrored-by parse_file -> archy.conventions_collect, archy.graph
"""

from __future__ import annotations

import io
import tokenize
from collections.abc import Iterator
from pathlib import Path

from tree_sitter import Node, Query, QueryCursor

from archy.complexity import (
    PY_LANGUAGE,
    _node_text,
    _parse,
    walk_functions,
)
from archy.parse_models import (
    STAR_BINDING,
    CallRef,
    ImportRef,
    OpaqueImport,
    ParseResult,
)
from archy.parse_shadowing import Shadowing
from archy.source_files import read_source

# We capture each import statement as a whole, then walk its fields. This is
# clearer than juggling many top-level captures whose grouping back into a
# single statement is ambiguous when the statement imports multiple names.
_IMPORT_QUERY_SRC = """
(import_statement) @import
(import_from_statement) @from_import
"""

_IMPORT_QUERY = Query(PY_LANGUAGE, _IMPORT_QUERY_SRC)

_CALL_QUERY = Query(PY_LANGUAGE, "(call) @call")

# Heads we never want to attribute as cross-module calls. `self`/`cls` are
# method dispatch within the same class; `super` is parent-class dispatch.
# Common builtins keep static-resolution noise out of the call graph.
_SKIP_CALL_HEADS = frozenset(
    {
        "self",
        "cls",
        "super",
        "print",
        "len",
        "range",
        "isinstance",
        "issubclass",
        "type",
        "str",
        "int",
        "float",
        "bool",
        "list",
        "tuple",
        "dict",
        "set",
        "frozenset",
        "bytes",
        "bytearray",
        "iter",
        "next",
        "getattr",
        "setattr",
        "hasattr",
        "delattr",
        "callable",
        "id",
        "hash",
        "repr",
        "open",
        "zip",
        "map",
        "filter",
        "sorted",
        "reversed",
        "enumerate",
        "min",
        "max",
        "sum",
        "abs",
        "round",
        "any",
        "all",
        "vars",
        "dir",
        "object",
        "Exception",
        "ValueError",
        "TypeError",
        "KeyError",
        "AttributeError",
        "RuntimeError",
        "StopIteration",
        "NotImplementedError",
        "ImportError",
        "IndexError",
        "OSError",
        "FileNotFoundError",
    }
)


def parse_file(path: Path) -> ParseResult:
    return parse_file_bytes(read_source(path))


def parse_file_bytes(source: bytes) -> ParseResult:
    """Parse the bytes of a file, honouring its PEP 263 cookie.

    Split from `parse_file` so a caller that hashes the bytes parses those same
    bytes and not a second read of a file that may have changed (#1292).
    """
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(source).readline)
    except (SyntaxError, ValueError):
        # A broken or unknown cookie must not crash a whole-tree scan; parse
        # the raw bytes as-is (#649).
        return parse_source(source)
    if encoding.lower().replace("_", "-") in ("utf-8", "utf-8-sig", "ascii"):
        return parse_source(source)
    try:
        # PEP 263: the cookie names the codec, so hand tree-sitter UTF-8
        # re-encoded from it; decode/encode preserves line numbers (#649).
        return parse_source(source.decode(encoding).encode("utf-8"))
    except UnicodeDecodeError:
        # Bytes that do not match their own cookie are parsed raw rather than
        # crashing the scan (#649).
        return parse_source(source)


def parse_source(source: bytes) -> ParseResult:
    # Python treats CR, CRLF and LF as line breaks. Tree-sitter counts only LF.
    # Use the same bytes for parsing and for slicing at the tree's byte offsets.
    if b"\r" in source:
        source = source.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    tree = _parse(source)
    cursor = QueryCursor(_IMPORT_QUERY)
    captures = cursor.captures(tree.root_node)

    imports: list[ImportRef] = []
    for node in captures.get("import", []):
        imports.extend(_mark_import(_handle_import(node, source), node, source))
    for node in captures.get("from_import", []):
        imports.extend(_mark_import(_handle_from_import(node, source), node, source))

    imports.sort(key=lambda ref: (ref.line, ref.module))

    call_cursor = QueryCursor(_CALL_QUERY)
    call_captures = call_cursor.captures(tree.root_node)
    bound = _import_bound_names(imports)
    found = ((node, _handle_call(node, source, bound)) for node in call_captures.get("call", []))
    # Type-checking imports too: a call resolves through those, though they bind nothing.
    named = frozenset(name for ref in imports for name in _names_bound_by(ref))
    calls = list(Shadowing(named).visible(tree.root_node, found))
    calls.sort(key=lambda ref: (ref.line, ref.head, ref.chain))

    functions = walk_functions(tree.root_node, source)

    dynamic, opaque = _runtime_imports(call_captures.get("call", []), imports, source)

    return ParseResult(
        imports=tuple(imports),
        dynamic_imports=dynamic,
        opaque_imports=opaque,
        has_errors=_has_real_errors(tree.root_node),
        calls=tuple(calls),
        functions=functions,
        has_main_guard=_has_main_guard(tree.root_node, source),
        bindings=tuple(_module_bindings(tree.root_node, source)),
        star_names=_star_names(tree.root_node, source),
    )


# What a module body holds that runs in the module's own namespace.
_NOT_THIS_NAMESPACE = ("function_definition", "class_definition", "lambda", "except_clause")


def _module_bindings(root: Node, source: bytes) -> Iterator[tuple[str, int]]:
    """`ParseResult.bindings`: what the module body binds, `except` handlers apart."""
    pending = [root]
    while pending:
        node = pending.pop()
        for name in _bound_here(node, source):
            yield name, node.start_point[0] + 1
        if node.type not in _NOT_THIS_NAMESPACE:
            pending += reversed(
                [
                    child
                    for child in node.named_children
                    if not _is_type_checking_body(node, child, source)
                ]
            )


def _star_names(root: Node, source: bytes) -> tuple[str, ...] | None:
    """`ParseResult.star_names`: the strings written into `__all__` at module level.

    Read from `__all__ = [...]`, `__all__ += [...]` and `__all__.extend([...])`,
    at the top level or inside an `if` or `try`.
    """
    writes: list[Node] = []
    pending = [root]
    while pending:
        node = pending.pop()
        if _writes_all(node, source):
            writes.append(node)
        elif node.type not in _NOT_THIS_NAMESPACE:
            pending += reversed(node.named_children)
    if not writes:
        return None
    return tuple(name for node in writes for name in _strings_under(node, source))


def _writes_all(node: Node, source: bytes) -> bool:
    if node.type in ("assignment", "augmented_assignment"):
        target = node.child_by_field_name("left")
    elif node.type == "call":
        function = node.child_by_field_name("function")
        is_attribute = function is not None and function.type == "attribute"
        target = function.child_by_field_name("object") if is_attribute else None
    else:
        return False
    return target is not None and _node_text(target, source) == "__all__"


def _strings_under(node: Node, source: bytes) -> Iterator[str]:
    pending = [node]
    while pending:
        current = pending.pop()
        if current.type == "string":
            value = _str_value(current, source)
            if value is not None:
                yield value
        else:
            pending += reversed(current.named_children)


def _bound_here(node: Node, source: bytes) -> list[str]:
    """The names `node` itself binds, for the statement kinds `ImportRef` does not cover."""
    if node.type in ("function_definition", "class_definition"):
        name = node.child_by_field_name("name")
        return [] if name is None else [_node_text(name, source)]
    if node.type == "assignment" and node.child_by_field_name("right") is not None:
        return _target_names(node.child_by_field_name("left"), source)
    if node.type == "import_statement":
        return [
            _extract_module_name(child, source).partition(".")[0]
            for child in node.children_by_field_name("name")
            if child.type != "aliased_import"
        ]
    if node.type == "import_from_statement":
        return [STAR_BINDING for child in node.named_children if child.type == "wildcard_import"]
    return []


def _target_names(node: Node | None, source: bytes) -> list[str]:
    """The plain names an assignment target binds; `a.b = x` and `a[0] = x` bind none."""
    if node is None:
        return []
    if node.type == "identifier":
        return [_node_text(node, source)]
    if node.type in ("pattern_list", "tuple_pattern", "list_pattern", "list_splat_pattern"):
        return [name for child in node.named_children for name in _target_names(child, source)]
    return []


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


def _has_real_errors(root) -> bool:
    """Does the tree hold a syntax error other than the known grammar gaps above?"""
    return any(not _is_known_gap(node) for node in _error_sites(root))


def _mark_import(refs: list[ImportRef], node, source: bytes) -> list[ImportRef]:
    """`_mark_guarded`, then flag the refs `deferred` when `node` runs only on call or lazily."""
    refs = _mark_guarded(refs, node, source)
    if not refs or not _is_deferred(node):
        return refs
    return [ref.model_copy(update={"deferred": True}) for ref in refs]


def _is_deferred(node) -> bool:
    """True if `node` is inside a function or lambda body, or is a PEP 810 `lazy import`.

    A class body runs at import time, so it does not defer. Unsure answers False,
    so a doubtful import still counts as an import-time edge (#1191).
    """
    parent = node.parent
    while parent is not None:
        if parent.type in ("function_definition", "lambda"):
            return True
        parent = parent.parent
    return _follows_lazy_marker(node)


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


def _mark_guarded(refs: list[ImportRef], node, source: bytes) -> list[ImportRef]:
    """Return `refs` flagged `type_checking` when `node` is under a TYPE_CHECKING guard."""
    if not refs or not _under_type_checking_guard(node, source):
        return refs
    return [ref.model_copy(update={"type_checking": True}) for ref in refs]


def _under_type_checking_guard(node, source: bytes) -> bool:
    """True if `node` is in the body of an `if TYPE_CHECKING:` statement.

    Walks the ancestors. Only the `if` body counts: reaching the guard through
    its `else:` or an `elif:` means the import runs when the guard is false, so
    it is a plain import. Crossing a function or lambda stops the walk and
    answers False, because a function-local import runs on call and is a real
    coupling (#520); the guard around the `def` says nothing about it. When
    unsure the answer is False, so a doubtful import still counts as a cycle.
    """
    child = node
    parent = node.parent
    while parent is not None:
        if parent.type in ("function_definition", "lambda"):
            return False
        if _is_type_checking_body(parent, child, source):
            return True
        child, parent = parent, parent.parent
    return False


def _is_type_checking_body(parent, child, source: bytes) -> bool:
    """True if `child` is the `if` body of `parent` and `parent` tests TYPE_CHECKING."""
    if parent.type != "if_statement" or child != parent.child_by_field_name("consequence"):
        return False
    condition = parent.child_by_field_name("condition")
    return condition is not None and _is_type_checking_name(condition, source)


def _is_type_checking_name(node, source: bytes) -> bool:
    """True for exactly `TYPE_CHECKING` or `typing.TYPE_CHECKING`."""
    return _node_text(node, source) in ("TYPE_CHECKING", "typing.TYPE_CHECKING")


def _has_main_guard(root, source: bytes) -> bool:
    """True if a TOP-LEVEL statement is `if __name__ == "__main__":`.

    Only direct children of the module are checked: a guard nested in a
    function or class never runs as a script entry, so it does not make the
    file an entrypoint.
    """
    for stmt in root.children:
        if stmt.type != "if_statement":
            continue
        cond = stmt.child_by_field_name("condition")
        if cond is not None and _tests_for_main(cond, source):
            return True
    return False


def _tests_for_main(node, source: bytes) -> bool:
    """True if `node` is `__name__ == "__main__"`, possibly parenthesized or
    one operand of an `and`.

    `(__name__ == "__main__")` and `__name__ == "__main__" and not DEBUG` are
    both written to run only as a script, so both make the file an entrypoint.
    `or` is not followed: its body also runs on import, so it says nothing
    about the file being meant to run directly.
    """
    if node.type == "parenthesized_expression" and len(node.children) == 3:
        return _tests_for_main(node.children[1], source)
    if node.type == "boolean_operator":
        return _and_operand_tests_for_main(node, source)
    if node.type == "comparison_operator":
        return _comparison_tests_for_main(node, source)
    return False


def _and_operand_tests_for_main(node, source: bytes) -> bool:
    """True if `node` is an `and` with an operand that tests for `__main__`."""
    operator = node.child_by_field_name("operator")
    if operator is None or operator.type != "and":
        return False
    sides = (node.child_by_field_name("left"), node.child_by_field_name("right"))
    return any(_tests_for_main(side, source) for side in sides if side is not None)


def _comparison_tests_for_main(node, source: bytes) -> bool:
    """True if `node` is `__name__ == "__main__"` in either operand order."""
    if len(node.children) != 3:
        return False
    left, op, right = node.children
    sides = (left, right)
    return (
        op.type == "=="
        and {left.type, right.type} == {"identifier", "string"}
        and any(_is_name_dunder(side, source) for side in sides)
        and any(_is_main_literal(side, source) for side in sides)
    )


def _is_name_dunder(node, source: bytes) -> bool:
    """True for the bare identifier `__name__`."""
    return node.type == "identifier" and _node_text(node, source) == "__name__"


def _is_main_literal(node, source: bytes) -> bool:
    """True for a plain string literal whose VALUE is `__main__`.

    Compared on the parsed content, not the source text, so `"'__main__'"`
    (a different value) does not match. Bytes and f-strings never equal a
    module name at runtime, so only no prefix, `r` or `u` qualifies.
    """
    if node.type != "string":
        return False
    return _str_value(node, source) == "__main__"


def _handle_import(node, source: bytes) -> list[ImportRef]:
    """Handle `import a`, `import a.b`, `import a as x`, `import a, b`.

    For aliased plain imports (`import X.Y as Z`), the alias is recorded
    in `imported_aliases` even though `imported_names` is empty - this is
    how call-graph resolution learns the local binding (`Z` here) maps to
    the deepest module (`X.Y`). Non-aliased plain imports leave both
    tuples empty; consumers infer the top-level binding from `module`.
    """
    refs: list[ImportRef] = []
    line = node.start_point[0] + 1
    for child in node.children_by_field_name("name"):
        module = _extract_module_name(child, source)
        if not module:
            continue
        alias = _extract_alias(child, source)
        refs.append(
            ImportRef(
                module=module,
                imported_names=(),
                is_relative=False,
                line=line,
                imported_aliases=(alias,) if alias else (),
            )
        )
    return refs


def _handle_from_import(node, source: bytes) -> list[ImportRef]:
    """Handle `from M import a, b` and relative variants."""
    line = node.start_point[0] + 1
    module_node = node.child_by_field_name("module_name")
    if module_node is None:
        return []
    module_text = _extract_module_name(module_node, source)
    is_relative = module_node.type == "relative_import"

    name_nodes = node.children_by_field_name("name")
    imported: list[str] = []
    aliases: list[str | None] = []
    for n in name_nodes:
        name = _extract_module_name(n, source)
        if not name:
            continue
        imported.append(name)
        aliases.append(_extract_alias(n, source))

    return [
        ImportRef(
            module=module_text,
            imported_names=tuple(imported),
            is_relative=is_relative,
            line=line,
            imported_aliases=tuple(aliases),
        )
    ]


def _extract_alias(node, source: bytes) -> str | None:
    if node.type != "aliased_import":
        return None
    alias = node.child_by_field_name("alias")
    return _node_text(alias, source) if alias is not None else None


def _extract_module_name(node: Node, source: bytes) -> str:
    """Build the module name from tokens so spacing and continuations are ignored."""
    if node.type == "aliased_import":
        inner = node.child_by_field_name("name")
        return _extract_module_name(inner, source) if inner is not None else ""
    if node.type == "dotted_name":
        return ".".join(
            _node_text(child, source) for child in node.named_children if child.type == "identifier"
        )
    if node.type == "relative_import":
        return "".join(
            _extract_module_name(child, source)
            for child in node.named_children
            if child.type in ("import_prefix", "dotted_name")
        )
    if node.type == "import_prefix":
        return "." * sum(child.type == "." for child in node.children)
    return _node_text(node, source)


def _runtime_imports(
    call_nodes: list, imports: list[ImportRef], source: bytes
) -> tuple[tuple[ImportRef, ...], tuple[OpaqueImport, ...]]:
    """The runtime import calls, split by whether the target can be read."""
    importers = _importer_spellings(imports)
    calls = [node for node in call_nodes if _is_import_call(node, importers, source)]
    read = [(node, _dynamic_import(node, source)) for node in calls]
    refs = [ref for _, ref in read if ref is not None]
    opaque = [_opaque_import(node, source) for node, ref in read if ref is None]
    return (
        tuple(sorted(refs, key=lambda ref: (ref.line, ref.module))),
        tuple(sorted(opaque, key=lambda site: site.line)),
    )


def _opaque_import(node, source: bytes) -> OpaqueImport:
    return OpaqueImport(
        line=node.start_point[0] + 1,
        function=_enclosing_scope(node, source),
        prefix=_opaque_prefix(node, source),
    )


def _opaque_prefix(node, source: bytes) -> str | None:
    """A simple written prefix, used only to rank opaque sites."""
    values = _arguments(node)
    if not values:
        return None
    value = values[0]
    prefix = None
    if value.type == "binary_operator":
        left = value.child_by_field_name("left")
        operator = value.child_by_field_name("operator")
        if left is not None and operator is not None and operator.type == "+":
            prefix = _str_value(left, source)
    elif value.type == "string":
        parts = value.children
        if (
            len(parts) > 3
            and "f" in _node_text(parts[0], source).lower().rstrip("'\"")
            and parts[1].type == "string_content"
            and parts[2].type == "interpolation"
        ):
            prefix = _node_text(parts[1], source)
    # Only plain absolute dotted names. Escapes, relative names and other
    # expressions stay unknown, not excluded from the report.
    if prefix and not prefix.startswith(".") and all(c.isalnum() or c in "_." for c in prefix):
        return prefix
    return None


def _is_import_call(node, importers: set[str], source: bytes) -> bool:
    function = node.child_by_field_name("function")
    if function is None or _node_text(function, source) not in importers:
        return False
    return bool(_arguments(node))


def _dynamic_import(node, source: bytes) -> ImportRef | None:
    """The module an import call names, or None when it cannot be read.

    A relative name, written with leading dots or through `__import__`'s
    `level`, cannot.
    """
    function = _node_text(node.child_by_field_name("function"), source)
    if function == "__import__" and _passes_level(node, source):
        return None
    module = _literal_module_name(node, source)
    if module is None or module.startswith("."):
        return None
    ref = ImportRef(
        module=module, imported_names=(), is_relative=False, line=node.start_point[0] + 1
    )
    [marked] = _mark_import([ref], node, source)
    return marked


def _enclosing_scope(node, source: bytes) -> str | None:
    named = (
        parent.child_by_field_name("name")
        for parent in _parents(node)
        if parent.type in ("function_definition", "class_definition")
    )
    names = [_node_text(name, source) for name in named if name is not None]
    return ".".join(reversed(names)) or None


def _parents(node):
    while node.parent is not None:
        node = node.parent
        yield node


def _importer_spellings(imports: list[ImportRef]) -> set[str]:
    """How this file can write `importlib.import_module`, plus `__import__`."""
    spellings = {"__import__"}
    for ref in imports:
        spellings.update(_spellings_bound_by(ref))
    return spellings


def _spellings_bound_by(ref: ImportRef) -> list[str]:
    """What one import statement lets the file call `import_module` by.

    A relative `.importlib` keeps its dot, so nothing here takes it.
    """
    if ref.imported_names:
        return _imported_by_name(ref) if ref.module == "importlib" else []
    if ref.module.split(".")[0] != "importlib":
        return []
    [alias] = ref.imported_aliases or (None,)
    if alias is None:
        return ["importlib.import_module"]
    # `import importlib.util as x` binds the submodule, not `importlib`.
    return [f"{alias}.import_module"] if ref.module == "importlib" else []


def _imported_by_name(ref: ImportRef) -> list[str]:
    aliases = ref.imported_aliases or (None,) * len(ref.imported_names)
    return [
        alias or name
        for name, alias in zip(ref.imported_names, aliases, strict=True)
        if name == "import_module"
    ]


def _arguments(node) -> list:
    """A call's argument nodes, without the comments and line continuations."""
    arguments = node.child_by_field_name("arguments")
    if arguments is None:
        return []
    return [child for child in arguments.named_children if not child.is_extra]


def _passes_level(node, source: bytes) -> bool:
    """Whether an `__import__` call gives, or may splat in, a `level`."""
    values = _arguments(node)
    if any(value.type in ("list_splat", "dictionary_splat") for value in values):
        return True
    return len(values) >= 5 or any(
        value.type == "keyword_argument"
        and _node_text(value.child_by_field_name("name"), source) == "level"
        for value in values
    )


def _literal_module_name(node, source: bytes) -> str | None:
    """The absolute module a call names in a plain string first argument, if it does.

    An f-string, a concatenation and a variable are left alone: only what is
    written out can be resolved. A relative name matches no module as written.
    """
    values = _arguments(node)
    return _str_value(values[0], source) if values else None


def _str_value(node, source: bytes) -> str | None:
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


def _import_bound_names(imports: list[ImportRef]) -> frozenset[str]:
    """Names the file's imports bind, as the file spells them: `from . import filter` binds
    `filter`, `import os.path as p` binds `p`, and `import os.path` binds `os`. An import under
    `if TYPE_CHECKING:` never runs, so it binds nothing."""
    runtime = (ref for ref in imports if not ref.type_checking)
    return frozenset(name for ref in runtime for name in _names_bound_by(ref) if name != "*")


def _names_bound_by(ref: ImportRef) -> tuple[str, ...]:
    if ref.imported_names:
        return _from_import_names(ref)
    return (_plain_import_name(ref),)


def _from_import_names(ref: ImportRef) -> tuple[str, ...]:
    aliases = ref.imported_aliases or (None,) * len(ref.imported_names)
    return tuple(alias or name for name, alias in zip(ref.imported_names, aliases, strict=True))


def _plain_import_name(ref: ImportRef) -> str:
    alias = ref.imported_aliases[0] if ref.imported_aliases else None
    return alias or ref.module.split(".")[0]


def _handle_call(node, source: bytes, bound: frozenset[str] = frozenset()) -> CallRef | None:
    """Extract the head identifier and attribute chain from a `(call)` node.

    Returns None for callees whose left-hand side is not a bare identifier
    (subscript indexing, lambda invocation, nested call result, etc.) and
    for heads we deliberately skip (self/cls/super, common builtins). `bound`
    holds the names the file's imports bind; one of those is never skipped.
    """
    function = node.child_by_field_name("function")
    if function is None:
        return None
    chain: list[str] = []
    head_node = function
    # Walk attribute chains right-to-left: outer node is (attribute
    # object=<inner> attribute=<name>). Continue until we hit a bare
    # identifier (the head) or a non-attribute non-identifier (skip).
    while head_node.type == "attribute":
        attr = head_node.child_by_field_name("attribute")
        obj = head_node.child_by_field_name("object")
        if attr is None or obj is None:
            return None
        chain.append(_node_text(attr, source))
        head_node = obj
    if head_node.type != "identifier":
        return None
    head_text = _node_text(head_node, source)
    # A name the file imports is a module, not the builtin of the same name (`filter`).
    if head_text in _SKIP_CALL_HEADS and head_text not in bound:
        return None
    chain.reverse()
    return CallRef(
        head=head_text,
        chain=tuple(chain),
        line=node.start_point[0] + 1,
    )

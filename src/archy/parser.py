"""Tree-sitter-based extraction of import statements from Python source.

Robust to syntax errors: tree-sitter produces a partial tree with ERROR nodes,
and we still recover whatever imports parsed cleanly.

archy:owns        parse_file, parse_file_bytes, parse_source
archy:mirrored-by parse_file -> archy.conventions_collect, archy.graph
"""

from __future__ import annotations

import io
import tokenize
from pathlib import Path
from typing import NamedTuple

from tree_sitter import Node, Query, QueryCursor

from archy.complexity import (
    PY_LANGUAGE,
    _node_text,
    _parse,
    walk_functions,
)
from archy.parse_bindings import extract_module_name, module_bindings, star_names
from archy.parse_deferred import is_deferred
from archy.parse_gaps import has_real_errors, readable
from archy.parse_guards import Guards, guards_of
from archy.parse_main_guard import has_main_guard
from archy.parse_models import (
    CallRef,
    ImportRef,
    OpaqueImport,
    ParseResult,
)
from archy.parse_plain import has_literal_all, is_plain
from archy.parse_shadowing import Shadowing
from archy.parse_strings import opaque_prefix, str_value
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
    source, tree = readable(source, _parse)
    cursor = QueryCursor(_IMPORT_QUERY)
    captures = cursor.captures(tree.root_node)

    imports, guards = _marked_imports(tree.root_node, captures, source)

    call_cursor = QueryCursor(_CALL_QUERY)
    call_captures = call_cursor.captures(tree.root_node)
    bound = _import_bound_names(imports)
    spots = _Spots(source, guards)
    found = ((node, spots.call(node, bound)) for node in call_captures.get("call", []))
    # Type-checking imports too: a call resolves through those, though they bind nothing.
    named = frozenset(name for ref in imports for name in _names_bound_by(ref))
    calls = list(Shadowing(named).visible(tree.root_node, found))
    calls.sort(key=lambda ref: (ref.line, ref.head, ref.chain))

    functions = walk_functions(tree.root_node, source)

    dynamic, opaque = _runtime_imports(call_captures.get("call", []), imports, source, guards)

    return ParseResult(
        imports=tuple(imports),
        dynamic_imports=dynamic,
        opaque_imports=opaque,
        has_errors=has_real_errors(tree.root_node),
        calls=tuple(calls),
        functions=functions,
        has_main_guard=has_main_guard(tree.root_node, source),
        bindings=tuple(module_bindings(tree.root_node, source, guards)),
        certain_bindings=tuple(module_bindings(tree.root_node, source, guards, certain=True)),
        star_names=star_names(tree.root_node, source),
        is_plain=is_plain(tree.root_node, source),
        has_literal_all=has_literal_all(tree.root_node, source),
    )


def _marked_imports(
    root: Node, captures: dict[str, list[Node]], source: bytes
) -> tuple[list[ImportRef], Guards]:
    """The import statements in line order, and the guards they spell out."""
    plain, froms = captures.get("import", []), captures.get("from_import", [])
    guards = guards_of(root, [*plain, *froms], source)
    found = [(node, _handle_import(node, source)) for node in plain]
    found += [(node, _handle_from_import(node, source)) for node in froms]
    imports = [
        marked for node, refs in found for marked in _mark_import(refs, node, guards, source)
    ]
    return sorted(imports, key=lambda ref: (ref.line, ref.module)), guards


def _mark_import(refs: list[ImportRef], node, guards: Guards, source: bytes) -> list[ImportRef]:
    """Flag the refs `type_checking` when `node` never runs, `deferred` when not on import."""
    deferred = is_deferred(node, source)
    marks = {"type_checking": guards.cover(node), "deferred": deferred}
    return [ref.model_copy(update=marks) for ref in refs]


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
        module = extract_module_name(child, source)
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
    module_text = extract_module_name(module_node, source)
    is_relative = module_node.type == "relative_import"

    name_nodes = node.children_by_field_name("name")
    imported: list[str] = []
    aliases: list[str | None] = []
    for n in name_nodes:
        name = extract_module_name(n, source)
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


def _runtime_imports(
    call_nodes: list, imports: list[ImportRef], source: bytes, guards: Guards
) -> tuple[tuple[ImportRef, ...], tuple[OpaqueImport, ...]]:
    """The runtime import calls, split by whether the target can be read."""
    importers = _importer_spellings(imports)
    calls = [node for node in call_nodes if _is_import_call(node, importers, source)]
    read = [(node, _dynamic_import(node, source)) for node in calls]
    refs = [_mark_import([ref], node, guards, source)[0] for node, ref in read if ref is not None]
    opaque = [_opaque_import(node, source) for node, ref in read if ref is None]
    return (
        tuple(sorted(refs, key=lambda ref: (ref.line, ref.module))),
        tuple(sorted(opaque, key=lambda site: site.line)),
    )


def _opaque_import(node, source: bytes) -> OpaqueImport:
    return OpaqueImport(
        line=node.start_point[0] + 1,
        function=_enclosing_scope(node, source),
        prefix=opaque_prefix(_arguments(node)[0], source),
    )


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
    return ImportRef(
        module=module, imported_names=(), is_relative=False, line=node.start_point[0] + 1
    )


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
    return str_value(values[0], source) if values else None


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


class _Spots(NamedTuple):
    """What reading one site of a file needs: its bytes and its guards."""

    source: bytes
    guards: Guards

    def call(self, node: Node, bound: frozenset[str]) -> CallRef | None:
        """`_handle_call`, flagged `type_checking` when the call never runs."""
        ref = _handle_call(node, self.source, bound)
        if ref is None or not self.guards.cover(node):
            return ref
        return ref.model_copy(update={"type_checking": True})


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

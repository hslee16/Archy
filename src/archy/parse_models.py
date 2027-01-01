"""What one parse reads from a file.

A leaf beside the parser, so resolving and assembling the graph need not load tree-sitter.

archy:owns        CallRef, FunctionComplexity, ImportRef, OpaqueImport, ParseResult,
                  format_names
archy:mirrored-by CallRef -> archy.graph_assemble, archy.graph_resolve,
                  archy.parse_shadowing, archy.parser, archy.simulate_rewrite,
                  FunctionComplexity -> archy.complexity, archy.duplicates,
                  archy.graph_assemble, OpaqueImport -> archy.mcp_payloads,
                  archy.parser, format_names -> archy.cli_render_check,
                  archy.cli_render_depth, archy.cli_render_graph,
                  archy.cli_render_history, archy.ratchet
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class FunctionComplexity(BaseModel):
    """A single function (or method, or nested def) and its CC.

    `qualified_name` is dotted via class/function ancestors, e.g.
    `Foo.bar` for a method or `outer.inner` for a nested def. Module
    functions are unqualified.

    `shape_hash` / `size` describe the function *body* as a normalized
    structural fingerprint (see `archy.complexity._analyze_body`): identifiers and literals
    are folded to placeholders and layout is left out, so two functions that differ
    only by names, numbers, constants, string contents or layout share a hash.
    `size` is the count of normalized tokens (an AST-node count, layout-invariant).
    Both power duplicate-function detection (`archy.duplicates`); `shape_hash` is
    `""` for an empty body.
    """

    model_config = ConfigDict(frozen=True)

    name: str
    qualified_name: str
    line: int
    cyclomatic: int
    shape_hash: str = ""
    size: int = 0


class ImportRef(BaseModel):
    """A single import statement extracted from a source file.

    `module` is the dotted path written after `import` or `from`. For
    relative imports the leading dots are preserved (e.g. '.', '..pkg').
    `imported_names` is the tuple of source names from a
    `from X import a, b, c` form - these may be submodules of `X`, so the
    graph resolver checks both `X` and `X.a` against the internal module
    set. For plain `import X` forms it is empty. `imported_aliases` runs
    parallel to `imported_names`: each entry is the local rebinding name
    from `as`, or None if the name was imported under its source spelling.

    `type_checking` is True when the statement sits in a branch that never
    runs: the body of `if TYPE_CHECKING:` in any spelling `parse_guards` knows,
    or the `else:` of `if not TYPE_CHECKING:` (#520, #1827). It is not a
    runtime dependency, which is what lets `archy cycles` offer to leave such
    edges out. The `else:` of `if TYPE_CHECKING:` and a test that is not
    proven false are plain imports.

    `deferred` is True when the statement does not run while its module is
    imported: it sits inside a function or lambda body (it runs on call), or it
    is a PEP 810 `lazy import`. It is a label only; the edge still counts as a
    dependency (#1191).
    """

    model_config = ConfigDict(frozen=True)

    module: str
    imported_names: tuple[str, ...]
    is_relative: bool
    line: int  # 1-indexed
    imported_aliases: tuple[str | None, ...] = ()
    type_checking: bool = False
    deferred: bool = False


# Names listed on one line of text output; the JSON forms always carry all of them.
_NAMES_SHOWN = 8


def format_names(names: tuple[str, ...] | None) -> str:
    """`  [names: a, b]` for an edge's text line, or "" when the names are unknown."""
    if names is None:
        return ""
    shown = ", ".join(names[:_NAMES_SHOWN])
    more = len(names) - _NAMES_SHOWN
    return f"  [names: {shown}, +{more} more]" if more > 0 else f"  [names: {shown}]"


class CallRef(BaseModel):
    """A single call site `f(...)` or `a.b.c(...)` extracted from a source file.

    `head` is the leftmost identifier of the callee expression (the binding
    we look up in the file's import alias table). `chain` is the remaining
    attribute path after the head: `mod.sub.foo()` → head=`mod`, chain=
    `('sub','foo')`. Calls whose function expression doesn't start with a
    bare identifier (subscript, lambda, nested call result, etc.) are
    dropped at parse time and never appear here. The line is 1-indexed.

    `type_checking` is True when the call sits in a branch that never runs,
    as `ImportRef.type_checking` is for an import (#1828).
    """

    model_config = ConfigDict(frozen=True)

    head: str
    chain: tuple[str, ...]
    line: int
    type_checking: bool = False


class OpaqueImport(BaseModel):
    """A runtime import call whose target is not written out, so no edge exists.

    `function` is the dotted name of the enclosing classes and functions, or
    None at module level.
    """

    model_config = ConfigDict(frozen=True)

    line: int  # 1-indexed
    function: str | None = None
    prefix: str | None = None  # A written prefix hint, not an import edge.


# The name `ParseResult.bindings` gives a `from x import *` statement, which
# `ImportRef` alone cannot tell from `import x`.
STAR_BINDING = "*"


class ParseResult(BaseModel):
    """Everything archy reads from one file in a single parse.

    `has_main_guard` is True when the module body has a top-level
    `if __name__ == "__main__":` (either operand order), i.e. the file is
    written to be run directly. It is one of the facts `required:` rules use to
    derive the `@entrypoints` set, so a script added outside every declared
    glob is still governed.
    """

    model_config = ConfigDict(frozen=True)

    imports: tuple[ImportRef, ...]
    has_errors: bool
    # `import_module("a.b")` / `__import__("a.b")` with a literal name (#831).
    # Apart from `imports` because they bind no name in the module, so alias and
    # re-export resolution must not read them.
    dynamic_imports: tuple[ImportRef, ...] = ()
    opaque_imports: tuple[OpaqueImport, ...] = ()
    calls: tuple[CallRef, ...] = ()
    functions: tuple[FunctionComplexity, ...] = ()
    has_main_guard: bool = False
    # (name, line) for each name the module body binds other than by
    # `from x import name`: defs, classes, assignments, `import x`, and
    # `STAR_BINDING` for a star import (#1745).
    bindings: tuple[tuple[str, int], ...] = ()
    # The `bindings` that always run: those outside every `if`, `try`, loop,
    # `with` and `match` (#1935).
    certain_bindings: tuple[tuple[str, int], ...] = ()
    # The names `__all__` spells out, which are all `import *` takes; None if
    # the module never writes it. A computed part is not read.
    star_names: tuple[str, ...] | None = None
    # What a star re-export is followed through (#1936): every top-level
    # statement records its bindings, and every write of `__all__` is literal.
    is_plain: bool = False
    has_literal_all: bool = False

"""Resolving imports and call targets to modules, including re-exports and aliases.

archy:owns        Reexports, resolve_from_import, resolve_relative_import
archy:mirrored-by _follow_reexport_chains -> archy.conventions_collect, archy.graph,
                  resolve_from_import -> archy.conventions_collect, archy.graph,
                  resolve_relative_import -> archy.conventions_classes,
                  archy.conventions_collect, archy.graph
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Iterator
from typing import NamedTuple

from archy.graph_models import Module
from archy.parse_models import CallRef, ImportRef, ParseResult


class Reexports(NamedTuple):
    """Per package, each re-exported name's defining module and its spelling there."""

    targets: dict[str, dict[str, str]]
    names: dict[str, dict[str, str]]


class _FromImport(NamedTuple):
    """One `from base import names` statement and the module that wrote it."""

    base: str
    imported_names: tuple[str, ...]
    importer: str


def _resolve_targets(
    ref: ImportRef,
    source_module: Module,
    internal_qualnames: set[str],
    reexport_maps: dict[str, dict[str, str]],
) -> list[str]:
    """Map an ImportRef to one or more target qualnames.

    Why "one or more": `from pkg import a, b` may pull in two separate
    submodules (pkg.a, pkg.b) or two names from pkg's namespace. We can't
    tell statically without semantic analysis, so we emit edges to every
    imported name that resolves to a known internal module, and otherwise
    fall back to the base's longest internal prefix or top-level package, except that
    a prefix which holds the importer yields no edge (#1201).
    """
    return _resolve_base_and_targets(ref, source_module, internal_qualnames, reexport_maps)[1]


def _resolve_base_and_targets(
    ref: ImportRef,
    source_module: Module,
    internal_qualnames: set[str],
    reexport_maps: dict[str, dict[str, str]],
) -> tuple[str, list[str]]:
    """The base `ref` resolves from, and the targets; `("", [])` past the project root."""
    if ref.is_relative:
        base = _resolve_relative_base(ref.module, source_module)
        if base is None:
            return "", []
        site = _FromImport(base, ref.imported_names, source_module.qualname)
        return base, _expand_with_imported_names(site, internal_qualnames, reexport_maps)

    source = source_module.qualname
    ref = _read_as_sibling(ref, source, internal_qualnames)
    return _absolute_import(ref, source, internal_qualnames, reexport_maps)


def _resolve_target_names(
    ref: ImportRef,
    source_module: Module,
    internal_qualnames: set[str],
    reexports: Reexports,
) -> dict[str, tuple[str, ...] | None]:
    """`_resolve_targets`, with the names `ref` takes from each target (#1720).

    None means the names used are unknown: `import x`, `from x import *`, and a
    `from pkg import submodule`, which imports the whole module. A name is given
    as the TARGET spells it: the source of a re-export alias, or `sub.name` when
    the edge fell back to a prefix of the written module.
    """
    base, targets = _resolve_base_and_targets(
        ref, source_module, internal_qualnames, reexports.targets
    )
    if not ref.imported_names:
        return dict.fromkeys(targets)
    taken: dict[str, set[str | None]] = {target: set() for target in targets}
    for name in ref.imported_names:
        target, entry = _name_on_target(base, name, internal_qualnames, reexports)
        # A name with no edge of its own (an unresolved one under an init-less
        # base) is in no target's list.
        if target in taken:
            taken[target].add(entry)
    return {target: _known_names(entries) for target, entries in taken.items()}


def _name_on_target(
    base: str, name: str, internal_qualnames: set[str], reexports: Reexports
) -> tuple[str, str | None]:
    """The module `from base import name` lands on, and the entry it puts on that edge."""
    target = _resolve_imported_name(base, name, internal_qualnames, reexports.targets.get(base, {}))
    if target is None:
        target = _external_target(base, internal_qualnames)
        return target, f"{base}.{name}".removeprefix(f"{target}.")
    if target == f"{base}.{name}" and target in internal_qualnames:
        return target, None
    return target, reexports.names[base][name]


def _known_names(entries: set[str | None]) -> tuple[str, ...] | None:
    """Sorted, or None if any entry is unknown: a partial list would read as complete."""
    named = [entry for entry in entries if entry is not None]
    return tuple(sorted(named)) if named and len(named) == len(entries) else None


def _merge_names(
    first: tuple[str, ...] | None, second: tuple[str, ...] | None
) -> tuple[str, ...] | None:
    """The names of an edge two statements make; unknown if either is."""
    if first is None or second is None:
        return None
    return tuple(sorted({*first, *second}))


def _read_as_sibling(ref: ImportRef, source: str, internal_qualnames: set[str]) -> ImportRef:
    """`ref`, or a copy naming the sibling module when `_initless_sibling` finds one."""
    sibling = _initless_sibling(ref.module, source, internal_qualnames)
    return ref if sibling == ref.module else ref.model_copy(update={"module": sibling})


def _is_bare_foreign_head(head: str, module: str, internal_qualnames: set[str]) -> bool:
    """Whether `module` starts with a name the project does not define (a sibling candidate)."""
    if not head or head in internal_qualnames:
        return False
    return _external_target(module, internal_qualnames) == head


def _initless_sibling(module: str, source: str, internal_qualnames: set[str]) -> str:
    """`import helpers` in an init-less `tests/` is the sibling `tests/helpers.py` (#1210).

    pytest puts such a directory on `sys.path`, so a bare name that is nothing in the
    project resolves beside the importer. Only a directory that is not itself a package
    gets it, and only when the name's first part is a module that directory holds; a
    name the project already defines keeps its meaning.
    """
    head = module.partition(".")[0]
    if not _is_bare_foreign_head(head, module, internal_qualnames):
        return module
    folder = source.rpartition(".")[0]
    if not folder or folder in internal_qualnames:
        return module
    sibling = f"{folder}.{head}"
    return f"{folder}.{module}" if sibling in internal_qualnames else module


def resolve_from_import(
    base: str,
    imported_names: Iterable[str],
    known: set[str] | frozenset[str],
    reexports: dict[str, dict[str, str]],
) -> list[str]:
    """Which internal modules `from base import ...` actually reaches.

    🔴 SHARED BECAUSE THE TWO CALLERS MUST AGREE. `archy.conventions_collect` answers
    the same question for `conventions --module`, and when it had its own copy
    the two disagreed five separate ways (#414), every one a case where the
    lookup contradicted `archy impact` on archy's own source. A lookup whose
    purpose is being trusted in the negative cannot disagree with the graph it
    sits beside, so the decision lives here once.

    `from pkg import submodule` is an edge to the SUBMODULE, not to `pkg`.
    A name the package re-exports routes to the module that defines it. The
    bare package is the fallback only when neither applies, which is when the
    package really is the thing imported, including `from . import NAME` where
    NAME is defined directly in the `__init__.py`. That holds per name, so
    `from . import submodule, NAME` reaches both the submodule and the package,
    the same edges the two-line spelling gives (#1203).
    """
    targets: list[str] = []
    pkg_map = reexports.get(base, {})
    any_unresolved = False
    for name in imported_names:
        target = _resolve_imported_name(base, name, known, pkg_map)
        if target is None:
            any_unresolved = True
        elif target not in targets:
            targets.append(target)
    if base not in known or base in targets:
        return targets
    if any_unresolved or not targets:
        targets.append(base)
    return targets


def _resolve_imported_name(
    base: str,
    name: str,
    known: set[str] | frozenset[str],
    pkg_map: dict[str, str],
) -> str | None:
    """Where `name` in `from base import name` lands, or None when neither rule applies.

    One copy of the routing decision, because `resolve_from_import` (edges) and
    `_build_alias_table` (call resolution) each need it and must not drift: an
    import edge and a call edge for the same name that disagreed would put two
    different targets in front of every downstream metric. The None case is
    deliberately left to the caller, since the edge path adds the package once
    for however many names did not resolve, while the alias path assigns a
    fallback to each unresolved local name.
    """
    submodule = f"{base}.{name}"
    if submodule in known:
        return submodule
    return pkg_map.get(name)


def resolve_relative_import(module: str | None, level: int, package: str) -> str | None:
    """Turn `from . import x` / `from ..y import z` into an absolute dotted name.

    Shared for the same reason as `resolve_from_import`: a relative import is
    invisible to a plain name match, so a census that resolved it differently
    from the graph would answer "no, it does not import that" about a module
    that plainly does.

    `package` is the CONTAINING package, so a caller holding a module rather
    than a package strips the last segment before calling. None means the
    import walks past the project root; Python rejects it at runtime too, and
    returning the bare suffix would invent an edge to whatever top-level module
    happened to share the name.
    """
    if not level:
        return module or None
    parts = package.split(".") if package else []
    up = level - 1  # `from .` stays in the current package
    if up >= len(parts):
        return None
    base = ".".join(parts[: len(parts) - up])
    joined = f"{base}.{module}" if module else base
    return joined or None


def _expand_with_imported_names(
    site: _FromImport,
    internal_qualnames: set[str],
    reexport_maps: dict[str, dict[str, str]],
) -> list[str]:
    # `from X import a, b` is statically ambiguous (a, b may be submodules or
    # symbols in X's namespace). Prefer known submodules even when X is an
    # init-less directory with no graph node; also consult X's re-export map
    # so that `from pkg import Foo` resolves to the file where Foo actually
    # lives rather than the package node (which would manufacture a cycle).
    # For external X we fall back to the longest internal prefix, else the
    # top-level package (see below).
    base = site.base
    if site.imported_names:
        targets = resolve_from_import(base, site.imported_names, internal_qualnames, reexport_maps)
        if targets:
            return targets

    # Fallback: try the longest internal prefix first (e.g. an external
    # path that happens to share a prefix with an internal package). If no
    # internal prefix matches, attribute the edge to the top-level package.
    target = _external_target(base, internal_qualnames)
    # A module that is not in the tree (a generated `_version.py`, an unbuilt extension)
    # must not become an edge to a package that holds the importer: it is a false
    # self-import, and a false cycle with every sibling that the package imports (#1201).
    if _is_false_self_import(target, site, internal_qualnames):
        return []
    return [target]


def _is_false_self_import(target: str, site: _FromImport, internal_qualnames: set[str]) -> bool:
    """Whether falling back to `target` would point the importer at a package holding it."""
    if target == site.base or target not in internal_qualnames:
        return False
    return _holds(target, site.importer)


def _holds(package: str, module: str) -> bool:
    """Whether `module` is `package` or lives under it."""
    return module == package or module.startswith(f"{package}.")


def _resolve_relative_base(
    raw: str,
    source_module: Module,
) -> str | None:
    """Resolve a leading-dot import to the absolute qualname of the from-module."""
    leading_dots = 0
    for ch in raw:
        if ch == ".":
            leading_dots += 1
        else:
            break
    suffix = raw[leading_dots:]

    # This side carries the dots inside the raw module string and holds a
    # Module rather than a package name, so it adapts both before handing the
    # decision to the shared resolver.
    src_parts = source_module.qualname.split(".")
    if not source_module.is_package:
        src_parts = src_parts[:-1]
    return resolve_relative_import(suffix or None, leading_dots, ".".join(src_parts))


def _build_reexports(
    modules: list[Module],
    parse_results: dict[str, ParseResult],
    internal_qualnames: set[str],
) -> Reexports:
    # Re-exports live in package __init__.py files. For each `from .x import Foo`
    # (or absolute self-reference), retain the source module AND symbol name so
    # an alias at one hop does not change which binding the next hop follows. The
    # consumer-side resolver can route `from pkg import Foo` to `pkg.x` instead
    # of falling back to `pkg`.
    maps: dict[str, dict[str, tuple[str, str]]] = {}
    for m in modules:
        if not m.is_package:
            continue
        result = parse_results.get(m.qualname)
        if result is None:
            continue
        pkg_map = _package_reexports(m, result, internal_qualnames)
        if pkg_map:
            maps[m.qualname] = pkg_map
    # Rewrites `maps` in place to the final (module, name) of each chain.
    targets = _follow_reexport_chains(maps)
    names = {pkg: {name: source for name, (_, source) in m.items()} for pkg, m in maps.items()}
    return Reexports(targets, names)


def _package_reexports(
    package: Module, result: ParseResult, internal_qualnames: set[str]
) -> dict[str, tuple[str, str]]:
    pkg_map: dict[str, tuple[str, str]] = {}
    for ref in result.imports:
        source = _reexport_source(ref, package, internal_qualnames)
        if source is None:
            continue
        for name, local in _local_bindings(ref):
            pkg_map[local] = (source, name)
    return pkg_map


def _follow_reexport_chains(
    maps: dict[str, dict[str, tuple[str, str]]], *, max_depth: int = 8
) -> dict[str, dict[str, str]]:
    # If pkg/__init__.py re-exports name X from pkg.sub, and pkg.sub/__init__.py
    # re-exports X from pkg.sub.impl, the consumer's `from pkg import X`
    # should land on pkg.sub.impl, following source names through any aliases.
    # Walk each (pkg, name) -> (target, source_name)
    # in place, capped at max_depth so a malicious cycle (A re-exports from B,
    # B re-exports from A) cannot loop forever.
    for pkg, name_map in maps.items():
        for name, target in name_map.items():
            name_map[name] = _final_reexport_target(maps, pkg, target, max_depth)
    return {
        pkg: {name: target for name, (target, _) in names.items()} for pkg, names in maps.items()
    }


def _final_reexport_target(
    maps: dict[str, dict[str, tuple[str, str]]],
    pkg: str,
    binding: tuple[str, str],
    max_depth: int,
) -> tuple[str, str]:
    target, source_name = binding
    visited: set[str] = {pkg}
    for _ in range(max_depth):
        deeper = maps.get(target, {}).get(source_name)
        if deeper is None or deeper[0] in visited:
            break
        visited.add(target)
        target, source_name = deeper
    return target, source_name


def _reexport_source(
    ref: ImportRef,
    package: Module,
    internal_qualnames: set[str],
) -> str | None:
    if not ref.imported_names:
        return None
    if ref.is_relative:
        base = _resolve_relative_base(ref.module, package)
    else:
        base = _src_layout_base(ref.module, internal_qualnames)
        if base != package.qualname and not base.startswith(package.qualname + "."):
            # Re-exports of *external* modules don't help us resolve cycles inside
            # the project, so we skip them.
            return None
    if base is None or base not in internal_qualnames:
        return None
    return base


def _build_alias_table(
    imports: tuple[ImportRef, ...],
    source_module: Module,
    internal_qualnames: set[str],
    reexport_maps: dict[str, dict[str, str]],
) -> dict[str, str]:
    """Map each name a source module has in scope after its imports to its target qualname.

    Shares `_resolve_imported_name` with the import-edge path so call
    resolution and import resolution agree on where each name comes from.
    `from X import a, b` populates one entry per imported name; `import
    X.Y` binds only the top-level name `X` per Python's actual import
    semantics. Function-local imports are merged into the module-level
    table - this slightly over-resolves (an inner-scope binding can leak
    to outer call sites in our static view), matching the import graph's
    existing behavior on function-local imports.
    """
    table: dict[str, str] = {}
    for ref in imports:
        effective = ref
        if ref.is_relative:
            base = _resolve_relative_base(ref.module, source_module)
            if base is None:
                continue
        else:
            effective = _read_as_sibling(ref, source_module.qualname, internal_qualnames)
            base, _ = _absolute_import(
                effective, source_module.qualname, internal_qualnames, reexport_maps
            )
        if ref.imported_names:
            table.update(_from_import_bindings(effective, base, internal_qualnames, reexport_maps))
            continue
        binding = _plain_import_binding(effective, base, source_module.qualname, internal_qualnames)
        binding = _written_name_binding(ref, effective, binding)
        if binding is not None:
            table[binding[0]] = binding[1]
    return table


def _written_name_binding(
    ref: ImportRef, effective: ImportRef, binding: tuple[str, str] | None
) -> tuple[str, str] | None:
    """`binding` (from `effective`), keeping the name `ref` wrote.

    `import helpers` read as `tests.helpers` still binds `helpers`, to the sibling,
    not `tests`.
    """
    if _binding_is_already_written(ref, effective, binding):
        return binding
    head = ref.module.partition(".")[0]
    return head, f"{effective.module[: -len(ref.module)]}{head}"


def _binding_is_already_written(
    ref: ImportRef, effective: ImportRef, binding: tuple[str, str] | None
) -> bool:
    """Whether `binding` needs no rewrite: nothing bound, no sibling reading, or an alias."""
    return binding is None or effective is ref or bool(ref.imported_aliases)


def _from_import_bindings(
    ref: ImportRef,
    base: str,
    internal_qualnames: set[str],
    reexport_maps: dict[str, dict[str, str]],
) -> dict[str, str]:
    """One entry per name `from base import ...` binds, in source order."""
    pkg_map = reexport_maps.get(base, {})
    bindings: dict[str, str] = {}
    named = [(name, local) for name, local in _local_bindings(ref) if local]
    for name, local in named:
        resolved = _resolve_imported_name(base, name, internal_qualnames, pkg_map)
        bindings[local] = (
            _external_target(base, internal_qualnames) if resolved is None else resolved
        )
    return bindings


def _plain_import_binding(
    ref: ImportRef, base: str, source: str, internal_qualnames: set[str]
) -> tuple[str, str] | None:
    """The (name, target) a plain `import X.Y [as Z]` binds, or None if it binds nothing."""
    alias = ref.imported_aliases[0] if ref.imported_aliases else None
    if alias:
        # `import X.Y as Z` binds Z to the deepest module (X.Y), unlike
        # bare `import X.Y` which only binds the top-level name X --
        # the alias short-circuits Python's attribute-walk semantics.
        return alias, _external_target(base, internal_qualnames)
    # `import X.Y` binds only the top-level name `X` per Python's
    # actual import semantics (X.Y is accessed via attribute on X).
    top = ref.module.split(".")[0]
    if not top:
        return None
    return top, _top_package_binding(top, base == ref.module, source, internal_qualnames)


def _top_package_binding(
    top: str, as_written: bool, source: str, internal_qualnames: set[str]
) -> str:
    """What `import top.x` binds `top` to; `as_written` means no `src.` rewrite applied."""
    bound = _external_target(_src_layout_base(top, internal_qualnames), internal_qualnames)
    # Read as written, `top` still means the rewritten package unless that is the
    # importer: `import pkg.b` inside `pkg/b.py` must leave `pkg` bound to
    # `src.pkg`, so that `pkg.a.f()` still lands.
    if as_written and bound == source:
        return _external_target(top, internal_qualnames)
    return bound


def _local_bindings(ref: ImportRef) -> Iterator[tuple[str, str]]:
    """Yield `(imported_name, local_name)` for each name a `from X import ...` binds.

    `imported_aliases` may be shorter than `imported_names`; a name with no
    alias binds under itself. Kept in one place so the re-export map and the
    call-resolution alias table cannot disagree on that padding rule.
    """
    for i, name in enumerate(ref.imported_names):
        alias = ref.imported_aliases[i] if i < len(ref.imported_aliases) else None
        yield name, alias or name


def _src_layout_base(module: str, internal_qualnames: set[str] | frozenset[str]) -> str:
    """Resolve `infra.x` to `src.infra.x` when `src/` is a package used as the import root.

    A `src/__init__.py` makes archy name every module `src.*`, while a src-layout
    project imports them as `infra.*`, so each such import used to resolve external
    and the graph lost its edges (#853: definit-dsa 0 internal edges, ruff 2563).
    `ruff analyze graph` puts `src` on its import path by default, so this matches it.

    Only an import whose top-level name is NOT itself internal is rewritten, so a real
    top-level package of the same name still wins, and `from src.x import y` is untouched.
    A standard-library name is never rewritten: with `src/logging.py` in a project that
    imports itself as `src.*`, `import logging` is the stdlib at runtime (#1202).
    """
    top = module.split(".", 1)[0]
    if top in sys.stdlib_module_names or top in internal_qualnames:
        return module
    return f"src.{module}" if f"src.{top}" in internal_qualnames else module


def _absolute_import(
    ref: ImportRef,
    source: str,
    internal_qualnames: set[str],
    reexport_maps: dict[str, dict[str, str]],
) -> tuple[str, list[str]]:
    """The base an absolute import resolves from, and the targets it reaches.

    A `src.` rewrite never targets `source` itself. Only that target is dropped, and
    the import is read as written only when nothing else is left: a wrapper
    `src/redis.py` doing `import redis` means the installed package (#1202).
    """
    base = _src_layout_base(ref.module, internal_qualnames)
    site = _FromImport(base, ref.imported_names, source)
    targets = _expand_with_imported_names(site, internal_qualnames, reexport_maps)
    if base == ref.module:
        return base, targets
    others = [target for target in targets if target != source]
    if others:
        return base, others
    as_written = _FromImport(ref.module, ref.imported_names, source)
    return ref.module, _expand_with_imported_names(as_written, internal_qualnames, reexport_maps)


def _external_target(base: str, internal_qualnames: set[str]) -> str:
    """Collapse a dotted path to its longest internal prefix, else its top-level pkg.

    Returns `base` itself when `base` is internal, so callers need no
    `in internal_qualnames` branch of their own."""
    parts = base.split(".")
    for end in range(len(parts), 0, -1):
        candidate = ".".join(parts[:end])
        if candidate in internal_qualnames:
            return candidate
    return parts[0]


def _resolve_call_target(
    call: CallRef,
    alias_table: dict[str, str],
    internal_qualnames: set[str],
) -> str | None:
    """Resolve a CallRef to the target module qualname, or None if unresolvable.

    The leftmost identifier (`call.head`) must appear in the alias table -
    we don't try to follow class-attribute or assignment chains. The
    chain segments before the trailing function name are then walked
    against `internal_qualnames` to find the longest internal prefix
    (`import pkg; pkg.sub.foo()` resolves to `pkg.sub` rather than the
    import-edge target `pkg`). When no deeper internal match exists we
    fall back to the alias-table target, which is already a node in the
    graph (it was the import target).
    """
    base = alias_table.get(call.head)
    if base is None:
        return None
    base_parts = base.split(".")
    # The trailing chain segment is the function name being called; a module
    # itself isn't callable, so don't extend the candidate qualname through it.
    chain_for_module = list(call.chain[:-1]) if call.chain else []
    extended = base_parts + chain_for_module
    for end in range(len(extended), len(base_parts), -1):
        candidate = ".".join(extended[:end])
        if candidate in internal_qualnames:
            return candidate
    return base

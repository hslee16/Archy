"""Which names each package re-exports, and the module each one lands in.

archy:mirrored-by _build_reexports -> archy.conventions_collect, archy.graph_assemble,
                  archy.simulate_rewrite
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import NamedTuple

from archy.graph_bindings import Namespaces, _runs_on_import, _star_gives
from archy.graph_models import Module
from archy.graph_resolve import (
    Reexports,
    _local_bindings,
    _resolve_relative_base,
    _src_layout_base,
)
from archy.parse_models import STAR_BINDING, ImportRef, ParseResult


def _build_reexports(
    modules: list[Module],
    parse_results: Mapping[str, ParseResult],
    internal_qualnames: set[str],
) -> Reexports:
    # Re-exports live in package __init__.py files. For each `from .x import Foo`
    # (or absolute self-reference), retain the source module AND symbol name so
    # an alias at one hop does not change which binding the next hop follows. The
    # consumer-side resolver can route `from pkg import Foo` to `pkg.x` instead
    # of falling back to `pkg`.
    maps = _package_maps(modules, parse_results, internal_qualnames)
    spaces = Namespaces(
        {m.qualname: m for m in modules},
        parse_results,
        lambda ref, module: _base_of(ref, module, internal_qualnames),
        lambda ref, module: _reexport_source(ref, module, internal_qualnames),
    )
    copies = _self_copies(modules, parse_results, internal_qualnames)
    chains = _Chains(maps, internal_qualnames, spaces, copies=copies)
    targets: dict[str, dict[str, str]] = {}
    names: dict[str, dict[str, str | None]] = {}
    for package, name in _reexported_names(maps, spaces):
        final = chains.final(package, name)
        if final is not None:
            targets.setdefault(package, {})[name], names.setdefault(package, {})[name] = final
    return Reexports(targets, names)


def _package_maps(
    modules: list[Module],
    parse_results: Mapping[str, ParseResult],
    internal_qualnames: set[str],
) -> dict[str, dict[str, tuple[str, str | None]]]:
    """Each package's re-export bindings as written, chains not yet followed."""
    maps = {
        m.qualname: _package_reexports(
            m, parse_results[m.qualname], internal_qualnames, parse_results
        )
        for m in modules
        if m.is_package and m.qualname in parse_results
    }
    return {package: pkg_map for package, pkg_map in maps.items() if pkg_map}


def _self_copies(
    modules: list[Module],
    parse_results: Mapping[str, ParseResult],
    internal_qualnames: set[str],
) -> dict[tuple[str, str], int]:
    """The line of each `from . import x as y` in a package: `y` is what `x` was there."""
    return {
        (module.qualname, local): ref.line
        for module in modules
        if module.is_package and module.qualname in parse_results
        for ref in filter(_runs_on_import, parse_results[module.qualname].imports)
        if _reexport_source(ref, module, internal_qualnames) == module.qualname
        for name, local in _local_bindings(ref)
        if name != local
    }


def _reexported_names(
    maps: dict[str, dict[str, tuple[str, str | None]]], spaces: Namespaces
) -> Iterator[tuple[str, str]]:
    """Every (package, name) re-exported, and every submodule name `__init__` may bind."""
    yield from ((package, name) for package, name_map in maps.items() for name in name_map)
    yield from _bound_submodules(maps, spaces)


def _bound_submodules(
    maps: dict[str, dict[str, tuple[str, str | None]]], spaces: Namespaces
) -> Iterator[tuple[str, str]]:
    """The submodule names `__init__` may bind that no `from` import re-exports."""
    for qualname in spaces.modules:
        package, _, name = qualname.rpartition(".")
        if name not in maps.get(package, {}) and _may_bind(spaces, package, name):
            yield package, name


def _may_bind(spaces: Namespaces, package: str, name: str) -> bool:
    """Whether `package`'s `__init__` binds `name` other than by `from x import`."""
    module = spaces.modules.get(package)
    result = spaces.parses.get(package) if module and module.is_package else None
    if result is None:
        return False
    # A star import binds names that cannot be listed, so it may bind any.
    bound = {bound for bound, _ in result.bindings}
    return bool(bound & {name, STAR_BINDING}) or name in _aliased_imports(result)


def _aliased_imports(result: ParseResult) -> set[str]:
    plain = (ref for ref in result.imports if not ref.imported_names)
    return {alias for ref in plain for alias in ref.imported_aliases if alias}


def _base_of(ref: ImportRef, module: Module, internal_qualnames: set[str]) -> str | None:
    """The module `ref` in `module` imports from, or names."""
    if ref.is_relative:
        return _resolve_relative_base(ref.module, module)
    return _src_layout_base(ref.module, internal_qualnames)


def _package_reexports(
    package: Module,
    result: ParseResult,
    internal_qualnames: set[str],
    parse_results: Mapping[str, ParseResult],
) -> dict[str, tuple[str, str | None]]:
    functions = _module_functions(result)
    redefined = dict(result.certain_bindings)
    stars = {line for bound, line in result.bindings if bound == STAR_BINDING}
    starred: list[ImportRef] = []
    imports: list[ImportRef] = []
    for ref in _in_winning_order(result):
        is_star = not ref.imported_names and ref.line in stars
        (starred if is_star else imports).append(ref)

    def keeps(ref: ImportRef, local: str) -> bool:
        return _reexports(ref, local, functions, redefined.get(local))

    pkg_map: dict[str, tuple[str, str | None]] = {}
    for ref in imports:
        _end_aliases(pkg_map, ref)
        pkg_map.update(
            (local, target)
            for local, target in _import_bindings(ref, package, internal_qualnames)
            if keeps(ref, local)
        )
    # A star only places a name that nothing else in the `__init__` could bind.
    taken = {name for name, _ in result.bindings}.union(*map(_bound_names, imports))
    sources = _star_sources(starred, package, internal_qualnames, parse_results)
    pkg_map.update(
        (name, (source, name))
        for name, source in _sole_givers(result, sources, len(starred)).items()
        if name not in taken
    )
    return pkg_map


def _end_aliases(pkg_map: dict[str, tuple[str, str | None]], ref: ImportRef) -> None:
    """A later import of a name, from anywhere, ends `import pkg.mod as name`."""
    for name in _bound_names(ref) & pkg_map.keys():
        if pkg_map[name][1] is None:
            del pkg_map[name]


def _bound_names(ref: ImportRef) -> set[str]:
    """The names a non-star import binds, whether or not they are re-exported."""
    if ref.imported_names:
        return {local for _, local in _local_bindings(ref)}
    alias = ref.imported_aliases[0] if ref.imported_aliases else None
    return {alias or ref.module.split(".")[0]}


def _import_bindings(
    ref: ImportRef, package: Module, internal_qualnames: set[str]
) -> Iterator[tuple[str, tuple[str, str | None]]]:
    """The names one non-star import of an `__init__` re-exports."""
    find = _named_bindings if ref.imported_names else _alias_bindings
    yield from find(ref, package, internal_qualnames)


def _star_sources(
    starred: list[ImportRef],
    package: Module,
    internal_qualnames: set[str],
    parse_results: Mapping[str, ParseResult],
) -> list[tuple[ImportRef, str, ParseResult]]:
    """The modules of the project that `from x import *` statements take from."""
    found = ((ref, _internal_source(ref, package, internal_qualnames)) for ref in starred)
    return [
        (ref, source, parse_results[source])
        for ref, source in found
        if source is not None and source in parse_results
    ]


def _sole_givers(
    package: ParseResult, sources: list[tuple[ImportRef, str, ParseResult]], stars: int
) -> dict[str, str]:
    """Each name one star visibly gives and no other star could (#1936).

    Which of two stars runs last, or at all, is not known, and a star that cannot
    be read through (outside the project, or into a module with a star of its own)
    could bind any name, so either leaves the name on the package.
    """
    if not _all_readable(package, sources, stars):
        return {}
    givers: dict[str, set[str]] = {}
    for _, source, result in sources:
        for name in _all_gives(result):
            givers.setdefault(name, set()).add(source)
    return {name: source for name, found in givers.items() if len(found) == 1 for source in found}


def _all_readable(
    package: ParseResult, sources: list[tuple[ImportRef, str, ParseResult]], stars: int
) -> bool:
    """Whether the `__init__` and every one of its `stars` can be read through."""
    inside = package.is_plain and len(sources) == stars
    return inside and all(_is_readable(result) for _, _, result in sources)


def _is_readable(result: ParseResult) -> bool:
    """Whether everything `import *` takes from this module can be listed."""
    has_star = any(bound == STAR_BINDING for bound, _ in result.bindings)
    return result.is_plain and result.has_literal_all and not has_star


def _all_gives(result: ParseResult) -> set[str]:
    """`_star_gives`, plus the public names a plain `import x as name` binds."""
    gives = _star_gives(result)
    if result.star_names is None:
        imported = set().union(*(_bound_names(ref) for ref in result.imports if not ref.deferred))
        gives |= {name for name in imported if not name.startswith("_")}
    return gives


def _reexports(ref: ImportRef, local: str, functions: set[str], redefined: int | None) -> bool:
    """Whether `ref` still gives the package its name `local`."""
    # `def x(): from .impl import x` binds a local, and `x` stays the function
    # (#1934). Without one, as under a lazy `__getattr__`, it re-exports.
    hidden = ref.deferred and local in functions
    return not hidden and not _is_replaced(ref, redefined)


def _in_winning_order(result: ParseResult) -> list[ImportRef]:
    """The imports, the one that wins a name bound twice last."""
    # It is the runtime import's, whichever is written last: the one under
    # `if TYPE_CHECKING:` never runs (#1829), and the one inside a function has
    # not run yet.
    return sorted(result.imports, key=lambda ref: (not ref.type_checking, not ref.deferred))


def _named_bindings(
    ref: ImportRef, package: Module, internal_qualnames: set[str]
) -> Iterator[tuple[str, tuple[str, str]]]:
    """`from x import a as b`: `b` is `a` of `x`."""
    source = _reexport_source(ref, package, internal_qualnames)
    if source is not None:
        yield from ((local, (source, name)) for name, local in _local_bindings(ref))


def _alias_bindings(
    ref: ImportRef, package: Module, internal_qualnames: set[str]
) -> Iterator[tuple[str, tuple[str, None]]]:
    """`import pkg.mod as name`: `name` is the module (#1936)."""
    source = _internal_source(ref, package, internal_qualnames)
    if source is not None:
        yield from ((alias, (source, None)) for alias in ref.imported_aliases if alias)


def _is_replaced(ref: ImportRef, line: int | None) -> bool:
    """Whether a statement that always runs, at `line`, takes the name from `ref` (#1935).

    A `def`, `class` or assignment written later does; and any does over an import
    under `TYPE_CHECKING`, which never runs.
    """
    if line is None or ref.deferred:
        return False
    return ref.type_checking or line > ref.line


def _module_functions(result: ParseResult) -> set[str]:
    """Names a top-level `def` binds when the module runs, not a type stub's."""
    bound = {name for name, _ in result.bindings}
    return {function.qualified_name for function in result.functions} & bound


class _Chains(NamedTuple):
    """Follows one re-exported name to the module that has it."""

    maps: Mapping[str, Mapping[str, tuple[str, str | None]]]
    modules: set[str] | frozenset[str]
    spaces: Namespaces | None
    max_depth: int = 8
    copies: Mapping[tuple[str, str], int] = MappingProxyType({})

    def final(
        self,
        package: str,
        name: str,
        seen: frozenset[tuple[str, str]] = frozenset(),
        before: int | None = None,
    ) -> tuple[str, str | None] | None:
        """Where `from package import name` lands, or None for the default rule.

        A -> B -> A re-exports stop at the first repeat, and `max_depth` bounds
        a long chain.
        """
        # If pkg/__init__.py re-exports name X from pkg.sub, and pkg.sub/__init__.py
        # re-exports X from pkg.sub.impl, the consumer's `from pkg import X`
        # should land on pkg.sub.impl, following source names through any aliases.
        step = self._step(package, name) if before is None else self._copied(package, name, before)
        if step is None:
            return None
        source, source_name = step
        if source_name is None:
            return step
        seen = seen | {(package, name)}
        if (source, source_name) in seen:
            return package, name
        if len(seen) > self.max_depth:
            return step
        copied_at = self.copies.get((package, name)) if source == package else None
        final = self.final(source, source_name, seen, copied_at)
        return final or self._module(source, source_name) or step

    def _copied(self, package: str, name: str, before: int) -> tuple[str, str | None] | None:
        """`_step` as of line `before` of the `__init__`, where the copy was taken."""
        return self.spaces and self.spaces.binding(package, name, before=before)

    def _step(self, package: str, name: str) -> tuple[str, str | None] | None:
        """One hop: what `package`'s `__init__` takes `name` from."""
        if self.spaces is None or f"{package}.{name}" not in self.modules:
            return self.maps.get(package, {}).get(name)
        return self.spaces.binding(package, name)

    def _module(self, source: str, name: str) -> tuple[str, None] | None:
        """A name that turns out to be a module (`from .sub import leaf`) ends the
        chain ON that module, not on the package holding it (#1744).
        """
        submodule = f"{source}.{name}"
        return (submodule, None) if submodule in self.modules else None


def _follow_reexport_chains(
    maps: Mapping[str, Mapping[str, tuple[str, str | None]]], *, max_depth: int = 8
) -> dict[str, dict[str, str]]:
    """Each (package, name) -> module map, with chains followed; no module knowledge."""
    chains = _Chains(maps, frozenset(), None, max_depth)
    return {
        package: {name: (chains.final(package, name) or step)[0] for name, step in names.items()}
        for package, names in maps.items()
    }


def _reexport_source(
    ref: ImportRef,
    package: Module,
    internal_qualnames: set[str],
) -> str | None:
    return _internal_source(ref, package, internal_qualnames) if ref.imported_names else None


def _internal_source(
    ref: ImportRef,
    package: Module,
    internal_qualnames: set[str],
) -> str | None:
    """The module of this package or project that `ref` re-exports from."""
    if ref.is_relative:
        base = _resolve_relative_base(ref.module, package)
    else:
        base = _src_layout_base(ref.module, internal_qualnames)
        if base != package.qualname and not base.startswith(package.qualname + "."):
            # Re-exports of *external* modules don't help us resolve cycles inside
            # the project, so we skip them.
            return None
    return base if base in internal_qualnames else None

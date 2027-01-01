"""Which names each package re-exports, and the module each one lands in.

archy:mirrored-by _build_reexports -> archy.conventions_collect, archy.graph_assemble,
                  archy.simulate_rewrite
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import NamedTuple

from archy.graph_bindings import Namespaces, _runs_on_import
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
) -> dict[str, dict[str, tuple[str, str]]]:
    """Each package's re-export bindings as written, chains not yet followed."""
    maps = {
        m.qualname: _package_reexports(m, parse_results[m.qualname], internal_qualnames)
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
    maps: dict[str, dict[str, tuple[str, str]]], spaces: Namespaces
) -> Iterator[tuple[str, str]]:
    """Every (package, name) re-exported, and every submodule name `__init__` may bind."""
    yield from ((package, name) for package, name_map in maps.items() for name in name_map)
    yield from _bound_submodules(maps, spaces)


def _bound_submodules(
    maps: dict[str, dict[str, tuple[str, str]]], spaces: Namespaces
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
    package: Module, result: ParseResult, internal_qualnames: set[str]
) -> dict[str, tuple[str, str]]:
    functions = _module_functions(result)
    redefined = dict(result.certain_bindings)
    return {
        local: (source, name)
        for ref, source in _import_sources(package, result, internal_qualnames)
        for name, local in _local_bindings(ref)
        # `def x(): from .impl import x` binds a local, and `x` stays the function
        # (#1934). Without one, as under a lazy `__getattr__`, it re-exports.
        if not (ref.deferred and local in functions) and not _is_replaced(ref, redefined.get(local))
    }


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


def _import_sources(
    package: Module, result: ParseResult, internal_qualnames: set[str]
) -> Iterator[tuple[ImportRef, str]]:
    """Each import that can re-export, with its source, the one that wins last."""
    # A name bound both ways is the runtime import's, whichever is written last:
    # the one under `if TYPE_CHECKING:` never runs (#1829), and the one inside a
    # function has not run yet.
    for ref in sorted(result.imports, key=lambda ref: (not ref.type_checking, not ref.deferred)):
        source = _reexport_source(ref, package, internal_qualnames)
        if source is not None:
            yield ref, source


class _Chains(NamedTuple):
    """Follows one re-exported name to the module that has it."""

    maps: dict[str, dict[str, tuple[str, str]]]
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
    maps: dict[str, dict[str, tuple[str, str]]], *, max_depth: int = 8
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
    return base if base in internal_qualnames else None

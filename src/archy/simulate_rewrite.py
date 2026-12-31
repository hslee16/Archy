"""Rewrite the imports of parsed modules for one module move (#1550).

Works on `ParseResult`s, never on files: each import that names the moved module
(or something under it) is renamed, and assembly then resolves the result by the
same rules as any scan. A statement that cannot be carried over as written
(relative, in a package `__init__`, or a string) is still renamed, and listed as
an `UnrewritableSite` so the reader knows what is left to do by hand.

archy:owns        AppliedMove, Rename, Rewritten, Scope, UnrewritableSite, build_scope,
                  rewrite_module
archy:mirrored-by AppliedMove -> archy.simulate, archy.simulate_models,
                  archy.simulate_move, Rename -> archy.simulate, archy.simulate_move,
                  archy.simulate_uses, Scope -> archy.simulate_move,
                  archy.simulate_uses, Scope also in archy.install.base,
                  UnrewritableSite -> archy.simulate_move, archy.simulate_uses
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from archy.graph_models import Module
from archy.graph_reexports import _build_reexports
from archy.graph_resolve import (
    Reexports,
    _read_as_sibling,
    _resolve_imported_name,
    _resolve_relative_base,
    _seen_by,
    _src_layout_base,
)
from archy.parse_models import CallRef, ImportRef, ParseResult

RELATIVE = "relative import"
INIT_IMPORT = "import in a package __init__ (re-export)"
STRING_IMPORT = "string import"


class UnrewritableSite(BaseModel):
    """A place the move cannot rewrite faithfully; `line` is 0 when there is no one line."""

    model_config = ConfigDict(frozen=True)

    module: str
    line: int
    reason: str


class Rename(BaseModel):
    """One move: `source` and everything under it become `target`."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str

    def covers(self, name: str) -> bool:
        return name == self.source or name.startswith(f"{self.source}.")

    def apply(self, name: str) -> str:
        return self.target + name[len(self.source) :] if self.covers(name) else name


class Scope(BaseModel):
    """What resolving an import needs: the names and re-exports before the move."""

    model_config = ConfigDict(frozen=True)

    rename: Rename
    names: set[str]
    new_names: set[str]
    reexports: Reexports


class _Item(BaseModel):
    """One thing a statement imports, after the move: `name` is None for `import base`."""

    model_config = ConfigDict(frozen=True)

    base: str
    name: str | None = None
    alias: str | None = None


class _Result(BaseModel):
    """The statements that replace one, and why that was not a clean rewrite."""

    model_config = ConfigDict(frozen=True)

    refs: tuple[ImportRef, ...]
    reason: str | None = None
    # The dotted prefix calls in this module must follow, for `import a.b` statements.
    calls: tuple[tuple[str, str], ...] = ()


class Rewritten(BaseModel):
    """A module's parse after the move and the sites that needed hand work."""

    model_config = ConfigDict(frozen=True)

    result: ParseResult
    sites: tuple[UnrewritableSite, ...]


def build_scope(
    modules: list[Module], parses: dict[str, ParseResult], rename: Rename, new_names: set[str]
) -> Scope:
    names = {m.qualname for m in modules}
    return Scope(
        rename=rename,
        names=names,
        new_names=new_names,
        reexports=_build_reexports(modules, parses, names),
    )


def rewrite_module(scope: Scope, module: Module, result: ParseResult) -> Rewritten:
    """`result` with every import of the moved module renamed."""
    sites: list[UnrewritableSite] = []
    imports: list[ImportRef] = []
    calls: list[tuple[str, str]] = []
    for ref in result.imports:
        done = _rewrite_ref(scope, module, ref)
        imports.extend(done.refs)
        calls.extend(done.calls)
        if done.reason:
            sites.append(
                UnrewritableSite(module=module.qualname, line=ref.line, reason=done.reason)
            )
    dynamic, strings = _rewrite_strings(scope, module, result.dynamic_imports)
    update = {
        "imports": tuple(imports),
        "dynamic_imports": dynamic,
        "calls": tuple(_rewrite_call(call, calls) for call in result.calls),
    }
    return Rewritten(result=result.model_copy(update=update), sites=(*sites, *strings))


def _rewrite_strings(
    scope: Scope, module: Module, refs: tuple[ImportRef, ...]
) -> tuple[tuple[ImportRef, ...], tuple[UnrewritableSite, ...]]:
    out: list[ImportRef] = []
    sites: list[UnrewritableSite] = []
    for ref in refs:
        base = _src_layout_base(ref.module, scope.names)
        if not scope.rename.covers(base):
            out.append(ref)
            continue
        out.append(ref.model_copy(update={"module": scope.rename.apply(base)}))
        sites.append(UnrewritableSite(module=module.qualname, line=ref.line, reason=STRING_IMPORT))
    return tuple(out), tuple(sites)


def _base_of(scope: Scope, module: Module, ref: ImportRef) -> tuple[str | None, bool]:
    """The module `ref` reads, and whether its spelling depends on where `module` sits."""
    if ref.is_relative:
        return _resolve_relative_base(ref.module, module), True
    sibling = _read_as_sibling(ref, module.qualname, scope.names).module
    return _src_layout_base(sibling, scope.names), sibling != ref.module


def _items(scope: Scope, module: Module, ref: ImportRef, base: str) -> list[_Item]:
    if not ref.imported_names:
        alias = ref.imported_aliases[0] if ref.imported_aliases else None
        return [_Item(base=scope.rename.apply(base), alias=alias)]
    aliases = [*ref.imported_aliases, *[None] * len(ref.imported_names)]
    return [
        _from_item(scope, module, _Item(base=base, name=name, alias=alias))
        for name, alias in zip(ref.imported_names, aliases, strict=False)
    ]


def _from_item(scope: Scope, module: Module, item: _Item) -> _Item:
    """Where `from base import name` points after the move."""
    base, name = item.base, item.name
    assert name is not None
    full = f"{base}.{name}"
    if full != scope.rename.source or not _is_submodule(scope, module, item):
        return item.model_copy(update={"base": scope.rename.apply(base)})
    parent, _, leaf = scope.rename.target.rpartition(".")
    local = item.alias or name
    alias = local if local != leaf else None
    # A top-level module has no package to import it from: `import leaf`.
    return _Item(base=parent or leaf, name=leaf if parent else None, alias=alias)


def _is_submodule(scope: Scope, module: Module, item: _Item) -> bool:
    """Whether the name is the submodule itself, not a re-export of the same name."""
    base, name = item.base, item.name
    assert name is not None
    seen = _seen_by(module.qualname, base, scope.names, scope.reexports.targets)
    return _resolve_imported_name(base, name, scope.names, seen) == f"{base}.{name}"


def _unchanged(ref: ImportRef, base: str, items: list[_Item]) -> bool:
    if not ref.imported_names:
        return items[0].base == base
    return [(i.base, i.name) for i in items] == [(base, n) for n in ref.imported_names]


def _still_means(scope: Scope, module: Module, ref: ImportRef, items: list[_Item]) -> bool:
    """Whether the statement as written, read from the module's new name, gives `items`."""
    moved = module.model_copy(update={"qualname": scope.rename.apply(module.qualname)})
    if ref.is_relative:
        base = _resolve_relative_base(ref.module, moved)
    else:
        base = _read_as_sibling(ref, moved.qualname, scope.new_names).module
    wanted = [i.base for i in items]
    names = [i.name for i in items if i.name is not None]
    return wanted == [base] * len(items) and names == list(ref.imported_names)


def _rewrite_ref(scope: Scope, module: Module, ref: ImportRef) -> _Result:
    base, spelled = _base_of(scope, module, ref)
    if base is None:
        return _Result(refs=(ref,))
    items = _items(scope, module, ref, base)
    if spelled and scope.rename.covers(module.qualname):
        # Its spelling is read from where the module sits, which is changing.
        keep = _still_means(scope, module, ref, items)
    else:
        keep = _unchanged(ref, base, items)
    if keep:
        return _Result(refs=(ref,))
    return _Result(
        refs=_render(ref, items),
        reason=_reason(module, spelled),
        calls=_call_prefix(ref, items),
    )


def _reason(module: Module, spelled: bool) -> str | None:
    if spelled:
        return RELATIVE
    return INIT_IMPORT if module.is_package else None


def _render(ref: ImportRef, items: list[_Item]) -> tuple[ImportRef, ...]:
    """Absolute statements for `items`, one per base, keeping the line and the flags."""
    by_base: dict[tuple[str, bool], list[_Item]] = {}
    for item in items:
        by_base.setdefault((item.base, item.name is None), []).append(item)
    return tuple(
        ref.model_copy(
            update={
                "module": base,
                "is_relative": False,
                "imported_names": tuple(i.name for i in group if i.name is not None),
                "imported_aliases": tuple(i.alias for i in group),
            }
        )
        for (base, _), group in by_base.items()
    )


def _call_prefix(ref: ImportRef, items: list[_Item]) -> tuple[tuple[str, str], ...]:
    """`import a.b` binds `a`, so `a.b.f()` must follow the import."""
    if ref.imported_names or any(ref.imported_aliases):
        return ()
    return ((ref.module, items[0].base),)


def _rewrite_call(call: CallRef, prefixes: list[tuple[str, str]]) -> CallRef:
    parts = [call.head, *call.chain]
    for old, new in prefixes:
        head = old.split(".")
        if parts[: len(head)] == head:
            full = [*new.split("."), *parts[len(head) :]]
            return call.model_copy(update={"head": full[0], "chain": tuple(full[1:])})
    return call


class AppliedMove(BaseModel):
    """One move as simulated: what it renamed and what is left to rewrite by hand."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    modules: tuple[str, ...]
    new_packages: tuple[str, ...] = ()
    unresolved: tuple[UnrewritableSite, ...] = ()

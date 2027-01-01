"""What a package's namespace holds under one name after its `__init__` has run.

Only a name that is also a submodule's needs this. CPython binds a submodule on
its parent the first time anything imports it, and any later statement in the
`__init__` may rebind the name, so whichever happened last wins (#1745). This
replays the `__init__` in line order: each statement first loads what it
imports, transitively, then binds.

Approximations, all static: function bodies, `TYPE_CHECKING` blocks and `except`
handlers are not run, every other branch is, and `__all__` is not consulted.

archy:owns        Bound, Namespaces
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import NamedTuple

from archy.graph_models import Module
from archy.parse_models import STAR_BINDING, ImportRef, ParseResult


class Bound(NamedTuple):
    """The name is what `module` has as `name`; `name` None means `module` itself."""

    module: str
    name: str | None


class Namespaces(NamedTuple):
    """The project, and how to read an import statement in it.

    `base_of` is the module a statement imports from (or the one `import x`
    names). `source_of` is that module only when a package's own `from` import
    of it counts as a re-export.
    """

    modules: Mapping[str, Module]
    parses: Mapping[str, ParseResult]
    base_of: Callable[[ImportRef, Module], str | None]
    source_of: Callable[[ImportRef, Module], str | None]

    def binding(self, package: str, name: str, *, before: int | None = None) -> Bound | None:
        """What `package.name` is when `name` is also a submodule of `package`.

        None means the submodule itself: nothing rebinds the name after it loads,
        or nothing binds it at all, so `from package import name` imports it.

        `before` stops at that line of the `__init__`, for a copy taken there
        (`from . import mapper as mapperlib`) before the name is rebound (#1933).
        """
        result = self.parses.get(package)
        if result is None:
            return None
        replay = _Replay(self, package, name)
        for _, ref, local in _events_before(result, name, before):
            if ref is None:
                replay.bound = Bound(package, name)
            else:
                replay.run(ref, star=local is not None)
        if before is None:
            replay.run_ancestors()
        bound = replay.bound
        return None if bound == Bound(f"{package}.{name}", None) else bound


def _events_before(
    result: ParseResult, name: str, line: int | None
) -> list[tuple[tuple[int, int], ImportRef | None, str | None]]:
    """`_events` in the order they run, up to `line` when one is given."""
    events = sorted(_events(result, name), key=lambda event: event[0])
    return [event for event in events if line is None or event[0][0] <= line]


def _events(
    result: ParseResult, name: str
) -> list[tuple[tuple[int, int], ImportRef | None, str | None]]:
    """(order, the import statement or None for a definition, "*" for a star import)."""
    stars = {line for bound, line in result.bindings if bound == STAR_BINDING}
    events: list[tuple[tuple[int, int], ImportRef | None, str | None]] = [
        ((ref.line, 0), ref, STAR_BINDING if ref.line in stars else None)
        for ref in result.imports
        if _runs_on_import(ref)
    ]
    events += [((line, 1), None, None) for bound, line in result.bindings if bound == name]
    return events


def _star_gives(result: ParseResult) -> set[str]:
    """What `import *` takes: `__all__` if written, else every public name."""
    if result.star_names is not None:
        return set(result.star_names)
    names = {bound for bound, _ in result.bindings}
    for ref in filter(_runs_on_import, result.imports):
        names.update(
            alias or source
            for source, alias in zip(ref.imported_names, ref.imported_aliases, strict=False)
        )
    return {name for name in names if not name.startswith("_")}


def _runs_on_import(ref: ImportRef) -> bool:
    return not (ref.type_checking or ref.deferred)


class _Replay:
    """One package's `__init__`, run for one name."""

    def __init__(self, spaces: Namespaces, package: str, name: str) -> None:
        self.spaces = spaces
        self.package = package
        self.name = name
        self.child = f"{package}.{name}"
        self.bound: Bound | None = None
        self.loaded = False
        parts = package.split(".")
        self.executed = {".".join(parts[: end + 1]) for end in range(len(parts))}

    def run(self, ref: ImportRef, *, star: bool) -> None:
        module = self.spaces.modules[self.package]
        base = self.spaces.base_of(ref, module)
        if base is None:
            return
        self._load(self._targets(ref, base))
        if star:
            self._bind_star(ref, base)
        elif ref.imported_names:
            self._bind_from(ref, base)
        elif self.name in ref.imported_aliases:
            self._bind_alias(base)

    def _bind_alias(self, base: str) -> None:
        """`import a.b as name`."""
        inside = base in self.spaces.modules
        self.bound = Bound(base, None) if inside else Bound(self.package, self.name)

    def run_ancestors(self) -> None:
        """A parent `__init__` can load the submodule after the package has run.

        That rebinds the name too, and it has happened by the time anything
        outside reads it.
        """
        if self.loaded or self.bound is None:
            return
        self.executed = {self.package}
        parent = self.package.rpartition(".")[0]
        if parent:
            self._load([parent])

    def _bind_from(self, ref: ImportRef, base: str) -> None:
        aliases = ref.imported_aliases
        for index, source_name in enumerate(ref.imported_names):
            alias = aliases[index] if index < len(aliases) else None
            local = alias or source_name
            # `from . import name` takes what is already there: it loads, never rebinds.
            if local == self.name and (base, source_name) != (self.package, self.name):
                self.bound = self._from(ref, base, source_name)

    def _from(self, ref: ImportRef, base: str, source_name: str) -> Bound:
        source = self.spaces.source_of(ref, self.spaces.modules[self.package])
        if source is not None:
            return Bound(source, source_name)
        # Not a re-export (outside the package, or no module there).
        submodule = f"{base}.{source_name}"
        inside = submodule.startswith(f"{self.package}.") and submodule in self.spaces.modules
        return Bound(submodule, None) if inside else Bound(self.package, self.name)

    def _bind_star(self, ref: ImportRef, base: str) -> None:
        """`from x import *` binds the name only if `x` visibly gives it out."""
        result = self.spaces.parses.get(base) if base in self.spaces.modules else None
        if result is not None and self.name in _star_gives(result):
            named = ref.model_copy(update={"imported_names": (self.name,)})
            self.bound = self._from(named, base, self.name)

    def _targets(self, ref: ImportRef, base: str) -> list[str]:
        """The modules this statement of the `__init__` imports."""
        return [base, *(f"{base}.{n}" for n in ref.imported_names if self._imports(base, n))]

    def _imports(self, base: str, name: str) -> bool:
        """Whether `from base import name` loads `base.name`: a bound name is just read."""
        read = (base, name) == (self.package, self.name) and self.bound is not None
        return not read and f"{base}.{name}" in self.spaces.modules

    def _load(self, targets: list[str]) -> None:
        """Bind the submodule if running `targets` is what first imports it."""
        pending = list(targets)
        while pending and not self.loaded:
            target = pending.pop()
            if target == self.child or target.startswith(f"{self.child}."):
                self.loaded = True
                self.bound = Bound(self.child, None)
            else:
                pending += self._first_run(target)

    def _first_run(self, target: str) -> list[str]:
        """What `target` and its parents import, for those not already run."""
        parts = target.split(".")
        prefixes = (".".join(parts[: end + 1]) for end in range(len(parts)))
        return [found for name in prefixes for found in self._run_once(name)]

    def _run_once(self, name: str) -> list[str]:
        """What running the module `name` imports; nothing if it already ran."""
        if name in self.executed:
            return []
        self.executed.add(name)
        module = self.spaces.modules.get(name)
        result = self.spaces.parses.get(name)
        if module is None or result is None:
            return []
        found: list[str] = []
        for ref in filter(_runs_on_import, result.imports):
            base = self.spaces.base_of(ref, module)
            if base is not None:
                found += self._targets(ref, base)
        return found

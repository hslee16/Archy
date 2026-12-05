"""Which class a name refers to, from where it is written (#758).

Two unrelated `Error` classes are two classes. A bare name says which one only
together with the module it appears in, so a class is `(module, name)` here and
every reference is resolved through that module's own namespace
(`conventions_namespace`).

A name nothing explains resolves to nothing: guessing is what merged them. The
known misses, each a link left out: a submodule that is a package attribute only
through a star import (`nx.reportviews.X`), and imports that spell a namespace
package archy names its modules without.

A base is read as its name stood at the `class` statement: a later rebinding
does not move it, and a star import after an explicit import of the name wins,
as it does at runtime (#1027). A nested `class Error(Error)` takes the base
from its enclosing scope, not from itself.

What cannot be proven links nowhere: a base shadowed inside a class or function
body (unless only a `class` statement shadows a name the module does not hold),
and a name that a star source with a partly read `__all__` may or may not pass
on while something else provides a different one. A star never passes on a name its
source's `__all__` omits, or an underscore name without one.

archy:owns        ClassIndex
archy:mirrored-by ClassIndex -> archy.conventions, archy.conventions_docs,
                  archy.conventions_families
"""

from __future__ import annotations

import ast
import builtins
from collections.abc import Callable, Iterable
from typing import NamedTuple, Protocol

from archy.conventions_exports import Exports
from archy.conventions_namespace import Namespace, _dotted, module_namespace
from archy.conventions_shadows import Shadows, local_shadows
from archy.graph import resolve_relative_import

ClassKey = tuple[str, str]
# The deepest re-export chain followed: longer than any real one, and short of
# the recursion limit.
_MAX_DEPTH = 50
_BUILTINS = frozenset(dir(builtins))
# Stands for "could be either": it travels up a re-export chain like a key, so no
# fallback is tried past it, and the public methods turn it into None.
_UNSURE: ClassKey = ("", "")


def _known(key: ClassKey | None) -> ClassKey | None:
    return None if key == _UNSURE else key


class _Facts(Protocol):
    """What is read of a collected module, stated here so that resolving names
    does not depend on the collector."""

    qualname: str
    is_package: bool
    body: list[ast.stmt]
    all_classes: list[ast.ClassDef]
    declared: Exports | None


def _relative(module: str | None, level: int, package: str) -> str:
    return resolve_relative_import(module, level, package) or ""


class _Lookup(NamedTuple):
    """One name being looked for through star imports."""

    name: str
    seen: set[str]
    depth: int = 0
    # What the name means if no star passes it on, where something else binds it.
    otherwise: Callable[[], ClassKey | None] | None = None


class ClassIndex:
    """Every class the project defines, and what each module's names point to."""

    def __init__(self, facts: Iterable[_Facts]) -> None:
        self.nodes: dict[ClassKey, ast.ClassDef] = {}
        self._spaces: dict[str, Namespace] = {}
        self._shadows: dict[str, Shadows] = {}
        self._declared: dict[str, Exports | None] = {}
        for f in facts:
            self._declared[f.qualname] = f.declared
            space = module_namespace(
                f.body, f.qualname, is_package=f.is_package, relative=_relative
            )
            self._spaces[f.qualname] = space
            # A class with a view is at module scope, where nothing local shadows.
            nested = (c for c in f.all_classes if (c.name, c.lineno) not in space.views)
            self._shadows[f.qualname] = local_shadows(f.body, nested)
            for cls in f.all_classes:
                self.nodes.setdefault((f.qualname, cls.name), cls)

    def resolve(
        self, module: str, dotted: str, space: Namespace | None = None, *, nested: bool = True
    ) -> ClassKey | None:
        """The project class `dotted` means inside `module`, or None.

        None for a class from outside the project and for a builtin. `space` is
        the namespace to read, the module's final one unless a `class` statement
        passes the one its bases saw.
        """
        return _known(self._resolve(module, dotted, space, nested=nested))

    def _resolve(
        self, module: str, dotted: str, space: Namespace | None = None, *, nested: bool = True
    ) -> ClassKey | None:
        head, _, rest = dotted.partition(".")
        space = space or self._spaces.get(module, Namespace())
        if head in space.names:
            return self._from_binding(module, space, head, rest)
        if rest:
            return None
        found = self._from_star_list(space.stars, _Lookup(head, set()))
        if found is None and nested:
            return self._nested(module, head)
        return found

    def _from_binding(self, module: str, space: Namespace, head: str, rest: str) -> ClassKey | None:
        """A name the module binds itself, unless a later star rebinds it."""
        targets = (space.names[head], *space.alternates.get(head, ()))

        def bound() -> ClassKey | None:
            # This module's class: what happens to the name afterwards does not
            # move it, so the final namespace is not asked.
            if targets[0] == f"{module}.{head}" and (module, head) in self.nodes:
                owned = (module, rest or head)
                return owned if owned in self.nodes else None
            return self._first(targets, rest)

        if not rest:
            after = space.stars[space.bound_at.get(head, 0) :]
            # A binding the project cannot follow still competes with a star.
            lookup = _Lookup(head, set(), otherwise=lambda: bound() or _UNSURE)
            later = self._from_star_list(after, lookup)
            if later is not None:
                return later
        return bound()

    def _first(self, targets: Iterable[str | None], rest: str) -> ClassKey | None:
        found = (
            self._follow(f"{target}.{rest}" if rest else target, set())
            for target in targets
            if target is not None
        )
        return next((key for key in found if key is not None), None)

    def base_of(self, module: str, cls: ast.ClassDef, base: ast.expr) -> ClassKey | None:
        """The project class a `class` statement's base names."""
        dotted = _dotted(base)
        return _known(self._base_of(module, cls, dotted)) if dotted else None

    def _base_of(self, module: str, cls: ast.ClassDef, dotted: str) -> ClassKey | None:
        space = self._spaces.get(module, Namespace())
        head = dotted.partition(".")[0]
        shadow = self._shadows.get(module, {}).get((cls.name, cls.lineno), {})
        if head in shadow:
            return self._shadowed(module, dotted, only_classes=shadow[head])
        view = space.views.get((cls.name, cls.lineno))
        if view is not None:
            # `class Error(Error)` derives from what the name meant before it.
            return self._resolve(module, dotted, view, nested=dotted != cls.name)
        if dotted != cls.name:
            return self._resolve(module, dotted)
        if cls.name not in space.replaced and (module, cls.name) in self.nodes:
            # A nested `class Error(Error)` names what the enclosing scope calls
            # `Error`, never itself.
            found = self._resolve(module, dotted, nested=False)
            return None if found == (module, cls.name) else found
        if dotted in space.replaced:
            target = space.replaced[dotted]
            return None if target is None else self._follow(target, set())
        return self._from_stars(module, dotted, set())

    def _shadowed(self, module: str, dotted: str, *, only_classes: bool) -> ClassKey | None:
        """A base bound by an enclosing class or function. A local `class Base` is
        this module's, unless the key it would take also stands for something the
        module itself holds."""
        head = dotted.partition(".")[0]
        if dotted != head or not only_classes:
            return None
        if head in self._spaces.get(module, Namespace()).names:
            return None
        return None if self._from_stars(module, head, set()) else self._nested(module, head)

    def _follow(self, full: str, seen: set[str], depth: int = 0) -> ClassKey | None:
        """`pkg.mod.Name`, through any re-exports on the way to the definition.

        `seen` stops cycles and revisits across a star fan-out; `depth` bounds
        one chain, since a wide package visits far more modules than it nests.
        """
        if full in seen or depth >= _MAX_DEPTH:
            return None
        seen.add(full)
        module, _, name = full.rpartition(".")
        if module not in self._spaces:
            return self._member_of_class(module, name, seen, depth)
        space = self._spaces[module]
        if name not in space.names:
            return self._from_stars(module, name, seen, depth)
        after = space.stars[space.bound_at.get(name, 0) :]
        before = set(seen) if after else seen

        def held() -> ClassKey:
            return self._target(full, set(before), depth) or _UNSURE

        later = self._from_star_list(after, _Lookup(name, seen, depth, held))
        return self._target(full, seen, depth) if later is None else later

    def _target(self, full: str, seen: set[str], depth: int) -> ClassKey | None:
        """What the module's own binding of the name leads to."""
        module, _, name = full.rpartition(".")
        target = self._spaces[module].names[name]
        if target is None:
            # Bound, but to nothing followed: no other source may answer instead.
            return _UNSURE
        if target == full:
            return (module, name) if (module, name) in self.nodes else None
        return self._follow(target, seen, depth + 1)

    def _member_of_class(
        self, owner: str, name: str, seen: set[str], depth: int
    ) -> ClassKey | None:
        """`mod.Outer.Inner`: a class nested in a class."""
        found = self._follow(owner, seen, depth + 1) if "." in owner else None
        if found is None or (found[0], name) not in self.nodes:
            return None
        return found[0], name

    def _from_stars(
        self, module: str, name: str, seen: set[str], depth: int = 0
    ) -> ClassKey | None:
        """`name` as a module taken `*` from provides it; the last star wins."""
        stars = self._spaces.get(module, Namespace()).stars
        return self._from_star_list(stars, _Lookup(name, seen, depth))

    def _from_star_list(self, stars: list[str], lookup: _Lookup) -> ClassKey | None:
        """The class the last of `stars` to pass the name on provides."""
        for at in range(len(stars) - 1, -1, -1):
            passed = self._passes_on(stars[at], lookup.name)
            if passed is False:
                continue
            full = f"{stars[at]}.{lookup.name}"
            key = self._follow(full, lookup.seen, lookup.depth + 1)
            if key is not None:
                return key if passed else self._undisputed(key, stars[:at], lookup)
        return None

    def _undisputed(self, key: ClassKey, earlier: list[str], lookup: _Lookup) -> ClassKey:
        """Unsure the star binds the name: link only if nothing else disagrees."""
        other = self._from_star_list(earlier, lookup)
        if other is None and lookup.otherwise is not None:
            other = lookup.otherwise()
        disputed = lookup.name in _BUILTINS or other not in (None, key)
        return _UNSURE if disputed else key

    def _passes_on(self, source: str, name: str) -> bool | None:
        """Whether `from source import *` binds `name`; None when that is not known."""
        declared = self._declared.get(source)
        if declared is None:
            return source not in self._spaces or not name.startswith("_")
        if not declared.complete:
            return None
        return name in declared.names

    def _nested(self, module: str, name: str) -> ClassKey | None:
        """A class defined in a function or class body of this module, which
        module scope does not name. Never in place of a builtin."""
        if name in _BUILTINS or (module, name) not in self.nodes:
            return None
        return module, name

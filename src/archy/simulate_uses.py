"""Uses of a moved module that no import statement shows (#1798).

`import pkg` then `pkg.b.X` reaches `pkg.b` through an attribute of its parent, and
`import pkg.b` then `pkg.Y` reads the parent through the import of the child. A move
of `pkg.b` rewrites imports, so neither use is rewritten and the graph has no edge
for either. They are found here, in the source text, and listed as places left to
do by hand, so that a move with such a use does not read as complete.

Reads names only: a local variable, parameter or class attribute that shadows an
imported name is taken for the import. That errs toward listing a place, which is
the safe direction. Not found: a name inside a string annotation, `getattr(pkg,
"b")`, and a use through another name the package was assigned to.

archy:owns        Binding, Unshown, Uses, bindings_of, unshown_uses
"""

from __future__ import annotations

import ast
import warnings
from collections.abc import Iterator

from pydantic import BaseModel, ConfigDict

from archy.graph_models import Module
from archy.parse_models import ImportRef, ParseResult
from archy.simulate_rewrite import Rename, Scope, UnrewritableSite, _base_of

PARENT_USE = "use through a parent package, with no import of the moved module"
LOST_BINDING = "use of a package that only the rewritten import made available"
UNREAD = "source could not be read for uses through a parent package"


class Binding(BaseModel):
    """A local name an import statement binds, and the module it stands for.

    `import a.b` binds `a`, and `imports` is then the module the statement names,
    `a.b`. It is empty for `import a.b as n` and `from a import b`, which bind the
    module they name.
    """

    model_config = ConfigDict(frozen=True)

    local: str
    module: str
    imports: str = ""

    def after(self, moves: tuple[Rename, ...]) -> Binding:
        """The same binding once `moves` have renamed what it stands for."""
        module, imports = self.module, self.imports
        for move in moves:
            module, imports = move.apply(module), move.apply(imports)
        return self.model_copy(update={"module": module, "imports": imports})


class Uses(BaseModel):
    """What one module's text is checked against: a move and the names its imports bind."""

    model_config = ConfigDict(frozen=True)

    rename: Rename
    bindings: tuple[Binding, ...]

    def worth_reading(self) -> bool:
        """Whether any binding could give a use no import shows; most modules have none."""
        return any(self._parent(b) or self._child(b) for b in self.bindings)

    def _parent(self, binding: Binding) -> bool:
        """Bound to a package the moved module sits under."""
        return self.rename.source.startswith(f"{binding.module}.")

    def _child(self, binding: Binding) -> bool:
        """A plain import of the moved module, binding a parent that stays behind."""
        return self.rename.covers(binding.imports)

    def left(self, chain: list[str]) -> tuple[str, str] | None:
        """Why the dotted name `chain` is left to do by hand and the module the
        hand edit will import, or None when nothing is left."""
        held = [b for b in self.bindings if b.local == chain[0]]
        # One name can be bound twice (`try: import a as m` / `except: import b as m`).
        reached = [".".join([b.module, *chain[1:]]) for b in held]
        moved = [used for used in reached if self.rename.covers(used)]
        if moved:
            return self._through_parent(held, moved[0])
        return self._lost(held)

    def _lost(self, held: list[Binding]) -> tuple[str, str] | None:
        """The parent's name, when every statement that bound it is rewritten away."""
        if not held or not all(self._child(b) for b in held):
            return None
        return (LOST_BINDING, held[0].module) if self._renamed_away(held[0]) else None

    def _through_parent(self, held: list[Binding], used: str) -> tuple[str, str] | None:
        """The moved module reached by attribute. An import of it under the same
        name is rewritten, and the use follows that import."""
        if any(self.rename.covers(b.imports or b.module) for b in held):
            return None
        return (PARENT_USE, self.rename.apply(used))

    def _renamed_away(self, binding: Binding) -> bool:
        """Whether the rewritten statement stops binding the parent's name."""
        after = self.rename.apply(binding.imports)
        return not after.startswith(f"{binding.module}.")


def _dotted(node: ast.expr) -> list[str]:
    """`a.b.c` as its parts; empty when it does not start at a plain name."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return [node.id, *reversed(parts)] if isinstance(node, ast.Name) else []


def _chains(tree: ast.AST) -> set[tuple[tuple[str, ...], int]]:
    """Every dotted name read in the module, whole (`a.b.c` and not also `a.b`),
    with its line."""
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.Attribute | ast.Name)]
    inside = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    whole = [n for n in nodes if id(n) not in inside]
    return {(tuple(_dotted(n)), n.lineno) for n in whole if _dotted(n)}


def bindings_of(scope: Scope, module: Module, result: ParseResult) -> tuple[Binding, ...]:
    """The names `module`'s import statements bind to modules of the project."""
    found: list[Binding] = []
    for ref in result.imports:
        base, _ = _base_of(scope, module, ref)
        if base is not None:
            found.extend(_bound(ref, base))
    return tuple(found)


def _bound(ref: ImportRef, base: str) -> Iterator[Binding]:
    if ref.imported_names:
        aliases = [*ref.imported_aliases, *[None] * len(ref.imported_names)]
        for name, alias in zip(ref.imported_names, aliases, strict=False):
            yield Binding(local=alias or name, module=f"{base}.{name}")
    elif any(ref.imported_aliases):
        yield Binding(local=str(ref.imported_aliases[0]), module=base)
    else:
        # `import a.b` binds `a`; under a `src` root `a` is the module `src.a`.
        written, parts = ref.module.split("."), base.split(".")
        root = ".".join(parts[: len(parts) - len(written) + 1])
        yield Binding(local=written[0], module=root, imports=base)


class Unshown(BaseModel):
    """The places left to do by hand in one module, and the imports those edits add."""

    model_config = ConfigDict(frozen=True)

    sites: tuple[UnrewritableSite, ...] = ()
    imports: tuple[ImportRef, ...] = ()


def unshown_uses(uses: Uses, module: str, text: str) -> Unshown:
    """The places in `text` that use the moved module, or lose a name, with no
    import statement to rewrite: one site a line and reason, and one import a
    line and module, so the simulated graph has the edge the hand edit makes."""
    try:
        with warnings.catch_warnings():
            # A SyntaxWarning about the project's code (an odd escape) is not archy's to print.
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return Unshown(sites=(UnrewritableSite(module=module, line=0, reason=UNREAD),))
    found = {(line, uses.left(list(chain))) for chain, line in _chains(tree)}
    left = sorted((line, *why) for line, why in found if why)
    return Unshown(
        sites=tuple(
            UnrewritableSite(module=module, line=line, reason=reason)
            for line, reason in sorted({(line, reason) for line, reason, _ in left})
        ),
        imports=tuple(
            ImportRef(module=needed, imported_names=(), is_relative=False, line=line)
            for line, needed in sorted({(line, needed) for line, _, needed in left})
        ),
    )

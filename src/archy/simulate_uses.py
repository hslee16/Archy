"""Uses of a moved module that no import statement shows (#1798).

`import pkg` then `pkg.b.X` reaches `pkg.b` through an attribute of its parent, and
`import pkg.b` then `pkg.Y` reads the parent through the import of the child. A move
of `pkg.b` rewrites imports, so neither use is rewritten and the graph has no edge
for either. They are found here, in the source text, and listed as places left to
do by hand, so that a move with such a use does not read as complete.

Reads names only: a local variable, parameter or class attribute that shadows an
imported name is taken for the import. That errs toward listing a place, which is
the safe direction. Not found: a name inside a string annotation, `getattr(pkg,
"b")`, and a use through another name the package was assigned to. Listed though
it may need no edit: `pkg.b` where the parent's `__init__` itself binds `b`.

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
from archy.source_files import parse_python

PARENT_USE = "use through a parent package, with no import of the moved module"
LOST_BINDING = "use of a package that only the rewritten import made available"
UNREAD = "source could not be read for uses through a parent package"


class Binding(BaseModel):
    """A local name an import statement binds, and the module it stands for, as
    the file's text has it (before any move).

    `import a.b` binds `a`, and `imports` is then the module the statement names,
    `a.b`. It is empty for `import a.b as n` and `from a import b`, which bind the
    module they name.
    """

    model_config = ConfigDict(frozen=True)

    local: str
    module: str
    imports: str = ""


Chain = tuple[str, ...]


def _head(name: str, depth: int) -> str:
    """The first `depth` parts of a dotted name."""
    return ".".join(name.split(".")[:depth])


class Uses(BaseModel):
    """What one module's text is checked against: the move, the moves before it,
    the names the file's imports bind, and the uses an earlier move already listed.

    The text spells every name as it was before the first move, so a dotted name
    is read through the binding as written and then carried through `done`: that
    is what it means when this move is made.
    """

    model_config = ConfigDict(frozen=True)

    rename: Rename
    bindings: tuple[Binding, ...]
    done: tuple[Rename, ...] = ()
    listed: dict[tuple[int, Chain], str] = {}

    def _now(self, name: str) -> str:
        for move in self.done:
            name = move.apply(name)
        return name

    def worth_reading(self) -> bool:
        """Whether any binding could give a use no import shows; most modules have none."""
        names = {self._now(n) for b in self.bindings for n in (b.module, b.imports) if n}
        return any(self._near(name) for name in names)

    def _near(self, name: str) -> bool:
        """`name` is a package above the moved module. A name bound to the moved
        module itself, or under it, is rewritten with its import."""
        return self.rename.source.startswith(f"{name}.")

    def _child(self, binding: Binding) -> bool:
        """A plain import of the moved module: the statement this move rewrites."""
        return bool(binding.imports) and self.rename.covers(self._now(binding.imports))

    def left(self, chain: Chain, line: int) -> tuple[str, str] | None:
        """Why the dotted name `chain` is left to do by hand and the module the
        hand edit will import, or None when nothing is left.

        A use an earlier move listed as reached through a parent is not left
        again: its hand edit imported the moved module, and that import is
        carried through the later moves. One listed as a lost name was given an
        import of the parent, and is read from then on as bound by that."""
        why = self.listed.get((line, chain))
        if why == PARENT_USE:
            return None
        held = self._held(chain, lost=why == LOST_BINDING)
        reached = [self._reached(b, chain) for b in held]
        moved = [used for used in reached if self.rename.covers(used)]
        if moved:
            return self._through_parent(held, moved[0])
        return self._lost(held)

    def _held(self, chain: Chain, *, lost: bool) -> list[Binding]:
        """The statements that bind the name `chain` starts with, as things stand.
        One name can be bound twice (`try: import a as m` / `except: import b as m`)."""
        held = [b for b in self.bindings if b.local == chain[0]]
        if lost and held:
            held = [Binding(local=chain[0], module=held[0].module, imports=held[0].module)]
        return [b for b in held if self._holds(b, chain)]

    def _reached(self, binding: Binding, chain: Chain) -> str:
        """What `chain` names through `binding`, after the moves already made."""
        return self._now(".".join([binding.module, *chain[1:]]))

    def _holds(self, binding: Binding, chain: Chain) -> bool:
        """Whether the statement still binds the name `chain` starts with. An
        `import pkg.b` an earlier move rewrote to `import zz` no longer binds
        `pkg`, though a use of `pkg.b` went with it and is still bound."""
        if not binding.imports:
            return True
        depth = len(binding.module.split("."))
        root = _head(self._now(binding.imports), depth)
        used = self._reached(binding, chain)
        return used == root or used.startswith(f"{root}.")

    def _lost(self, held: list[Binding]) -> tuple[str, str] | None:
        """The parent's name, when every statement that bound it is rewritten away."""
        if not held or not all(self._child(b) for b in held):
            return None
        before, after = self._roots(held[0])
        return (LOST_BINDING, before) if before != after else None

    def _through_parent(self, held: list[Binding], used: str) -> tuple[str, str] | None:
        """The moved module reached by attribute. An import of it under the same
        name is rewritten, and the use follows that import."""
        if any(self.rename.covers(self._now(b.imports or b.module)) for b in held):
            return None
        return (PARENT_USE, self.rename.apply(used))

    def _roots(self, binding: Binding) -> tuple[str, str]:
        """The package the statement binds a name to, before and after this move."""
        depth = len(binding.module.split("."))
        now = self._now(binding.imports)
        after = self.rename.apply(now)
        return _head(now, depth), _head(after, depth)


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
    """The places left to do by hand in one module, the imports those edits add,
    and the uses they are, so that a later move does not list them again."""

    model_config = ConfigDict(frozen=True)

    sites: tuple[UnrewritableSite, ...] = ()
    imports: tuple[ImportRef, ...] = ()
    listed: dict[tuple[int, Chain], str] = {}


def unshown_uses(uses: Uses, module: str, text: str) -> Unshown:
    """The places in `text` that use the moved module, or lose a name, with no
    import statement to rewrite: one site a line and reason, and one import a
    line and module, so the simulated graph has the edge the hand edit makes."""
    try:
        with warnings.catch_warnings():
            # A SyntaxWarning about the project's code (an odd escape) is not archy's to print.
            warnings.simplefilter("ignore")
            tree = parse_python(text)
    except (SyntaxError, ValueError, RecursionError):
        return Unshown(sites=(UnrewritableSite(module=module, line=0, reason=UNREAD),))
    found = {(line, chain): uses.left(chain, line) for chain, line in _chains(tree)}
    left = {use: why for use, why in found.items() if why}
    return Unshown(
        sites=tuple(
            UnrewritableSite(module=module, line=line, reason=reason)
            for line, reason in _by_line(left, 0)
        ),
        imports=tuple(
            ImportRef(module=needed, imported_names=(), is_relative=False, line=line)
            for line, needed in _by_line(left, 1)
        ),
        listed={use: why[0] for use, why in left.items()},
    )


def _by_line(left: dict[tuple[int, Chain], tuple[str, str]], part: int) -> list[tuple[int, str]]:
    """One entry a line and value: the reasons (part 0) or the modules to import (part 1)."""
    return sorted({(line, why[part]) for (line, _), why in left.items()})

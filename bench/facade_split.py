"""The graph edit of the facade study: split one module of an import graph (#1164).

Pre-registered in docs/research/FACADE_DEPTH_PREREG.md. Nothing here rewrites source:
a module's definitions are assigned to parts, and the built graph is edited to what a
scan of the split tree would give, with the re-export facade (arm A) or without it
(arm B). `facade_depth.py` runs it over the bench corpus.

archy:owns        Cut, Definition, SplitRefused, code_lines, definitions, halves,
                  import_bindings, split_module
archy:mirrored-by Definition also in bench.low_cohesion
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator

import networkx as nx  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict

CC_KEYS = ("function_count", "cc_sum", "cc_max", "cc_mean")
PLAIN_EDGE = {
    "is_relative": False,
    "lines": (),
    "kinds": ("import",),
    "type_checking_only": False,
    "deferred": False,
    "names": None,
}


class Definition(BaseModel):
    """One top-level name of a module: where it is bound and what it names."""

    model_config = ConfigDict(frozen=True)

    name: str
    spans: tuple[tuple[int, int], ...]
    refs: frozenset[str]

    def covers(self, line: int) -> bool:
        return any(start <= line <= end for start, end in self.spans)


class SplitRefused(ValueError):
    """The split cannot be made; the message says why."""


_DEFINING = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_BLOCKS = (ast.ExceptHandler, ast.match_case)


def _targets(node: ast.stmt) -> list[ast.expr]:
    """What an assignment statement assigns to; nothing for any other statement."""
    if isinstance(node, ast.Assign):
        return node.targets
    return [node.target] if isinstance(node, ast.AnnAssign) else []


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _bound_names(node: ast.stmt) -> list[str]:
    """The module-level names one top-level statement defines."""
    if isinstance(node, _DEFINING):
        return [node.name]
    names = [target.id for target in _targets(node) if isinstance(target, ast.Name)]
    return [name for name in names if not _is_dunder(name)]


def _span(node: ast.stmt) -> tuple[int, int]:
    """First to last line of a statement, its decorators included."""
    decorators = getattr(node, "decorator_list", [])
    first = min([node.lineno, *(d.lineno for d in decorators)])
    return first, node.end_lineno or node.lineno


def definitions(source: str) -> list[Definition]:
    """Top-level functions, classes and assignments to a plain name, in source order.

    An assignment to a dunder name such as `__all__` is not a definition. A name bound
    twice keeps its first position, both spans and the union of what they name.

    `bench/low_cohesion.py` has its own copy of this rule on purpose: it is the record
    of a finished study (#923) and is left as it ran.
    """
    spans: dict[str, list[tuple[int, int]]] = {}  # insertion order is source order
    refs: dict[str, set[str]] = {}
    for node in ast.parse(source).body:
        used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        for name in _bound_names(node):
            spans.setdefault(name, []).append(_span(node))
            refs.setdefault(name, set()).update(used)
    return [
        Definition(name=name, spans=tuple(spans[name]), refs=frozenset(refs[name] - {name}))
        for name in spans
    ]


def code_lines(source: str) -> int:
    """Lines that are neither blank nor only a comment."""
    stripped = (line.strip() for line in source.splitlines())
    return sum(bool(line) and not line.startswith("#") for line in stripped)


def _nested_statements(node: ast.stmt) -> list[ast.stmt]:
    """The statements directly inside a compound statement, its `except` and `case`
    blocks included."""
    blocks = [child for child in ast.iter_child_nodes(node) if isinstance(child, _BLOCKS)]
    children = [child for parent in (node, *blocks) for child in ast.iter_child_nodes(parent)]
    return [child for child in children if isinstance(child, ast.stmt)]


def _outside_definitions(body: Iterable[ast.stmt]) -> Iterator[ast.stmt]:
    """Every statement that is not inside a function or a class."""
    for node in body:
        yield node
        if not isinstance(node, _DEFINING):
            yield from _outside_definitions(_nested_statements(node))


def _bound_by(node: ast.Import | ast.ImportFrom) -> set[str]:
    """The local names one import statement binds."""
    if isinstance(node, ast.Import):
        return {a.asname or a.name.split(".")[0] for a in node.names}
    return {a.asname or a.name for a in node.names if a.name != "*"}


def import_bindings(source: str) -> dict[int, frozenset[str]]:
    """For each line a module-level import statement covers, the local names it binds.

    `import a.b` binds `a`; `import a.b as c` binds `c`; `from m import *` binds
    nothing that can be followed.
    """
    bound: dict[int, set[str]] = {}
    statements = _outside_definitions(ast.parse(source).body)
    for node in (n for n in statements if isinstance(n, (ast.Import, ast.ImportFrom))):
        for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
            bound.setdefault(line, set()).update(_bound_by(node))
    return {line: frozenset(names) for line, names in bound.items()}


def halves(defs: list[Definition], module: str) -> dict[str, str]:
    """The pre-registered cut: source order, two halves by count, the first the
    larger when the count is odd."""
    cut = (len(defs) + 1) // 2
    return {d.name: f"{module}_part{1 if i < cut else 2}" for i, d in enumerate(defs)}


class _Split:
    """One module's definitions, their parts, and who uses what."""

    def __init__(self, source: str, assignment: dict[str, str], home: str) -> None:
        self.defs = definitions(source)
        self.bindings = import_bindings(source)
        self.home = home
        self.part_of = {d.name: assignment.get(d.name, home) for d in self.defs}
        self.parts = list(dict.fromkeys([*self.part_of.values()]))
        self.passed_on: dict[str, set[str]] = {}

    def note_import(self, target: str, data: dict) -> None:
        """Remember which module each imported name came from, for importers that
        take that name from this module and not from where it is defined."""
        for line in data.get("lines", ()):
            for name in self.bindings.get(line, frozenset()):
                self.passed_on.setdefault(name, set()).add(target)

    def users_of_import(self, data: dict) -> set[str]:
        """The parts that use an import the module made, by where its lines fall and by
        which definitions name what it binds. Nobody: the home part."""
        lines = [*data.get("lines", ()), *data.get("call_lines", ())]
        bound = frozenset().union(*(self.bindings.get(line, frozenset()) for line in lines))
        users = {
            self.part_of[d.name]
            for d in self.defs
            if d.refs & bound or any(d.covers(line) for line in lines)
        }
        return users or {self.home}

    def sources_of(self, names: Iterable[str] | None) -> set[str]:
        """Where an importer must point once the module is gone: the part that owns
        each name it takes, or the module a name was only passed on from. Every part
        when the names are unknown; the home part for a name nothing accounts for."""
        if names is None:
            return set(self.parts)
        sources: set[str] = set()
        for name in names:
            if name in self.part_of:
                sources.add(self.part_of[name])
            else:
                sources |= self.passed_on.get(name, {self.home})
        return sources

    def links(self) -> set[tuple[str, str]]:
        """(part, part) where a definition in the first names one in the second."""
        return {
            (self.part_of[d.name], self.part_of[ref])
            for d in self.defs
            for ref in d.refs & self.part_of.keys()
            if self.part_of[d.name] != self.part_of[ref]
        }


class Cut(BaseModel):
    """One module, its source, and the part each of its definitions goes to. A
    definition the assignment leaves out stays in the module when there is a facade;
    without one it goes to the first part named."""

    model_config = ConfigDict(frozen=True)

    module: str
    source: str
    assignment: dict[str, str]


def _mutual(links: set[tuple[str, str]]) -> list[tuple[str, str]]:
    """The pairs of parts that name each other, each pair once."""
    return sorted(pair for pair in links if pair[::-1] in links and pair[0] < pair[1])


def _home(cut: Cut, facade: bool) -> str:
    """Where a definition or an import that nothing claims belongs: the module while
    it remains, else the first part named."""
    return cut.module if facade else next(iter(cut.assignment.values()), cut.module)


def _require_something_moves(cut: Cut, split: _Split, facade: bool) -> list[str]:
    """The parts that are new modules, or SplitRefused when the cut cannot be made."""
    moved = [part for part in split.parts if part != cut.module]
    if not moved:
        raise SplitRefused(f"{cut.module}: nothing to move")
    if len(moved) < len(split.parts) and not facade:
        raise SplitRefused(f"{cut.module}: a definition stays behind without a facade")
    return moved


def _require_no_cycle(cut: Cut, links: set[tuple[str, str]]) -> None:
    mutual = _mutual(links)
    if mutual:
        first, second = mutual[0]
        raise SplitRefused(f"{cut.module}: {first} and {second} name each other")


def _planned(cut: Cut, facade: bool) -> tuple[_Split, list[str], set[tuple[str, str]]]:
    """(the split, the parts that are new modules, the links between parts), or
    SplitRefused."""
    split = _Split(cut.source, cut.assignment, _home(cut, facade))
    moved = _require_something_moves(cut, split, facade)
    links = split.links()
    _require_no_cycle(cut, links)
    return split, moved, links


def _hand_imports_to_parts(out: nx.DiGraph, graph: nx.DiGraph, module: str, split: _Split) -> None:
    """Each import the module made goes to the parts that use it."""
    for _, target, data in graph.out_edges(module, data=True):
        if target == module:
            continue
        out.remove_edge(module, target)
        split.note_import(target, data)
        for part in split.users_of_import(data):
            out.add_edge(part, target, **data)


def _remove_module(out: nx.DiGraph, graph: nx.DiGraph, module: str, split: _Split) -> None:
    """Arm B: point each importer at what it takes, then drop the module."""
    for importer, _, data in graph.in_edges(module, data=True):
        for source_node in split.sources_of(data.get("names")) - {importer, module}:
            out.add_edge(importer, source_node, **data)
    out.remove_node(module)
    # The functions did not go away with the module: the first part carries them.
    carried = {key: graph.nodes[module].get(key, 0) for key in CC_KEYS}
    out.nodes[split.home].update(carried)


def split_module(graph: nx.DiGraph, cut: Cut, *, facade: bool) -> nx.DiGraph:
    """A copy of `graph` with the cut module's definitions moved to their parts.

    With `facade`, the module remains, imports every other part, and its importers
    are untouched (arm A). Without, the module is removed and each importer is
    pointed at the parts that own the names it takes (arm B); a definition may not
    stay behind then.

    Raises SplitRefused when two parts name each other, which would be a cycle the
    split itself made, or when nothing would move.
    """
    split, moved, links = _planned(cut, facade)
    module = cut.module
    out = graph.copy()
    blank = {**graph.nodes[module], **dict.fromkeys(CC_KEYS, 0), "path": None}
    out.add_nodes_from(moved, **blank)
    _hand_imports_to_parts(out, graph, module, split)
    out.add_edges_from(links, **PLAIN_EDGE)
    if facade:
        out.add_edges_from(((module, part) for part in moved), **PLAIN_EDGE)
    else:
        _remove_module(out, graph, module, split)
    return out

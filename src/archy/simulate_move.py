"""The graph a project would have after moving or renaming modules (#1550).

The project is parsed again, each move is applied to the parsed modules in the
order given (`archy.simulate_rewrite` renames the imports), and the result is
assembled by the same code as any scan. Nothing is written to disk.

archy:owns        AppliedMove, MoveRefused, move_graph
archy:mirrored-by MoveRefused -> archy.cli_history, bench.simulate_moves,
                  move_graph -> archy.simulate, bench.simulate_moves
"""

from __future__ import annotations

from pathlib import Path

import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.graph import Module, parse_project, resolve_modules, suggest_modules
from archy.graph_assemble import assemble_from_inputs, assembly_inputs
from archy.parse_models import ParseResult
from archy.scan_config import graph_kwargs
from archy.simulate_rewrite import (
    Rename,
    UnrewritableSite,
    build_scope,
    rewrite_module,
)

SCRIPT_TARGET = "console script target in pyproject.toml"
NOT_CARRIED = "an import edge the rewrite could not carry over (an attribute path, say)"
_SCRIPT_REASON = "console script"


class MoveRefused(ValueError):
    """A move that names nothing, or would not leave a loadable project."""


class AppliedMove(BaseModel):
    """One move as simulated: what it renamed and what is left to rewrite by hand."""

    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    modules: tuple[str, ...]
    new_packages: tuple[str, ...] = ()
    unresolved: tuple[UnrewritableSite, ...] = ()


class _Project(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    modules: list[Module]
    parses: dict[str, ParseResult]

    def names(self) -> set[str]:
        return {m.qualname for m in self.modules}


def move_graph(
    graph: nx.DiGraph, moves: list[tuple[str, str]], root: Path
) -> tuple[nx.DiGraph, tuple[AppliedMove, ...]]:
    """The full graph (externals included) after `moves`, and what each one did.

    `graph` is the unmoved project graph. Sources are module names or file paths;
    targets are module names. Raises `MoveRefused`.
    """
    modules, parses = parse_project(root, **graph_kwargs(root))
    modules = [m for m in modules if m.qualname in parses]
    inputs = assembly_inputs(
        root, modules, unreadable_dirs=tuple(graph.graph.get("unreadable_dirs", ()))
    )
    project = _Project(modules=modules, parses=parses)
    applied: list[AppliedMove] = []
    for source, target in moves:
        project, move = _apply(project, _rename(project, source, target, root))
        applied.append(move)
    moved = assemble_from_inputs(project.modules, project.parses, inputs)
    return moved, _check(graph, moved, tuple(applied))


def _lookup(project: _Project, source: str, root: Path) -> str:
    """The module `source` names, by name or path, or a refusal with near misses."""
    index = nx.DiGraph()
    index.graph["root"] = str(root)
    index.add_nodes_from((m.qualname, {"path": str(m.path)}) for m in project.modules)
    found, _ = resolve_modules(index, [source], project_root=root)
    if found:
        return found[0]
    near = suggest_modules(project.names(), source)
    hint = f"; did you mean {', '.join(near)}?" if near else ""
    raise MoveRefused(f"no module matches {source!r}{hint}")


def _rename(project: _Project, source: str, target: str, root: Path) -> Rename:
    rename = Rename(source=_lookup(project, source, root), target=target)
    _refuse_bad_target(rename)
    _refuse_collision(project, rename)
    return rename


def _refuse_bad_target(rename: Rename) -> None:
    if not all(part.isidentifier() for part in rename.target.split(".")):
        raise MoveRefused(f"{rename.target!r} is not a dotted module name")
    if rename.covers(rename.target):
        raise MoveRefused(f"cannot move {rename.source} to {rename.target}, itself or inside it")


def _taken(names: set[str], name: str) -> bool:
    """Whether `name` is a module or a directory holding one."""
    return name in names or any(n.startswith(f"{name}.") for n in names)


def _refuse_collision(project: _Project, rename: Rename) -> None:
    staying = {n for n in project.names() if not rename.covers(n)}
    if _taken(staying, rename.target):
        raise MoveRefused(f"{rename.target} already exists")
    packages = {m.qualname for m in project.modules if m.is_package}
    for parent in _ancestors(rename.target):
        if parent in staying - packages:
            raise MoveRefused(f"{parent} is a module, not a package")


def _ancestors(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[:end]) for end in range(1, len(parts))]


def _apply(project: _Project, rename: Rename) -> tuple[_Project, AppliedMove]:
    names = project.names()
    scope = build_scope(project.modules, project.parses, rename, {rename.apply(n) for n in names})
    paths = _new_paths(project, rename)
    modules: list[Module] = []
    parses: dict[str, ParseResult] = {}
    sites: list[UnrewritableSite] = []
    for module in project.modules:
        done = rewrite_module(scope, module, project.parses[module.qualname])
        renamed = rename.apply(module.qualname)
        modules.append(
            module.model_copy(
                update={"qualname": renamed, "path": paths.get(module.qualname, module.path)}
            )
        )
        parses[renamed] = done.result
        sites.extend(done.sites)
    packages = _new_packages(project, rename, paths)
    for package in packages:
        parses[package.qualname] = ParseResult(imports=(), has_errors=False)
    move = AppliedMove(
        source=rename.source,
        target=rename.target,
        modules=tuple(sorted(n for n in names if rename.covers(n))),
        new_packages=tuple(p.qualname for p in packages),
        unresolved=tuple(sites),
    )
    return _Project(modules=[*modules, *packages], parses=parses), move


def _source_module(project: _Project, rename: Rename) -> Module:
    return next(m for m in project.modules if m.qualname == rename.source)


def _top_dir(module: Module) -> Path:
    """The directory the first part of `module`'s name sits in."""
    depth = len(module.qualname.split(".")) - 1 + module.is_package
    return module.path.parents[depth]


def _new_paths(project: _Project, rename: Rename) -> dict[str, Path]:
    """Where each moved module's file would be."""
    source = _source_module(project, rename)
    home = _top_dir(source).joinpath(*rename.target.split("."))
    if not source.is_package:
        return {rename.source: home.with_suffix(source.path.suffix)}
    old = source.path.parent
    return {
        m.qualname: home / m.path.relative_to(old)
        for m in project.modules
        if rename.covers(m.qualname) and m.path.is_relative_to(old)
    }


def _new_packages(project: _Project, rename: Rename, paths: dict[str, Path]) -> list[Module]:
    """The `__init__` modules a mover would add for a destination that has none.

    Only where the source sat in a regular package; a namespace layout stays one.
    """
    packages = {m.qualname for m in project.modules if m.is_package}
    if rename.source.rpartition(".")[0] not in packages:
        return []
    names = project.names()
    missing = [a for a in _ancestors(rename.target) if not _taken(names, a)]
    top = _top_dir(_source_module(project, rename))
    return [
        Module(qualname=a, path=top.joinpath(*a.split("."), "__init__.py"), is_package=True)
        for a in missing
    ]


def _final_name(moves: tuple[AppliedMove, ...], name: str) -> str:
    for move in moves:
        name = Rename(source=move.source, target=move.target).apply(name)
    return name


def _check(
    before: nx.DiGraph, after: nx.DiGraph, moves: tuple[AppliedMove, ...]
) -> tuple[AppliedMove, ...]:
    """Add what only the assembled graph can show to the moves' unresolved sites."""
    return tuple(
        move.model_copy(
            update={
                "unresolved": (
                    *move.unresolved,
                    *_scripts(before, move),
                    *_lost(before, after, (move, moves)),
                )
            }
        )
        for move in moves
    )


def _scripts(before: nx.DiGraph, move: AppliedMove) -> list[UnrewritableSite]:
    entrypoints = before.graph.get("entrypoints", {})
    return [
        UnrewritableSite(module=name, line=0, reason=SCRIPT_TARGET)
        for name in move.modules
        if str(entrypoints.get(name, "")).startswith(_SCRIPT_REASON)
    ]


def _lost(
    before: nx.DiGraph, after: nx.DiGraph, context: tuple[AppliedMove, tuple[AppliedMove, ...]]
) -> list[UnrewritableSite]:
    """Edges of the moved modules that the moved graph does not have."""
    move, moves = context
    moved = set(move.modules)
    out: list[UnrewritableSite] = []
    for source, target in sorted(before.edges()):
        if source not in moved and target not in moved:
            continue
        if before.nodes[target].get("external"):
            continue
        if not after.has_edge(_final_name(moves, source), _final_name(moves, target)):
            lines = before[source][target].get("lines") or (0,)
            out.append(UnrewritableSite(module=source, line=lines[0], reason=NOT_CARRIED))
    return out

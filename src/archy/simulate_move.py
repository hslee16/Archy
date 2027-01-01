"""The graph a project would have after moving or renaming modules (#1550).

Moves apply in order to the parsed modules. `archy.simulate_rewrite` renames
the imports, and the same code as any scan assembles the result. Nothing is
written to disk.

archy:owns        MoveRefused, carry_layers, move_graph
archy:mirrored-by MoveRefused -> archy.cli_history, bench.simulate_moves,
                  move_graph -> archy.simulate, bench.simulate_moves
"""

from __future__ import annotations

import keyword
import os
from itertools import takewhile
from pathlib import Path

import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.entrypoints import declared_targets
from archy.graph import parse_project
from archy.graph_assemble import _with_own_tests, assemble_from_inputs, assembly_inputs
from archy.graph_discovery import _extension_module_stem, is_ignored_path
from archy.graph_hints import resolve_modules, suggest_modules
from archy.graph_models import DEFAULT_IGNORED_DIRS, SOFT_IGNORED_DIRS, Module
from archy.layer_spec import LayerSpec
from archy.layers_match import match_layer
from archy.layers_models import LayerConfig
from archy.parse_models import ImportRef, ParseResult
from archy.scan_caveats import scan_caveats
from archy.scan_config import graph_kwargs
from archy.simulate_rewrite import (
    AppliedMove,
    Rename,
    Scope,
    UnrewritableSite,
    build_scope,
    rewrite_module,
)
from archy.simulate_uses import UNREAD, Chain, Unshown, Uses, bindings_of, unshown_uses
from archy.source_files import read_source_text

SCRIPT_TARGET = "script or entry point target in pyproject.toml"
NOT_CARRIED = "an import edge the rewrite could not carry over (an attribute path, say)"
ALL_NAMES = "`__all__` names the moved module"
NO_INIT = "new directory given no __init__.py; adding one changes the graph"


class MoveRefused(ValueError):
    """A move that names nothing, or would not leave a loadable project."""


class _Project(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    modules: tuple[Module, ...]
    parses: dict[str, ParseResult]
    # Files and directories the moves so far have taken away, free to move onto.
    freed: frozenset[Path] = frozenset()
    # Each module as it was before any move, by the name the moves so far gave it,
    # with the first scan's parses and names: a file's text still spells those.
    origins: dict[str, Module] = {}
    first: Scope | None = None
    first_parses: dict[str, ParseResult] = {}
    done: tuple[Rename, ...] = ()
    # Imports the hand edits will write, kept apart from the statements that are
    # there: a later move renames them, and has nothing to say about their lines.
    added: dict[str, tuple[ImportRef, ...]] = {}
    # The uses an earlier move listed, by the module's first name.
    listed: dict[str, dict[tuple[int, Chain], str]] = {}

    def names(self) -> set[str]:
        return {m.qualname for m in self.modules}


class _Scan(BaseModel):
    """Where the project is and what a scan of it skips."""

    model_config = ConfigDict(frozen=True)

    root: Path
    ignored: frozenset[str]
    extra_roots: tuple[str, ...]


def move_graph(
    graph: nx.DiGraph,
    moves: list[tuple[str, str]],
    root: Path,
    *,
    parsed: tuple[tuple[Module, ...], dict[str, ParseResult]] | None = None,
) -> tuple[nx.DiGraph, tuple[AppliedMove, ...]]:
    """The full graph (externals included) after `moves`, and what each one did.

    `graph` is the unmoved project graph. Sources are module names or file paths;
    targets are module names. Supply the modules and parse results from the
    original scan to avoid reading the tree again. Raises `MoveRefused`.
    """
    kwargs = graph_kwargs(root)
    scan = _Scan(
        root=root,
        ignored=frozenset(kwargs.get("ignored_dirs", DEFAULT_IGNORED_DIRS)),
        extra_roots=tuple(kwargs.get("extra_roots", ())),
    )
    discovered, parses = parsed if parsed is not None else parse_project(root, **kwargs)
    modules = tuple(m for m in discovered if m.qualname in parses)
    # Read as the graph reads them, so a move rewrites the imports the graph has.
    parses = _with_own_tests(list(modules), parses, {m.qualname for m in modules})
    inputs = assembly_inputs(
        root, list(modules), unreadable_dirs=scan_caveats(graph).unreadable_dirs
    )
    project = _Project(
        modules=modules,
        parses=parses,
        origins={m.qualname: m for m in modules if m.skipped is None},
        first=build_scope(list(modules), parses, Rename(source="", target=""), set()),
        first_parses=parses,
    )
    applied: list[AppliedMove] = []
    for source, target in moves:
        project, move = _apply(project, _rename(project, (source, target), scan))
        applied.append(move)
    moved = assemble_from_inputs(list(project.modules), _with_added(project), inputs)
    scripts = declared_targets({m.qualname: m.path for m in modules}, inputs.pyprojects)
    return moved, _check(graph, moved, _Found(moves=tuple(applied), scripts=scripts))


def _lookup(project: _Project, source: str, root: Path) -> str:
    """The module `source` names, by name or path, or a refusal saying why not."""
    index = nx.DiGraph()
    index.graph["root"] = str(root)
    index.add_nodes_from((m.qualname, {"path": str(m.path)}) for m in project.modules)
    package_file = str(Path(source) / "__init__.py")
    for ref in (source, package_file):
        found, _ = resolve_modules(index, [ref], project_root=root)
        if found:
            return found[0]
    if _is_namespace(project, source, root):
        raise MoveRefused(
            f"{source!r} is a namespace package (a directory with no __init__.py); "
            "moving one is not supported, so move its modules one by one"
        )
    near = suggest_modules(project.names(), source)
    hint = f"; did you mean {', '.join(near)}?" if near else ""
    raise MoveRefused(f"no module matches {source!r}{hint}")


def _is_namespace(project: _Project, source: str, root: Path) -> bool:
    """Whether `source` names, or is the path of, a directory holding modules."""
    if any(n.startswith(f"{source}.") for n in project.names()):
        return True
    # Not `resolve()`: before 3.13 it raises RuntimeError on a link loop.
    folder = Path(os.path.realpath(root / source))
    return folder.is_dir() and any(m.path.resolve().is_relative_to(folder) for m in project.modules)


def _rename(project: _Project, move: tuple[str, str], scan: _Scan) -> Rename:
    source, target = move
    rename = Rename(source=_lookup(project, source, scan.root), target=target)
    _refuse_bad_target(rename)
    _refuse_collision(project, rename)
    _refuse_destination(project, rename, scan)
    return rename


def _is_module_part(part: str) -> bool:
    return part.isidentifier() and not keyword.iskeyword(part) and part != "__init__"


def _refuse_bad_target(rename: Rename) -> None:
    if not all(_is_module_part(part) for part in rename.target.split(".")):
        raise MoveRefused(f"{rename.target!r} is not a dotted module name")
    if rename.covers(rename.target):
        raise MoveRefused(f"cannot move {rename.source} to {rename.target}, itself or inside it")


def _taken(names: set[str], name: str) -> bool:
    """Whether `name` is a module or a directory holding one."""
    return name in names or any(n.startswith(f"{name}.") for n in names)


def _names_taken(project: _Project, rename: Rename) -> set[str]:
    """The names that stay. `conf.example.py` cannot be imported, so it takes none."""
    return {
        m.qualname
        for m in project.modules
        if not rename.covers(m.qualname) and "." not in (_module_name(m.path) or "")
    }


def _refuse_collision(project: _Project, rename: Rename) -> None:
    """Names are compared without case: on macOS and Windows `B.py` is `b.py`."""
    staying = _names_taken(project, rename)
    if _taken({n.casefold() for n in staying}, rename.target.casefold()):
        raise MoveRefused(f"{rename.target} already exists")
    modules = staying - _packages(project)
    for parent in _ancestors(rename.target):
        if parent in modules:
            raise MoveRefused(f"{parent} is a module, not a package")


def _packages(project: _Project) -> set[str]:
    return {m.qualname for m in project.modules if m.is_package}


def _files_of(project: _Project, rename: Rename) -> frozenset[Path]:
    """The files, and package directories, the moved modules leave."""
    moved = [m for m in project.modules if rename.covers(m.qualname)]
    files = {m.path.resolve() for m in moved}
    return frozenset(files | {m.path.parent.resolve() for m in moved if m.is_package})


def _in_package(project: _Project, source: Module) -> bool:
    """Whether a mover would give `source`'s new directories an `__init__.py`."""
    return source.is_package or source.qualname.rpartition(".")[0] in _packages(project)


def _excluded(file: Path, scan: _Scan, *, regular: bool) -> bool:
    """Whether a scan would skip `file`, once the move has made its directories."""
    if not regular:
        return is_ignored_path(file, scan.ignored, scan.root, extra_roots=scan.extra_roots)
    # A `build` or `dist` directory that is a package is scanned (#518).
    folders = Path(os.path.realpath(file)).relative_to(scan.root.resolve()).parts[:-1]
    return bool(set(folders) & (scan.ignored - SOFT_IGNORED_DIRS))


def _refuse_destination(project: _Project, rename: Rename, scan: _Scan) -> None:
    """Refuse a destination a scan would not read, or one the disk already holds."""
    source = _source_module(project, rename)
    top = _top_dir(source)
    home = top.joinpath(*rename.target.split("."))
    file = home / "__init__.py" if source.is_package else home.with_suffix(".py")
    # Not `resolve()`, as in `_is_namespace`: the destination can be a link loop.
    if not Path(os.path.realpath(file)).is_relative_to(scan.root.resolve()):
        raise MoveRefused(f"{rename.target} would land outside the scanned directory {scan.root}")
    if _excluded(file, scan, regular=_in_package(project, source)):
        raise MoveRefused(f"{rename.target} would land in a directory the scan excludes")
    freed = project.freed | _files_of(project, rename)
    depth = len(rename.target.split("."))
    in_way = _occupant([*reversed(home.parents[: depth - 1]), home], freed, source.is_package)
    if in_way is not None:
        raise MoveRefused(f"{rename.target} already exists on disk: {in_way}")


def _occupant(chain: list[Path], freed: frozenset[Path], package: bool) -> Path | None:
    """What on disk is in the way of creating `chain`, outermost directory first."""
    for path in chain:
        found = _in_the_way(path, freed, package, leaf=path == chain[-1])
        if found is not None:
            return found
    return None


def _in_the_way(path: Path, freed: frozenset[Path], package: bool, *, leaf: bool) -> Path | None:
    """What on disk stops `path` being created."""
    # A file or a looping link where a directory has to go: no mover can make it.
    if not leaf and _not_a_directory(path):
        return path
    for entry in _entries(path.parent, path.name):
        if Path(os.path.realpath(entry)) in freed:
            continue
        if _blocks_leaf(entry, package) if leaf else _blocks_parent(entry, path.name):
            return entry
    return None


def _not_a_directory(path: Path) -> bool:
    return os.path.lexists(path) and not path.is_dir()


def _entries(folder: Path, part: str) -> list[Path]:
    """The entries of `folder` that are a module or directory called `part`, in any case."""
    if not folder.is_dir():
        return []
    wanted = part.casefold()
    return [e for e in sorted(folder.iterdir()) if (_module_name(e) or "").casefold() == wanted]


def _module_name(entry: Path) -> str | None:
    """What `entry` is imported as; None for `conf.example.py` and other non-modules."""
    if entry.is_dir():
        return entry.name
    if entry.suffix in (".py", ".pyi"):
        return entry.stem
    return _extension_module_stem(entry.name)


def _blocks_parent(entry: Path, part: str) -> bool:
    """A directory spelled the same is fine; another spelling, or a module, is not."""
    if entry.is_dir():
        return entry.name != part and entry.name.casefold() == part.casefold()
    return True


def _blocks_leaf(entry: Path, package: bool) -> bool:
    """A package move takes a free name; a module may sit beside a data directory."""
    if not entry.is_dir():
        return True
    if package:
        return not _only_bytecode(entry)
    return any(entry.rglob("*.py"))


def _only_bytecode(folder: Path) -> bool:
    """Whether `folder` is what a deleted package leaves: `__pycache__` and no other file."""
    files = (f for f in folder.rglob("*") if not f.is_dir())
    return all("__pycache__" in f.relative_to(folder).parts for f in files)


def _ancestors(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[:end]) for end in range(1, len(parts))]


def _apply(project: _Project, rename: Rename) -> tuple[_Project, AppliedMove]:
    names = project.names()
    scope = build_scope(
        list(project.modules), project.parses, rename, {rename.apply(n) for n in names}
    )
    paths = _new_paths(project, rename)
    modules: list[Module] = []
    parses: dict[str, ParseResult] = {}
    added: dict[str, tuple[ImportRef, ...]] = {}
    sites: list[UnrewritableSite] = []
    listed = dict(project.listed)
    for module in project.modules:
        done = rewrite_module(scope, module, project.parses[module.qualname])
        renamed = rename.apply(module.qualname)
        modules.append(
            module.model_copy(
                update={
                    "qualname": renamed,
                    "path": paths.get(module.qualname, module.path),
                    "aliases": tuple(rename.apply(a) for a in module.aliases),
                }
            )
        )
        unshown = _unshown(project, rename, module)
        _keep(project, listed, module, unshown)
        parses[renamed] = done.result
        added[renamed] = (
            *_renamed(project.added.get(module.qualname, ()), rename),
            *unshown.imports,
        )
        sites.extend((*done.sites, *unshown.sites))
    sites.extend(_all_names(project, rename))
    sites.extend(_bare_dirs(project, rename))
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
    after = _Project(
        modules=(*modules, *packages),
        parses=parses,
        freed=project.freed | _files_of(project, rename),
        origins={rename.apply(name): first for name, first in project.origins.items()},
        first=project.first,
        first_parses=project.first_parses,
        done=(*project.done, rename),
        added=added,
        listed=listed,
    )
    return after, move


def _keep(
    project: _Project,
    listed: dict[str, dict[tuple[int, Chain], str]],
    module: Module,
    unshown: Unshown,
) -> None:
    """Remember the uses this move listed in `module`, under its first name."""
    if unshown.listed:
        first = project.origins[module.qualname].qualname
        listed[first] = {**listed.get(first, {}), **unshown.listed}


def _renamed(refs: tuple[ImportRef, ...], rename: Rename) -> tuple[ImportRef, ...]:
    return tuple(ref.model_copy(update={"module": rename.apply(ref.module)}) for ref in refs)


def _with_added(project: _Project) -> dict[str, ParseResult]:
    """The parses with the imports the hand edits will write, for the final graph."""
    return {
        name: parse.model_copy(update={"imports": (*parse.imports, *project.added.get(name, ()))})
        for name, parse in project.parses.items()
    }


def _unshown(project: _Project, rename: Rename, module: Module) -> Unshown:
    """Uses of the moved module in `module` that no import statement shows (#1798).

    The text is the file's as it is on disk, so the names it binds are read from
    the first scan and carried through the moves made so far.
    """
    first = project.origins.get(module.qualname)
    if first is None or project.first is None:
        return Unshown()
    bound = bindings_of(project.first, first, project.first_parses[first.qualname])
    seen = project.listed.get(first.qualname, {})
    uses = Uses(rename=rename, bindings=bound, done=project.done, listed=seen)
    if not uses.worth_reading():
        return Unshown()
    try:
        text = read_source_text(first.path, python_source=True)
    except (OSError, ValueError, SyntaxError):
        site = UnrewritableSite(module=module.qualname, line=0, reason=UNREAD)
        return Unshown(sites=(site,))
    return unshown_uses(uses, module.qualname, text)


def _all_names(project: _Project, rename: Rename) -> list[UnrewritableSite]:
    """`__all__` in the parent package lists the module by name, for `import *`."""
    parent, _, leaf = rename.source.rpartition(".")
    listed = project.parses[parent].star_names if parent in _packages(project) else None
    if leaf not in (listed or ()):
        return []
    return [UnrewritableSite(module=parent, line=0, reason=ALL_NAMES)]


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
    if not _in_regular_package(project, rename):
        return []
    top = _top_dir(_source_module(project, rename))
    return [
        Module(qualname=a, path=top.joinpath(*a.split("."), "__init__.py"), is_package=True)
        for a in _missing_dirs(project, rename)
    ]


def _in_regular_package(project: _Project, rename: Rename) -> bool:
    return rename.source.rpartition(".")[0] in _packages(project)


def _missing_dirs(project: _Project, rename: Rename) -> list[str]:
    """The destination's parent directories that hold no module yet."""
    names = project.names()
    return [a for a in _ancestors(rename.target) if not _taken(names, a)]


def _bare_dirs(project: _Project, rename: Rename) -> list[UnrewritableSite]:
    """New directories left without an `__init__`, which a mover may well add."""
    if _in_regular_package(project, rename):
        return []
    return [
        UnrewritableSite(module=name, line=0, reason=NO_INIT)
        for name in _missing_dirs(project, rename)
    ]


class _Found(BaseModel):
    """The moves made, and the modules `pyproject.toml` names by string."""

    model_config = ConfigDict(frozen=True)

    moves: tuple[AppliedMove, ...]
    scripts: frozenset[str]


def _final_name(moves: tuple[AppliedMove, ...], name: str) -> str:
    for move in moves:
        name = Rename(source=move.source, target=move.target).apply(name)
    return name


def carry_layers(
    config: LayerConfig, moves: tuple[AppliedMove, ...]
) -> tuple[LayerConfig, tuple[AppliedMove, ...]]:
    """`config` with each module a layer names by its old name kept in that layer.

    A pattern naming the module (`shop.util`) stops matching once it is renamed, so
    the module would leave its layer and every violation it was in would read as
    resolved (#1918). The pattern is listed as a site to edit. A pattern naming a
    place above the moved modules (`shop.core.**`) still decides by location.
    """
    layers = config.layers
    carried: list[AppliedMove] = []
    for move in moves:
        rename = Rename(source=move.source, target=move.target)
        # One site a layer: a moved package has one pattern to edit, not one a module.
        sites: dict[str, UnrewritableSite] = {}
        for old in move.modules:
            layers, name = _carry(layers, old, rename)
            if name is not None:
                reason = f"archy.yaml layer `{name}` names the module by its old name"
                sites.setdefault(name, UnrewritableSite(module=old, line=0, reason=reason))
        unresolved = (*move.unresolved, *sites.values())
        carried.append(move.model_copy(update={"unresolved": unresolved}))
    return config.model_copy(update={"layers": layers}), tuple(carried)


def _carry(
    layers: tuple[LayerSpec, ...], old: str, rename: Rename
) -> tuple[tuple[LayerSpec, ...], str | None]:
    """`layers` with `old`'s new name added where only its old name put it, and
    the layer it was added to."""
    new = rename.apply(old)
    name = match_layer(old, layers)
    if name is None or match_layer(new, layers) is not None:
        return layers, None
    layer = next(x for x in layers if x.name == name)
    if not any(_names_moved(layer, pattern, old, rename) for pattern in layer.patterns):
        return layers, None
    kept = layer.model_copy(update={"patterns": (*layer.patterns, new)})
    return tuple(kept if x.name == name else x for x in layers), name


def _names_moved(layer: LayerSpec, pattern: str, qualname: str, rename: Rename) -> bool:
    """True if `pattern` puts `qualname` in `layer` and starts inside what moved."""
    literal = ".".join(takewhile(lambda part: "*" not in part, pattern.split(".")))
    alone = layer.model_copy(update={"patterns": (pattern,)})
    return rename.covers(literal) and match_layer(qualname, (alone,)) is not None


def _check(before: nx.DiGraph, after: nx.DiGraph, found: _Found) -> tuple[AppliedMove, ...]:
    """Add what only the assembled graph can show to the moves' unresolved sites."""
    lost: list[list[UnrewritableSite]] = [[] for _ in found.moves]
    for source, target in _lost_edges(before, after, found.moves):
        lines = before[source][target].get("lines") or (0,)
        site = UnrewritableSite(module=source, line=lines[0], reason=NOT_CARRIED)
        lost[_owner(before, found.moves, (source, target))].append(site)
    return tuple(
        move.model_copy(update={"unresolved": (*move.unresolved, *_scripts(found, i), *lost[i])})
        for i, move in enumerate(found.moves)
    )


def _scripts(found: _Found, index: int) -> list[UnrewritableSite]:
    move = found.moves[index]
    return [
        UnrewritableSite(module=name, line=0, reason=SCRIPT_TARGET)
        for name in move.modules
        if name in {_final_name(found.moves[:index], s) for s in found.scripts}
    ]


def _lost_edges(
    before: nx.DiGraph, after: nx.DiGraph, moves: tuple[AppliedMove, ...]
) -> list[tuple[str, str]]:
    """Every internal edge the moved graph lacks, between moved modules or not."""
    return [
        (source, target)
        for source, target in sorted(before.edges())
        if not before.nodes[target].get("external")
        and not after.has_edge(_final_name(moves, source), _final_name(moves, target))
    ]


def _owner(before: nx.DiGraph, moves: tuple[AppliedMove, ...], edge: tuple[str, str]) -> int:
    """The move a lost edge is reported under: the first whose modules it concerns."""
    source, target = edge
    for i, move in enumerate(moves):
        ends = {_final_name(moves[:i], source), _final_name(moves[:i], target)}
        imported = {_final_name(moves[:i], n) for n in before.successors(source)}
        if set(move.modules) & (ends | imported):
            return i
    return len(moves) - 1

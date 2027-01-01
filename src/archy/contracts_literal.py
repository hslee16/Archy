"""Re-check a kept contract with the literal dynamic imports added (#1939).

grimp does not record `importlib.import_module("a.b")` or `__import__("a.b")`
(python-grimp/grimp#343 was declined), while archy's graph does. A contract
that holds on grimp's graph alone can be broken by a path the program takes.

archy:owns        Hops, ScannedTree, absent_edges, literal_imports, scanned_tree,
                  type_only_imports, with_literal_imports
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import networkx as nx

from archy.contracts_copies import find_spec
from archy.graph_models import LayerConfigError, ScanTooLargeError
from archy.layers_config import load_config
from archy.layers_models import LayerConfig

if TYPE_CHECKING:
    from grimp import ImportGraph
    from importlinter.domain.contract import Contract, ContractCheck


class Hops(NamedTuple):
    """The (importer file, imported file) of each literal import, or why none were read."""

    pairs: tuple[tuple[str, str], ...] = ()
    unread: str = ""


LITERAL_NOTE = (
    "broken only through a literal import_module/__import__ call, "
    "which import-linter does not read itself"
)


class ScannedTree(NamedTuple):
    """The tree a run is about, and its literal imports, read only if asked for."""

    root: Path
    hops: Callable[[], Hops]


def scanned_tree(
    project_dir: Path, archy_yaml: Path, graph: nx.DiGraph | None, scan: Callable[..., nx.DiGraph]
) -> ScannedTree:
    """`scan` is `graph.build_graph`, handed in to keep this module off its import chain."""
    read = partial(literal_imports, project_dir, archy_yaml, graph, scan)
    return ScannedTree(project_dir, cache(read))


def literal_imports(
    project_dir: Path,
    archy_yaml: Path,
    graph: nx.DiGraph | None,
    scan: Callable[..., nx.DiGraph],
) -> Hops:
    """The literal dynamic imports archy read, by file: the engine names modules itself."""
    try:
        if graph is None:
            config = _scan_config(project_dir, archy_yaml)
            graph = scan(
                project_dir,
                ignored_dirs=config.ignored_dirs() if config else (),
                extra_roots=config.roots if config else (),
            )
    except (ValueError, LookupError, OSError, LayerConfigError, ScanTooLargeError) as exc:
        # import-linter reads the tree itself, so its verdict stands without ours.
        return Hops(unread=f"literal import_module/__import__ calls were not checked: {exc}")
    paths = graph.nodes(data="path")
    found = graph.graph.get("literal_imports", ())
    return Hops(tuple((str(paths[a]), str(paths[b])) for a, b in found if paths[a] and paths[b]))


def _scan_config(project_dir: Path, archy_yaml: Path) -> LayerConfig | None:
    """`archy.yaml`, for its `exclude:` and `roots:`; a broken one is not this run's."""
    if not archy_yaml.is_file():
        return None
    try:
        return load_config(archy_yaml, scan_root=project_dir)
    except LayerConfigError:
        return None


def with_literal_imports(
    contract: Contract,
    check: ContractCheck,
    graph: ImportGraph,
    missing: list[tuple[str, str]],
) -> ContractCheck:
    """`check`, or the result the same contract gives once `missing` edges are added."""
    if not check.kept or not missing:
        return check
    wider = deepcopy(graph)
    for importer, imported in missing:
        wider.add_import(importer=importer, imported=imported)
    again = contract.check(wider, verbose=False)
    # Returned either way: an `ignore_imports` entry may have matched only now.
    if not again.kept:
        again.warnings = [*again.warnings, LITERAL_NOTE]
    return again


def absent_edges(
    graph: ImportGraph, pairs: tuple[tuple[str, str], ...], roots: tuple[str, ...]
) -> list[tuple[str, str]]:
    """The imports between two files the engine read that it has no edge for."""
    dirs = [(root, directory) for root in roots for directory in _directories_of(root)]
    named = ((_engine_name(a, dirs), _engine_name(b, dirs)) for a, b in pairs)
    return [
        (importer, imported)
        for importer, imported in named
        if {importer, imported} <= graph.modules
        and not graph.direct_import_exists(importer=importer, imported=imported)
    ]


def type_only_imports(graph: nx.DiGraph, roots: list[str]) -> list[str]:
    """`importer -> imported`, as the engine names them, for the type-only imports.

    archy's reading of `if TYPE_CHECKING:`, not the engine's, so a derived contract
    leaves out exactly what `archy check` leaves out (#1942).
    """
    dirs = [(root, directory) for root in roots for directory in _directories_of(root)]
    named = (
        (_module_of(graph, source, dirs), _module_of(graph, target, dirs))
        for source, target, type_only in graph.edges(data="type_checking_only")
        if type_only
    )
    return sorted({f"{a} -> {b}" for a, b in named if _is_expression(a) and _is_expression(b)})


def _is_expression(name: str) -> bool:
    """Whether `ignore_imports` takes `name` as one module; one it refuses ends the run."""
    from grimp import ImportGraph
    from grimp.exceptions import InvalidImportExpression

    # `*` is taken, as a wildcard, which would leave out more than one module.
    if not name or "*" in name:
        return False
    try:
        ImportGraph().find_matching_direct_imports(import_expression=f"{name} -> {name}")
    except InvalidImportExpression:
        return False
    return True


def _module_of(graph: nx.DiGraph, node: str, dirs: list[tuple[str, Path]]) -> str:
    """The engine's name for a graph node; a third-party one has no file and keeps its own."""
    file = graph.nodes[node].get("path")
    return _engine_name(str(file), dirs) if file else node


def _directories_of(root: str) -> list[Path]:
    spec = find_spec(root)
    if spec is None:
        return []
    return [Path(found).resolve() for found in spec.submodule_search_locations or ()]


def _engine_name(file: str, dirs: list[tuple[str, Path]]) -> str:
    """The engine's module name for `file`; "" when it is not one the engine reads."""
    path = Path(file).resolve()
    for root, directory in dirs:
        if path.is_relative_to(directory):
            *above, leaf = path.relative_to(directory).parts
            stem = leaf.rsplit(".", 1)[0]
            # The engine skips `a.gen.py`; naming it `a` would stand it in for `a.py`.
            if "." in stem:
                return ""
            return ".".join([root, *above, *([] if stem == "__init__" else [stem])])
    return ""

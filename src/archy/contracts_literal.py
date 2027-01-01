"""Re-check a kept contract with the literal dynamic imports added (#1939).

grimp does not record `importlib.import_module("a.b")` or `__import__("a.b")`
(python-grimp/grimp#343 was declined), while archy's graph does. A contract
that holds on grimp's graph alone can be broken by a path the program takes.

archy:owns        Hops, ScannedTree, literal_imports, scanned_tree, with_literal_imports
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import networkx as nx

from archy.graph import build_graph
from archy.graph_models import LayerConfigError, ScanTooLargeError
from archy.layers_config import load_config
from archy.layers_models import LayerConfig

if TYPE_CHECKING:
    from grimp import ImportGraph
    from importlinter.domain.contract import Contract, ContractCheck


class Hops(NamedTuple):
    """The literal imports found, or why they could not be read."""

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


def scanned_tree(project_dir: Path, archy_yaml: Path, graph: nx.DiGraph | None) -> ScannedTree:
    return ScannedTree(project_dir, cache(partial(literal_imports, project_dir, archy_yaml, graph)))


def literal_imports(project_dir: Path, archy_yaml: Path, graph: nx.DiGraph | None) -> Hops:
    """The (importer, imported) pairs archy read from literal dynamic imports."""
    try:
        if graph is None:
            config = _scan_config(project_dir, archy_yaml)
            graph = build_graph(
                project_dir,
                ignored_dirs=config.ignored_dirs() if config else (),
                extra_roots=config.roots if config else (),
            )
    except (ValueError, LookupError, OSError, LayerConfigError, ScanTooLargeError) as exc:
        # import-linter reads the tree itself, so its verdict stands without ours.
        return Hops(unread=f"literal import_module/__import__ calls were not checked: {exc}")
    return Hops(graph.graph.get("literal_imports", ()))


def _scan_config(project_dir: Path, archy_yaml: Path) -> LayerConfig | None:
    """`archy.yaml`, for its `exclude:` and `roots:`; a broken one is not this run's."""
    if not archy_yaml.is_file():
        return None
    try:
        return load_config(archy_yaml, scan_root=project_dir)
    except LayerConfigError:
        return None


def with_literal_imports(
    contract: Contract, check: ContractCheck, graph: ImportGraph, hops: Callable[[], Hops]
) -> ContractCheck:
    """`check`, or the result the same contract gives once `hops` are added."""
    if not check.kept:
        return check
    found = hops()
    if found.unread:
        check.warnings = [*check.warnings, found.unread]
    missing = _absent_from(graph, found.pairs)
    if not missing:
        return check
    wider = deepcopy(graph)
    for importer, imported in missing:
        wider.add_import(importer=importer, imported=imported)
    again = contract.check(wider, verbose=False)
    # Returned either way: an `ignore_imports` entry may have matched only now.
    if not again.kept:
        again.warnings = [*again.warnings, LITERAL_NOTE]
    return again


def _absent_from(graph: ImportGraph, pairs: tuple[tuple[str, str], ...]) -> list[tuple[str, str]]:
    """The pairs between two modules of `graph` that it has no import for."""
    modules = graph.modules
    named = ((_as_named(a, modules), _as_named(b, modules)) for a, b in pairs)
    return [
        (importer, imported)
        for importer, imported in named
        if {importer, imported} <= modules
        and not graph.direct_import_exists(importer=importer, imported=imported)
    ]


def _as_named(module: str, modules: set[str]) -> str:
    """The engine's name: under `src/__init__.py` archy says `src.pkg`, grimp `pkg`."""
    return module if module in modules else module.removeprefix("src.")

"""Imports that target a PEP 420 namespace directory the scan did not name as a root (#586).

A directory with no `__init__.py` is not a package root, so `acme/core/util.py`
under `packages/core/src/` is named `core.util` and `from acme.web import views`
resolves to an external node called `acme`. The graph then has no edge between
the two halves of a real cycle, and `cycles` and `score` report a clean result
over a graph that was never joined. `find_namespace_gaps` names that case so the
surfaces can say so, instead of leaving a false green that looks exactly like a
clean codebase.

It detects and never infers: the suggested `roots:` are the namespace directories
themselves, which is what `roots:` expects (a root names the package directory,
not the directory that contains it).

archy:owns        find_namespace_gaps, read_package_dirs
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath

import networkx as nx

from archy.parse_models import ImportRef, ParseResult
from archy.scan_caveats import NamespaceGap


def read_package_dirs(paths: Iterable[Path]) -> frozenset[str]:
    """Which directories above the resolved `paths` hold an `__init__.py`.

    Everything `find_namespace_gaps` needs from disk: a superset of what it asks
    about, which depends on the graph's external names.
    """
    above = {
        directory
        for parent in {path.parent for path in paths}
        for directory in (parent, *parent.parents)
    }
    return frozenset(str(d) for d in above if os.path.exists(d / "__init__.py"))


def find_namespace_gaps(
    graph: nx.DiGraph,
    parse_results: Mapping[str, ParseResult],
    disk: tuple[Path, frozenset[str]] | None = None,
) -> tuple[NamespaceGap, ...]:
    """Namespace directories the scan's own imports point at, sorted by name.

    A gap needs three facts at once: an internal module imports something below
    an external name, a directory of that name holding it sits above scanned
    modules, and it has no `__init__.py`. A shared name alone is not enough:
    `tests/typing/` is not what `import typing` means (#1938), and a standard
    library name never qualifies.

    `disk` is `(resolved root, read_package_dirs(...))`; given it, this reads
    nothing from disk.
    """
    external = _candidate_names(graph)
    if not external:
        return ()
    root, package_dirs = disk or _read_disk(graph)
    by_name: dict[str, dict[str, set[str]]] = {}
    for directory, below in _directories_holding_modules(graph, root, external).items():
        if str(root / directory) not in package_dirs:
            by_name.setdefault(PurePosixPath(directory).name, {})[directory] = below
    gaps = (_gap(graph, parse_results, name, dirs) for name, dirs in sorted(by_name.items()))
    return tuple(gap for gap in gaps if gap.importers)


def _candidate_names(graph: nx.DiGraph) -> set[str]:
    """The imported names that could be a namespace directory of this project."""
    external = (name for name, data in graph.nodes(data=True) if data.get("external"))
    return set(external) - sys.stdlib_module_names


def _gap(
    graph: nx.DiGraph,
    parse_results: Mapping[str, ParseResult],
    name: str,
    dirs: dict[str, set[str]],
) -> NamespaceGap:
    held = set().union(*dirs.values())
    return NamespaceGap(
        name=name,
        directories=tuple(sorted(dirs)),
        packages=tuple(sorted(held)),
        importers=sum(
            _reaches_into(parse_results.get(module), name, held)
            for module in graph.predecessors(name)
        ),
    )


def _reaches_into(result: ParseResult | None, name: str, held: set[str]) -> bool:
    """Whether one of the imports names something the directories hold below `name`."""
    imports = result.imports if result else ()
    return any(held.intersection(_named_below(ref, name)) for ref in imports)


def _named_below(ref: ImportRef, name: str) -> Sequence[str]:
    """What `ref` asks for one step below `name`: nothing for `import name`."""
    top, *below = ref.module.split(".")
    if top != name:  # a relative module starts with dots, so never matches
        return ()
    return below[:1] or ref.imported_names


def _read_disk(graph: nx.DiGraph) -> tuple[Path, frozenset[str]]:
    root = Path(graph.graph.get("root") or ".").resolve()
    paths = [Path(d["path"]) for _, d in graph.nodes(data=True) if d.get("path")]
    return root, read_package_dirs(paths)


def _directories_holding_modules(
    graph: nx.DiGraph, root: Path, names: set[str]
) -> dict[str, set[str]]:
    """Each directory named in `names` above a scanned module, with the names directly under it.

    Keys are root-relative posix paths; values are the entries one level down that
    hold scanned modules (a package directory, or a module's stem).
    """
    found: dict[str, set[str]] = {}
    for _, data in graph.nodes(data=True):
        if data.get("external") or not data.get("path"):
            continue
        parts = _relative(Path(data["path"]), root).parts
        for i in _indexes_named(parts[:-1], names):
            directory = PurePosixPath(*parts[: i + 1]).as_posix()
            found.setdefault(directory, set()).add(PurePosixPath(parts[i + 1]).stem)
    return found


def _indexes_named(parts: tuple[str, ...], names: set[str]) -> list[int]:
    return [i for i, part in enumerate(parts) if part in names]


def _relative(path: Path, root: Path) -> PurePosixPath:
    """`path` below `root`, both already resolved: resolving here would read the disk."""
    try:
        return PurePosixPath(path.relative_to(root).as_posix())
    except ValueError:
        return PurePosixPath(path.as_posix())

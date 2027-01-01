"""What a scan could not cover, read from a graph in one place.

A scan learns three things beside its edges that every verdict over it has to
repeat: directories it could not read, files it could not parse, and namespace
packages it could not place. They ride on the graph as string keys, and each
result used to read them back by name with a default, so a misspelt key
returned the same empty tuple a clean scan does and nothing failed (#1906).

`scan_caveats` is the only reader of those keys and `record_scan_caveats` the
only writer. `tests/test_scan_caveats.py` refuses the usual ways of reaching
a key by name elsewhere.

`NamespaceGap` is defined here and not beside the code that finds one
(`archy.graph_namespace`), because this module sits below the graph layer:
`archy.dsm` reads a scan's caveats too.

archy:owns        NamespaceGap, ScanCaveats, namespace_gap_reason, record_scan_caveats,
                  scan_caveats
archy:mirrored-by NamespaceGap -> archy.cli_check, archy.cli_render_history,
                  archy.cycles, archy.graph_namespace, archy.mcp_payloads,
                  ScanCaveats -> archy.graph_assemble, archy.score_compare,
                  namespace_gap_reason -> archy.cli_render_history,
                  archy.score_compare, record_scan_caveats -> archy.graph_assemble,
                  archy.mcp_runs_graph
"""

from __future__ import annotations

from dataclasses import dataclass

import networkx as nx
from pydantic import BaseModel, ConfigDict, computed_field

_UNREADABLE_DIRS = "unreadable_dirs"
_UNPARSED_FILES = "unparsed_files"
_NAMESPACE_GAPS = "namespace_gaps"


class NamespaceGap(BaseModel):
    """An external import target that is really a namespace directory inside the scan."""

    model_config = ConfigDict(frozen=True)

    name: str
    """The imported top-level name, for example `acme`."""
    directories: tuple[str, ...]
    """Every directory named `name` with no `__init__.py` holding scanned modules, root-relative."""
    packages: tuple[str, ...]
    """The names directly under those directories that hold scanned modules."""
    importers: int
    """How many internal modules import `name`."""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def reason(self) -> str:
        return namespace_gap_reason(self)


def namespace_gap_reason(gap: NamespaceGap) -> str:
    """One line that says what is wrong and what to set, for every surface to print."""
    n = gap.importers
    imports = "1 import targets" if n == 1 else f"{n} modules import"
    roots = ", ".join(gap.directories)
    return (
        f"{imports} `{gap.name}`, a directory with no __init__.py that contains scanned "
        f"packages ({', '.join(gap.packages)}); it is a PEP 420 namespace, so those imports "
        f"resolve to nothing and cycles through it are invisible. Set `roots:` in archy.yaml "
        f"to the namespace directories themselves, not their parents: `roots: [{roots}]`"
    )


@dataclass(frozen=True, slots=True)
class ScanCaveats:
    """What a verdict over this scan does not cover. Empty on a complete scan."""

    unreadable_dirs: tuple[str, ...] = ()
    unparsed_files: tuple[str, ...] = ()
    namespace_gaps: tuple[NamespaceGap, ...] = ()


def record_scan_caveats(graph: nx.DiGraph, caveats: ScanCaveats) -> None:
    """Attach `caveats` to `graph`, where `scan_caveats` finds them."""
    graph.graph[_UNREADABLE_DIRS] = caveats.unreadable_dirs
    graph.graph[_UNPARSED_FILES] = caveats.unparsed_files
    graph.graph[_NAMESPACE_GAPS] = caveats.namespace_gaps


def scan_caveats(graph: nx.DiGraph) -> ScanCaveats:
    """The caveats of the scan that built `graph`; all empty for a graph built by hand."""
    meta = graph.graph
    return ScanCaveats(
        unreadable_dirs=tuple(meta.get(_UNREADABLE_DIRS, ())),
        unparsed_files=tuple(meta.get(_UNPARSED_FILES, ())),
        namespace_gaps=tuple(meta.get(_NAMESPACE_GAPS, ())),
    )

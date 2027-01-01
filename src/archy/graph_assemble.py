"""Assembling the import graph from parsed modules, and reading it back out.

archy:owns        AssemblyInputs, assemble_from_inputs, assemble_graph,
                  assembly_inputs, graph_to_dict, internal_module_count,
                  internal_subgraph, unparsed_files, zero_modules_reason
archy:mirrored-by assemble_from_inputs -> archy.graph, archy.simulate_move,
                  archy.watcher, assemble_graph -> archy.cli_history, archy.graph,
                  archy.index, bench.pattern_detection, assembly_inputs -> archy.graph,
                  archy.simulate_move, archy.watcher, graph_to_dict -> archy.cli_graph,
                  archy.graph, archy.mcp_runs_graph, bench.index_replay,
                  internal_module_count -> archy.cli_history, archy.cycles,
                  archy.graph, archy.mcp_runs_check, unparsed_files -> archy.cli_git,
                  archy.graph, archy.mcp_runs_git,
                  zero_modules_reason -> archy.cli_history, archy.graph,
                  archy.mcp_runs_check, archy.score_compare
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.entrypoints import Pyproject, derive_entrypoints, read_pyprojects
from archy.graph_discovery import _relative_paths
from archy.graph_models import Module
from archy.graph_namespace import find_namespace_gaps, read_package_dirs
from archy.graph_reexports import _build_reexports
from archy.graph_resolve import (
    Reexports,
    _absolute_import,
    _Alias,
    _build_alias_table,
    _in_tests_home,
    _resolve_call_target,
    _resolve_target_names,
)
from archy.instability import compute_instability
from archy.parse_models import CallRef, FunctionComplexity, ImportRef, ParseResult
from archy.reach import compute_propagation_cost
from archy.risk import compute_edit_risk
from archy.scan_caveats import ScanCaveats, record_scan_caveats, scan_caveats


class AssemblyInputs(BaseModel):
    """Everything assembly takes besides the modules and their parses, read once.

    The server's cache keys on the same object it assembles from (#814), so a
    file that changes and changes back mid-build cannot leave a graph that
    disagrees with its key. A new read belongs here, not inside assembly.
    """

    model_config = ConfigDict(frozen=True)

    root: Path
    resolved_root: Path
    unreadable_dirs: tuple[str, ...]
    pyprojects: tuple[Pyproject, ...]
    package_dirs: frozenset[str]


def assembly_inputs(
    root: Path, modules: list[Module], *, unreadable_dirs: tuple[str, ...]
) -> AssemblyInputs:
    """Read what assembling `modules` under `root` needs from disk."""
    paths = [m.path for m in modules]
    return AssemblyInputs(
        root=root,
        resolved_root=root.resolve(),
        unreadable_dirs=unreadable_dirs,
        pyprojects=read_pyprojects(root, paths),
        package_dirs=read_package_dirs(paths),
    )


def assemble_graph(
    root: Path,
    modules: list[Module],
    parse_results: dict[str, ParseResult],
    *,
    unreadable_dirs: tuple[str, ...],
) -> nx.DiGraph:
    """Build the import + call graph from already-parsed modules.

    This is the resolution-and-assembly half of `build_graph`, split out so the
    cold path and the cache-backed path (`archy.index.build_graph_cached`) share
    one resolution implementation. Resolution is global (relative imports,
    re-export chains, and alias tables all need the full `parse_results` set), so
    keeping a single code path is what guarantees the cached graph is identical
    to a cold build. `parse_results` is keyed by module qualname; a module with
    no entry (its file vanished between discovery and parse) is dropped here, so
    every caller -- build_graph, build_graph_cached, the mcp watcher -- is safe
    without repeating the guard.

    `unreadable_dirs` is what the scan could not list (#1032). Required, so a new
    builder cannot leave a partial graph reading as a whole one.
    """
    modules = [m for m in modules if m.qualname in parse_results]
    inputs = assembly_inputs(root, modules, unreadable_dirs=unreadable_dirs)
    return assemble_from_inputs(modules, parse_results, inputs)


def assemble_from_inputs(
    modules: list[Module], parse_results: dict[str, ParseResult], inputs: AssemblyInputs
) -> nx.DiGraph:
    """`assemble_graph` over inputs already read. Reads nothing from disk.

    `modules` are the ones with a parse, and `inputs` was read for them.
    """
    aliases = {alias: m.qualname for m in modules for alias in m.aliases}
    qualname_set = {m.qualname for m in modules} | aliases.keys()

    parse_results = _with_own_tests(modules, parse_results, qualname_set)

    graph: nx.DiGraph = nx.DiGraph()
    _add_module_nodes(graph, modules, parse_results)
    resolver = _Resolver(
        qualname_set=qualname_set,
        reexports=_build_reexports(modules, parse_results, qualname_set),
        aliases=aliases,
    )
    graph.graph["literal_imports"] = ()
    parse_errors = _add_import_edges(graph, modules, parse_results, resolver)
    _add_call_edges(graph, modules, parse_results, resolver)

    # Freeze once per edge to preserve the public tuple without copying it per call.
    for _, _, data in graph.edges(data=True):
        if "call_lines" in data:
            data["call_lines"] = tuple(data["call_lines"])

    # The warm path builds from an already-resolved manager root; the cold path
    # receives whatever the caller typed. Serialize one root so `archy graph .`
    # and a warmed MCP call cannot disagree (#1619).
    graph.graph["root"] = str(inputs.resolved_root)
    graph.graph["relative_paths"] = _relative_paths(inputs.resolved_root, modules)
    graph.graph["parse_errors"] = tuple(sorted(parse_errors))
    # The same modules as `parse_errors`, by file: what a verdict names (#1187).
    unparsed_files = _file_names(parse_errors, graph.graph["relative_paths"], modules)
    entrypoints, entrypoint_errors = _entrypoints(modules, parse_results, inputs)
    # Graph-level, not per-node: a node attribute would reach every node of
    # `archy graph --format json` for the benefit of one `required:` source.
    graph.graph["entrypoints"] = entrypoints
    graph.graph["entrypoint_errors"] = entrypoint_errors
    record_scan_caveats(
        graph,
        ScanCaveats(
            unreadable_dirs=inputs.unreadable_dirs,
            unparsed_files=unparsed_files,
            namespace_gaps=find_namespace_gaps(
                graph, parse_results, (inputs.resolved_root, inputs.package_dirs)
            ),
        ),
    )
    return graph


def _with_own_tests(
    modules: list[Module], parse_results: dict[str, ParseResult], names: set[str]
) -> dict[str, ParseResult]:
    """Read `tests.x` in a renamed member tree as that member's own `tests.x` (#1932)."""
    members = [m for m in modules if m.tests_home]
    if not members:
        return parse_results
    own = dict(parse_results)
    for m in members:
        result = parse_results[m.qualname]
        own[m.qualname] = result.model_copy(
            update={
                field: tuple(_in_home(ref, m.tests_home, names) for ref in getattr(result, field))
                for field in ("imports", "dynamic_imports")
            }
        )
    return own


def _in_home(ref: ImportRef, home: str, names: set[str]) -> ImportRef:
    own = _in_tests_home(ref.module, home, names)
    return ref if own == ref.module else ref.model_copy(update={"module": own})


def _entrypoints(
    modules: list[Module], parse_results: dict[str, ParseResult], inputs: AssemblyInputs
) -> tuple[dict[str, str], tuple[str, ...]]:
    """`derive_entrypoints` over every name of every module, answered by module."""
    names = {name: m for m in modules for name in (m.qualname, *m.aliases)}
    found, errors = derive_entrypoints(
        inputs.root,
        guarded=(m.qualname for m in modules if parse_results[m.qualname].has_main_guard),
        modules={name: m.path for name, m in names.items()},
        pyprojects=inputs.pyprojects,
    )
    # A script may name a file by a link to it.
    return {names[name].qualname: why for name, why in found.items()}, errors


def unparsed_files(
    modules: list[Module], parse_results: dict[str, ParseResult], resolved_root: Path
) -> tuple[str, ...]:
    """The files among `modules` that did not parse cleanly, as paths under the root."""
    broken = [
        m.qualname
        for m in modules
        if m.qualname in parse_results and parse_results[m.qualname].has_errors
    ]
    return _file_names(broken, _relative_paths(resolved_root, modules), modules)


def _file_names(
    qualnames: list[str], relative: dict[str, str], modules: list[Module]
) -> tuple[str, ...]:
    """A path for each of `qualnames`; the full one for a file outside the root."""
    paths = {m.qualname: m.path for m in modules}
    return tuple(sorted(relative.get(q) or paths[q].as_posix() for q in qualnames))


def _add_module_nodes(
    graph: nx.DiGraph, modules: list[Module], parse_results: dict[str, ParseResult]
) -> None:
    for m in modules:
        result = parse_results[m.qualname]
        cc_aggregates = _cc_aggregates(result.functions)
        graph.add_node(
            m.qualname,
            path=str(m.path),
            is_package=m.is_package,
            external=False,
            **cc_aggregates,
        )
        # Plain dicts, and only where there are any: node attributes are
        # serialized as they stand by `graph --format json`.
        if result.opaque_imports:
            sites = [site.model_dump() for site in result.opaque_imports]
            graph.nodes[m.qualname]["opaque_imports"] = sites


class _Resolver(BaseModel):
    """What import and call resolution needs beyond a module's own parse result."""

    model_config = ConfigDict(frozen=True)

    qualname_set: set[str]
    reexports: Reexports
    aliases: dict[str, str]

    def module_of(self, name: str, importer: str) -> str | None:
        """The module `name` stands for; None when an alias leads `importer` to itself."""
        target = self.aliases.get(name, name)
        return None if target == importer != name else target


def _add_import_edges(
    graph: nx.DiGraph,
    modules: list[Module],
    parse_results: dict[str, ParseResult],
    resolver: _Resolver,
) -> list[str]:
    """Add one edge per resolved import; return the modules that had parse errors."""
    parse_errors: list[str] = []
    for m in modules:
        result = parse_results[m.qualname]
        if result.has_errors:
            parse_errors.append(m.qualname)
        _add_module_import_edges(graph, m, result, resolver)
    _seal_edges(graph)
    return parse_errors


def _add_module_import_edges(
    graph: nx.DiGraph, m: Module, result: ParseResult, resolver: _Resolver
) -> None:
    for ref in result.imports:
        named = _resolve_target_names(ref, m, resolver.qualname_set, resolver.reexports)
        for name, names in named.items():
            target = resolver.module_of(name, m.qualname)
            if target is None:
                continue
            if target not in graph:
                graph.add_node(target, external=True)
            _add_or_extend_edge(graph, (m.qualname, target), ref, names)
    _add_literal_import_edges(graph, m, result, resolver)


def _add_literal_import_edges(
    graph: nx.DiGraph, m: Module, result: ParseResult, resolver: _Resolver
) -> None:
    """A literal runtime import is an edge only to a module that is really here:
    no parent fallback and no external node from a string.
    """
    targets = resolver.reexports.targets
    named = (
        (_absolute_import(ref, m.qualname, resolver.qualname_set, targets)[0], ref)
        for ref in result.dynamic_imports
    )
    for target, ref in named:
        # A `src.` rewrite must not turn a module's import of its own name into a loop.
        rewritten_onto_itself = target == m.qualname != ref.module
        if target not in resolver.qualname_set or rewritten_onto_itself:
            continue
        module = resolver.module_of(target, m.qualname)
        if module is not None:
            _add_literal_edge(graph, (m.qualname, module), ref)


def _add_literal_edge(graph: nx.DiGraph, pair: tuple[str, str], ref: ImportRef) -> None:
    """The edge, and a note of it: `archy contracts` adds it to grimp's graph (#1939)."""
    _add_or_extend_edge(graph, pair, ref, None)
    if not ref.type_checking:  # never run, whatever the contracts exclude
        graph.graph["literal_imports"] += (pair,)


def _add_call_edges(
    graph: nx.DiGraph,
    modules: list[Module],
    parse_results: dict[str, ParseResult],
    resolver: _Resolver,
) -> None:
    # Second pass: call edges. Calls only become an edge if their leftmost
    # identifier resolves through the source module's import alias table, so
    # we depend on the import pass having populated qualname_set + reexport
    # routing first. Call edges land on the longest internal qualname prefix
    # of (alias_target + chain), which can be deeper than the import edge
    # (e.g. `import pkg; pkg.sub.foo()` adds a call edge to pkg.sub even
    # when imports only edged to pkg) - resolving the call to the deepest
    # internal qualname keeps the call edge tied to the module that defines it.
    for m in modules:
        result = parse_results[m.qualname]
        if result.calls:
            _add_module_call_edges(graph, m, result, resolver)


def _add_module_call_edges(
    graph: nx.DiGraph, m: Module, result: ParseResult, resolver: _Resolver
) -> None:
    runtime = tuple(ref for ref in result.imports if not ref.type_checking)
    seen = _build_alias_table(result.imports, m, resolver.qualname_set, resolver.reexports.targets)
    run = seen
    if len(runtime) != len(result.imports):
        run = _build_alias_table(runtime, m, resolver.qualname_set, resolver.reexports.targets)
    for call in result.calls:
        at_runtime = None if call.type_checking else _call_end(call, run, resolver, m)
        if at_runtime is not None:
            _add_or_extend_call_edge(
                graph,
                (m.qualname, at_runtime.target),
                call,
                runs=True,
                deferred=at_runtime.deferred,
            )
        # Where a type checker reads the call, when that is somewhere else (#1828).
        checked = _call_end(call, seen, resolver, m)
        runtime_target = None if at_runtime is None else at_runtime.target
        if checked is not None and checked.target != runtime_target:
            _add_or_extend_call_edge(
                graph, (m.qualname, checked.target), call, runs=False, deferred=False
            )


def _call_end(
    call: CallRef, alias_table: dict[str, _Alias], resolver: _Resolver, m: Module
) -> _Alias | None:
    """The other module `call` lands in when names mean what `alias_table` says, if any.

    The flag says whether the import that binds the call's name is deferred; a
    call through such an import runs only when that import does (#2276).
    """
    resolved = _resolve_call_target(call, alias_table, resolver.qualname_set)
    if resolved is None:
        return None
    target = resolver.module_of(resolved.target, m.qualname)
    return None if target in (None, m.qualname) else _Alias(target, resolved.deferred)


def graph_to_dict(graph: nx.DiGraph) -> dict:
    """Serialize a graph to the JSON shape emitted by `archy graph --format json`.

    Per-node `instability` (Martin's `I`), `propagation_cost` (MacCormack
    reverse-reach fraction), and `edit_risk` (geometric-mean composite of
    propagation cost, normalized fan-in, and instability) are attached to
    internal nodes only; external modules have no meaningful values within
    the project. When called on a subgraph (e.g. by `archy_graph` with `focus`),
    values are computed relative to that subgraph's scope, not the full
    project. For the canonical project-wide propagation cost, read
    `archy score`'s `inputs.propagation_cost`.
    """
    instability = compute_instability(graph)
    _, propagation_cost = compute_propagation_cost(graph)
    edit_risk = compute_edit_risk(graph)
    return {
        "root": graph.graph.get("root"),
        "parse_errors": list(graph.graph.get("parse_errors", ())),
        "unparsed_files": list(scan_caveats(graph).unparsed_files),
        "nodes": [
            {
                "id": n,
                **d,
                **({"instability": instability[n]} if n in instability else {}),
                **({"propagation_cost": propagation_cost[n]} if n in propagation_cost else {}),
                **({"edit_risk": edit_risk[n]} if n in edit_risk else {}),
            }
            for n, d in sorted(graph.nodes(data=True))
        ],
        "edges": [
            {"source": u, "target": v, **d}
            for u, v, d in sorted(graph.edges(data=True), key=lambda e: (e[0], e[1]))
        ],
    }


def internal_subgraph(graph: nx.DiGraph) -> nx.DiGraph:
    """A copy of `graph` with external nodes removed.

    Score, cycles and the DSM all want internal-only input, and the CLI and MCP
    boundaries each need to derive one alongside the full graph (required-reach
    rules may name an external package, so the externals have to survive
    somewhere). Shared so the definition of "external" lives in one place: both
    boundaries strip on the same rule, and a future change to how nodes are
    classified cannot land in one and miss the other.
    """
    internal = graph.copy()
    internal.remove_nodes_from([n for n, d in graph.nodes(data=True) if d.get("external")])
    return internal


def internal_module_count(graph: nx.DiGraph) -> int:
    """How many nodes of `graph` are internal modules, by the same rule as `internal_subgraph`."""
    return sum(1 for _, d in graph.nodes(data=True) if not d.get("external"))


def zero_modules_reason(path: Path, verdict: str, unreadable: tuple[str, ...] = ()) -> str:
    """Why a scan that found no internal modules cannot support a verdict (#523).

    A pass over nothing reads exactly like a pass over a clean codebase, so every
    surface that would say "no cycles" or score 1.000 says this instead. `verdict`
    completes "nothing was ...", for example "checked" or "scored". `unreadable`
    is named, since it may be why: an MCP caller sees no stderr warning (#1032).
    """
    reason = f"0 internal modules scanned under {path}; nothing was {verdict}"
    return f"{reason} (could not read: {', '.join(unreadable)})" if unreadable else reason


def _add_kind(data: dict, kind: str) -> None:
    """Record `kind` on an existing edge's `kinds`, defaulting a missing one to import.

    The default is `("import",)` for BOTH callers: an edge that exists without
    `kinds` predates call edges, so it was an import edge.
    """
    kinds = data.get("kinds") or ("import",)
    if kind not in kinds:
        data["kinds"] = (*kinds, kind)


def _seal_edges(graph: nx.DiGraph) -> None:
    """Turn what repeated imports accumulated into the tuples an edge carries.

    Appending in place and converting once is linear; a tuple rebuilt on every
    repeat of an import was not (#1949).
    """
    for _, _, data in graph.edges(data=True):
        if isinstance(data.get("lines"), list):
            data["lines"] = tuple(data["lines"])
        if isinstance(data.get("names"), set):
            data["names"] = tuple(sorted(data["names"]))


def _record_repeat(data: dict[str, object], line: int, names: tuple[str, ...] | None) -> None:
    """Add a further statement's line and names to an edge `_seal_edges` has yet to close."""
    lines = data["lines"]
    if not isinstance(lines, list):
        lines = data["lines"] = [*cast("tuple[int, ...]", lines)]
    lines.append(line)
    known = data["names"]
    if known is None or names is None:
        data["names"] = None  # unknown if any statement's names are
        return
    if not isinstance(known, set):
        known = data["names"] = {*cast("tuple[str, ...]", known)}
    known.update(names)


def _add_or_extend_edge(
    graph: nx.DiGraph,
    pair: tuple[str, str],
    ref: ImportRef,
    names: tuple[str, ...] | None,
) -> None:
    """Add or grow the import edge. `names` is what `ref` takes from `dst`, None if unknown."""
    src, dst = pair
    if graph.has_edge(src, dst):
        data = graph[src][dst]
        _record_repeat(data, ref.line, names)
        # `any`, not first-seen: a pair written `from pkg.b import x` then
        # `from .b import y` really does contain a relative import, and which
        # of the two came first is not something a caller can predict. This
        # aggregates the way `lines` does (#450).
        data["is_relative"] = bool(data.get("is_relative", False)) or ref.is_relative
        # `and`, the opposite aggregate: one unguarded import makes the edge a
        # runtime dependency whatever else sits under TYPE_CHECKING (#520).
        data["type_checking_only"] = bool(data.get("type_checking_only", False)) and (
            ref.type_checking
        )
        # `and` again: one eager import makes the edge an import-time one (#1191).
        data["deferred"] = bool(data.get("deferred", False)) and ref.deferred
        _add_kind(data, "import")
    else:
        graph.add_edge(
            src,
            dst,
            is_relative=ref.is_relative,
            lines=(ref.line,),
            kinds=("import",),
            type_checking_only=ref.type_checking,
            deferred=ref.deferred,
            names=names,
        )


def _add_or_extend_call_edge(
    graph: nx.DiGraph,
    pair: tuple[str, str],
    call: CallRef,
    *,
    runs: bool,
    deferred: bool,
) -> None:
    """Attach call-site data to an edge, creating it if no import edge exists.

    Call-only edges (kinds=('call',)) appear when calls resolve to a deeper
    submodule than the import edge - e.g., `import pkg; pkg.sub.foo()`
    creates a call edge to pkg.sub on top of the import edge to pkg.

    `runs` is False for a call only a type checker follows: one in a branch
    that never runs, or one whose name only an `if TYPE_CHECKING:` import
    binds. It leaves a TYPE_CHECKING-only edge as it is (#1828).

    `deferred` is True when the import the call resolves through is deferred,
    so the call only runs when that import does (#2276). It is ignored when
    `runs` is False, since such a call adds no runtime path. On an edge that
    already has one, `and` aggregates like the import path (#1191): one eager
    import or call keeps the edge an import-time one.
    """
    src, dst = pair
    if dst not in graph:
        graph.add_node(dst, external=True)
    if graph.has_edge(src, dst):
        data = graph[src][dst]
        data.setdefault("call_lines", []).append(call.line)
        data["call_count"] = data.get("call_count", 0) + 1
        # A call that runs is a runtime reference, so it ends any
        # TYPE_CHECKING-only claim the import pass made for this edge (#520).
        was_type_checking_only = bool(data.get("type_checking_only", False))
        data["type_checking_only"] = was_type_checking_only and not runs
        if runs:
            # A TYPE_CHECKING-only edge had no runtime path to defer; the
            # first runtime call decides. Otherwise `and` keeps one eager
            # import or call from being hidden behind a deferred one.
            data["deferred"] = (
                deferred
                if was_type_checking_only
                else bool(data.get("deferred", False)) and deferred
            )
        _add_kind(data, "call")
    else:
        graph.add_edge(
            src,
            dst,
            is_relative=False,
            lines=(),
            kinds=("call",),
            call_lines=[call.line],
            call_count=1,
            type_checking_only=not runs,
            deferred=runs and deferred,
            names=None,
        )


def _cc_aggregates(functions: tuple[FunctionComplexity, ...]) -> dict[str, int | float]:
    """Per-module CC roll-up: function count, sum, max, and mean.

    Empty / no-function modules (e.g. plain `__init__.py`, type-only stub
    modules) get function_count=0 and the rest 0; downstream consumers
    treat 0 as "no signal" rather than "perfectly simple."
    """
    if not functions:
        return {"function_count": 0, "cc_sum": 0, "cc_max": 0, "cc_mean": 0.0}
    counts = [f.cyclomatic for f in functions]
    total = sum(counts)
    return {
        "function_count": len(counts),
        "cc_sum": total,
        "cc_max": max(counts),
        "cc_mean": total / len(counts),
    }

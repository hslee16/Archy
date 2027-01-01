"""The graph, dsm and impact tool functions and the work behind them and affected.

archy:owns        archy_dsm, archy_graph, archy_impact, require_mode_arguments,
                  require_since_alone, run_affected, run_affected_since, run_dsm,
                  run_graph, run_graph_dump, run_graph_focus, run_graph_summary,
                  run_impact
archy:mirrored-by run_graph -> archy.mcp_runs, bench.edge_names_budget
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

from pydantic import BaseModel, ConfigDict

from archy.affected import Affected, find_affected
from archy.affected_since import changed_since, trust_git_deletions
from archy.affected_workspace import with_workspace_members
from archy.coupling import (
    DEFAULT_MIN_CONFIDENCE,
    DEFAULT_MIN_SUPPORT,
    co_changed_with,
    git_cochange,
    internal_module_paths,
)
from archy.dsm import DEFAULT_MAX_DSM_CELLS, build_dsm, summarize_dsm
from archy.dsm_diff import diff_dsm
from archy.dsm_io import read_dsm
from archy.dsm_models import DSM, DSMDiff, DSMSummary, GroupBy, Weight
from archy.gitlog import (
    resolve_changed_paths,
)
from archy.graph_assemble import graph_to_dict
from archy.graph_hints import hint_unresolved, resolve_modules, suggest_modules
from archy.graph_models import UnresolvedHint
from archy.impact import DEFAULT_MAX_CHAINS, DEFAULT_MAX_IMPACTED, Impact, find_impact
from archy.instability import compute_instability, without_self_imports
from archy.mcp_params import (
    DIRECTIONS,
    AffectedDepth,
    AffectedDepthAlias,
    BaselinePathAlias,
    CellWeight,
    Depth,
    DepthAlias,
    Direction,
    DsmBaseline,
    DsmFocus,
    Files,
    Focus,
    FocusDepth,
    FocusDepthAlias,
    GraphInternalOnly,
    Grouping,
    ImpactCoChange,
    ImpactSince,
    IncludeNames,
    MaxChains,
    MaxImpacted,
    MaxNodes,
    Mode,
    Package,
    ProjectPath,
    ResponseFormat,
    TestFilter,
    TopN,
)
from archy.mcp_payloads import (
    DSMErrorPayload,
    DSMTooLargePayload,
    GraphEdge,
    GraphNode,
    GraphPayload,
    GraphSummaryEntry,
    GraphSummaryPayload,
    GraphTooLargePayload,
)
from archy.mcp_runs_core import (
    _load_graph,
    _module_files,
    _rank_desc,
    _validate_group_by,
    _validate_response_format,
    _validate_weight,
    refuse_unused,
    require_alias_bound,
    resolve_against,
    take_alias,
    validate_impact_mode,
)
from archy.mcp_tools_common import _inside_project, _project_dir
from archy.path_kinds import is_test_path, project_relative_path
from archy.reach import compute_propagation_cost
from archy.risk import compute_edit_risk
from archy.run_all import refuse_outside_unless_run_all
from archy.scan_caveats import record_scan_caveats, scan_caveats
from archy.scan_config import resolve_run_all


def run_impact(
    path: Path,
    *,
    files: list[Path],
    max_chains: int = DEFAULT_MAX_CHAINS,
    co_change: bool = False,
) -> Impact:
    _require_files(files)
    refuse_outside_unless_run_all(path, files, None)
    if max_chains == 0:
        raise ValueError("max_chains must be negative (for all) or positive (for a limit); got 0")
    graph = _load_graph(path, internal_only=True)
    named = [Path(f) for f in _module_files(path, [str(f) for f in files], graph)]
    result = find_impact(graph, resolve_changed_paths(path, named), max_chains=max_chains)
    if not co_change or not result.changed:
        return result
    return _with_co_changed(path, graph, result)


def _with_co_changed(path: Path, graph, result: Impact) -> Impact:
    # Opt-in behavioral overlay: surface modules that co-change with the edited
    # set but have no structural edge (so the blast radius above missed them).
    # Source-only (test co-change is mostly the module's own test) and best-effort
    # (no git -> empty). Exclude modules already in `impacted` - the point is the
    # HIDDEN dependents. Only this path reads git history; resolving `files`
    # may also ask git for the work-tree root.
    source_paths = frozenset(
        p for p in internal_module_paths(graph) if not is_test_path(project_relative_path(p, path))
    )
    cochange = git_cochange(path, keep_paths=source_paths)
    if cochange is None:
        return result
    hints = co_changed_with(
        graph,
        cochange,
        targets=frozenset(result.changed),
        exclude=frozenset(result.impacted),
        min_support=DEFAULT_MIN_SUPPORT,
        min_confidence=DEFAULT_MIN_CONFIDENCE,
    )
    return result.model_copy(update={"co_changed": tuple(hints)})


def run_affected(
    path: Path,
    *,
    files: list[Path],
    depth: int | None,
    test_filter: str | None,
) -> Affected:
    _require_files(files)
    refuse_outside_unless_run_all(path, files, resolve_run_all(path))
    named = [Path(f) for f in _module_files(path, [str(f) for f in files])]
    return _affected(path, resolve_changed_paths(path, named), depth, test_filter)


def run_affected_since(
    path: Path,
    *,
    since: str,
    depth: int | None,
    test_filter: str | None,
) -> Affected:
    """`run_affected` with the changed files read from git, as `affected --since`."""
    files, removed = changed_since(path, since)
    result = _affected(path, files, depth, test_filter)
    return trust_git_deletions(result, removed)


def _affected(
    path: Path, resolved: list[Path], depth: int | None, test_filter: str | None
) -> Affected:
    graph = _load_graph(path, internal_only=True)
    result = find_affected(
        graph,
        resolved,
        project_root=path,
        depth=depth,
        test_filter=test_filter,
        run_all=resolve_run_all(path),
    )
    return with_workspace_members(result, graph, path)


def run_graph_focus(
    path: Path,
    *,
    modules: list[str],
    depth: int,
    direction: str,
    internal_only: bool,
    include_names: bool = False,
) -> GraphPayload:
    _validate_direction_depth(direction, depth)

    graph = _load_graph(path, internal_only=internal_only)
    resolved, unresolved = resolve_modules(graph, modules, project_root=path)
    if not resolved:
        return _graph_payload_from(
            _empty_subgraph(graph),
            unresolved=tuple(unresolved),
            unresolved_hints=hint_unresolved(graph, unresolved, base=path),
        )

    reachable = _reachable_from(graph, resolved, depth, direction)
    sub = graph.subgraph(reachable).copy()
    _carry_graph_meta(graph, sub)
    return _graph_payload_from(
        sub,
        unresolved=tuple(unresolved),
        unresolved_hints=hint_unresolved(graph, unresolved, base=path),
        with_names=include_names,
    )


def require_since_alone(mode: str, files: list[str] | None) -> None:
    """Refuse `since` beside `files`, or outside `mode='affected'`, naming the conflict."""
    if mode != "affected":
        raise ValueError(f"since needs mode='affected'; got mode={mode!r}")
    if files:
        raise ValueError("since reads the changed files from git; do not pass files with it")


# The mode each single-mode argument of `archy_impact` belongs to.
_ARGUMENT_MODE = {
    "max_chains": "blast",
    "max_impacted": "blast",
    "co_change": "blast",
    "depth": "affected",
    "test_filter": "affected",
}


def require_mode_arguments(mode: str, changed: Mapping[str, bool]) -> None:
    """Refuse an argument set away from its default that `mode` would ignore (#1564)."""
    for name, is_set in changed.items():
        needs = _ARGUMENT_MODE[name]
        if is_set and mode != needs:
            raise ValueError(f"{name} needs mode={needs!r}; got mode={mode!r}")


def _require_files(files: list[Path]) -> None:
    if not files:
        raise ValueError("pass at least one file (got files=[])")


def _require_at_least_one(name: str, value: int) -> None:
    if value < 1:
        raise ValueError(f"{name} must be >= 1; got {value}")


def _validate_direction_depth(direction: str, depth: int) -> None:
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be 'in', 'out', or 'both'; got {direction!r}")
    if depth < 0:
        raise ValueError(f"depth must be >= 0; got {depth}")


def _ego_nodes(graph, seeds, depth: int) -> set[str]:
    import networkx as nx

    found: set[str] = set()
    for seed in seeds:
        found |= set(nx.ego_graph(graph, seed, radius=depth).nodes())
    return found


def _reachable_from(graph, resolved, depth: int, direction: str) -> set[str]:
    reachable: set[str] = set(resolved)
    if direction in ("out", "both"):
        reachable |= _ego_nodes(graph, resolved, depth)
    if direction in ("in", "both"):
        reachable |= _ego_nodes(graph.reverse(copy=False), resolved, depth)
    return reachable


def _pagerank(graph, *, damping: float = 0.85, iterations: int = 50, tol: float = 1e-6) -> dict:
    # NetworkX 3.x's pagerank requires numpy/scipy. archy stays dependency-light,
    # so we hand-roll the power iteration. Identical formulation to the standard
    # damped random-walk PageRank with dangling-node redistribution.
    # A filtered view can iterate in hash order. Fix the order of floating-point sums.
    nodes = sorted(graph.nodes())
    n = len(nodes)
    if n == 0:
        return {}
    out_degree = {v: graph.out_degree(v) for v in nodes}
    pr = dict.fromkeys(nodes, 1.0 / n)
    for _ in range(iterations):
        new_pr = _pagerank_step(graph, pr, out_degree, damping)
        if sum(abs(new_pr[v] - pr[v]) for v in nodes) < tol:
            return new_pr
        pr = new_pr
    return pr


def _pagerank_step(graph, pr: dict, out_degree: dict, damping: float) -> dict:
    """One power-iteration step: teleport, redistributed dangling mass, then each
    node's damped share along its out-edges."""
    n = len(pr)
    teleport = (1.0 - damping) / n
    dangling_mass = damping * sum(pr[v] for v in pr if out_degree[v] == 0) / n
    new_pr = {v: teleport + dangling_mass for v in pr}
    for u in pr:
        if out_degree[u]:
            share = damping * pr[u] / out_degree[u]
            for v in graph.successors(u):
                new_pr[v] += share
    return new_pr


class _InternalMetrics(BaseModel):
    """Per-module metrics attached to the internal summary rankings."""

    model_config = ConfigDict(frozen=True)

    instability: dict[str, float]
    propagation_cost: dict[str, float]
    edit_risk: dict[str, float]


def _summary_entries(
    pairs: list[tuple[str, float | int]],
    top_n: int,
    metrics: _InternalMetrics | None,
) -> tuple[GraphSummaryEntry, ...]:
    return tuple(
        GraphSummaryEntry(
            module=name,
            value=float(value),
            instability=metrics.instability.get(name) if metrics else None,
            propagation_cost=metrics.propagation_cost.get(name) if metrics else None,
            edit_risk=metrics.edit_risk.get(name) if metrics else None,
        )
        for name, value in pairs[:top_n]
    )


def _external_edge_count(graph, internal_set: set[str]) -> int:
    return sum(1 for u, v in graph.edges() if u in internal_set and v not in internal_set)


def _external_dep_counts(graph, internal_set: set[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for _, v in graph.edges():
        if v not in internal_set and graph.nodes[v].get("external"):
            counts[v] = counts.get(v, 0) + 1
    return counts


def run_graph_summary(path: Path, *, top_n: int) -> GraphSummaryPayload:
    _require_at_least_one("top_n", top_n)

    graph = _load_graph(path, internal_only=False)
    internal = [n for n, d in graph.nodes(data=True) if not d.get("external")]
    internal_set = set(internal)

    internal_view = graph.subgraph(internal)
    coupling_view = without_self_imports(internal_view)
    _, propagation_cost = compute_propagation_cost(internal_view)
    edit_risk = compute_edit_risk(coupling_view)
    metrics = _InternalMetrics(
        instability=compute_instability(coupling_view),
        propagation_cost=propagation_cost,
        edit_risk=edit_risk,
    )

    fan_in = _rank_desc((n, coupling_view.in_degree(n)) for n in internal)
    fan_out = _rank_desc((n, coupling_view.out_degree(n)) for n in internal)
    # Pagerank on the same view the fan-in lists use: a self-import is not a link
    # between two modules, so counting it here ranked a module above a peer that
    # every other measure calls equal (#1599).
    pr_sorted = _rank_desc(_pagerank(coupling_view).items())
    risk_sorted = _rank_desc(edit_risk.items())
    ext_sorted = _rank_desc(_external_dep_counts(graph, internal_set).items())

    return GraphSummaryPayload(
        module_count=len(internal),
        internal_edge_count=internal_view.number_of_edges(),
        external_edge_count=_external_edge_count(graph, internal_set),
        parse_errors=tuple(graph.graph.get("parse_errors", ())),
        unparsed_files=scan_caveats(graph).unparsed_files,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        top_fan_in=_summary_entries(list(fan_in), top_n, metrics),
        top_fan_out=_summary_entries(list(fan_out), top_n, metrics),
        top_pagerank=_summary_entries(list(pr_sorted), top_n, metrics),
        top_edit_risk=_summary_entries(list(risk_sorted), top_n, metrics),
        external_deps=_summary_entries(list(ext_sorted), top_n, None),
    )


def run_graph_dump(
    path: Path,
    *,
    internal_only: bool,
    max_nodes: int,
    include_names: bool = False,
) -> GraphPayload | GraphTooLargePayload:
    _require_at_least_one("max_nodes", max_nodes)
    graph = _load_graph(path, internal_only=internal_only)
    node_count = graph.number_of_nodes()
    if node_count > max_nodes:
        return GraphTooLargePayload(
            error=(
                f"graph has {node_count} nodes (> max_nodes={max_nodes}). "
                "Use archy_graph(focus=[...]) for a local slice or "
                "archy_graph(response_format='summary') for a top-N overview, or "
                "call archy_graph again with a higher max_nodes if you really "
                "want the full dump."
            ),
            node_count=node_count,
            max_nodes=max_nodes,
            unparsed_files=scan_caveats(graph).unparsed_files,
            unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        )
    return _graph_payload_from(graph, with_names=include_names)


NAMES_NEED_EDGES = (
    "include_names adds names to edges, and the summary lists no edges. "
    "Pass focus=[...] or response_format='full' to get them, or drop include_names."
)


def _refuse_unread_graph_arguments(
    *,
    response_format: str,
    focused: bool,
    depth: int,
    direction: str,
    internal_only: bool,
    max_nodes: int,
    top_n: int,
) -> None:
    """Refuse what the focused view, the summary or the dump would not read (#1964)."""
    summary = not focused and response_format == "summary"
    dump = not focused and response_format == "full"
    refuse_unused(
        {"depth": not focused and depth != 2, "direction": not focused and direction != "both"},
        needs="focus=[...]",
    )
    refuse_unused(
        {"internal_only": summary and not internal_only},
        needs="focus=[...] or response_format='full'",
    )
    refuse_unused(
        {"max_nodes": not dump and max_nodes != 500},
        needs="response_format='full' and no focus",
    )
    refuse_unused(
        {"top_n": not summary and top_n != 20}, needs="response_format='summary' and no focus"
    )


def run_graph(
    path: Path,
    *,
    response_format: str,
    focus: list[str] | None = None,
    depth: int = 2,
    direction: str = "both",
    internal_only: bool,
    max_nodes: int,
    top_n: int,
    include_names: bool = False,
) -> GraphSummaryPayload | GraphPayload | GraphTooLargePayload:
    """Route archy_graph between a focused subgraph, the summary, and the dump.

    `focus` (absorbing the old archy_graph_focus) takes precedence: a focused
    neighborhood is already bounded, so response_format/max_nodes/top_n do not apply to
    it. Otherwise summary is the default (top-N overview, identical to the old
    archy_graph_summary) and full is the opt-in dump, guarded by max_nodes.
    include_names adds each edge's names to the focused view and to the dump; the
    summary has no edges to add them to, so asking for them there is refused and
    not passed over in silence (#1811). response_format is validated on every path so
    an invalid value raises even when focus is set, and so do direction, depth,
    max_nodes and top_n: each is checked here whichever path is taken, so a bad
    value never rides along unused (#779). The messages match the ones the inner paths raise.
    """
    _validate_response_format(response_format)
    _validate_direction_depth(direction, depth)
    _require_at_least_one("max_nodes", max_nodes)
    _require_at_least_one("top_n", top_n)
    _refuse_unread_graph_arguments(
        response_format=response_format,
        focused=bool(focus),
        depth=depth,
        direction=direction,
        internal_only=internal_only,
        max_nodes=max_nodes,
        top_n=top_n,
    )
    if focus:
        return run_graph_focus(
            path,
            modules=focus,
            depth=depth,
            direction=direction,
            internal_only=internal_only,
            include_names=include_names,
        )
    if response_format == "summary":
        if include_names:
            raise ValueError(NAMES_NEED_EDGES)
        return run_graph_summary(path, top_n=top_n)
    return run_graph_dump(
        path, internal_only=internal_only, max_nodes=max_nodes, include_names=include_names
    )


def run_dsm(
    path: Path,
    *,
    response_format: str,
    group_by: str,
    weight: str,
    focus: str | None,
    focus_depth: int,
    package: str | None,
    baseline_path: str | None,
) -> DSMSummary | DSM | DSMDiff | DSMTooLargePayload | DSMErrorPayload:
    """Route archy_dsm between the concise summary, the full matrix, and a diff.

    A diff (baseline_path set) is a deliberate, already-compact comparison
    (new_back_edges is the signal), not a dump, so response_format does not
    apply to it. The full matrix is capped at DEFAULT_MAX_DSM_CELLS cells.
    group_by and weight are validated up front too, before the scan, so a typo
    never pays for a full build only to fail on a raw pydantic error (#645).
    """
    _validate_response_format(response_format)
    if focus_depth < 0:
        raise ValueError(f"focus_depth must be >= 0; got {focus_depth}")
    refuse_unused({"focus_depth": focus is None and focus_depth != 1}, needs="focus=<module>")
    _validate_group_by(group_by)
    _validate_weight(weight)
    graph = _load_graph(path, internal_only=False)
    if focus is not None and focus not in graph:
        # A path to the module's file, as `archy_check` and others report it (#1958).
        named, _ = resolve_modules(graph, [focus], project_root=path)
        focus = named[0] if named else focus
    current = build_dsm(
        graph,
        group_by=cast(GroupBy, group_by),
        weight=cast(Weight, weight),
        focus=focus,
        focus_depth=focus_depth,
        package=package,
        suggest=suggest_modules,
    )
    if baseline_path is not None:
        return _dsm_diff_against(path, baseline_path, current)
    if response_format == "summary":
        return summarize_dsm(current)
    return _dsm_capped(current)


def _dsm_diff_against(path: Path, baseline_path: str, current: DSM) -> DSMDiff | DSMErrorPayload:
    try:
        before = read_dsm(resolve_against(path, [Path(baseline_path)])[0])
    except ValueError as exc:
        return DSMErrorPayload(error=str(exc))
    if before is None:
        return DSMErrorPayload(error=f"no DSM snapshot at {baseline_path}")
    return diff_dsm(before, current)


def _dsm_capped(current: DSM) -> DSM | DSMTooLargePayload:
    if len(current.cells) > DEFAULT_MAX_DSM_CELLS:
        return DSMTooLargePayload(
            error=(
                f"DSM has {len(current.cells)} cells (> max_cells="
                f"{DEFAULT_MAX_DSM_CELLS}). Read response_format='summary' for a "
                "compact overview, or narrow with focus=<qualname> or "
                "package=<prefix>."
            ),
            cell_count=len(current.cells),
            max_cells=DEFAULT_MAX_DSM_CELLS,
            unparsed_files=current.unparsed_files,
            unreadable_dirs=current.unreadable_dirs,
        )
    return current


def _empty_subgraph(graph):
    import networkx as nx

    empty: nx.DiGraph = nx.DiGraph()
    _carry_graph_meta(graph, empty)
    return empty


def _carry_graph_meta(source, target) -> None:
    """Copy the two graph attributes a payload reads onto a subgraph built from `source`."""
    target.graph["root"] = source.graph.get("root")
    target.graph["parse_errors"] = source.graph.get("parse_errors", ())
    record_scan_caveats(target, scan_caveats(source))


def _graph_payload_from(
    graph,
    *,
    unresolved: tuple[str, ...] = (),
    unresolved_hints: tuple[UnresolvedHint, ...] = (),
    with_names: bool = False,
) -> GraphPayload:
    data = graph_to_dict(graph)
    nodes = tuple(
        GraphNode(
            id=n["id"],
            external=bool(n.get("external", False)),
            path=n.get("path"),
            is_package=n.get("is_package"),
            opaque_imports=tuple(n.get("opaque_imports", ())),
            instability=n.get("instability"),
            propagation_cost=n.get("propagation_cost"),
            edit_risk=n.get("edit_risk"),
            function_count=n.get("function_count"),
            cc_sum=n.get("cc_sum"),
            cc_max=n.get("cc_max"),
            cc_mean=n.get("cc_mean"),
        )
        for n in data["nodes"]
    )
    edges = tuple(
        GraphEdge(
            source=e["source"],
            target=e["target"],
            is_relative=bool(e.get("is_relative", False)),
            lines=tuple(e.get("lines", ())),
            kinds=tuple(e.get("kinds", ())),
            call_lines=tuple(e.get("call_lines", ())),
            type_checking_only=bool(e.get("type_checking_only", False)),
            deferred=bool(e.get("deferred", False)),
            call_count=e.get("call_count", 0),
            **({"names": e.get("names")} if with_names else {}),
        )
        for e in data["edges"]
    )
    return GraphPayload(
        root=data["root"],
        parse_errors=tuple(data["parse_errors"]),
        unparsed_files=scan_caveats(graph).unparsed_files,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        nodes=nodes,
        edges=edges,
        unresolved=unresolved,
        unresolved_hints=unresolved_hints,
    )


def archy_impact(
    path: ProjectPath,
    files: Files = None,
    mode: Mode = "blast",
    max_chains: MaxChains = DEFAULT_MAX_CHAINS,
    depth: AffectedDepth = None,
    test_filter: TestFilter = None,
    co_change: ImpactCoChange = False,
    since: ImpactSince = None,
    focus_depth: AffectedDepthAlias = None,
    max_impacted: MaxImpacted = DEFAULT_MAX_IMPACTED,
) -> Impact | Affected:
    root = _project_dir(path)
    validate_impact_mode(mode)
    require_alias_bound("focus_depth", focus_depth, 1)
    unread = focus_depth is not None and mode != "affected"
    refuse_unused({"focus_depth": unread}, needs="mode='affected'")
    depth = take_alias(("depth", "focus_depth"), depth, focus_depth, None)
    require_mode_arguments(
        mode,
        {
            "max_chains": max_chains != DEFAULT_MAX_CHAINS,
            "max_impacted": max_impacted != DEFAULT_MAX_IMPACTED,
            "co_change": co_change,
            "depth": depth is not None,
            "test_filter": test_filter is not None,
        },
    )
    if since is not None:
        require_since_alone(mode, files)
        return run_affected_since(root, since=since, depth=depth, test_filter=test_filter)
    if max_impacted == 0:
        raise ValueError("max_impacted must be negative (for all) or positive (for a limit); got 0")
    resolved = [Path(f) for f in files or []]
    if mode == "affected":
        return run_affected(
            root,
            files=resolved,
            depth=depth,
            test_filter=test_filter,
        )
    result = run_impact(root, files=resolved, max_chains=max_chains, co_change=co_change)
    return result.shortened(max_impacted)


def archy_graph(
    path: ProjectPath,
    response_format: ResponseFormat = "summary",
    focus: Focus = None,
    depth: Depth = 2,
    direction: Direction = "both",
    internal_only: GraphInternalOnly = True,
    max_nodes: MaxNodes = 500,
    top_n: TopN = 20,
    include_names: IncludeNames = False,
    focus_depth: FocusDepthAlias = None,
) -> GraphSummaryPayload | GraphPayload | GraphTooLargePayload:
    require_alias_bound("focus_depth", focus_depth, 0)
    unread = focus_depth not in (None, 2) and not focus
    refuse_unused({"focus_depth": unread}, needs="focus=[...]")
    depth = take_alias(("depth", "focus_depth"), depth, focus_depth, 2)
    return run_graph(
        _project_dir(path),
        response_format=response_format,
        focus=focus,
        depth=depth,
        direction=direction,
        internal_only=internal_only,
        max_nodes=max_nodes,
        top_n=top_n,
        include_names=include_names,
    )


def _one_focus(focus: str | list[str] | None) -> str | None:
    """`focus`, also taken as the one-item list `archy_graph` takes (#1966)."""
    if not isinstance(focus, list):
        return focus
    if len(focus) != 1:
        raise ValueError(f"focus takes one module here; got {len(focus)}")
    return focus[0]


def archy_dsm(
    path: ProjectPath,
    response_format: ResponseFormat = "summary",
    group_by: Grouping = "community",
    weight: CellWeight = "imports",
    focus: DsmFocus = None,
    focus_depth: FocusDepth = 1,
    package: Package = None,
    baseline_path: DsmBaseline = None,
    baseline: BaselinePathAlias = None,
    depth: DepthAlias = None,
) -> DSMSummary | DSM | DSMDiff | DSMTooLargePayload | DSMErrorPayload:
    root = _project_dir(path)
    if baseline is not None:
        _inside_project(root, baseline, "baseline")
    baseline_path = take_alias(("baseline_path", "baseline"), baseline_path, baseline, None)
    require_alias_bound("depth", depth, 0)
    refuse_unused({"depth": depth not in (None, 1) and focus is None}, needs="focus=<module>")
    focus_depth = take_alias(("focus_depth", "depth"), focus_depth, depth, 1)
    if baseline_path is not None:
        _inside_project(root, baseline_path, "baseline_path")
    report = run_dsm(
        root,
        response_format=response_format,
        group_by=group_by,
        weight=weight,
        focus=_one_focus(focus),
        focus_depth=focus_depth,
        package=package,
        baseline_path=baseline_path,
    )
    return report.shortened() if isinstance(report, DSMSummary) else report

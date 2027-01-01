"""Counterfactual pre-edit consequence check (`archy_simulate`).

Given the current import graph plus a proposed *edge delta* (imports to add,
imports to remove between existing modules), return the structural consequence
**before any file is written**: new/resolved cycles, new topological back-edges,
new layer/SDP violations, per-axis score delta, and the change in blast radius.
No files are touched.

This is almost entirely *composition*: the delta is applied to an in-memory copy
of the graph, then the existing snapshot/diff/DSM/propagation machinery runs
against that hypothetical graph. The only new logic is resolving + applying the
delta and packaging the result. See `docs/SPEC_SIMULATE.md`.

Why a synthetic edge with `lines=()` is safe (the validation oracle in the spec
depends on it): cycle identity is `frozenset(modules)`, violation identity is
`(from_layer, to_layer, source, target)`, and the DSM gives every import edge a
constant weight of 1.0. None of those read `lines`, so the simulated and real
graphs agree on every field the report compares.

archy:owns        EdgeSpec, SimulateOptions, find_simulate, find_simulate_with_moves
archy:mirrored-by SimulateOptions -> archy.cli_history, archy.mcp_runs_diff,
                  bench.simulate_moves, find_simulate_with_moves -> archy.cli_history,
                  archy.mcp_runs_diff, bench.simulate_moves
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field

from archy.diff import DiffReport, compute_diff, score_delta, take_snapshot
from archy.diff_models import (
    DiffSummary,
)
from archy.diff_summary import summarize_diff
from archy.dsm import build_dsm
from archy.dsm_diff import diff_dsm
from archy.graph_assemble import internal_subgraph
from archy.graph_hints import hint_unresolved, resolve_modules
from archy.graph_models import Module
from archy.layers_config import load_config
from archy.parse_models import ParseResult
from archy.reach import compute_propagation_cost
from archy.scan_caveats import scan_caveats
from archy.score import Score
from archy.simulate_models import AppliedDelta, EdgeRef, PropagationDelta, SimulateReport
from archy.simulate_move import carry_layers, move_graph
from archy.simulate_rewrite import AppliedMove, Rename
from archy.simulate_why import Change, UnmovedAxis, explain_unmoved


class EdgeSpec(BaseModel):
    """An edge in the proposed delta, as the caller names it (pre-resolution).

    `from` / `to` are module qualnames or file paths. `from` is a Python
    keyword, so the field is `from_` with the wire alias `from`.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    from_: str = Field(alias="from")
    to: str

    def as_pair(self) -> tuple[str, str]:
        return (self.from_, self.to)


class _Start(BaseModel):
    """The graphs the edge delta applies to, and the moves already made to them."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    graph: nx.DiGraph
    reach: nx.DiGraph | None
    moves: tuple[AppliedMove, ...] = ()


def _after_moves(before: _Start, moves: list[tuple[str, str]], options: SimulateOptions) -> _Start:
    if options.project_root is None:
        raise ValueError("a move needs the project root")
    full, applied = move_graph(before.graph, moves, options.project_root, parsed=options.parsed)
    reach = None if before.reach is None else full
    return _Start(graph=internal_subgraph(full), reach=reach, moves=applied)


class _Delta(BaseModel):
    """The edge specs as the caller gave them."""

    model_config = ConfigDict(frozen=True)

    add: tuple[tuple[str, str], ...]
    remove: tuple[tuple[str, str], ...]
    project_root: Path | None


class _Inputs(BaseModel):
    """What both snapshots are taken with."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    config_path: Path | None
    before_score: Score | None


def find_simulate(
    graph: nx.DiGraph,
    *,
    add: list[tuple[str, str]],
    remove: list[tuple[str, str]],
    config_path: Path | None = None,
    project_root: Path | None = None,
    reach_graph: nx.DiGraph | None = None,
    before_score: Score | None = None,
) -> SimulateReport:
    """Apply `add`/`remove` edge specs to a copy of `graph` and report the diff.

    `add` / `remove` are `(source, target)` pairs of qualnames or file paths.
    `graph` should be the internal-only graph (the same one `archy_diff` uses),
    so the result is directly comparable to a post-edit diff.

    `reach_graph` is that same project graph WITH external nodes, needed only by
    required-reach rules whose `must_reach` names an external package (see
    `diff.take_snapshot`). The simulated delta is applied to it too, so removing
    an edge is evaluated against the same hypothetical. Omitting it degrades
    exactly one case -- external-target rules read as dead on both sides, so
    they produce no false regression, only a missed one.

    An empty delta (no ``add`` and no ``remove``) is refused: coverage
    ``complete`` with overall +0.000 would otherwise read as "this edit is
    free" when nothing was asked (#661).
    """
    before = _Start(graph=graph, reach=reach_graph)
    delta = _Delta(add=tuple(add), remove=tuple(remove), project_root=project_root)
    inputs = _Inputs(config_path=config_path, before_score=before_score)
    return _report(before, before, delta, inputs)


class SimulateOptions(BaseModel):
    """`find_simulate`'s keyword arguments, for the call that moves modules first."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    add: tuple[tuple[str, str], ...] = ()
    remove: tuple[tuple[str, str], ...] = ()
    config_path: Path | None = None
    project_root: Path | None = None
    reach_graph: nx.DiGraph | None = None
    before_score: Score | None = None
    parsed: tuple[tuple[Module, ...], dict[str, ParseResult]] | None = Field(
        default=None, exclude=True, repr=False
    )


def find_simulate_with_moves(
    graph: nx.DiGraph, moves: list[tuple[str, str]], options: SimulateOptions
) -> SimulateReport:
    """`find_simulate` after moving modules.

    `moves` are `(source module or path, new module name)` pairs, applied first
    and in order. They need `options.project_root`, and reuse its scan when supplied;
    nothing is written. `add` / `remove` then name modules as they are after the
    moves. A move that matches nothing or cannot exist raises `MoveRefused`.
    """
    before = _Start(graph=graph, reach=options.reach_graph)
    delta = _Delta(add=options.add, remove=options.remove, project_root=options.project_root)
    start = _after_moves(before, moves, options) if moves else before
    inputs = _Inputs(config_path=options.config_path, before_score=options.before_score)
    # Release the CLI's per-file parses before computing the two snapshots.
    del options
    return _report(before, start, delta, inputs)


def _renamed_by(moves: tuple[AppliedMove, ...]) -> Callable[[str], str]:
    """A module's name after every move, applied in order."""
    renames = [Rename(source=move.source, target=move.target) for move in moves]

    def renamed(name: str) -> str:
        for rename in renames:
            name = rename.apply(name)
        return name

    return renamed


def _under_new_names(graph: nx.DiGraph, moves: tuple[AppliedMove, ...]) -> nx.DiGraph:
    """`graph` with each module called what the moves call it.

    An import between two modules is then the same import after a rename, and
    not a new one that closes a cycle (#1818).
    """
    if not moves:
        return graph
    renamed = _renamed_by(moves)
    return nx.relabel_nodes(graph, {name: renamed(name) for name in graph})


def _report(base: _Start, start: _Start, delta: _Delta, inputs: _Inputs) -> SimulateReport:
    """The diff from `base` to `start` with `delta` applied."""
    graph, reach_graph = base.graph, base.reach
    if not any((delta.add, delta.remove, start.moves)):
        raise ValueError("pass at least one add or remove edge, or a move")
    applied = _resolve_delta(
        start.graph, add=list(delta.add), remove=list(delta.remove), project_root=delta.project_root
    )
    applied = applied.model_copy(update={"moves": start.moves})
    config_path, before_score = inputs.config_path, inputs.before_score
    after_config = None
    if start.moves and config_path is not None:
        after_config, moves = carry_layers(
            load_config(config_path, scan_root=delta.project_root), start.moves
        )
        applied = applied.model_copy(update={"moves": moves})
    hypo = _apply_delta(start.graph, applied)
    hypo_reach = None if start.reach is None else _apply_delta(start.reach, applied)

    # Neither snapshot leaves this function and `score_delta` has no
    # call-weighted field, so that diagnostic is not computed (#813).
    # `before_score` is the unchanged graph's score when a caller already has it
    # (#814); it differs from this call's only in the call-weighted diagnostic.
    before = take_snapshot(
        graph,
        config_path=config_path,
        scan_root=delta.project_root,
        reach_graph=reach_graph,
        call_weighted=False,
        score=before_score,
    )
    after = take_snapshot(
        hypo,
        config_path=config_path,
        scan_root=delta.project_root,
        reach_graph=hypo_reach,
        call_weighted=False,
        config=after_config,
    )
    report = compute_diff(before, after, hypothetical=True, renamed=_renamed_by(start.moves))
    summary = _simulation_summary(report, hypo, applied)

    prop_before = compute_propagation_cost(graph)[0]
    prop_after = compute_propagation_cost(hypo)[0]

    return SimulateReport(
        unparsed_files=scan_caveats(graph).unparsed_files,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        applied=applied,
        # Both sides are live captures, so both have a score; `report`'s own
        # delta is optional only because a findings-only baseline has none.
        score_delta=score_delta(before.score, after.score),
        cycles=report.cycles,
        violations=report.violations,
        sdp_violations=report.sdp_violations,
        sdp_enabled=bool(report.sdp_enabled),
        required_violations=report.required_violations,
        new_back_edges=_new_back_edges(_under_new_names(graph, start.moves), hypo),
        propagation_cost=PropagationDelta(
            before=prop_before,
            after=prop_after,
            delta=prop_after - prop_before,
        ),
        unmoved_axes=_unmoved_axes(graph, hypo, applied, (before.score, after.score)),
        summary=summary,
    )


def _unmoved_axes(
    before: nx.DiGraph, after: nx.DiGraph, applied: AppliedDelta, scores: tuple[Score, Score]
) -> tuple[UnmovedAxis, ...]:
    # The reasons are worked out from edges on one set of modules; a move changes the set.
    if applied.coverage == "none" or applied.moves:
        return ()
    added = [(e.source, e.target) for e in applied.added_edges]
    removed = [(e.source, e.target) for e in applied.removed_edges]
    return explain_unmoved(Change(before, after, added, removed, *scores))


def _apply_delta(target: nx.DiGraph, applied: AppliedDelta) -> nx.DiGraph:
    """A copy of `target` with the resolved edges added and removed."""
    out = target.copy()
    for edge in applied.added_edges:
        if not out.has_edge(edge.source, edge.target):
            out.add_edge(edge.source, edge.target, kinds=("import",), lines=())
        else:
            # The edge was only under `if TYPE_CHECKING:` or inside a function; the
            # added import runs at import time (#1585, #1919).
            out[edge.source][edge.target]["type_checking_only"] = False
            out[edge.source][edge.target]["deferred"] = False
    # An edge the graph lacks is ignored.
    out.remove_edges_from((edge.source, edge.target) for edge in applied.removed_edges)
    return out


def _simulation_summary(report: DiffReport, hypo: nx.DiGraph, applied: AppliedDelta) -> DiffSummary:
    summary = summarize_diff(report, hypo, hypothetical=True)
    if applied.coverage != "none":
        return summary
    # The graph is unchanged, so "overall +0.000" would read as "this edit is
    # free" on CLI JSON and MCP, where only the text renderer special-cased it.
    return summary.model_copy(update={"headline": applied.nothing_simulated_headline()})


def _resolve_delta(
    graph: nx.DiGraph,
    *,
    add: list[tuple[str, str]],
    remove: list[tuple[str, str]],
    project_root: Path | None,
) -> AppliedDelta:
    """Resolve raw endpoint strings to graph nodes and classify each spec.

    An edge whose endpoint matches no internal module is `unresolved`; an
    `add` of an existing edge or a `remove` of a missing edge is a no-op. An
    `add` over an edge made only under `if TYPE_CHECKING:` or only inside a
    function is not one.
    Only genuinely applicable specs land in `added_edges` / `removed_edges`.

    Resolved pairs and unresolved endpoint names are both de-duplicated
    (order-preserving), and a pair that appears in both `add` and `remove`
    cancels (recorded in `rejected`, applied to neither). This keeps the echoed
    `AppliedDelta` consistent with the sequential apply and, critically, stops a
    repeated `remove` from calling `remove_edge` twice (which would raise).

    Self-loops are not rejected: archy's resolver does produce module-imports-
    itself edges (e.g. `from . import box as box` in rich's box.py), so a
    self-edge can genuinely exist; adding or removing one must be simulable.
    """

    add_pairs, add_unres, add_skipped = _resolve_pairs(graph, "add", add, project_root)
    remove_pairs, rem_unres, rem_skipped = _resolve_pairs(graph, "remove", remove, project_root)
    rejected: list[str] = []
    # De-duplicate unresolved names (order-preserving) the same way pairs are:
    # a name that fails to resolve across several specs is one failed endpoint,
    # not several, so the echoed report should list it once.
    unresolved = list(dict.fromkeys(add_unres + rem_unres))

    # A pair in both add and remove cancels: applying both would be a no-op, and
    # the report should not claim it was added or removed.
    conflicts = set(add_pairs) & set(remove_pairs)
    for src, dst in sorted(conflicts):
        rejected.append(f"{src} -> {dst} (both add and remove)")
    add_pairs = [p for p in add_pairs if p not in conflicts]
    remove_pairs = [p for p in remove_pairs if p not in conflicts]

    existing = set(graph.edges())
    at_runtime = {
        (u, v)
        for u, v in existing
        if not (graph[u][v].get("type_checking_only") or graph[u][v].get("deferred"))
    }
    no_op_adds, added = _split_by_presence(add_pairs, at_runtime)
    removed, no_op_removes = _split_by_presence(remove_pairs, existing)

    return AppliedDelta(
        added_edges=added,
        removed_edges=removed,
        unresolved=tuple(unresolved),
        no_op_adds=no_op_adds,
        no_op_removes=no_op_removes,
        rejected=tuple(rejected),
        skipped=tuple(dict.fromkeys(add_skipped + rem_skipped)),
        unresolved_hints=hint_unresolved(graph, unresolved, base=project_root),
    )


def _resolve_pairs(
    graph: nx.DiGraph, op: str, specs: list[tuple[str, str]], project_root: Path | None
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """The de-duplicated resolved pairs, the unresolved names and the skipped specs."""
    pairs: list[tuple[str, str]] = []
    unresolved: list[str] = []
    skipped: list[str] = []
    for src_raw, dst_raw in specs:
        src = _resolve_one(graph, src_raw, project_root)
        dst = _resolve_one(graph, dst_raw, project_root)
        if src is None or dst is None:
            unresolved.extend(raw for raw, hit in ((src_raw, src), (dst_raw, dst)) if hit is None)
            skipped.append(f"{op} {src_raw} -> {dst_raw}")
        else:
            pairs.append((src, dst))
    return list(dict.fromkeys(pairs)), unresolved, skipped


def _resolve_one(graph: nx.DiGraph, ref: str, project_root: Path | None) -> str | None:
    res, _ = resolve_modules(graph, [ref], project_root=project_root)
    return res[0] if res else None


def _split_by_presence(
    pairs: list[tuple[str, str]], existing: set[tuple[str, str]]
) -> tuple[tuple[EdgeRef, ...], tuple[EdgeRef, ...]]:
    """`pairs` as refs, split into those the graph already has and those it lacks."""
    present: list[EdgeRef] = []
    absent: list[EdgeRef] = []
    for src, dst in pairs:
        ref = EdgeRef(source=src, target=dst)
        (present if (src, dst) in existing else absent).append(ref)
    return tuple(present), tuple(absent)


def _new_back_edges(before: nx.DiGraph, after: nx.DiGraph) -> tuple[EdgeRef, ...]:
    """Added edges that close a cycle, as `source -> target` names.

    `DSMDiff.new_back_edges` are positional `(row, col)` cells into the after-DSM
    ordering; an agent needs names, so translate them here.
    """
    before_dsm = build_dsm(before, group_by="topological")
    after_dsm = build_dsm(after, group_by="topological")
    diff = diff_dsm(before_dsm, after_dsm)
    ordering = after_dsm.ordering
    return tuple(
        EdgeRef(source=ordering[cell.row], target=ordering[cell.col])
        for cell in diff.new_back_edges
    )

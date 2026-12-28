"""The snapshot and simulate tool functions, and the work behind them, diff and trend.

archy:owns        apply_strict_smells, archy_simulate, archy_snapshot, run_diff,
                  run_simulate, run_snapshot, run_trend
archy:mirrored-by apply_strict_smells -> archy.mcp_runs, archy.mcp_runs_check,
                  run_diff -> archy.mcp_runs, archy.mcp_runs_check,
                  run_trend -> archy.mcp_runs, archy.mcp_runs_check
"""

from __future__ import annotations

import warnings
from pathlib import (
    Path,
)
from typing import NamedTuple

import networkx as nx

from archy.cycles import (
    Cycle,
)
from archy.depth_chain import find_depth_chain
from archy.diff import (
    DiffReport,
    Snapshot,
    compute_diff,
    create_baseline_command,
    default_baseline_path,
    missing_baseline_hint,
    read_snapshot,
    strict_baseline_problem,
    strict_verdict,
    take_snapshot,
    write_snapshot,
)
from archy.diff_models import depth_moved
from archy.diff_since import (
    baseline_at_ref,
)
from archy.diff_summary import (
    summarize_diff,
)
from archy.gitlog import argument_message
from archy.history import read_with_skipped
from archy.layers import (
    discover_config,
    load_config,
)
from archy.layers_config import health_rules
from archy.mcp_payloads import (
    BriefLayer,
    DiffErrorPayload,
    ForbiddenEdge,
    InvariantBrief,
    LoadBearingModule,
    RequiredReach,
    SnapshotPayload,
    TrendRow,
    TrendRowInputs,
    TrendRowScore,
)
from archy.mcp_runs_core import (
    _load_graph_pair,
    _load_graph_pair_and_known_score,
    _load_scored_pair,
    _rank_desc,
    score_components,
)
from archy.mcp_tools_common import _project_dir
from archy.risk import (
    compute_edit_risk,
)
from archy.scan_config import (
    graph_kwargs,
)
from archy.score import (
    Score,
)
from archy.simulate import (
    EdgeSpec,
    SimulateOptions,
    SimulateReport,
    find_simulate_with_moves,
)
from archy.since_change import since_change
from archy.smell_diff import (
    measured_for,
    with_smells,
)
from archy.stale_baseline import with_stale_baseline
from archy.strict_smells import with_smell_findings

_BRIEF_LOAD_BEARING_N = 5


def _build_invariant_brief(
    graph, config_path: Path | None, score: Score, cycles: tuple[Cycle, ...]
) -> InvariantBrief:
    """Recombine the snapshot's own data into the session-start brief.

    Layers/forbidden edges come from the same archy.yaml `take_snapshot`
    already loaded (so a malformed config has failed before reaching here);
    load-bearing modules are the top `edit_risk` nodes, the same ranking
    `archy_what_to_refactor_next(lens='structural')` reports.
    """
    layers: tuple[BriefLayer, ...] = ()
    forbidden: tuple[ForbiddenEdge, ...] = ()
    required: tuple[RequiredReach, ...] = ()
    if config_path is not None:
        config = load_config(config_path)
        layers = tuple(
            BriefLayer(name=layer.name, patterns=layer.patterns) for layer in config.layers
        )
        forbidden = tuple(
            ForbiddenEdge(from_layer=rule.from_layer, to_layer=rule.to_layer, reason=rule.reason)
            for rule in config.forbid
        )
        required = tuple(
            RequiredReach(
                source=rule.source,
                must_reach=rule.must_reach,
                reason=rule.reason,
                within=rule.within,
            )
            for rule in config.required
        )

    ranked = _rank_desc(compute_edit_risk(graph).items())
    load_bearing = tuple(
        LoadBearingModule(module=name, edit_risk=risk)
        for name, risk in ranked[:_BRIEF_LOAD_BEARING_N]
    )

    return InvariantBrief(
        layers=layers,
        forbidden_edges=forbidden,
        required_reach=required,
        acyclic=not cycles,
        overall=score.overall,
        components=score_components(score),
        load_bearing=load_bearing,
    )


def run_snapshot(path: Path) -> SnapshotPayload:
    graph, full, score = _load_scored_pair(path)
    config_path = discover_config(path)
    snap = take_snapshot(graph, config_path=config_path, reach_graph=full, score=score)
    snap = with_smells(snap, path, graph_kwargs(path))
    target = default_baseline_path(path)
    write_snapshot(snap, target)
    return SnapshotPayload(
        score=snap.score,
        cycles=snap.cycles,
        violations=snap.violations,
        sdp_violations=snap.sdp_violations,
        required_violations=snap.required_violations,
        baseline_path=str(target),
        unparsed_files=snap.unparsed_files,
        invariant_brief=_build_invariant_brief(graph, config_path, snap.score, snap.cycles),
    )


class _Comparison(NamedTuple):
    """What `_compare` measured, and what the `--strict` verdict needs again."""

    report: DiffReport
    baseline: Snapshot
    current: Snapshot
    graph: nx.DiGraph
    config_path: Path | None
    root: Path


def _compare(
    path: Path, baseline: Snapshot, *, at_ref: bool = False, target: Path | None = None
) -> _Comparison:
    """The current tree against `baseline`.

    The one place that fills a diff report's `summary`, scan notes and
    `stale_baseline` (when `target` is the baseline file), so a
    baseline from a file and one from a git ref cannot drift apart on them.
    `run_diff` and `_diff_at_ref` add `strict` themselves.
    """
    graph, full, score = _load_scored_pair(path)
    config_path = discover_config(path)
    current = take_snapshot(graph, config_path=config_path, reach_graph=full, score=score)
    current = measured_for(
        baseline.smells,
        current,
        lambda snap: with_smells(snap, path, graph_kwargs(path), git_visible=at_ref),
        health_rules(path),
    )
    report = compute_diff(baseline, current)
    report = report.model_copy(
        update={
            "summary": summarize_diff(report, graph),
            "depth_chain": find_depth_chain(graph) if depth_moved(report.score_delta) else None,
            "unreadable_dirs": tuple(graph.graph.get("unreadable_dirs", ())),
            "unparsed_files": tuple(graph.graph.get("unparsed_files", ())),
        }
    )
    report = with_stale_baseline(report, baseline, root=path, target=target)
    return _Comparison(report, baseline, current, full, config_path, path)


def _with_strict(compared: _Comparison, *, target: Path | None, label: str) -> DiffReport:
    """The report with the `--strict` verdict for the same comparison."""
    verdict = strict_verdict(
        compared.baseline,
        compared.current,
        graph=compared.graph,
        root=compared.root,
        target=target,
        label=label,
        config_path=compared.config_path,
        location_root=compared.root,
    )
    return compared.report.model_copy(update={"strict": verdict})


def _diff_at_ref(
    path: Path, since: str, *, baseline: str | None, strict: bool
) -> DiffReport | DiffErrorPayload:
    if baseline is not None:
        return DiffErrorPayload(
            error="`since` reads the baseline from git, so it cannot be combined with `baseline`."
        )
    try:
        snapshot = baseline_at_ref(path, since, _load_graph_pair, graph_kwargs)
        # Inside, so a refused `health:` section in today's config is a payload too.
        compared = _compare(path, snapshot, at_ref=True)
    except ValueError as exc:
        return DiffErrorPayload(error=argument_message(exc))
    report = compared.report.model_copy(update={"since_change": since_change(path, since)})
    compared = compared._replace(report=report)
    if not strict:
        return compared.report
    return _with_strict(compared, target=None, label=since)


def _baseline_file(
    path: Path, baseline: str | None, strict: bool
) -> tuple[Snapshot, Path] | DiffErrorPayload:
    """The stored baseline a diff reads, with where it was read, or why there is none."""
    if strict and baseline is None:
        # Same rule as the CLI: `.archy/baseline.json` is what archy_snapshot
        # overwrites, so a strict gate reading it could be grandfathered by the
        # very call the agent is told to make at the start of a task.
        create = create_baseline_command(path, path / "archy-baseline.json")
        return DiffErrorPayload(
            error=(
                "strict=True needs `baseline`: a committed file such as "
                f"archy-baseline.json, created with `{create}`. It never reads "
                ".archy/baseline.json, which archy_snapshot overwrites."
            )
        )
    target = default_baseline_path(path) if baseline is None else path / baseline
    if strict and (
        problem := strict_baseline_problem(path, target, suggested=path / "archy-baseline.json")
    ):
        return DiffErrorPayload(error=problem)
    try:
        snapshot = read_snapshot(target)
    except ValueError as exc:
        return DiffErrorPayload(error=str(exc))
    if snapshot is not None:
        return snapshot, target
    if baseline is not None:
        # A relative `baseline` resolves against `path` here, unlike the
        # CLI's cwd; say so, or the hint creates a second, drifting file.
        hint = missing_baseline_hint(path, target, committed=True)
        return DiffErrorPayload(error=f"{hint} (`baseline` is resolved relative to `path`.)")
    return DiffErrorPayload(
        error=f"no baseline at {target}; call archy_snapshot first to capture one."
    )


def run_diff(
    path: Path, *, baseline: str | None = None, strict: bool = False, since: str | None = None
) -> DiffReport | DiffErrorPayload:
    if since is not None:
        return _diff_at_ref(path, since, baseline=baseline, strict=strict)
    stored = _baseline_file(path, baseline, strict)
    if isinstance(stored, DiffErrorPayload):
        return stored
    snapshot, target = stored
    compared = _compare(path, snapshot, target=target)
    if not strict:
        return compared.report
    return _with_strict(compared, target=target, label=baseline or str(target))


def apply_strict_smells(
    report: DiffReport | DiffErrorPayload, *, strict: bool
) -> DiffReport | DiffErrorPayload:
    """`report` with each gained smell a `strict` finding (`strict_smells=True`, #1511).

    Refused without `strict`: the smells would have no verdict to join.
    """
    if not strict:
        return DiffErrorPayload(error="`strict_smells` applies to `strict=True`; set both.")
    if isinstance(report, DiffErrorPayload) or report.strict is None:
        return report
    verdict = with_smell_findings(report.strict, report.smells)
    return report.model_copy(update={"strict": verdict})


def run_simulate(
    path: Path,
    *,
    add: list[EdgeSpec],
    remove: list[EdgeSpec],
    move: list[EdgeSpec] | None = None,
) -> SimulateReport:
    graph, full, known = _load_graph_pair_and_known_score(path)
    options = SimulateOptions(
        add=tuple(e.as_pair() for e in add),
        remove=tuple(e.as_pair() for e in remove),
        config_path=discover_config(path),
        project_root=path,
        reach_graph=full,
        before_score=known,
    )
    return find_simulate_with_moves(graph, [e.as_pair() for e in move or []], options)


def run_trend(path: Path, *, last_n: int) -> list[TrendRow]:
    if last_n < 1:
        raise ValueError(f"last_n must be >= 1; got {last_n}")
    history_path = path / ".archy" / "history.jsonl"
    rows, skipped = read_with_skipped(history_path)
    if skipped:
        warnings.warn(
            f"{skipped} unreadable record(s) skipped in {history_path}",
            UserWarning,
            stacklevel=2,
        )
    window = rows[-last_n:]
    return [
        TrendRow(
            timestamp=r.timestamp,
            commit=r.commit,
            branch=r.branch,
            internal_only=r.internal_only,
            archy_version=r.archy_version,
            score=TrendRowScore(
                overall=r.overall,
                modularity=r.modularity,
                acyclicity=r.acyclicity,
                depth=r.depth,
                equality=r.equality,
                complexity=r.complexity,
            ),
            inputs=TrendRowInputs(
                module_count=r.module_count,
                edge_count=r.edge_count,
                cycle_count=r.cycle_count,
                tangle_ratio=r.tangle_ratio,
                max_depth=r.max_depth,
                community_count=r.community_count,
            ),
        )
        for r in window
    ]


def archy_snapshot(path: str) -> SnapshotPayload:
    return run_snapshot(_project_dir(path))


def archy_simulate(
    path: str,
    add: list[EdgeSpec] | None = None,
    remove: list[EdgeSpec] | None = None,
    move: list[EdgeSpec] | None = None,
) -> SimulateReport:
    return run_simulate(_project_dir(path), add=add or [], remove=remove or [], move=move)

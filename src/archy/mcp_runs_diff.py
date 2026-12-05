"""The work behind the snapshot, diff and simulate tools.

archy:owns        run_diff, run_simulate, run_snapshot
archy:mirrored-by run_diff -> archy.mcp_runs, archy.mcp_tools_check,
                  run_simulate -> archy.mcp_runs, archy.mcp_tools_check,
                  run_snapshot -> archy.mcp_runs, archy.mcp_tools_check
"""

from __future__ import annotations

from pathlib import (
    Path,
)

from archy.cycles import (
    Cycle,
)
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
from archy.diff_since import (
    baseline_at_ref,
)
from archy.diff_summary import (
    summarize_diff,
)
from archy.layers import (
    discover_config,
    load_config,
)
from archy.mcp_payloads import (
    BriefLayer,
    DiffErrorPayload,
    ForbiddenEdge,
    InvariantBrief,
    LoadBearingModule,
    RequiredReach,
    SnapshotPayload,
)
from archy.mcp_runs_core import (
    _load_graph_pair,
    _rank_desc,
    score_components,
)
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
    SimulateReport,
    find_simulate,
)
from archy.smell_diff import (
    measured_for,
    with_smells,
)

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
            ForbiddenEdge(from_layer=rule.from_layer, to_layer=rule.to_layer)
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
    graph, full = _load_graph_pair(path)
    config_path = discover_config(path)
    snap = take_snapshot(graph, config_path=config_path, reach_graph=full)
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
        invariant_brief=_build_invariant_brief(graph, config_path, snap.score, snap.cycles),
    )


def _compare(path: Path, baseline: Snapshot, *, at_ref: bool = False):
    """`(report, current, full graph, config_path)`: the current tree against `baseline`.

    The one place that fills a diff report's `summary` and scan notes, so a
    baseline from a file and one from a git ref cannot drift apart on them.
    `run_diff` and `_diff_at_ref` add `strict` themselves.
    """
    graph, full = _load_graph_pair(path)
    config_path = discover_config(path)
    current = take_snapshot(graph, config_path=config_path, reach_graph=full)
    current = measured_for(
        baseline.smells,
        current,
        lambda snap: with_smells(snap, path, graph_kwargs(path), git_visible=at_ref),
    )
    report = compute_diff(baseline, current)
    report = report.model_copy(
        update={
            "summary": summarize_diff(report, graph),
            "unreadable_dirs": tuple(graph.graph.get("unreadable_dirs", ())),
            "unparsed_files": tuple(graph.graph.get("unparsed_files", ())),
        }
    )
    return report, current, full, config_path


def _with_strict(
    report: DiffReport,
    snapshot: Snapshot,
    compared: tuple,
    *,
    path: Path,
    target: Path | None,
    label: str,
) -> DiffReport:
    """`report` with the `--strict` verdict for `compared` (what `_compare` returned)."""
    _, current, graph, config_path = compared
    verdict = strict_verdict(
        snapshot,
        current,
        graph=graph,
        root=path,
        target=target,
        label=label,
        config_path=config_path,
        location_root=path,
    )
    return report.model_copy(update={"strict": verdict})


def _diff_at_ref(
    path: Path, since: str, *, baseline: str | None, strict: bool
) -> DiffReport | DiffErrorPayload:
    if baseline is not None:
        return DiffErrorPayload(
            error="`since` reads the baseline from git, so it cannot be combined with `baseline`."
        )
    try:
        snapshot = baseline_at_ref(path, since, _load_graph_pair, graph_kwargs)
    except ValueError as exc:
        return DiffErrorPayload(error=str(exc))
    compared = _compare(path, snapshot, at_ref=True)
    if not strict:
        return compared[0]
    return _with_strict(compared[0], snapshot, compared, path=path, target=None, label=since)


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
    compared = _compare(path, snapshot)
    if not strict:
        return compared[0]
    return _with_strict(
        compared[0], snapshot, compared, path=path, target=target, label=baseline or str(target)
    )


def run_simulate(path: Path, *, add: list[EdgeSpec], remove: list[EdgeSpec]) -> SimulateReport:
    graph, full = _load_graph_pair(path)
    return find_simulate(
        graph,
        add=[e.as_pair() for e in add],
        remove=[e.as_pair() for e in remove],
        config_path=discover_config(path),
        project_root=path,
        reach_graph=full,
    )

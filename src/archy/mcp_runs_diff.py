"""The snapshot, diff and simulate tool functions, and the work behind them.

archy:owns        apply_strict_smells, archy_diff, archy_simulate, archy_snapshot,
                  run_diff, run_simulate, run_snapshot
"""

from __future__ import annotations

from pathlib import (
    Path,
)
from typing import Annotated

import networkx as nx
from pydantic import BaseModel, ConfigDict, Field

from archy.cycles import (
    Cycle,
    shortened,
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
    ref_remedy,
    strict_baseline_problem,
    strict_verdict,
    take_snapshot,
    write_snapshot,
)
from archy.diff_models import depth_moved
from archy.diff_since import (
    remembered_baseline_at_ref,
)
from archy.diff_summary import (
    summarize_diff,
)
from archy.gitlog import ArgumentRefusal, argument_message, require_commit
from archy.layers_config import discover_config, load_config
from archy.mcp_params import (
    Baseline,
    BaselineAlias,
    DiffSince,
    ProjectPath,
    StrictDiff,
    StrictSmells,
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
    _load_for_move,
    _load_graph_pair,
    _load_graph_pair_and_known_score,
    _load_scored_pair,
    _rank_desc,
    score_components,
    take_alias,
)
from archy.mcp_tools_common import _inside_project, _project_dir
from archy.risk import (
    compute_edit_risk,
)
from archy.scan_caveats import scan_caveats
from archy.scan_config import (
    graph_kwargs,
)
from archy.score import (
    Score,
)
from archy.simulate import (
    EdgeSpec,
    SimulateOptions,
    find_simulate_with_moves,
)
from archy.simulate_models import SimulateReport
from archy.since_change import since_change
from archy.smell_diff import (
    measured_for,
    with_smells,
)
from archy.stale_baseline import with_stale_baseline
from archy.strict_smells import with_smell_findings

_BRIEF_LOAD_BEARING_N = 5


def _build_invariant_brief(
    graph, config_path: Path | None, scan_root: Path, score: Score, cycles: tuple[Cycle, ...]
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
        config = load_config(config_path, scan_root=scan_root)
        layers = tuple(
            BriefLayer(name=layer.name, patterns=layer.patterns, external=layer.external)
            for layer in config.layers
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
    snap = take_snapshot(
        graph, config_path=config_path, scan_root=path, reach_graph=full, score=score
    )
    snap = with_smells(snap, path, graph_kwargs(path))
    target = default_baseline_path(path)
    write_snapshot(snap, target)
    return SnapshotPayload(
        score=snap.score,
        cycles=snap.cycles,
        violations=snap.violations,
        sdp_violations=snap.sdp_violations,
        sdp_enabled=bool(snap.sdp_enabled),
        required_violations=snap.required_violations,
        baseline_path=str(target),
        unparsed_files=snap.unparsed_files,
        unreadable_dirs=scan_caveats(graph).unreadable_dirs,
        invariant_brief=_build_invariant_brief(graph, config_path, path, snap.score, snap.cycles),
    )


class _Comparison(BaseModel):
    """What `_compare` measured, and what the `--strict` verdict needs again."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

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
    current = take_snapshot(
        graph, config_path=config_path, scan_root=path, reach_graph=full, score=score
    )
    current = measured_for(baseline.smells, current, path, git_visible=at_ref)
    report = compute_diff(baseline, current)
    report = report.model_copy(
        update={
            "summary": summarize_diff(report, graph),
            "depth_chain": find_depth_chain(graph) if depth_moved(report.score_delta) else None,
            "unreadable_dirs": scan_caveats(graph).unreadable_dirs,
            "unparsed_files": scan_caveats(graph).unparsed_files,
        }
    )
    report = with_stale_baseline(report, baseline, root=path, target=target)
    return _Comparison(
        report=report,
        baseline=baseline,
        current=current,
        graph=full,
        config_path=config_path,
        root=path,
    )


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


def _no_history_to_compare(path: Path, since: str) -> str | None:
    """Why the project has no commit to compare against, or None if `since` names one.

    Outside git, or before the first commit, is a fact about the project and is
    answered in-band. A ref that is not a commit is the caller's argument, and
    raises ValueError (#1960).
    """
    try:
        require_commit(path, since)
    except ArgumentRefusal as exc:
        return argument_message(exc)
    except ValueError:
        try:
            require_commit(path, "HEAD")
        except ValueError:
            return "the repository has no commit yet, so there is nothing to compare against."
        raise
    return None


def _diff_at_ref(
    path: Path, since: str, *, baseline: str | None, strict: bool
) -> DiffReport | DiffErrorPayload:
    if baseline is not None:
        raise ValueError(
            "`since` reads the baseline from git, so it cannot be combined with `baseline`."
        )
    if unanswerable := _no_history_to_compare(path, since):
        return DiffErrorPayload(error=unanswerable)
    try:
        snapshot = remembered_baseline_at_ref(path, since, _load_graph_pair, graph_kwargs)
        # Inside, so a refused `health:` section in today's config is a payload too.
        compared = _compare(path, snapshot, at_ref=True)
    except ValueError as exc:
        return DiffErrorPayload(error=argument_message(exc))
    report = compared.report.model_copy(update={"since_change": since_change(path, since)})
    compared = compared.model_copy(update={"report": report})
    if not strict:
        return compared.report
    refused = _with_strict(compared, target=None, label=since)
    return _saying_how_to_pick_another_ref(refused, path)


def _saying_how_to_pick_another_ref(report: DiffReport, root: Path) -> DiffReport:
    """`report`, with a refusal's `archy diff --since` recipe as the MCP call."""
    if report.strict is None or report.strict.refused is None:
        return report
    refused = report.strict.refused.replace(
        ref_remedy(root), "archy_diff(strict=true, since=<another ref>)"
    )
    return report.model_copy(
        update={"strict": report.strict.model_copy(update={"refused": refused})}
    )


def _is_committed(root: Path, target: Path) -> bool:
    """Whether `target` is a file other than the one `archy_snapshot` writes."""
    return strict_baseline_problem(root, target, suggested=target) is None


# Creating a committed baseline stays a CLI step for a person (#1963): an agent
# that could rewrite it could grandfather its own finding.
_FOR_A_PERSON = (
    "That command is a CLI step for a person, who commits the file; in a git "
    "repository with a commit, `since` (a ref, `HEAD` for the uncommitted work) "
    "needs no file."
)


def _require_strict_baseline(path: Path, baseline: str | None, target: Path) -> None:
    """Raise unless `target` is a file a strict gate may read."""
    suggested = path / "archy-baseline.json"
    if baseline is None:
        # Same rule as the CLI: `.archy/baseline.json` is what archy_snapshot
        # overwrites, so a strict gate reading it could be grandfathered by the
        # very call the agent is told to make at the start of a task.
        raise ValueError(
            "strict=True needs `baseline`: a committed file such as "
            f"archy-baseline.json, created with `{create_baseline_command(path, suggested)}`. "
            "It never reads .archy/baseline.json, which archy_snapshot overwrites. "
            f"{_FOR_A_PERSON}"
        )
    if problem := strict_baseline_problem(path, target, suggested=suggested):
        raise ValueError(f"{problem} {_FOR_A_PERSON}")


def _baseline_file(
    path: Path, baseline: str | None, strict: bool
) -> tuple[Snapshot, Path] | DiffErrorPayload:
    """The stored baseline a diff reads, with where it was read, or why there is none.

    Raises ValueError when the arguments themselves are wrong (#1960).
    """
    target = default_baseline_path(path) if baseline is None else path / baseline
    if strict:
        _require_strict_baseline(path, baseline, target)
    try:
        snapshot = read_snapshot(target)
    except ValueError as exc:
        said = _for_mcp(str(exc), committed=_is_committed(path, target))
        return DiffErrorPayload(error=said or str(exc))
    if snapshot is not None:
        return snapshot, target
    if baseline is not None:
        # A relative `baseline` resolves against `path` here, unlike the
        # CLI's cwd; say so, or the hint creates a second, drifting file.
        hint = missing_baseline_hint(path, target, committed=True)
        return DiffErrorPayload(
            error=f"{hint} (`baseline` is resolved relative to `path`.) {_FOR_A_PERSON}"
        )
    return DiffErrorPayload(
        error=f"no baseline at {target}; call archy_snapshot first to capture one."
    )


def _for_mcp(text: str | None, *, committed: bool) -> str | None:
    """`text`, with any `archy snapshot` it quotes made something the caller can act on.

    A committed baseline is a person's to rewrite; the default snapshot is the
    one `archy_snapshot` writes.
    """
    if text is None or "`archy snapshot" not in text:
        return text
    if committed:
        # On its own line, so a copied command does not pick up the words after it.
        return f"{text}\n{_FOR_A_PERSON}"
    return text.replace("`archy snapshot`", "`archy_snapshot`")


def _noted_once(report: DiffReport | DiffErrorPayload) -> DiffReport | DiffErrorPayload:
    """`report`, without the second person's note `strict.reason` would otherwise repeat.

    `smells_unchecked` is copied from `smells.not_compared`, note and all, and
    `reason` joins it to a `rules_hint` that already carries one.
    """
    strict = report.strict if isinstance(report, DiffReport) else None
    if strict is None:
        return report
    unchecked = strict.smells_unchecked or ""
    if _FOR_A_PERSON not in unchecked:
        return report
    if _FOR_A_PERSON not in (strict.rules_hint or ""):
        return report
    trimmed = unchecked.replace(f"\n{_FOR_A_PERSON}", "")
    return report.model_copy(
        update={"strict": strict.model_copy(update={"smells_unchecked": trimmed})}
    )


def _saying_who_runs_it(report: DiffReport, *, committed: bool) -> DiffReport:
    """`report`, with every baseline command it quotes put in the caller's terms."""
    changed: dict[str, object] = {}
    if stale := report.stale_baseline:
        who = _FOR_A_PERSON if committed else "Calling `archy_snapshot` rewrites that file."
        note = f"{stale.note}\n{who}"
        changed["stale_baseline"] = stale.model_copy(update={"note": note})
    if smells := report.smells:
        why = _for_mcp(smells.not_compared, committed=committed)
        changed["smells"] = smells.model_copy(update={"not_compared": why})
    if strict := report.strict:
        marked = {
            name: _for_mcp(getattr(strict, name), committed=committed)
            for name in ("refused", "rules_hint")
        }
        changed["strict"] = strict.model_copy(update=marked)
    return report.model_copy(update=changed)


def run_diff(
    path: Path, *, baseline: str | None = None, strict: bool = False, since: str | None = None
) -> DiffReport | DiffErrorPayload:
    if baseline == "":
        raise ValueError("`baseline` is empty; name a baseline file, or leave it out.")
    if since is not None:
        return _diff_at_ref(path, since, baseline=baseline, strict=strict)
    stored = _baseline_file(path, baseline, strict)
    if isinstance(stored, DiffErrorPayload):
        return stored
    snapshot, target = stored
    compared = _compare(path, snapshot, target=target)
    report = (
        _with_strict(compared, target=target, label=baseline or str(target))
        if strict
        else compared.report
    )
    return _saying_who_runs_it(report, committed=_is_committed(path, target))


def apply_strict_smells(
    report: DiffReport | DiffErrorPayload, *, strict: bool
) -> DiffReport | DiffErrorPayload:
    """`report` with each gained smell a `strict` finding (`strict_smells=True`, #1511).

    Refused without `strict`: the smells would have no verdict to join.
    """
    if not strict:
        raise ValueError("`strict_smells` applies to `strict=True`; set both.")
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
    parsed = None
    if move:
        # A move rewrites imports in the parse results, which the graph alone loses.
        graph, full, known, parsed = _load_for_move(path)
    else:
        graph, full, known = _load_graph_pair_and_known_score(path)
    options = SimulateOptions(
        add=tuple(e.as_pair() for e in add),
        remove=tuple(e.as_pair() for e in remove),
        config_path=discover_config(path),
        project_root=path,
        reach_graph=full,
        before_score=known,
        parsed=parsed,
    )
    return find_simulate_with_moves(graph, [e.as_pair() for e in move or []], options)


def _with_short_lists(report: DiffReport | DiffErrorPayload) -> DiffReport | DiffErrorPayload:
    if isinstance(report, DiffErrorPayload):
        return report
    return report.model_copy(
        update={
            "cycles": report.cycles.shortened(),
            "strict": None if report.strict is None else report.strict.shortened(),
            "summary": None if report.summary is None else report.summary.shortened(),
            "depth_chain": None if report.depth_chain is None else report.depth_chain.shortened(),
        }
    )


def archy_diff(
    path: ProjectPath,
    baseline: Baseline = None,
    strict: StrictDiff = False,
    since: DiffSince = None,
    strict_smells: StrictSmells = False,
    baseline_path: BaselineAlias = None,
) -> DiffReport | DiffErrorPayload:
    root = _project_dir(path)
    if baseline_path is not None:
        _inside_project(root, baseline_path, "baseline_path")
    baseline = take_alias(("baseline", "baseline_path"), baseline, baseline_path, None)
    if baseline is not None:
        _inside_project(root, baseline, "baseline")
    report = run_diff(root, baseline=baseline, strict=strict, since=since)
    if strict_smells:
        report = _noted_once(apply_strict_smells(report, strict=strict))
    return _with_short_lists(report)


def archy_snapshot(path: ProjectPath) -> SnapshotPayload:
    saved = run_snapshot(_project_dir(path))
    return saved.model_copy(update={"cycles": tuple(map(shortened, saved.cycles))})


def archy_simulate(
    path: ProjectPath,
    add: Annotated[list[EdgeSpec] | None, Field(description="Imports to add.")] = None,
    remove: Annotated[list[EdgeSpec] | None, Field(description="Imports to remove.")] = None,
    move: Annotated[
        list[EdgeSpec] | None,
        Field(description="Renames: `from` the module, `to` its new name."),
    ] = None,
) -> SimulateReport:
    report = run_simulate(_project_dir(path), add=add or [], remove=remove or [], move=move)
    return report.model_copy(
        update={"cycles": report.cycles.shortened(), "summary": report.summary.shortened()}
    )

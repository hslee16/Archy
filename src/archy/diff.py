"""Snapshot + diff of archy's analysis surface for the agent feedback loop.

A "snapshot" captures the score, cycle list, and layer-violation list at
a point in time. `compute_diff` then compares two snapshots and reports
deltas: which cycles or violations appeared, which got resolved, and how
each score component moved. This is the missing primitive that turns
the score from a number into something an agent can act on between
edits.

Snapshots live in `.archy/baseline.json` by default (one per project,
overwritten each capture). Sentrux uses an in-process `session_start`
baseline; archy uses a file so the loop can survive process restarts
and so the baseline shape is the same one the CLI emits.

archy:owns        CapturedSnapshot, DiffReport, Snapshot, StaleBaseline, compute_diff,
                  create_baseline_command, default_baseline_path,
                  missing_baseline_hint, read_snapshot, ref_remedy, score_delta,
                  snapshot_to_dict, strict_baseline_problem, strict_verdict,
                  take_snapshot, write_snapshot
archy:mirrored-by CapturedSnapshot -> archy.cli_history, archy.cli_render_history,
                  archy.score_compare, Snapshot -> archy.cli_history, archy.diff_since,
                  archy.mcp_runs_diff, archy.score_compare, archy.stale_baseline,
                  create_baseline_command -> archy.cli_history, archy.mcp_runs_diff,
                  default_baseline_path -> archy.cli_history, archy.mcp_runs_diff,
                  missing_baseline_hint -> archy.cli_history, archy.mcp_runs_diff,
                  read_snapshot -> archy.cli_history, archy.mcp_runs_diff,
                  strict_baseline_problem -> archy.cli_history, archy.mcp_runs_diff,
                  strict_verdict -> archy.cli_history, archy.mcp_runs_diff,
                  write_snapshot -> archy.cli_history, archy.mcp_runs_diff
"""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable, Hashable
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from archy.cycles import Cycle, CycleEdge, find_cycles
from archy.depth_chain import DepthChain
from archy.diff_models import (
    CycleSetDiff,
    DiffSummary,
    ReachViolationSetDiff,
    ScoreDelta,
    SdpViolationSetDiff,
    SnapshotEdges,
    ViolationSetDiff,
)
from archy.diff_wire import canonical, expect_dict, expect_float, expect_int, expect_list
from archy.layers_check import find_reach_violations, find_sdp_violations, find_violations
from archy.layers_config import load_config
from archy.layers_match import match_layer
from archy.layers_models import (
    ForbidRule,
    LayerConfig,
    ReachViolation,
    RequiredRule,
    SdpViolation,
    Violation,
)
from archy.ratchet import (
    RulesFingerprint,
    StrictFinding,
    StrictVerdict,
    apply_rules_fingerprint,
    evaluate_strict,
    module_paths_for,
    refuse_empty_ref,
)
from archy.scan_receipt import (
    ScanReceipt,
    current_receipt,
    receipt_from_raw,
    receipt_mismatches,
    receipt_to_dict,
)
from archy.score import Score, ScoreInputs, compute_complexity, compute_score
from archy.score_compare_models import rose
from archy.since_change import SinceChange
from archy.smell_compare import SmellDiff, SmellInventory, compare_smells, smells_from_raw
from archy.state_paths import guard_state_output, read_saved, reject_forging_strings
from archy.strict_coverage import scope_fields


class Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    # None for a findings-only baseline (`archy snapshot --findings-only`),
    # which leaves the score out so regenerating a committed file diffs cleanly.
    score: Score | None
    cycles: tuple[Cycle, ...]
    violations: tuple[Violation, ...]
    sdp_violations: tuple[SdpViolation, ...] = ()
    required_violations: tuple[ReachViolation, ...] = ()
    # Every internal module at capture time. `diff --strict` needs it to tell
    # a new file joining a tangle (carried) from an existing module pulled
    # into one (new). Empty on snapshots written before it was recorded.
    modules: tuple[str, ...] = ()
    # Older baselines only have an edge count. An empty graph is different.
    internal_edges: SnapshotEdges | None = None
    # True when read from a `--findings-only` file, which records no SDP
    # violations. Diffing SDP against it would call every current one new.
    findings_only: bool = False
    # Rules from archy.yaml at capture. Findings-only files record this so
    # `diff --strict` can fail when a later edit removes or narrows one.
    # None when no config was loaded, and on files written before it existed.
    rules: RulesFingerprint | None = None
    # Function smells at capture (#872). None on a snapshot written before they
    # were recorded and on a findings-only file written without `--with-smells`:
    # not comparable, never "no smells".
    smells: SmellInventory | None = None
    # What shaped the graph (#1184). None on a file written before it was recorded.
    receipt: ScanReceipt | None = None
    # Files of the scanned tree that did not parse cleanly (#1329). Never written:
    # it is known for a `--since` baseline, which is scanned, and not for a file.
    unparsed_files: tuple[str, ...] = Field(default=(), exclude=True)


class CapturedSnapshot(Snapshot):
    """A snapshot taken from a live graph, which always has a score. Only a
    baseline read back from disk can lack one."""

    score: Score


class StaleBaseline(BaseModel):
    """Findings a committed baseline still records that the tree no longer has (#1182).

    Left in the file they are carried, so the fix is never locked in: bring the
    violation back and `diff --strict` passes it as carried. `command` is the one
    safe step that drops them.
    """

    model_config = ConfigDict(frozen=True)

    findings: int
    command: str
    note: str


class DiffReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    # None when the baseline has no score (a findings-only file) or scanned nothing.
    score_delta: ScoreDelta | None
    # Rendered in the summary and comparison notes. Gates only see the numbers.
    added_imports_note: str | None = Field(default=None, exclude=True)
    # True when a scored baseline scanned no module (#1240); False for findings-only files.
    baseline_empty: bool = False
    cycles: CycleSetDiff
    violations: ViolationSetDiff
    sdp_violations: SdpViolationSetDiff = SdpViolationSetDiff()
    required_violations: ReachViolationSetDiff = ReachViolationSetDiff()
    # Set only by `--strict`: the no-new-cycles, no-new-violations verdict.
    strict: StrictVerdict | None = None
    # True when the baseline is a findings-only file: it has no score and no
    # SDP violations, so neither was compared (both read as absent, not zero).
    baseline_findings_only: bool = False
    # Populated by callers via `diff_summary.summarize_diff(report, graph)`;
    # left None for the pure `compute_diff` path so the function stays
    # graph-free.
    summary: DiffSummary | None = None
    # Directories the current scan could not list (#1032), filled by the callers.
    unreadable_dirs: tuple[str, ...] = ()
    # Files of the current tree that did not parse cleanly (#1187), filled the same way.
    unparsed_files: tuple[str, ...] = ()
    # The same for the `--since` ref: the baseline may be missing edges from these.
    base_unparsed_files: tuple[str, ...] = ()
    # Smells gained and cleared (#872). Report only: `strict` never reads it.
    # None when the current side did not collect smells (`simulate`).
    smells: SmellDiff | None = None
    # Set when the baseline was written under other graph semantics (#1184); empty when
    # the same, and when the baseline predates the receipt.
    scan_mismatch: tuple[str, ...] = ()
    # With `--since`: how many Python files differ from the ref (#1188). None otherwise.
    since_change: SinceChange | None = None
    # Set only for a committed `--findings-only` baseline read from a file (#1182).
    stale_baseline: StaleBaseline | None = None
    # The current tree's longest chain (#1721), set by the callers only
    # when the depth axis moved; None otherwise.
    depth_chain: DepthChain | None = None


def take_snapshot(
    graph,
    config_path: Path | None = None,
    *,
    scan_root: Path | None = None,
    reach_graph=None,
    call_weighted: bool = True,
    score: Score | None = None,
) -> CapturedSnapshot:
    """Capture score, cycles, layer, SDP, and required-reach violations from a graph.

    `graph` is expected to be internal-only: that is what `compute_score` and
    `find_cycles` want, and every caller strips external nodes before calling.

    `scan_root` is the directory the config's `roots:` apply to, which may not be the graph's root.

    `reach_graph` exists because required-reach rules, and `forbid` rules into an
    external layer, need those external nodes. `must_reach: sqlalchemy` is a legitimate rule,
    and against an internal-only graph the target matches nothing, so the rule
    reports as dead. That is not a cosmetic difference: `archy check` (which
    keeps externals) called it satisfied while `snapshot` called it dead on the
    same tree, and because the false "dead rule" appeared on BOTH sides of a
    diff, deleting the bootstrap import could never surface as a regression.
    Pass the graph that still has external nodes; defaults to `graph`, which
    keeps the old behavior for callers that have no externals to give.

    Pass `call_weighted=False` only for a snapshot that is never written or
    reported (see `compute_score`).

    `score` is that graph's score when the caller already has it (the MCP server
    keeps one per index generation, #814); it is used as given, so it must have
    been computed from `graph` with call-weighting on.
    """
    if score is None:
        score = compute_score(graph, call_weighted=call_weighted)
    cycles = tuple(find_cycles(graph, min_size=2))
    violations: tuple[Violation, ...] = ()
    sdp_violations: tuple[SdpViolation, ...] = ()
    reach_violations: tuple[ReachViolation, ...] = ()
    config = _load_config_if_present(config_path, scan_root)
    rules = None
    if config is not None:
        # The graph with externals, as `check` judges it: a `forbid` into an external
        # layer (#527) has no edge to match in the internal-only graph (#1311).
        judged = graph if reach_graph is None else reach_graph
        violations = tuple(find_violations(judged, config))
        reach_violations = tuple(find_reach_violations(judged, config))
        if config.sdp.enabled:
            sdp_violations = tuple(find_sdp_violations(graph, tolerance=config.sdp.tolerance))
        rules = RulesFingerprint.of(config)
    modules = tuple(sorted(n for n, d in graph.nodes(data=True) if not d.get("external")))
    return CapturedSnapshot(
        score=score,
        cycles=cycles,
        violations=violations,
        sdp_violations=sdp_violations,
        required_violations=reach_violations,
        modules=modules,
        internal_edges=SnapshotEdges.of(graph, modules),
        rules=rules,
        receipt=current_receipt(),
        unparsed_files=tuple(graph.graph.get("unparsed_files", ())),
    )


def snapshot_to_dict(
    snap: Snapshot, *, findings_only: bool = False, with_smells: bool = False
) -> dict[str, object]:
    """Serialize to the legacy JSON wire shape (rule.from/to, score.components).

    We hand-build this rather than using `model_dump()` because the legacy
    shape predates pydantic and existing `.archy/baseline.json` files on
    disk depend on it.
    """
    payload: dict[str, object] = {
        "cycles": [_cycle_to_dict(c) for c in snap.cycles],
        "violations": [_violation_to_dict(v) for v in snap.violations],
        "sdp_violations": [_sdp_violation_to_dict(v) for v in snap.sdp_violations],
        "required_violations": [v.model_dump(mode="json") for v in snap.required_violations],
        "modules": list(snap.modules),
    }
    if findings_only:
        out = _findings_only_payload(snap, payload, with_smells=with_smells)
    else:
        payload.update(_full_only(snap))
        out = payload
    if snap.receipt is not None:
        out["scan"] = receipt_to_dict(snap.receipt)
    return out


def _findings_only_payload(
    snap: Snapshot, payload: dict[str, object], *, with_smells: bool
) -> dict[str, object]:
    # A committed baseline is regenerated by hand and reviewed as a diff, so
    # it keeps only what identifies a finding: no score, no line numbers
    # (any edit above an import moves them), every list sorted. The rules
    # fingerprint is part of that finding: without it a deleted rule reads
    # as a clean diff.
    out = _findings_only(payload)
    if snap.rules is not None:
        out["rules"] = _rules_to_dict(snap.rules)
    if with_smells and snap.smells is not None:
        out["smells"] = _sorted_smells(snap.smells)
    return out


def _full_only(snap: Snapshot) -> dict[str, object]:
    """What only a full snapshot records. Smells stay out of a findings-only file
    unless `--with-smells` asks for them: body fingerprints change on every edit of
    a flagged function, which would churn a committed baseline."""
    out: dict[str, object] = {}
    if snap.score is not None:
        out["score"] = _score_to_dict(snap.score)
        if snap.internal_edges is not None:
            out["internal_edges"] = {
                "imports": sorted(snap.internal_edges.imports),
                "calls": sorted(snap.internal_edges.calls),
            }
    if snap.smells is not None:
        out["smells"] = snap.smells.model_dump(mode="json")
    return out


def _sorted_smells(smells: SmellInventory) -> dict[str, object]:
    """The smells as stored in a findings-only file: records in a fixed order, so the
    committed file differs only where a finding does."""
    out = smells.model_dump(mode="json")
    out["records"] = sorted(expect_list(out["records"]), key=canonical)
    return out


def write_snapshot(
    snap: Snapshot, path: Path, *, findings_only: bool = False, with_smells: bool = False
) -> None:
    guard_state_output(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = snapshot_to_dict(snap, findings_only=findings_only, with_smells=with_smells)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def read_snapshot(path: Path) -> Snapshot | None:
    """Load a snapshot, or None when `path` does not exist.

    JSON that is not a snapshot raises ValueError. The message names `path`
    and the reason, and tells the caller to re-run `archy snapshot`.
    """
    if not path.exists():
        return None
    parsed = _read_payload(path)
    try:
        return _snapshot_from_dict(parsed)
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise _unreadable_snapshot(path, _snapshot_reason(exc)) from exc


def _read_payload(path: Path) -> dict[str, object]:
    """The JSON object in `path`, or the ValueError that says why it is not one."""
    return reject_forging_strings(path, _json_object(path, _read_text(path)))


def _read_text(path: Path) -> str:
    if path.is_dir():
        raise _unreadable_snapshot(path, "it is a directory, not a file")
    try:
        return read_saved(path).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _unreadable_snapshot(path, f"not valid UTF-8 ({exc.reason})") from exc


def _json_object(path: Path, text: str) -> dict[str, object]:
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError) as exc:
        # An integer past the str-digit limit is a bare ValueError; nesting too
        # deep to parse is a RecursionError (#1751).
        raise _unreadable_snapshot(path, f"invalid JSON ({exc})") from exc
    if not isinstance(payload, dict):
        got = type(payload).__name__
        raise _unreadable_snapshot(path, f"expected a JSON object, got {got}")
    return {str(key): value for key, value in payload.items()}


def _unreadable_snapshot(path: Path, reason: str) -> ValueError:
    return ValueError(f"{path} is not a readable archy snapshot; re-run `archy snapshot`: {reason}")


def _snapshot_reason(exc: BaseException) -> str:
    if isinstance(exc, KeyError):
        missing = exc.args[0] if exc.args else exc
        return f"missing {missing!r}"
    if isinstance(exc, ValidationError):
        return "score inputs do not match a snapshot"
    return str(exc)


def _added_imports_note(before: Snapshot, after: Snapshot, delta: ScoreDelta | None) -> str | None:
    old, new = before.internal_edges, after.internal_edges
    if delta is None or old is None or new is None or before.modules != after.modules:
        return None
    if not old.imports < new.imports or old.calls != new.calls:
        return None
    # Complexity is the one axis that also reads something besides the graph edges.
    assert before.score is not None and after.score is not None
    a, b = before.score.inputs, after.score.inputs
    if (a.function_count, a.cc_total, a.cc_max) != (b.function_count, b.cc_total, b.cc_max):
        return None
    if not any(rose(value) for value in delta.model_dump().values()):
        return None
    return (
        "The internal graph only gained imports. Even unused imports can raise the score "
        "by changing the shape of the graph."
    )


def compute_diff(baseline: Snapshot, current: Snapshot) -> DiffReport:
    """Compute per-component score deltas plus added/resolved cycles & violations.

    Cycle identity = the frozenset of member modules; violation identity =
    (rule.from_layer, rule.to_layer, source, target). A cycle that gains a module
    is `added`, and the old one is listed under `grown`, not `resolved` (#1560).
    """
    empty = baseline.score is not None and baseline.score.inputs.module_count == 0
    delta = (
        None
        if empty or baseline.score is None or current.score is None
        else score_delta(baseline.score, current.score)
    )
    return DiffReport(
        base_unparsed_files=baseline.unparsed_files,
        score_delta=delta,
        added_imports_note=_added_imports_note(baseline, current, delta),
        baseline_empty=empty,
        cycles=_cycle_set_diff(baseline.cycles, current.cycles),
        violations=_violation_set_diff(baseline.violations, current.violations),
        sdp_violations=(
            SdpViolationSetDiff()
            if baseline.findings_only
            else _sdp_violation_set_diff(baseline.sdp_violations, current.sdp_violations)
        ),
        required_violations=_reach_violation_set_diff(
            baseline.required_violations, current.required_violations
        ),
        baseline_findings_only=baseline.findings_only,
        scan_mismatch=receipt_mismatches(baseline.receipt, current.receipt),
        smells=(
            None
            if current.smells is None
            else compare_smells(
                baseline.smells, current.smells, findings_only=baseline.findings_only
            )
        ),
    )


def default_baseline_path(root: Path) -> Path:
    """Where `archy snapshot` and the MCP `archy_snapshot` write by default."""
    return root / ".archy" / "baseline.json"


def strict_baseline_problem(root: Path, target: Path, *, suggested: Path) -> str | None:
    """Why `target` cannot be the `--strict` baseline, or None if it can.

    The default snapshot file is overwritten by every `archy snapshot`, and an
    agent is told to call `archy_snapshot` at the start of each task. Strict
    against it would grandfather a new cycle on the next snapshot, so it is
    refused even when named explicitly.
    """
    default = default_baseline_path(root)
    resolved = target.resolve()
    # Any `.archy/baseline.json`, not only this scan's: `archy snapshot .`
    # from a parent writes one too, and an agent's next snapshot rewrites it.
    same = resolved.name == default.name and resolved.parent.name == default.parent.name
    # `resolve()` misses a hard link and, on a case-insensitive filesystem, a
    # differently-cased spelling; `Path.samefile` compares the files themselves.
    if not same:
        try:
            same = target.exists() and default.exists() and target.samefile(default)
        except OSError:
            # An unreadable `.archy/` cannot be the baseline being read anyway.
            same = False
    if same:
        return (
            f"{target} is the file `archy snapshot` overwrites, so it cannot hold a "
            f"ratchet. Commit a separate baseline with "
            f"`{create_baseline_command(root, suggested)}` and pass that."
        )
    return None


def create_baseline_command(root: Path, target: Path) -> str:
    """The command that writes a committed baseline for the tree at `root`.

    Names `root` explicitly: run from elsewhere, a bare `archy snapshot` scans
    the current directory, misses an `archy.yaml` under `root`, and records a
    baseline that makes every existing violation read as new.
    """
    return (
        f"archy snapshot {shlex.quote(str(root))} --findings-only --out {shlex.quote(str(target))}"
    )


def ref_remedy(root: Path) -> str:
    """What a refused ratchet against a git ref tells the reader to run: pick another ref.

    A baseline read from git has no file to regenerate, so the committed-baseline
    command the file-based ratchet names would send the reader somewhere that cannot help.
    """
    return f"archy diff {shlex.quote(str(root))} --since <another ref> --strict"


def missing_baseline_hint(root: Path, target: Path, *, committed: bool) -> str:
    """The fix for a missing baseline. A committed one is created with
    `--findings-only --out`; a bare `archy snapshot` would write elsewhere."""
    if committed:
        return f"no baseline at {target}; create it with `{create_baseline_command(root, target)}`."
    return f"no baseline at {target}; run `archy snapshot {shlex.quote(str(root))}` first."


def strict_verdict(
    baseline: Snapshot,
    current: Snapshot,
    *,
    graph,
    root: Path,
    target: Path | None,
    label: str,
    config_path: Path | None,
    location_root: Path,
) -> StrictVerdict:
    """The `--strict` ratchet verdict for `current` against a committed `baseline`.

    One entry point so the CLI and MCP surfaces cannot drift. `graph` is the
    scan `current` was taken from, with external nodes kept (the coverage counts
    them). `location_root` is what `path:line` locations are relative to (the
    project root for JSON and MCP, the working directory for CLI text).

    `target` is the committed baseline file, or None for a baseline read from a git ref
    (`--since`, `label` is then the ref). A refusal tells the reader what to run; with
    no file to write, that is "pick another ref", not the command that writes one.
    """
    regenerate = ref_remedy(root) if target is None else create_baseline_command(root, target)
    config = _load_config_if_present(config_path, root)
    if target is None and not baseline.modules:
        refusal = refuse_empty_ref(label, regenerate)
        return refusal.model_copy(update=scope_fields(graph, config))
    ungoverned = _ungoverned_violations(baseline, graph, config) if config is not None else None
    verdict = evaluate_strict(
        baseline_label=label,
        baseline_modules=baseline.modules,
        baseline_cycles=baseline.cycles,
        baseline_violations=baseline.violations,
        current_cycles=current.cycles,
        current_violations=current.violations,
        module_paths=module_paths_for(graph, location_root),
        ungoverned=ungoverned,
        regenerate=regenerate,
    )
    verdict = verdict.model_copy(update=scope_fields(graph, config))
    # A refused verdict already fails, and its reason is the module list or
    # the ungoverned-violation check. The fingerprint is the other hole: a
    # clean baseline, whose violation was never recorded, after the rule that
    # would have caught it was removed or narrowed.
    if verdict.refused is not None:
        return verdict
    # A `required:` row the baseline does not have is a regression `archy
    # check` already fails on (#746); keyed as the diff keys it, so a reworded
    # `detail` is not a new finding.
    required = tuple(
        StrictFinding(
            kind="required",
            modules=() if v.module is None else (v.module,),
            edges=(),
            detail=v.detail,
        )
        for v in _reach_violation_set_diff(
            baseline.required_violations, current.required_violations
        ).added
    )
    if required:
        verdict = verdict.model_copy(update={"findings": (*verdict.findings, *required)})
    # A ref whose rules are unknown (`baseline_at_ref`) has no file to regenerate.
    if target is None and baseline.rules is None:
        return verdict
    return apply_rules_fingerprint(
        verdict,
        baseline.rules,
        None if config is None else RulesFingerprint.of(config),
        regenerate=regenerate,
    )


def _ungoverned_violations(baseline: Snapshot, graph, config: LayerConfig) -> tuple[Violation, ...]:
    """Baseline violations whose modules exist but that today's rules would not flag.

    Its layer patterns or forbid rule changed under it. Not a fix, since the
    import may still be there.
    """
    forbidden = {(r.from_layer, r.to_layer) for r in config.forbid}
    internal = {n for n, d in graph.nodes(data=True) if not d.get("external")}
    return tuple(
        v
        for v in baseline.violations
        if v.source in internal and v.target in internal and _rule_dropped(v, forbidden, config)
    )


def _rule_dropped(v: Violation, forbidden: set[tuple[str, str]], config: LayerConfig) -> bool:
    return (
        (v.rule.from_layer, v.rule.to_layer) not in forbidden
        or match_layer(v.source, config.layers) != v.rule.from_layer
        or match_layer(v.target, config.layers) != v.rule.to_layer
    )


# --- internals ----------------------------------------------------------------


def _load_config_if_present(config_path: Path | None, scan_root: Path | None) -> LayerConfig | None:
    # `take_snapshot` is called against a graph the caller already built with
    # whatever config they want. Re-discovering the config here is purely for
    # finding violations; if there's no archy.yaml, just skip the violations
    # section rather than failing the whole snapshot.
    return load_config(config_path, scan_root=scan_root) if config_path is not None else None


def _cycle_to_dict(cycle: Cycle) -> dict[str, object]:
    return {
        "modules": list(cycle.modules),
        "edges": [
            {"source": e.source, "target": e.target, "lines": list(e.lines), "path": e.path}
            for e in cycle.edges
        ],
    }


def _violation_to_dict(v: Violation) -> dict[str, object]:
    return {
        "rule": v.rule.to_dict(),
        "source": v.source,
        "target": v.target,
        "lines": list(v.lines),
        "path": v.path,
    }


def _sdp_violation_to_dict(v: SdpViolation) -> dict[str, object]:
    return {
        "source": v.source,
        "target": v.target,
        "source_instability": v.source_instability,
        "target_instability": v.target_instability,
        "lines": list(v.lines),
        "path": v.path,
    }


def _score_to_dict(s: Score) -> dict[str, object]:
    return {
        "overall": s.overall,
        "components": {
            "modularity": s.modularity,
            "acyclicity": s.acyclicity,
            "depth": s.depth,
            "equality": s.equality,
            "complexity": s.complexity,
        },
        "inputs": s.inputs.model_dump(),
    }


def _recognized_snapshot_keys() -> frozenset[str]:
    """Keys `snapshot_to_dict` can write. `score` is omitted when it is None."""
    bare = Snapshot(score=None, cycles=(), violations=())
    keys = set(snapshot_to_dict(bare)) | set(snapshot_to_dict(bare, findings_only=True))
    keys.add("score")
    return frozenset(keys)


def _snapshot_from_dict(payload: dict[str, object]) -> Snapshot:
    if _recognized_snapshot_keys().isdisjoint(payload):
        raise ValueError("missing snapshot fields")
    raw_score = payload.get("score")
    score = None if raw_score is None else _score_from_dict(expect_dict(raw_score))
    cycles = tuple(_cycle_from_dict(expect_dict(c)) for c in expect_list(payload.get("cycles", [])))
    violations = tuple(
        _violation_from_dict(expect_dict(v)) for v in expect_list(payload.get("violations", []))
    )
    sdp_violations = tuple(
        _sdp_violation_from_dict(expect_dict(v))
        for v in expect_list(payload.get("sdp_violations", []))
    )
    # `required_violations` postdates the first baseline format; an older
    # `.archy/baseline.json` simply has none, which reads as "no required-reach
    # failures at baseline" and makes any current failure show up as `added`.
    # That is the safe direction: a stale baseline over-reports a regression
    # rather than hiding one.
    reach_violations = tuple(
        _reach_violation_from_dict(expect_dict(v))
        for v in expect_list(payload.get("required_violations", []))
    )
    raw_rules = payload.get("rules")
    rules = None if raw_rules is None else _rules_from_dict(expect_dict(raw_rules))
    return Snapshot(
        score=score,
        cycles=cycles,
        violations=violations,
        sdp_violations=sdp_violations,
        required_violations=reach_violations,
        modules=tuple(str(m) for m in expect_list(payload.get("modules", []))),
        internal_edges=(
            SnapshotEdges.model_validate(payload["internal_edges"])
            if "internal_edges" in payload
            else None
        ),
        findings_only=payload.get("findings_only") is True,
        rules=rules,
        smells=smells_from_raw(payload.get("smells")),
        receipt=receipt_from_raw(payload.get("scan")),
    )


# `lines` and `path` are where a finding sits, not what it is: both are left
# out so a committed baseline does not churn when code moves or when a file
# written before `path` existed is compared with one written after (#522).
_LOCATION_KEYS = ("lines", "path")


def _strip_locations(item: object) -> object:
    if isinstance(item, dict):
        return {k: _strip_locations(v) for k, v in item.items() if k not in _LOCATION_KEYS}
    if isinstance(item, list):
        return [_strip_locations(v) for v in item]
    return item


def _ordered_rows(items: object) -> list[object]:
    return sorted((_strip_locations(i) for i in expect_list(items)), key=canonical)


def _findings_cycles(raw: object) -> list[object]:
    return sorted(
        (
            {
                "modules": sorted(str(m) for m in expect_list(c["modules"])),
                "edges": sorted(expect_list(c["edges"]), key=canonical),
            }
            for c in (expect_dict(_strip_locations(c)) for c in expect_list(raw))
        ),
        key=canonical,
    )


def _findings_only(payload: dict[str, object]) -> dict[str, object]:
    # SDP violations carry instability ratios that move whenever any module's
    # fan-in or fan-out does, so they would churn the committed file on edits
    # that change no finding. `--strict` does not read them.
    out: dict[str, object] = {
        key: _ordered_rows(value)
        for key, value in payload.items()
        if key not in ("modules", "cycles", "sdp_violations")
    }
    # `detail` on a required-reach row is prose that can embed an absolute
    # path or a derived reason; rows are keyed without it, so drop it here.
    if "required_violations" in out:
        out["required_violations"] = _required_rows_without_detail(out["required_violations"])
    out["findings_only"] = True
    out["modules"] = sorted(str(m) for m in expect_list(payload["modules"]))
    out["cycles"] = _findings_cycles(payload["cycles"])
    return out


def _required_rows_without_detail(rows: object) -> list[dict[str, object]]:
    return sorted(
        ({k: v for k, v in expect_dict(row).items() if k != "detail"} for row in expect_list(rows)),
        key=canonical,
    )


def _rules_to_dict(rules: RulesFingerprint) -> dict[str, object]:
    return {
        "exclude": list(rules.exclude),
        "forbid": [[src, dst] for src, dst in rules.forbid],
        "layers": [[name, list(patterns)] for name, patterns in rules.layers],
        "required": [
            {"must_reach": must, "source": source, "within": within}
            for source, must, within in rules.required
        ],
        "roots": list(rules.roots),
    }


def _rules_from_dict(raw: dict[str, object]) -> RulesFingerprint:
    return RulesFingerprint.canonical(
        forbid=_forbid_from_raw(raw.get("forbid", [])),
        layers=_layers_from_raw(raw.get("layers", [])),
        required=_required_from_raw(raw.get("required", [])),
        exclude=_string_tuple(raw.get("exclude", []), "exclude"),
        roots=_string_tuple(raw.get("roots", []), "roots"),
    )


def _forbid_from_raw(raw: object) -> list[tuple[str, str]]:
    forbid: list[tuple[str, str]] = []
    for item in expect_list(raw):
        pair = expect_list(item)
        if len(pair) != 2 or not all(isinstance(part, str) for part in pair):
            raise ValueError(f"forbid pair must be two strings, got {item!r}")
        forbid.append((str(pair[0]), str(pair[1])))
    return forbid


def _layers_from_raw(raw: object) -> list[tuple[str, tuple[str, ...]]]:
    return [_layer_entry(item) for item in expect_list(raw)]


def _layer_entry(item: object) -> tuple[str, tuple[str, ...]]:
    row = expect_list(item)
    if len(row) != 2 or not isinstance(row[0], str):
        raise ValueError(f"layer entry must be [name, patterns], got {item!r}")
    patterns = expect_list(row[1])
    if not all(isinstance(pattern, str) for pattern in patterns):
        raise ValueError(f"layer patterns must be strings, got {item!r}")
    return (row[0], tuple(str(pattern) for pattern in patterns))


def _required_from_raw(raw: object) -> list[tuple[str, str, str | None]]:
    required: list[tuple[str, str, str | None]] = []
    for item in expect_list(raw):
        entry = expect_dict(item)
        source = entry.get("source")
        must = entry.get("must_reach")
        within = entry.get("within")
        if not isinstance(source, str) or not isinstance(must, str):
            raise ValueError(f"required entry needs string source and must_reach, got {item!r}")
        if within is not None and not isinstance(within, str):
            raise ValueError(f"required within must be a string or null, got {within!r}")
        required.append((source, must, within))
    return required


def _string_tuple(value: object, field: str) -> tuple[str, ...]:
    items = expect_list(value)
    if not all(isinstance(item, str) and item for item in items):
        raise ValueError(f"{field} must be a list of non-empty strings")
    return tuple(str(item) for item in items)


def _score_from_dict(score_dict: dict[str, object]) -> Score:
    components = expect_dict(score_dict["components"])
    raw_inputs = dict(expect_dict(score_dict["inputs"]))
    # tangle_ratio added post-tangle-ratio rollout; default for old snapshots.
    raw_inputs.setdefault("tangle_ratio", 0.0)
    # ScoreInputs.model_validate handles per-field type coercion and raises a
    # clear ValidationError if a key is missing or wrongly typed.
    inputs = ScoreInputs.model_validate(raw_inputs)
    # complexity (v0.20): re-derive from cc_mean / function_count on an old
    # snapshot rather than refusing to load. The components dict on a pre-v0.20
    # baseline.json doesn't carry the field; reconstructing it from inputs
    # keeps the diff loop working across the version boundary.
    if "complexity" in components:
        complexity = expect_float(components["complexity"])
    else:
        complexity = compute_complexity(inputs.cc_mean, inputs.function_count)
    return Score(
        overall=expect_float(score_dict["overall"]),
        modularity=expect_float(components["modularity"]),
        acyclicity=expect_float(components["acyclicity"]),
        depth=expect_float(components["depth"]),
        equality=expect_float(components["equality"]),
        complexity=complexity,
        inputs=inputs,
    )


def _cycle_from_dict(d: dict[str, object]) -> Cycle:
    edges = tuple(
        CycleEdge(
            source=str(expect_dict(e)["source"]),
            target=str(expect_dict(e)["target"]),
            lines=tuple(expect_int(x) for x in expect_list(expect_dict(e).get("lines", []))),
            path=str(expect_dict(e).get("path", "")),
        )
        for e in expect_list(d["edges"])
    )
    return Cycle(modules=tuple(str(m) for m in expect_list(d["modules"])), edges=edges)


def _violation_from_dict(d: dict[str, object]) -> Violation:
    return Violation(
        rule=ForbidRule.from_dict(expect_dict(d["rule"])),
        source=str(d["source"]),
        target=str(d["target"]),
        lines=tuple(expect_int(x) for x in expect_list(d.get("lines", []))),
        path=str(d.get("path", "")),
    )


def _reach_violation_from_dict(d: dict[str, object]) -> ReachViolation:
    rule = expect_dict(d["rule"])
    module = d.get("module")
    return ReachViolation(
        rule=RequiredRule(
            source=str(rule["source"]),
            must_reach=str(rule["must_reach"]),
            reason=str(rule.get("reason", "")),
            within=None if rule.get("within") is None else str(rule["within"]),
        ),
        module=None if module is None else str(module),
        detail=str(d.get("detail", "")),
    )


def _sdp_violation_from_dict(d: dict[str, object]) -> SdpViolation:
    return SdpViolation(
        source=str(d["source"]),
        target=str(d["target"]),
        source_instability=expect_float(d["source_instability"]),
        target_instability=expect_float(d["target_instability"]),
        lines=tuple(expect_int(x) for x in expect_list(d.get("lines", []))),
        path=str(d.get("path", "")),
    )


def score_delta(baseline: Score, current: Score) -> ScoreDelta:
    return ScoreDelta(
        overall=current.overall - baseline.overall,
        modularity=current.modularity - baseline.modularity,
        acyclicity=current.acyclicity - baseline.acyclicity,
        depth=current.depth - baseline.depth,
        equality=current.equality - baseline.equality,
        complexity=current.complexity - baseline.complexity,
    )


_T = TypeVar("_T")


def _added_resolved(
    baseline: tuple[_T, ...],
    current: tuple[_T, ...],
    key: Callable[[_T], Hashable],
    *,
    resolvable: Callable[[_T], bool] = lambda _: True,
) -> tuple[tuple[_T, ...], tuple[_T, ...]]:
    """Split two snapshots into (added, resolved) by identity ``key``.

    ``resolvable`` lets a caller veto a "resolved" row it cannot vouch for.
    """
    baseline_keys = {key(v) for v in baseline}
    current_keys = {key(v) for v in current}
    return (
        tuple(v for v in current if key(v) not in baseline_keys),
        tuple(v for v in baseline if key(v) not in current_keys and resolvable(v)),
    )


def _cycle_set_diff(baseline: tuple[Cycle, ...], current: tuple[Cycle, ...]) -> CycleSetDiff:
    added, gone = _added_resolved(baseline, current, lambda c: frozenset(c.modules))
    larger = [set(c.modules) for c in added]
    grown = tuple(c for c in gone if any(set(c.modules) < members for members in larger))
    return CycleSetDiff(added=added, resolved=tuple(c for c in gone if c not in grown), grown=grown)


def _violation_set_diff(
    baseline: tuple[Violation, ...], current: tuple[Violation, ...]
) -> ViolationSetDiff:
    added, resolved = _added_resolved(
        baseline,
        current,
        lambda v: (v.rule.from_layer, v.rule.to_layer, v.source, v.target),
    )
    return ViolationSetDiff(added=added, resolved=resolved)


def _reach_violation_set_diff(
    baseline: tuple[ReachViolation, ...], current: tuple[ReachViolation, ...]
) -> ReachViolationSetDiff:
    # Identity is (rule, offending module). `detail` is derived text, so keying
    # on it would make a reworded message read as resolved-plus-added.
    def _key(v: ReachViolation) -> tuple[str, str, str, str]:
        return (v.rule.source, v.rule.within or "", v.rule.must_reach, v.module or "")

    # A rule that is dead NOW (one `module=None` row) evaluated no module, so
    # its baseline failures are unknown, not fixed. Reporting them as resolved
    # would tell the reader an unreadable pyproject.toml repaired the code. The
    # reverse needs no guard: a rule coming back to life reports its failures as
    # added, which over-reports and is the safe direction.
    dead_now = {_key(v)[:3] for v in current if v.module is None}
    added, resolved = _added_resolved(
        baseline, current, _key, resolvable=lambda v: _key(v)[:3] not in dead_now
    )
    return ReachViolationSetDiff(added=added, resolved=resolved)


def _sdp_violation_set_diff(
    baseline: tuple[SdpViolation, ...], current: tuple[SdpViolation, ...]
) -> SdpViolationSetDiff:
    added, resolved = _added_resolved(baseline, current, lambda v: (v.source, v.target))
    return SdpViolationSetDiff(added=added, resolved=resolved)

"""Renderers for `score`, `cycles`, `snapshot`, `diff` and `simulate`.

archy:mirrored-by _diff_to_text -> archy.cli, archy.cli_history,
                  _simulate_to_text -> archy.cli, archy.cli_history
"""

from __future__ import annotations

from archy.cli_render_common import (
    _added_block,
    _did_you_mean_suffix,
    _edge_under_rule,
    _format_lines,
    _hint_map,
    _json_names,
    _location,
    _rule_of,
    _score_delta_lines,
    _summary_to_text,
)
from archy.cli_render_depth import _depth_chain_lines
from archy.cycles import Cycle, CycleEdge, CycleScan
from archy.depth_chain import DepthChain
from archy.diff import (
    CapturedSnapshot,
    DiffReport,
)
from archy.diff_models import CycleSetDiff, removed_of
from archy.diff_sdp import sdp_not_compared
from archy.layers_models import SdpViolation
from archy.parse_models import format_names
from archy.scan_caveats import NamespaceGap, namespace_gap_reason
from archy.score import VACUOUS_SCORE_NOTE, Score
from archy.simulate_models import SimulateReport
from archy.smell_compare import SmellDiff


def _call_weighted_modularity_prose(s: Score) -> str:
    """One-line direction summary for the call-weighted Q diagnostic.

    The gap (weighted - unweighted) is what carries the meaning; thresholds
    chosen empirically from the 27-project bench so common projects land
    in one of the three buckets without false precision in the prose.
    """
    delta = s.inputs.raw_modularity_weighted - s.inputs.raw_modularity
    if delta > 0.05:
        return "calls amplify community structure"
    if delta < -0.05:
        return "calls cross community boundaries"
    return "calls roughly track community structure"


def _namespace_gaps_to_json(gaps: tuple[NamespaceGap, ...]) -> list[dict]:
    """Each gap with its reason, so a JSON consumer is told why and not only that (#586)."""
    return [g.model_dump(mode="json") for g in gaps]


def _namespace_gap_lines(gaps: tuple[NamespaceGap, ...]) -> list[str]:
    return [f"# warning: {namespace_gap_reason(g)}" for g in gaps]


def _score_to_dict(
    s: Score,
    namespace_gaps: tuple[NamespaceGap, ...] | None = None,
    unreadable_dirs: tuple[str, ...] = (),
    unparsed_files: tuple[str, ...] = (),
) -> dict:
    """`namespace_gaps` is None where the graph was not consulted, so no scan
    note is written."""
    return {
        **(
            {}
            if namespace_gaps is None
            else {
                "namespace_gaps": _namespace_gaps_to_json(namespace_gaps),
                "unreadable_dirs": list(unreadable_dirs),
                "unparsed_files": list(unparsed_files),
            }
        ),
        "overall": s.overall,
        "modules_scanned": s.inputs.module_count,
        "note": VACUOUS_SCORE_NOTE if s.inputs.module_count == 0 else None,
        "components": {
            "modularity": s.modularity,
            "acyclicity": s.acyclicity,
            "depth": s.depth,
            "equality": s.equality,
            "complexity": s.complexity,
        },
        "inputs": {
            "module_count": s.inputs.module_count,
            "edge_count": s.inputs.edge_count,
            "cycle_count": s.inputs.cycle_count,
            "tangle_ratio": s.inputs.tangle_ratio,
            "max_depth": s.inputs.max_depth,
            "community_count": s.inputs.community_count,
            "raw_modularity": s.inputs.raw_modularity,
            "raw_gini": s.inputs.raw_gini,
            "propagation_cost": s.inputs.propagation_cost,
            "call_edge_count": s.inputs.call_edge_count,
            "total_calls": s.inputs.total_calls,
            "calls_per_edge": s.inputs.calls_per_edge,
            "function_count": s.inputs.function_count,
            "cc_total": s.inputs.cc_total,
            "cc_max": s.inputs.cc_max,
            "cc_mean": s.inputs.cc_mean,
            "raw_modularity_weighted": s.inputs.raw_modularity_weighted,
            "modularity_weighted_community_count": s.inputs.modularity_weighted_community_count,
        },
    }


def _score_to_text(
    s: Score,
    namespace_gaps: tuple[NamespaceGap, ...] = (),
    depth_chain: DepthChain | None = None,
) -> str:
    vacuous = f" (vacuous: {VACUOUS_SCORE_NOTE})" if s.inputs.module_count == 0 else ""
    lines = [
        f"# archy score: {s.overall:.3f}{vacuous}",
        f"modularity:  {s.modularity:.3f}  "
        f"({s.inputs.community_count} communities, raw Q={s.inputs.raw_modularity:.3f})",
        f"  call-weighted Q={s.inputs.raw_modularity_weighted:.3f}  "
        f"({_call_weighted_modularity_prose(s)})",
        f"acyclicity:  {s.acyclicity:.3f}  "
        f"({s.inputs.cycle_count} cycles, tangle={s.inputs.tangle_ratio:.3f})",
        f"depth:       {s.depth:.3f}  (max depth {s.inputs.max_depth})",
        f"equality:    {s.equality:.3f}  (Gini={s.inputs.raw_gini:.3f})",
        f"complexity:  {s.complexity:.3f}  "
        f"({s.inputs.function_count} functions, cc_mean={s.inputs.cc_mean:.2f}, "
        f"cc_max={s.inputs.cc_max})",
        f"# graph: {s.inputs.module_count} modules, {s.inputs.edge_count} edges",
        f"# propagation_cost: {s.inputs.propagation_cost:.4f}  "
        f"(diagnostic, not in score; MacCormack reverse-reach fraction)",
        f"# calls: {s.inputs.total_calls} resolved across {s.inputs.call_edge_count} edge(s), "
        f"{s.inputs.calls_per_edge:.2f}/edge  (diagnostic, not in score)",
        *([] if depth_chain is None else _depth_chain_lines(depth_chain)),
        *_namespace_gap_lines(namespace_gaps),
    ]
    return "\n".join(lines)


def _cycles_to_json(cycles: list[Cycle]) -> list[dict]:
    return [
        {
            "modules": list(c.modules),
            "edges": [
                {
                    "source": e.source,
                    "target": e.target,
                    "lines": list(e.lines),
                    "path": e.path,
                    "deferred": e.deferred,
                    "kinds": list(e.kinds),
                    "call_lines": list(e.call_lines),
                    "names": _json_names(e.names),
                }
                for e in c.edges
            ],
            "type_checking_edges": c.type_checking_edges,
            "deferred_edges": c.deferred_edges,
            "import_time": c.import_time,
            # The CLI lists every cycle whole, so nothing is ever omitted here (#1969).
            "size": c.size,
            "edge_count": c.edge_count,
            "modules_omitted": c.modules_omitted,
            "edges_omitted": c.edges_omitted,
        }
        for c in cycles
    ]


def _cycle_scan_to_dict(scan: CycleScan) -> dict:
    """The `cycles --exclude-type-checking` payload: the list plus what it left out.

    An object, not the bare list, because an exclusion that empties the list
    would otherwise leave no trace of itself (#520). The default output stays a
    list so existing consumers see no change.
    """
    return {
        "cycles": _cycles_to_json(list(scan.cycles)),
        "excluded_type_checking_edges": scan.excluded_type_checking_edges,
        "modules_scanned": scan.modules_scanned,
        "namespace_gaps": _namespace_gaps_to_json(scan.namespace_gaps),
        "unreadable_dirs": list(scan.unreadable_dirs),
        "unparsed_files": list(scan.unparsed_files),
    }


def _snapshot_to_text(snap: CapturedSnapshot) -> str:
    summary = (
        f"# score: {snap.score.overall:.3f}  "
        f"cycles: {len(snap.cycles)}  violations: {len(snap.violations)}"
    )
    if snap.score.inputs.module_count == 0:
        return f"{summary} ({VACUOUS_SCORE_NOTE})"
    return summary


def _diff_to_text(result: DiffReport) -> str:
    lines = [
        *_diff_head_lines(result),
        *_diff_cycle_lines(result),
        *_diff_violation_lines(result),
        *_diff_reach_lines(result),
        *_diff_sdp_lines(result),
        *_diff_smell_lines(result),
    ]
    if result.depth_chain is not None:
        lines.extend(["", *_depth_chain_lines(result.depth_chain)])
    lines.extend(f"# baseline scan: {note}" for note in result.scan_mismatch)
    if result.stale_baseline is not None:
        lines.extend(["", f"# stale baseline: {result.stale_baseline.note}"])
    if result.strict is not None:
        lines.append("")
        verdict = "PASS" if result.strict.passed else "FAIL"
        lines.append(f"# strict: {verdict}, {result.strict.reason}")
    return "\n".join(lines)


def _diff_head_lines(result: DiffReport) -> list[str]:
    lines: list[str] = []
    if result.since_change is not None:
        lines.extend([f"# {result.since_change.note}", ""])
    if result.summary is not None:
        lines.extend(_summary_to_text(result.summary))
        lines.append("")
    if result.baseline_empty:
        lines.append("# score deltas: not available (the baseline has no Python module)")
    elif result.score_delta is None:
        lines.append("# score deltas: not available (the baseline records findings only)")
    else:
        lines.extend(_score_delta_lines(result.score_delta, "# score deltas (current - baseline):"))
    return [*lines, *_sdp_not_compared_lines(result)]


def _sdp_not_compared_lines(result: DiffReport) -> list[str]:
    """Why `sdp_violations` is empty without meaning "nothing changed"."""
    why = sdp_not_compared(result)
    return [] if why is None else [f"# sdp: not compared ({why})"]


def _removed_suffix(removed: tuple[str, ...]) -> str:
    """What a resolved row adds when the scan no longer holds modules of its (#1264)."""
    if not removed:
        return ""
    return f"  [no longer scanned: {', '.join(removed)}]"


def _diff_cycle_lines(result: DiffReport) -> list[str]:
    cycles = result.cycles
    lines = ["", f"# cycles: +{len(cycles.added)} added, -{len(cycles.resolved)} resolved"]
    for c in cycles.added:
        lines.append(f"  + cycle: {', '.join(c.modules)}")
    for c in cycles.resolved:
        gone = _removed_suffix(removed_of(c.modules, cycles.removed_modules))
        lines.append(f"  - cycle (resolved): {', '.join(c.modules)}{gone}")
    for c in cycles.grown:
        lines.append(f"  ~ cycle (now part of a larger one): {', '.join(c.modules)}")
    for note, _, changed in _import_time_changes(cycles):
        lines.extend(f"  ! cycle {note}: {', '.join(c.modules)}" for c in changed)
    return lines


def _simulate_import_time_lines(cycles: CycleSetDiff) -> list[str]:
    return [
        line
        for _, heading, changed in _import_time_changes(cycles)
        for line in _added_block(heading, [f"  ! {', '.join(c.modules)}" for c in changed])
    ]


def _import_time_changes(cycles: CycleSetDiff) -> tuple[tuple[str, str, tuple[Cycle, ...]], ...]:
    """What `diff` says of a changed cycle, what `simulate` heads them with, and them."""
    return (
        (
            "can now fail at import time",
            "# cycles that could then fail at import time:",
            cycles.became_import_time,
        ),
        (
            "no longer has an import-time path",
            "# cycles that would have no import-time path:",
            cycles.became_deferred,
        ),
    )


def _diff_violation_lines(result: DiffReport) -> list[str]:
    violations = result.violations
    lines = [
        "",
        f"# violations: +{len(violations.added)} added, -{len(violations.resolved)} resolved",
    ]
    for v in violations.added:
        lines.append(
            f"  + {_location(v.path, v.lines)}{_edge_under_rule(v)}{format_names(v.names)}"
            f"{v.type_only_note()}"
        )
    for v in violations.resolved:
        gone = _removed_suffix(removed_of((v.source, v.target), violations.removed_modules))
        lines.append(f"  - {v.source} -> {v.target}  resolved ({_rule_of(v)}){gone}")
    return lines


def _diff_reach_lines(result: DiffReport) -> list[str]:
    reach = result.required_violations
    # Only printed when there is something to say: a diff on a project with no
    # `required:` rules should not grow a permanent zero line.
    if not (reach.added or reach.resolved):
        return []
    lines = [
        "",
        f"# required-reach: +{len(reach.added)} added, -{len(reach.resolved)} resolved",
    ]
    for v in reach.added:
        lines.append(f"  + {v.detail}")
    for v in reach.resolved:
        rule = f"{v.rule.describe_source()} must reach {v.rule.must_reach}"
        if v.module is None:
            lines.append(f"  - report that the rule could not fire is gone: {rule}")
        else:
            # A new import, a removed or edited rule and a deleted module all end here.
            # Name the old rule: an edited rule can report the same module again under
            # its new identity, in the added rows above.
            lines.append(f"  - no longer reported: {v.module} (rule: {rule})")
    return lines


def _sdp_added_line(v: SdpViolation) -> str:
    gap = v.target_instability - v.source_instability
    return (
        f"  + {_location(v.path, v.lines)}{v.source} (I={v.source_instability:.2f}) -> "
        f"{v.target} (I={v.target_instability:.2f}, gap={gap:+.2f}){format_names(v.names)}"
    )


def _diff_sdp_lines(result: DiffReport) -> list[str]:
    sdp = result.sdp_violations
    if not (sdp.added or sdp.resolved):
        return []
    lines = ["", f"# sdp: +{len(sdp.added)} added, -{len(sdp.resolved)} resolved"]
    lines.extend(_sdp_added_line(v) for v in sdp.added)
    for v in sdp.resolved:
        lines.append(f"  - {v.source} -> {v.target}  resolved")
    return lines


def _smell_summary(result: DiffReport, smells: SmellDiff) -> str:
    """The `# smells:` line. It calls itself advisory only when no flag fails on it."""
    gated = result.strict is not None and result.strict.smells_gated
    counts = (
        (len(smells.newly_suppressed), "newly suppressed"),
        (len(smells.newly_unsuppressed), "no longer suppressed"),
        (len(smells.worsened), "worsened (never fails)" if gated else "worsened"),
    )
    changed = "".join(f", {n} {what}" for n, what in counts if n)
    advisory = "" if gated else " (report only, never fails the diff)"
    return (
        f"# smells: +{len(smells.gained)} gained, -{len(smells.cleared)} cleared{changed}{advisory}"
    )


def _diff_smell_lines(result: DiffReport) -> list[str]:
    smells = result.smells
    if smells is None:
        return []
    if not smells.compared:
        return ["", f"# smells: not compared, {smells.not_compared}"]
    lines = ["", _smell_summary(result, smells)]
    moved_in = {(m.gained_path, m.function, m.smell) for m in smells.possibly_moved}
    moved_out = {(m.cleared_path, m.function, m.smell) for m in smells.possibly_moved}
    for mark, note, findings, moved in (
        ("+", "", smells.gained, moved_in),
        ("-", "  cleared", smells.cleared, moved_out),
        ("~", "  now hidden by `# archy: disable`", smells.newly_suppressed, set()),
        ("^", "  no longer suppressed", smells.newly_unsuppressed, set()),
    ):
        lines.extend(
            f"  {mark} {f.path}:{f.line} {f.function}: {f.reason}{note}"
            + ("  (possibly moved)" if (f.path, f.function, f.smell) in moved else "")
            for f in findings
        )
    lines.extend(_worsened_lines(smells))
    lines.extend(f"  ! not compared: {s.path}: {s.reason}" for s in smells.skipped)
    return lines


def _worsened_lines(smells: SmellDiff) -> list[str]:
    return [
        f"  * {w.path}:{w.line} {w.function}: {w.smell} {w.before} -> {w.after} {w.unit}  worsened"
        for w in smells.worsened
    ]


def _simulate_partial_line(a) -> str:
    reasons = [
        msg
        for cond, msg in (
            (a.skipped, f"{len(a.skipped)} spec(s) skipped, unresolved ({'; '.join(a.skipped)})"),
            (a.rejected, f"{len(a.rejected)} spec(s) rejected ({'; '.join(a.rejected)})"),
        )
        if cond
    ]
    if reasons:
        reasons[-1] += "; the results below cover only the edges that resolved"
    by_hand = sum(len(move.unresolved) for move in a.moves)
    if by_hand:
        reasons.append(f"{by_hand} place(s) to rewrite by hand; the results assume you do")
    return f"# PARTIAL: {'; '.join(reasons)}"


def _simulate_to_text(result: SimulateReport) -> str:
    a = result.applied
    lines = _simulate_applied_lines(a)
    lines.append("")
    if a.coverage == "none":
        # Every number below would describe the unchanged graph: a `+0.000` that
        # reads as "this edit is free" when no edit was simulated.
        lines.append(f"# summary: {result.summary.headline}")
        return "\n".join(lines)
    if a.coverage == "partial":
        lines.append(_simulate_partial_line(a))
    lines.extend(_summary_to_text(result.summary))

    lines.append("")
    lines.extend(_score_delta_lines(result.score_delta, "# would-be score deltas:"))
    p = result.propagation_cost
    lines.append(f"  {'blast radius':11s} {p.before:.3f} -> {p.after:.3f} ({p.delta:+.3f})")
    lines.extend(
        _added_block(
            "# why an axis did not move:",
            [f"  {u.axis:11s} {u.reason}" for u in result.unmoved_axes],
        )
    )
    lines.extend(_simulate_added_lines(result))
    return "\n".join(lines)


def _move_lines(move) -> list[str]:
    count = len(move.modules)
    lines = [f"  moved {move.source} -> {move.target} ({count} module{'' if count == 1 else 's'})"]
    lines.extend(f"  + new package: {name}" for name in move.new_packages)
    for site in move.unresolved:
        where = f"{site.module}:{site.line}" if site.line else site.module
        lines.append(f"  ! unresolved rewrite: {where}: {site.reason}")
    return lines


def _simulate_applied_lines(a) -> list[str]:
    lines = [
        f"# simulation (no files written): +{len(a.added_edges)} / -{len(a.removed_edges)} edge(s)"
    ]
    suggestions = _hint_map(a.unresolved_hints)
    for name in a.unresolved:
        lines.append(f"  ! unresolved endpoint: {name}{_did_you_mean_suffix(name, suggestions)}")
    for item in a.rejected:
        lines.append(f"  ! rejected: {item}")
    for note, edges in (
        ("no-op add (edge already exists)", a.no_op_adds),
        ("no-op remove (edge absent)", a.no_op_removes),
    ):
        for e in edges:
            lines.append(f"  ~ {note}: {e.source} -> {e.target}")
    for move in a.moves:
        lines.extend(_move_lines(move))
    return lines


def _simulate_added_lines(result: SimulateReport) -> list[str]:
    cycles = result.cycles.added
    back = result.new_back_edges
    violations = result.violations.added
    # Listed unconditionally, like the blocks above, NOT left to the ranked
    # summary. `simulate` has no --top-n and takes the default cap of 5, and a
    # whole-rule reach item carries risk 0.0 (it names no module to weight), so
    # it is the first thing evicted from the top-5 exactly when a simulation has
    # a lot going on. "Would removing this import break a required-reach rule?"
    # is a question simulate exists to answer; it must not depend on ranking.
    required = result.required_violations.added
    sdp = result.sdp_violations.added
    return [
        *_added_block(
            f"# new cycles (+{len(cycles)}):", [f"  + {', '.join(c.modules)}" for c in cycles]
        ),
        *_added_block(
            "# now part of a larger cycle:",
            [f"  ~ {', '.join(c.modules)}" for c in result.cycles.grown],
        ),
        *_simulate_import_time_lines(result.cycles),
        *_added_block(
            f"# cycle-closing edges (+{len(back)}):",
            [f"  + {e.source} -> {e.target}" for e in back],
        ),
        *_added_block(
            f"# new layer violations (+{len(violations)}):",
            [f"  + {_edge_under_rule(v)}" for v in violations],
        ),
        *_added_block(
            f"# new required-reach violations (+{len(required)}):",
            [f"  + {v.detail}" for v in required],
        ),
        *_added_block(
            f"# new SDP violations (+{len(sdp)}):",
            [_sdp_added_line(v) for v in sdp],
        ),
    ]


def _edge_lines(e: CycleEdge) -> str:
    """`(line: 3)` for an import edge; `(call at line: 3)` when only a call makes the edge."""
    if e.lines or not e.call_lines:
        return _format_lines(e.lines)
    return f"(call at {_format_lines(e.call_lines)[1:]}"


def _cycle_text_lines(c: Cycle, excluded: int | None) -> list[str]:
    """One cycle's block of `archy cycles` text: modules, edges, and the notes on them."""
    kind = ""
    if not c.import_time:
        kind = f" ({'deferred: ' if c.deferred_edges else ''}no import-time path)"
    lines = [f"\nCycle of {len(c.modules)} module(s){kind}:"]
    lines.extend(f"  - {m}" for m in c.modules)
    lines.append("Edges:")
    for e in c.edges:
        mark = "  [deferred]" if e.deferred else ""
        lines.append(
            f"  {_location(e.path, e.lines or e.call_lines)}{e.source} -> {e.target}  "
            f"{_edge_lines(e)}{mark}{format_names(e.names)}"
        )
    if excluded is None and c.type_checking_edges:
        lines.append(
            f"  # {c.type_checking_edges} of {len(c.edges)} edge(s) exist only under "
            "`if TYPE_CHECKING:`; --exclude-type-checking (or archy.yaml "
            "`exclude_type_checking_imports: true`) leaves them out."
        )
    return lines


def _cycles_to_text(
    cycles: list[Cycle],
    min_size: int,
    *,
    excluded: int | None = None,
    no_modules: str | None = None,
    namespace_gaps: tuple[NamespaceGap, ...] = (),
    modules_scanned: int | None = None,
) -> str:
    """`excluded` is None when TYPE_CHECKING exclusion was off, else the edge count left out.

    `no_modules` is the reason a scan found nothing to check (#523); it replaces
    "No cycles found", which would read as a clean pass over nothing.
    """
    if no_modules is not None:
        return f"# {no_modules}."
    note = (
        ""
        if excluded is None
        else f"; {excluded} TYPE_CHECKING-only edge(s) excluded (--exclude-type-checking)"
    )
    warnings = _namespace_gap_lines(namespace_gaps)
    if not cycles:
        seen = "" if modules_scanned is None else f" in {modules_scanned} module(s)"
        return "\n".join([f"# No cycles found{seen} (min_size={min_size}){note}.", *warnings])
    lines = [f"# {len(cycles)} cycle(s) found{note}"]
    for c in cycles:
        lines.extend(_cycle_text_lines(c, excluded))
    return "\n".join([*lines, *warnings])

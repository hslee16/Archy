"""Text and JSON helpers several command renderers share: locations, gates, deltas, summaries.

archy:mirrored-by _added_block -> archy.cli_render_conventions,
                  archy.cli_render_history,
                  _did_you_mean_suffix -> archy.cli_render_graph,
                  archy.cli_render_history, _distribution -> archy.cli_render_check,
                  archy.cli_render_conventions,
                  _format_lines -> archy.cli_render_check, archy.cli_render_contracts,
                  archy.cli_render_graph, archy.cli_render_history,
                  _gate_row -> archy.cli_render_check, archy.cli_render_conventions,
                  _hint_map -> archy.cli_render_graph, archy.cli_render_history,
                  _json_names -> archy.cli_render_check, archy.cli_render_history,
                  _location -> archy.cli_render_check, archy.cli_render_history,
                  _name_is_the_rule -> archy.cli_render_check,
                  archy.cli_render_conventions, _rule_of -> archy.cli_render_check,
                  archy.cli_render_history, _unreadable_note -> archy.cli_conventions,
                  archy.cli_git, archy.cli_graph, archy.cli_history
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from pydantic import BaseModel

from archy.conventions_models import BaseFamily, Gate, SharedConstant
from archy.diff_models import (
    DiffSummary,
    ScoreDelta,
)
from archy.graph_models import UnresolvedHint
from archy.layers_models import Violation
from archy.state_paths import printable


def _format_lines(lines: tuple[int, ...]) -> str:
    label = "lines" if len(lines) > 1 else "line"
    text = ", ".join(str(n) for n in lines) or "?"
    return f"({label}: {text})"


def _json_names(names: tuple[str, ...] | None) -> list[str] | None:
    """An edge's names for CLI JSON; null stays null, which means unknown."""
    return None if names is None else list(names)


def _name_is_the_rule(family: BaseFamily) -> bool:
    """Whether enough members share a suffix for the name to be the convention."""
    return family.suffix_agreement >= 0.8


def _distribution(constant: SharedConstant) -> str:
    """`1x2, 2x1`: each value and how many sites set it."""
    return ", ".join(f"{value}x{count}" for value, count in constant.distribution)


def _rule_of(violation: Violation) -> str:
    return f"{violation.rule.from_layer} -> {violation.rule.to_layer}"


def _edge_under_rule(violation: Violation) -> str:
    """The offending edge, then the rule it breaks, and why, in brackets."""
    why = f"; reason: {violation.rule.reason}" if violation.rule.reason else ""
    return f"{violation.source} -> {violation.target}  ({_rule_of(violation)}{why})"


def _location(path: str, lines: tuple[int, ...]) -> str:
    """`path:line: ` for a finding's first import line (#522), or "" when unknown.

    The `path:line:` shape is what editors, vim quickfix, reviewdog and GitHub
    problem matchers already read, so a finding can be clicked through to the
    offending import. Only a prefix: the module names and `(line: N)` stay, so
    anything grepping today's output keeps working. An old snapshot has no path,
    and an edge with no recorded line has nothing to point at; both print as before.
    """
    return f"{path}:{lines[0]}: " if path and lines else ""


def _hint_map(hints: Sequence[UnresolvedHint]) -> dict[str, tuple[str, ...]]:
    return {h.ref: h.did_you_mean for h in hints}


def _did_you_mean_suffix(ref: str, by_ref: Mapping[str, Sequence[str]]) -> str:
    """`  (did you mean a, b?)` when `ref` has near misses, else nothing."""
    return f"  (did you mean {', '.join(by_ref[ref])}?)" if ref in by_ref else ""


def _gate_to_dict(gate: dict, tolerance: float) -> dict:
    delta = gate["delta"]
    return {
        "previous": gate["previous"],
        "previous_commit": gate["previous_commit"],
        "previous_timestamp": gate["previous_timestamp"],
        "current": gate["current"],
        "delta": delta,
        "tolerance": tolerance,
        "passed": gate["passed"],
        "reason": gate["reason"],
    }


def _gate_to_text(gate: dict, tolerance: float) -> str:
    verdict = "PASS" if gate["passed"] else "FAIL"
    if gate["delta"] is None:
        return f"# strict: {verdict}  {gate['reason']}"
    delta = gate["delta"]
    direction = "improved" if delta > 0 else "dropped"
    shown = f"{delta:+.3f}"
    if delta == 0:
        change = "no change"
    elif shown in ("+0.000", "-0.000"):
        change = f"{direction} by less than 0.001"
    else:
        change = f"{direction} {shown}"
    prev_label = printable(gate.get("previous_commit") or "?")[:7]
    return (
        f"# strict: {verdict}  "
        f"{gate['previous']:.3f} ({prev_label}) -> {gate['current']:.3f}  "
        f"({change}, tolerance {tolerance:.3f}) {gate['reason']}"
    )


def _indent_block(block: str) -> list[str]:
    # Per LINE, not per block: these renderers emit multi-line text and a
    # single strip() left every continuation flush against the margin,
    # which reads as a new section rather than the rest of a sentence.
    return ["  " + ln.lstrip("# ").rstrip() for ln in block.split("\n") if ln.strip()]


def _score_delta_lines(delta: ScoreDelta, header: str) -> list[str]:
    """One signed line per score axis, under ``header``, for `diff` and `simulate`.

    The axes come from ``ScoreDelta``'s own fields, in declaration order, so a
    new axis shows up in both renderers without editing either (#335).
    """
    return [header] + [
        f"  {name:11s} {getattr(delta, name):+.3f}" for name in ScoreDelta.model_fields
    ]


def _dumped(models: Iterable[BaseModel]) -> list[dict]:
    """Each model as its JSON-ready dict, in order."""
    return [model.model_dump() for model in models]


def _summary_to_text(summary: DiffSummary) -> list[str]:
    regressions = [
        line
        for item in summary.top_regressions
        for line in (f"  risk={item.risk:.2f}  {item.description}", f"      ? {item.prompt}")
    ]
    improvements = [
        f"  risk={item.risk:.2f}  {item.description}" for item in summary.top_improvements
    ]
    return [
        f"# summary: {summary.headline}",
        *_added_block("## top regressions (risk-weighted):", regressions),
        *_added_block("## top improvements (risk-weighted):", improvements),
    ]


def _added_block(header: str, rows: list[str]) -> list[str]:
    """A blank line, the header and the rows, or nothing when there are no rows."""
    return ["", header, *rows] if rows else []


def _gate_row(gate: Gate) -> str:
    # `os.abort()` takes no status, so there is none to be unknown.
    code = "" if gate.kind == "os.abort" else "?" if gate.code is None else str(gate.code)
    where = f"{gate.module}:{gate.function}"
    suffix = "  [command]" if gate.is_command else ""
    call = f"{gate.kind}({code})"
    return f"  {where:<34} {call:<18} {gate.control}{suffix}"


def _shown(total: int, top_n: int) -> str:
    """`(150; showing 12, --top 150 for the rest)`, or just `(12)` when nothing is hidden.

    🔴 A reader who is told "showing 12" and not told how to see the other 138
    cannot tell a missing fact from an unranked one, so absence from the list
    proves nothing to them. Measured: 24 pieces of real agent reasoning, all
    chosen because this command could in principle answer them, scored 0 -- and
    both blind readers named truncation, not the analysis, as the reason. The
    number was computed and then withheld. Printing the way to ask for it costs
    one clause.
    """
    if total <= top_n:
        return f"({total})"
    return f"({total}; showing {top_n}, --top {total} for the rest)"


def _unreadable_note(dirs: Iterable[str]) -> str:
    """The text line for directories the scan could not list; "" when it read all."""
    named = ", ".join(dirs)
    return (
        f"\n# could not list: {named}; modules under them are missing from this scan"
        if named
        else ""
    )

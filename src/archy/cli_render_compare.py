"""Text and Markdown for `score --compare-to`: findings first, the score second (#604).

Both formats build a finding row from the same functions; `code` is how a name
taken from the scanned project is quoted. Markdown is meant to be pasted into a
pull request, where such a name must not turn into markup or a mention.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from archy.cycles import Cycle
from archy.diff_models import removed_of
from archy.health_models import Finding
from archy.layers_models import ReachViolation, SdpViolation, Violation
from archy.score_compare import REGRESSION
from archy.score_compare_models import ScoreComparison, within_noise
from archy.smell_compare import WorsenedSmell

_Code = Callable[[str], str]

_AXES = ("modularity", "acyclicity", "depth", "equality", "complexity")
# Markdown is the PR comment. Acyclicity is left out of its tables, where it was
# nearly always 1.0; a new cycle is still listed by name.
_MARKDOWN_AXES = tuple(a for a in _AXES if a != "acyclicity")
# Markdown only: rows per list and names per cycle. What is left out is counted.
_MAX_LISTED = 20
_MAX_MEMBERS = 10
_MAX_TEXT = 300


def _plain(value: str) -> str:
    return value


def _code(value: str, *, cap: int | None = _MAX_TEXT) -> str:
    """One line, no backticks, capped, in a code span."""
    cleaned = re.sub(r"[`\r\n\t]+", " ", value).strip()
    if cap is not None and len(cleaned) > cap:
        cleaned = cleaned[:cap] + "..."
    return f"`{cleaned}`"


def _unlinked(note: str) -> str:
    """archy's own `#N` ticket numbers, quoted: pasted bare, GitHub links the reader's issue N."""
    return re.sub(r"#\d+", r"`\g<0>`", note)


def _at(path: str, lines: tuple[int, ...], code: _Code) -> str:
    return f"{code(f'{path}:{lines[0]}')} " if path and lines else ""


def _capped(names: Iterable[str], code: _Code) -> str:
    """The names in a row. Markdown, which is posted on a pull request, lists ten at most."""
    members = list(names)
    more = ""
    if code is _code and len(members) > _MAX_MEMBERS:
        more = f" and {len(members) - _MAX_MEMBERS} more"
        members = members[:_MAX_MEMBERS]
    return f"{', '.join(code(m) for m in members)}{more}"


def _unscanned(modules: Iterable[str], removed: tuple[str, ...], code: _Code) -> str:
    """What a resolved row adds when the scan no longer holds modules of its (#1264)."""
    gone = removed_of(modules, removed)
    return f" (no longer scanned: {_capped(gone, code)})" if gone else ""


def _cycle_row(cycle: Cycle, code: _Code, removed: tuple[str, ...] = ()) -> str:
    gone = _unscanned(cycle.modules, removed, code)
    return f"cycle: {_capped(cycle.modules, code)}{gone}"


def _violation_row(v: Violation, code: _Code, *, current: bool, gone: str = "") -> str:
    at = _at(v.path, v.lines, code) if current else ""
    rule = f"{v.rule.from_layer} -> {v.rule.to_layer}"
    reason = f": {code(v.rule.reason)}" if v.rule.reason else ""
    edge = code(f"{v.source} -> {v.target}")
    return f"layer violation: {at}{edge} (rule {code(rule)}{reason}){gone}"


def _sdp_row(v: SdpViolation, code: _Code, *, current: bool) -> str:
    at = _at(v.path, v.lines, code) if current else ""
    return f"stable-dependencies violation: {at}{code(f'{v.source} -> {v.target}')}"


def _reach_row(v: ReachViolation, code: _Code, *, current: bool) -> str:
    if current:
        return f"required reach: {code(v.detail)}"
    target = code(v.rule.must_reach)
    if v.module is None:
        # The rule could not fire at the base. It may fire now and fail, so say nothing
        # about whether anything reaches the target.
        return (
            f"required reach: the report that the rule {code(v.rule.describe_source())} "
            f"must reach {target} could not fire is gone"
        )
    # A fix, a deleted module and a removed rule all end here, so say only what is known.
    return (
        f"required reach: the failure of {code(v.module)} to reach {target} is no longer reported"
    )


def _smell_row(f: Finding, code: _Code) -> str:
    return f"smell: {code(f'{f.path}:{f.line}')} {code(f.function)}: {f.reason}"


def _worsened_row(w: WorsenedSmell, code: _Code) -> str:
    where = f"{code(f'{w.path}:{w.line}')} {code(w.function)}"
    return f"smell: {where}: {w.smell} {w.before} -> {w.after} {w.unit}"


def _rows(c: ScoreComparison, side: str, code: _Code) -> list[str]:
    current = side == "added"
    cycles_gone = () if current else c.cycles.removed_modules
    ends_gone = () if current else c.violations.removed_modules
    smells = () if c.smells is None else (c.smells.gained if current else c.smells.cleared)
    return [
        *(_cycle_row(x, code, cycles_gone) for x in getattr(c.cycles, side)),
        *(
            _violation_row(
                x, code, current=current, gone=_unscanned((x.source, x.target), ends_gone, code)
            )
            for x in getattr(c.violations, side)
        ),
        *(_sdp_row(x, code, current=current) for x in getattr(c.sdp_violations, side)),
        *(_reach_row(x, code, current=current) for x in getattr(c.required_violations, side)),
        *(_smell_row(x, code) for x in smells),
    ]


def _finding_groups(c: ScoreComparison, code: _Code) -> list[tuple[str, list[str]]]:
    hidden = () if c.smells is None else c.smells.newly_suppressed
    exposed = () if c.smells is None else c.smells.newly_unsuppressed
    worsened = () if c.smells is None else c.smells.worsened
    groups = [
        ("Added", _rows(c, "added", code)),
        ("Resolved", _rows(c, "resolved", code)),
        ("Now part of a larger cycle", [_cycle_row(x, code) for x in c.cycles.grown]),
        (
            "Cycles that can now fail at import",
            [_cycle_row(x, code) for x in c.cycles.became_import_time],
        ),
        (
            "Cycles with no import-time path now",
            [_cycle_row(x, code) for x in c.cycles.became_deferred],
        ),
        ("Newly hidden by `# archy: disable`", [_smell_row(f, code) for f in hidden]),
        ("No longer suppressed", [_smell_row(f, code) for f in exposed]),
        ("Smells that grew", [_worsened_row(w, code) for w in worsened]),
    ]
    return [(title, rows) for title, rows in groups if rows]


def _delta(value: float) -> str:
    return f"+{value:.4f}" if value > 0 else f"{value:.4f}"


def _direction(value: float) -> str:
    if within_noise(value):
        return "unchanged"
    return "up" if value > 0 else "down"


def _verdict(c: ScoreComparison) -> str:
    if c.verdict == REGRESSION:
        return f"{c.verdict} (a drop of more than {c.tolerance:g})"
    return str(c.verdict)


def _caveat(c: ScoreComparison) -> str:
    """What follows a verdict or a count on its own line; empty when nothing applies."""
    return f" (CAUTION: {c.verdict_caveat})" if c.verdict_caveat else ""


def _unread(c: ScoreComparison, code: _Code) -> list[tuple[str, tuple[str, ...]]]:
    """What a scan could not read, with the consequence, for each side that has any."""
    sides = (
        ("did not parse cleanly in the current tree", c.unparsed_files),
        ("could not be listed in the current tree", c.unreadable_dirs),
        (f"did not parse cleanly at {code(c.ref)}", c.base_unparsed_files),
        (f"could not be listed at {code(c.ref)}", c.base_unreadable_dirs),
    )
    return [(what, names) for what, names in sides if names]


def _compare_to_text(c: ScoreComparison) -> str:
    lines = [f"# archy score, compared with {c.ref}"]
    if c.not_compared is not None:
        lines.append(f"# NOT COMPARED: {c.not_compared}")
        lines.append(f"# current score: {c.current.overall:.4f}")
        lines.extend(f"  {a:<11} {getattr(c.current, a):.4f}" for a in _AXES)
    else:
        lines.extend(_text_findings(c))
        lines.extend(_text_score(c))
    lines.extend(
        f"# warning: {len(names)} path(s) {what}: {', '.join(names)}"
        for what, names in _unread(c, _plain)
    )
    lines.extend(f"# warning: {warning}" for warning in c.namespace_warnings)
    lines.extend(f"# note: {note}" for note in c.notes)
    return "\n".join(lines)


def _text_findings(c: ScoreComparison) -> list[str]:
    counts = f"{c.findings_added} added, {c.findings_resolved} resolved"
    lines = ["", f"# findings: {counts}{_caveat(c)}"]
    for title, rows in _finding_groups(c, _plain):
        lines.append(f"## {title} ({len(rows)})")
        lines.extend(f"  {row}" for row in rows)
    return lines


def _text_score(c: ScoreComparison) -> list[str]:
    assert c.base is not None and c.delta is not None
    lines = [
        "",
        f"# score: {c.base.overall:.4f} -> {c.current.overall:.4f} "
        f"({_delta(c.delta.overall)}), {_verdict(c)}{_caveat(c)}",
    ]
    for axis in _AXES:
        change = getattr(c.delta, axis)
        lines.append(
            f"  {axis:<11} {getattr(c.base, axis):.4f} -> {getattr(c.current, axis):.4f} "
            f"({_delta(change)}, {_direction(change)})"
        )
    lines.append(f"# modules: {c.base_modules} -> {c.current_modules}")
    return lines


def _compare_to_markdown(c: ScoreComparison) -> str:
    if c.not_compared is None:
        body = [*_markdown_findings(c), "", *_markdown_score(c)]
    else:
        body = _markdown_not_compared(c)
    lines = [
        f"## Architecture compared with {_code(c.ref)} (archy)",
        "",
        *body,
        *_markdown_unread(c),
        *_markdown_notes(c),
    ]
    return "\n".join(lines)


def _markdown_not_compared(c: ScoreComparison) -> list[str]:
    assert c.not_compared is not None
    return [
        f"**Not compared:** {_code(c.not_compared)}",
        "",
        f"Current score: **{c.current.overall:.4f}**",
        "",
        "| Axis | current |",
        "|------|--------:|",
        *(f"| {a} | {getattr(c.current, a):.4f} |" for a in _MARKDOWN_AXES),
    ]


def _markdown_unread(c: ScoreComparison) -> list[str]:
    lines: list[str] = []
    for what, names in _unread(c, _code):
        shown = ", ".join(_code(n) for n in names[:_MAX_LISTED])
        more = len(names) - _MAX_LISTED
        tail = f" and {more} more" if more > 0 else ""
        lines += ["", f"**Warning:** {len(names)} path(s) {what}: {shown}{tail}"]
    return lines


def _markdown_notes(c: ScoreComparison) -> list[str]:
    # A warning is longer than a name, so it is quoted without the name's cap.
    bullets = [
        *(_code(w, cap=None) for w in c.namespace_warnings),
        *(_unlinked(note) for note in c.notes),
    ]
    return ["", *(f"- {bullet}" for bullet in bullets)] if bullets else []


def _markdown_findings(c: ScoreComparison) -> list[str]:
    lines = [
        "### Findings",
        "",
        f"**{c.findings_added} added, {c.findings_resolved} resolved**{_caveat(c)}",
    ]
    for title, rows in _finding_groups(c, _code):
        lines += ["", f"{title} ({len(rows)}):", ""]
        lines += [f"- {row}" for row in rows[:_MAX_LISTED]]
        if len(rows) > _MAX_LISTED:
            lines.append(f"- ... and {len(rows) - _MAX_LISTED} more not shown")
    return lines


def _markdown_score(c: ScoreComparison) -> list[str]:
    assert c.base is not None and c.delta is not None
    lines = [
        "### Score",
        "",
        f"**Overall: {c.base.overall:.4f} -> {c.current.overall:.4f} "
        f"({_delta(c.delta.overall)})**, {_verdict(c)}{_caveat(c)}",
        "",
        "| Axis | base | current | change |",
        "|------|-----:|--------:|-------:|",
    ]
    for axis in _MARKDOWN_AXES:
        change = getattr(c.delta, axis)
        lines.append(
            f"| {axis} | {getattr(c.base, axis):.4f} | {getattr(c.current, axis):.4f} "
            f"| {_delta(change)} ({_direction(change)}) |"
        )
    lines += [
        "",
        f"Modules: {c.base_modules} -> {c.current_modules}. The score is normalized, so it can "
        "move because the code grew. A report only; nothing fails on it.",
    ]
    return lines

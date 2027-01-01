"""Renderers for the git-history commands: hotspots, coupling, duplicates, what-to-refactor-next.

archy:mirrored-by _coupling_to_text -> archy.cli, archy.cli_git,
                  _duplicates_to_text -> archy.cli, archy.cli_git,
                  _hotspots_to_text -> archy.cli, archy.cli_git
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from archy.cli_render_common import _dumped
from archy.coupling import (
    CouplingPair,
)
from archy.duplicates import (
    NEAR_TRUNCATED_NOTE,
    DuplicateGroup,
    with_truncation,
)
from archy.hotspots import FunctionHotspot, Hotspot
from archy.refactor import (
    RefactorPriority,
)
from archy.refactor_lens import RefactorNoteInputs, refactor_note
from archy.refactor_notes import (
    EMPTY_SCAN_NOTE,
    SHALLOW_HISTORY_NOTE,
    empty_window_note,
    function_hotspots_note,
    with_shallow_note,
)


class _HistoryFlags(BaseModel):
    """Scan context: module count and the history limits on this answer."""

    model_config = ConfigDict(frozen=True)

    empty_window: bool = False
    shallow: bool = False
    modules_scanned: int | None = None


_NO_FLAGS = _HistoryFlags()


def _with_shallow_footer(lines: list[str], shallow: bool) -> list[str]:
    """`lines` plus the shallow-history caveat as a trailing comment line (#756)."""
    return [*lines, "", f"# {SHALLOW_HISTORY_NOTE}"] if shallow else lines


def _hotspots_note(rows: list[Hotspot], *, since: str | None, flags: _HistoryFlags) -> str | None:
    """Explain an empty hotspot list (naming an empty --since window) and a shallow clone."""
    if flags.modules_scanned == 0:
        return with_shallow_note(EMPTY_SCAN_NOTE, flags.shallow)
    if rows:
        return with_shallow_note(None, flags.shallow)
    if flags.empty_window and since:
        return with_shallow_note(empty_window_note(since), flags.shallow)
    suffix = f" since {since}" if since else ""
    return with_shallow_note(
        f"No hotspots found{suffix} (need both cc_sum > 0 and churn > 0).", flags.shallow
    )


def _hotspots_to_dict(
    rows: list[Hotspot],
    *,
    top_n: int,
    since: str | None,
    flags: _HistoryFlags = _NO_FLAGS,
) -> dict:
    return {
        "since": since,
        "modules_scanned": flags.modules_scanned,
        "total": len(rows),
        "shown": min(top_n, len(rows)),
        "hotspots": [r.model_dump() for r in rows[:top_n]],
        "note": _hotspots_note(rows, since=since, flags=flags),
        "shallow_history": flags.shallow,
    }


def _function_hotspots_to_dict(file: str, rows: list[FunctionHotspot], *, top_n: int) -> dict:
    return {
        "function_file": file,
        "unparsed_files": [],
        "unreadable_dirs": [],
        "total": len(rows),
        "shown": min(top_n, len(rows)),
        "functions": [r.model_dump() for r in rows[:top_n]],
        "note": function_hotspots_note(file, len(rows)),
    }


def _function_hotspots_to_text(file: str, rows: list[FunctionHotspot], *, top_n: int) -> str:
    note = function_hotspots_note(file, len(rows))
    if not rows:
        return f"# {note}"
    shown = rows[:top_n]
    lines = [
        f"# {len(rows)} function(s) in {file}; showing top {len(shown)}",
        "",
        "  score  commits  cyclomatic  lines        function",
    ]
    for r in shown:
        span = f"{r.line}-{r.end_line}"
        lines.append(
            f"  {r.score:>5}  {r.commits:>7}  {r.cyclomatic:>10}  {span:<11}  {r.function}"
        )
    lines.extend(["", f"# {note}"])
    return "\n".join(lines)


def _count_header(count: int, noun: str, shown: int, since: str | None) -> str:
    """`# N <noun>; showing top M`, plus ` since <ref>` when the history was bounded."""
    header = f"# {count} {noun}; showing top {shown}"
    return f"{header} since {since}" if since else header


def _hotspots_to_text(
    rows: list[Hotspot],
    *,
    top_n: int,
    since: str | None,
    flags: _HistoryFlags = _NO_FLAGS,
) -> str:
    if not rows:
        note = _hotspots_note(rows, since=since, flags=flags)
        return f"# {note}"
    shown = rows[:top_n]
    lines = [
        _count_header(len(rows), "hotspot(s)", len(shown), since),
        "",
        "  score  churn  cc_sum  module",
    ]
    for r in shown:
        lines.append(f"  {r.score:>5}  {r.churn:>5}  {r.cc_sum:>6}  {r.module}")
    return "\n".join(_with_shallow_footer(lines, flags.shallow))


def _coupling_note(
    rows: list[CouplingPair],
    *,
    min_support: int,
    since: str | None,
    empty_window: bool = False,
) -> str | None:
    """Machine-readable explanation for the empty case (mirrors refactor_notes.fused_refactor_note).

    An empty list is a real answer: either the history is too short to clear
    `--min-support`, or every co-changing pair already has a structural edge (so
    the graph already captures it). Say which lever to relax rather than imply
    the project has no coupling. An empty --since window is named separately so
    it is not mistaken for "no hidden coupling"."""
    if rows:
        return None
    if empty_window and since:
        return empty_window_note(since)
    suffix = f" since {since}" if since else ""
    return (
        f"No structurally-unconnected module pairs co-change above the thresholds{suffix}. "
        "Lower --min-support / --min-confidence to widen, or the graph already "
        "captures the coupling as import/call edges."
    )


def _coupling_note_flagged(
    rows: list[CouplingPair], *, min_support: int, since: str | None, flags: _HistoryFlags
) -> str | None:
    """`_coupling_note` plus the shallow-history caveat."""
    if flags.modules_scanned == 0:
        return with_shallow_note(EMPTY_SCAN_NOTE, flags.shallow)
    note = _coupling_note(
        rows, min_support=min_support, since=since, empty_window=flags.empty_window
    )
    return with_shallow_note(note, flags.shallow)


def _coupling_to_dict(
    rows: list[CouplingPair],
    *,
    top_n: int,
    since: str | None,
    min_support: int,
    flags: _HistoryFlags = _NO_FLAGS,
) -> dict:
    return {
        "since": since,
        "min_support": min_support,
        "modules_scanned": flags.modules_scanned,
        "total": len(rows),
        "shown": min(top_n, len(rows)),
        "pairs": [r.model_dump() for r in rows[:top_n]],
        "note": _coupling_note_flagged(rows, min_support=min_support, since=since, flags=flags),
        "shallow_history": flags.shallow,
    }


def _coupling_to_text(
    rows: list[CouplingPair],
    *,
    top_n: int,
    since: str | None,
    min_support: int,
    flags: _HistoryFlags = _NO_FLAGS,
) -> str:
    if not rows:
        note = _coupling_note_flagged(rows, min_support=min_support, since=since, flags=flags)
        return f"# {note}"
    shown = rows[:top_n]
    lines = [
        _count_header(len(rows), "hidden-coupling pair(s)", len(shown), since),
        "",
        "  conf  commits  modules (no import/call edge)",
    ]
    for r in shown:
        lines.append(f"  {r.confidence:>4.2f}  {r.support:>7}  {r.module_a} <-> {r.module_b}")
    return "\n".join(_with_shallow_footer(lines, flags.shallow))


def _duplicates_note(
    dups: list[DuplicateGroup], *, min_nodes: int, modules_scanned: int, variant_count: int = 0
) -> str | None:
    """Explain an empty primary tier (mirrors the CLI/MCP note pattern).

    Speaks to the primary "likely duplicate" tier only; if the semantic de-noiser
    demoted everything to the variant tier, say so rather than imply nothing was
    found at all."""
    if modules_scanned == 0:
        return EMPTY_SCAN_NOTE
    if dups:
        return None
    note = (
        f"No likely-duplicate function bodies of >= {min_nodes} normalized nodes found; "
        "lower --min-nodes to widen the search."
    )
    if variant_count:
        note += (
            f" ({variant_count} likely-intentional variant(s) were found but demoted: "
            "same-class siblings, boilerplate, test/vendored copies, or independent "
            "copies that never co-change.)"
        )
    return note


def _truncation_marked(payload: dict, truncated: bool) -> dict:
    """The duplicates JSON, saying whether the near-miss pass got to the end."""
    note = with_truncation(payload["note"], truncated)
    return {**payload, "near_truncated": truncated, "note": note}


def _text_with_truncation(text: str, truncated: bool) -> str:
    # Also when there is no near-miss section, where silence would read as "none".
    return f"{text}\n\n# {NEAR_TRUNCATED_NOTE}" if truncated else text


def _duplicate_group_lines(group: DuplicateGroup, *, with_reason: bool) -> list[str]:
    """Render one cluster: a header row for the first member, then one row per other."""
    reason = f"  {(group.variant_reason or ''):<10}" if with_reason else ""
    pad = f"  {'':<10}" if with_reason else ""
    first, *rest = group.members
    lines = [
        f"  {group.redundancy:>6}  {group.size:>4}  {group.member_count:>5}{reason}  "
        f"{first.module}:{first.line} {first.qualified_name}"
    ]
    lines.extend(
        f"  {'':>6}  {'':>4}  {'':>5}{pad}  {m.module}:{m.line} {m.qualified_name}" for m in rest
    )
    return lines


def _in_category(rows: list[DuplicateGroup], category: str) -> list[DuplicateGroup]:
    return [g for g in rows if g.category == category]


def _duplicates_to_dict(
    rows: list[DuplicateGroup],
    *,
    top_n: int,
    min_nodes: int,
    modules_scanned: int,
    unparsed: tuple[str, ...] = (),
    unreadable: tuple[str, ...] = (),
) -> dict:
    dups = _in_category(rows, "duplicate")
    variants = _in_category(rows, "variant")
    near = _in_category(rows, "near_miss")
    return {
        "min_nodes": min_nodes,
        "modules_scanned": modules_scanned,
        "unparsed_files": list(unparsed),
        "unreadable_dirs": list(unreadable),
        "total": len(dups),
        "exact_total": sum(1 for g in dups if g.exact),
        "variant_total": len(variants),
        "near_total": len(near),
        "shown": min(top_n, len(dups)),
        "duplicated_functions": sum(g.member_count for g in dups),
        "duplicates": _dumped(dups[:top_n]),
        "variants": _dumped(variants[:top_n]),
        "near_miss": _dumped(near[:top_n]),
        "note": _duplicates_note(
            dups, min_nodes=min_nodes, modules_scanned=modules_scanned, variant_count=len(variants)
        ),
    }


def _section_preamble(out: list[str], header: str, columns: str) -> None:
    """Blank separator (unless first), header, blank line, then the column row."""
    if out:
        out.append("")
    out.append(header)
    out.append("")
    out.append(columns)


def _near_miss_section(out: list[str], header: str, groups: list[DuplicateGroup]) -> None:
    """Render the Type-3 near-miss tier: a `sim` column instead of redund/size."""
    _section_preamble(out, header, "   sim  count  members")
    for g in groups:
        first, *rest = g.members
        out.append(
            f"  {g.similarity or 0:>4.2f}  {g.member_count:>5}  {first.module}:{first.line} "
            f"{first.qualified_name}"
        )
        out.extend(f"  {'':>4}  {'':>5}  {m.module}:{m.line} {m.qualified_name}" for m in rest)


def _duplicates_section(
    out: list[str], header: str, groups: list[DuplicateGroup], *, with_reason: bool
) -> None:
    _section_preamble(
        out, header, f"  redund  size  count  {'reason      ' if with_reason else ''}members"
    )
    for g in groups:
        out.extend(_duplicate_group_lines(g, with_reason=with_reason))


def _duplicates_to_text(
    rows: list[DuplicateGroup], *, top_n: int, min_nodes: int, modules_scanned: int
) -> str:
    dups = _in_category(rows, "duplicate")
    variants = _in_category(rows, "variant")
    near_miss = _in_category(rows, "near_miss")
    out: list[str] = []
    _likely_duplicate_sections(out, dups, top_n=top_n, min_nodes=min_nodes)
    if not dups:
        note = _duplicates_note(
            [], min_nodes=min_nodes, modules_scanned=modules_scanned, variant_count=len(variants)
        )
        out.append(f"# {note}")
    if variants:
        _duplicates_section(
            out,
            f"# {len(variants)} likely-intentional variant(s) (same-class / boilerplate / "
            f"test / vendored / independent; showing top {min(top_n, len(variants))})",
            variants[:top_n],
            with_reason=True,
        )
    if near_miss:
        _near_miss_section(
            out,
            f"# {len(near_miss)} possible near-miss (Type-3, gapped) cluster(s) (LOWER confidence; "
            f"showing top {min(top_n, len(near_miss))})",
            near_miss[:top_n],
        )
    return "\n".join(out)


def _likely_duplicate_sections(
    out: list[str], dups: list[DuplicateGroup], *, top_n: int, min_nodes: int
) -> None:
    """The primary tier: byte-identical clusters first, then same-shape ones."""
    exact = [g for g in dups if g.exact]
    near = [g for g in dups if not g.exact]
    if exact:
        _duplicates_section(
            out,
            f"# {len(exact)} exact duplicate(s) (byte-identical; high confidence); "
            f"showing top {min(top_n, len(exact))} (min-nodes {min_nodes})",
            exact[:top_n],
            with_reason=False,
        )
    if near:
        _duplicates_section(
            out,
            f"# {len(near)} likely duplicate(s) (same shape, differ by names/values); "
            f"showing top {min(top_n, len(near))}",
            near[:top_n],
            with_reason=False,
        )


class _RefactorView(BaseModel):
    """What the JSON and text renderers of `what-to-refactor-next` share."""

    model_config = ConfigDict(frozen=True)

    top_n: int
    min_risk: float
    git_available: bool | None
    since: str | None = None
    unparsed_files: tuple[str, ...] = ()
    unreadable_dirs: tuple[str, ...] = ()
    lens: str = "fused"
    missing_git: str = ""
    git_reason: str | None = None
    no_commits: bool = False
    flags: _HistoryFlags = _NO_FLAGS


def _refactor_view_note(view: _RefactorView, *, has_rows: bool) -> str | None:
    note = refactor_note(
        RefactorNoteInputs(
            lens=view.lens,
            missing_git=view.missing_git,
            git_reason=view.git_reason,
            has_rows=has_rows,
            modules_scanned=view.flags.modules_scanned,
            min_risk=view.min_risk,
            git_available=view.git_available,
            no_commits=view.no_commits,
            empty_window_since=view.since if view.flags.empty_window else None,
        )
    )
    return with_shallow_note(note, view.flags.shallow)


def _refactor_to_dict(rows: list[RefactorPriority], view: _RefactorView) -> dict:
    return {
        "since": view.since,
        "min_risk": view.min_risk,
        "git_available": view.git_available,
        "modules_scanned": view.flags.modules_scanned,
        "unparsed_files": list(view.unparsed_files),
        "unreadable_dirs": list(view.unreadable_dirs),
        "total": len(rows),
        "shown": min(view.top_n, len(rows)),
        "priorities": [
            r.model_dump()
            | (
                dict.fromkeys(("cc_sum", "churn", "hotspot_score"))
                if view.lens == "structural"
                else {}
            )
            for r in rows[: view.top_n]
        ],
        "note": _refactor_view_note(view, has_rows=bool(rows)),
        "shallow_history": view.flags.shallow,
        # The per-function mode (`archy hotspots --functions`, #902) shares the MCP
        # payload, so these two keys exist here, empty, to keep the surfaces identical.
        "function_file": None,
        "functions": [],
    }


def _refactor_to_text(rows: list[RefactorPriority], view: _RefactorView) -> str:
    if not rows:
        return f"# {_refactor_view_note(view, has_rows=False)}"
    shown = rows[: view.top_n]
    header = f"# {len(rows)} refactor candidate(s); showing top {len(shown)}"
    lines = [header + _refactor_header_suffix(view), ""]
    for i, r in enumerate(shown, 1):
        lines.extend(_refactor_row_lines(i, r, view.lens))
    return "\n".join(_with_shallow_footer(lines, view.flags.shallow))


def _refactor_header_suffix(view: _RefactorView) -> str:
    """What the header adds when the ranking is not the fused one."""
    if view.lens == "structural":
        return " (structural lens)"
    if view.flags.empty_window:
        return " (structural-only: no commits in the --since window)"
    if view.git_available:
        return ""
    if view.no_commits:
        return " (structural-only: no commits yet)"
    if view.git_reason:
        return " (structural-only: git could not read this repository)"
    return " (structural-only: not a git repo or git is unavailable)"


def _refactor_row_lines(i: int, r: RefactorPriority, lens: str) -> list[str]:
    """One text row: under a single lens, the score it is ranked by and that lens's inputs."""
    lenses = "+".join(r.lenses)
    if lens == "behavioral":
        return [
            f"{i}. {r.module}  [{lenses}]  hotspot_score={r.hotspot_score}",
            f"   Behavioral CC x churn: cc_sum={r.cc_sum}, churn={r.churn}.",
        ]
    if lens == "structural":
        return [
            f"{i}. {r.module}  [{lenses}]  priority={r.priority:.3f}",
            f"   Structural edit-risk={r.edit_risk:.3f}; propagation_cost="
            f"{r.propagation_cost:.3f}, fan_in={r.fan_in}, instability={r.instability:.3f}.",
        ]
    return [f"{i}. {r.module}  [{lenses}]  priority={r.priority:.3f}", f"   {r.rationale}"]

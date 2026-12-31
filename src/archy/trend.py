"""ASCII sparkline + last-N table renderer for archy score history.

archy:owns        render_text, sparkline
"""

from __future__ import annotations

from archy.history import HistoryRow, has_mixed_scopes, ordered_rows
from archy.state_paths import printable

# Eight glyphs is enough vertical resolution to read drift in a single
# terminal line without overwhelming the eye, and the standard Unicode
# block-element range (U+2581 lower one-eighth through U+2588 full)
# renders without surprises in every monospace font we care about.
_SPARK_GLYPHS = "▁▂▃▄▅▆▇█"


def render_text(rows: list[HistoryRow], *, last_n: int, skipped: int = 0) -> str:
    if not rows and skipped:
        return f"# No readable archy score history ({skipped} unreadable record(s) skipped)."
    if not rows:
        return "# No archy score history yet. Run `archy score --record` first."

    ordered = ordered_rows(rows)
    window = ordered[-last_n:] if last_n > 0 else ordered
    spark = sparkline([r.overall for r in window])
    summary = f"score: {spark}  ({window[0].overall:.3f} -> {window[-1].overall:.3f})"
    if has_mixed_scopes(window):
        summary = "# mixed scopes: scores are not comparable; sparkline omitted."

    skipped_note = f", {skipped} unreadable skipped" if skipped else ""
    lines = [
        f"# archy trend (last {len(window)} of {len(rows)} records{skipped_note})",
        "",
        summary,
        "",
        f"{'when (UTC)':<17} {'commit':<8} {'scope':<13} {'score':>6} "
        f"{'mod':>5} {'acy':>5} {'dep':>5} {'eq':>5} {'cpx':>5}",
        f"{'-' * 17} {'-' * 8} {'-' * 13} {'-' * 6} "
        f"{'-' * 5} {'-' * 5} {'-' * 5} {'-' * 5} {'-' * 5}",
    ]
    for row in window:
        when = printable(row.timestamp)[:16].replace("T", " ")
        commit = printable(row.commit or "?")[:7]
        # complexity is None on rows written before v0.20; render "-" so the
        # column still aligns rather than swallowing the row.
        cpx = f"{row.complexity:5.3f}" if row.complexity is not None else f"{'-':>5}"
        lines.append(
            f"{when:<17} {commit:<8} {row.scope_label:<13} "
            f"{row.overall:6.3f} {row.modularity:5.3f} {row.acyclicity:5.3f} "
            f"{row.depth:5.3f} {row.equality:5.3f} {cpx}"
        )
    return "\n".join(lines)


def sparkline(values: list[float]) -> str:
    if not values:
        return ""
    if len(values) == 1:
        # A single point has no range; pin to the middle of the glyph scale
        # so the user sees a glyph rather than an empty string.
        return _SPARK_GLYPHS[len(_SPARK_GLYPHS) // 2]

    lo = min(values)
    hi = max(values)
    span = hi - lo
    if span == 0:
        # Constant series: render the middle glyph so the visual is still
        # informative ("flat") rather than suggesting absence of data.
        return _SPARK_GLYPHS[len(_SPARK_GLYPHS) // 2] * len(values)

    glyph_count = len(_SPARK_GLYPHS)
    out: list[str] = []
    for v in values:
        index = round((v - lo) / span * (glyph_count - 1))
        out.append(_SPARK_GLYPHS[index])
    return "".join(out)

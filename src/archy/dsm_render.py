"""Text renderers for a DSM and for a DSM diff.

archy:owns        render_ascii, render_diff_text
archy:mirrored-by render_ascii -> archy.cli_graph, archy.dsm,
                  render_diff_text -> archy.cli_graph, archy.dsm
"""

from __future__ import annotations

from archy.dsm_models import DSM, DSMCell, DSMDiff, Weight


def _cell_glyph(weight: float, mode: Weight) -> str:
    if mode == "imports":
        return "X"
    w = round(weight)
    if w <= 0:
        return "."
    if w < 10:
        return str(w)
    return "+"


def render_ascii(
    dsm: DSM,
    *,
    label_width: int = 24,
    max_nodes: int = 80,
) -> str:
    """Render a DSM as ASCII. Rejects matrices wider than `max_nodes`.

    For larger graphs the caller should re-build with `focus` or
    `package` filters, or switch to JSON. The reject is deliberate:
    ASCII at 200+ columns is unreadable even with horizontal scroll.
    """
    n = len(dsm.ordering)
    if n == 0:
        return "DSM: empty graph (no internal modules after filtering).\n"
    if n > max_nodes:
        return (
            f"DSM: {n} modules exceeds max_nodes={max_nodes} for ASCII rendering. "
            "Re-run with --focus=<module>, --package=<prefix>, or --format=json.\n"
        )

    idx_pad = len(str(n))
    out: list[str] = [f"DSM (n={n}, group={dsm.group_by}, weight={dsm.weight})\n"]
    out.extend(_legend_lines(dsm, idx_pad))
    out.extend(_group_lines(dsm))
    out.extend(_matrix_lines(dsm, label_width))
    return "\n".join(out) + "\n"


def _matrix_lines(dsm: DSM, label_width: int) -> list[str]:
    """The column header, its rule, and one row per module."""
    out: list[str] = []
    n = len(dsm.ordering)
    cell_lookup: dict[tuple[int, int], float] = {(c.row, c.col): c.weight for c in dsm.cells}
    boundaries = _group_boundaries(dsm)
    idx_pad = len(str(n))

    cell_w = max(2, idx_pad + 1)
    label_prefix = " " * (idx_pad + 2 + label_width + 1)

    header_glyphs = [str(i + 1) for i in range(n)]
    out.append(label_prefix + _join_row(header_glyphs, boundaries, cell_w))

    sep_glyphs: list[str] = ["-" * (cell_w - 1) for _ in range(n)]
    out.append(
        label_prefix + _join_row(sep_glyphs, boundaries, cell_w).replace(" ", "-").replace("|", "+")
    )

    for r in range(n):
        if r in boundaries and r != 0:
            out.append("")
        row_glyphs = _row_glyphs(r, n, cell_lookup, dsm.weight)
        label = _short_label(dsm.ordering[r], label_width)
        prefix = f"{str(r + 1).rjust(idx_pad)} {label.ljust(label_width)} "
        out.append(prefix + _join_row(row_glyphs, boundaries, cell_w))
    return out


def _legend_lines(dsm: DSM, idx_pad: int) -> list[str]:
    lines = ["Legend:"]
    for i, name in enumerate(dsm.ordering, start=1):
        lines.append(f"  {str(i).rjust(idx_pad)}: {name}")
    lines.append("")
    return lines


def _join_row(cells: list[str], boundaries: set[int], cell_w: int) -> str:
    rendered: list[str] = []
    for i, glyph in enumerate(cells):
        if i in boundaries and i != 0:
            rendered.append("|")
        rendered.append(glyph.rjust(cell_w - 1))
    return " ".join(rendered)


def _short_label(label: str, width: int) -> str:
    if len(label) > width:
        return "..." + label[-(width - 3) :]
    return label


def _group_lines(dsm: DSM) -> list[str]:
    """The `Groups:` legend with 1-based index ranges, or nothing when there are no groups
    or `group_by` is `topological`."""
    if not dsm.groups or dsm.group_by == "topological":
        return []
    lines = ["Groups:"]
    offset = 0
    for g in dsm.groups:
        lo = offset + 1
        hi = offset + len(g.members)
        lines.append(f"  [{lo}-{hi}] {g.label}")
        offset = hi
    lines.append("")
    return lines


def _row_glyphs(
    r: int, n: int, cell_lookup: dict[tuple[int, int], float], weight: Weight
) -> list[str]:
    row_glyphs: list[str] = []
    for c in range(n):
        if r == c:
            row_glyphs.append("\\")
        elif (r, c) in cell_lookup:
            row_glyphs.append(_cell_glyph(cell_lookup[(r, c)], weight))
        else:
            row_glyphs.append(".")
    return row_glyphs


def _group_boundaries(dsm: DSM) -> set[int]:
    """Indices at which a new group starts (excluding 0)."""
    boundaries: set[int] = set()
    offset = 0
    for g in dsm.groups:
        if offset != 0:
            boundaries.add(offset)
        offset += len(g.members)
    return boundaries


def _edge_section(
    title: str, cells: tuple[DSMCell, ...], dsm: DSM, *, cap: int | None
) -> list[str]:
    """A blank line, `title (N):`, and up to `cap` edges named against `dsm`."""
    shown = cells if cap is None else cells[:cap]
    lines = ["", f"{title} ({len(cells)}):"]
    lines.extend(f"  {dsm.ordering[c.row]} -> {dsm.ordering[c.col]}" for c in shown)
    if cap is not None and len(cells) > cap:
        lines.append(f"  ... and {len(cells) - cap} more")
    return lines


def render_diff_text(diff: DSMDiff, after: DSM, before: DSM) -> str:
    """Render a DSMDiff as a short agent-friendly text summary.

    Both DSMs are required because cell indices are ordering-relative: `added`
    / `new_back_edges` cells index `after.ordering`, while `removed` cells index
    `before.ordering`. Resolving each against its own DSM is what lets removed
    edges print real names (e.g. `a -> b`) symmetrically with added edges,
    rather than bare, easily-misread positional indices.
    """
    lines: list[str] = []
    lines.append(
        f"DSM diff: +{len(diff.added)} cells, -{len(diff.removed)} cells, "
        f"~{len(diff.weight_changed)} weight changes, "
        f"+{len(diff.nodes_added)} modules, -{len(diff.nodes_removed)} modules."
    )

    if diff.new_back_edges:
        lines.extend(_edge_section("Cycle-closing edges", diff.new_back_edges, after, cap=None))
    if diff.added and not diff.new_back_edges:
        lines.extend(_edge_section("Added edges", diff.added, after, cap=10))
    if diff.removed:
        # removed cells index `before.ordering`, never `after`.
        lines.extend(_edge_section("Removed edges", diff.removed, before, cap=10))
    return "\n".join(lines) + "\n"

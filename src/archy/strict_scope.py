"""What the `diff --strict` ratchet could have found, so a PASS claims no more (#1186).

A rule set that cannot fire reads like a clean codebase. The verdict carries the
coverage `archy check` reports, and when no layer violation could have been
found its reason says so and why. Nothing here changes `passed`.

One case is narrower than `check`: `take_snapshot` finds violations on the
internal-only graph, so imports of external packages are not judged (#1311).

archy:owns        checked_findings, coverage_line, layers_not_checked, scope_fields
"""

from __future__ import annotations

from archy.layers import LayerConfig, LayerCoverage, compute_coverage


def scope_fields(full_graph, config: LayerConfig | None) -> dict[str, object]:
    """The `StrictVerdict` fields describing which rules ran. Empty with no config.

    `full_graph` keeps external nodes, so the numbers are `archy check`'s.
    """
    if config is None:
        return {}
    return {
        "coverage": compute_coverage(full_graph, config),
        "forbid_rules": len(config.forbid),
        "required_rules": len(config.required),
    }


def layers_not_checked(coverage: LayerCoverage | None, forbid_rules: int) -> str | None:
    """Why no layer violation could have been found, or None when one could."""
    if coverage is None:
        return "layer rules not checked (no archy.yaml)"
    why = _unfireable_forbids(coverage, forbid_rules)
    return None if why is None else f"layer violations not checked: {why}"


def _unfireable_forbids(coverage: LayerCoverage, forbid_rules: int) -> str | None:
    """Why no `forbid` rule can fire in the ratchet, in `archy check`'s terms."""
    if not forbid_rules:
        return "archy.yaml declares no forbid rule"
    if coverage.governs_nothing:
        return (
            "no module in the tree falls under any root archy.yaml names, "
            "so no forbid rule can fire"
        )
    if coverage.edges_governed:
        return None
    if coverage.external_edges_governed:
        return (
            "archy.yaml governs only internal-to-external edges "
            f"({coverage.external_edges_governed}), which diff does not check (#1311)"
        )
    return (
        f"archy.yaml governs 0 of {coverage.edges_total} internal edges, so no forbid rule can fire"
    )


def checked_findings(*, layers: bool, required: bool) -> str:
    """The findings a run with none of them can claim it looked for."""
    if required:
        if layers:
            return "cycles, layer or required-reach violations"
        return "cycles or required-reach violations"
    return "cycles or layer violations" if layers else "cycles"


def coverage_line(coverage: LayerCoverage | None, forbid_rules: int) -> str | None:
    """`check`'s coverage facts in one line, when there are forbid rules to cover."""
    if coverage is None or not forbid_rules:
        return None
    parts = [f"{coverage.edges_governed} of {coverage.edges_total} internal edges governed"]
    if coverage.governs_nothing:
        parts.append("no module under any root archy.yaml names")
    if coverage.empty_layers:
        parts.append(f"empty layer(s): {', '.join(coverage.empty_layers)}")
    # Said here only when the internal half ran; otherwise it is the reason.
    if coverage.external_edges_governed and coverage.edges_governed:
        parts.append(
            f"{coverage.external_edges_governed} internal-to-external edge(s) "
            "not checked by diff (#1311)"
        )
    return f"layer coverage: {'; '.join(parts)}"

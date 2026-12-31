"""Why a diff holds no SDP comparison (#1836).

One reading for every surface that reports a diff: `diff` text and the notes of
`score --compare-to`.

archy:owns        sdp_not_compared
archy:mirrored-by sdp_not_compared -> archy.cli_render_history, archy.score_compare
"""

from __future__ import annotations

from archy.diff import DiffReport


def sdp_not_compared(report: DiffReport) -> str | None:
    """Why `report.sdp_violations` is empty without meaning "nothing changed", if so.

    Only when the baseline is known to have checked SDP: with it unknown or off there
    was nothing a comparison could have lost.
    """
    if report.baseline_findings_only:
        return "the baseline records findings only"
    if report.sdp_enabled is False and report.baseline_sdp_enabled:
        return "the baseline checked it; `sdp.enabled` is off now"
    return None

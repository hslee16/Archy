"""Renderers for `archy health`: one lint-style line per finding, or the JSON report.

Findings a `# archy: disable=<smell>` comment turned off print as `suppressed:` lines.
The text form is `warn: path:line: function: Smell (value unit, flagged at N or more)`,
the shape `cs check` prints, so editors and CI problem matchers can read it.
"""

from __future__ import annotations

from archy.health import HealthReport


def _health_to_dict(report: HealthReport) -> dict:
    return report.model_dump()


def _health_to_text(report: HealthReport) -> str:
    lines = _listed_lines(report)
    out = [*lines, _summary_line(report)]
    out.extend(f"# {note}" for note in report.notes)
    return "\n".join(out)


def _listed_lines(report: HealthReport) -> list[str]:
    """One line per finding, suppression, skip and anything else the summary counts."""
    lines = [f"warn: {f.path}:{f.line}: {f.function}: {f.reason}" for f in report.findings]
    lines.extend(
        f"suppressed: {f.path}:{f.line}: {f.function}: {f.reason}" for f in report.suppressed
    )
    lines.extend(f"skipped: {s.path}: {s.reason}" for s in report.skipped)
    lines.extend(f"removed since {report.since}: {path}" for path in report.since_removed)
    lines.extend(
        f"unreadable: {path}: not listed, so nothing in it was measured"
        for path in report.unreadable_dirs
    )
    lines.extend(f"loosened: {rule}" for rule in report.loosened)
    return lines


def _summary_line(report: HealthReport) -> str:
    density = report.findings_per_kloc
    per_kloc = "n/a" if density is None else f"{density}"
    summary = (
        f"# {report.findings_total} finding(s) in {report.files_with_findings} of "
        f"{report.files_scanned} file(s); {report.code_lines} code lines; "
        f"{per_kloc} findings per 1,000 code lines (LoC-weighted)"
    )
    if report.findings_per_commit is not None:
        summary += f"; {report.findings_per_commit} findings per commit (churn-weighted)"
    if report.suppressed:
        shown = report.suppressed_shown
        listed = "" if shown == report.suppressed_total else f"{shown} "
        summary += (
            f"; {report.suppressed_total} suppressed by archy directive(s), {listed}listed above"
        )
    if report.loosened:
        summary += f"; {len(report.loosened)} rule(s) loosened by archy.yaml, listed above"
    if report.skipped:
        summary += f"; {len(report.skipped)} file(s) skipped and left out of the totals"
    if report.unreadable_dirs:
        summary += f"; {len(report.unreadable_dirs)} directory(ies) not readable and left out"
    return summary

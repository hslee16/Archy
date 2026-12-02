"""Renderers for `archy health`: one lint-style line per finding, or the JSON report.

Findings a `# archy: disable=<smell>` comment turned off print as `suppressed:` lines.
The text form is `warn: path:line: function: Smell (value unit, flagged at N or more)`,
the shape `cs check` prints, so editors and CI problem matchers can read it.

archy:mirrored-by _health_to_dict -> archy.cli_health, archy.cli_render,
                  _health_to_text -> archy.cli_health, archy.cli_render
"""

from __future__ import annotations

from archy.health import HealthReport


def _health_to_dict(report: HealthReport) -> dict:
    return report.model_dump()


def _health_to_text(report: HealthReport) -> str:
    lines = [f"warn: {f.path}:{f.line}: {f.function}: {f.reason}" for f in report.findings]
    lines.extend(
        f"suppressed: {f.path}:{f.line}: {f.function}: {f.reason}" for f in report.suppressed
    )
    lines.extend(f"skipped: {s.path}: {s.reason}" for s in report.skipped)
    lines.extend(f"removed since {report.since}: {path}" for path in report.since_removed)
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
        summary += f"; {report.suppressed_total} suppressed by archy directive(s), listed above"
    if report.skipped:
        summary += f"; {len(report.skipped)} file(s) skipped and left out of the totals"
    out = [*lines, summary] if lines else [summary]
    out.extend(f"# {note}" for note in report.notes)
    return "\n".join(out)

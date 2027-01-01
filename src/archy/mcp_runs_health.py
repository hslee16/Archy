"""The health tool function and the work behind it.

archy:owns        archy_health, run_health
"""

from __future__ import annotations

from pathlib import Path

from archy.health import compute_health, worst
from archy.mcp_params import Churn, HealthFiles, HealthSince, HealthTopN, IncludeTests, ProjectPath
from archy.mcp_payloads import HealthPayload
from archy.mcp_runs_core import _module_files
from archy.mcp_tools_common import _project_dir
from archy.scan_config import health_kwargs


def _scanned_names(path: Path, refs: tuple[str, ...]) -> tuple[str, ...]:
    """`refs` as `archy health` matches files: relative to `path` (#1958)."""
    named = _module_files(path, refs)
    return tuple(
        _relative_to_root(path, ref, found) for ref, found in zip(refs, named, strict=True)
    )


def _relative_to_root(path: Path, ref: str, found: str) -> str:
    file = Path(found)
    if found != ref and file.name == "__init__.py":
        file = file.parent  # a package's name means the package, not its one file
    if file.is_absolute() and file.resolve().is_relative_to(path.resolve()):
        return file.resolve().relative_to(path.resolve()).as_posix()
    return ref


_DEFAULT_TOP_N = 20


def run_health(
    path: Path,
    *,
    files: tuple[str, ...] = (),
    include_tests: bool = False,
    since: str | None = None,
    churn: bool = False,
    top_n: int | None = None,
) -> HealthPayload:
    """Per-function smells for archy_health.

    Cut to the `top_n` worst when given; see `worst`.

    A `files` entry matching nothing, a `since` that is not a git commit, and a
    `since` outside a git repository all raise ValueError with the reason, as does `churn`
    outside git history and a `# archy: disable=` comment naming no smell.
    """
    report = compute_health(
        path,
        files=_scanned_names(path, files),
        include_tests=include_tests,
        since=since,
        churn=churn,
        **health_kwargs(path),
    )
    if top_n is not None:
        report = worst(report, top_n)
    return HealthPayload(
        uncut=report.uncut,
        files=report.files,
        findings=report.findings,
        skipped=report.skipped,
        notes=report.notes,
        shallow_history=report.shallow_history,
        suppressed=report.suppressed,
        since=report.since,
        since_removed=report.since_removed,
        unreadable_dirs=report.unreadable_dirs,
        loosened=report.loosened,
    )


def _cut_at(top_n: int | None, *, lookup: bool) -> int | None:
    """Where to cut the answer: a lookup (`files`, `since`) gets all it asked for."""
    if top_n is None:
        return None if lookup else _DEFAULT_TOP_N
    if top_n < 1:
        raise ValueError(f"top_n must be >= 1; got {top_n}")
    return top_n


def archy_health(
    path: ProjectPath,
    files: HealthFiles = None,
    include_tests: IncludeTests = False,
    since: HealthSince = None,
    churn: Churn = False,
    top_n: HealthTopN = None,
) -> HealthPayload:
    cut = _cut_at(top_n, lookup=bool(files or since))
    if files == []:
        raise ValueError("pass at least one file (got files=[]), or omit files to read them all")
    return run_health(
        _project_dir(path),
        files=tuple(files or ()),
        include_tests=include_tests,
        since=since,
        churn=churn,
        top_n=cut,
    )

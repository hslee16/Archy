"""Per-function smells over a project's Python files: `archy health` (#871).

A diagnostic, not a score axis: it is never folded into `archy score`. Each
finding names the function, the line, the smell, the measured value and the
value it is flagged from, so a verdict always carries its reason.

Only detectors that reproduced CodeScene's `cs review` in a pre-registered check are
reported: four in #870 (`bench/health_repro_results.md`, pooled Jaccard of at least
0.918 against the 0.80 bar) and Complex Method in #1160 (`docs/research/COMPLEX_METHOD_RESULT.md`,
0.978 against 0.90). Bumpy Road and
the per-file Overall Code Complexity came in #1338 and #1339
(`docs/research/BUMPY_ROAD_RESULT.md`, 0.871 and 0.980 against 0.80). Complex Method uses
CodeScene's own count (`archy.health_cc`), not the cyclomatic axis of `archy score`, which
missed it at 0.673 (#870, #886); a report's ``notes`` says so.

What a report claims: "these functions are over these thresholds". It does not
claim healthier code, fewer defects or better agent runs. The one project number,
``findings_per_kloc``, is the LoC-weighted mean of every file's findings per 1,000
code lines (equivalently total findings over total code lines), so a large file
cannot hide behind small clean ones. It is not CodeScene's 1 to 10 score, whose
formula #870 did not validate.

Files are read with Python's ``ast``. A file that cannot be read or parsed is
listed in ``skipped`` with the reason and is left out of every total; it is never
counted as clean.

archy:owns        FileFindings, FileHealth, HealthReport, compute_health,
                  file_findings, findings_in, function_findings, limits_for,
                  python_files, refuse_dead_sections, worst
archy:mirrored-by HealthReport -> archy.cli_render_health, archy.mcp_payloads,
                  compute_health -> archy.cli_health, archy.mcp_runs_health,
                  python_files -> archy.diff_since, archy.smell_diff,
                  worst -> archy.cli_health, archy.mcp_runs_health
"""

from __future__ import annotations

import ast
import io
import math
import os
import warnings
from collections.abc import Callable, Collection
from pathlib import Path
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict, Field, computed_field

from archy.gitlog import changed_python_since
from archy.glob_match import GlobMatcher
from archy.graph_discovery import (
    UNREADABLE_MESSAGE,
    UnmatchedExcludeWarning,
    UnreadableDirectoryWarning,
    is_ignored_path,
    is_unprintable_name,
    unmatched_excludes,
    unreadable_directories,
)
from archy.graph_hints import suggest_modules
from archy.graph_models import DEFAULT_IGNORED_DIRS
from archy.health_bumps import bumpy_road_bumps
from archy.health_cc import cs_cyclomatic, is_elif, mean_complexity
from archy.health_churn import commits_per_file, shallow_churn_notes
from archy.health_directives import (
    DirectiveError,
    directives_above,
    directives_in,
    stray_directives,
)
from archy.health_models import COMPLEX_METHOD_NOTE, MODULE_SCOPE, Finding, SkippedFile
from archy.health_walk import Function, module_functions
from archy.layers_config import discover_config, health_rules
from archy.path_kinds import is_test_path
from archy.run_all import compile_glob

# Released as names of this module, so they stay importable from it.
from archy.smell_thresholds import DEFAULT_MIN_ARGUMENTS as DEFAULT_MIN_ARGUMENTS
from archy.smell_thresholds import DEFAULT_MIN_BOOL_OPS as DEFAULT_MIN_BOOL_OPS
from archy.smell_thresholds import DEFAULT_MIN_CODE_LINES as DEFAULT_MIN_CODE_LINES
from archy.smell_thresholds import DEFAULT_MIN_CYCLOMATIC as DEFAULT_MIN_CYCLOMATIC
from archy.smell_thresholds import DEFAULT_MIN_NESTING as DEFAULT_MIN_NESTING
from archy.smell_thresholds import (
    SMELL_ARGUMENTS,
    SMELL_BUMPY,
    SMELL_COMPLEX_METHOD,
    SMELL_CONDITIONAL,
    SMELL_FIELD,
    SMELL_LARGE,
    SMELL_NESTING,
    SMELL_OVERALL,
    SMELLS,
    HealthRules,
    Thresholds,
)
from archy.source_files import parse_python, read_source_text

TESTS_NOTE = "Test files are left out of a whole-project scan; pass include_tests to scan them too."

_RECEIVERS = frozenset({"self", "cls"})
_NESTING = (ast.If, ast.For, ast.AsyncFor, ast.While)


class FileHealth(BaseModel):
    """One scanned file: its code lines and how many findings it holds."""

    model_config = ConfigDict(frozen=True)

    path: str
    code_lines: int
    findings: int
    # Commits that touched the file, when `--churn` asked for them (#1113); None
    # means not measured, which is not the same as 0 commits.
    commits: int | None = None


class _Uncut(BaseModel):
    """The totals of a report whose lists were cut to the worst entries (#1968)."""

    model_config = ConfigDict(frozen=True)

    files_scanned: int
    code_lines: int
    files_with_findings: int
    findings_total: int
    suppressed_total: int
    findings_per_commit: float | None


class HealthReport(BaseModel):
    """Findings, per-file counts and the LoC-weighted project number."""

    model_config = ConfigDict(frozen=True)

    files: tuple[FileHealth, ...]
    findings: tuple[Finding, ...]
    skipped: tuple[SkippedFile, ...] = ()
    notes: tuple[str, ...] = ()
    # `--churn` on a shallow clone: commit counts are truncated (#1951).
    shallow_history: bool = False
    # Findings a `# archy: disable=<smell>` comment turned off (#873): listed in
    # full, never dropped, and left out of every total above.
    suppressed: tuple[Finding, ...] = ()
    # `--since REF` (#1114): the ref the report was limited to, and the `.py` files
    # that were deleted or renamed away since it. Those cannot be read, so they are
    # named here rather than silently absent.
    since: str | None = None
    since_removed: tuple[str, ...] = ()
    # Directories the walk could not list (#1253): nothing in them was measured, so a
    # clean report does not cover them. The same list `archy score` carries.
    unreadable_dirs: tuple[str, ...] = ()
    # Rules the `health:` block of archy.yaml loosened (#873), each with the default
    # it replaces: a smell switched off or flagged from a higher value.
    loosened: tuple[str, ...] = ()
    # Set by `worst`, so the totals still describe the whole run.
    uncut: _Uncut | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def files_scanned(self) -> int:
        return self.uncut.files_scanned if self.uncut else len(self.files)

    @computed_field
    @property
    def files_shown(self) -> int:
        return len(self.files)

    @computed_field
    @property
    def findings_shown(self) -> int:
        return len(self.findings)

    @computed_field
    @property
    def suppressed_shown(self) -> int:
        return len(self.suppressed)

    @computed_field
    @property
    def unparsed_files(self) -> tuple[str, ...]:
        """The paths in `skipped`, under the name every other tool uses (#1966)."""
        return tuple(file.path for file in self.skipped)

    @computed_field
    @property
    def code_lines(self) -> int:
        if self.uncut:
            return self.uncut.code_lines
        return sum(f.code_lines for f in self.files)

    @computed_field
    @property
    def findings_total(self) -> int:
        return self.uncut.findings_total if self.uncut else len(self.findings)

    @computed_field
    @property
    def suppressed_total(self) -> int:
        return self.uncut.suppressed_total if self.uncut else len(self.suppressed)

    @computed_field
    @property
    def files_with_findings(self) -> int:
        if self.uncut:
            return self.uncut.files_with_findings
        return sum(1 for f in self.files if f.findings)

    @computed_field
    @property
    def findings_per_kloc(self) -> float | None:
        """Findings per 1,000 code lines over every scanned file; None with no code."""
        if self.code_lines == 0:
            return None
        return round(1000 * self.findings_total / self.code_lines, 2)

    @computed_field
    @property
    def findings_per_commit(self) -> float | None:
        """Findings a commit lands on, averaged over every commit-touch (#1113).

        Each file counts once per commit that touched it: the sum over files of
        commits times findings, over the sum of commits. None when churn was not
        measured or no scanned file has any commit. Hand-worked: files with
        (commits, findings) of (9, 1), (1, 3) and (10, 0) give (9 + 3 + 0) / 20 =
        0.6; the unweighted mean of the findings, 4 / 3, would hide that the
        busy files are the clean ones.
        """
        if self.uncut:
            return self.uncut.findings_per_commit
        total = sum(f.commits or 0 for f in self.files)
        if total == 0:
            return None
        return round(sum((f.commits or 0) * f.findings for f in self.files) / total, 3)


def worst(report: HealthReport, top_n: int) -> HealthReport:
    """`report` cut to its `top_n` worst files and findings, totals kept (#1968).

    A finding is worse the further its value is past the threshold, as a ratio so
    that smells in different units compare. A file with no finding is left out.
    """
    files = sorted((f for f in report.files if f.findings), key=lambda f: (-f.findings, f.path))
    uncut = _Uncut(
        files_scanned=report.files_scanned,
        code_lines=report.code_lines,
        files_with_findings=report.files_with_findings,
        findings_total=report.findings_total,
        suppressed_total=report.suppressed_total,
        findings_per_commit=report.findings_per_commit,
    )
    # Only when something with a finding is left out; clean files alone are not news.
    left_out = max(len(files), len(report.findings), len(report.suppressed)) > top_n
    cut = (
        f"Listing at most the {top_n} worst findings, suppressed findings and files; "
        "the totals cover them all.",
    )
    return report.model_copy(
        update={
            "files": tuple(files[:top_n]),
            "findings": _furthest_past(report.findings, top_n),
            "suppressed": _furthest_past(report.suppressed, top_n),
            "notes": report.notes + (cut if left_out else ()),
            "uncut": uncut,
        }
    )


def _furthest_past(findings: tuple[Finding, ...], top_n: int) -> tuple[Finding, ...]:
    ranked = sorted(findings, key=lambda f: (-f.value / f.threshold, f.path, f.line, f.smell))
    return tuple(ranked[:top_n])


def _starts_with_receiver(positional: list[ast.arg]) -> bool:
    return bool(positional) and positional[0].arg in _RECEIVERS


def _parameter_count(fn: Function, *, is_method: bool) -> int:
    a = fn.args
    positional = a.posonlyargs or a.args
    receiver = 1 if is_method and _starts_with_receiver(positional) else 0
    # `cs` counts nothing after a `/`, `*args` and `**kwargs` included.
    if a.posonlyargs:
        return len(positional) - receiver
    rest = len(a.kwonlyargs) + (a.vararg is not None) + (a.kwarg is not None)
    return len(positional) - receiver + rest


def _is_code_line(line: str) -> bool:
    """Not blank and not comment-only: the one definition both line counts use."""
    text = line.strip()
    return bool(text) and not text.startswith("#")


def _physical_lines(source: str) -> list[str]:
    """Lines as Python numbers them. `splitlines()` also breaks on form feed and U+2028."""
    return list(io.StringIO(source, newline=""))


def _code_lines(fn: Function, lines: list[str]) -> int:
    """Lines from the `def` to the end that hold code: not blank, not comment-only."""
    span = lines[fn.lineno - 1 : fn.end_lineno]
    return sum(1 for ln in span if _is_code_line(ln))


def _adds_depth(parent: ast.AST, child: ast.AST) -> bool:
    if not isinstance(child, _NESTING):
        return False
    return not (isinstance(parent, ast.If) and is_elif(parent, child))


def _is_depth_leaf(parent: ast.AST, child: ast.AST) -> bool:
    """A child that counts one level deeper without being descended into as a block."""
    if isinstance(child, ast.ExceptHandler):
        return True
    return isinstance(child, ast.IfExp) and isinstance(parent, ast.Assign | ast.Expr)


def _nesting_depth(node: ast.AST, current: int = 0) -> int:
    """Deepest nesting (`if`, `for`, `while`, `except`, assign/expr ternary).

    A function or class defined inside counts into the one around it, at the depth it
    sits at, as `cs` counts it.

    An explicit stack, not recursion: a 1,000-term expression nests deeply enough
    to exhaust Python's call stack, and `health` must report the file rather than
    a traceback (#1571).
    """
    deepest = current
    stack: list[tuple[ast.AST, int]] = [(node, current)]
    while stack:
        parent, depth = stack.pop()
        for child in ast.iter_child_nodes(parent):
            child_depth = depth + (1 if _adds_depth(parent, child) else 0)
            if _is_depth_leaf(parent, child):
                deepest = max(deepest, depth + 1)
            deepest = max(deepest, child_depth)
            stack.append((child, child_depth))
    return deepest


def _bool_ops(expr: ast.AST) -> int:
    return sum(len(n.values) - 1 for n in ast.walk(expr) if isinstance(n, ast.BoolOp))


def _max_condition_bool_ops(fn: Function) -> int:
    """The most boolean operators in any one `if` or `while` condition."""
    return max(
        (_bool_ops(n.test) for n in ast.walk(fn) if isinstance(n, ast.If | ast.While)),
        default=0,
    )


class FileFindings(BaseModel):
    """What one file holds: findings that stand, ones a directive suppressed, and notes."""

    model_config = ConfigDict(frozen=True)

    kept: tuple[Finding, ...]
    suppressed: tuple[Finding, ...] = ()
    notes: tuple[str, ...] = ()


def _measures(fn: Function, is_method: bool, scan: _FileScan) -> tuple:
    lines, limits = scan.lines, scan.limits
    return (
        (
            SMELL_ARGUMENTS,
            _parameter_count(fn, is_method=is_method),
            limits.min_arguments,
            "parameters",
        ),
        (SMELL_LARGE, _code_lines(fn, lines), limits.min_code_lines, "code lines"),
        (SMELL_NESTING, _nesting_depth(fn), limits.min_nesting, "levels of nesting"),
        (
            SMELL_CONDITIONAL,
            _max_condition_bool_ops(fn),
            limits.min_bool_ops,
            "boolean operators",
        ),
        (
            SMELL_COMPLEX_METHOD,
            scan.cyclomatic[fn],
            limits.min_cyclomatic,
            "cyclomatic complexity",
        ),
        (SMELL_BUMPY, bumpy_road_bumps(fn), limits.min_bumps, "bumps"),
    )


class _FileScan(NamedTuple):
    """What measuring one function needs from its file."""

    path: str
    lines: list[str]
    limits: Thresholds
    own_directives: dict[int, str]
    cyclomatic: dict[Function, int]


class _FunctionScan(NamedTuple):
    """One function's findings, the directive lines it used, and its notes."""

    kept: list[Finding]
    suppressed: list[Finding]
    used: set[int]
    notes: list[str]


def _function_scan(name: str, fn: Function, is_method: bool, scan: _FileScan) -> _FunctionScan:
    """Measure `fn`, splitting its findings by the directives above it."""
    limits = scan.limits
    start = min([fn.lineno, *(d.lineno for d in fn.decorator_list)])
    above = directives_above(start, scan.own_directives)
    off = {d.smell for d in above}
    kept: list[Finding] = []
    suppressed: list[Finding] = []
    flagged: set[str] = set()
    for smell, value, threshold, unit in _measures(fn, is_method, scan):
        if value < threshold or smell in limits.disabled:
            continue
        finding = Finding(
            path=scan.path,
            function=name,
            line=fn.lineno,
            smell=smell,
            value=value,
            threshold=threshold,
            unit=unit,
        )
        flagged.add(smell)
        (suppressed if smell in off else kept).append(finding)
    notes = [
        f"{scan.path}:{d.line}: disable={d.smell} on {name} suppresses nothing"
        for d in above
        if d.smell not in flagged and d.smell != SMELL_OVERALL
    ]
    return _FunctionScan(kept, suppressed, {d.line for d in above}, notes)


def _module_findings(counts: Collection[int], path: str, limits: Thresholds) -> list[Finding]:
    """The findings about the file as a whole. No comment suppresses one."""
    mean = None if SMELL_OVERALL in limits.disabled else mean_complexity(counts)
    if mean is None or mean <= limits.max_mean_cyclomatic:
        return []
    return [
        Finding(
            path=path,
            function=MODULE_SCOPE,
            line=1,
            smell=SMELL_OVERALL,
            # Rounded up, so a mean just over the limit never reads as the limit.
            value=math.ceil(round(mean * 100, 6)) / 100,
            threshold=limits.max_mean_cyclomatic,
            unit=SMELL_FIELD[SMELL_OVERALL][1],
        )
    ]


def file_findings(
    source: str, path: str = "<source>", thresholds: Thresholds | None = None
) -> FileFindings:
    """Every smell the detectors find in `source`, split by `# archy: disable=` directives.

    Measured against `thresholds` (the defaults when None); a smell `thresholds.disabled`
    names is not reported.

    Raises SyntaxError if it won't parse, and DirectiveError (a ValueError) for a
    directive naming no smell, wherever it sits. A directive that suppresses nothing,
    sits above no function, or follows code on its line, is named in `notes`, and
    directive-shaped text inside a string is not a directive at all.
    """
    return findings_in(parse_python(source), source, path, thresholds)


def findings_in(
    tree: ast.Module, source: str, path: str, thresholds: Thresholds | None = None
) -> FileFindings:
    """`file_findings` for a caller that has already parsed `source` into `tree`."""
    limits = thresholds or Thresholds()
    lines = _physical_lines(source)
    directives = directives_in(source, SMELLS, path)
    functions = list(module_functions(tree))
    cyclomatic = {fn: cs_cyclomatic(fn) for _, fn, _ in functions}
    kept = _module_findings(cyclomatic.values(), path, limits)
    suppressed: list[Finding] = []
    notes = [
        f"{path}:{n}: disable={smell} does nothing; "
        "a file-level smell can only be turned off in archy.yaml"
        for n, smell in directives.own.items()
        if smell == SMELL_OVERALL
    ]
    used: set[int] = set()
    scan = _FileScan(path, lines, limits, directives.own, cyclomatic)
    for name, fn, is_method in functions:
        found = _function_scan(name, fn, is_method, scan)
        kept.extend(found.kept)
        suppressed.extend(found.suppressed)
        notes.extend(found.notes)
        used.update(found.used)
    notes.extend(
        f"{path}:{n}: an archy directive above no function does nothing"
        for n in stray_directives(directives.own, used)
        if directives.own[n] != SMELL_OVERALL
    )
    notes.extend(
        f"{path}:{n}: an archy directive after code is not supported; "
        "put it on its own line above the function"
        for n in directives.inline
    )
    return FileFindings(kept=tuple(kept), suppressed=tuple(suppressed), notes=tuple(notes))


def function_findings(
    source: str, path: str = "<source>", thresholds: Thresholds | None = None
) -> list[Finding]:
    """The findings that stand in `source`; see `file_findings` for the suppressed ones."""
    return list(file_findings(source, path, thresholds).kept)


def _code_line_count(source: str) -> int:
    return sum(1 for ln in _physical_lines(source) if _is_code_line(ln))


def _since_note(since: str, *, found: int) -> str:
    """What a `--since` report covers, or why it is empty, so empty is not read as clean."""
    if found == 0:
        return (
            f"No Python file in scope changed since {since}, so there is nothing to report. "
            "That says nothing about the rest of the project; it is not a clean result."
        )
    return (
        f"Limited to the {found} Python file(s) that differ from {since} (committed, "
        "uncommitted and untracked). Files deleted or renamed away since then are listed "
        "in `since_removed` and not scanned; the totals cover only these files."
    )


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        pass
    # A link leading outside is named where it sits.
    try:
        return (path.parent.resolve() / path.name).relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _config_base(root: Path) -> Path:
    """The directory `health.paths` globs are written against: the config's folder."""
    config = discover_config(root)
    return config.parent if config is not None else root


def _config_relative(root: Path, rel: str, base: Path) -> str:
    """A scan-root-relative path rewritten against the config directory."""
    try:
        return (root / rel).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return rel


def _config_project(root: Path, known: dict[str, Path], scan_kwargs: dict) -> dict[str, Path]:
    """The files `health.paths` sections are validated against: the whole project at the
    config's directory, even when the scan starts in a subdirectory."""
    base = _config_base(root)
    if base == root.resolve():
        return known
    # `roots:` are relative to the scan, so the wider walk skips a hidden one under it.
    scanned = {_config_relative(root, rel, base): file for rel, file in known.items()}
    return {**python_files(base, scan_kwargs), **scanned}


def limits_for(rules: HealthRules, rel: str) -> Thresholds:
    """The limits for the config-relative file `rel`: first matching section, else default."""
    winner = _winning_section([compile_glob(s.glob) for s in rules.sections], rel)
    return rules.default if winner is None else rules.sections[winner].thresholds


def _winning_section(patterns: list[GlobMatcher], rel: str) -> int | None:
    """The index of the first pattern matching `rel`, whose section sets its limits."""
    return next((i for i, p in enumerate(patterns) if p.fullmatch(rel)), None)


def refuse_dead_sections(rules: HealthRules, known: dict[str, Path]) -> None:
    """Raise ValueError naming a `health.paths` glob whose limits apply to no file.

    A section that matches nothing, or only files an earlier one claims (#1588), looks
    exactly like a section that is working, so it is refused rather than ignored
    (AGENTS.md: a rule set that cannot fire).
    """
    patterns = [compile_glob(section.glob) for section in rules.sections]
    winners = {_winning_section(patterns, rel) for rel in known}
    for index, section in enumerate(rules.sections):
        if index in winners:
            continue
        why = (
            "matches only files an earlier section claims"
            if any(patterns[index].fullmatch(rel) for rel in known)
            else "matches no Python file of the project"
        )
        raise ValueError(
            f"`health.paths` glob {section.glob!r} in archy.yaml {why}, so its limits would "
            "never apply; fix the glob or remove it"
        )


def python_files(root: Path, scan_kwargs: dict) -> dict[str, Path]:
    """Every `.py` file under `root` the scan may read, by project-relative path.

    Walks the tree rather than asking for the import graph's modules: a file in a
    directory with no `__init__.py` is not a module, and a project of loose
    scripts would otherwise report zero files, which a clean project also does.
    Ignored directories are not entered, so a virtualenv or a pile of agent
    worktrees costs nothing.
    """
    ignored = frozenset(scan_kwargs.get("ignored_dirs", DEFAULT_IGNORED_DIRS))
    extra_roots = tuple(scan_kwargs.get("extra_roots", ()))
    declared = tuple((root / extra).resolve() for extra in extra_roots)

    def skipped(path: Path) -> bool:
        return is_ignored_path(path, ignored, root, extra_roots=extra_roots)

    found = _walk_py_files(root, declared, skipped)
    for message in unmatched_excludes(root, ignored_dirs=ignored, extra_roots=extra_roots):
        warnings.warn(message, UnmatchedExcludeWarning, stacklevel=2)
    return {_relative(path, root): path for path in sorted(found) if not skipped(path)}


def _walk_py_files(
    root: Path, declared: tuple[Path, ...], skipped: Callable[[Path], bool]
) -> list[Path]:
    """The `.py` files of the directories the scan enters, before the per-file check."""
    found: list[Path] = []
    for folder, subfolders, files in os.walk(root):
        # A directory above a declared root is entered even when it is hidden:
        # the root below it is not ignored. Each file is still checked.
        subfolders[:] = [
            name
            for name in subfolders
            if not is_unprintable_name(name)
            and (
                _holds_any(Path(folder, name), declared) or not skipped(Path(folder, name, "_.py"))
            )
        ]
        found.extend(
            Path(folder, name)
            for name in files
            if name.endswith(".py") and not is_unprintable_name(name)
        )
    return found


def _holds_any(directory: Path, declared: tuple[Path, ...]) -> bool:
    resolved = directory.resolve()
    return any(root.is_relative_to(resolved) for root in declared)


def _select(known: dict[str, Path], files: tuple[str, ...]) -> dict[str, Path]:
    """The scanned files a `files` request names; a name that matches none is refused."""
    chosen: dict[str, Path] = {}
    for ref in files:
        wanted = ref.strip().removeprefix("./").rstrip("/")
        # "." is the scanned root itself, so every file is under it.
        hits = [p for p in known if wanted in (".", p) or p.startswith(wanted + "/")]
        if not hits:
            near = suggest_modules(known, wanted)
            hint = f" Did you mean: {', '.join(near)}?" if near else ""
            raise ValueError(f"No scanned Python file matches {ref!r}.{hint}")
        chosen.update({p: known[p] for p in hits})
    return chosen


def _warn_unreadable(root: Path, scan_kwargs: dict) -> tuple[str, ...]:
    """Warn once per directory the scan could not read, and return them."""
    unreadable = unreadable_directories(
        root,
        frozenset(scan_kwargs.get("ignored_dirs", DEFAULT_IGNORED_DIRS)),
        tuple(scan_kwargs.get("extra_roots", ())),
    )
    for name in unreadable:
        warnings.warn(
            UNREADABLE_MESSAGE.format(name=name), UnreadableDirectoryWarning, stacklevel=3
        )
    return unreadable


def _scan_files(
    known: dict[str, Path],
    limits: Callable[[str], Thresholds],
    commits: dict[str, int],
    root: Path,
) -> tuple[list[FileHealth], list[Finding], list[Finding], list[SkippedFile], list[str]]:
    """Read and measure each file in path order, with the notes their reading raised."""
    scanned: list[FileHealth] = []
    findings: list[Finding] = []
    suppressed: list[Finding] = []
    skipped: list[SkippedFile] = []
    notes: list[str] = []
    for rel in sorted(known):
        try:
            source = read_source_text(known[rel], inside=root, python_source=True)
            found = file_findings(source, rel, limits(rel))
        except DirectiveError:
            raise
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as exc:
            skipped.append(SkippedFile(path=rel, reason=f"{type(exc).__name__}: {exc}"))
            continue
        findings.extend(found.kept)
        suppressed.extend(found.suppressed)
        notes.extend(found.notes)
        scanned.append(
            FileHealth(
                path=rel,
                code_lines=_code_line_count(source),
                findings=len(found.kept),
                commits=commits.get(rel),
            )
        )
    return scanned, findings, suppressed, skipped, notes


def compute_health(
    root: Path,
    *,
    files: tuple[str, ...] = (),
    include_tests: bool = False,
    since: str | None = None,
    churn: bool = False,
    **scan_kwargs,
) -> HealthReport:
    """Findings for the project at `root`, or for the files (or directories) in `files`.

    `files` are project-relative. One that matches no scanned file raises
    ValueError naming near misses, rather than returning an empty report that a
    clean project also returns. `since` limits the report to the files that differ
    from that git ref (see `changed_python_since`); a ref that is not a commit is
    refused, and a ref with no changed Python file gives an empty report that says
    so. `churn` adds each file's commit count and the `findings_per_commit` number;
    it needs git history and raises ValueError without it. `scan_kwargs` are the
    `archy.yaml` scan options (`ignored_dirs`, `extra_roots`). The limits come from
    the `health:` block of the archy.yaml governing `root`; a loosened one is named in
    the report's `loosened`.
    """
    rules = health_rules(root)
    # The ref must name a commit before file discovery or config-path validation.
    changed = changed_python_since(root, since) if since is not None else None
    known = python_files(root, scan_kwargs)
    base = _config_base(root)
    if rules.sections:
        refuse_dead_sections(rules, _config_project(root, known, scan_kwargs))
    unreadable = _warn_unreadable(root, scan_kwargs)
    if files:
        known = _select(known, files)
    notes = [COMPLEX_METHOD_NOTE]
    removed: tuple[str, ...] = ()
    if changed is not None:
        removed = changed.removed
        changed_now = set(changed.present)
        known = {p: f for p, f in known.items() if p in changed_now}
    if not include_tests and not files:
        known = {p: f for p, f in known.items() if not is_test_path(p)}
        notes.append(TESTS_NOTE)
    if since is not None:
        # After the test filter: if only test files changed the report is empty, and
        # the note must say so rather than describe files that were then dropped.
        notes.insert(1, _since_note(since, found=len(known)))
    commits = commits_per_file(root, known) if churn else {}
    scanned, findings, suppressed, skipped, file_notes = _scan_files(
        known,
        lambda rel: limits_for(rules, _config_relative(root, rel, base)),
        commits,
        root,
    )
    notes.extend(file_notes)
    shallow = shallow_churn_notes(root, churn)
    notes.extend(shallow)
    return HealthReport(
        shallow_history=bool(shallow),
        files=tuple(scanned),
        findings=tuple(findings),
        skipped=tuple(skipped),
        notes=tuple(notes),
        suppressed=tuple(suppressed),
        since=since,
        since_removed=removed,
        unreadable_dirs=unreadable,
        loosened=rules.loosened(),
    )

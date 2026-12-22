"""Per-file hotspots = cyclomatic complexity x git churn.

Tornhill / CodeScene's "Code Red" formulation: a file is a refactoring
hotspot when it is both complex (high CC) and changes often (high
churn). Neither signal is enough on its own. A complex but stable file
is load-bearing but tolerable; a high-churn but simple file is just an
active part of the codebase. The product surfaces the cells that score
on both axes - the refactor-priority list, not a single number.

Churn is the number of commits that touched each ``.py`` file over a
window (default: full history). Complexity is the per-module ``cc_sum``
already attached to every internal node by the v0.17 tree-sitter walker;
archy uses the file's total CC rather than ``cc_max`` because a file
with twenty branchy functions is a bigger refactoring target than one
with a single ten-CC function.

Implementation note: a single ``git log -z --name-status -M --format=``
invocation, read as NUL-delimited records, gives per-file commit counts in one
pass - no per-file ``git log`` commands and no co-change matrix. Rename
lines (``R`` status) fold the old path's history onto the current path so
a renamed file keeps its full churn instead of splitting it across a
phantom old-path entry that matches no live graph node. If the project
isn't inside a git repository (or git is unavailable), ``git_churn``
returns ``None`` rather than raising, and the CLI surfaces the
diagnostic separately; a repository with zero commits raises
:class:`NoCommitsError` so the message can say "commit first" instead
of "not a repository". Diagnostic only - not folded into ``archy score``.

The default churn window is full history. The 27-project bench sweep
in ``bench/hotspots_results.md`` (median Jaccard(full, 12mo) = 0.60,
median stale-fraction = 0.25) shows full history carries about 25%
recency contamination but is the only window that produces a stable
top-K on low-activity projects, where a 12-month cap can collapse the
result set to fewer than 20 items. Use ``--since`` (a date or git ref; see
:func:`archy.gitlog.resolve_since_log_args`) when you want the "what
should I refactor right now" lens instead of the historical view.

archy:owns        FunctionHotspot, Hotspot, NoCommitsError, compute_function_hotspots,
                  compute_hotspots, git_churn
archy:mirrored-by FunctionHotspot -> archy.cli_render_git, archy.mcp_payloads,
                  Hotspot -> archy.cli_render_git, archy.refactor,
                  NoCommitsError -> archy.cli_git, archy.health_churn,
                  archy.mcp_runs_git, compute_function_hotspots -> archy.cli_git,
                  archy.mcp_runs_git, compute_hotspots -> archy.cli_git,
                  archy.refactor, git_churn -> archy.cli_git, archy.health_churn,
                  archy.mcp_runs_git
"""

from __future__ import annotations

import ast
import re
import subprocess
from collections import Counter
from pathlib import Path

import networkx as nx
from pydantic import BaseModel, ConfigDict

from archy.complexity import compute_function_complexity
from archy.gitlog import (
    fold_rename,
    normalize_py_path,
    parse_name_status_z,
    resolve_repo_root,
    resolve_since_log_args,
)
from archy.graph_hints import suggest_modules


class Hotspot(BaseModel):
    """A single file's hotspot row: module qualname, file path, the two
    component signals, and their product."""

    model_config = ConfigDict(frozen=True)

    module: str
    path: str
    cc_sum: int
    churn: int
    score: int


def _hotspot_rank_key(score: int, churn: int, module: str) -> tuple[int, int, str]:
    """Equal scores rank by churn, then module name, on every surface."""
    return (-score, -churn, module)


class FunctionHotspot(BaseModel):
    """One function inside a file: its cyclomatic complexity, the distinct commits behind
    its current lines, and their product (#902).

    `commits` is read from `git blame`, so it counts a commit only while some line it
    wrote is still in the function. A commit whose lines were later overwritten is not
    counted, which makes it a lower bound on `git log -L`, not the same number.
    """

    model_config = ConfigDict(frozen=True)

    function: str
    line: int
    end_line: int
    cyclomatic: int
    commits: int
    score: int


class NoCommitsError(Exception):
    """``root`` is a valid git repository that has no commits yet.

    Distinct from :func:`git_churn` returning ``None`` (``root`` isn't inside
    a repository, or git is unavailable): the user is in a repo, so callers
    can tell them to commit instead of sending them off to debug git.
    """


def git_churn(root: Path, *, since: str | None = None) -> dict[str, int] | None:
    """Per-``.py``-file commit count from ``git log --name-status -M``.

    Keys are absolute, resolved paths so callers can match against the
    graph's per-node ``path`` attribute without worrying about
    working-directory or repo-root differences. Returns ``None`` if
    ``root`` isn't inside a git repository or git isn't available;
    raises :class:`NoCommitsError` if it is a repository with zero
    commits; returns ``{}`` for an empty (or fully-filtered) history.

    Renamed files keep their full history: a ``git mv`` splits a file's
    commits across the old and new path, so rename (``R``) status lines
    fold the pre-rename count onto the current path. Without this a moved
    file is undercounted and its old-path history becomes a phantom entry
    that matches no live graph node, systematically under-ranking exactly
    the files that have been reorganized.
    """
    repo_root = resolve_repo_root(root)
    if repo_root is None:
        return None
    log_stdout = _churn_log(root, repo_root, since)
    if log_stdout is None:
        return None
    return _count_churn(log_stdout, repo_root)


def _churn_log(root: Path, repo_root: Path, since: str | None) -> str | None:
    """The `git log --name-status` text, None when git cannot read it, or NoCommitsError."""
    # `-M` forces rename detection regardless of the user's `diff.renames`
    # config so the `R` records we rely on are always present. `-z` gives raw
    # NUL-delimited paths: without it, git C-quotes a path containing a quote,
    # backslash, tab or newline, and that quoted name never joins to a graph
    # node (#1628).
    cmd = [
        "git",
        "-C",
        str(repo_root),
        "log",
        "--root",  # Count the initial commit even with log.showRoot=false.
        "-M",
        "-z",
        "--name-status",
        "--format=",
    ]
    if since:
        cmd.extend(resolve_since_log_args(repo_root, since))
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, errors="surrogateescape", check=True
        ).stdout
    except subprocess.CalledProcessError as exc:
        # A fresh `git init` (zero commits) is a repo, not a missing one: git
        # fails with exit 128 and "does not have any commits yet", which used
        # to collapse into the same "not a git repository" message. Surface it
        # so callers can point the user at committing instead of at git.
        if exc.stderr and "does not have any commits yet" in exc.stderr:
            raise NoCommitsError(f"{root} has no commits yet") from exc
        return None


def _raw_counts(log_stdout: str) -> tuple[Counter[str], dict[str, str]]:
    """Per-path commit counts and the rename links (old path to new path) in the log."""
    raw_counts: Counter[str] = Counter()
    renames: dict[str, str] = {}
    for entry in parse_name_status_z(log_stdout):
        kind = entry.status[:1]
        if kind not in ("R", "C"):
            raw_counts[entry.paths[0]] += 1
            continue
        # `R<sim>` / `C<sim>`: the rename/copy commit itself touched the
        # file, so count the current path. For a rename (not a copy, where
        # the old path still exists) remember the link so the old path's
        # earlier commits fold onto the new path in the caller.
        old, new = entry.paths
        raw_counts[new] += 1
        if kind == "R":
            renames[old] = fold_rename(renames, new)
    return raw_counts, renames


def _count_churn(log_stdout: str, repo_root: Path) -> dict[str, int]:
    """Commit counts per live `.py` path, with rename history folded onto the current path."""
    raw_counts, renames = _raw_counts(log_stdout)
    counts: Counter[str] = Counter()
    for path, n in raw_counts.items():
        normalized = normalize_py_path(repo_root, fold_rename(renames, path))
        if normalized is not None:
            counts[normalized] += n
    return dict(counts)


def compute_hotspots(graph: nx.DiGraph, *, churn: dict[str, int]) -> list[Hotspot]:
    """Rank internal modules by ``cc_sum * churn``.

    Modules with zero CC or zero churn are dropped: the product only
    flags files that score on both axes, and surfacing rows with a zero
    component would dilute the "refactor these first" signal the metric
    is supposed to produce. Ties break by churn (higher first), then by
    qualname (alphabetical) for stable output.
    """
    out: list[Hotspot] = []
    for node, data in graph.nodes(data=True):
        if data.get("external"):
            continue
        path = data.get("path")
        if not path:
            continue
        cc = int(data.get("cc_sum", 0))
        if cc <= 0:
            continue
        n_commits = churn.get(str(Path(path).resolve()), 0)
        if n_commits <= 0:
            continue
        out.append(
            Hotspot(
                module=node,
                path=path,
                cc_sum=cc,
                churn=n_commits,
                score=cc * n_commits,
            )
        )
    out.sort(key=lambda h: _hotspot_rank_key(h.score, h.churn, h.module))
    return out


# 40 hex for a SHA-1 repository and 64 for a SHA-256 one, so a `git init
# --object-format=sha256` history is read like any other.
_BLAME_LINE = re.compile(r"^([0-9a-f]{40}(?:[0-9a-f]{24})?) \d+ (\d+)")
# The id `git blame` gives a line no commit holds yet.
_ZERO_ID = re.compile(r"^0+$")


def _function_spans(source: str) -> list[tuple[str, int, int]]:
    """Top-level functions and methods of top-level classes, as (name, start, end).

    Functions nested in other functions are left out, as in the #902 measurement.
    """
    spans: list[tuple[str, int, int]] = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            spans.append((node.name, node.lineno, node.end_lineno or node.lineno))
        elif isinstance(node, ast.ClassDef):
            spans.extend(
                (f"{node.name}.{m.name}", m.lineno, m.end_lineno or m.lineno)
                for m in node.body
                if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef)
            )
    return spans


def _blame_commits(root: Path, file: str) -> dict[int, str]:
    """The commit behind each line of `file` (1-based line number to sha)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "blame", "-w", "-p", "--", file],
            capture_output=True,
            text=True,
            errors="surrogateescape",
            check=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        raise ValueError(
            f"`git blame` could not read {file}: it is not tracked by git, or the "
            "repository has no commits yet."
        ) from exc
    by_line: dict[int, str] = {}
    for text in out.split("\n"):
        found = _BLAME_LINE.match(text)
        # An uncommitted line blames to the all-zero id, which is no commit and
        # must not be counted as one.
        if found is None or _ZERO_ID.match(found.group(1)):
            continue
        by_line[int(found.group(2))] = found.group(1)
    return by_line


def _tracked_python_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--", "*.py"],
        capture_output=True,
        text=True,
        check=False,
    )
    return out.stdout.split("\n") if out.returncode == 0 else []


def _checked_target(root: Path, file: str) -> Path:
    """`root / file`, refusing a path outside the project or that is not a file."""
    target = root / file
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"{file!r} is outside {root}; give a path relative to the project root.")
    if not target.is_file():
        near = suggest_modules(_tracked_python_files(root), file)
        hint = f" Did you mean: {', '.join(near)}?" if near else ""
        raise ValueError(f"No file {file!r} under {root}.{hint}")
    return target


def _read_spans(root: Path, file: str) -> tuple[str, list[tuple[str, int, int]]]:
    """`file`'s source and function spans, refusing a missing, unreadable or unparseable file."""
    if resolve_repo_root(root) is None:
        raise ValueError(
            f"{root} is not inside a git repository (or git is unavailable); "
            "function hotspots need git history."
        )
    target = _checked_target(root, file)
    try:
        source = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"{file} cannot be read as UTF-8 text: {exc}") from exc
    try:
        return source, _function_spans(source)
    except SyntaxError as exc:
        raise ValueError(
            f"{file} does not parse, so its functions cannot be ranked: {exc}"
        ) from exc


def _hotspot_row(
    span: tuple[str, int, int], complexity: dict[tuple[str, int], int], by_line: dict[int, str]
) -> FunctionHotspot | None:
    """One function's row, or None when tree-sitter did not see it (never a guessed value)."""
    name, start, end = span
    cyclomatic = complexity.get((name.rsplit(".", 1)[-1], start))
    if cyclomatic is None:
        return None
    commits = len({by_line[ln] for ln in range(start, end + 1) if ln in by_line})
    return FunctionHotspot(
        function=name,
        line=start,
        end_line=end,
        cyclomatic=cyclomatic,
        commits=commits,
        score=cyclomatic * commits,
    )


def compute_function_hotspots(root: Path, file: str) -> list[FunctionHotspot]:
    """The functions of `file`, ranked by cyclomatic complexity x blame commits.

    Highest score first; ties go to the more complex function, then the name, so the
    order does not depend on iteration order. Every refusal raises ValueError with its
    reason: not in a git repository, `file` missing (with near misses), not tracked,
    not parseable, or holding functions whose lines blame to no commit at all. A file
    with no functions returns `[]`, a real answer.
    """
    source, spans = _read_spans(root, file)
    by_line = _blame_commits(root, file)
    if spans and not by_line:
        # Every row would say 0 commits and 0 score, which reads as a measurement
        # rather than as the failure it is.
        raise ValueError(
            f"`git blame` gave no line for {file}, so its functions cannot be ranked by commit."
        )
    # Keyed by the `def` line, which tree-sitter and `ast` agree on, decorated or not.
    complexity = {
        (f.name, f.line): f.cyclomatic for f in compute_function_complexity(source.encode("utf-8"))
    }
    rows = [_hotspot_row(span, complexity, by_line) for span in spans]
    ranked = [r for r in rows if r is not None]
    return sorted(ranked, key=lambda r: (-r.score, -r.cyclomatic, r.function))

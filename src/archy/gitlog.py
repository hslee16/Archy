"""Shared plumbing for the git-log-backed diagnostics (``hotspots`` churn,
``coupling`` co-change).

Both mine ``git log`` for per-``.py``-file history, and both need the same three
things the raw log does not give for free: the repository root (so a target
inside a subdirectory still sees the whole history), rename folding (a ``git mv``
splits a file's commits across the old and new path, so the pre-rename history
must be re-attached to the current path or the file is undercounted and its old
path becomes a phantom that matches no live graph node), and path normalization
that matches what ``parse_file`` / the graph node ``path`` attribute produce.
Keeping these in one place means the churn pass and the co-change pass agree on
what "the same file" is, so their outputs line up module-for-module.

``--since`` is also shared: help text promises a date or a refspec, but
``git log --since=`` only accepts dates and silently treats a tag or typo as
"now" (matching 0 commits). :func:`resolve_since_log_args` turns a real ref into
a ``<ref>..HEAD`` range, passes real dates through, and refuses garbage.

archy:owns        ArgumentRefusal, ChangedPython, InvalidSinceError, NameStatusEntry,
                  NoCommitsError, argument_message, changed_files_since,
                  changed_python_since, fatal_line, fold_rename, git_churn,
                  git_failure, git_visible_python, head_failure, history_failure,
                  is_ancestor_of_head, is_shallow_history, no_history_phrase,
                  normalize_py_path, parse_name_status_z, refuse_files_outside,
                  require_commit, resolve_changed_paths, resolve_repo_root,
                  resolve_since_log_args, since_window_empty, tracked_links
archy:mirrored-by ArgumentRefusal -> archy.health_churn, archy.mcp_runs_diff,
                  NoCommitsError -> archy.cli_git, archy.health_churn,
                  archy.refactor_lens, argument_message -> archy.mcp,
                  archy.mcp_runs_diff, changed_files_since -> archy.affected_since,
                  archy.since_change, changed_python_since -> archy.health,
                  archy.since_change, git_churn -> archy.cli_git, archy.health_churn,
                  archy.refactor_lens, git_visible_python -> archy.diff_since,
                  archy.smell_diff, is_shallow_history -> archy.cli_git,
                  archy.health_churn, archy.mcp_runs_git,
                  no_history_phrase -> archy.cli_git, archy.health_churn,
                  archy.hotspots, archy.refactor_lens,
                  require_commit -> archy.gitcheckout, archy.mcp_runs_diff,
                  archy.score_compare, archy.since_change,
                  resolve_changed_paths -> archy.cli_graph, archy.mcp_runs_graph,
                  archy.run_all, resolve_since_log_args -> archy.cli_git,
                  archy.coupling, archy.refactor_lens,
                  since_window_empty -> archy.cli_git, archy.mcp_runs_git
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple

from archy.disk_names import DiskNames, on_disk
from archy.git_history import history_log
from archy.gitcmd import GitFailed, TextDone, git_env, run_git_text, scratch_index
from archy.gitnested import nested_repos

# Relative dates that git resolves to approximately "now". A garbage string also
# resolves to now, so these words are the allowlist that keeps a deliberate
# `--since now` from being refused as a typo.
_NOW_LIKE = frozenset({"now", "today"})
_DATE_WORDS = frozenset({*_NOW_LIKE, "yesterday", "midnight", "noon"})
_RELATIVE_DATE = re.compile(
    r"^\d+\s+(second|minute|hour|day|week|month|year)s?\s+ago$", re.IGNORECASE
)
_DOTTED_RELATIVE_DATE = re.compile(
    r"^\d+\.(second|minute|hour|day|week|month|year)s?$", re.IGNORECASE
)
_LAST_PERIOD = re.compile(r"^last\s+(week|month|year)$", re.IGNORECASE)
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y%m%d",
    "%Y-%m",
    "%Y",
    "%b %d %Y",
    "%B %d %Y",
    "%d %b %Y",
    "%d %B %Y",
    "%m/%d/%Y",
)
# git's "about now" for an unparseable --since is the current epoch second;
# only absorb the resolve-call skew itself. A wider window (e.g. 120s) also
# refused legitimate relative dates like "1 minute ago" / "30 seconds ago".
_NOW_SKEW_SECONDS = 2


class ArgumentRefusal(ValueError):
    """A refusal that names one of the caller's arguments.

    Each surface spells that argument its own way: the message carries the CLI
    flag, and `for_argument` gives the MCP argument of the same name (#1565).
    """

    def __init__(self, flag: str, before: str, after: str) -> None:
        self.flag, self.before, self.after = flag, before, after
        super().__init__(f"{before}{flag}{after}")

    def for_argument(self) -> str:
        return f"{self.before}{self.flag.removeprefix('--').replace('-', '_')}{self.after}"


def argument_message(exc: Exception) -> str:
    """The refusal as an MCP caller reads it: arguments spelled as the tool takes them."""
    return exc.for_argument() if isinstance(exc, ArgumentRefusal) else str(exc)


class InvalidSinceError(ArgumentRefusal):
    """``since`` is neither a git ref nor a date git understands.

    Carries the original value so CLI/MCP surfaces can name it in the refusal
    instead of collapsing into an empty result set.
    """

    def __init__(self, value: str) -> None:
        self.value = value
        super().__init__(
            "--since",
            "invalid ",
            f" value {value!r}: not a git ref and not a date git understands",
        )


def _run_git(
    repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None
) -> TextDone:
    """Run `git -C repo args`, capturing text output.

    ``surrogateescape`` round-trips non-UTF8 path bytes instead of crashing the
    decode: git's default ``core.quotePath`` already ASCII-escapes them, but a
    repo with ``core.quotePath=false`` would otherwise break the "no git here"
    contract every caller degrades on. ``check=False`` is for the callers that
    read the exit code themselves.
    """
    return run_git_text(repo, *args, check=check, env=env)


def is_shallow_history(root: Path) -> bool:
    """True when ``root`` sits in a shallow clone, whose churn and co-change are truncated (#756).

    False outside a repository or when git is unavailable: there is no history
    to call truncated, and the callers already say so separately.
    """
    try:
        proc = _run_git(root, "rev-parse", "--is-shallow-repository", check=False)
    except FileNotFoundError:
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def resolve_repo_root(root: Path) -> Path | None:
    """The git top-level for ``root``, or ``None`` if it is not in a repo.

    ``None`` (rather than a raise) is the shared "no git here" contract every
    caller degrades on.
    """
    try:
        proc = _run_git(root, "rev-parse", "--show-toplevel")
    except (FileNotFoundError, GitFailed):
        return None
    repo = Path(proc.stdout.removesuffix("\n"))
    # Keep the scan's spelling for paths relative to the checkout, including diff --since.
    return DiskNames(repo).prefix_of(root.resolve()) or repo


def git_failure(repo: Path, *args: str) -> str | None:
    """Git's own reason for refusing `git -C repo args`, or None.

    None when the command succeeds, when git is not installed, and when `repo` is
    simply outside any repository: the callers' own wording covers those. Anything
    else (`safe.directory`, a broken config, a corrupt object) is git's to explain.
    """
    try:
        proc = run_git_text(repo, *args, errors="replace", env={**git_env(), "LC_ALL": "C"})
    except FileNotFoundError:
        return None
    if proc.returncode == 0 or "not a git repository (or any" in proc.stderr:
        return None
    return fatal_line(proc.stderr)


def fatal_line(stderr: str) -> str | None:
    """The first `fatal:` or `error:` line of git's stderr, else its last line."""
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    if not lines:
        return None
    return next((line for line in lines if line.startswith(("fatal:", "error:"))), lines[-1])


def history_failure(root: Path) -> str | None:
    """Why git history under `root` cannot be read, when git has a reason to give.

    Runs the whole log, as the callers' own does, so a missing older object is found.
    Only a failure path calls this. A repository with no commits yet is not a
    failure here: the callers name that themselves.
    """
    reason = git_failure(root, "rev-parse", "--show-toplevel") or git_failure(
        root, "log", "--root", "-M", "--name-status", "--format="
    )
    return None if _is_unborn(reason) else reason


def head_failure(root: Path) -> str | None:
    """Why the HEAD commit under `root` cannot be read, unless there is none yet."""
    reason = git_failure(root, "log", "-1", "--format=%H")
    return None if _is_unborn(reason) else reason


def _is_unborn(reason: str | None) -> bool:
    return reason is not None and "does not have any commits yet" in reason


def no_history_phrase(root: Path, otherwise: str) -> str:
    """`otherwise`, unless git itself said why it could not read the repository."""
    reason = history_failure(root)
    return otherwise if reason is None else f"git failed in {root}: {reason}"


def resolve_changed_paths(path: Path, files: list[Path]) -> list[Path]:
    """Anchor changed-file args against PATH, retrying missing relatives elsewhere.

    Existing project-relative paths take precedence. Then a git-root candidate,
    then one relative to the current directory (what a shell tab-completes, #1198).
    Each is used only if it exists and lies inside PATH, so a deleted project
    file is never matched to a namesake elsewhere in the repository. Absolute
    paths and paths missing from every root keep their original resolution,
    including when git is unavailable or PATH is outside a work tree.
    """
    resolved = [path / f for f in files]
    missing = [i for i, f in enumerate(files) if not f.is_absolute() and not on_disk(resolved[i])]
    if not missing:
        return resolved
    project = path.resolve()
    roots = _fallback_roots(path)
    for i in missing:
        found = _first_inside(project, [root / files[i] for root in roots])
        if found is not None:
            resolved[i] = found
    return resolved


def _fallback_roots(path: Path) -> list[Path]:
    """Roots to retry a missing relative file against: the git root, then the cwd."""
    roots = [Path.cwd()]
    if (repo_root := resolve_repo_root(path)) is not None:
        roots.insert(0, repo_root)
    return roots


def _first_inside(project: Path, candidates: list[Path]) -> Path | None:
    """The first candidate that exists and lies inside `project`, else `None`."""
    for candidate in candidates:
        if on_disk(candidate) and candidate.resolve().is_relative_to(project):
            return candidate
    return None


def refuse_files_outside(path: Path, files: list[Path]) -> None:
    """Raise `ValueError` for a named file that exists outside PATH, relative to the cwd.

    Without it the file is called deleted or renamed, which is false and ends in
    an empty selection (#1198). Only for files the caller typed: a list piped
    from `git diff` legitimately names files outside the project.
    """
    project = path.resolve()
    for f in files:
        if f.is_absolute() or on_disk(path / f):
            continue
        here = Path.cwd() / f
        if on_disk(here) and not here.resolve().is_relative_to(project):
            raise ValueError(
                f"{f} exists but is outside {path}; pass a file inside the project, "
                "or point PATH at a directory that contains it."
            )


def _resolves_to_commit(repo: Path, ref: str) -> bool:
    """True when `ref` names a commit (tag, branch, SHA, `HEAD~N`), False for a date or a typo."""
    verify = _run_git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return verify.returncode == 0


def require_commit(root: Path, ref: str, *, option: str = "--since") -> Path:
    """The git top-level for `root`, once `ref` is known to resolve to a commit.

    Raises ValueError naming the cause: not in a git repository (an `ArgumentRefusal`
    naming `option`), or `ref` is not a commit (a typo, a date, or a ref a shallow
    clone does not have).
    """
    repo = resolve_repo_root(root)
    if repo is None:
        plain = f"{root.resolve()} is not inside a git repository (or git is unavailable)"
        where = f"{no_history_phrase(root.resolve(), plain)}; "
        raise ArgumentRefusal(option, where, " compares against a git ref.")
    # `^X` passes `rev-parse --verify` but excludes X; it names no commit to read.
    if ref.startswith("^") or not _resolves_to_commit(repo, ref):
        raise ValueError(
            f"{ref!r} is not a git ref that resolves to a commit (a shallow clone may not have it)."
        )
    return repo


def is_ancestor_of_head(root: Path, ref: str) -> bool:
    """Whether `ref` is in HEAD's history. False also when git cannot tell."""
    verdict = _run_git(root, "merge-base", "--is-ancestor", ref, "HEAD", check=False)
    return verdict.returncode == 0


def _is_date_like(value: str) -> bool:
    """Whether `value` has a date spelling archy can validate before git parses it.

    Git's approxidate accepts a trailing fragment of many strings: `v2` becomes
    the 2nd of the month, `HEAD~99` a year, and `2 weks ago` two weeks. A missing
    ref then reads as a date and produces a window instead of a refusal (#1621).
    Refuse anything this modest allowlist does not recognise rather than guess.
    """
    text = value.strip()
    return (
        text.lower() in _DATE_WORDS
        or _is_relative_spelling(text)
        or _parses_as_iso(text)
        or _parses_as_rfc2822(text)
        or _parses_as_known_format(text)
    )


def _is_relative_spelling(text: str) -> bool:
    """Whether `text` is a relative date such as `2 weeks ago`, `3.days` or `last month`."""
    return any(
        pattern.fullmatch(text) for pattern in (_RELATIVE_DATE, _DOTTED_RELATIVE_DATE, _LAST_PERIOD)
    )


def _parses_as_iso(text: str) -> bool:
    """Whether `text` is an ISO 8601 date or datetime (a trailing `Z` meaning UTC)."""
    iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        datetime.fromisoformat(iso)
    except ValueError:
        return False
    return True


def _parses_as_rfc2822(text: str) -> bool:
    """Whether `text` is an RFC 2822 date."""
    try:
        parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return False
    return True


def _parses_as_known_format(text: str) -> bool:
    """Whether `text` matches one of the spellings in `_DATE_FORMATS`."""
    for fmt in _DATE_FORMATS:
        try:
            datetime.strptime(text, fmt)
        except ValueError:
            continue
        return True
    return False


def resolve_since_log_args(repo_root: Path, since: str) -> tuple[str, ...]:
    """Translate a ``--since`` value into ``git log`` argv fragments.

    - A value that resolves as a commit (tag, branch, SHA, ``HEAD~N``, ...)
      becomes ``("<value>..HEAD",)`` so the window is the commits after that
      ref, matching the help text's "refspec" promise.
    - A value with a recognised date spelling becomes ``("--since=<value>",)``.
      The allowlist precedes git's approximate parser so a missing ref such as
      ``v2`` or ``HEAD~99`` cannot be read as a date (#1621).
    - A value that is neither (typo / garbage) raises :class:`InvalidSinceError`
      instead of silently matching 0 commits the way bare ``--since=garbage``
      does (git treats unparseable dates as "now").
    """
    if _resolves_to_commit(repo_root, since):
        return (f"{since}..HEAD",)
    if not _is_date_like(since):
        raise InvalidSinceError(since)

    max_age = _since_max_age(repo_root, since)
    if _is_unparsed_now(max_age, since):
        raise InvalidSinceError(since)
    return (f"--since={since}",)


def _since_max_age(repo_root: Path, since: str) -> int:
    """The epoch git resolves `--since=<since>` to, or raise `InvalidSinceError`."""
    try:
        parsed = _run_git(repo_root, "rev-parse", f"--since={since}")
    except (FileNotFoundError, GitFailed) as exc:
        raise InvalidSinceError(since) from exc
    # `git rev-parse --since=X` prints `--max-age=<epoch>`.
    token = parsed.stdout.strip()
    try:
        return int(token.split("=", 1)[1])
    except (IndexError, ValueError) as exc:
        raise InvalidSinceError(since) from exc


def _is_unparsed_now(max_age: int, since: str) -> bool:
    """True when git resolved `since` to about now without `since` asking for now."""
    return (
        abs(max_age - int(time.time())) <= _NOW_SKEW_SECONDS
        and since.strip().lower() not in _NOW_LIKE
    )


def since_window_empty(repo_root: Path, since: str) -> bool:
    """True when the resolved ``--since`` window contains no commits.

    Used to put that fact in the JSON ``note`` instead of implying the project
    has no hotspots/coupling when the window itself is empty (e.g. ``--since``
    at HEAD).
    """
    args = resolve_since_log_args(repo_root, since)
    try:
        proc = _run_git(repo_root, "log", "--format=%H", "-1", *args)
    except (FileNotFoundError, GitFailed):
        return True
    return not proc.stdout.strip()


def fold_rename(renames: dict[str, str], path: str) -> str:
    """Follow ``path`` through the rename chain to its current name.

    Both log readers walk newest first. Fold the destination before recording
    each older rename: for a -> b -> a, we already know b ends at a when we
    read a -> b. This leaves a self-link at a instead of a cycle that resolves
    differently depending on the starting path.
    """
    seen = {path}
    while path in renames:
        path = renames[path]
        if path in seen:
            break
        seen.add(path)
    return path


class NameStatusEntry(NamedTuple):
    """One record from `git log --name-status -z`: status and its path(s)."""

    commit: str | None
    status: str
    paths: tuple[str, ...]


def parse_name_status_z(output: str) -> list[NameStatusEntry]:
    """Parse NUL-delimited `--name-status` output without C-quoting.

    With `-z`, git emits ``status\\0path\\0`` and ``R100\\0old\\0new\\0``; with
    ``--format=%H`` it prepends a commit hash and a newline before each status.
    Splitting on NUL keeps quotes, tabs, backslashes and newlines in a path
    intact. Without this, a path git C-quotes never matches a graph node, so a
    real file reports churn 0 (#1628).
    """
    tokens = output.split("\0")
    entries: list[NameStatusEntry] = []
    commit: str | None = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token:
            continue
        if token.startswith("\n"):
            status = token[1:]
        elif _is_commit_hash(token):
            commit = token
            continue
        else:
            # `--format=` has no commit marker and its first status has no newline.
            status = token
        entry = _read_entry(commit, status, tokens, index)
        entries.append(entry)
        index += len(entry.paths)
    return entries


def _read_entry(commit: str | None, status: str, tokens: list[str], index: int) -> NameStatusEntry:
    """The entry for `status` whose path tokens start at `tokens[index]`."""
    if not status:
        raise ValueError("git --name-status output contains an empty status")
    width = 2 if status[0] in ("R", "C") else 1
    if index + width > len(tokens):
        raise ValueError("git --name-status output ended before its path")
    paths = tuple(tokens[index : index + width])
    if any(not path for path in paths):
        raise ValueError("git --name-status output contains an empty path")
    return NameStatusEntry(commit=commit, status=status, paths=paths)


def _is_commit_hash(token: str) -> bool:
    """True for a bare SHA-1 or SHA-256 commit id."""
    return (
        len(token) in (40, 64)
        and "\t" not in token
        and all(character in "0123456789abcdef" for character in token)
    )


def normalize_py_path(repo_root: Path, path: str, names: DiskNames) -> str | None:
    """Repo-relative git path -> absolute resolved ``str``, or ``None`` if not ``.py``.

    ``resolve()`` normalizes against symlinks and ``..`` segments so the key
    matches the graph node ``path`` (also produced by ``parse_file``), letting a
    churn/co-change entry be joined to its module without path-shape mismatches.
    """
    if not path.endswith(".py"):
        return None
    return str(names.locate((repo_root / path).resolve()))


class ChangedPython(NamedTuple):
    """The files that differ from a ref (`.py` only, unless from `changed_files_since`):

    still present, and gone from their old path.
    """

    present: tuple[str, ...]
    removed: tuple[str, ...]


def changed_python_since(root: Path, ref: str) -> ChangedPython:
    """`.py` paths (relative to `root`) that differ between `ref` and the working tree.

    The working tree is compared, not `HEAD`, so a commit since `ref`, an
    uncommitted edit and a new untracked file all count: it answers "what would a
    reviewer of my branch see". A file that was renamed is `present` under its new
    name and `removed` under the old one; a deleted file is only `removed`. `ref`
    must resolve to a commit: a date is not a ref here and a typo is refused
    naming it, never answered with an empty list. Raises ValueError when `root`
    is not in a git repository or `ref` is not a commit.
    """
    return _changed_since(root, ref, suffix=".py")


def changed_files_since(root: Path, ref: str) -> ChangedPython:
    """`changed_python_since` for every file type, so a non-Python file can still trigger a rule.

    `affected.run_all_when_changed` may name `pyproject.toml` or a CI file, and a
    `.py`-only list would never show it as changed.
    """
    return _changed_since(root, ref, suffix="")


def _changed_since(root: Path, ref: str, *, suffix: str) -> ChangedPython:
    repo = require_commit(root, ref)
    with scratch_index(repo) as env:
        diff = _git_z(repo, "diff", "--name-status", "-z", "-M", ref, "--", env=env)
        # The listing reads the same copy, so both answers come from one index.
        untracked = _git_z(repo, "ls-files", "--others", "--exclude-standard", "-z", env=env)
    present, removed = _status_paths(iter(diff))
    present.update(untracked)
    for path, old in _gitlinks(repo, ref).items():
        # git is told not to look inside submodules, so a checked-out one is asked
        # here even when the diff did not name it.
        if path in present | removed or (repo / path / ".git").exists():
            expanded, gone = _submodule_changes(repo, path, old)
            present.update(expanded)
            removed.update(gone)
    # `git rm --cached` reports a deletion but leaves the file on disk.
    removed = {path for path in removed if not on_disk(repo / path)}
    return ChangedPython(
        present=_project_relative(repo, root, present, suffix),
        removed=_project_relative(repo, root, removed, suffix),
    )


def _status_paths(fields: Iterator[str]) -> tuple[set[str], set[str]]:
    """Parse `--name-status -z` into `(present, removed)` repo-relative paths."""
    present: set[str] = set()
    removed: set[str] = set()
    for status in fields:
        # `R100\0old\0new\0` carries two paths; the other statuses carry one.
        if status[:1] in ("R", "C"):
            old, new = next(fields), next(fields)
            present.add(new)
            if status[:1] == "R":
                removed.add(old)
            continue
        path = next(fields)
        (removed if status == "D" else present).add(path)
    return present, removed


def _gitlinks(repo: Path, ref: str) -> dict[str, str]:
    """`path -> commit` for every gitlink in the tree at `ref`."""
    links: dict[str, str] = {}
    for entry in _git_z(repo, "ls-tree", "-r", "-z", ref):
        meta, _, path = entry.partition("\t")
        fields = meta.split()
        if len(fields) == 3 and fields[0] == "160000":
            links[path] = fields[2]
    return links


def _submodule_changes(repo: Path, path: str, old: str) -> tuple[set[str], set[str]]:
    """Files changed inside the submodule at `path` since the `old` gitlink."""
    sub = repo / path
    head = _run_git(sub, "rev-parse", "HEAD", check=False)
    if head.returncode != 0:
        return set(), set()
    present: set[str] = set()
    removed: set[str] = set()
    new = head.stdout.strip()
    # Committed since the recorded gitlink, then in the working tree, then staged.
    committed = [("--name-status", "-z", "-M", old, new)] if new != old else []
    with scratch_index(sub, submodule=True) as env:
        for args in (
            *committed,
            ("--name-status", "-z", "-M", "HEAD"),
            ("--cached", "--name-status", "-z", "-M", "HEAD"),
        ):
            moved, gone = _status_paths(iter(_git_z_optional(sub, "diff", *args, env=env)))
            present.update(f"{path}/{name}" for name in moved)
            removed.update(f"{path}/{name}" for name in gone)
        untracked = ("ls-files", "--others", "--exclude-standard", "-z")
        present.update(f"{path}/{name}" for name in _git_z_optional(sub, *untracked, env=env))
    return present, removed


def _git_z_optional(repo: Path, *args: str, env: dict[str, str] | None = None) -> list[str]:
    """`git -C repo args` as NUL-delimited fields, or [] when git refuses."""
    try:
        proc = _run_git(repo, *args, check=False, env=env)
    except FileNotFoundError:
        return []
    if proc.returncode != 0:
        return []
    return [part for part in proc.stdout.split("\0") if part]


def git_visible_python(root: Path) -> frozenset[str]:
    """`.py` paths under `root` that git tracks or would add, relative to `root`.

    Leaves out ignored files and the contents of nested repositories and submodules:
    what a checkout of a ref can never hold.
    """
    listed = ("ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", "*.py")
    names = DiskNames(root)
    return frozenset(names.spell(name) for name in _git_z(root, *listed))


def _git_z(repo: Path, *args: str, env: dict[str, str] | None = None) -> list[str]:
    return [part for part in _run_git(repo, *args, env=env).stdout.split("\0") if part]


def _project_relative(repo: Path, root: Path, paths: set[str], suffix: str) -> tuple[str, ...]:
    """Repo-relative paths ending in `suffix`, made relative to `root`; outside it, dropped.

    A link is named by its target. One whose target is outside `root` is named by
    where it sits: the scan has a module there, and the link is what changed (#1820).
    """
    base = root.resolve()
    names = DiskNames(base)
    kept: set[str] = set()
    for rel in paths:
        if not rel.endswith(suffix):
            continue
        places = (_below(names, base, path) for path in _real_then_in_tree(repo / rel))
        # The first that is inside the project, so one changed path is one entry.
        kept.update(list(filter(None, places))[:1])
    return tuple(sorted(kept))


def _real_then_in_tree(path: Path) -> tuple[Path, ...]:
    """`path` with every link followed and, when it is a link to a file, as it sits there too.

    A link to a directory or to nothing is no module wherever it leads, so it
    has the one place.
    """
    # Not `resolve()`: before 3.13 it raises RuntimeError on a link loop.
    real = Path(os.path.realpath(path))
    in_tree = Path(os.path.realpath(path.parent)) / path.name
    # `on_disk` first: a link can name a target too long for the disk (#1873).
    is_file = on_disk(real) and real.is_file()
    return (real, in_tree) if real != in_tree and is_file else (real,)


def _below(names: DiskNames, base: Path, path: Path) -> str | None:
    try:
        return names.locate(path).relative_to(base).as_posix()
    except ValueError:
        return None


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

    A repository nested under ``root`` (a submodule, or an untracked clone) is
    counted from its own log, which the enclosing one never names (#1953).
    """
    repo_root = resolve_repo_root(root)
    if repo_root is None:
        return None
    window = resolve_since_log_args(repo_root, since) if since else ()
    ref = since if since and _resolves_to_commit(repo_root, since) else None
    return _churn_of(root, repo_root, window, ref)


def _churn_of(
    root: Path, repo_root: Path, window: tuple[str, ...], ref: str | None
) -> dict[str, int] | None:
    """`git_churn` with the `git log` arguments for its window, and the ref they came from."""
    log_stdout = _churn_log(root, repo_root, window)
    if log_stdout is None:
        return None
    counts = Counter(_count_churn(log_stdout, repo_root, DiskNames(root.resolve())))
    # Added, not replaced: a directory that became a submodule has both histories.
    for child in nested_repos(root, repo_root):
        counts.update(_child_churn(repo_root, child, window, ref))
    return dict(counts)


def _child_churn(
    repo_root: Path, child: Path, window: tuple[str, ...], ref: str | None
) -> dict[str, int]:
    """The churn of one nested repository; empty when it has no history to read.

    A date means the same in the child. A ref names a commit of the parent: the
    child is read from the commit recorded for it there, or, with none it holds
    (new, moved, untracked), from that commit's date.
    """
    if ref is not None:
        recorded = _gitlinks(repo_root, ref).get(child.relative_to(repo_root).as_posix())
        if recorded is not None and _resolves_to_commit(child, recorded):
            window, ref = (f"{recorded}..HEAD",), recorded
        else:
            at = _run_git(repo_root, "show", "-s", "--format=%ct", f"{ref}^{{commit}}")
            window, ref = (f"--max-age={at.stdout.strip()}",), None
    try:
        return _churn_of(child, child, window, ref) or {}
    except NoCommitsError:
        return {}


def _churn_log(root: Path, repo_root: Path, window: tuple[str, ...]) -> str | None:
    """The `git log --name-status` text, None when git cannot read it, or NoCommitsError."""
    # `-M` forces rename detection regardless of the user's `diff.renames`
    # config so the `R` records we rely on are always present. `-z` gives raw
    # NUL-delimited paths: without it, git C-quotes a path containing a quote,
    # backslash, tab or newline, and that quoted name never joins to a graph
    # node (#1628).
    args = [
        "log",
        "--root",  # Count the initial commit even with log.showRoot=false.
        "-M",
        "-z",
        "--name-status",
        "--format=%H",  # The commit of each entry, for `_link_commits`.
    ]
    args.extend(window)
    try:
        if not window:
            return history_log(repo_root, tuple(args))
        return run_git_text(repo_root, *args, check=True).stdout
    except GitFailed as exc:
        # A fresh `git init` (zero commits) is a repo, not a missing one: git
        # fails with exit 128 and "does not have any commits yet", which used
        # to collapse into the same "not a git repository" message. Surface it
        # so callers can point the user at committing instead of at git.
        if exc.stderr and "does not have any commits yet" in exc.stderr:
            raise NoCommitsError(f"{root} has no commits yet") from exc
        return None


def _nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)


def _link_target(base: Path, real_base: Path, path: str) -> str | None:
    """The `.py` under `base` that the symlink `path` points at, relative to it; else None."""
    if not path.endswith(".py") or not os.path.islink(base / path):
        return None
    target = (base / path).resolve()
    if target.suffix != ".py" or not target.is_relative_to(real_base):
        return None
    return target.relative_to(real_base).as_posix()


_LINK_MODE = "120000"


def tracked_links(base: Path, paths: Iterable[str]) -> dict[str, str]:
    """Each of `paths` that is a tracked symlink to a tracked `.py` under `base`, to its target.

    Both are spelled relative to `base`. Any other link is left to stand for its
    target: nothing else carries the history of a module only the link holds.
    """
    real_base = base.resolve()
    found = {p: to for p in paths if (to := _link_target(base, real_base, p)) is not None}
    if not found:
        return {}
    named = ("--", *found, *found.values())
    # git composes a name the disk may hold decomposed, so compare composed.
    listed = _git_z(base, "--literal-pathspecs", "ls-files", "-z", *named)
    tracked = {_nfc(name) for name in listed}
    return {p: to for p, to in found.items() if _nfc(p) in tracked and _nfc(to) in tracked}


def _link_commits(repo_root: Path, links: Iterable[str]) -> set[tuple[str | None, str]]:
    """The (commit, path) pairs where a commit left `path` a symlink, or removed one (#1631).

    Read from each commit's file modes, so it holds across branches and whatever
    the working tree looks like now.
    """
    log = ("log", "--root", "--full-history", "--no-renames", "--raw", "-z", "--format=%H")
    fields = iter(_git_z(repo_root, "--literal-pathspecs", *log, "--", *links))
    found: set[tuple[str | None, str]] = set()
    commit = None
    for field in fields:
        field = field.lstrip("\n")
        if not field.startswith(":"):
            commit = field
            continue
        old, new = field[1:].split(" ")[:2]
        path = next(fields)
        removed = new == "000000"
        if (old if removed else new) == _LINK_MODE:
            found.add((commit, path))
    return found


def _without_link_commits(repo_root: Path, entries: list[NameStatusEntry]) -> list[NameStatusEntry]:
    """`entries` less those made to a path while it was a symlink to a tracked `.py`.

    A commit to such a link is not a commit to the file it points at.
    """
    links = tracked_links(repo_root, {entry.paths[-1] for entry in entries})
    if not links:
        return entries
    dropped = _link_commits(repo_root, links)
    return [entry for entry in entries if (entry.commit, entry.paths[-1]) not in dropped]


def _raw_counts(entries: Iterable[NameStatusEntry]) -> tuple[Counter[str], dict[str, str]]:
    """Per-path commit counts and the rename links (old path to new path) in the log."""
    raw_counts: Counter[str] = Counter()
    renames: dict[str, str] = {}
    for entry in entries:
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


def _count_churn(log_stdout: str, repo_root: Path, names: DiskNames) -> dict[str, int]:
    """Commit counts per live `.py` path, with rename history folded onto the current path."""
    entries = _without_link_commits(repo_root, parse_name_status_z(log_stdout))
    raw_counts, renames = _raw_counts(entries)
    counts: Counter[str] = Counter()
    for path, n in raw_counts.items():
        normalized = normalize_py_path(repo_root, fold_rename(renames, path), names)
        if normalized is not None:
            counts[normalized] += n
    return dict(counts)

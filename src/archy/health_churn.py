"""Commits per file for `archy health --churn` (#1113).

Churn is the number of commits that touched a file (`archy.gitlog.git_churn`).
Unlike the rest of `archy health` it needs git history, so it can refuse where the
rest cannot: outside a repository, and in a repository with no commits. Both raise
an `ArgumentRefusal` with the reason, never a report whose churn number is
silently absent.

archy:owns        commits_per_file, shallow_churn_notes
"""

from __future__ import annotations

from pathlib import Path

from archy.gitlog import (
    ArgumentRefusal,
    NoCommitsError,
    git_churn,
    is_shallow_history,
    no_history_phrase,
)

SHALLOW_CHURN_NOTE = (
    "History is shallow (git clone --depth): commit counts are truncated, so "
    "findings_per_commit is not weighted by the real churn. Run `git fetch --unshallow`."
)


def shallow_churn_notes(root: Path, churn: bool) -> tuple[str, ...]:
    """The caveat `--churn` owes a shallow clone; empty when it owes none."""
    return (SHALLOW_CHURN_NOTE,) if churn and is_shallow_history(root) else ()


def commits_per_file(root: Path, files: dict[str, Path]) -> dict[str, int]:
    """Commit count for each project-relative path in `files`; 0 for a file git never saw.

    A file that is untracked or new has no history, which is a real count of zero
    and not a missing one. The whole history is counted, whatever `--since` limits
    the report to: churn says how often a file changes, not what changed lately.
    """
    try:
        counts = git_churn(root)
    except NoCommitsError as exc:
        why = f" needs history, and {root.resolve()} has no commits yet"
        raise ArgumentRefusal("--churn", "", why) from exc
    if counts is None:
        plain = f"{root.resolve()} is not inside a git repository"
        why = f" needs git history, and {no_history_phrase(root.resolve(), plain)}"
        raise ArgumentRefusal("--churn", "", why)
    return {rel: counts.get(str(path.resolve()), 0) for rel, path in files.items()}

"""Commits per file for `archy health --churn` (#1113).

Churn is the number of commits that touched a file (`archy.gitlog.git_churn`).
Unlike the rest of `archy health` it needs git history, so it can refuse where the
rest cannot: outside a repository, and in a repository with no commits. Both raise
an `ArgumentRefusal` with the reason, never a report whose churn number is
silently absent.

archy:owns        commits_per_file
"""

from __future__ import annotations

from pathlib import Path

from archy.gitlog import ArgumentRefusal, NoCommitsError, git_churn, no_history_phrase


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

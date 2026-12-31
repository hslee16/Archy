"""What both surfaces need to run and word the refactor lenses.

The CLI and the MCP server are sibling surfaces and neither imports the other, so
what they share lives below both.

archy:owns        RefactorNoteInputs, git_reason_for, missing_git_phrase,
                  refactor_churn, refactor_note, rows_for_lens, skipped_git_phrase,
                  validate_since
archy:mirrored-by RefactorNoteInputs -> archy.cli_render_git, archy.mcp_runs_git,
                  git_reason_for -> archy.cli_git, archy.mcp_runs_git,
                  refactor_churn -> archy.cli_git, archy.mcp_runs_git,
                  refactor_note -> archy.cli_render_git, archy.mcp_runs_git,
                  rows_for_lens -> archy.cli_git, archy.mcp_runs_git,
                  validate_since -> archy.cli_git, archy.mcp_runs_git
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.gitlog import (
    NoCommitsError,
    git_churn,
    history_failure,
    no_history_phrase,
    resolve_repo_root,
    resolve_since_log_args,
)
from archy.hotspots import _hotspot_rank_key
from archy.refactor_notes import (
    EMPTY_SCAN_NOTE,
    FusedNoteInputs,
    empty_window_note,
    fused_refactor_note,
)


class RefactorNoteInputs(BaseModel):
    """What `refactor_note` words its note from: the lens, what ran, what was found."""

    model_config = ConfigDict(frozen=True)

    lens: str
    has_rows: bool
    modules_scanned: int | None = None
    git_available: bool | None
    min_risk: float
    missing_git: str
    no_commits: bool = False
    # Set only when git ran and the --since window held no commits at all.
    empty_window_since: str | None = None
    # How the caller spells that argument: the CLI flag, or the MCP argument.
    since_option: str = "--since"
    git_reason: str | None = None


def git_reason_for(path: Path, git_available: bool | None) -> str | None:
    """Git's own reason when the churn lens ran and could not read the history."""
    return history_failure(path) if git_available is False else None


def skipped_git_phrase(path: Path, git_available: bool | None, no_commits: bool) -> str:
    """`missing_git_phrase` when the churn lens had nothing to read; asking costs a process."""
    return missing_git_phrase(path, no_commits) if git_available is False else ""


def missing_git_phrase(path: Path, no_commits: bool) -> str:
    return (
        f"{path} has no commit history yet"
        if no_commits
        else no_history_phrase(
            path, f"{path} is not inside a git repository (or git is unavailable)"
        )
    )


def refactor_note(note: RefactorNoteInputs) -> str | None:
    """Lens-aware empty/degraded note for archy_what_to_refactor_next.

    behavioral needs git; structural never does; fused runs both and degrades
    to structural-only off git. A non-empty single-lens result needs no note.
    An empty --since window is named so it is not mistaken for a calm codebase.
    """
    if note.modules_scanned == 0:
        return EMPTY_SCAN_NOTE
    if note.lens == "fused":
        return fused_refactor_note(
            FusedNoteInputs(
                has_rows=note.has_rows,
                min_risk=note.min_risk,
                git_available=bool(note.git_available),
                no_commits=note.no_commits,
                window_since=note.empty_window_since,
                since_option=note.since_option,
                git_reason=note.git_reason,
            )
        )
    if note.has_rows:
        return None
    if note.empty_window_since:
        return empty_window_note(note.empty_window_since, note.since_option)
    return _empty_lens_note(note.lens, note.git_available, note.missing_git, note.min_risk)


def _empty_lens_note(
    lens: str, git_available: bool | None, missing_git: str, min_risk: float
) -> str:
    """The note for a lens that surfaced nothing, worded per lens and per git state."""
    if lens == "behavioral":
        if not git_available:
            return (
                f"{missing_git}; "
                "the behavioral lens needs git history to compute per-file churn. "
                "Use lens='structural' for a git-free 'is this edit dangerous?' "
                "signal instead."
            )
        return (
            "No behavioral hotspots surfaced: no file is both complex and "
            "frequently changed (CC x churn). The project is likely small, "
            "young, or structurally clean."
        )
    return (
        f"No module is central and fragile above min_risk={min_risk}. Lower "
        "min_risk (pass 0 to surface every module) to widen the lens."
    )


def validate_since(path: Path, since: str | None) -> None:
    # Refuse a garbage `since` even when lens='structural' skips the git call,
    # so a typo cannot silently look like "nothing to prioritize".
    if since is not None:
        repo = resolve_repo_root(path)
        if repo is not None:
            resolve_since_log_args(repo, since)


def refactor_churn(path: Path, lens: str, since: str | None):
    """Per-file churn and whether the repo has no commits at all.

    The behavioral lens needs git; the structural lens never does, so skip the
    git call entirely for structural (since is irrelevant there). A repo with
    zero commits degrades the same way but gets its own note wording.
    """
    if lens == "structural":
        return None, False
    try:
        return git_churn(path, since=since), False
    except NoCommitsError:
        return None, True


def rows_for_lens(rows: list, lens: str) -> list:
    if lens != "behavioral":
        # structural: churn=None already restricts rows to the edit_risk lens, sorted
        # by priority (== normalized edit_risk), matching the old high-risk ranking.
        return rows
    # Keep only rows the behavioral lens fired on and restore the pure
    # CC x churn ranking (the fused `priority` would let a both-lens module
    # outrank a bigger pure hotspot).
    return sorted(
        (r for r in rows if "hotspot" in r.lenses),
        key=lambda r: _hotspot_rank_key(
            int(r.hotspot_score or 0),
            int(r.churn or 0),
            r.module,
        ),
    )

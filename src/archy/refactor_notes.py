"""Shared wording for fused refactor-priority notes.

archy:owns        FusedNoteInputs, empty_window_note, function_hotspots_note,
                  function_hotspots_since_refusal, fused_refactor_note,
                  with_shallow_note
archy:mirrored-by empty_window_note -> archy.cli_render_git, archy.refactor_lens,
                  function_hotspots_note -> archy.cli_render_git, archy.mcp_runs_git,
                  function_hotspots_since_refusal -> archy.cli_git, archy.mcp_runs_git,
                  with_shallow_note -> archy.cli_render_git, archy.mcp_runs_git
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


def empty_window_note(since: str, option: str = "--since") -> str:
    """Shared wording for an empty commit window. `option` is how the caller
    spells the argument: the CLI flag, or the MCP argument `since` (#1804)."""
    return (
        f"No commits in the {option} window ({since}). "
        f"Widen the window or omit {option} to use full history."
    )


EMPTY_SCAN_NOTE = "0 internal modules scanned; nothing was analysed."


SHALLOW_HISTORY_NOTE = (
    "History is shallow (git clone --depth): churn and co-change are truncated, so this "
    "ranks mostly on complexity. Run `git fetch --unshallow` for real numbers."
)


def with_shallow_note(note: str | None, shallow: bool) -> str | None:
    """`note` with the shallow-history caveat added when the clone is shallow."""
    if not shallow:
        return note
    return SHALLOW_HISTORY_NOTE if note is None else f"{note} {SHALLOW_HISTORY_NOTE}"


FUNCTION_HOTSPOT_BASIS = (
    "Ranked by cyclomatic complexity x the number of commits behind the function's "
    "current lines (git blame; a commit whose lines were later overwritten is not "
    "counted). It orders functions to look at first; it is not a quality verdict."
)


def function_hotspots_since_refusal(name: str) -> str:
    """Why a per-function ranking refuses a commit window, named as the caller spelled it."""
    return (
        f"{name} does not apply to a per-function ranking: the churn behind a function "
        f"is read from `git blame`, which has no commit window. Drop {name}."
    )


def function_hotspots_note(file: str, found: int) -> str:
    """The basis of a per-function ranking, or why it is empty, for every surface."""
    if found == 0:
        return f"No functions found in {file}. {FUNCTION_HOTSPOT_BASIS}"
    return FUNCTION_HOTSPOT_BASIS


class FusedNoteInputs(BaseModel):
    """What the fused note is worded from: what ran and what was found."""

    model_config = ConfigDict(frozen=True)

    has_rows: bool
    min_risk: float
    git_available: bool
    no_commits: bool = False
    # Set only when git ran and the --since window held no commits at all.
    window_since: str | None = None
    # How the caller spells that argument: the CLI flag, or the MCP argument.
    since_option: str = "--since"
    # Git's own reason when it refused a repository that does exist (#1629).
    git_reason: str | None = None


def fused_refactor_note(note: FusedNoteInputs) -> str | None:
    """Explain an empty or degraded fused ranking on CLI text, CLI JSON and MCP surfaces."""
    if not note.has_rows:
        return _empty_ranking_note(note)
    if note.git_available:
        return _structural_only_window_note(note) if note.window_since else None
    return _structural_only_note(no_commits=note.no_commits, git_reason=note.git_reason)


def _structural_only_window_note(note: FusedNoteInputs) -> str:
    """Rows exist, but the churn lens saw no commits at all, so they are structural-only."""
    option = note.since_option
    return (
        f"No commits in the {option} window ({note.window_since}), so the churn lens was not "
        "evaluated and these rows are ranked on structure alone. "
        f"Widen the window or omit {option} to use full history."
    )


def _empty_ranking_note(note: FusedNoteInputs) -> str:
    """Why the fused ranking has no rows."""
    min_risk = note.min_risk
    if note.git_available:
        if note.window_since:
            return empty_window_note(note.window_since, note.since_option)
        return (
            "No refactoring priorities surfaced: no file is both complex "
            "and frequently changed, and no module is central and fragile "
            f"above min_risk={min_risk}; nothing to prioritize. Lower min_risk to widen the "
            "structural lens."
        )
    if note.no_commits:
        return (
            "No commit history yet, so the CC x churn lens was skipped and "
            f"only the structural lens ran; no module is central and fragile "
            f"above min_risk={min_risk}. Lower min_risk to widen the "
            "structural lens. Run inside git for the fused view."
        )
    return (
        f"{_no_git(note.git_reason)}, so the CC x churn lens was skipped "
        f"and only the structural lens ran; no module is central and fragile above "
        f"min_risk={min_risk}. Lower min_risk to widen the structural lens. "
        f"{_way_back(note.git_reason)} for the fused view."
    )


def _way_back(git_reason: str | None) -> str:
    """What gets the churn lens running again."""
    return "Run inside git" if git_reason is None else "Fix what git reports"


def _no_git(git_reason: str | None) -> str:
    """What stopped the churn lens: git's own reason, else that there is no repository."""
    if git_reason is None:
        return "Not a git repository (or git is unavailable)"
    return f"Git could not read this repository: {git_reason}"


def _structural_only_note(*, no_commits: bool, git_reason: str | None) -> str:
    """Why a non-empty fused ranking is structural-only."""
    if no_commits:
        return (
            "No commit history yet; the CC x churn lens was skipped and "
            "this ranking is structural-only (edit-risk)."
        )
    return (
        f"{_no_git(git_reason)}; the CC x churn lens was skipped "
        "and this ranking is structural-only (edit-risk)."
    )

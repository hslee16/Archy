"""How many Python files differ between a git ref and the working tree (#1188).

`diff --since REF` on a clean tree, or against the wrong ref, prints the same
zero deltas as an edit that was structurally clean. This names the count, so an
agent that ran the gate before saving its edit, or passed the wrong ref, sees
that nothing was compared.

archy:owns        SinceChange, since_change
archy:mirrored-by since_change -> archy.cli_history, archy.mcp_runs_diff
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.gitlog import changed_python_since


class SinceChange(BaseModel):
    """The Python paths that differ from `ref`: present (added, modified, renamed to) or removed."""

    model_config = ConfigDict(frozen=True)

    ref: str
    files: int
    note: str


def since_change(root: Path, ref: str | None) -> SinceChange | None:
    """The count for `root` against `ref`, None without one; ValueError when not a commit there."""
    if ref is None:
        return None
    changed = changed_python_since(root, ref)
    files = len(set(changed.present) | set(changed.removed))
    if files == 0:
        note = f"no Python files differ from {ref}; there was nothing to compare"
    else:
        note = f"{files} Python file(s) differ from {ref}"
    return SinceChange(ref=ref, files=files, note=note)

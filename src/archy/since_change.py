"""How many Python files differ between a git ref and the working tree (#1188).

`diff --since REF` on a clean tree, or against the wrong ref, prints the same
zero deltas as an edit that was structurally clean. This names the count, so an
agent that ran the gate before saving its edit, or passed the wrong ref, sees
that nothing was compared. A changed archy.yaml is something to compare: it can
drop code out of the scan with no Python file touched (#1920).

archy:owns        SinceChange, config_changed, since_change
archy:mirrored-by since_change -> archy.cli_history, archy.mcp_runs_diff
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.gitlog import changed_files_since, changed_python_since, require_commit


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
    if files:
        note = f"{files} Python file(s) differ from {ref}"
    elif config_changed(root, ref):
        note = f"no Python files differ from {ref}, but archy.yaml does"
    else:
        note = f"no Python files differ from {ref}; there was nothing to compare"
    return SinceChange(ref=ref, files=files, note=note)


def config_changed(root: Path, ref: str) -> bool:
    """Whether the archy.yaml governing `root` was added, edited or removed since `ref`.

    The nearest one at or above `root` governs, so an edit to one further up does not count.
    """
    repo, here = require_commit(root, ref).resolve(), root.resolve()
    changed = changed_files_since(repo, ref)
    differ = {repo / name for name in (*changed.present, *changed.removed)}
    for config in (folder / "archy.yaml" for folder in (here, *here.parents)):
        # Resolved as the changed paths are, so a linked config is named by its target.
        if Path(os.path.realpath(config)) in differ:
            return True
        if config.exists():
            return False
    return False

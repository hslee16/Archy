"""The changed set of `affected --since REF`, read from git instead of piped in (#1179).

`git diff --name-only REF | archy affected --stdin` cannot say whether a missing
path was deleted, renamed or mistyped. With a ref the answer is known: git lists
a deleted file and the old name of a renamed one, so those are reported as
deleted and never offered a "did you mean" for a near-named file.

archy:owns        changed_since, trust_git_deletions
archy:mirrored-by changed_since -> archy.cli_graph, archy.mcp_runs_graph,
                  trust_git_deletions -> archy.cli_graph, archy.mcp_runs_graph
"""

from __future__ import annotations

from pathlib import Path

from archy.affected import Affected
from archy.gitlog import changed_files_since


def changed_since(path: Path, ref: str) -> tuple[list[Path], frozenset[str]]:
    """The files that differ from `ref` as `find_affected` inputs, and which of them git removed.

    Both are spelled `PATH / relative`, ready for `find_affected`: they must not go
    through `resolve_changed_paths`, which would join a relative PATH a second time
    (#1952). So a removed file is recognised in the result by the same spelling.
    Raises ValueError for a path outside git or a ref that is not a commit.
    """
    changed = changed_files_since(path, ref)
    removed = frozenset(str(path / rel) for rel in changed.removed)
    files = [path / rel for rel in (*changed.present, *changed.removed)]
    return files, removed


def trust_git_deletions(result: Affected, removed: frozenset[str]) -> Affected:
    """Report a path git removed as deleted, whatever `find_affected` guessed.

    `find_affected` treats a missing path with a close match as a likely typo. A
    rename from `foo.py` to `foo2.py` leaves `foo.py` close to a module that
    exists, so it came back unresolved with a hint. Git knows better.
    """
    confirmed = tuple(f for f in result.unresolved if f in removed)
    if not confirmed:
        return result
    return result.model_copy(
        update={
            "unresolved": tuple(f for f in result.unresolved if f not in removed),
            "unresolved_hints": tuple(h for h in result.unresolved_hints if h.ref not in removed),
            "deleted": tuple(sorted({*result.deleted, *confirmed})),
        }
    )

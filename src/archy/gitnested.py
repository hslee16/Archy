"""The other repositories checked out inside one: submodules and untracked clones (#1953).

The enclosing repository's log never names a file inside them, so `archy.gitlog`
reads each one's own.

archy:owns        nested_repos
"""

from pathlib import Path

from archy.gitcmd import run_git_text


def nested_repos(root: Path, repo_root: Path) -> list[Path]:
    """Each checked-out repository inside `repo_root` that lies under `root`."""
    untracked = _fields(repo_root, "ls-files", "--others", "--exclude-standard", "-z")
    nested = {name.rstrip("/") for name in untracked if name.endswith("/")}
    # From the index, so a submodule that is staged and not yet committed is one too.
    staged = (e.partition("\t") for e in _fields(repo_root, "ls-files", "--stage", "-z"))
    nested.update(path for meta, _, path in staged if meta.startswith("160000 "))
    scope = root.resolve()
    own = _common_dir(repo_root)
    children = [repo_root / path for path in sorted(nested)]
    return [c for c in children if c.resolve().is_relative_to(scope) and _is_other(c, own)]


def _is_other(child: Path, parent_common_dir: Path) -> bool:
    """Whether git answers for `child` with a history other than the parent's.

    It does not for a linked worktree, which would count that history again, nor
    for a broken `.git`, which git skips, and which would recurse for ever.
    """
    return (child / ".git").exists() and _common_dir(child) != parent_common_dir


def _common_dir(repo: Path) -> Path:
    """The git directory a repository shares with its linked worktrees."""
    return (repo / run_git_text(repo, "rev-parse", "--git-common-dir").stdout.strip()).resolve()


def _fields(repo: Path, *args: str) -> list[str]:
    return [part for part in run_git_text(repo, *args, check=True).stdout.split("\0") if part]

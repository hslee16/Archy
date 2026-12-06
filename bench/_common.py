"""Shared helpers for the bench sweep scripts.

Extracted so `hotspots_sweep.py` and `duplicates_sweep.py` (and any future
sweep) share one manifest loader and one clone/checkout routine instead of
copy-pasting them. Sweep scripts are run as `python bench/<name>.py`, so
`bench/` is on `sys.path[0]` and this module imports as `from _common import ...`.

archy:owns        clone_or_update, git_env, load_manifest, worktree_at
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import yaml  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "bench" / "projects.yaml"
WORKDIR = Path("/tmp/archy_bench")


def load_manifest() -> list[dict]:
    return yaml.safe_load(MANIFEST.read_text())["projects"]


def _has_commit(target: Path, sha: str) -> bool:
    probe = subprocess.run(
        ["git", "-C", str(target), "cat-file", "-e", sha], capture_output=True, check=False
    )
    return probe.returncode == 0


def clone_or_update(proj: dict) -> Path | None:
    """Clone/checkout a project at its pinned SHA; never raises -- on any failure
    return None so the caller can skip the project and keep the sweep going. The
    archy self-entry uses REPO_ROOT directly (its pin may name a tag that does
    not exist yet during a release PR)."""
    name = proj["name"]
    sha = proj["sha"]
    if name == "archy":
        return REPO_ROOT
    target = WORKDIR / name
    if not target.exists():
        WORKDIR.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(
            ["git", "clone", "--quiet", f"https://github.com/{proj['repo']}.git", str(target)],
        )
        if res.returncode != 0:
            return None
    if not _has_commit(target, sha):
        subprocess.run(["git", "-C", str(target), "fetch", "--quiet", "origin"], check=False)
    # A shallow clone cannot resolve an abbreviated pin, and a plain fetch does not
    # deepen it, so the checkout below failed and the project was skipped with no
    # reason given (found piloting #870, against clones cached shallow).
    if not _has_commit(target, sha):
        subprocess.run(
            ["git", "-C", str(target), "fetch", "--quiet", "--unshallow", "origin"],
            capture_output=True,
            check=False,
        )
    if (
        subprocess.run(
            ["git", "-C", str(target), "checkout", "--quiet", sha],
        ).returncode
        != 0
    ):
        return None
    subprocess.run(["git", "-C", str(target), "reset", "--hard", "--quiet", sha], check=False)
    subprocess.run(["git", "-C", str(target), "clean", "-fdx", "--quiet"], check=False)
    return target


def git_env() -> dict[str, str]:
    """The environment without `GIT_*`, for git run on a named directory.

    A hook or a wrapper exports `GIT_DIR` or `GIT_INDEX_FILE`, and those win over
    `-C`: `git worktree add` then writes its checkout into the inherited index and
    drops what was staged there.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


@contextmanager
def worktree_at(root: Path, ref: str, prefix: str = "archy-worktree-") -> Iterator[Path]:
    """A detached checkout of `ref`, removed on every exit path, `.archy/` untouched.

    Raises ValueError naming the cause when `root` is not a git repository, `ref`
    is not a commit or `git worktree add` fails, rather than letting the caller
    measure something else.
    """
    git = ["git", "-C", str(root)]
    env = git_env()
    probe = subprocess.run(
        [*git, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if probe.returncode != 0:
        raise ValueError(f"{ref!r} is not a commit in {root} (or {root} is not a git repository)")
    parent = Path(tempfile.mkdtemp(prefix=prefix))
    tree = parent / "tree"
    try:
        added = subprocess.run(
            [*git, "worktree", "add", "--detach", str(tree), ref],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        if added.returncode != 0:
            raise ValueError(
                f"`git worktree add` of {ref!r} failed in {root}: {added.stderr.strip()}"
            )
        yield tree
    finally:
        shutil.rmtree(parent, ignore_errors=True)
        subprocess.run([*git, "worktree", "prune"], capture_output=True, env=env, check=False)

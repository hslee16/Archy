"""Shared helpers for the bench sweep scripts.

Extracted so `hotspots_sweep.py` and `duplicates_sweep.py` (and any future
sweep) share one manifest loader and one clone/checkout routine instead of
copy-pasting them. Sweep scripts are run as `python bench/<name>.py`, so
`bench/` is on `sys.path[0]` and this module imports as `from _common import ...`.

archy:owns        CloneFailure, checkout_pin, clone_or_update, git_env, load_manifest, worktree_at
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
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


@dataclass(frozen=True)
class CloneFailure:
    """Why a project could not be checked out at its pin.

    `step` is the git step that failed: "clone", "fetch" (the pin was missing and
    fetching origin failed), "unshallow" (the clone is shallow and deepening it
    failed) or "checkout". `stderr` is what git said.
    """

    step: str
    stderr: str

    @property
    def reason(self) -> str:
        """One line for a ledger row or a SKIP message: the step, then git's last line."""
        lines = [line for line in self.stderr.splitlines() if line.strip()]
        return f"{self.step} failed: {lines[-1].strip()}" if lines else f"{self.step} failed"


def _clone_url(proj: dict) -> str:
    return f"https://github.com/{proj['repo']}.git"


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def _is_shallow(target: Path) -> bool:
    return _git("-C", str(target), "rev-parse", "--is-shallow-repository").stdout.strip() == "true"


def checkout_pin(proj: dict) -> Path | CloneFailure:
    """Clone/checkout a project at its pinned SHA; never raises.

    Returns the checkout, or a CloneFailure naming the step that failed and git's
    stderr, so a sweep can record why a project is missing instead of only that it
    is. The archy self-entry uses REPO_ROOT directly (its pin may name a tag that
    does not exist yet during a release PR).
    """
    name = proj["name"]
    sha = proj["sha"]
    if name == "archy":
        return REPO_ROOT
    target = WORKDIR / name
    if not target.exists():
        WORKDIR.mkdir(parents=True, exist_ok=True)
        res = _git("clone", "--quiet", _clone_url(proj), str(target))
        if res.returncode != 0:
            return CloneFailure("clone", res.stderr)
    fetch_failure: CloneFailure | None = None
    if not _has_commit(target, sha):
        res = _git("-C", str(target), "fetch", "--quiet", "origin")
        if res.returncode != 0:
            fetch_failure = CloneFailure("fetch", res.stderr)
    # A shallow clone cannot resolve an abbreviated pin, and a plain fetch does not
    # deepen it, so the checkout below failed and the project was skipped with no
    # reason given (found piloting #870, against clones cached shallow). Only a
    # shallow clone is deepened: on a complete one --unshallow is itself an error.
    if not _has_commit(target, sha) and _is_shallow(target):
        res = _git("-C", str(target), "fetch", "--quiet", "--unshallow", "origin")
        if res.returncode != 0:
            fetch_failure = CloneFailure("unshallow", res.stderr)
    if fetch_failure is not None and not _has_commit(target, sha):
        return fetch_failure
    res = _git("-C", str(target), "checkout", "--quiet", sha)
    if res.returncode != 0:
        return CloneFailure("checkout", res.stderr)
    subprocess.run(["git", "-C", str(target), "reset", "--hard", "--quiet", sha], check=False)
    subprocess.run(["git", "-C", str(target), "clean", "-fdx", "--quiet"], check=False)
    return target


def clone_or_update(proj: dict) -> Path | None:
    """`checkout_pin` for callers that only need to skip a project: None on any failure.

    A sweep that records or prints why a project was skipped should call
    `checkout_pin` and use `CloneFailure.reason` (#882).
    """
    result = checkout_pin(proj)
    return None if isinstance(result, CloneFailure) else result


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

"""Shared helpers for the bench sweep scripts.

Extracted so `hotspots_sweep.py` and `duplicates_sweep.py` (and any future
sweep) share one manifest loader and one clone/checkout routine instead of
copy-pasting them. Sweep scripts are run as `python bench/<name>.py`, so
`bench/` is on `sys.path[0]` and this module imports as `from _common import ...`.

archy:owns        CloneFailure, checkout_pin, clone_or_update, git_env, load_manifest,
                  worktree_at
archy:mirrored-by CloneFailure -> bench.coupling_sweep,
                  bench.duplicates_cochange_sweep, bench.health_parity,
                  bench.health_repro, bench.near_duplicates_sweep,
                  checkout_pin -> bench.coupling_sweep,
                  bench.duplicates_cochange_sweep, bench.health_parity,
                  bench.health_repro, bench.near_duplicates_sweep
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
from _repo_cache import GIT_TIMEOUT, WORKDIR, clone, has_commit, prepare_cache, usable_clone
from pydantic import BaseModel, ConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "bench" / "projects.yaml"


def load_manifest() -> list[dict]:
    return yaml.safe_load(MANIFEST.read_text())["projects"]


class CloneFailure(BaseModel):
    """Why a project could not be checked out at its pin.

    `step` is the git step that failed: "clone", "fetch" (the pin was missing and
    fetching origin failed), "unshallow" (the clone is shallow and deepening it
    failed) or "checkout". `stderr` is what git said.
    """

    model_config = ConfigDict(frozen=True)

    step: str
    stderr: str

    @property
    def reason(self) -> str:
        """One line for a ledger row or a SKIP message: the step, then git's last line."""
        lines = [line for line in self.stderr.splitlines() if line.strip()]
        return f"{self.step} failed: {lines[-1].strip()}" if lines else f"{self.step} failed"


def _clone_url(proj: dict) -> str:
    return f"https://github.com/{proj['repo']}.git"


def _is_shallow(target: Path) -> bool:
    probe = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--is-shallow-repository"],
        capture_output=True,
        check=False,
    )
    return probe.stdout.strip() == b"true"


def _step(step: str, *args: str) -> CloneFailure | None:
    """Run one git step; the CloneFailure naming it if git exits non-zero."""
    try:
        res = subprocess.run(
            ["git", *args], capture_output=True, text=True, check=False, timeout=GIT_TIMEOUT
        )
    except subprocess.TimeoutExpired as exc:
        return CloneFailure(step=step, stderr=f"timed out after {exc.timeout}s")
    return None if res.returncode == 0 else CloneFailure(step=step, stderr=res.stderr)


def _clone(proj: dict, target: Path) -> CloneFailure | None:
    try:
        prepare_cache(WORKDIR)
        if not usable_clone(target):
            clone(_clone_url(proj), target)
    except subprocess.TimeoutExpired as exc:
        return CloneFailure(step="clone", stderr=f"timed out after {exc.timeout}s")
    except subprocess.CalledProcessError as exc:
        return CloneFailure(step="clone", stderr=exc.stderr)
    except OSError as exc:
        return CloneFailure(step="clone", stderr=str(exc))
    return None


def _fetch_pin(target: Path, sha: str) -> CloneFailure | None:
    """Fetch origin, then deepen a shallow clone, until the pin is present.

    Returns the failure that left the pin missing, if one did. A shallow clone cannot
    resolve an abbreviated pin, and a plain fetch does not deepen it, so the checkout
    failed and the project was skipped with no reason given (found piloting #870,
    against clones cached shallow). Only a shallow clone is deepened: on a complete
    one --unshallow is itself an error and would hide the fetch's real cause.
    """
    if has_commit(target, sha):
        return None
    failure = _step("fetch", "-C", str(target), "fetch", "--quiet", "origin")
    if not has_commit(target, sha) and _is_shallow(target):
        unshallow = ["-C", str(target), "fetch", "--quiet", "--unshallow", "origin"]
        failure = _step("unshallow", *unshallow) or failure
    return None if has_commit(target, sha) else failure


def checkout_pin(proj: dict) -> Path | CloneFailure:
    """Clone/checkout a project at its pinned SHA; never raises.

    Returns the checkout, or a CloneFailure naming the step that failed and git's
    stderr, so a sweep can record why a project is missing instead of only that it
    is. The archy self-entry uses REPO_ROOT directly (its pin may name a tag that
    does not exist yet during a release PR).
    """
    if proj["name"] == "archy":
        return REPO_ROOT
    target = WORKDIR / proj["name"]
    sha = proj["sha"]
    failure = (
        _clone(proj, target)
        or _fetch_pin(target, sha)
        or _step("checkout", "-C", str(target), "checkout", "--quiet", sha)
    )
    if failure is not None:
        return failure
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

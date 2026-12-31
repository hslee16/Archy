"""Shared helpers for the bench sweep scripts.

Extracted so `hotspots_sweep.py` and `duplicates_sweep.py` (and any future
sweep) share one manifest loader and one clone/checkout routine instead of
copy-pasting them. Sweep scripts are run as `python bench/<name>.py`, so
`bench/` is on `sys.path[0]` and this module imports as `from _common import ...`.

archy:owns        CloneFailure, cache_refusal, checkout_pin, clone_or_update,
                  discard_unusable, git, git_env, is_usable_clone, load_manifest,
                  prepare_cache, worktree_at, write_excludes
archy:mirrored-by cache_refusal -> bench.pattern_detection, bench.run,
                  clone_or_update -> bench.duplicates_recall_experiment,
                  bench.duplicates_sweep, bench.hotspots_sweep,
                  bench.orphan_modules_precision, bench.pattern_detection,
                  discard_unusable -> bench.pattern_detection, bench.run,
                  git_env -> bench._study, bench.equivalence, bench.facade_depth,
                  is_usable_clone -> bench.pattern_detection, bench.run,
                  prepare_cache -> bench.pattern_detection, bench.run,
                  worktree_at -> bench.affected_recall, bench.code_health,
                  bench.cycle_fix, bench.equivalence, bench.facade_depth
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "bench" / "projects.yaml"
# Inside the repository (gitignored), not under /tmp: macOS removes files there that
# have not been used for a few days and leaves the directories (#2080).
DEFAULT_WORKDIR = REPO_ROOT / "bench" / "repo_cache"
# `or`, not a `get` default: an empty value would make the current directory the cache.
WORKDIR = Path(os.environ.get("ARCHY_BENCH_CACHE") or DEFAULT_WORKDIR)
# Says this harness made the directory, so it may remove what is in it.
CACHE_MARKER = ".archy-bench-cache"

# Long enough for a full clone of the largest pinned history, short enough that a
# stalled one does not hold a sweep for good.
GIT_TIMEOUT_SECONDS = 1800


def load_manifest() -> list[dict]:
    return yaml.safe_load(MANIFEST.read_text())["projects"]


def _has_commit(target: Path, sha: str) -> bool:
    probe = subprocess.run(
        ["git", "-C", str(target), "cat-file", "-e", sha], capture_output=True, check=False
    )
    return probe.returncode == 0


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


def git(*args: str) -> subprocess.CompletedProcess[str]:
    """Run git, killing its whole process group if it outlasts `GIT_TIMEOUT_SECONDS`.

    A clone does its work in child processes (`index-pack`), which killing git alone
    would leave running.
    """
    command = ["git", *args]
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            out, err = process.communicate(timeout=GIT_TIMEOUT_SECONDS)
        except BaseException as error:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            if not isinstance(error, subprocess.TimeoutExpired):
                raise
            err = f"git did not finish within {GIT_TIMEOUT_SECONDS} seconds"
            return subprocess.CompletedProcess(command, 124, "", err)
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def prepare_cache(root: Path) -> None:
    """Create the cache, marking it as ours if it is the default or starts empty."""
    root.mkdir(parents=True, exist_ok=True)
    if root == DEFAULT_WORKDIR or not any(root.iterdir()):
        (root / CACHE_MARKER).touch()
        # A scan looks upwards for its config, and the default cache is inside
        # archy, whose own `exclude:` would otherwise apply to every clone.
        if not (root / "archy.yaml").exists():
            (root / "archy.yaml").write_text("exclude: []\n")


def write_excludes(proj: dict, target: Path) -> None:
    """Give a checkout the `exclude:` its manifest entry asks for.

    Written where a scan of `src_dir` finds it first; `git clean` removes it at the
    next checkout.
    """
    if not proj.get("exclude"):
        return
    config = target / proj["src_dir"] / "archy.yaml"
    if config.exists() or config.is_symlink():
        raise OSError(f"{config} already exists, so the manifest's exclude cannot be applied")
    config.write_text(yaml.safe_dump({"exclude": list(proj["exclude"])}))


def cache_refusal(target: Path, root: Path) -> str | None:
    """Why `target` must not be reset, cleaned or removed as a cache entry, if so."""
    if target.is_symlink():
        return f"{target} is a symlink"
    if target.resolve().parent != root.resolve():
        return f"{target} is not directly inside the cache {root}"
    if REPO_ROOT.is_relative_to(target.resolve()):
        return f"{target} holds this checkout"
    return None


def discard_unusable(target: Path, root: Path) -> str | None:
    """Remove a damaged cache entry, or say why it was left alone."""
    if not (root / CACHE_MARKER).is_file():
        return f"{target} is not a usable clone, and {root} is not marked as a bench cache"
    shutil.rmtree(target)
    return None


def is_usable_clone(target: Path) -> bool:
    """Whether `target` is itself a repository whose HEAD tree can be read.

    Only git's own "fatal" (128) says it is not. Any other failure says nothing about
    the clone, and a caller must not remove one over it.


    `--git-dir` names it outright: with `-C`, a directory that lost its `.git`
    resolves to the repository enclosing the cache, which is archy's own.
    """
    probe = git("--git-dir", str(target / ".git"), "cat-file", "-e", "HEAD^{tree}")
    return probe.returncode != 128


def _is_shallow(target: Path) -> bool:
    return git("-C", str(target), "rev-parse", "--is-shallow-repository").stdout.strip() == "true"


def _step(step: str, *args: str) -> CloneFailure | None:
    """Run one git step; the CloneFailure naming it if git exits non-zero."""
    res = git(*args)
    return None if res.returncode == 0 else CloneFailure(step=step, stderr=res.stderr)


def _clone(proj: dict, target: Path) -> CloneFailure | None:
    prepare_cache(WORKDIR)
    if refusal := cache_refusal(target, WORKDIR):
        return CloneFailure(step="cache", stderr=refusal)
    if target.exists():
        if is_usable_clone(target):
            return None
        if refusal := discard_unusable(target, WORKDIR):
            return CloneFailure(step="cache", stderr=refusal)
    return _step("clone", "clone", "--quiet", _clone_url(proj), str(target))


def _fetch_pin(target: Path, sha: str) -> CloneFailure | None:
    """Fetch origin, then deepen a shallow clone, until the pin is present.

    Returns the failure that left the pin missing, if one did. A shallow clone cannot
    resolve an abbreviated pin, and a plain fetch does not deepen it, so the checkout
    failed and the project was skipped with no reason given (found piloting #870,
    against clones cached shallow). Only a shallow clone is deepened: on a complete
    one --unshallow is itself an error and would hide the fetch's real cause.
    """
    if _has_commit(target, sha):
        return None
    failure = _step("fetch", "-C", str(target), "fetch", "--quiet", "origin")
    if not _has_commit(target, sha) and _is_shallow(target):
        unshallow = ["-C", str(target), "fetch", "--quiet", "--unshallow", "origin"]
        failure = _step("unshallow", *unshallow) or failure
    return None if _has_commit(target, sha) else failure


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
    try:
        failure = (
            _clone(proj, target)
            or _fetch_pin(target, sha)
            or _step("checkout", "-C", str(target), "checkout", "--quiet", sha)
        )
    except OSError as error:
        return CloneFailure(step="cache", stderr=str(error))
    if failure is not None:
        return failure
    subprocess.run(["git", "-C", str(target), "reset", "--hard", "--quiet", sha], check=False)
    subprocess.run(["git", "-C", str(target), "clean", "-fdx", "--quiet"], check=False)
    try:
        write_excludes(proj, target)
    except OSError as error:
        return CloneFailure(step="exclude", stderr=str(error))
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

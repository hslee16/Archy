"""The disposable clone cache shared by run.py and the bench sweeps.

archy:owns        clone, has_commit, prepare_cache, usable_clone
archy:mirrored-by has_commit -> bench._common, bench.run,
                  prepare_cache -> bench._common, bench.run,
                  usable_clone -> bench._common, bench.run
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

_DEFAULT_CACHE = Path(__file__).resolve().parent / "repo_cache"
WORKDIR = Path(os.environ.get("ARCHY_BENCH_CACHE", _DEFAULT_CACHE))
# A blobless clone defers some network I/O to the pinned checkout.
GIT_TIMEOUT = 300


def prepare_cache(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    # Stop config discovery here. The parent archy.yaml excludes repo_cache
    # from archy's own score, which would give every project zero modules (#213).
    if root == _DEFAULT_CACHE and not (root / "archy.yaml").exists():
        (root / "archy.yaml").write_text("exclude: []\n")


def usable_clone(target: Path) -> bool:
    # An empty directory under bench/ is inside archy's own repository.
    # Require this clone's own .git and a HEAD that still has a commit object.
    if target.is_symlink() or not (target / ".git").is_dir():
        return False
    return has_commit(target, "HEAD")


def has_commit(target: Path, rev: str) -> bool:
    # A partial clone can otherwise start an unbounded fetch during this local probe.
    probe = subprocess.run(
        ["git", "-C", str(target), "--git-dir=.git", "rev-parse", "--verify", f"{rev}^{{commit}}"],
        capture_output=True,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
        check=False,
    )
    return probe.returncode == 0


def clone(url: str, target: Path) -> None:
    """Leave an interrupted clone out of the cache. Only check out blobs at the requested pin."""
    if target.is_symlink():
        raise OSError(f"Refusing to replace a cache symlink at {target}")
    if target.exists() and not target.is_dir():
        raise NotADirectoryError(f"Expected a cache directory at {target}")
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        fresh = Path(staging) / "fresh"
        # Keep history for abbreviated pins and co-change, but skip the default branch's files.
        subprocess.run(
            ["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout", url, str(fresh)],
            timeout=GIT_TIMEOUT,
            capture_output=True,
            text=True,
            check=True,
        )
        if target.exists():
            target.rename(Path(staging) / "stale")
        fresh.rename(target)

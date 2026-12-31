"""What the studies that measure archy itself share: running it, and saying which
archy was run (#2128).

A study's ledger rows carry `archy_identity()`, and `_supervise.run_ledgered` stops
a run when it changes. These lived in `affected_recall.py` and were imported from
there by the later studies.

archy:owns        archy, archy_identity, measurable, measurable_at_the_start, must
archy:mirrored-by archy -> bench.affected_recall, bench.check_labels, bench.cycle_fix,
                  archy_identity -> bench.affected_recall, bench.check_labels,
                  bench.cycle_fix, measurable_at_the_start -> bench.affected_recall,
                  bench.cycle_fix, must -> bench.affected_recall, bench.check_labels,
                  bench.cycle_fix
archy:gates       non-zero exit (config:done.returncode), non-zero exit (param:identity)
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Callable

from _common import REPO_ROOT, git, git_env

# The time limit for one call of archy: the 30 minutes the pre-registrations give.
CALL_SECONDS = 1800


def archy(*args: str) -> subprocess.CompletedProcess[str]:
    """`archy` as a child in its own process group, killed whole at the time limit."""
    command = [sys.executable, "-m", "archy", *args]
    env = {**git_env(), "PYTHONHASHSEED": "0"}
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    ) as process:
        try:
            out, err = process.communicate(timeout=CALL_SECONDS)
        except BaseException:
            os.killpg(process.pid, signal.SIGKILL)
            raise
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def archy_identity() -> dict:
    """Which archy is being measured: its version, the commit of this checkout,
    whether tracked files differ from that commit, and whether the commit is on
    `origin/main`. archy runs from this checkout, so these are what it is."""
    here = ("-C", str(REPO_ROOT))
    on_main = git(*here, "merge-base", "--is-ancestor", "HEAD", "origin/main")
    return {
        "version": must(archy("--version")).strip(),
        "commit": must(git(*here, "rev-parse", "HEAD")).strip(),
        "dirty": bool(must(git(*here, "status", "--porcelain", "--untracked-files=no")).strip()),
        "on_main": on_main.returncode == 0,
    }


def must(done: subprocess.CompletedProcess[str]) -> str:
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(done.args)}: {done.stderr.strip()}")
    return done.stdout


def measurable(identity: dict) -> dict:
    """Stop unless archy is a clean checkout of a commit on `origin/main`."""
    if identity["dirty"] or not identity["on_main"]:
        raise SystemExit(f"archy must be a clean checkout of a commit on origin/main: {identity}")
    return identity


def measurable_at_the_start(look: Callable[[], dict]) -> Callable[[], dict]:
    """`look` as the `identity` of `run_ledgered`: the first answer, which the run
    is held to, must be measurable. A later one is returned as it is, so a checkout
    that changed under the run is reported as that."""
    seen: list[dict] = []

    def identity() -> dict:
        now = look()
        if not seen:
            seen.append(measurable(now))
        return now

    return identity

"""`bench/mutate.py` must not let one mutant's bytecode answer for the next (#810).

Nothing here runs the real suite: `subprocess.run` is replaced, and what is
recorded is the state each test run would have seen.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

# bench/ is not a package; append it (not insert(0)) so its generic module names
# cannot shadow stdlib/installed imports, mirroring tests/test_supervise.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import mutate  # ty: ignore[unresolved-import]  (added to sys.path above)

SOURCE = "def same(a, b):\n    return a == b\n"
MUTANT = "def same(a, b):\n    return a != b\n"


def test_each_run_sees_no_cached_bytecode_and_writes_none(tmp_path, monkeypatch):
    src = tmp_path / "src"
    package = src / "pkg" / "sub"
    package.mkdir(parents=True)
    cache = package / "__pycache__"
    cache.mkdir()  # left by an earlier run, before the baseline
    module = package / "thing.py"
    module.write_text(SOURCE)
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(tmp_path / "prefix"))
    monkeypatch.setenv("ARCHY_SENTINEL", "kept")
    monkeypatch.setattr(mutate, "SRC", src)
    monkeypatch.setattr(mutate, "TESTS", tmp_path / "tests")
    monkeypatch.setattr(sys, "argv", ["mutate.py", "1"])
    seen: list[tuple[str, bool, str | None]] = []

    class FakeSuite:
        """A pytest run that passes, noting what it would have imported."""

        pid = 0

        def __init__(self, cmd, **kwargs):
            env = kwargs.get("env") or {}
            assert env.get("ARCHY_SENTINEL") == "kept"
            assert "PYTHONPYCACHEPREFIX" not in env
            seen.append((module.read_text(), cache.exists(), env.get("PYTHONDONTWRITEBYTECODE")))
            cache.mkdir(exist_ok=True)  # something compiled the module meanwhile

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def wait(self, timeout=None):
            return 0

    def clean_git(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(mutate, "_kill_group", lambda proc: None)
    monkeypatch.setattr(mutate.subprocess, "Popen", FakeSuite)
    monkeypatch.setattr(mutate.subprocess, "run", clean_git)

    assert mutate.main() == 0

    baseline, mutated = seen
    assert baseline == (SOURCE, False, "1")
    # The cache the baseline run left behind is gone before the mutant is tested.
    assert mutated == (MUTANT, False, "1")
    # And the mutant's cache is gone once the source is restored.
    assert module.read_text() == SOURCE
    assert not cache.exists()


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")

# A stand-in for `uv run pytest`: a child that starts its own child, then hangs.
PARENT = """
import pathlib, subprocess, sys, time
sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
pathlib.Path(sys.argv[1]).write_text(str(sleeper.pid))
time.sleep(60)
"""


def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    os.kill(pid, 9)  # do not leave it behind for a failing run
    return False


def _started(pid_file: Path) -> int:
    deadline = time.monotonic() + 10
    while not (pid_file.exists() and pid_file.read_text()):
        assert time.monotonic() < deadline, "the stand-in never started its child"
        time.sleep(0.05)
    return int(pid_file.read_text())


@posix_only
def test_a_timeout_kills_the_grandchild_too(tmp_path):
    pid_file = tmp_path / "pid"

    verdict = mutate.run([sys.executable, "-c", PARENT, str(pid_file)], 3)

    assert verdict == "timeout"
    assert _gone(_started(pid_file))


@posix_only
def test_an_interrupt_kills_the_grandchild_too(tmp_path, monkeypatch):
    pid_file = tmp_path / "pid"
    real_wait = subprocess.Popen.wait
    interrupted = []

    def interrupt_once(proc, timeout=None):
        if interrupted:
            return real_wait(proc, timeout)
        interrupted.append(_started(pid_file))
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "wait", interrupt_once)

    with pytest.raises(KeyboardInterrupt):
        mutate.run([sys.executable, "-c", PARENT, str(pid_file)], 30)

    assert _gone(interrupted[0])


@pytest.mark.parametrize(("code", "verdict"), [(0, "pass"), (1, "fail")])
def test_a_finished_run_reports_its_exit_status(code, verdict):
    assert mutate.run([sys.executable, "-c", f"raise SystemExit({code})"], 30) == verdict

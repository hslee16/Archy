"""`bench/mutate.py` must not let one mutant's bytecode answer for the next (#810).

Nothing here runs the real suite: `subprocess.run` is replaced, and what is
recorded is the state each test run would have seen.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import types
from contextlib import suppress
from pathlib import Path

import pytest

# bench/ is not a package; append it (not insert(0)) so its generic module names
# cannot shadow stdlib/installed imports, mirroring tests/test_supervise.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import mutate  # ty: ignore[unresolved-import]  (added to sys.path above)

SOURCE = "def same(a, b):\n    assert a == b\n"  # one mutant, so one pick is that one
MUTANT = "def same(a, b):\n    assert a != b\n"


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
        return subprocess.CompletedProcess(cmd, 0, stdout="")

    installed = []
    monkeypatch.setattr(mutate, "_affected_tests", lambda path: ["tests/test_thing.py"])
    monkeypatch.setattr(mutate, "_exit_on_termination", lambda: installed.append(True))
    monkeypatch.setattr(mutate, "_kill_group", lambda proc: None)
    monkeypatch.setattr(mutate.subprocess, "Popen", FakeSuite)
    monkeypatch.setattr(mutate.subprocess, "run", clean_git)

    assert mutate.main() == 0
    assert installed == [True]

    # The suite and the selection unmutated, then the selection and the suite mutated.
    baseline, selected, mutated, confirmed = seen
    assert baseline == selected == (SOURCE, False, "1")
    # The cache the baseline run left behind is gone before the mutant is tested.
    assert mutated == (MUTANT, False, "1")
    assert confirmed[0] == MUTANT
    # And the mutant's cache is gone once the source is restored.
    assert module.read_text() == SOURCE
    assert not cache.exists()


posix_only = pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")

# A stand-in for `uv run pytest`: a child that starts its own child, then hangs.
# The grandchild must far outlast the child and `_gone`, or it dies on its own
# and a broken kill still passes.
PARENT = """
import pathlib, subprocess, sys, time
sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
pathlib.Path(sys.argv[1]).write_text(str(sleeper.pid))
time.sleep(30)
"""

# The harness itself, as far as signals go.
DRIVER = """
import sys
sys.path.append(sys.argv[1])
import mutate
mutate._exit_on_termination()
mutate.run([sys.executable, "-c", sys.argv[2], sys.argv[3]], 60)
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

    verdict = mutate.run([sys.executable, "-c", PARENT, str(pid_file)], 5)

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


@posix_only
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_terminating_the_harness_kills_the_grandchild_too(tmp_path, name):
    number = getattr(signal, name)
    pid_file = tmp_path / "pid"
    bench = str(Path(mutate.__file__).parent)
    driver = subprocess.Popen(
        [sys.executable, "-B", "-c", DRIVER, bench, PARENT, str(pid_file)],
        # Whatever launched the tests may ignore SIGHUP, and the child inherits that.
        preexec_fn=lambda: signal.signal(number, signal.SIG_DFL),
    )
    grandchild = None
    try:
        grandchild = _started(pid_file)
        driver.send_signal(number)

        assert driver.wait(timeout=10) == 128 + number
        assert _gone(grandchild)
        grandchild = None  # confirmed dead; its number may be reused
    finally:
        driver.kill()
        # It has its own process group, so killing the driver does not reach it.
        if grandchild is not None:
            with suppress(ProcessLookupError):
                os.kill(grandchild, signal.SIGKILL)


@posix_only
def test_a_second_termination_cannot_cut_the_cleanup_short():
    before = {n: signal.getsignal(n) for n in (signal.SIGHUP, signal.SIGTERM)}
    try:
        for number in before:
            signal.signal(number, signal.SIG_DFL)
        mutate._exit_on_termination()
        leave = signal.getsignal(signal.SIGTERM)
        assert isinstance(leave, types.FunctionType)  # armed, so the check below can fail

        with pytest.raises(SystemExit):
            leave(signal.SIGTERM, None)

        assert [signal.getsignal(n) for n in before] == [signal.SIG_IGN, signal.SIG_IGN]
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


@posix_only
def test_an_ignored_hangup_stays_ignored():
    before = {n: signal.getsignal(n) for n in (signal.SIGHUP, signal.SIGTERM)}
    try:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        mutate._exit_on_termination()
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


@pytest.mark.parametrize(
    ("code", "verdict"),
    # pytest: 2 interrupted (a collection error), 3 internal, 4 usage, 5 no tests.
    [(0, "pass"), (1, "fail"), (2, "fail"), (3, "exit 3"), (4, "exit 4"), (5, "exit 5")],
)
def test_a_finished_run_reports_its_exit_status(code, verdict):
    # What pytest prints last, so the run reads as pytest's and not as `uv` failing.
    script = f"print('1 failed in 0.1s'); raise SystemExit({code})"
    assert mutate.run([sys.executable, "-c", script], 30) == verdict

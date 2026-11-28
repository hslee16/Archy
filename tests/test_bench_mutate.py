"""`bench/mutate.py` must not let one mutant's bytecode answer for the next (#810).

Nothing here runs the real suite: `subprocess.run` is replaced, and what is
recorded is the state each test run would have seen.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

# bench/ is not a package; append it (not insert(0)) so its generic module names
# cannot shadow stdlib/installed imports, mirroring tests/test_supervise.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import mutate  # ty: ignore[unresolved-import]  (added to sys.path above)

SOURCE = "def same(a, b):\n    return a == b\n"
MUTANT = "def same(a, b):\n    return a != b\n"


def test_each_run_sees_no_cached_bytecode_and_writes_none(tmp_path, monkeypatch):
    src = tmp_path / "src"
    cache = src / "__pycache__"
    src.mkdir()
    module = src / "thing.py"
    module.write_text(SOURCE)
    monkeypatch.setattr(mutate, "SRC", src)
    monkeypatch.setattr(mutate, "TESTS", tmp_path / "tests")
    monkeypatch.setattr(sys, "argv", ["mutate.py", "1"])
    seen: list[tuple[str, bool, str | None]] = []

    def fake_run(cmd, **kwargs):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0)
        env = kwargs.get("env") or {}
        seen.append((module.read_text(), cache.exists(), env.get("PYTHONDONTWRITEBYTECODE")))
        cache.mkdir(exist_ok=True)  # something compiled the module meanwhile
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(mutate.subprocess, "run", fake_run)

    assert mutate.main() == 0

    baseline, mutated = seen
    assert baseline == (SOURCE, False, "1")
    # The cache the baseline run left behind is gone before the mutant is tested.
    assert mutated == (MUTANT, False, "1")
    # And the mutant's cache is gone once the source is restored.
    assert module.read_text() == SOURCE
    assert not cache.exists()

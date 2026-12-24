"""`bench/index_replay.py` (#1261) on a generated history, so CI runs the gate for #814.

The bench run on real repositories is the recorded result; this keeps the
scripted transitions and the history selection working, and the warm path equal
to a cold build over them, on every pull request.
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests.git_helpers import git, init_git_repo

# bench/ is not a package; append it (not insert(0)) so its generic module names
# cannot shadow stdlib/installed imports, mirroring tests/test_supervise.py.
sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import index_replay  # ty: ignore[unresolved-import]  (added to sys.path above)
from _supervise import Ledger  # ty: ignore[unresolved-import]


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _commit(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def _history(root: Path) -> None:
    root.mkdir()
    init_git_repo(root)
    _write(root, "pkg/__init__.py", "")
    _write(root, "pkg/a.py", "from pkg import b\n\ndef f():\n    return b.g()\n")
    _write(root, "pkg/b.py", "from pkg import a\n\ndef g():\n    return 1\n")
    _write(root, "pkg/c.py", "import os\n")
    _commit(root, "start")
    (root / "pkg/c.py").rename(root / "pkg/d.py")
    _commit(root, "rename")
    (root / "pkg/d.py").unlink()
    _commit(root, "delete")
    (root / "pkg/b.py").unlink()
    _write(root, "pkg/b/__init__.py", "def g():\n    return 2\n")
    _commit(root, "module to package")
    (root / "pkg/b/__init__.py").unlink()
    _write(root, "pkg/b.py", "def g():\n    return 3\n")
    _commit(root, "package to module")


def test_every_transition_of_a_generated_history_matches_a_cold_build(tmp_path: Path):
    root = tmp_path / "repo"
    _history(root)
    root = root.resolve()
    units = index_replay.plan_units(root, "main", recent=2)
    labels = [u.label.split(":")[0] for u in units]
    # Every kind of commit above was selected: without this the history half of
    # the run could shrink to nothing and still match.
    assert labels[:5] == [
        "parent",
        "rename",
        "delete",
        "module-to-package",
        "package-to-module",
    ]
    assert labels.count("scripted") == len(index_replay.scripted_units(root))

    run = index_replay.Run(ledger=Ledger(tmp_path / "ledger.jsonl"), code="test")
    rows, finished = index_replay.replay("generated", root, units, run)

    assert finished and len(rows) == len(units)
    assert [(r["label"], r["detail"]) for r in rows if not r["match"]] == []
    # A run that never served a kept graph would pass without testing the cache.
    assert [r["label"] for r in rows if not r["reused"] and not r["refused"]] == []

"""`bench/mutate.py` runs the tests `archy affected` names, or says it measured nothing (#894).

A real git repository with its own package and tests; `archy affected` and pytest
are the real ones, pointed at it.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.git_helpers import git, init_git_repo

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import mutate  # ty: ignore[unresolved-import]  (added to sys.path above)

PYTEST = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"]

FILES = {
    "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src", "."]\n'
    'testpaths = ["tests"]\n',
    "src/pkg/__init__.py": "",
    "src/pkg/strong.py": "def is_one(x):\n    return x == 1\n",
    "src/pkg/weak.py": "def is_big(x):\n    return x > 10\n",
    "src/pkg/orphan.py": "def is_two(x):\n    return x == 2\n",
    "tests/__init__.py": "",
    # `affected` names this helper too; pytest would collect nothing from it.
    "tests/helpers.py": "from pkg.strong import is_one\n",
    # Not `test_strong.py`: only the import graph connects it to the module.
    "tests/test_behaviour.py": "from tests.helpers import is_one\n\n\ndef test_is_one():\n"
    "    assert is_one(1) is True\n    assert is_one(2) is False\n",
    # Never tries a value near 10, so the boundary and the constant can move.
    "tests/test_weak.py": "from pkg.weak import is_big\n\n\ndef test_is_big():\n"
    "    assert is_big(100) is True\n",
}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    init_git_repo(root)
    for name, text in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    monkeypatch.chdir(root)
    monkeypatch.setattr(mutate, "SRC", Path("src/pkg"))
    monkeypatch.setattr(mutate, "FULL_SUITE", PYTEST)
    monkeypatch.setattr(
        mutate, "AFFECTED", [sys.executable, "-m", "archy", "affected", ".", "--quiet"]
    )
    monkeypatch.setattr(mutate, "_exit_on_termination", lambda: None)
    return root


def _main(monkeypatch, *files: str) -> int:
    paths = [f"src/pkg/{name}.py" for name in files]
    monkeypatch.setattr(sys, "argv", ["mutate.py", "--files", *paths])
    return mutate.main()


def _record_runs(monkeypatch) -> list[tuple[str, ...]]:
    """The test files each pytest run was given; `()` is the whole suite."""
    runs: list[tuple[str, ...]] = []
    real = mutate.run_capturing

    def recording(cmd: list[str], timeout: int) -> tuple[str, str]:
        runs.append(tuple(Path(arg).name for arg in cmd[len(PYTEST) :]))
        return real(cmd, timeout)

    monkeypatch.setattr(mutate, "run_capturing", recording)
    return runs


def _unchanged(repo: Path) -> bool:
    return subprocess.run(["git", "diff", "--quiet"], cwd=repo).returncode == 0


def test_a_strong_test_kills_and_a_weak_one_lets_two_through(repo: Path, monkeypatch, capsys):
    runs = _record_runs(monkeypatch)

    code = _main(monkeypatch, "strong", "weak")

    out = capsys.readouterr().out
    assert code == 0
    # strong: `!=`, `2`, `None` all caught. weak: `None` caught; `>=` and `11` are not,
    # because 100 >= 10 and 100 > 11 are both still True.
    assert "# 2 survived, 4 caught, 0 inconclusive, 0 not measured, 0 not applied" in out
    assert out.count("SURVIVED  src/pkg/weak.py:2") == 2
    assert "+ return x >= 10" in out and "+ return x > 11" in out
    # A caught mutant names the test that failed, not only that one did.
    killed = [ln for ln in out.splitlines() if ln.startswith("KILLED")]
    assert len(killed) == 4
    # The bare node id: pytest's " - message" tail is cut off.
    assert all(re.search(r" by tests/test_\w+\.py::test_\w+$", ln) for ln in killed)
    assert sum("strong.py:2" in ln and "test_behaviour.py::" in ln for ln in killed) == 3
    assert sum("weak.py:2" in ln and "test_weak.py::" in ln for ln in killed) == 1
    # The selection is what `affected` named, without the helper.
    assert set(runs) == {(), ("test_behaviour.py",), ("test_weak.py",)}
    # The whole suite: once as the baseline, once per mutant its selection let through.
    assert runs.count(()) == 3
    assert _unchanged(repo)


def test_a_file_no_test_reaches_is_not_measured(repo: Path, monkeypatch, capsys):
    runs = _record_runs(monkeypatch)

    code = _main(monkeypatch, "orphan")

    out = capsys.readouterr().out
    assert code == 1
    assert "# 0 survived, 0 caught, 0 inconclusive, 3 not measured, 0 not applied" in out
    assert "NOT MEASURED src/pkg/orphan.py:2" in out
    assert "archy affected named no test file" in out
    assert runs == [()]  # only the baseline: no mutant was run
    assert _unchanged(repo)


def test_only_a_helper_named_is_not_measured(repo: Path):
    (repo / "tests" / "test_behaviour.py").unlink()  # `helpers.py` still imports `strong`

    assert mutate._selection(Path("src/pkg/strong.py")) == "archy affected named no test file."


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        (
            "import sys; print('tests/test_weak.py'); sys.exit('no graph')",
            "archy affected exited 1: no graph",
        ),
        ("import sys; print('unresolved', file=sys.stderr)", "named no test file. unresolved"),
    ],
)
def test_a_failed_or_empty_selection_says_why(repo: Path, monkeypatch, script: str, reason: str):
    monkeypatch.setattr(mutate, "AFFECTED", [sys.executable, "-c", script])

    selection = mutate._selection(Path("src/pkg/weak.py"))

    assert isinstance(selection, str)
    assert reason in selection


def test_a_selection_that_hangs_says_why(repo: Path, monkeypatch):
    def hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    monkeypatch.setattr(mutate.subprocess, "run", hang)

    assert mutate._selection(Path("src/pkg/weak.py")) == "archy affected timed out"


def test_a_selection_red_before_any_mutation_is_not_measured(repo: Path):
    (repo / "tests" / "test_weak.py").write_text(
        "from pkg.weak import is_big\n\n\ndef test_is_big():\n    assert is_big(1)\n"
    )

    assert mutate._selection(Path("src/pkg/weak.py")) == (
        "the affected tests do not pass unmutated (fail)"
    )


def _stage(verdict: str) -> tuple[str, str]:
    """Like pytest: only a failing run has a FAILED line to name."""
    return verdict, "t::x" if verdict == "fail" else ""


@pytest.mark.parametrize(
    ("verdicts", "outcome"),
    [
        (["fail"], "KILLED"),
        (["pass", "fail"], "KILLED"),
        (["pass", "pass"], "SURVIVED"),
        (["timeout"], "TIMEOUT"),
        (["exit 5"], "NOT MEASURED"),
        (["pass", "exit 4"], "NOT MEASURED"),
    ],
)
def test_the_outcome_of_a_run(repo: Path, monkeypatch, verdicts: list[str], outcome: str):
    left = list(verdicts)
    monkeypatch.setattr(mutate, "run_capturing", lambda cmd, timeout: _stage(left.pop(0)))
    mutant = mutate.candidates({Path("src/pkg/weak.py"): {1}})[0]

    got, detail = mutate._try(mutant, ["tests/test_weak.py"])
    assert got == outcome
    assert (detail == "t::x") == (outcome == "KILLED")  # only a catch names a test
    assert left == []
    assert _unchanged(repo)


def test_a_mutant_that_does_not_apply_fails_the_run_untested(repo: Path, monkeypatch, capsys):
    stale = mutate.candidates({Path("src/pkg/weak.py"): {1}})
    (repo / "src" / "pkg" / "weak.py").write_text("def is_big(x):\n    return  x > 10\n")
    git(repo, "commit", "-q", "-am", "moved")
    monkeypatch.setattr(mutate, "candidates", lambda reach: stale)
    runs = _record_runs(monkeypatch)

    code = _main(monkeypatch, "weak")

    out = capsys.readouterr().out
    assert code == 1
    assert "# 0 survived, 0 caught, 0 inconclusive, 0 not measured, 3 not applied" in out
    assert "NOT APPLIED src/pkg/weak.py:2" in out
    assert runs == [(), ("test_weak.py",)]  # the two baselines, never a mutant
    assert _unchanged(repo)


def test_a_multi_line_change_is_shown_whole(repo: Path):
    path = Path("src/pkg/weak.py")
    path.write_text("def f(a):\n    return (a +\n            a)\n\n\nX = 'after'\n")
    (mutant,) = mutate.candidates({path: {2}})  # a change inside the span reaches it

    changed = mutate.apply(path.read_text(), mutant)

    assert [
        line.strip() for line in mutate._diff(path.read_text(), changed, mutant).split("\n")
    ] == [
        "- return (a +",
        "- a)",
        "+ return (None)",
    ]


def _write_weak(repo: Path) -> None:
    (repo / "src" / "pkg" / "weak.py").write_text("def is_big(x):\n    return x > 11\n")


def test_a_change_staged_under_src_is_refused_like_a_dirty_one(repo: Path, monkeypatch, capsys):
    """`git diff --quiet` compares the index with the tree, so a staged mutation passes it."""
    _write_weak(repo)
    git(repo, "add", "src/pkg/weak.py")
    runs = _record_runs(monkeypatch)

    code = _main(monkeypatch, "strong")

    assert code == 2
    assert "uncommitted changes" in capsys.readouterr().out
    assert runs == []  # not even the baseline


def test_a_new_file_under_src_is_refused_like_a_dirty_one(repo: Path, monkeypatch, capsys):
    (repo / "src" / "pkg" / "fresh.py").write_text("X = 1\n")
    runs = _record_runs(monkeypatch)

    code = _main(monkeypatch, "strong")

    assert code == 2
    assert "uncommitted changes" in capsys.readouterr().out
    assert runs == []


def test_a_clean_tree_with_changes_outside_src_still_runs(repo: Path, monkeypatch, capsys):
    (repo / "notes.txt").write_text("not source\n")
    git(repo, "add", "notes.txt")

    assert _main(monkeypatch, "strong") == 0


def test_a_run_with_an_inconclusive_mutant_does_not_exit_zero(repo: Path, monkeypatch, capsys):
    """A timeout measured nothing about that mutant; exiting 0 would read as all clear."""
    real = mutate.run_capturing
    source = repo / "src" / "pkg" / "strong.py"
    original = source.read_text()

    def hang_on_mutants(cmd: list[str], timeout: int) -> tuple[str, str]:
        return real(cmd, timeout) if source.read_text() == original else ("timeout", "")

    monkeypatch.setattr(mutate, "run_capturing", hang_on_mutants)

    code = _main(monkeypatch, "strong")

    out = capsys.readouterr().out
    assert "# 0 survived, 0 caught, 3 inconclusive, 0 not measured, 0 not applied" in out
    assert code == 1


def test_a_mutant_restore_that_fails_is_reported_not_left_silent(repo: Path, monkeypatch, capsys):
    """If the source cannot be put back, the run says `src` is dirty and exits 1."""
    real_write = mutate._write_source

    def never_restore(path: Path, text: str) -> None:
        if path.read_text() == text:
            return
        real_write(path, text)
        if text == original:
            (repo / "src" / "pkg" / "strong.py").write_text("def is_one(x):\n    return x != 1\n")

    original = (repo / "src" / "pkg" / "strong.py").read_text()
    monkeypatch.setattr(mutate, "_write_source", never_restore)

    code = _main(monkeypatch, "strong")

    out = capsys.readouterr().out
    assert "is dirty after the run; a restore did not complete" in out
    assert code == 1

"""`bench/mutate.py --since REF` and `--files` reach only the lines asked for (#894).

A real git repository is built here and every expectation is read off it by hand;
nothing runs the project's suite.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pytest

from tests.git_helpers import git, init_git_repo

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import mutate  # ty: ignore[unresolved-import]  (added to sys.path above)

BASE = "def a(x):\n    return x == 1\n\n\ndef b(x):\n    return x == 2\n"
EDITED = "def a(x):\n    return x == 1\n\n\ndef b(x):\n    return x == 3\n"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    """`src/archy/m.py` with two comparisons, committed; then only `b`'s edited."""
    root = tmp_path / "repo"
    (root / "src" / "archy").mkdir(parents=True)
    init_git_repo(root)
    (root / "src" / "archy" / "m.py").write_text(BASE)
    (root / "src" / "archy" / "untouched.py").write_text("def c(x):\n    return x == 9\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    (root / "src" / "archy" / "m.py").write_text(EDITED)
    monkeypatch.chdir(root)
    monkeypatch.setattr(mutate, "SRC", Path("src/archy"))
    return root


M = Path("src/archy/m.py")


def test_changed_lines_names_only_the_rewritten_line(repo: Path):
    # Line 6 (1-based) is `return x == 3`, so index 5; nothing else changed.
    assert mutate.changed_lines("HEAD") == {M: {5}}


def test_candidates_are_restricted_to_the_changed_lines(repo: Path):
    everything = mutate.candidates()
    assert {(m.path.name, m.line) for m in everything} == {
        ("m.py", 1),
        ("m.py", 5),
        ("untouched.py", 1),
    }

    reached = mutate.candidates(mutate.changed_lines("HEAD"))

    assert {(m.path, m.line) for m in reached} == {(M, 5)}


def test_a_new_file_is_reached_whole(repo: Path):
    (repo / "src" / "archy" / "new.py").write_text("def d(x):\n    return x != 4\n")
    git(repo, "add", "-A")  # `git diff REF` sees a tracked file, so it is added, not committed

    changed = mutate.changed_lines("HEAD")

    assert changed[Path("src/archy/new.py")] == {0, 1}


def test_a_deleted_line_leaves_nothing_to_mutate(repo: Path):
    git(repo, "checkout", "--", "src/archy/m.py")
    (repo / "src" / "archy" / "m.py").write_text("def a(x):\n    return x == 1\n")

    assert mutate.changed_lines("HEAD") == {}


def test_a_deleted_file_names_nothing(repo: Path):
    (repo / "src" / "archy" / "untouched.py").unlink()

    assert mutate.changed_lines("HEAD") == {M: {5}}  # only the edit, nothing for the deleted file


def test_a_ref_git_cannot_compare_with_is_refused_not_empty(repo: Path):
    with pytest.raises(ValueError, match="no-such-ref"):
        mutate.changed_lines("no-such-ref")


def test_files_reach_every_line_of_the_named_file_only(repo: Path):
    args = mutate._arguments(["--files", "src/archy/untouched.py"])

    assert mutate._reach(args) == {Path("src/archy/untouched.py"): {0, 1}}


def test_files_with_since_is_the_intersection(repo: Path):
    both = mutate._arguments(["--since", "HEAD", "--files", "src/archy/m.py"])
    other = mutate._arguments(["--since", "HEAD", "--files", "src/archy/untouched.py"])

    assert mutate._reach(both) == {M: {5}}
    assert mutate._reach(other) == {}  # named, but this branch did not change it


def test_a_file_outside_src_or_missing_is_refused(repo: Path):
    (repo / "elsewhere.py").write_text("x = 1\n")
    for name in ("elsewhere.py", "src/archy/missing.py"):
        with pytest.raises(ValueError, match="is not a file under"):
            mutate._reach(mutate._arguments(["--files", name]))


def test_with_no_flags_the_reach_is_the_whole_tree_and_sampling_is_unchanged(repo: Path):
    args = mutate._arguments(["5", "7"])

    assert mutate._reach(args) is None
    assert (args.n, args.seed) == (5, 7)


def test_since_runs_every_reached_candidate_unsampled(repo: Path, monkeypatch, capsys):
    # The harness refuses a dirty `src`, so the edit is committed and compared with its parent.
    git(repo, "commit", "-q", "-am", "edit b")
    monkeypatch.setattr(sys, "argv", ["mutate.py", "--since", "HEAD~1"])
    monkeypatch.setattr(mutate, "_exit_on_termination", lambda: None)
    monkeypatch.setattr(mutate, "_refusal", lambda: None)
    tested: list[str] = []

    def verdict(tests: list[str]) -> tuple[str, str]:
        tested.append((repo / "src" / "archy" / "m.py").read_text())
        return "pass", ""  # nothing notices the mutation

    monkeypatch.setattr(mutate, "_selection", lambda path: ["tests/test_m.py"])
    monkeypatch.setattr(mutate, "_verdict", verdict)

    code = mutate.main()

    out = capsys.readouterr().out
    assert code == 0
    # Exactly the changed line, `return x == 3`: the comparison, the constant and the return.
    assert sorted(tested) == sorted(
        EDITED.replace("return x == 3", mutant)
        for mutant in ("return x != 3", "return x == 4", "return None")
    )
    assert "SURVIVED  src/archy/m.py:6" in out
    assert "- return x == 3" in out and "+ return x != 3" in out  # the applied change is shown
    assert (repo / "src" / "archy" / "m.py").read_text() == EDITED  # restored
    assert subprocess.run(["git", "diff", "--quiet", "--", "src"], cwd=repo).returncode == 0


def _args(**given: object) -> argparse.Namespace:
    return argparse.Namespace(**{"since": None, "files": None, "functions": None, **given})


def test_functions_reach_only_the_body_of_the_named_function(repo: Path):
    # `a` is lines 0-1 and `b` lines 4-5 (0-based); `c` in untouched.py is line 0-1.
    reach = mutate._reach(_args(functions=["a"]))
    assert reach == {M: {0, 1}}
    assert {(m.path, m.line) for m in mutate.candidates(reach)} == {(M, 1)}


def test_functions_intersect_with_since(repo: Path):
    # Only `b` was edited, so naming `a` as well must still reach `b`'s line alone.
    reach = mutate._reach(_args(since="HEAD", functions=["a", "b"]))
    assert reach == {M: {5}}
    # And a function that exists but was not edited reaches nothing from --since.
    assert mutate._reach(_args(since="HEAD", functions=["a"])) == {}


def test_a_function_name_that_matches_nothing_is_refused_not_empty(repo: Path):
    with pytest.raises(ValueError, match="no function named nope"):
        mutate._reach(_args(functions=["a", "nope"]))


def test_a_method_is_found_by_its_own_name(repo: Path):
    (repo / "src" / "archy" / "k.py").write_text(
        "class K:\n    def meth(self, x):\n        return x == 1\n"
    )
    assert mutate._reach(_args(functions=["meth"])) == {Path("src/archy/k.py"): {1, 2}}

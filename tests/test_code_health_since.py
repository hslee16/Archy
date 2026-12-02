"""`bench/code_health.py --since REF` (#911): both scores, the delta, and what moved.

A real git repository is built here and a stub `cs` stands in for the vendor tool: it
reads `# score: X` from the first line of each file it is asked about (no marker, no
score). Every number is worked by hand.

    at REF         big.py   score 4.0, 6 code lines   gone.py   score 8.0, 2 lines
    working tree   big.py   score 6.0, 6 code lines   new.py    score 10.0, 2 lines

Weighted before = (4*6 + 8*2) / 8 = 40 / 8 = 5.0. Weighted after = (6*6 + 10*2) / 8 =
56 / 8 = 7.0. Delta +2.0. Unweighted before (4 + 8) / 2 = 6.0, after (6 + 10) / 2 = 8.0.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tests.git_helpers import git, init_git_repo

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import code_health as ch  # ty: ignore[unresolved-import]  (added to sys.path above)

posix_only = pytest.mark.skipif(os.name == "nt", reason="the stub cs is a script")

STUB = """#!{python}
import json, sys
listing = sys.argv[sys.argv.index("--file-list") + 1]
out = []
for path in open(listing).read().split("\\n"):
    first = open(path).readline()
    out.append({{"path": path, "score": float(first.split(":")[1]) if "score:" in first else None}})
print(json.dumps(out))
"""
BODY = "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n"  # five code lines after the marker line


def _file(root: Path, name: str, score: float | None) -> None:
    marker = "# archy: unscored\n" if score is None else f"# score: {score}\n"
    # The marker is a comment, so only BODY counts; `gone`/`new` get one code line less.
    (root / "src" / "archy" / name).write_text(marker + BODY)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "repo"
    (root / "src" / "archy").mkdir(parents=True)
    init_git_repo(root)
    stub = tmp_path / "bin" / "cs"
    stub.parent.mkdir()
    stub.write_text(STUB.format(python=sys.executable))
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    _file(root, "big.py", 4.0)
    _file(root, "gone.py", 8.0)
    _file(root, "unscored.py", None)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    _file(root, "big.py", 6.0)
    (root / "src" / "archy" / "gone.py").unlink()
    _file(root, "new.py", 10.0)
    git(root, "add", "-A")  # `ls-files` lists tracked files, so the new one is staged
    return root


def _rows(rows: list[ch.Row]) -> dict[str, tuple[float, int]]:
    return {path: (score, loc) for path, score, loc in rows}


@posix_only
def test_the_ref_is_measured_in_a_worktree_and_unscored_files_are_dropped(repo: Path):
    before = ch.measure_at(repo, "HEAD")

    # Five body lines per file; the marker comment is not code. `unscored` has no score.
    assert _rows(before) == {"src/archy/big.py": (4.0, 5), "src/archy/gone.py": (8.0, 5)}


@posix_only
def test_delta_is_worked_by_hand_and_names_added_and_removed_files(repo: Path):
    before, after = ch.measure_at(repo, "HEAD"), ch.measure(repo)

    delta = ch._delta(before, after)

    # (4*5 + 8*5) / 10 = 6.0 before; (6*5 + 10*5) / 10 = 8.0 after (new.py replaces gone.py).
    assert delta["weighted_before"] == 6.0
    assert delta["weighted_after"] == 8.0
    assert delta["weighted_delta"] == 2.0
    assert (delta["unweighted_before"], delta["unweighted_after"]) == (6.0, 8.0)
    by_path = {r["path"]: r["status"] for r in delta["files"]}
    assert by_path == {
        "src/archy/big.py": "changed",
        "src/archy/gone.py": "removed",
        "src/archy/new.py": "added",
    }
    # Gap change = lines x distance from 10: big 5*6 -> 5*4 = -10; gone 5*2 -> 0 = -10; new 0 -> 0.
    gaps = {r["path"]: r["gap_change"] for r in delta["files"]}
    assert gaps == {"src/archy/big.py": -10.0, "src/archy/gone.py": -10.0, "src/archy/new.py": 0.0}


@posix_only
def test_cli_prints_both_scores_and_the_delta(repo: Path, capsys):
    assert ch.main(["--since", "HEAD"], root=repo) == 0

    out = capsys.readouterr().out
    assert "LoC-weighted 6.00 -> 8.00   delta +2.00" in out
    assert "removed" in out and "added" in out and "changed" in out


@posix_only
def test_json_carries_the_ref_and_the_delta(repo: Path, capsys):
    assert ch.main(["--since", "HEAD", "--json"], root=repo) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["ref"] == "HEAD"
    assert payload["weighted_delta"] == 2.0


@posix_only
def test_a_ref_that_is_not_a_commit_is_refused_and_leaves_no_worktree(repo: Path, capsys):
    assert ch.main(["--since", "no-such-ref"], root=repo) == 2

    assert "'no-such-ref' is not a commit" in capsys.readouterr().err
    assert (
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True
        ).stdout.count("\n")
        == 1
    )


@posix_only
def test_the_worktree_is_removed_after_success_and_after_a_failure(repo: Path):
    def worktrees() -> int:
        out = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list"], capture_output=True, text=True
        ).stdout
        return out.count("\n")

    ch.measure_at(repo, "HEAD")
    assert worktrees() == 1

    with pytest.raises(RuntimeError), ch._worktree_at(repo, "HEAD"):
        assert worktrees() == 2  # it exists while measuring
        raise RuntimeError("boom")
    assert worktrees() == 1


def test_a_missing_cs_is_refused_naming_it(repo: Path, monkeypatch, capsys):
    monkeypatch.setattr(ch.shutil, "which", lambda name: None)

    assert ch.main(["--since", "HEAD"], root=repo) == 2

    assert "(`cs`) is not on PATH" in capsys.readouterr().err


def test_a_mean_over_nothing_is_none_not_zero_or_ten():
    delta = ch._delta([], [])

    assert delta["weighted_delta"] is None
    assert delta["unweighted_before"] is None

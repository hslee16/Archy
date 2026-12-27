from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import networkx as nx
import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.gitlog import (
    InvalidSinceError,
    NoCommitsError,
    _is_unparsed_now,
    git_churn,
    resolve_since_log_args,
)
from archy.hotspots import compute_hotspots

posix_only = pytest.mark.skipif(os.name == "nt", reason="these filenames are not legal on Windows")


def _node(g: nx.DiGraph, name: str, *, path: str, cc_sum: int) -> None:
    g.add_node(name, external=False, path=path, cc_sum=cc_sum)


def test_compute_hotspots_ranks_by_product():
    g = nx.DiGraph()
    _node(g, "pkg.hot", path="/repo/pkg/hot.py", cc_sum=10)
    _node(g, "pkg.warm", path="/repo/pkg/warm.py", cc_sum=4)
    _node(g, "pkg.cold", path="/repo/pkg/cold.py", cc_sum=20)
    churn = {
        "/repo/pkg/hot.py": 50,
        "/repo/pkg/warm.py": 30,
        "/repo/pkg/cold.py": 1,
    }
    rows = compute_hotspots(g, churn=churn)
    assert [r.module for r in rows] == ["pkg.hot", "pkg.warm", "pkg.cold"]
    assert rows[0].score == 500
    assert rows[1].score == 120
    assert rows[2].score == 20


def test_compute_hotspots_drops_zero_cc_and_zero_churn():
    # A file is only a hotspot when both signals are non-zero. cc=0 (e.g. a
    # bare __init__.py) and churn=0 (never modified since the import window)
    # should both be filtered, not surfaced as score=0.
    g = nx.DiGraph()
    _node(g, "pkg.init", path="/repo/pkg/__init__.py", cc_sum=0)
    _node(g, "pkg.stable", path="/repo/pkg/stable.py", cc_sum=5)
    _node(g, "pkg.simple_but_busy", path="/repo/pkg/busy.py", cc_sum=0)
    churn = {
        "/repo/pkg/__init__.py": 3,
        "/repo/pkg/stable.py": 0,
        "/repo/pkg/busy.py": 99,
    }
    assert compute_hotspots(g, churn=churn) == []


def test_compute_hotspots_excludes_external_nodes():
    g = nx.DiGraph()
    g.add_node("ext", external=True, path="/whatever/ext.py", cc_sum=99)
    rows = compute_hotspots(g, churn={"/whatever/ext.py": 99})
    assert rows == []


def test_compute_hotspots_ties_break_on_churn_then_module():
    # Equal score -> higher churn first; if churn also ties, alphabetical.
    g = nx.DiGraph()
    _node(g, "pkg.b", path="/repo/b.py", cc_sum=5)
    _node(g, "pkg.a", path="/repo/a.py", cc_sum=5)
    _node(g, "pkg.c", path="/repo/c.py", cc_sum=10)
    churn = {"/repo/a.py": 4, "/repo/b.py": 4, "/repo/c.py": 2}
    rows = compute_hotspots(g, churn=churn)
    # All three scores tie, so the tie-break (more churn first, then name) is under test.
    assert [r.module for r in rows] == ["pkg.a", "pkg.b", "pkg.c"]


def test_git_churn_returns_none_outside_repo(tmp_path: Path):
    assert git_churn(tmp_path) is None


def test_git_churn_distinguishes_fresh_repo_from_no_repo(tmp_path: Path):
    # A fresh `git init` (zero commits) is a repository, not a missing one.
    # git exits 128 with "does not have any commits yet", which used to
    # collapse into the same None "not a repository" returns (#648).
    repo = tmp_path
    _init_repo(repo)
    # Assert the fixture really is a repo with zero commits before asserting
    # on the exception.
    inside = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
    )
    assert inside.returncode == 0
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True)
    assert head.returncode != 0
    with pytest.raises(NoCommitsError):
        git_churn(repo)


def _log_lines(repo: Path, rev_range: str) -> list[str]:
    """The non-empty `git log --oneline` lines of a revision range."""
    out = subprocess.run(
        ["git", "-C", str(repo), "log", "--oneline", rev_range],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in out.stdout.splitlines() if line]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _init_repo(repo: Path) -> None:
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    # Detached auto-maintenance can hold `.git/objects/maintenance.lock` mid-copy (#1449).
    _git(repo, "config", "maintenance.auto", "false")
    _git(repo, "config", "gc.auto", "0")


@pytest.mark.parametrize("show_root", ["true", "false"])
def test_git_churn_counts_commits_per_file(tmp_path: Path, show_root: str):
    repo = tmp_path
    _init_repo(repo)
    _git(repo, "config", "log.showRoot", show_root)
    (repo / "a.py").write_text("x = 1\n")
    (repo / "b.py").write_text("y = 1\n")
    _git(repo, "add", "a.py", "b.py")
    _git(repo, "commit", "-q", "-m", "init")

    (repo / "a.py").write_text("x = 2\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-q", "-m", "tweak a")

    (repo / "a.py").write_text("x = 3\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-q", "-m", "tweak a again")

    churn = git_churn(repo)
    assert churn is not None
    a_key = str((repo / "a.py").resolve())
    b_key = str((repo / "b.py").resolve())
    assert churn[a_key] == 3
    assert churn[b_key] == 1


def test_git_churn_is_independent_of_log_show_root(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    (repo / "a.py").write_text("x = 1\n")
    (repo / "b.py").write_text("y = 1\n")
    _git(repo, "add", "a.py", "b.py")
    _git(repo, "commit", "-q", "-m", "init")
    (repo / "a.py").write_text("x = 2\n")
    _git(repo, "commit", "-q", "-am", "tweak a")

    before = git_churn(repo)
    _git(repo, "config", "log.showRoot", "false")
    after = git_churn(repo)

    assert (
        before
        == after
        == {
            str((repo / "a.py").resolve()): 2,
            str((repo / "b.py").resolve()): 1,
        }
    )


@posix_only
def test_git_churn_counts_paths_git_would_c_quote(tmp_path: Path):
    """#1628: quotes, backslashes, tabs and newlines must survive `-z` parsing."""
    repo = tmp_path
    _init_repo(repo)
    names = [
        "pkg/back\\slash.py",
        'pkg/q"dir.py',
        "pkg/tab\tname.py",
        "pkg/new\nline.py",
    ]
    for name in names:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 0\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")

    for revision in range(1, 3):
        for name in names:
            (repo / name).write_text(f"x = {revision}\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"revision {revision}")

    churn = git_churn(repo)
    assert churn is not None
    assert {name: churn[str((repo / name).resolve())] for name in names} == {
        name: 3 for name in names
    }


def test_git_churn_folds_renamed_file_history_onto_current_path(tmp_path: Path):
    """Regression for #166: a renamed file must keep its full churn on the
    current path. Without rename folding, `git log` splits the history across
    the old and new paths, undercounting the live file and stranding the
    pre-rename commits on a phantom old-path entry that matches no graph node,
    which systematically under-ranks reorganized files."""
    repo = tmp_path
    _init_repo(repo)
    (repo / "a.py").write_text("v = 1\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-q", "-m", "c1")
    for v in (2, 3):
        (repo / "a.py").write_text(f"v = {v}\n")
        _git(repo, "commit", "-q", "-am", f"c{v}")

    _git(repo, "mv", "a.py", "b.py")
    _git(repo, "commit", "-q", "-m", "rename a -> b")

    for v in (4, 5):
        (repo / "b.py").write_text(f"v = {v}\n")
        _git(repo, "commit", "-q", "-am", f"c{v}")

    churn = git_churn(repo)
    assert churn is not None
    b_key = str((repo / "b.py").resolve())
    a_key = str((repo / "a.py").resolve())
    # 3 commits on a.py + the rename commit + 2 commits on b.py = 6, all on b.py.
    assert churn[b_key] == 6
    # The old path must not survive as a phantom entry.
    assert a_key not in churn


def test_git_churn_follows_a_rename_back_and_a_later_move(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    (repo / "core.py").write_text("v = 1\n")
    _git(repo, "add", "core.py")
    _git(repo, "commit", "-qm", "create core")
    for old, new in (("core.py", "engine.py"), ("engine.py", "core.py")):
        _git(repo, "mv", old, new)
        _git(repo, "commit", "-qm", f"rename {old} to {new}")

    assert git_churn(repo) == {str((repo / "core.py").resolve()): 3}

    # An older rename out of core.py must not hide its most recent destination.
    _git(repo, "mv", "core.py", "final.py")
    _git(repo, "commit", "-qm", "move core again")
    assert git_churn(repo) == {str((repo / "final.py").resolve()): 4}


def test_git_churn_filters_non_python(tmp_path: Path):
    repo = tmp_path
    _init_repo(repo)
    (repo / "a.py").write_text("x = 1\n")
    (repo / "README.md").write_text("hi\n")
    _git(repo, "add", "a.py", "README.md")
    _git(repo, "commit", "-q", "-m", "init")
    churn = git_churn(repo)
    assert churn is not None
    assert all(k.endswith(".py") for k in churn)


def _make_hotspot_project(repo: Path) -> None:
    _init_repo(repo)
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    # `hot.py` needs both more complexity and more churn than the rest, or the ranking
    # assertions below would hold for any order.
    (pkg / "hot.py").write_text(
        "def f(x):\n"
        "    if x:\n"
        "        return 1\n"
        "    elif x == 2:\n"
        "        return 2\n"
        "    for y in range(x):\n"
        "        if y: pass\n"
        "    return 0\n"
    )
    (pkg / "cold.py").write_text("def g():\n    return 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    (pkg / "hot.py").write_text((pkg / "hot.py").read_text() + "\n# tweak\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "touch hot")


def test_cli_hotspots_text_smoke(tmp_path: Path):
    _make_hotspot_project(tmp_path)
    result = CliRunner().invoke(main, ["hotspots", str(tmp_path)])
    assert result.exit_code == 0, result.output
    # `hot.py` must appear ahead of `cold.py` (both higher CC and higher churn).
    assert "pkg.hot" in result.output
    hot_pos = result.output.index("pkg.hot")
    cold_pos = result.output.find("pkg.cold")
    if cold_pos != -1:
        assert hot_pos < cold_pos


def test_cli_hotspots_json(tmp_path: Path):

    _make_hotspot_project(tmp_path)
    result = CliRunner().invoke(main, ["hotspots", str(tmp_path), "--format", "json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["total"] >= 1
    top = payload["hotspots"][0]
    assert top["module"] == "pkg.hot"
    assert top["score"] == top["cc_sum"] * top["churn"]


def test_cli_hotspots_errors_when_not_in_git_repo(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("def f():\n    if True: return 1\n")
    result = CliRunner().invoke(main, ["hotspots", str(tmp_path)])
    assert result.exit_code != 0
    assert "not inside a git repository" in result.output


def test_cli_hotspots_top_limits_rows(tmp_path: Path):

    _make_hotspot_project(tmp_path)
    result = CliRunner().invoke(main, ["hotspots", str(tmp_path), "--top", "1", "--format", "json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert len(payload["hotspots"]) <= 1


def test_git_churn_since_tag_counts_only_after_tag(tmp_path: Path):
    """#663: a tag must bound the window to commits after the tag.

    Assert the fixture has commits on both sides of the tag before asserting
    the filtered churn, so a fixture drift cannot make the test vacuously green.
    """

    repo = tmp_path
    _init_repo(repo)
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "hot.py").write_text("def f(x):\n    if x:\n        return 1\n    return 0\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "before tag")
    _git(repo, "tag", "v1.0.0")

    (pkg / "hot.py").write_text((pkg / "hot.py").read_text() + "\n# after\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "after tag")

    assert len(_log_lines(repo, "v1.0.0")) >= 1
    assert len(_log_lines(repo, "v1.0.0..HEAD")) == 1

    full = git_churn(repo)
    assert full is not None
    key = str((pkg / "hot.py").resolve())
    assert full[key] == 2

    bounded = git_churn(repo, since="v1.0.0")
    assert bounded is not None
    assert bounded[key] == 1

    # CLI JSON note stays null when the window has commits but still finds hotspots.
    result = CliRunner().invoke(
        main, ["hotspots", str(repo), "--since", "v1.0.0", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["total"] >= 1
    assert payload["note"] is None


def test_git_churn_since_garbage_refuses(tmp_path: Path):
    """#663: a typo must refuse, not silently match 0 commits."""
    repo = tmp_path
    _init_repo(repo)
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")

    with pytest.raises(InvalidSinceError, match="garbage-ref"):
        git_churn(repo, since="garbage-ref")

    result = CliRunner().invoke(main, ["hotspots", str(repo), "--since", "garbage-ref"])
    assert result.exit_code == 2
    assert "garbage-ref" in result.output


def test_git_churn_since_missing_ref_with_a_digit_is_refused(tmp_path: Path):
    """#1621: git's approxidate reads a fragment of these as a date."""
    repo = tmp_path
    _init_repo(repo)
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")

    for value in (
        "v2",
        "v1.0",
        "release-2",
        "1.2.3",
        "HEAD~99",
        "v1~50",
        "2024-13-45",
        "2 weks ago",
    ):
        with pytest.raises(InvalidSinceError) as raised:
            git_churn(repo, since=value)
        assert value in str(raised.value)


@pytest.mark.parametrize(
    "value",
    [
        "1 minute ago",
        "2 weeks ago",
        "yesterday",
        "2024-01-01",
        "Jan 1 2024",
        "Mon, 01 Jan 2024 00:00:00 +0000",
    ],
)
def test_git_churn_accepts_known_date_spellings(tmp_path: Path, value: str):
    repo = tmp_path
    _init_repo(repo)
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")

    assert resolve_since_log_args(repo, value) == (f"--since={value}",)


def test_git_churn_since_tag_missing_from_a_shallow_clone_is_refused(tmp_path: Path):
    """#1621: a shallow clone without the tag must refuse, not date-parse the name."""
    full = tmp_path / "full"
    full.mkdir()
    _init_repo(full)
    (full / "a.py").write_text("x = 1\n")
    _git(full, "add", ".")
    _git(full, "commit", "-q", "-m", "tagged")
    _git(full, "tag", "v1.0.0")
    (full / "a.py").write_text("x = 2\n")
    _git(full, "add", ".")
    _git(full, "commit", "-q", "-m", "after tag")

    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", full.resolve().as_uri(), str(shallow))
    tag = subprocess.run(
        ["git", "-C", str(shallow), "rev-parse", "--verify", "--quiet", "v1.0.0^{commit}"],
        capture_output=True,
    )
    assert tag.returncode != 0

    with pytest.raises(InvalidSinceError, match=r"v1\.0\.0"):
        git_churn(shallow, since="v1.0.0")


def test_git_churn_since_one_minute_ago_is_accepted(tmp_path: Path):
    """#663/#737: relative dates near now must not trip the garbage-now heuristic."""
    repo = tmp_path
    _init_repo(repo)
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")

    args = resolve_since_log_args(repo, "1 minute ago")
    assert args == ("--since=1 minute ago",)
    churn = git_churn(repo, since="1 minute ago")
    assert churn is not None


@pytest.mark.parametrize("value", ["now", " NOW "])
def test_since_now_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str):
    """#2011: a value that asks for now is not one git failed to read."""
    # Commits made in the second the window opens would be in it.
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2024-01-01T00:00:00Z")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2024-01-01T00:00:00Z")
    repo = tmp_path
    _make_hotspot_project(repo)

    assert resolve_since_log_args(repo, value) == (f"--since={value}",)

    result = CliRunner().invoke(main, ["hotspots", str(repo), "--since", value])
    assert result.exit_code == 0, result.output
    assert "No commits in the --since window" in result.output


def test_a_date_git_resolved_to_now_is_refused_unless_it_asks_for_now():
    """#2011: git reads what it cannot parse as the current second."""
    now = int(time.time())
    assert _is_unparsed_now(now, "3 fortnights")
    assert not _is_unparsed_now(now - 3600, "1 hour ago")
    assert not _is_unparsed_now(now, "now")
    assert not _is_unparsed_now(now, " Today ")


def test_cli_hotspots_since_empty_window_note(tmp_path: Path):
    """#663: when the window holds 0 commits, JSON note says so."""

    repo = tmp_path
    _make_hotspot_project(repo)
    _git(repo, "tag", "v-at-head")

    # Confirm the window is empty before asserting the note.
    assert _log_lines(repo, "v-at-head..HEAD") == []

    result = CliRunner().invoke(
        main, ["hotspots", str(repo), "--since", "v-at-head", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["total"] == 0
    assert payload["note"] is not None
    assert "No commits in the --since window" in payload["note"]
    assert "v-at-head" in payload["note"]


def test_cli_hotspots_json_note_matches_text_when_empty(tmp_path: Path):
    """#1248: empty hotspot results carry the same explanation in JSON `note` as in text."""

    repo = tmp_path
    _init_repo(repo)
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    # Top-level statements only -> cc_sum == 0, so no file qualifies as a hotspot.
    (pkg / "data.py").write_text("VALUE = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "tag", "v1.0.0")

    (repo / "README.md").write_text("docs\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "docs only")

    for since, expected in (
        (None, "No hotspots found (need both cc_sum > 0 and churn > 0)."),
        ("v1.0.0", "No hotspots found since v1.0.0 (need both cc_sum > 0 and churn > 0)."),
    ):
        args = ["hotspots", str(repo)] + (["--since", since] if since else [])
        text_res = CliRunner().invoke(main, args)
        json_res = CliRunner().invoke(main, [*args, "--format", "json"])
        assert text_res.exit_code == 0, text_res.output
        assert json_res.exit_code == 0, json_res.output
        payload = json.loads(json_res.output)
        assert payload["hotspots"] == []
        assert payload["total"] == 0
        assert payload["note"] == expected
        assert text_res.output.strip() == f"# {payload['note']}"

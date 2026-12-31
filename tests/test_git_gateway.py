"""Every git archy starts goes through `archy.gitcmd` (#1875).

Each call site used to choose its own environment, and two chose wrong: the
sparse-checkout filter ran without `git_env()`, so an exported `GIT_DIR` made it
read another repository's index, and one file listing was not NUL-delimited.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import gitcmd
from archy.cli import main
from archy.gitcheckout import checkout_at
from archy.gitcmd import run_git, run_git_text
from tests.git_helpers import git, init_git_repo

_SRC = Path(gitcmd.__file__).parent
_GATEWAY = "gitcmd.py"


def test_every_start_in_the_gateway_passes_an_environment():
    tree = ast.parse((_SRC / _GATEWAY).read_text(encoding="utf-8"))
    runs = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "run"
    ]
    assert len(runs) >= 2
    without = [node.lineno for node in runs if "env" not in {kw.arg for kw in node.keywords}]
    assert without == []


def _repo(path: Path, file: str) -> Path:
    path.mkdir()
    init_git_repo(path)
    (path / file).write_text("x = 1\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "one")
    return path


@pytest.fixture
def two_repos(tmp_path: Path, monkeypatch) -> Path:
    """`mine`, with `GIT_DIR` exported and naming a different repository."""
    mine = _repo(tmp_path / "mine", "mine.py")
    other = _repo(tmp_path / "other", "other.py")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    return mine


def test_run_git_reads_the_repository_it_was_given(two_repos: Path):
    assert run_git(two_repos, "ls-files", "-z").stdout == b"mine.py\0"


def test_run_git_text_reads_the_repository_it_was_given(two_repos: Path):
    assert run_git_text(two_repos, "ls-files").stdout == "mine.py\n"


def test_an_environment_passed_in_replaces_the_default(two_repos: Path, tmp_path: Path):
    """The caller's environment is used as given, here one that names the other repository."""
    theirs = {**gitcmd.git_env(), "GIT_DIR": str(tmp_path / "other" / ".git")}

    assert run_git(two_repos, "ls-files", "-z", env=theirs).stdout == b"other.py\0"
    assert run_git_text(two_repos, "ls-files", env=theirs).stdout == "other.py\n"


def test_check_raises_on_a_refusal_and_its_absence_returns_the_code(tmp_path: Path):
    repo = _repo(tmp_path / "repo", "a.py")

    assert run_git(repo, "rev-parse", "--verify", "nope").returncode != 0
    assert run_git_text(repo, "rev-parse", "--verify", "nope").returncode != 0
    with pytest.raises(subprocess.CalledProcessError):
        run_git(repo, "rev-parse", "--verify", "nope", check=True)
    with pytest.raises(subprocess.CalledProcessError):
        run_git_text(repo, "rev-parse", "--verify", "nope", check=True)


def test_text_goes_to_a_file_as_bytes_and_stderr_is_still_captured(tmp_path: Path):
    repo = _repo(tmp_path / "repo", "a.py")
    listing, nothing = tmp_path / "listing", tmp_path / "nothing"

    with listing.open("wb") as sink:
        done = run_git_text(repo, "ls-files", stdout=sink)
    with nothing.open("wb") as sink:
        refused = run_git_text(repo, "rev-parse", "--verify", "nope", stdout=sink)

    assert done.stdout is None
    assert listing.read_bytes() == b"a.py\n"
    assert "fatal" in refused.stderr


def _latin1_repo(path: Path) -> Path:
    """A repository whose `a.txt` holds one byte that is not UTF-8."""
    path.mkdir()
    init_git_repo(path)
    (path / "a.txt").write_bytes(b"caf\xe9")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "one")
    return path


def test_bytes_that_are_not_utf8_survive_the_default_decoding(tmp_path: Path):
    repo = _latin1_repo(tmp_path / "repo")

    shown = run_git_text(repo, "show", "HEAD:a.txt", encoding="utf-8").stdout

    assert shown.encode("utf-8", "surrogateescape") == b"caf\xe9"


def test_strict_decoding_refuses_them(tmp_path: Path):
    repo = _latin1_repo(tmp_path / "repo")

    with pytest.raises(UnicodeDecodeError):
        run_git_text(repo, "show", "HEAD:a.txt", encoding="utf-8", errors="strict")


def test_the_encoding_asked_for_is_the_one_used(tmp_path: Path):
    repo = _latin1_repo(tmp_path / "repo")

    assert run_git_text(repo, "show", "HEAD:a.txt", encoding="latin-1").stdout == "caf\u00e9"


def test_a_timeout_is_passed_on(tmp_path: Path):
    repo = _repo(tmp_path / "repo", "a.py")

    with pytest.raises(subprocess.TimeoutExpired):
        run_git_text(repo, "log", timeout=1e-9)


def test_the_sparse_filter_ignores_an_exported_git_dir(tmp_path: Path, monkeypatch):
    """The path a sparse checkout leaves out is dropped from the ref's tree (#1623),
    also when `GIT_DIR` names a repository with no sparse checkout at all."""
    repo = tmp_path / "sparse"
    (repo / "pkg").mkdir(parents=True)
    init_git_repo(repo)
    (repo / "pkg" / "__init__.py").write_text("")
    (repo / "pkg" / "a.py").write_text("from pkg import b\n")
    (repo / "pkg" / "b.py").write_text("from pkg import a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    git(repo, "sparse-checkout", "set", "--no-cone", "/*", "!/pkg/b.py")
    assert not (repo / "pkg" / "b.py").exists()
    other = _repo(tmp_path / "other", "other.py")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))

    with checkout_at(repo, "HEAD") as tree:
        assert (tree / "pkg" / "a.py").exists()
        assert not (tree / "pkg" / "b.py").exists()


def test_hotspots_functions_suggests_a_file_whose_name_is_not_ascii(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    init_git_repo(repo)
    (repo / "pkg" / "a.py").write_text("x = 1\n")
    (repo / "pkg" / "café.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")

    result = CliRunner().invoke(main, ["hotspots", str(repo), "--functions", "pkg/cafe.py"])

    assert result.exit_code != 0
    assert "pkg/café.py" in result.output


def test_a_submodules_index_is_found_without_the_hooks_index(tmp_path: Path, monkeypatch):
    """A hook's `GIT_INDEX_FILE` is another repository's index, so it is set aside
    before git is asked where this one's index is."""
    mine = _repo(tmp_path / "mine", "mine.py")
    other = _repo(tmp_path / "other", "other.py")
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))

    with gitcmd.scratch_index(mine, submodule=True) as env:
        listed = run_git(mine, "ls-files", "-z", env=env).stdout

    assert listed == b"mine.py\0"

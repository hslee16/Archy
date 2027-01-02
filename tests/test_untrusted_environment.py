"""What a repository or an inherited environment must not be able to change."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.gitcmd import run_git
from archy.state_paths import UnsafeStatePathError, guard_cache_file


def _git(root: Path, *args: str) -> None:
    identity = ("-c", "user.email=a@b.c", "-c", "user.name=a", "-c", "commit.gpgsign=false")
    subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True)


def _committed_cache(project: Path, repo: Path) -> Path:
    cache = project / ".archy" / "index.db"
    cache.parent.mkdir(parents=True)
    cache.write_text("forged")
    _git(repo, "add", "-f", str(cache.relative_to(repo)))
    return cache


@pytest.mark.parametrize("worktree", [".", ".."])
def test_a_repository_committed_in_a_subdirectory_does_not_vouch_for_its_cache(
    tmp_path: Path, worktree: str
):
    _git(tmp_path, "init", "-q")
    src = tmp_path / "src"
    cache = _committed_cache(src, tmp_path)
    (src / "HEAD").write_text("ref: refs/heads/x\n")
    (src / "config").write_text(
        f"[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = {worktree}\n"
    )
    (src / "objects").mkdir()
    (src / "refs").mkdir()

    with pytest.raises(UnsafeStatePathError, match="tracked by git"):
        guard_cache_file(cache)


def test_a_project_below_the_top_of_its_repository_keeps_its_cache(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    cache = tmp_path / "src" / ".archy" / "index.db"
    cache.parent.mkdir(parents=True)
    cache.write_text("ours")

    guard_cache_file(cache)

    assert cache.read_text() == "ours"


@pytest.mark.parametrize("name", ["GIT_LITERAL_PATHSPECS", "GIT_INDEX_FILE"])
def test_an_inherited_variable_does_not_hide_a_tracked_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
):
    project, other = tmp_path / "project", tmp_path / "other"
    for repo in (project, other):
        repo.mkdir()
        _git(repo, "init", "-q")
    (other / "f").write_text("x")
    _git(other, "add", "f")
    cache = _committed_cache(project, project)
    value = "1" if name == "GIT_LITERAL_PATHSPECS" else str(other / ".git" / "index")
    monkeypatch.setenv(name, value)

    with pytest.raises(UnsafeStatePathError, match="tracked by git"):
        guard_cache_file(cache)


def test_git_config_in_the_environment_does_not_let_a_filter_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "a.py")
    _git(tmp_path, "commit", "-qm", "c")
    (tmp_path / ".gitattributes").write_text("*.py filter=x\n")
    mark = tmp_path / "ran"
    _git(tmp_path, "config", "filter.x.clean", f"touch '{mark.as_posix()}'; cat")
    (tmp_path / "a.py").write_text("x = 2\n")
    (tmp_path / "empty").write_text("")
    monkeypatch.setenv("GIT_CONFIG", str(tmp_path / "empty"))

    run_git(tmp_path, "diff", "--name-status", "-z", "-M", "HEAD", "--", check=True)

    assert not mark.exists()


def test_a_refusal_that_quotes_the_config_prints_no_workflow_command(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text("")
    (tmp_path / "archy.yaml").write_text(
        'layers:\n  app:\n    modules: ["pkg.**"]\n'
        '  "core\\n::error::forged":\n    modules: [pkg.a]\n'
    )

    result = CliRunner().invoke(main, ["check", str(tmp_path), "--format", "github"])

    assert result.exit_code == 2
    assert "forged" in result.output
    assert not [line for line in result.output.splitlines() if line.lstrip().startswith("::")]


def test_a_cache_committed_under_another_letter_case_is_refused(tmp_path: Path):
    """Refused where the filesystem opens `sub/` as `SUB/`; elsewhere it is another file."""
    _git(tmp_path, "init", "-q")
    (tmp_path / "SUB").mkdir()
    cache = tmp_path / "SUB" / ".archy" / "index.db"
    cache.parent.mkdir()
    cache.write_text("forged")
    blob = subprocess.run(
        ["git", "-C", str(tmp_path), "hash-object", "-w", str(cache)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    _git(tmp_path, "update-index", "--add", "--cacheinfo", f"100644,{blob},sub/.archy/index.db")

    if (tmp_path / "sub").exists():
        with pytest.raises(UnsafeStatePathError, match="tracked by git"):
            guard_cache_file(cache)
    else:
        guard_cache_file(cache)
        assert cache.read_text() == "forged"


@pytest.mark.parametrize("name", ["\x1b[m::add-mask::K", "a\x1b[0m\n\x1b[m::error::x"])
def test_a_colour_code_does_not_carry_a_command_past_the_neutraliser(tmp_path: Path, name: str):
    (tmp_path / "m.py").write_text("")
    (tmp_path / "archy.yaml").write_text(f"{json.dumps(name)}: 1\n")

    result = CliRunner().invoke(main, ["check", str(tmp_path)])

    assert result.exit_code == 2
    assert "::" in result.output
    assert not [line for line in result.output.splitlines() if line.lstrip().startswith("::")]


def test_a_scan_warning_that_quotes_a_file_name_is_inert(tmp_path: Path):
    (tmp_path / "##[error]x.py").write_text("")
    (tmp_path / "m.py").write_text("")

    result = CliRunner().invoke(main, ["cycles", str(tmp_path)])

    assert "did not scan" in result.output
    assert "##[" not in result.output


def test_a_contracts_refusal_that_quotes_the_config_is_inert(tmp_path: Path):
    pytest.importorskip("importlinter")
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / ".importlinter").write_text(
        "[importlinter]\nroot_package = pkg\n\n[importlinter:contract:a]\n"
        "name = a\ntype = ##[error]TYPE\n"
    )

    result = CliRunner().invoke(main, ["contracts", str(tmp_path)])

    assert result.exit_code == 2
    assert "TYPE" in result.output
    assert "##[" not in result.output


@pytest.mark.parametrize(
    ("tracked", "typed"),
    [
        ("cafe\u0301", "caf\u00e9"),
        ("caf\u00e9", "cafe\u0301"),
        ("\u00c9", "\u00e9"),
        ("plain", "plain"),
        ("a[b]*", "a[b]*"),
    ],
)
def test_a_folder_the_filesystem_treats_as_the_same_one_is_the_same_one(
    tmp_path: Path, tracked: str, typed: str
):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "core.precomposeunicode", "false")
    folder = tmp_path / tracked
    folder.mkdir()
    if not (tmp_path / typed).is_dir():
        pytest.skip("this filesystem keeps the two spellings apart")
    _committed_cache(folder, tmp_path)

    with pytest.raises(UnsafeStatePathError, match="tracked by git"):
        guard_cache_file(tmp_path / typed / ".archy" / "index.db")


def test_a_tracked_cache_of_another_folder_does_not_refuse_this_one(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    _committed_cache(tmp_path / "other", tmp_path)
    cache = tmp_path / "mine" / ".archy" / "index.db"
    cache.parent.mkdir(parents=True)
    cache.write_text("ours")

    guard_cache_file(cache)

    assert cache.read_text() == "ours"


@pytest.mark.parametrize("spelled", [".ar\u200cchy/index.db", ".archy\ufeff/ind\u200cex.db"])
def test_characters_a_filesystem_ignores_do_not_hide_a_tracked_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spelled: str
):
    """HFS+ opens these as `.archy/index.db`; `samefile` stands in for it here."""
    _git(tmp_path, "init", "-q")
    entry = tmp_path / spelled
    entry.parent.mkdir()
    entry.write_text("forged")
    _git(tmp_path, "add", "-f", spelled)
    cache = tmp_path / ".archy" / "index.db"
    cache.parent.mkdir(exist_ok=True)
    cache.write_text("forged")
    monkeypatch.setattr(os.path, "samefile", lambda one, other: True)

    with pytest.raises(UnsafeStatePathError, match="tracked by git"):
        guard_cache_file(cache)


def test_a_tracked_link_to_the_state_folder_does_not_refuse_its_cache(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    cache = tmp_path / ".archy" / "index.db"
    cache.parent.mkdir()
    cache.write_text("ours")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / ".archy").symlink_to("../.archy")
    _git(tmp_path, "add", "-f", "sub/.archy")

    guard_cache_file(cache)

    assert cache.read_text() == "ours"

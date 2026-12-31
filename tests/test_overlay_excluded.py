"""The ref checkout copies only what a scan of it reads (#1921)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy import gitcheckout_overlay
from archy.gitcheckout import checkout_at
from tests.git_helpers import git, init_git_repo

CONFIG = "exclude: [cache]\n"


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def _repo(root: Path, committed: dict[str, str], untracked: dict[str, str]) -> Path:
    init_git_repo(root)
    _write(root, {".gitignore": "cache/\ngen/\n", **committed})
    git(root, "add", "-A", "-f")
    git(root, "commit", "-q", "-m", "base")
    _write(root, untracked)
    return root


def _checked_out(project: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[set[str], int]:
    """The Python files of the checkout, and how many the overlay wrote."""
    written: list[Path] = []
    real = gitcheckout_overlay._write

    def counted(target: Path, data: bytes) -> None:
        written.append(target)
        real(target, data)

    monkeypatch.setattr(gitcheckout_overlay, "_write", counted)
    with checkout_at(project, "HEAD") as base:
        return {p.relative_to(base).as_posix() for p in base.rglob("*.py")}, len(written)


def test_an_ignored_excluded_directory_is_not_copied(tmp_path: Path, monkeypatch):
    repo = _repo(
        tmp_path,
        {"archy.yaml": CONFIG, "pkg/a.py": ""},
        {"cache/x.py": "", "pkg/cache/deep/y.py": "", "gen/z.py": ""},
    )

    files, written = _checked_out(repo, monkeypatch)

    assert files == {"pkg/a.py", "gen/z.py"}
    assert written == 1


@pytest.mark.parametrize("ref_config", [None, "exclude: [other]\n"])
def test_a_directory_excluded_only_today_is_still_copied(tmp_path: Path, monkeypatch, ref_config):
    committed = {"pkg/a.py": ""} | ({"archy.yaml": ref_config} if ref_config else {})
    repo = _repo(tmp_path, committed, {"cache/x.py": ""})
    _write(repo, {"archy.yaml": CONFIG})

    files, _ = _checked_out(repo, monkeypatch)

    assert "cache/x.py" in files


def test_a_name_above_the_project_is_not_the_projects_to_exclude(tmp_path: Path, monkeypatch):
    repo = _repo(
        tmp_path,
        {"cache/app/archy.yaml": CONFIG, "cache/app/pkg/a.py": ""},
        {"cache/app/pkg/gen/b.py": "", "cache/app/cache/c.py": ""},
    )

    with checkout_at(repo / "cache" / "app", "HEAD") as base:
        files = {p.relative_to(base).as_posix() for p in base.rglob("*.py")}

    assert files == {"pkg/a.py", "pkg/gen/b.py"}


def test_an_excluded_directory_of_a_nested_repository_is_not_copied(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path, {"archy.yaml": CONFIG, "pkg/a.py": ""}, {"gen/lib/ok.py": ""})
    _write(repo, {"gen/lib/cache/no.py": ""})
    init_git_repo(repo / "gen" / "lib")

    files, _ = _checked_out(repo, monkeypatch)

    assert files == {"pkg/a.py", "gen/lib/ok.py"}


def test_a_tracked_link_into_an_excluded_directory_does_not_dangle(tmp_path: Path, monkeypatch):
    repo = tmp_path
    init_git_repo(repo)
    _write(repo, {".gitignore": "cache/\n", "archy.yaml": CONFIG, "pkg/a.py": ""})
    _write(repo, {"cache/real.py": "x = 1\n"})
    (repo / "pkg" / "link.py").symlink_to("../cache/real.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")

    with checkout_at(repo, "HEAD") as base:
        assert (base / "pkg" / "link.py").read_text() == "x = 1\n"

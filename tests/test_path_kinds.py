from __future__ import annotations

from pathlib import Path

import pytest

from archy.path_kinds import project_relative_path


def test_project_relative_path_ignores_checkout_ancestors(tmp_path: Path):
    root = tmp_path / "tests" / "myproj"
    assert project_relative_path(str(root / "app" / "a.py"), root) == str(Path("app/a.py"))


@pytest.mark.parametrize("path", ["app/a.py", "tests/a.py", "_vendor/a.py"])
def test_project_relative_path_preserves_relative_input(tmp_path: Path, path: str):
    assert project_relative_path(path, tmp_path) == path


def test_project_relative_path_preserves_paths_outside_root(tmp_path: Path):
    root = tmp_path / "myproj"
    outside = str(tmp_path / "myproj-other" / "tests" / "a.py")
    assert project_relative_path(outside, root) == outside


def test_project_relative_path_without_root_keeps_absolute_input(tmp_path: Path):
    path = str(tmp_path / "tests" / "app.py")
    assert project_relative_path(path, None) == path


def test_project_relative_path_resolves_relative_root(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert project_relative_path(str(tmp_path / "app" / "a.py"), Path(".")) == str(Path("app/a.py"))


def test_project_relative_path_resolves_symlinked_root(tmp_path: Path):
    root = tmp_path / "tests" / "myproj"
    root.mkdir(parents=True)
    link = tmp_path / "checkout"
    link.symlink_to(root, target_is_directory=True)
    assert project_relative_path(str(root / "app" / "a.py"), link) == str(Path("app/a.py"))


def test_project_relative_path_judges_symlinked_file_by_its_own_path(tmp_path: Path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    target = root / "tests" / "real.py"
    target.write_text("x = 1\n")
    link = root / "src" / "link.py"
    link.symlink_to(target)
    assert project_relative_path(str(link), root) == str(Path("src/link.py"))


def test_project_relative_path_keeps_parent_segments_outside_root(tmp_path: Path):
    root = tmp_path / "proj"
    root.mkdir()
    outside = str(root / ".." / "other.py")
    assert project_relative_path(outside, root) == outside

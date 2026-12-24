"""`diff --since` scans the same file set on both sides (#1231).

`git archive` leaves out gitignored files, `export-ignore` paths and submodule
contents, while the current scan reads the working directory. Each fixture below
has a clean `git status` and a two-module cycle in the part the archive misses, so
the right answer for `--since HEAD` is no change at all.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.gitcheckout import checkout_at
from tests.git_helpers import git, init_git_repo

_A = "from {pkg} import b\n"
_B = "from {pkg} import a\n"


def _package(root: Path, name: str) -> None:
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "__init__.py").write_text("")
    (root / name / "a.py").write_text(_A.format(pkg=name))
    (root / name / "b.py").write_text(_B.format(pkg=name))


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    init_git_repo(root)
    (root / "main.py").write_text("X = 1\n")
    return root


def _commit(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")


def _ignored(root: Path) -> str:
    _package(root, "gen")
    (root / ".gitignore").write_text("gen/\n")
    _commit(root)
    return "gen"


def _export_ignored(root: Path) -> str:
    _package(root, "legacy")
    (root / ".gitattributes").write_text("legacy export-ignore\n")
    _commit(root)
    return "legacy"


def _submodule(root: Path) -> str:
    vendor = root / "vendor"
    _package(vendor, "lib")
    init_git_repo(vendor)
    _commit(vendor)
    _commit(root)  # records `vendor` as a gitlink, not as files
    return "vendor"


def _nested_repo(root: Path) -> str:
    nested = root / "vlib"
    _package(nested, "nested")
    init_git_repo(nested)
    _commit(nested)
    (root / ".gitignore").write_text("vlib/\n")
    _commit(root)
    return "nested"


_CASES = {
    "gitignored": _ignored,
    "export-ignore": _export_ignored,
    "submodule": _submodule,
    "nested-repo": _nested_repo,
}


@pytest.mark.parametrize("make", list(_CASES.values()), ids=list(_CASES))
def test_a_clean_tree_has_no_new_cycle_since_head(tmp_path: Path, make):
    root = _repo(tmp_path)
    missed = make(root)
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--short"], check=True, capture_output=True, text=True
    )
    assert status.stdout == ""  # clean, by construction
    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--format", "json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    # The cycle is really on disk, so the clean answer is not a missed scan.
    on_disk = CliRunner().invoke(main, ["cycles", str(root), "--format", "json"])
    assert missed in on_disk.output, on_disk.output
    assert payload["cycles"]["added"] == []


@pytest.mark.parametrize("make", list(_CASES.values()), ids=list(_CASES))
def test_strict_passes_on_a_clean_tree(tmp_path: Path, make):
    root = _repo(tmp_path)
    make(root)
    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--strict"])
    assert result.exit_code == 0, result.output


def test_the_baseline_keeps_a_tracked_file_as_it_was_at_the_ref(tmp_path: Path):
    """The overlay fills gaps only: an archived file is never replaced by the disk copy."""
    root = _repo(tmp_path)
    (root / "main.py").write_text("X = 1\n")
    (root / ".gitignore").write_text("ignored.py\n")
    (root / "ignored.py").write_text("OLD = 1\n")
    _commit(root)
    (root / "main.py").write_text("X = 2\n")
    with checkout_at(root, "HEAD") as base:
        assert (base / "main.py").read_text() == "X = 1\n"
        assert (base / "ignored.py").read_text() == "OLD = 1\n"


def test_a_file_tracked_at_the_ref_but_ignored_now_keeps_its_ref_content(tmp_path: Path):
    root = _repo(tmp_path)
    (root / "old.py").write_text("OLD = 1\n")
    _commit(root)
    git(root, "rm", "-q", "--cached", "old.py")
    (root / ".gitignore").write_text("old.py\n")
    (root / "old.py").write_text("NEW = 2\n")
    with checkout_at(root, "HEAD") as base:
        assert (base / "old.py").read_text() == "OLD = 1\n"


def test_a_repository_whose_root_is_a_package_keeps_its_module_names_at_a_ref(tmp_path: Path):
    """#1232: the checkout is named like the repository, not like a scratch directory."""
    root = tmp_path / "rootpkg"
    root.mkdir()
    init_git_repo(root)
    (root / "__init__.py").write_text("")
    (root / "a.py").write_text("from rootpkg import b\n")
    (root / "b.py").write_text("from rootpkg import a\n")
    _commit(root)
    with checkout_at(root, "HEAD") as base:
        assert base.name == "rootpkg"
    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--format", "json"])
    assert result.exit_code == 0, result.output
    cycles = json.loads(result.output)["cycles"]
    assert (cycles["added"], cycles["resolved"]) == ([], [])
    strict = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--strict"])
    assert strict.exit_code == 0, strict.output

"""A `diff --since` baseline is rebuilt only when what it is built from changes (#1991)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from archy import diff_since_memo
from archy.diff_since import BASELINES, baseline_at_ref, remembered_baseline_at_ref
from archy.mcp_runs_core import _load_graph_pair
from archy.scan_config import graph_kwargs
from tests.git_helpers import git, init_git_repo

RULES = """layers:
  core: {modules: ["pkg.core"]}
  ui: {modules: ["pkg.ui"]}
forbid: []
"""
FORBIDDING = RULES.replace("forbid: []", "forbid:\n  - {from: core, to: ui}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    files = {
        "pkg/__init__.py": "",
        "pkg/core.py": "import pkg.ui\n",
        "pkg/ui.py": "X = 1\n",
        ".gitignore": "pkg/made.py\n",
        "archy.yaml": RULES,
    }
    for name, body in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    # Ignored, so the checkout takes it from disk.
    (root / "pkg" / "made.py").write_text("Y = 1\n")
    BASELINES.forget()
    return root


class Baselines:
    """Takes baselines of `root` at HEAD and counts the scans they needed."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.scans = 0

    def _load(self, base: Path):
        self.scans += 1
        return _load_graph_pair(base)

    def take(self, at_ref=remembered_baseline_at_ref):
        return at_ref(self.root, "HEAD", self._load, graph_kwargs)


def test_an_unchanged_ref_is_scanned_once(repo: Path):
    baselines = Baselines(repo)

    first = baselines.take()
    again = baselines.take()

    assert baselines.scans == 1
    assert again == first
    assert "pkg.made" in first.modules


def _commit(repo: Path) -> None:
    (repo / "pkg" / "ui.py").write_text("X = 2\nimport os\n")
    git(repo, "commit", "-qam", "second")


def _edit_ignored(repo: Path) -> None:
    (repo / "pkg" / "made.py").write_text("import pkg.core\n")


def _forbid(repo: Path) -> None:
    (repo / "archy.yaml").write_text(FORBIDDING)


def _add_ignored(repo: Path) -> None:
    os.rename(repo / "pkg" / "made.py", repo / "pkg" / "other.py")
    (repo / ".gitignore").write_text("pkg/other.py\n")


@pytest.mark.parametrize("change", [_commit, _edit_ignored, _forbid, _add_ignored])
def test_a_change_to_what_the_baseline_reads_is_seen(repo: Path, change):
    baselines = Baselines(repo)
    first = baselines.take()

    change(repo)
    second = baselines.take()

    assert baselines.scans == 2
    BASELINES.forget()
    assert second == baselines.take()
    if change is _forbid:
        assert [(v.source, v.target) for v in second.violations] == [("pkg.core", "pkg.ui")]
        assert first.violations == ()


def test_the_unremembered_form_always_scans(repo: Path):
    """`score --compare-to` reads side facts out of the load, so it must happen."""
    baselines = Baselines(repo)
    baselines.take()

    baselines.take(baseline_at_ref)
    baselines.take(baseline_at_ref)

    assert baselines.scans == 3


def test_rules_that_do_not_fit_the_ref_are_not_kept(repo: Path):
    """The warning about them has to come back on the next call."""
    (repo / "pkg" / "ui.py").write_text("import os\n")
    git(repo, "commit", "-qam", "reach outside")
    # Refused only against a tree that imports `os`: a pattern below an external.
    layer = '  ext: {modules: ["os.path"]}\nforbid: []\n'
    (repo / "archy.yaml").write_text(RULES.replace("forbid: []\n", layer))
    baselines = Baselines(repo)

    for _ in range(2):
        with pytest.warns(UserWarning, match="today's rules do not fit"):
            baselines.take()

    assert baselines.scans == 2


@pytest.mark.parametrize("below", ["tree/app", "app"])
def test_a_project_below_the_repository_root_sees_the_root(tmp_path: Path, below: str):
    """Any folder name can be in the path, the checkout's own `tree` included."""
    root = tmp_path / "proj"
    project = root / below
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "__init__.py").write_text("")
    (root / "outside.py").write_text("X = 1\n")
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    BASELINES.forget()
    baselines = Baselines(project)
    baselines.take()
    (root / "outside.py").write_text("X = 2\n")
    git(root, "commit", "-qam", "outside the project")

    baselines.take()

    assert baselines.scans == 2


def test_rules_saved_during_the_scan_are_not_kept_under_the_old_key(repo: Path):
    baselines = Baselines(repo)
    real = baselines._load

    def saving(base: Path):
        (repo / "archy.yaml").write_text(FORBIDDING)
        return real(base)

    during = remembered_baseline_at_ref(repo, "HEAD", saving, graph_kwargs)
    (repo / "archy.yaml").write_text(RULES)

    assert during.violations == ()
    assert baselines.take().violations == ()


def test_a_checkout_with_a_link_leading_outside_has_no_key(tmp_path: Path):
    top = tmp_path / "top"
    top.mkdir()
    (top / "a.py").write_text("x = 1\n")
    inside = diff_since_memo.baseline_key(top)
    (tmp_path / "far.py").write_text("x = 1\n")
    (top / "link.py").symlink_to(tmp_path / "far.py")

    assert inside is not None
    assert diff_since_memo.baseline_key(top) is None


def test_a_link_to_itself_has_no_key(tmp_path: Path):
    (tmp_path / "s").symlink_to(tmp_path / "s")

    assert diff_since_memo.baseline_key(tmp_path) is None


def test_the_key_follows_contents_names_and_inputs(tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1\n")
    first = diff_since_memo.baseline_key(tmp_path, "rules")

    assert diff_since_memo.baseline_key(tmp_path, "rules") == first
    assert diff_since_memo.baseline_key(tmp_path, "other rules") != first
    (tmp_path / "a.py").write_text("x = 2\n")
    edited = diff_since_memo.baseline_key(tmp_path, "rules")
    assert edited != first
    (tmp_path / "a.py").rename(tmp_path / "b.py")
    assert diff_since_memo.baseline_key(tmp_path, "rules") != edited


def test_only_the_most_recent_baselines_are_kept():
    kept: diff_since_memo.Kept[str] = diff_since_memo.Kept()
    for n in "01234":
        kept.keep(n, f"baseline {n}")

    assert kept.recall("0") is None
    assert kept.recall("4") == "baseline 4"
    assert kept.recall(None) is None

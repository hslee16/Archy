"""`git -C` must not inherit a hook's GIT_DIR/GIT_WORK_TREE (#1622)."""

from __future__ import annotations

import os
from pathlib import Path

from archy.gitlog import git_churn, git_env, resolve_repo_root
from tests.git_helpers import git, init_git_repo


def test_git_env_drops_only_the_discovery_overrides(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "/tmp/elsewhere/.git")
    monkeypatch.setenv("GIT_WORK_TREE", "/tmp/elsewhere")
    monkeypatch.setenv("ARCHY_KEEP_ME", "yes")

    env = git_env()

    assert "GIT_DIR" not in env
    assert "GIT_WORK_TREE" not in env
    assert env["ARCHY_KEEP_ME"] == "yes"


def test_hook_git_dir_does_not_move_the_project_root(tmp_path: Path, monkeypatch):
    # Windows trims trailing spaces from directory names (#1948).
    repo = tmp_path / ("repo" if os.name == "nt" else "repo ")
    pkg = repo / "pkg"
    pkg.mkdir(parents=True)
    init_git_repo(repo)
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    (pkg / "a.py").write_text("x = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "second")

    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.delenv("GIT_WORK_TREE", raising=False)

    assert resolve_repo_root(pkg) == repo.resolve()
    churn = git_churn(pkg)
    assert churn is not None
    assert churn[str((pkg / "a.py").resolve())] == 2

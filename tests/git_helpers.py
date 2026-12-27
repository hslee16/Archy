"""Git setup shared by the CLI and MCP test helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> None:
    """Run one git command in `repo`.

    `env` exists for the tests that need to backdate a commit; passing None
    inherits, which is what every other caller wants.
    """
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def init_git_repo(repo: Path) -> None:
    """`git init` with an identity, and no signing so a runner without a key can commit."""
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@t.t")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")

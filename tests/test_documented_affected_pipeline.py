"""The `affected` shell block in docs/CLI.md is run as written (#1260).

A bare `affected -q | xargs pytest` runs nothing on BSD xargs and the whole suite on
GNU xargs when nothing is selected, and loses archy's exit code either way.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="a POSIX shell block")

_DOC = Path(__file__).parents[1] / "docs" / "CLI.md"


def _documented_block() -> str:
    section = _DOC.read_text(encoding="utf-8").split("## Affected tests (CI gating)")[1]
    fence = section.split("```bash\n")[1].split("```")[0]
    return fence[fence.index("# Run pytest on the selection") :]


def _script(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A committed project: one module a test imports, one that no test does."""
    root = tmp_path / "repo"
    files = {
        "pkg/__init__.py": "",
        "pkg/used.py": "X = 1\n",
        "pkg/lonely.py": "Y = 1\n",
        "tests/__init__.py": "",
        "tests/test_used.py": "from pkg import used\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "init"]):
        subprocess.run([*git, *args], cwd=root, check=True)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _script(
        bin_dir / "archy", f'exec "{sys.executable}" -c "from archy.cli import main; main()" "$@"'
    )
    _script(
        bin_dir / "pytest", 'printf "%s\\n" "ran:$*" >> "$PYTEST_LOG"\nexit "${PYTEST_EXIT:-0}"'
    )
    return root


def _run(shell: str, repo: Path, **env: str) -> tuple[int, list[str]]:
    """The block's exit code, and one entry for each time it started pytest."""
    executable = shutil.which(shell)
    if executable is None:
        pytest.skip(f"no {shell}")
    log = repo.parent / "pytest.log"
    env = {
        **os.environ,
        "PATH": f"{repo.parent / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "PYTEST_LOG": str(log),
        **env,
    }
    done = subprocess.run([executable, "-c", _documented_block()], cwd=repo, env=env, check=False)
    return done.returncode, log.read_text().splitlines() if log.exists() else []


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_a_selection_is_run(repo: Path, shell: str):
    (repo / "pkg/used.py").write_text("X = 2\n")

    code, (ran,) = _run(shell, repo)

    assert code == 0
    assert ran.startswith("ran:") and ran.endswith("tests/test_used.py")


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_a_failing_pytest_fails_the_block(repo: Path, shell: str):
    (repo / "pkg/used.py").write_text("X = 2\n")

    code, ran = _run(shell, repo, PYTEST_EXIT="5")  # pytest's "no tests collected"

    assert code != 0
    assert len(ran) == 1


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_an_empty_selection_runs_no_test(repo: Path, shell: str):
    (repo / "pkg/lonely.py").write_text("Y = 2\n")

    assert _run(shell, repo) == (0, [])


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_archys_refusal_is_the_blocks_exit_code(repo: Path, shell: str):
    assert _run(shell, repo) == (2, [])  # nothing changed, which archy refuses


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_a_git_that_fails_fails_the_block(repo: Path, shell: str):
    # It names a file first, so archy succeeds and only pipefail carries the failure.
    _script(repo.parent / "bin" / "git", "echo pkg/used.py\nexit 128")

    assert _run(shell, repo) == (128, [])

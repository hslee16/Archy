"""The sdist ships the package and its tests, not the repository (#771)."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXCLUDED = ("bench/", ".github/", "docs/research/", ".cursor/", ".gemini/", ".grimp_cache/")


@pytest.fixture(scope="module")
def members(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is needed to build the sdist")
    out = tmp_path_factory.mktemp("sdist")
    subprocess.run(
        [uv, "build", "--sdist", "--out-dir", str(out), str(ROOT)],
        check=True,
        capture_output=True,
        timeout=300,
    )
    (archive,) = out.glob("archy-*.tar.gz")
    with tarfile.open(archive) as tar:
        # drop the leading "archy-<version>/" directory
        return [name.split("/", 1)[1] for name in tar.getnames() if "/" in name]


def test_sdist_omits_repository_only_trees(members: list[str]) -> None:
    assert members, "the sdist is empty"
    leaked = sorted(m for m in members if m.startswith(EXCLUDED))
    assert not leaked, leaked[:5]
    assert not {"AGENTS.md", "CLAUDE.md"} & set(members)


def test_sdist_keeps_the_package_and_its_tests(members: list[str]) -> None:
    for required in ("src/archy/__init__.py", "pyproject.toml", "README.md", "LICENSE"):
        assert required in members
    assert sum(m.startswith("tests/test_") for m in members) > 100

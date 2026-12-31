"""Same-named files outside every package get names from their paths (#1932)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph
from archy.graph_models import QualnameCollisionError


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def _member(name: str) -> dict[str, str]:
    return {
        f"packages/{name}/{name}/__init__.py": "",
        f"packages/{name}/{name}/core.py": "def run(): return 1\n",
        f"packages/{name}/tests/conftest.py": "",
        f"packages/{name}/tests/test_core.py": f"from {name}.core import run\n",
    }


def test_two_members_keep_their_tests_apart(tmp_path: Path):
    _write(tmp_path, _member("alpha") | _member("beta"))

    edges = set(build_graph(tmp_path).edges())

    for name in ("alpha", "beta"):
        assert (f"packages.{name}.tests.test_core", f"{name}.core") in edges


def test_one_member_keeps_the_short_name(tmp_path: Path):
    _write(tmp_path, _member("alpha"))

    assert "tests.test_core" in build_graph(tmp_path)


def test_a_clash_with_a_file_in_a_package_is_still_refused(tmp_path: Path):
    _write(
        tmp_path,
        _member("alpha") | {"tests/__init__.py": "", "tests/test_core.py": ""},
    )

    with pytest.raises(QualnameCollisionError):
        build_graph(tmp_path)

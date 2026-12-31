"""A bare import reaching into an init-less subdirectory of the importer's (#1929)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.conventions import compute_module_view
from archy.graph import build_graph


@pytest.mark.parametrize(
    "statement",
    [
        "from support.helpers import mk",
        "import support.helpers",
        "from support import helpers",
    ],
)
def test_the_helper_below_is_reached(tmp_path: Path, statement: str):
    (tmp_path / "tests" / "support").mkdir(parents=True)
    (tmp_path / "tests" / "support" / "helpers.py").write_text("def mk(): pass\n")
    (tmp_path / "tests" / "test_util.py").write_text(f"{statement}\n")

    assert set(build_graph(tmp_path).edges()) == {("tests.test_util", "tests.support.helpers")}
    view = compute_module_view(tmp_path, "tests.test_util", include_tests=True)
    assert view.imports_internal == ("tests.support.helpers",)


def test_a_directory_named_like_a_dependency_does_not_capture_it(tmp_path: Path):
    (tmp_path / "tests" / "redis").mkdir(parents=True)
    (tmp_path / "tests" / "redis" / "helpers.py").write_text("")
    (tmp_path / "tests" / "test_util.py").write_text("import redis\nfrom redis import Redis\n")

    assert set(build_graph(tmp_path).edges()) == {("tests.test_util", "redis")}


def test_the_projects_own_directory_keeps_its_name(tmp_path: Path):
    (tmp_path / "tests" / "support").mkdir(parents=True)
    (tmp_path / "tests" / "support" / "helpers.py").write_text("")
    (tmp_path / "support").mkdir()
    (tmp_path / "support" / "helpers.py").write_text("")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "m.py").write_text("import support.helpers\n")
    (tmp_path / "tests" / "test_util.py").write_text("from support import helpers\n")

    assert list(build_graph(tmp_path).successors("tests.test_util")) == ["support.helpers"]


def test_a_name_the_directory_does_not_hold_keeps_the_dependency(tmp_path: Path):
    (tmp_path / "tests" / "redis").mkdir(parents=True)
    (tmp_path / "tests" / "redis" / "helpers.py").write_text("")
    (tmp_path / "tests" / "test_util.py").write_text("from redis import Redis, helpers\n")

    assert set(build_graph(tmp_path).edges()) == {("tests.test_util", "redis")}

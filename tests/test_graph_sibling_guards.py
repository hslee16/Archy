"""Where a bare import is not the sibling module (#1928)."""

from __future__ import annotations

from pathlib import Path

from archy.graph import build_graph


def _edges(root: Path, files: dict[str, str]) -> set[tuple[str, str]]:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return set(build_graph(root).edges())


def test_a_standard_library_name_is_not_a_sibling(tmp_path: Path):
    edges = _edges(tmp_path, {"scripts/run.py": "import logging\n", "scripts/logging.py": ""})

    assert edges == set()  # the standard library has no edge


def test_a_module_is_not_its_own_sibling(tmp_path: Path):
    edges = _edges(tmp_path, {"tests/cases/redis.py": "from redis import Redis\n"})

    assert edges == {("tests.cases.redis", "redis")}


def test_a_directory_inside_a_package_is_imported_by_dotted_name(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/util/config.py": "import requests\n",
            "app/util/requests.py": "",
        },
    )

    assert edges == {("app.util.config", "requests")}


def test_a_test_directory_inside_a_package_keeps_the_sibling(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/unit/test_a.py": "import helpers\n",
            "tests/unit/helpers.py": "",
        },
    )

    assert ("tests.unit.test_a", "tests.unit.helpers") in edges

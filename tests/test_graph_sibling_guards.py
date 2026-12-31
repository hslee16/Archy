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
    edges = _edges(
        tmp_path,
        {"app/__init__.py": "", "scripts/run.py": "import secrets\n", "scripts/secrets.py": ""},
    )

    assert edges == {("scripts.run", "secrets")}


def test_a_module_is_not_its_own_sibling(tmp_path: Path):
    edges = _edges(tmp_path, {"tests/cases/redis.py": "from redis import Redis\n"})

    assert edges == {("tests.cases.redis", "redis")}


def test_scripts_inside_a_package_keep_their_sibling(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/scripts/run.py": "import helpers\n",
            "app/scripts/helpers.py": "",
        },
    )

    assert edges == {("app.scripts.run", "app.scripts.helpers")}

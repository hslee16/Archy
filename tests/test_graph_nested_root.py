"""A package under an init-less directory inside another package (#1931)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.conventions import compute_module_view
from archy.graph import build_graph


def _edges(root: Path, files: dict[str, str]) -> set[tuple[str, str]]:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return set(build_graph(root).edges())


@pytest.mark.parametrize("folder", ["tests", "test"])
def test_the_package_reads_its_own_name(tmp_path: Path, folder: str):
    edges = _edges(
        tmp_path,
        {
            f"{folder}/__init__.py": "",
            f"{folder}/corpus/lib/__init__.py": "",
            f"{folder}/corpus/lib/a.py": "from lib.b import X\nimport lib.c\n",
            f"{folder}/corpus/lib/b.py": "from lib import a\nX = 1\n",
            f"{folder}/corpus/lib/c.py": "",
        },
    )

    a, b, c = (f"{folder}.corpus.lib.{name}" for name in "abc")
    assert {(a, b), (a, c), (b, a)} <= edges
    assert not any(target == "lib" for _, target in edges)
    view = compute_module_view(tmp_path, a, include_tests=True)
    assert view.imports_internal == (b, c)


def test_a_wrapper_named_after_a_dependency_keeps_the_dependency(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/ext/redis/__init__.py": "",
            "app/ext/redis/cache.py": "import redis\nfrom redis import Redis\n",
        },
    )

    assert edges == {("app.ext.redis.cache", "redis")}


def test_outside_a_test_tree_the_dependency_is_kept(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/ext/redis/__init__.py": "",
            "app/ext/redis/exceptions.py": "",
            "app/ext/redis/cache.py": "from redis.exceptions import RedisError\n",
        },
    )

    assert edges == {("app.ext.redis.cache", "redis")}


def test_a_package_inside_a_package_is_not_a_root(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/lib/__init__.py": "",
            "tests/lib/a.py": "import lib.b\n",
            "tests/lib/b.py": "",
        },
    )

    assert edges == {("tests.lib.a", "lib")}


def test_the_outermost_root_holds_the_name_and_a_module_is_not_its_own_import(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/corpus/lib/__init__.py": "",
            "tests/corpus/lib/a.py": "",
            "tests/corpus/lib/vendor/lib/__init__.py": "",
            "tests/corpus/lib/vendor/lib/a.py": "from lib.a import x\n",
            "tests/corpus/lib/c.py": "from lib.c import x\n",
        },
    )

    assert ("tests.corpus.lib.vendor.lib.a", "tests.corpus.lib.a") in edges
    assert ("tests.corpus.lib.c", "tests.corpus.lib.c") not in edges

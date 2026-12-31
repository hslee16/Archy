"""A package under an init-less directory inside another package (#1931)."""

from __future__ import annotations

from pathlib import Path

from archy.conventions import compute_module_view
from archy.graph import build_graph


def _edges(root: Path, files: dict[str, str]) -> set[tuple[str, str]]:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return set(build_graph(root).edges())


def test_the_package_reads_its_own_name(tmp_path: Path):
    edges = _edges(
        tmp_path,
        {
            "tests/__init__.py": "",
            "tests/corpus/lib/__init__.py": "",
            "tests/corpus/lib/a.py": "from lib.b import X\nimport lib.c\n",
            "tests/corpus/lib/b.py": "from lib import a\nX = 1\n",
            "tests/corpus/lib/c.py": "",
        },
    )

    a, b, c = (f"tests.corpus.lib.{name}" for name in "abc")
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

"""A module importing its own name under the `src.` rewrite keeps its internal edges (#1277)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph


def _write_src(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, text in {"__init__.py": "", **files}.items():
        path = tmp_path / "src" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


_SUB = {"pkg/__init__.py": "", "pkg/sub/c.py": "def f(): pass\n"}


@pytest.mark.parametrize(
    "init",
    [
        "from pkg import sub\nsub.c.f()\n",
        "import pkg.sub\npkg.sub.c.f()\n",
        'import importlib\nimportlib.import_module("pkg.sub")\nfrom pkg import sub\nsub.c.f()\n',
    ],
    ids=["from-parent", "dotted", "literal"],
)
def test_src_rewrite_keeps_a_subpackages_import_of_itself_internal(tmp_path: Path, init: str):
    """#1277: the calls through the name reach the submodule, and nothing loops."""
    graph = build_graph(_write_src(tmp_path, {**_SUB, "pkg/sub/__init__.py": init}))

    assert graph.edges["src.pkg.sub", "src.pkg.sub.c"]["kinds"] == ("call",)
    assert not graph.has_edge("src.pkg.sub", "src.pkg.sub")
    assert "pkg" not in graph


@pytest.mark.parametrize(
    "files",
    [
        {
            "redis/__init__.py": "from redis import Redis\nRedis()\n",
            "redis/helpers.py": "",
        },
        {
            "redis/__init__.py": "import redis\nredis.client.Redis()\n",
            "redis/client.py": "",
        },
        {"redis.py": "import redis\nredis.Redis()\n", "redis/scripts.py": ""},
    ],
    ids=["from-import", "submodule-named-alike", "module-beside-directory"],
)
def test_src_rewrite_keeps_a_wrappers_external_edge(tmp_path: Path, files: dict[str, str]):
    """A top-level `src/<name>` importing `<name>` may mean the installed package, and a
    rule forbidding it must still see the edge.
    """
    graph = build_graph(_write_src(tmp_path, files))

    assert "import" in graph.edges["src.redis", "redis"]["kinds"]
    assert [target for _, target in graph.out_edges("src.redis")] == ["redis"]


@pytest.mark.parametrize(
    ("files", "importer", "kept"),
    [
        (
            {
                "pkg/__init__.py": "def helper(): pass\n",
                "pkg/a.py": "from pkg import a, helper\nhelper()\n",
            },
            "src.pkg.a",
            "src.pkg",
        ),
        (
            {
                "pkg/__init__.py": "",
                "pkg/sub/__init__.py": "def thing(): pass\n",
                "pkg/sub/c.py": "from pkg.sub import c, thing\nthing()\n",
            },
            "src.pkg.sub.c",
            "src.pkg.sub",
        ),
    ],
)
def test_src_rewrite_keeps_the_other_names_of_a_self_import(
    tmp_path: Path, files: dict[str, str], importer: str, kept: str
):
    graph = build_graph(_write_src(tmp_path, files))

    assert graph.edges[importer, kept]["kinds"] == ("import", "call")
    assert not graph.has_edge(importer, importer)


@pytest.mark.parametrize(
    "statement",
    ["from pkg import a, b\n", 'import importlib\nimportlib.import_module("pkg.a")\n'],
    ids=["from-import", "literal"],
)
def test_a_self_edge_written_without_the_rewrite_is_left_alone(tmp_path: Path, statement: str):
    """Only a rewritten name is filtered: the flat layout reports what it always did."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "a.py").write_text(statement)
    (tmp_path / "pkg" / "b.py").write_text("")

    graph = build_graph(tmp_path)

    assert graph.has_edge("pkg.a", "pkg.a")


def test_src_rewrite_keeps_the_edge_for_a_name_the_subpackage_lacks(tmp_path: Path):
    """A `pkgutil.extend_path` overlay can take `storage` from the installed portion."""
    root = _write_src(
        tmp_path,
        {
            "google/__init__.py": "",
            "google/cloud/__init__.py": "from google.cloud import storage\nstorage.Client()\n",
            "google/cloud/mine.py": "",
        },
    )

    graph = build_graph(root)

    assert graph.edges["src.google.cloud", "google"]["kinds"] == ("import", "call")

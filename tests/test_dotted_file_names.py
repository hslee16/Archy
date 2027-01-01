"""A file whose name holds a dot is not a submodule (#1940)."""

from __future__ import annotations

from pathlib import Path

from archy.graph import build_graph


def test_a_dotted_file_name_takes_no_import(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/settings.py": "DEBUG = False\nlocal = None\n",
        "app/settings.local.py": "from app.settings import *\n",
        "app/main.py": "from app.settings import local\n",
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    graph = build_graph(tmp_path)

    assert list(graph.successors("app.main")) == ["app.settings"]
    # Still a node, and its own import is still read.
    assert list(graph.successors("app.settings%local")) == ["app.settings"]

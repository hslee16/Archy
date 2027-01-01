"""A file whose name holds a dot is not a submodule (#1940)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph
from archy.layers_config import load_config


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


def test_directory_names_and_a_leading_dot_are_left(tmp_path: Path) -> None:
    for name in ("app/__init__.py", "app/v1.2/__init__.py", "app/v1.2/.hidden.old.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")

    assert "app.v1.2..hidden%old" in build_graph(tmp_path).nodes


@pytest.mark.parametrize("pattern", ["app.settings%local", "run%local", "**.settings%local"])
def test_a_layer_pattern_can_name_the_file(tmp_path: Path, pattern: str) -> None:
    config = tmp_path / "archy.yaml"
    config.write_text(f'layers:\n  local: {{modules: ["{pattern}"]}}\n')

    (layer,) = load_config(config).layers

    assert layer.patterns == (pattern,)

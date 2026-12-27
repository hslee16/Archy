"""A bare import in an init-less directory is the sibling file, as pytest runs it (#1210)."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.graph import build_graph
from tests.graph_helpers import _mkpkg


def _project(root: Path, *, tests_is_package: bool = False) -> Path:
    app = _mkpkg(root / "src", "app")
    (app / "core.py").write_text("def f():\n    return 1\n")
    tests = root / "tests"
    tests.mkdir()
    if tests_is_package:
        (tests / "__init__.py").write_text("")
    (tests / "helpers.py").write_text("from app.core import f\n")
    (tests / "conftest.py").write_text("import pytest\n")
    (tests / "test_h.py").write_text("import helpers\n\ndef test_h():\n    assert helpers.f()\n")
    (tests / "test_f.py").write_text("from helpers import f\n\ndef test_f():\n    assert f()\n")
    (tests / "test_c.py").write_text("from conftest import pytest\n\ndef test_c():\n    pass\n")
    return root


def _affected(root: Path, changed: str) -> list[str]:
    result = CliRunner().invoke(main, ["affected", str(root), changed, "-q"])
    assert result.exit_code == 0, result.output
    return sorted(Path(line).name for line in result.output.splitlines() if line.endswith(".py"))


def test_a_bare_import_resolves_to_the_sibling_file(tmp_path: Path):
    edges = set(build_graph(_project(tmp_path)).edges)

    assert ("tests.test_h", "tests.helpers") in edges
    assert ("tests.test_c", "tests.conftest") in edges
    assert not {t for _, t in edges} & {"helpers", "conftest"}


def test_a_call_through_the_sibling_is_a_call_edge_to_it(tmp_path: Path):
    graph = build_graph(_project(tmp_path))

    # `helpers.f()` after `import helpers`, and `f()` after `from helpers import f`.
    assert "call" in graph.edges["tests.test_h", "tests.helpers"]["kinds"]
    assert "call" in graph.edges["tests.test_f", "tests.helpers"]["kinds"]


def test_editing_the_source_or_the_helper_selects_the_test_that_imports_it(tmp_path: Path):
    root = _project(tmp_path)

    assert "test_h.py" in _affected(root, "src/app/core.py")
    assert "test_h.py" in _affected(root, "tests/helpers.py")


def test_a_directory_that_is_a_package_keeps_the_bare_name_external(tmp_path: Path):
    """With `tests/__init__.py`, pytest puts the parent on `sys.path`, not `tests/`."""
    edges = set(build_graph(_project(tmp_path, tests_is_package=True)).edges)

    assert ("tests.test_h", "helpers") in edges
    assert ("tests.test_h", "tests.helpers") not in edges


def test_a_name_the_project_defines_keeps_its_meaning(tmp_path: Path):
    root = _project(tmp_path)
    _mkpkg(root / "src", "helpers")

    edges = set(build_graph(root).edges)

    assert ("tests.test_h", "helpers") in edges
    assert ("tests.test_h", "tests.helpers") not in edges


def test_a_dotted_path_that_already_names_a_project_module_is_not_reread(tmp_path: Path):
    """`from d.b import x` in init-less `d/` names `d.b`, even though `d/d.py` also exists."""
    _mkpkg(tmp_path, "app")  # a project root, so the bare directory is scanned too
    folder = tmp_path / "d"
    folder.mkdir()
    (folder / "d.py").write_text("")
    (folder / "b.py").write_text("x = 1\n")
    (folder / "a.py").write_text("from d.b import x\n")

    edges = set(build_graph(tmp_path).edges)

    assert ("d.a", "d.b") in edges
    assert ("d.a", "d.d.b") not in edges

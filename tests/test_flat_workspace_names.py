"""Same-named files outside every package get names from their paths (#1932)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.conventions import compute_module_view
from archy.graph import build_graph
from archy.graph_models import QualnameCollisionError
from archy.simulate_move import move_graph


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


def _importing_member(name: str) -> dict[str, str]:
    return {
        f"packages/{name}/{name}/__init__.py": "",
        f"packages/{name}/tests/helpers.py": "def make(): return 1\n",
        f"packages/{name}/tests/helpers_{name}.py": "",
        f"packages/{name}/tests/test_core.py": (
            f"from tests.helpers import make\nimport helpers_{name}\n"
        ),
        f"packages/{name}/tests/test_other.py": "from tests import helpers\n",
    }


def test_each_member_imports_its_own_tests(tmp_path: Path):
    _write(tmp_path, _importing_member("alpha") | _importing_member("beta"))

    graph = build_graph(tmp_path)

    for name in ("alpha", "beta"):
        home = f"packages.{name}.tests"
        # `helpers_<name>` clashes with nothing and is renamed with its tree.
        assert set(graph.successors(f"{home}.test_core")) == {
            f"{home}.helpers",
            f"{home}.helpers_{name}",
        }
        assert set(graph.successors(f"{home}.test_other")) == {f"{home}.helpers"}


def test_files_outside_the_tests_tree_mean_the_members_own_too(tmp_path: Path):
    files = _importing_member("alpha") | _importing_member("beta")
    for rel in ("conftest.py", "test_root.py", "checks/test_h.py"):
        files[f"packages/alpha/{rel}"] = "from tests.helpers import make\n"
    _write(tmp_path, files)

    graph = build_graph(tmp_path)

    helpers = "packages.alpha.tests.helpers"
    importers = set(graph.predecessors(helpers))
    top = {name for name in graph if name.endswith(("conftest", "test_root", "test_h"))}
    assert len(top) == 3
    assert top <= importers


def test_a_member_inside_another_keeps_its_own_tests(tmp_path: Path):
    files = _importing_member("alpha") | _importing_member("beta")
    for name in ("alpha", "beta"):
        files[f"packages/{name}/tests/shared/of_{name}.py"] = ""
    files["packages/alpha/sub/sub/__init__.py"] = ""
    files["packages/alpha/sub/tests/shared/inner.py"] = ""
    files["packages/alpha/sub/tests/test_inner.py"] = "from tests.shared import inner\n"
    _write(tmp_path, files)

    graph = build_graph(tmp_path)

    (test_inner,) = (name for name in graph if name.endswith("test_inner"))
    assert any(name.endswith("inner") for name in graph.successors(test_inner))


def test_simulate_moves_a_members_helper_cleanly(tmp_path: Path):
    _write(tmp_path, _importing_member("alpha") | _importing_member("beta"))
    move = ("packages.alpha.tests.helpers", "packages.alpha.tests.support")

    moved, (applied,) = move_graph(build_graph(tmp_path), [move], tmp_path)

    assert applied.unresolved == ()
    assert set(moved.predecessors(move[1])) == {
        "packages.alpha.tests.test_core",
        "packages.alpha.tests.test_other",
    }


def test_a_folder_with_its_own_tests_still_reaches_the_members(tmp_path: Path):
    files = _importing_member("alpha") | _importing_member("beta")
    files["packages/alpha/examples/tests/test_example.py"] = ""
    files["packages/alpha/examples/tests/test_use.py"] = "from tests.helpers import make\n"
    _write(tmp_path, files)

    graph = build_graph(tmp_path)

    (test_use,) = (name for name in graph if name.endswith("test_use"))
    assert set(graph.successors(test_use)) == {"packages.alpha.tests.helpers"}


def test_a_nested_folder_is_part_of_the_members_tree(tmp_path: Path):
    files = _importing_member("alpha") | _importing_member("beta")
    files["packages/alpha/tests/unit/test_deep.py"] = "from tests.helpers import make\n"
    _write(tmp_path, files)

    graph = build_graph(tmp_path)

    home = "packages.alpha.tests"
    assert set(graph.successors(f"{home}.unit.test_deep")) == {f"{home}.helpers"}


def test_conventions_agrees_about_who_imports_a_members_helper(tmp_path: Path):
    _write(tmp_path, _importing_member("alpha") | _importing_member("beta"))

    view = compute_module_view(tmp_path, "packages.alpha.tests.helpers", include_tests=True)

    assert view.imported_by == (
        "packages.alpha.tests.test_core",
        "packages.alpha.tests.test_other",
    )


def test_a_literal_import_reaches_the_members_own_tests(tmp_path: Path):
    loads = {"tests/test_load.py": 'import importlib\nimportlib.import_module("tests.helpers")\n'}
    files = _importing_member("alpha") | _importing_member("beta")
    files |= {f"packages/alpha/{rel}": text for rel, text in loads.items()}
    _write(tmp_path, files)

    graph = build_graph(tmp_path)

    home = "packages.alpha.tests"
    assert f"{home}.helpers" in set(graph.successors(f"{home}.test_load"))


def test_a_name_the_member_lacks_stays_the_roots(tmp_path: Path):
    files = _importing_member("alpha") | _importing_member("beta")
    files["tests/shared.py"] = ""
    files["packages/alpha/tests/test_shared.py"] = "import tests.shared\n"
    _write(tmp_path, files)

    graph = build_graph(tmp_path)

    assert set(graph.successors("packages.alpha.tests.test_shared")) == {"tests.shared"}


def test_a_member_without_a_clash_keeps_its_names(tmp_path: Path):
    files = _importing_member("alpha") | _importing_member("beta")
    files |= {"packages/gamma/gamma/__init__.py": "", "packages/gamma/tests/test_gamma.py": ""}
    _write(tmp_path, files)

    assert "tests.test_gamma" in build_graph(tmp_path)

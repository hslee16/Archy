"""A `.py` file symlink is one module, named for its place in the tree (#1575, #1576)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.conventions import compute_conventions, compute_module_view
from archy.graph import build_graph, discover_modules
from archy.headers import compute_headers
from archy.mcp_runs_git import run_duplicates
from archy.simulate_move import move_graph

_BODY = "def work():\n    return 1\n"


def _write(root: Path, name: str, text: str = "") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _link(path: Path, target: str) -> None:
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    _write(root, "pkg/__init__.py")
    return root


def test_a_link_to_a_file_outside_the_root_is_a_module_where_it_sits(project: Path):
    _write(project.parent, "shared/real.py", _BODY)
    _link(project / "pkg" / "linked.py", "../../shared/real.py")
    _write(project, "pkg/c.py", "from pkg import linked\n")

    g = build_graph(project)

    assert sorted(g) == ["pkg", "pkg.c", "pkg.linked"]
    assert list(g.successors("pkg.c")) == ["pkg.linked"]


def test_a_link_outside_the_root_is_kept_when_the_root_sits_under_a_skipped_name(
    tmp_path: Path,
):
    """`build` above the root is not part of the link's place in the tree."""
    root = tmp_path / "build" / "proj"
    _write(root, "pkg/__init__.py")
    _write(tmp_path, "shared/real.py", _BODY)
    _link(root / "pkg" / "linked.py", "../../../shared/real.py")

    assert "pkg.linked" in build_graph(root)


@pytest.mark.parametrize(
    "statement",
    [
        "from pkg import alias\n",
        "import pkg.alias\n",
        "from pkg.alias import work\n",
        "import importlib\nimportlib.import_module('pkg.alias')\n",
    ],
    ids=["from-package", "plain", "from-module", "literal"],
)
def test_a_link_to_a_scanned_file_resolves_to_that_module(project: Path, statement: str):
    _write(project, "pkg/b.py", _BODY)
    _link(project / "pkg" / "alias.py", "b.py")
    _write(project, "pkg/c.py", statement)

    g = build_graph(project)

    assert "pkg.alias" not in g
    assert g.has_edge("pkg.c", "pkg.b")
    assert not g.has_edge("pkg.c", "pkg")


def test_a_call_through_a_link_lands_on_the_module(project: Path):
    _write(project, "pkg/b.py", _BODY)
    _link(project / "pkg" / "alias.py", "b.py")
    _write(project, "pkg/c.py", "from pkg import alias\nalias.work()\n")

    g = build_graph(project)

    assert g["pkg.c"]["pkg.b"]["call_lines"] == (2,)


def test_a_module_importing_its_own_link_gets_no_loop(project: Path):
    _write(project, "pkg/b.py", "from pkg import alias\nalias.work()\n" + _BODY)
    _link(project / "pkg" / "alias.py", "b.py")

    assert not build_graph(project).has_edge("pkg.b", "pkg.b")


def test_the_file_is_counted_once_even_when_the_link_sorts_first(project: Path):
    _write(project, "pkg/real.py", _BODY)
    _link(project / "pkg" / "alias.py", "real.py")

    modules = {m.qualname: m.aliases for m in discover_modules(project)}

    assert modules == {"pkg": (), "pkg.real": ("pkg.alias",)}


def test_two_links_to_one_outside_file_are_one_module(project: Path):
    _write(project.parent, "shared/real.py", _BODY)
    _link(project / "pkg" / "two.py", "../../shared/real.py")
    _link(project / "pkg" / "one.py", "../../shared/real.py")
    _write(project, "pkg/c.py", "from pkg import two\n")

    g = build_graph(project)

    assert sorted(g) == ["pkg", "pkg.c", "pkg.one"]
    assert list(g.successors("pkg.c")) == ["pkg.one"]


def test_an_init_less_test_link_is_named_from_its_place(tmp_path: Path):
    """A `src/` layout leaves `tests/` under no package root, so the scan root names it."""
    root = tmp_path / "proj"
    _write(root, "src/pkg/__init__.py")
    _write(tmp_path, "shared/real.py", _BODY)
    (root / "tests").mkdir()
    _link(root / "tests" / "test_linked.py", "../../shared/real.py")

    assert "tests.test_linked" in build_graph(root)


def test_a_compiled_twin_of_a_link_adds_no_second_module(project: Path):
    _write(project, "pkg/b.py", _BODY)
    _link(project / "pkg" / "alias.py", "b.py")
    _write(project, "pkg/alias.so")

    assert [m.qualname for m in discover_modules(project)] == ["pkg", "pkg.b"]


def test_a_linked_init_keeps_its_package(project: Path):
    _write(project, "pkg/sub/_impl.py", "from .x import y\n")
    _link(project / "pkg" / "sub" / "__init__.py", "_impl.py")
    _write(project, "pkg/sub/x.py", "y = 1\n")

    modules = {m.qualname: m.aliases for m in discover_modules(project)}

    assert modules["pkg.sub"] == ("pkg.sub._impl",)
    assert build_graph(project).has_edge("pkg.sub", "pkg.sub.x")


def test_a_package_linked_to_another_packages_init_is_not_folded(project: Path):
    _write(project, "a/__init__.py", "from . import m\n")
    _write(project, "a/m.py")
    _write(project, "b/m.py")
    _link(project / "b" / "__init__.py", "../a/__init__.py")

    g = build_graph(project)

    assert g.has_edge("a", "a.m")
    assert g.has_edge("b", "b.m")


def test_a_target_python_cannot_import_leaves_the_link_its_name(project: Path):
    _write(project, "pkg/conf.example.py", _BODY)
    _link(project / "pkg" / "conf.py", "conf.example.py")
    _write(project, "pkg/c.py", "from pkg import conf\n")

    assert build_graph(project).has_edge("pkg.c", "pkg.conf")


@pytest.mark.parametrize("asked", ["pkg.real", "pkg.alias"])
def test_conventions_counts_an_import_through_a_link(project: Path, asked: str):
    _write(project, "pkg/real.py", _BODY)
    _link(project / "pkg" / "alias.py", "real.py")
    _write(project, "pkg/c.py", "from pkg.alias import work\n")

    view = compute_module_view(project, asked)

    assert view.module == "pkg.real"
    assert view.imported_by == ("pkg.c",)


@pytest.mark.parametrize("statement", ["from pkg import alias\n", "import pkg.alias\n"])
def test_moving_a_package_carries_its_links(project: Path, statement: str):
    _write(project, "pkg/real.py", _BODY)
    _link(project / "pkg" / "alias.py", "real.py")
    _write(project, "user.py", "")
    _write(project, "app/__init__.py")
    _write(project, "app/user.py", statement)

    g, (move,) = move_graph(build_graph(project), [("pkg", "lib")], project)

    assert move.unresolved == ()
    assert g.has_edge("app.user", "lib.real")


def test_no_header_is_derived_through_a_linked_stub(project: Path):
    _write(project.parent, "outside/s.pyi", "def s(): ...\n")
    _link(project / "pkg" / "s.pyi", "../../outside/s.pyi")
    _write(project, "pkg/b.py", _BODY)

    modules = discover_modules(project)
    headers = compute_headers(compute_conventions(project), project, modules)

    assert [header.module for header in headers] == ["pkg.b"]


def test_a_console_script_naming_a_link_still_marks_the_module(project: Path):
    _write(project, "pkg/b.py", _BODY)
    _link(project / "pkg" / "alias.py", "b.py")
    _write(project, "pyproject.toml", '[project.scripts]\nz = "pkg.alias:work"\n')

    assert "pkg.b" in build_graph(project).graph["entrypoints"]


def test_a_test_link_to_a_file_elsewhere_in_the_project_is_still_a_test(project: Path):
    _write(project, "data/real.txt", "from pkg import b\n")
    _write(project, "pkg/b.py", _BODY)
    (project / "tests").mkdir()
    _link(project / "tests" / "test_linked.py", "../data/real.txt")

    args = ["affected", str(project), str(project / "pkg" / "b.py")]
    out = CliRunner().invoke(main, args).stdout

    assert "# 1 test(s)" in out


def test_a_link_is_reported_at_its_own_path(project: Path):
    _write(project.parent, "shared/real.py", _BODY)
    _link(project / "pkg" / "linked.py", "../../shared/real.py")

    assert build_graph(project).graph["relative_paths"]["pkg.linked"] == "pkg/linked.py"


def _affected(project: Path, changed: str) -> str:
    args = ["affected", str(project), str(project / changed)]
    return CliRunner().invoke(main, args).stdout


def test_a_conftest_selects_a_linked_test_beside_it(project: Path):
    _write(project.parent, "shared/test_shared.py", "from pkg import b\n")
    _write(project, "pkg/b.py", _BODY)
    _write(project, "tests/conftest.py")
    _link(project / "tests" / "test_shared.py", "../../shared/test_shared.py")

    assert "tests.test_shared" in _affected(project, "tests/conftest.py")


def test_a_linked_conftest_serves_the_tests_where_it_sits(project: Path):
    _write(project.parent, "shared/conftest.py")
    _write(project, "tests/test_local.py")
    _link(project / "tests" / "conftest.py", "../../shared/conftest.py")

    out = _affected(project, "tests/conftest.py")

    assert "tests.test_local" in out
    assert "whole suite is selected" in out


def _commit(repo: Path, message: str) -> None:
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", message], check=True)


def test_copies_behind_a_link_are_demoted_like_real_files(tmp_path: Path):
    """Git names a changed file by the link's target, so co-change has to as well."""
    body = "def work(items, k):\n    out = []\n    for i in items:\n"
    body += "        out.append(i * k if i > k else i + k)\n    return out\n"
    root = tmp_path / "app"
    _write(root, "pkg/__init__.py")
    _write(root, "shared/s.py", body)
    _write(root, "pkg/t.py", body)
    _link(root / "pkg" / "s.py", "../shared/s.py")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _commit(tmp_path, "start")
    for name in ("app/shared/s.py", "app/pkg/t.py"):
        for n in range(8):
            (tmp_path / name).write_text(body + f"# {n}\n")
            _commit(tmp_path, f"{name} {n}")

    out = CliRunner().invoke(main, ["duplicates", str(root), "--min-nodes", "5"]).stdout

    assert "independent" in out
    mcp = run_duplicates(
        root, min_nodes=5, response_format="full", top_n=10, members=2
    ).model_dump()
    assert [row["variant_reason"] for row in mcp["variants"]] == ["independent"]


def test_headers_are_never_derived_for_a_file_outside_the_project(project: Path):
    """`--write` edits the files headers name."""
    _write(project.parent, "shared/real.py", _BODY)
    _link(project / "pkg" / "linked.py", "../../shared/real.py")
    _write(project, "pkg/b.py", _BODY)

    modules = discover_modules(project)
    headers = compute_headers(compute_conventions(project), project, modules)

    assert [header.module for header in headers] == ["pkg.b"]

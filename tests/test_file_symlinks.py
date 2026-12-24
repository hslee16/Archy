"""A `.py` file symlink is one module, named for its place in the tree (#1575, #1576)."""

from pathlib import Path

import pytest

from archy.conventions import compute_conventions
from archy.graph import build_graph, discover_modules
from archy.headers import compute_headers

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


def test_headers_are_never_derived_for_a_file_outside_the_project(project: Path):
    """`--write` edits the files headers name."""
    _write(project.parent, "shared/real.py", _BODY)
    _link(project / "pkg" / "linked.py", "../../shared/real.py")
    _write(project, "pkg/b.py", _BODY)

    modules = discover_modules(project)
    headers = compute_headers(compute_conventions(project), project, modules)

    assert [header.module for header in headers] == ["pkg.b"]

"""`simulate --move` and the uses of a module that no import statement shows
(#1798). Each expected edge and place is worked out by hand from the sources."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph, internal_subgraph
from archy.simulate_move import move_graph
from archy.simulate_uses import LOST_BINDING, PARENT_USE, UNREAD

BASE = {
    "pkg/__init__.py": "Y = 1\n",
    "pkg/b.py": "X = 1\n",
    "pkg/c.py": "",
    "app/__init__.py": "",
}


def _moved(root: Path, files: dict[str, str], move: tuple[str, str] = ("pkg.b", "zz")):
    for name, body in {**BASE, **files}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    before = internal_subgraph(build_graph(root))
    full, [applied] = move_graph(before, [move], root)
    places = [(site.module, site.line, site.reason) for site in applied.unresolved]
    return before, internal_subgraph(full), places


@pytest.mark.parametrize(
    ("source", "kept"),
    [
        ("import pkg\n\nprint(pkg.b.X)\n", {"pkg"}),
        ("import pkg.c\n\nprint(pkg.b.X)\n", {"pkg.c"}),
        ("import pkg as p\n\nprint(p.b.X)\n", {"pkg"}),
        ("import app.other\nfrom app import near\nimport pkg\n\nnear.f(pkg.b)\n", {"pkg"}),
    ],
    ids=["parent", "sibling", "alias", "passed whole"],
)
def test_a_use_through_the_parent_is_listed_and_gets_the_edge_the_hand_edit_makes(
    tmp_path: Path, source: str, kept: set[str]
):
    """`pkg.b` is imported elsewhere, so `pkg.b.X` works with no import of it here.
    The graph before has no edge for the use; a real move makes one to `zz`."""
    files = {"app/one.py": source, "app/other.py": "import pkg.b\n", "app/near.py": ""}
    before, after, places = _moved(tmp_path, files)
    line = source.count("\n")
    assert "pkg.b" not in before.successors("app.one")
    assert places == [("app.one", line, PARENT_USE)]
    assert kept | {"zz"} <= set(after.successors("app.one"))


ELSEWHERE = {
    "from above": (
        {
            "top/__init__.py": "",
            "top/pkg/__init__.py": "",
            "top/pkg/b.py": "X = 1\n",
            "app/one.py": "from top import pkg\n\nprint(pkg.b.X)\n",
        },
        ("top.pkg.b", "zz"),
        "app.one",
    ),
    "from above, renamed": (
        {
            "top/__init__.py": "",
            "top/pkg/__init__.py": "",
            "top/pkg/b.py": "X = 1\n",
            "app/one.py": "from top import pkg as p\n\nprint(p.b.X)\n",
        },
        ("top.pkg.b", "zz"),
        "app.one",
    ),
    # Under a `src` package the module `src.lib.b` is imported as `lib.b`.
    "src layout": (
        {
            "src/__init__.py": "",
            "src/lib/__init__.py": "",
            "src/lib/b.py": "X = 1\n",
            "src/use.py": "import lib\n\nprint(lib.b.X)\n",
        },
        ("src.lib.b", "src.zz"),
        "src.use",
    ),
}


@pytest.mark.parametrize(("files", "move", "user"), ELSEWHERE.values(), ids=ELSEWHERE.keys())
def test_the_package_above_can_be_bound_by_a_from_import_or_under_a_src_root(
    tmp_path: Path, files: dict[str, str], move: tuple[str, str], user: str
):
    _, after, places = _moved(tmp_path, files, move)
    assert places == [(user, 3, PARENT_USE)]
    assert move[1] in after.successors(user)


def test_the_parent_read_through_the_import_of_the_moved_child_is_listed(tmp_path: Path):
    """`import pkg.b` binds `pkg`. Rewritten to `import zz` it no longer does, so
    `pkg.Y` needs an `import pkg` the move does not write."""
    _, after, places = _moved(tmp_path, {"app/three.py": "import pkg.b\n\nprint(pkg.Y)\n"})
    assert places == [("app.three", 3, LOST_BINDING)]
    assert set(after.successors("app.three")) == {"zz", "pkg"}


@pytest.mark.parametrize(
    ("source", "move"),
    [
        ("import pkg.b\n\nprint(pkg.b.X)\n", ("pkg.b", "zz")),
        ("import pkg.b\nimport pkg.c\n\nprint(pkg.Y, pkg.b.X)\n", ("pkg.b", "zz")),
        ("import pkg.b\n\nprint(pkg.Y)\n", ("pkg.b", "pkg.z")),
        ("import pkg.b\n\nprint(pkg.Y)\n", ("pkg", "zz")),
        ("from pkg import b\n\nprint(b.X)\n", ("pkg.b", "zz")),
        ("import pkg\n\nprint(pkg.c, pkg.Y)\n", ("pkg.b", "zz")),
        ("import pkg.b as q\n\nprint(q.X)\n", ("pkg.b", "zz")),
        ("import os\n\nprint(os.path.sep)\n", ("pkg.b", "zz")),
    ],
    ids=[
        "own import",
        "sibling keeps name",
        "same parent",
        "parent moves",
        "from",
        "others",
        "as",
        "external",
    ],
)
def test_a_use_the_rewritten_imports_cover_is_no_place(tmp_path: Path, source: str, move):
    _, _, places = _moved(tmp_path, {"app/fine.py": source}, move)
    assert places == []


def test_one_line_is_one_place_and_two_lines_are_two(tmp_path: Path):
    source = "import pkg\n\nprint(pkg.b.X, pkg.b.X)\n\n\ndef f():\n    return pkg.b\n"
    _, _, places = _moved(tmp_path, {"app/one.py": source})
    assert places == [("app.one", 3, PARENT_USE), ("app.one", 7, PARENT_USE)]


def test_a_file_the_reader_cannot_parse_is_said_and_not_passed_as_clean(tmp_path: Path):
    """Imports are read by a parser that survives a syntax error; the uses are not."""
    source = "import pkg\n\nprint(pkg.b.X\n"
    _, _, places = _moved(tmp_path, {"app/one.py": source})
    assert places == [("app.one", 0, UNREAD)]


def test_the_second_of_two_moves_still_reads_the_files_where_they_are(tmp_path: Path):
    files = {"app/one.py": "import pkg\n\nprint(pkg.b.X)\n"}
    for name, body in {**BASE, **files}.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    before = internal_subgraph(build_graph(tmp_path))
    _, [first, second] = move_graph(before, [("app.one", "app.uno"), ("pkg.b", "zz")], tmp_path)
    assert first.unresolved == ()
    assert [(s.module, s.line, s.reason) for s in second.unresolved] == [("app.uno", 3, PARENT_USE)]

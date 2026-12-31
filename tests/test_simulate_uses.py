"""`simulate --move` and the uses of a module that no import statement shows
(#1798). Each expected edge and place is worked out by hand from the sources."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph, internal_subgraph
from archy.simulate_move import move_graph
from archy.simulate_rewrite import Rename
from archy.simulate_uses import LOST_BINDING, PARENT_USE, UNREAD, Binding, Uses, unshown_uses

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


def _two_moves(root: Path, files: dict[str, str], *moves: tuple[str, str]):
    for name, body in {**BASE, **files}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    before = internal_subgraph(build_graph(root))
    full, applied = move_graph(before, list(moves), root)
    places = [[(s.module, s.line, s.reason) for s in move.unresolved] for move in applied]
    return internal_subgraph(full), places


def test_the_second_of_two_moves_still_reads_the_files_where_they_are(tmp_path: Path):
    files = {"app/one.py": "import pkg\n\nprint(pkg.b.X)\n"}
    _, places = _two_moves(tmp_path, files, ("app.one", "app.uno"), ("pkg.b", "zz"))
    assert places == [[], [("app.uno", 3, PARENT_USE)]]


@pytest.mark.parametrize(
    ("source", "reason", "edge"),
    [
        ("import pkg\n\nprint(pkg.b.X)\n", PARENT_USE, "zz"),
        ("import pkg.c\n\nprint(pkg.b.X)\n", PARENT_USE, "zz"),
        ("import pkg.b\n\nprint(pkg.Y)\n", LOST_BINDING, "newpkg"),
    ],
    ids=["parent", "sibling", "lost"],
)
def test_a_name_the_first_move_renamed_is_still_read_as_the_text_spells_it(
    tmp_path: Path, source: str, reason: str, edge: str
):
    """The file says `pkg`, and after the first move that package is `newpkg`.
    The second move takes `newpkg.b`, which the text reaches as `pkg.b`."""
    files = {"app/one.py": source, "app/other.py": "import pkg.b\nimport pkg.c\n"}
    after, places = _two_moves(tmp_path, files, ("pkg", "newpkg"), ("newpkg.b", "zz"))
    assert places == [[], [("app.one", 3, reason)]]
    assert edge in after.successors("app.one")


def test_the_import_a_hand_edit_will_write_follows_a_later_move_and_is_not_a_statement(
    tmp_path: Path,
):
    """In a package `__init__`, where a rewritten import statement is itself a
    place. The use on line 2 is named once, by the move that found it."""
    files = {"app/__init__.py": "import pkg\nv = pkg.b.X\n"}
    after, places = _two_moves(tmp_path, files, ("pkg.b", "zz"), ("zz", "yy"))
    assert places == [[("app", 2, PARENT_USE)], []]
    assert {"pkg", "yy"} <= set(after.successors("app"))


def test_a_name_bound_twice_is_read_as_either(tmp_path: Path):
    source = "try:\n    import alt as m\nexcept ImportError:\n    import pkg as m\nprint(m.b.X)\n"
    _, _, places = _moved(tmp_path, {"alt/__init__.py": "", "app/one.py": source})
    assert places == [("app.one", 5, PARENT_USE)]


@pytest.mark.parametrize(
    ("source", "move", "line"),
    [
        ("import pkg.b\n\nprint(pkg.Y)\n", ("pkg.b", "pkgx"), 3),
        ("import pkg.b\n\nprint(pkg)\n", ("pkg.b", "zz"), 3),
        ("import pkg.sub.mod\n\nprint(pkg.Y)\n", ("pkg.sub", "other"), 3),
    ],
    ids=[
        "a target that only starts like the parent",
        "the bare name",
        "a module under a moved package",
    ],
)
def test_the_parent_is_lost_whenever_the_rewritten_import_stops_binding_it(
    tmp_path: Path, source: str, move: tuple[str, str], line: int
):
    files = {"pkg/sub/__init__.py": "", "pkg/sub/mod.py": "", "app/three.py": source}
    _, _, places = _moved(tmp_path, files, move)
    assert places == [("app.three", line, LOST_BINDING)]


def test_two_uses_on_one_line_are_one_place(tmp_path: Path):
    _, _, places = _moved(tmp_path, {"app/one.py": "import pkg\n\nprint(pkg.b.X, pkg.b.f)\n"})
    assert places == [("app.one", 3, PARENT_USE)]


def test_a_file_that_cannot_be_parsed_and_binds_nothing_near_the_move_is_not_listed(
    tmp_path: Path,
):
    _, _, places = _moved(tmp_path, {"app/one.py": "import os\n\nprint(os.sep\n"})
    assert places == []


@pytest.mark.parametrize("fault", [OSError("gone"), ValueError("cannot decode")])
def test_a_file_that_cannot_be_read_is_said(tmp_path: Path, monkeypatch, fault):
    def refuse(path, **_):
        raise fault

    monkeypatch.setattr("archy.simulate_move.read_source_text", refuse)
    _, _, places = _moved(tmp_path, {"app/one.py": "import pkg\n\nprint(pkg.b.X)\n"})
    assert places == [("app.one", 0, UNREAD)]


def test_a_null_byte_is_unread_and_a_warning_about_the_project_s_code_is_not_printed(
    tmp_path: Path, recwarn
):
    """`ast` raises ValueError on a null byte, and warns of `"\\d"`: neither is archy's."""
    odd = 'import pkg\n\nprint(pkg.b.X, "\\d")\n'
    _, _, places = _moved(tmp_path, {"app/one.py": odd, "app/nul.py": "import pkg\nx = 1\x00\n"})
    assert ("app.one", 3, PARENT_USE) in places
    assert ("app.nul", 0, UNREAD) in places
    assert not [w for w in recwarn if issubclass(w.category, SyntaxWarning)]


@pytest.mark.parametrize("fault", [ValueError("null bytes"), RecursionError("too deep")])
def test_every_way_the_reader_gives_up_is_unread(tmp_path: Path, monkeypatch, fault):
    """Before Python 3.12 a null byte is a ValueError, and deep nesting overflows."""

    def refuse(text):
        raise fault

    monkeypatch.setattr("archy.simulate_uses.ast.parse", refuse)
    _, _, places = _moved(tmp_path, {"app/one.py": "import pkg\n\nprint(pkg.b.X)\n"})
    assert places == [("app.one", 0, UNREAD)]


SUB = {"pkg/sub/__init__.py": "", "pkg/sub/b.py": "X = 1\n", "app/other.py": "import pkg.sub.b\n"}

CHAINS = {
    # `pkg.sub` is `other` by the second move, and `pkg.sub.b` is what it takes.
    "under a package moved first": (
        "import pkg.sub\n\nprint(pkg.sub.b.X)\n",
        [("pkg.sub", "other"), ("other.b", "zz")],
        [[], [("app.one", 3, PARENT_USE)]],
        "zz",
    ),
    # The hand edit of the first move wrote `import pkg.sub.d`; the second rewrites it.
    "a move inside a package that then moves": (
        "import pkg\n\nprint(pkg.sub.b.X)\n",
        [("pkg.sub.b", "pkg.sub.d"), ("pkg.sub", "other")],
        [[("app.one", 3, PARENT_USE)], []],
        "other.d",
    ),
    "there and back": (
        "import pkg\n\nprint(pkg.sub.b.X)\n",
        [("pkg.sub.b", "zz"), ("zz", "pkg.sub.b")],
        [[("app.one", 3, PARENT_USE)], []],
        "pkg.sub.b",
    ),
    # Line 3 spells the module that left; only line 4 is the one now called `pkg.sub.b`.
    "a name used again": (
        "import pkg\n\nprint(pkg.sub.b.X)\nprint(pkg.c.X)\n",
        [("pkg.sub.b", "zz"), ("pkg.c", "pkg.sub.b")],
        [[("app.one", 3, PARENT_USE)], [("app.one", 4, PARENT_USE)]],
        "pkg.sub.b",
    ),
    # The second move rewrites `import other.b`, and the use follows that import.
    "its own import, under a package moved first": (
        "import pkg.sub\nimport pkg.sub.b\n\nprint(pkg.sub.b.X)\n",
        [("pkg.sub", "other"), ("other.b", "zz")],
        [[], []],
        "zz",
    ),
    "two places from two moves, then the first module moves again": (
        "import pkg\n\nprint(pkg.sub.b.X)\nprint(pkg.c.X)\n",
        [("pkg.sub.b", "pkg.d"), ("pkg.c", "yy"), ("pkg.d", "ww")],
        [[("app.one", 3, PARENT_USE)], [("app.one", 4, PARENT_USE)], []],
        "ww",
    ),
    "the user moves, then the module moves again": (
        "import pkg\n\nprint(pkg.sub.b.X)\n",
        [("pkg.sub.b", "pkg.d"), ("app.one", "app.uno"), ("pkg.d", "yy")],
        [[("app.one", 3, PARENT_USE)], [], []],
        "yy",
    ),
    "the user moves after its place was found": (
        "import pkg\n\nprint(pkg.sub.b.X)\n",
        [("pkg.sub.b", "zz"), ("app.one", "app.uno")],
        [[("app.one", 3, PARENT_USE)], []],
        "zz",
    ),
}


@pytest.mark.parametrize("case", CHAINS.values(), ids=CHAINS.keys())
def test_a_dotted_name_means_what_the_moves_before_have_made_it(tmp_path: Path, case: tuple):
    """The text never changes, so each name is read as written and carried
    through the moves already made. A place is named once, by the move that
    found it, and the import its hand edit writes follows the later moves."""
    source, moves, listed, edge = case
    after, places = _two_moves(tmp_path, {**SUB, "app/one.py": source}, *moves)
    user = "app.uno" if ("app.one", "app.uno") in moves else "app.one"
    assert places == listed
    assert edge in after.successors(user)


def test_a_lost_parent_is_named_once_however_far_the_child_then_moves(tmp_path: Path):
    files = {"app/three.py": "import pkg.b\n\nprint(pkg.Y)\n"}
    after, places = _two_moves(tmp_path, files, ("pkg.b", "zz"), ("zz", "yy"))
    assert places == [[("app.three", 3, LOST_BINDING)], []]
    assert set(after.successors("app.three")) == {"yy", "pkg"}


def test_an_import_of_the_moved_module_beside_one_of_its_parent_covers_the_use(tmp_path: Path):
    """`import pkg` and `import pkg.b` both bind `pkg`; the second is rewritten."""
    _, _, places = _moved(tmp_path, {"app/one.py": "import pkg\nimport pkg.b\n\nprint(pkg.b.X)\n"})
    assert places == []


def test_a_relative_import_is_read_from_where_the_file_first_was(tmp_path: Path):
    """`from . import sub` in `pkg/d.py` binds `pkg.sub`, wherever `pkg.d` has gone."""
    files = {**SUB, "other/__init__.py": "", "pkg/d.py": "from . import sub\n\nprint(sub.b.X)\n"}
    after, places = _two_moves(tmp_path, files, ("pkg.d", "other.d"), ("pkg.sub.b", "zz"))
    assert places[1] == [("other.d", 3, PARENT_USE)]
    assert "zz" in after.successors("other.d")


def test_a_moved_file_that_cannot_be_read_is_named_as_it_is_now_called(tmp_path: Path, monkeypatch):
    def refuse(path, **_):
        raise OSError("gone")

    monkeypatch.setattr("archy.simulate_move.read_source_text", refuse)
    files = {"app/one.py": "import pkg\n\nprint(pkg.b.X)\n"}
    _, places = _two_moves(tmp_path, files, ("app.one", "app.uno"), ("pkg.b", "zz"))
    assert places[1] == [("app.uno", 0, UNREAD)]


def test_one_line_adds_one_import_of_a_module():
    uses = Uses(
        rename=Rename(source="pkg.b", target="zz"),
        bindings=(Binding(local="pkg", module="pkg"), Binding(local="p", module="pkg")),
    )
    found = unshown_uses(uses, "app.one", "print(pkg.b, p.b)\nprint(pkg.b)\n")
    assert [(ref.module, ref.line) for ref in found.imports] == [("zz", 1), ("zz", 2)]


LOST = {
    # `import pkg.b` stopped binding `pkg` at the first move; the second takes the last.
    "the two imports that bound the parent go in two moves": (
        "import pkg.b\nimport pkg.c\n\nprint(pkg.Y)\n",
        [("pkg.b", "zz"), ("pkg.c", "yy")],
        [[], [("app.three", 4, LOST_BINDING)]],
        {"zz", "yy", "pkg"},
    ),
    "and the package they went to then moves": (
        "import pkg.b\nimport pkg.c\n\nprint(pkg.Y)\n",
        [("pkg.b", "zz.b"), ("pkg.c", "zz.c"), ("zz", "yy")],
        [[], [("app.three", 4, LOST_BINDING)], []],
        {"yy.b", "yy.c", "pkg"},
    ),
    # The first hand edit wrote `import pkg`, so `pkg.c.Z` is then a use through
    # the parent; the second wrote `import pkg.d`, which the third move rewrites.
    "the name given back reaches a module that moves next": (
        "import pkg.b\n\nprint(pkg.c.Z)\n",
        [("pkg.b", "zz"), ("pkg.c", "pkg.d"), ("pkg.d", "ww")],
        [[("app.three", 3, LOST_BINDING)], [("app.three", 3, PARENT_USE)], []],
        {"zz", "ww", "pkg"},
    ),
}


@pytest.mark.parametrize("case", LOST.values(), ids=LOST.keys())
def test_a_parent_name_is_bound_by_what_the_moves_before_have_left(tmp_path: Path, case: tuple):
    source, moves, listed, edges = case
    after, places = _two_moves(tmp_path, {"app/three.py": source}, *moves)
    assert places == listed
    assert set(after.successors("app.three")) == edges

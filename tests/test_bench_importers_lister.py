"""The prototype lister of the importers-by-name study (#1722), and the `grep` it is
scored against: both on small trees whose answer is worked out by hand."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

il = importlib.import_module("importers_lister")

MODULE = "def keep():\n    return 1\n\n\ndef gone():\n    return keep()\n"
TARGET = il.Target("src/pkg/mod.py", "pkg.mod", "gone", 5)


def places(at: dict[str, str] | None = None, **files: str) -> dict[str, list[tuple[int, str, str]]]:
    """What the lister says of `gone` in `pkg.mod`, by file. `tests__t="..."` is
    the file `tests/t.py`; `at` gives files by their path."""
    sources = {"src/pkg/__init__.py": "", "src/pkg/mod.py": MODULE}
    sources |= {name.replace("__", "/") + ".py": text for name, text in files.items()}
    sources |= at or {}
    found: dict[str, list[tuple[int, str, str]]] = {}
    for place in il.listed(sources, TARGET):
        found.setdefault(place.path, []).append((place.line, place.how, place.sure))
    return found


# --- names and statements ------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/archy/install/runner.py", "archy.install.runner"),
        ("src/archy/__init__.py", "archy"),
        ("src/archy/install/__init__.py", "archy.install"),
        ("tests/test_x.py", "tests.test_x"),
        ("bench/tool.py", "bench.tool"),
    ],
)
def test_a_file_is_named_as_python_would_import_it(path, expected):
    assert il.module_of(path) == expected


STATEMENTS = """\
import os

@decorate(
    "one",
)
def f(
    a,
):
    with thing(
        a,
    ):
        call(
            a,
        )
    # a comment
    return a
"""


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (1, 1),
        (3, 3),
        (4, 3),
        (6, 3),
        (7, 3),
        (9, 9),
        (10, 9),
        (12, 12),
        (13, 12),
        (14, 12),
        (15, 3),
        (16, 16),
        (2, 2),
    ],
)
def test_a_line_belongs_to_the_narrowest_statement_that_holds_it(line, expected):
    """A decorated definition starts at its decorator. The header of a `with` is the
    `with`; a line of its body is the statement of the body. A comment inside a
    function belongs to the function, and a blank line between statements to none."""
    import ast

    assert il.statement(ast.parse(STATEMENTS), line) == expected


def test_a_file_that_does_not_parse_is_read_by_the_line():
    assert il.statement(None, 7) == 7


# --- what the lister finds -----------------------------------------------------------


def test_a_from_import_of_the_name_is_listed_and_a_use_of_it_afterwards_is_not():
    """The import is what breaks when the name moves; the call two lines down is
    repaired by repairing the import."""
    found = places(src__pkg__user="from pkg.mod import gone, keep\n\n\ngone()\n")
    assert found["src/pkg/user.py"] == [(1, "import", "certain")]


def test_a_from_import_of_another_name_of_the_module_is_not_listed():
    assert "src/pkg/user.py" not in places(src__pkg__user="from pkg.mod import keep\nkeep()\n")


def test_a_from_import_of_the_same_name_from_another_module_is_not_listed():
    found = places(
        src__pkg__other="def gone(): ...\n", src__pkg__user="from pkg.other import gone\n"
    )
    assert "src/pkg/user.py" not in found


@pytest.mark.parametrize(
    "source",
    [
        "from .mod import gone\n",
        "from . import mod\nmod.gone()\n",
    ],
)
def test_a_relative_import_is_resolved_from_the_importing_file(source):
    assert [line for line, _, _ in places(src__pkg__user=source)["src/pkg/user.py"]] in ([1], [2])


def test_a_relative_import_in_a_package_init_starts_from_the_package():
    found = places({"src/pkg/sub/__init__.py": "from ..mod import gone\n"})
    assert found["src/pkg/sub/__init__.py"] == [(1, "import", "certain")]


def test_a_relative_import_that_names_another_package_is_not_listed():
    """`from .mod import gone` inside `pkg.sub` is `pkg.sub.mod`."""
    found = places({"src/pkg/sub/__init__.py": ""}, src__pkg__sub__user="from .mod import gone\n")
    assert "src/pkg/sub/user.py" not in found


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ("import pkg.mod\n\npkg.mod.gone()\n", 3),
        ("import pkg.mod as m\n\nm.gone()\n", 3),
        ("from pkg import mod\n\nmod.gone()\n", 3),
        ("from pkg import mod as m\n\nx = [m.gone]\n", 3),
        ("import importlib\nm = importlib.import_module('pkg.mod')\nm.gone()\n", 3),
        ("from importlib import import_module\nm = import_module('pkg.mod')\nm.gone()\n", 3),
        ("def f():\n    import pkg.mod as m\n    return m.gone()\n", 3),
        ("from pkg import mod\n\nmod.gone.cache_clear()\n", 3),
    ],
)
def test_a_use_through_the_module_is_listed_however_the_module_was_bound(source, line):
    assert places(tests__t=source)["tests/t.py"] == [(line, "attribute", "certain")]


@pytest.mark.parametrize(
    "source",
    [
        "import pkg.mod\npkg.mod.keep()\n",
        "import pkg.other as m\nm.gone()\n",
        "from pkg import mod\nother.gone()\n",
        "import pkg.mod\npkg.mod.gone_too()\n",
        "import pkg\npkg.gone()\n",
    ],
)
def test_an_attribute_of_another_name_or_on_another_module_is_not_listed(source):
    assert "tests/t.py" not in places(tests__t=source, src__pkg__other="")


def test_a_use_inside_the_module_is_listed_and_the_definition_is_not():
    """Line 5 defines `gone`. Line 9 calls it and line 10 exports it."""
    module = MODULE + "\n\nX = gone()\n__all__ = ['gone', 'keep']\n"
    sources = {"src/pkg/mod.py": module}
    found = [(p.line, p.how, p.sure) for p in il.listed(sources, TARGET)]
    assert found == [(9, "own", "certain"), (10, "bare string", "likely")]


@pytest.mark.parametrize(
    "target",
    ["pkg.mod.gone", "pkg.mod.gone.method", "pkg.mod:gone"],
)
def test_a_string_that_is_the_dotted_path_of_the_name_is_listed_as_likely(target):
    source = f"def test(monkeypatch):\n    monkeypatch.setattr(\n        '{target}', 1\n    )\n"
    assert places(tests__t=source)["tests/t.py"] == [(2, "dotted string", "likely")]


@pytest.mark.parametrize(
    "target", ["pkg.mod.gone_too", "pkg.mod", "other.mod.gone", "xpkg.mod.gone"]
)
def test_a_string_that_is_another_dotted_path_is_not_listed(target):
    assert "tests/t.py" not in places(tests__t=f"PATCH = '{target}'\n")


def test_a_decorator_that_patches_the_name_is_listed_at_the_decorator():
    source = (
        "from unittest import mock\n\n\n@mock.patch('pkg.mod.gone')\ndef test(fake):\n    pass\n"
    )
    assert places(tests__t=source)["tests/t.py"] == [(4, "dotted string", "likely")]


@pytest.mark.parametrize(
    "call",
    [
        "monkeypatch.setattr(mod, 'gone', fake)",
        "monkeypatch.setattr(target=mod, name='gone', value=fake)",
        "getattr(mod, 'gone')",
    ],
)
def test_a_call_given_the_module_and_the_name_as_a_string_is_listed_as_likely(call):
    source = f"from pkg import mod\n\n\ndef test(monkeypatch, fake):\n    {call}\n"
    assert places(tests__t=source)["tests/t.py"] == [(5, "name string", "likely")]


def test_the_name_as_a_string_without_the_module_in_the_call_is_only_possible():
    """The file imports the module, so the string may be about it; nothing says so."""
    source = "from pkg import mod\n\nNAMES = ['gone']\n"
    assert places(tests__t=source)["tests/t.py"] == [(3, "bare string", "possible")]
    imports = "from pkg.mod import keep\n\nNAMES = ['gone']\n"
    assert places(tests__t=imports)["tests/t.py"] == [(3, "bare string", "possible")]


def test_an_import_from_the_module_is_remembered_past_a_later_import_of_another():
    source = "from pkg.mod import keep\nfrom os import path\n\nNAMES = ['gone']\n"
    assert places(tests__t=source)["tests/t.py"] == [(4, "bare string", "possible")]


@pytest.mark.parametrize(
    "source",
    [
        "import os\n\nNAMES = ['gone']\nos.gone = 1\n",
        "from os import path\n\nNAMES = ['gone']\n",
    ],
)
def test_the_name_as_a_string_in_a_file_that_never_reaches_the_module_is_not_listed(source):
    assert "tests/t.py" not in places(tests__t=source)


def test_a_call_with_the_name_and_another_object_is_only_possible():
    """`setattr(other, 'gone', 1)` in a file that has the module: the call is not
    given the module, so it is no more than the bare string."""
    source = "from pkg import mod\n\nsetattr(other, 'gone', 1)\n"
    assert places(tests__t=source)["tests/t.py"] == [(3, "bare string", "possible")]


def test_a_call_with_the_module_and_another_name_is_not_listed():
    assert "tests/t.py" not in places(tests__t="from pkg import mod\n\nsetattr(mod, 'keep', 1)\n")


def test_a_statement_first_found_as_possible_is_raised_to_likely():
    """The bare name comes first in the list and the dotted path second."""
    source = "from pkg import mod\n\nNAMES = ['gone', 'pkg.mod.gone']\n"
    assert places(tests__t=source)["tests/t.py"] == [(3, "dotted string", "likely")]


def test_the_assignment_that_defines_a_name_is_not_listed_and_a_later_one_is():
    module = "LIMIT = 3\n\n\ndef f():\n    return LIMIT\n\n\nLIMIT = 4\n"
    target = il.Target("src/pkg/mod.py", "pkg.mod", "LIMIT", 1)
    found = [(p.line, p.how) for p in il.listed({"src/pkg/mod.py": module}, target)]
    assert found == [(5, "own"), (8, "own")]


def test_a_statement_reached_two_ways_is_listed_once_with_the_surest():
    source = "from pkg import mod\n\nmod.gone('gone')\n"
    assert places(tests__t=source)["tests/t.py"] == [(3, "attribute", "certain")]


def test_a_file_that_does_not_parse_is_skipped_and_the_rest_is_still_listed():
    found = places(
        tests__bad="from pkg.mod import gone\ndef broken(:\n", tests__t="from pkg.mod import gone\n"
    )
    assert sorted(found) == ["tests/t.py"]


# --- grep ----------------------------------------------------------------------------


def test_grep_gives_every_statement_with_the_name_as_a_word_but_the_definition():
    """A comment, a string, an import, a call and a longer name that only contains
    it. The definition in the module is left out; the call inside it is not."""
    sources = {
        "src/pkg/mod.py": MODULE + "\n\nX = gone()\n",
        "tests/t.py": "\n".join(
            [
                "from pkg.mod import (",
                "    gone,",
                ")",
                "# gone",
                "Y = 'gone'",
                "gone_too = gone()",
                "Z = begone",
                "",
            ]
        ),
        "tests/bad.py": "gone = (\n",
    }
    assert il.grepped(sources, TARGET) == [
        ("src/pkg/mod.py", 9),
        ("tests/bad.py", 1),
        ("tests/t.py", 1),
        ("tests/t.py", 4),
        ("tests/t.py", 5),
        ("tests/t.py", 6),
    ]


def test_grep_and_the_lister_name_a_statement_by_the_same_line():
    """A patch target on the third line of a call: both give the call's first line,
    so one can be scored against the other."""
    call = ["    monkeypatch.setattr(", "        'pkg.mod.gone',", "        1,", "    )", ""]
    sources = {"src/pkg/mod.py": MODULE, "tests/t.py": "\n".join(["def test(monkeypatch):", *call])}
    assert il.grepped(sources, TARGET) == [("tests/t.py", 2)]
    assert [(p.path, p.line) for p in il.listed(sources, TARGET)] == [("tests/t.py", 2)]

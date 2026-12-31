"""Tests for conventions: docs."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from archy.conventions import compute_conventions
from archy.conventions_docs import _doc_files
from tests.conventions_helpers import (
    _documented_project,
    _families,
    _nested_model_project,
    _new_project,
    _project,
)


def test_nested_model_names_do_not_form_naming_or_mirrored_surfaces(tmp_path: Path):
    report = compute_conventions(_nested_model_project(tmp_path))
    assert [(f.suffix, f.count) for f in _families(report)] == [("Model", 2)]
    assert report.surfaces == ()
    assert report.models.total_classes == 4


def test_helper_surfaces_still_count_nested_definitions(tmp_path: Path):
    # Functions nested in a registering function stay a family.
    root = _project(
        tmp_path,
        {
            "tools.py": (
                "def register(mcp):\n    def archy_score(): pass\n    def archy_check(): pass\n"
            )
        },
    )
    report = compute_conventions(root)
    assert ("helper", "archy", ("check", "score")) in [
        (s.kind, s.stem, s.surfaces) for s in report.surfaces
    ]


def test_mirrored_names_report_every_module_defining_them(tmp_path: Path):
    project = _project(
        tmp_path,
        {"a.py": "class Cycle: pass\n", "b.py": "class Cycle: pass\n"},
    )
    report = compute_conventions(project)
    mirrored = next(s for s in report.surfaces if s.kind == "mirrored" and s.stem == "Cycle")
    assert mirrored.surfaces == ("pkg.a", "pkg.b")
    assert mirrored.module == ""


def test_export_gap_reads_pep484_re_exports_when_there_is_no_dunder_all(tmp_path: Path):
    """`click` publishes its API with `from .x import Y as Y` and no `__all__`.
    Reading only `__all__` reports that such a package exports nothing."""
    root = _project(
        tmp_path,
        {
            "errors.py": (
                "class Base(Exception): pass\n"
                "class First(Base): pass\n"
                "class Second(Base): pass\n"
                "class Forgotten(Base): pass\n"
            ),
            "__init__.py": (
                "from .errors import Base as Base\n"
                "from .errors import First as First\n"
                "from .errors import Second as Second\n"
                # a plain import is an implementation detail, not a promise
                "from .errors import Forgotten\n"
            ),
        },
    )
    report = compute_conventions(root)
    gap = next(g for g in report.export_gaps if g.family == "Base")
    assert gap.missing == ("Forgotten",)


def test_doc_gap_finds_a_member_its_own_docs_do_not_name(tmp_path: Path):
    """`pytest` ships `PytestFDWarning` exported and with no `autoclass`
    entry -- the same half-wired defect as a missing re-export."""
    root = _documented_project(
        tmp_path,
        ".. autoexception:: Base\n.. autoexception:: First\n.. autoexception:: Second\n",
    )
    report = compute_conventions(root)
    gap = next(g for g in report.doc_gaps if g.family == "Base")
    assert gap.missing == ("Undocumented",)
    assert (gap.documented, gap.defined) == (3, 4)


def test_doc_gap_stays_silent_when_the_docs_are_complete(tmp_path: Path):
    root = _documented_project(
        tmp_path,
        ".. autoexception:: Base\n.. autoexception:: First\n"
        ".. autoexception:: Second\n.. autoexception:: Undocumented\n",
    )
    assert not compute_conventions(root).doc_gaps


def test_doc_gap_ignores_a_family_the_docs_barely_touch(tmp_path: Path):
    """One member mentioned in passing is not a promise to document the rest;
    reporting it would bury the real gaps."""
    root = _documented_project(tmp_path, "See ``First`` for details.\n")
    assert not compute_conventions(root).doc_gaps


def test_doc_gap_matches_a_slug_in_prose_but_not_a_bare_identifier(tmp_path: Path):
    """Strictness scales with ambiguity. `mypy` documents each of its 79 codes
    as `[arg-type]` in a section heading and six of them are ordinary English
    words, so both a hyphen rule and a bracket rule are needed; matching a bare
    CamelCase word in a sentence would call anything documented."""
    _project(
        tmp_path,
        {
            "codes.py": (
                "class ErrorCode:\n"
                "    def __init__(self, code): ...\n"
                'A = ErrorCode("arg-type")\n'
                'B = ErrorCode("override")\n'
                'C = ErrorCode("attr-defined")\n'
                'D = ErrorCode("no-untyped-call")\n'
            )
        },
    )
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "codes.rst").write_text(
        "Check argument types [arg-type]\n"
        "Check overrides [override]\n"
        "An attr-defined problem is reported when...\n"
        # no-untyped-call is named nowhere
    )
    report = compute_conventions(tmp_path)
    gap = next(g for g in report.doc_gaps if g.family == "ErrorCode(...)")
    assert gap.missing == ("no-untyped-call",)


def test_doc_gap_does_not_report_private_members(tmp_path: Path):
    """A project is entitled to leave `_PydanticGeneralMetadata` out on purpose."""
    _project(
        tmp_path,
        {
            "m.py": (
                "class Base: pass\nclass First(Base): pass\n"
                "class Second(Base): pass\nclass _Private(Base): pass\n"
            )
        },
    )
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "api.md").write_text("`Base` `First` `Second`\n")
    assert not compute_conventions(tmp_path).doc_gaps


def test_consumer_family_crosses_modules_that_share_no_name_stem(tmp_path: Path):
    """The CLI renders a result through `_x_to_text` / `_x_to_json`, which share
    a stem; the MCP surface renders the same result through a handler that
    shares nothing with them. What the three have in common is the symbol they
    consume, so a stem-keyed census can only ever find two of them."""
    root = _new_project(
        tmp_path,
        {
            "layers.py": "def find_violations():\n    return []\n",
            "cli.py": (
                "from pkg.layers import find_violations\n"
                "def _violations_to_text(v): ...\n"
                "def _violations_to_json(v): ...\n"
            ),
            "mcp.py": "from pkg.layers import find_violations\ndef _run_check(): ...\n",
        },
    )
    report = compute_conventions(root)
    fam = next(s for s in report.surfaces if s.kind == "consumer" and s.stem == "find_violations")
    assert set(fam.surfaces) == {"pkg.cli", "pkg.mcp"}
    # and the stem-keyed family still finds the CLI pair, which is the half a
    # consumer family does not replace
    helper = next(s for s in report.surfaces if s.kind == "helper" and s.stem == "_violations_to")
    assert set(helper.surfaces) == {"json", "text"}


def test_consumer_family_reads_the_module_an_import_names(tmp_path: Path):
    """Keying on the bare name and taking the first definition reported the
    wrong home: importers of `pkg.b.foo` were listed as consuming `pkg.a`,
    pointing an agent at a module it must not edit. This repository carries
    seven such collisions, `_load_graph` and `_score_to_dict` among them."""
    root = _new_project(
        tmp_path,
        {
            "a.py": "def foo(): return 1\n",
            "b.py": "def foo(): return 2\n",
            "c.py": "from pkg.b import foo\n",
            "d.py": "from pkg.b import foo\n",
        },
    )
    fam = next(s for s in compute_conventions(root).surfaces if s.kind == "consumer")
    assert fam.stem == "foo"
    assert fam.module == "pkg.b"
    assert set(fam.surfaces) == {"pkg.c", "pkg.d"}


def test_consumer_family_reads_the_module_a_relative_import_names(tmp_path: Path):
    """A relative import says which module it reached once it is resolved, so a
    name two modules define is no longer left out (it was, while the relative
    form went unread; #1858)."""
    root = _new_project(
        tmp_path,
        {
            "a.py": "def foo(): return 1\n",
            "b.py": "def foo(): return 2\n",
            "c.py": "from .b import foo\n",
            "d.py": "from .b import foo\n",
        },
    )
    [fam] = [s for s in compute_conventions(root).surfaces if s.kind == "consumer"]
    assert (fam.stem, fam.module, set(fam.surfaces)) == ("foo", "pkg.b", {"pkg.c", "pkg.d"})


OUTSIDE = {
    "the standard library": "from os import walk\n",
    "a third-party package": "from somewhere.else import walk\n",
    "a project module that got it from outside": "from pkg.shim import walk\n",
}


@pytest.mark.parametrize("statement", OUTSIDE.values(), ids=OUTSIDE.keys())
def test_an_import_of_the_same_name_from_elsewhere_is_no_consumer(tmp_path: Path, statement: str):
    """`walk` is defined once in the project, and neither importer imports it from
    there. Matching on the name alone made them a co-update set of `pkg.tree`, and
    `--emit-headers` wrote that into the module (#1858)."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "shim.py": "from os import walk\n",
        "a.py": statement + "def use_a():\n    return walk\n",
        "b.py": statement + "def use_b():\n    return walk\n",
    }
    root = _new_project(tmp_path, files)

    report = compute_conventions(root)

    assert not [s for s in report.surfaces if s.kind == "consumer"]


REACHES = {
    "by its module": "from pkg.tree import walk\n",
    "relatively": "from .tree import walk\n",
    "through a module that passes it on": "from pkg.again import walk\n",
    "through the package": "from pkg import walk\n",
}


@pytest.mark.parametrize("statement", REACHES.values(), ids=REACHES.keys())
def test_an_import_that_reaches_the_definition_is_a_consumer(tmp_path: Path, statement: str):
    """The control for the test above, and a re-export followed to its source."""
    files = {
        "__init__.py": "from .again import walk\n",
        # Imports its own definition back, which makes it no consumer of itself.
        "tree.py": "def walk(node):\n    return node\nfrom pkg.tree import walk\n",
        "again.py": "from pkg.tree import walk\n",
        # `pkg.pkg`, beside the importers: `from pkg import walk` still means the package.
        "pkg.py": "X = 1\n",
        "a.py": statement + "def use_a():\n    return walk\n",
        "b.py": statement + "def use_b():\n    return walk\n",
    }
    root = _new_project(tmp_path, files)

    [fam] = [s for s in compute_conventions(root).surfaces if s.kind == "consumer"]

    assert (fam.stem, fam.module) == ("walk", "pkg.tree")
    assert {"pkg.a", "pkg.b"} <= set(fam.surfaces)
    assert "pkg.tree" not in fam.surfaces


def test_a_reexport_under_another_name_is_not_followed(tmp_path: Path):
    """`pkg.again` binds `stroll`, not `walk`, so `from pkg.again import walk` is not
    led to `pkg.tree`. With two definitions of `walk` nothing else names a home."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "again.py": "from pkg.tree import walk as stroll\n",
        "a.py": "from pkg.again import walk\n",
        "b.py": "from pkg.again import walk\n",
    }

    report = compute_conventions(_new_project(tmp_path, files))

    assert not [s for s in report.surfaces if s.kind == "consumer"]


def _scripts(tmp_path: Path, files: dict[str, str]) -> Path:
    """A directory of scripts: no `__init__.py`, so each file imports its neighbours
    by their bare names. The package beside it is what makes the scan read the tree."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "tools").mkdir()
    for name, text in files.items():
        (tmp_path / "tools" / name).write_text(text)
    return tmp_path


def _consumer_families(root: Path) -> list[tuple[str, str, set[str]]]:
    surfaces = compute_conventions(root).surfaces
    return [(s.stem, s.module, set(s.surfaces)) for s in surfaces if s.kind == "consumer"]


def test_a_script_importing_the_file_beside_it_is_a_consumer(tmp_path: Path):
    """A script run from its own directory imports its sibling by the bare name."""
    files = {
        "_helpers.py": "def walk(node):\n    return node\n",
        "a.py": "from _helpers import walk\n",
        "b.py": "from _helpers import walk\n",
    }

    assert _consumer_families(_scripts(tmp_path, files)) == [
        ("walk", "tools._helpers", {"tools.a", "tools.b"})
    ]


def test_a_script_reexport_is_followed_to_the_file_beside_it(tmp_path: Path):
    """`bush.py` defines `walk` too, so only following `shim`'s bare import names a home."""
    files = {
        "_helpers.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "shim.py": "from _helpers import walk\n",
        "a.py": "from shim import walk\n",
        "b.py": "from shim import walk\n",
    }

    assert _consumer_families(_scripts(tmp_path, files)) == [
        ("walk", "tools._helpers", {"tools.a", "tools.b", "tools.shim"})
    ]


def test_a_bare_name_that_ends_one_module_is_that_module(tmp_path: Path):
    """A test that puts `tools/` on `sys.path` imports its files bare from another
    directory. `tools.bush` defines `walk` too, so the name alone settles nothing."""
    files = {
        "_helpers.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
    }
    root = _scripts(tmp_path, files)
    (root / "pkg" / "a.py").write_text("from _helpers import walk\n")
    (root / "pkg" / "b.py").write_text("from tools._helpers import walk\n")

    assert _consumer_families(root) == [("walk", "tools._helpers", {"pkg.a", "pkg.b"})]


def test_a_bare_dotted_name_that_ends_one_module_is_that_module(tmp_path: Path):
    """`from app.core import helper` where the tree holds `pkg/app/core.py`."""
    files = {
        "app/__init__.py": "",
        "app/core.py": "def helper():\n    return 1\n",
        "other.py": "def helper():\n    return 2\n",
        # Not beside `app`, so only the dotted tail can find it.
        "sub/__init__.py": "",
        "sub/a.py": "from app.core import helper\n",
        "sub/b.py": "from app.core import helper\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == [
        ("helper", "pkg.app.core", {"pkg.sub.a", "pkg.sub.b"})
    ]


def test_the_file_beside_a_script_wins_over_another_of_the_same_name(tmp_path: Path):
    """Two `_helpers.py` in the tree: the name ends both, and the one beside the
    importers is the one a script gets."""
    files = {
        "_helpers.py": "def walk(node):\n    return node\n",
        "a.py": "from _helpers import walk\n",
        "b.py": "from _helpers import walk\n",
    }
    root = _scripts(tmp_path, files)
    (root / "pkg" / "_helpers.py").write_text("def walk(node):\n    return None\n")

    assert _consumer_families(root) == [("walk", "tools._helpers", {"tools.a", "tools.b"})]


def test_a_module_named_in_full_is_itself_whatever_sits_beside_the_importer(tmp_path: Path):
    """`from pkg import walk` inside `pkg` is the package, not `pkg/pkg.py`."""
    files = {
        "__init__.py": "def walk(node):\n    return node\n",
        "pkg.py": "def walk(node):\n    return None\n",
        "a.py": "from pkg import walk\n",
        "b.py": "from pkg import walk\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == [
        ("walk", "pkg", {"pkg.a", "pkg.b"})
    ]


def test_a_bare_name_that_ends_two_modules_is_neither(tmp_path: Path):
    files = {
        "x/__init__.py": "",
        "x/core.py": "def helper():\n    return 1\n",
        "y/__init__.py": "",
        "y/core.py": "def helper():\n    return 2\n",
        "a.py": "from core import helper\n",
        "b.py": "from core import helper\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == []


def test_a_standard_library_name_is_never_a_file_of_the_project(tmp_path: Path):
    """Not beside a script either: `tools/json.py` is the only module ending in `json`
    and sits beside the importers, and `from json import dumps` is still the standard
    library's. The control imports it by a name only the project has."""
    files = {
        "json.py": "def dumps(value):\n    return value\n",
        "mine.py": "def dumps(value):\n    return value\n",
        "a.py": "from json import dumps\n",
        "b.py": "from json import dumps\n",
        "c.py": "from mine import dumps\n",
        "d.py": "from mine import dumps\n",
    }

    assert _consumer_families(_scripts(tmp_path, files)) == [
        ("dumps", "tools.mine", {"tools.c", "tools.d"})
    ]


IN_A_PACKAGE = {
    "a module": ("a.py", "b.py"),
    # A package's own name is not the directory its `__init__` sits in.
    "a package": ("s1/__init__.py", "s2/__init__.py"),
}


@pytest.mark.parametrize("importers", IN_A_PACKAGE.values(), ids=IN_A_PACKAGE.keys())
def test_a_bare_import_inside_a_package_is_not_the_file_beside_it(
    tmp_path: Path, importers: tuple[str, str]
):
    """`from json import dumps` in a package module means the top-level `json`, even
    with a `json.py` beside it. The control shows the same files are a family when
    the import does name the sibling."""
    files = {"json.py": "def dumps(value):\n    return value\n"}
    bare = files | dict.fromkeys(importers, "from json import dumps\n")
    named = files | dict.fromkeys(importers, "from pkg.json import dumps\n")
    (tmp_path / "bare").mkdir()
    (tmp_path / "named").mkdir()

    assert _consumer_families(_new_project(tmp_path / "bare", bare)) == []
    [(stem, home, _)] = _consumer_families(_new_project(tmp_path / "named", named))
    assert (stem, home) == ("dumps", "pkg.json")


UNREAD = {
    "a star import": "from pkg.tree import *\n",
    "a lazy attribute": "def __getattr__(name):\n    import pkg.tree\n    return pkg.tree.walk\n",
    "an assignment": "import pkg.tree as t\nwalk = t.walk\n",
}


@pytest.mark.parametrize("hands_on", UNREAD.values(), ids=UNREAD.keys())
def test_importers_through_a_module_that_hands_the_name_on_unread_are_counted(
    tmp_path: Path, hands_on: str
):
    """`pkg.api` gives out `walk` in a way no `from x import walk` shows. Its
    importers still depend on the one definition; leaving them out reported
    `d1` and `d2` alone, a two-module set that was really eight importers."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "api.py": hands_on,
        "d1.py": "from pkg.tree import walk\n",
        "d2.py": "from pkg.tree import walk\n",
        "v1.py": "from pkg.api import walk\n",
    }
    few = _new_project(tmp_path, files)

    assert _consumer_families(few) == [("walk", "pkg.tree", {"pkg.d1", "pkg.d2", "pkg.v1"})]

    for n in range(2, 5):
        (few / "pkg" / f"v{n}.py").write_text("from pkg.api import walk\n")
    # Six importers is over the cap: a popular helper, not a co-update set.
    assert _consumer_families(few) == []


def test_an_unread_hand_on_of_a_name_defined_twice_leaves_the_name_out(tmp_path: Path):
    """`v1` takes `walk` through a star import, and with two definitions it cannot be
    given to either. `pkg.tree`'s set would read `d1, d2` and be missing it, so the
    name is left out whole. Without `v1` the same tree does report the set."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "api.py": "from pkg.tree import *\n",
        "d1.py": "from pkg.tree import walk\n",
        "d2.py": "from pkg.tree import walk\n",
    }
    root = _new_project(tmp_path, files)

    assert _consumer_families(root) == [("walk", "pkg.tree", {"pkg.d1", "pkg.d2"})]

    (root / "pkg" / "v1.py").write_text("from pkg.api import walk\n")
    assert _consumer_families(root) == []


def test_an_import_inside_a_function_hands_nothing_on(tmp_path: Path):
    """`pkg.m` imports `walk` only inside a function, so `from pkg.m import walk` gets
    whatever else `m` binds. The control moves the import to module scope, under a
    `try`, and is followed."""
    local = "def f():\n    from pkg.tree import walk\n    return walk\n"
    module = "try:\n    import nothing\nexcept ImportError:\n    from pkg.tree import walk\n"
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "a.py": "from pkg.m import walk\n",
        "b.py": "from pkg.m import walk\n",
    }
    (tmp_path / "local").mkdir()
    (tmp_path / "module").mkdir()

    assert _consumer_families(_new_project(tmp_path / "local", files | {"m.py": local})) == []
    assert _consumer_families(_new_project(tmp_path / "module", files | {"m.py": module})) == [
        ("walk", "pkg.tree", {"pkg.a", "pkg.b", "pkg.m"})
    ]


def test_a_module_that_defines_the_name_is_its_home_though_it_imports_it_too(tmp_path: Path):
    files = {
        "base.py": "def walk(node):\n    return node\n",
        "mid.py": "from pkg.base import walk\ndef walk(node):\n    return None\n",
        "a.py": "from pkg.mid import walk\n",
        "b.py": "from pkg.mid import walk\n",
    }

    families = _consumer_families(_new_project(tmp_path, files))

    assert ("walk", "pkg.mid", {"pkg.a", "pkg.b"}) in families


def test_a_chain_that_leaves_the_project_is_not_settled_by_the_name(tmp_path: Path):
    """`pkg.either` takes `walk` from `os` or from `pkg.api`, which hands it on unread.
    One end is outside the project, so the single definition is not the answer."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "api.py": "from pkg.tree import *\n",
        "either.py": (
            "try:\n    from os import walk\nexcept ImportError:\n    from pkg.api import walk\n"
        ),
        "a.py": "from pkg.either import walk\n",
        "b.py": "from pkg.either import walk\n",
    }

    families = _consumer_families(_new_project(tmp_path, files))

    assert not [f for f in families if "pkg.a" in f[2]]


def test_a_definition_reached_beside_an_outside_source_is_the_home(tmp_path: Path):
    """`try: from os import walk` / `except: from pkg.tree import walk`: the importers
    do depend on `pkg.tree.walk`, whatever else they may get."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "either.py": (
            "try:\n    from os import walk\nexcept ImportError:\n    from pkg.tree import walk\n"
        ),
        "a.py": "from pkg.either import walk\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == [
        ("walk", "pkg.tree", {"pkg.a", "pkg.either"})
    ]


def test_a_renamed_import_beside_a_plain_one_hands_on_only_the_plain_one(tmp_path: Path):
    """`pkg.again` binds `walk` from `pkg.bush`; its `walk as stroll` from `pkg.tree`
    is another name and no source of `walk`."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "again.py": "from pkg.tree import walk as stroll\nfrom pkg.bush import walk\n",
        "a.py": "from pkg.again import walk\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == [
        ("walk", "pkg.bush", {"pkg.a", "pkg.again"})
    ]


def test_an_importer_that_renames_the_name_is_still_a_consumer(tmp_path: Path):
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "a.py": "from pkg.tree import walk as stroll\n",
        "b.py": "from pkg.tree import walk\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == [
        ("walk", "pkg.tree", {"pkg.a", "pkg.b"})
    ]


def test_a_submodule_imported_from_its_package_is_not_a_function_of_that_name(tmp_path: Path):
    """`from pkg import sub` binds the module `pkg.sub`, not `pkg.other.sub`."""
    files = {
        "sub.py": "X = 1\n",
        "other.py": "def sub():\n    return 1\n",
        "a.py": "from pkg import sub\n",
        "b.py": "from pkg import sub\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == []


def test_two_definitions_reached_at_different_depths_name_neither(tmp_path: Path):
    """`pkg.either` reaches `pkg.tree` directly and `pkg.bush` through `pkg.shim`."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "shim.py": "from pkg.bush import walk\n",
        "either.py": (
            "try:\n    from pkg.tree import walk\n"
            "except ImportError:\n    from pkg.shim import walk\n"
        ),
        "a.py": "from pkg.either import walk\n",
        "b.py": "from pkg.either import walk\n",
    }

    families = _consumer_families(_new_project(tmp_path, files))

    assert not [f for f in families if "pkg.a" in f[2]]


def test_a_reexport_from_one_of_two_definitions_names_neither(tmp_path: Path):
    """`pkg.either` takes `walk` from whichever of two modules imports, and both define
    it, so which one an importer of `pkg.either` gets is not known."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "either.py": (
            "try:\n    from pkg.tree import walk\n"
            "except ImportError:\n    from pkg.bush import walk\n"
        ),
        "a.py": "from pkg.either import walk\n",
        "b.py": "from pkg.either import walk\n",
    }

    report = compute_conventions(_new_project(tmp_path, files))

    assert not [s for s in report.surfaces if s.kind == "consumer" and "pkg.a" in s.surfaces]


def test_import_cycles_between_reexports_end(tmp_path: Path):
    files = {
        "x.py": "from pkg.y import walk\n",
        "y.py": "from pkg.x import walk\n",
        "tree.py": "def walk(node):\n    return node\n",
        "a.py": "from pkg.x import walk\n",
        "b.py": "from pkg.x import walk\n",
    }

    report = compute_conventions(_new_project(tmp_path, files))

    assert not [s for s in report.surfaces if s.kind == "consumer"]


def test_consumer_family_ignores_a_widely_used_utility(tmp_path: Path):
    """A co-update set is small. Sixteen modules import the graph builder here;
    forgetting one is not a failure mode, that is infrastructure. Without the
    cap this section ranks the most-imported helper first and never reaches the
    sets it exists to name."""
    root = _new_project(
        tmp_path,
        {"util.py": "def build_graph(): ...\n"}
        | {f"m{i}.py": "from pkg.util import build_graph\n" for i in range(9)},
    )
    report = compute_conventions(root)
    assert not [s for s in report.surfaces if s.kind == "consumer" and s.stem == "build_graph"]


def _write_doc(root: Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("`Documented`", encoding="utf-8")


def test_doc_scan_prunes_ignored_and_hidden_dirs(tmp_path: Path, monkeypatch):
    for rel in (
        "README.md",
        ".hidden.md",  # The filter applies only to directory names.
        "docs/intro.rst",
        "docs/mdname.md/nested.md",
        "docs/.hidden/private.md",
        "cache/deep/unseen.md",
        "docs/cache/unseen.rst",
        "docs/.md",  # No suffix, despite its name ending with .md.
        "docs/UPPER.MD",
        "docs/notes.txt",
    ):
        _write_doc(tmp_path, rel)

    real_scandir = os.scandir
    entered: set[Path] = set()

    def recording(path):
        entered.add(Path(path).relative_to(tmp_path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", recording)

    result = list(_doc_files(tmp_path, frozenset({"cache"})))
    expected = [
        Path(".hidden.md"),
        Path("README.md"),
        Path("docs/intro.rst"),
        Path("docs/mdname.md/nested.md"),
    ]
    assert result == [(tmp_path / rel, rel) for rel in expected]
    assert entered == {Path("."), Path("docs"), Path("docs/mdname.md")}


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_doc_scan_does_not_follow_directory_symlinks_but_keeps_file_symlinks(tmp_path: Path):
    root = tmp_path / "project"
    target = tmp_path / "outside"
    _write_doc(target, "external.md")
    _write_doc(root, "docs/intro.rst")
    (root / "linked").symlink_to(target, target_is_directory=True)
    (root / "linked.md").symlink_to(target, target_is_directory=True)
    (root / "file.md").symlink_to(target / "external.md")
    (root / "broken.md").symlink_to(target / "missing.md")

    expected = [Path("docs/intro.rst"), Path("file.md")]
    assert list(_doc_files(root, frozenset())) == [(root / rel, rel) for rel in expected]

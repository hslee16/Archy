"""Which module a `from source import name` leads to, for the consumer families (#1858).

A consumer family is the set of modules importing one definition. Matching on the
name alone made `from os import walk` an import of the project's own `walk`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.conventions import compute_conventions
from tests.conventions_helpers import _new_project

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
    for name, text in files.items():
        path = tmp_path / "tools" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def _importers(root: Path, statement: str) -> None:
    """`pkg.a` and `pkg.b`, both starting with `statement`: in a package, so neither is
    beside anything under `tools/`."""
    for name in ("a", "b"):
        (root / "pkg" / f"{name}.py").write_text(statement)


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


TAILS = {
    # `tools/app/core.py` is `tools.app.core`; `tools/` on the path makes it `app.core`.
    "a dotted tail": ("app/core.py", "from app.core import helper\n", "tools.app.core"),
    # And `tools/app/` on the path makes it `core`: every tail is tried, not the longest.
    "the last segment": ("app/core.py", "from core import helper\n", "tools.app.core"),
}


@pytest.mark.parametrize(("path", "statement", "home"), TAILS.values(), ids=TAILS.keys())
def test_a_bare_name_that_ends_one_script_module_is_that_module(
    tmp_path: Path, path: str, statement: str, home: str
):
    """`other.py` defines `helper` too, so the name alone settles nothing."""
    files = {path: "def helper():\n    return 1\n", "other.py": "def helper():\n    return 2\n"}
    root = _scripts(tmp_path, files)
    _importers(root, statement)

    assert _consumer_families(root) == [("helper", home, {"pkg.a", "pkg.b"})]


THIRD_PARTY = {
    "beside the importers": ("yaml.py", "a.py", "b.py"),
    "elsewhere in the package": ("vendor/yaml.py", "a.py", "b.py"),
}


@pytest.mark.parametrize("layout", THIRD_PARTY.values(), ids=THIRD_PARTY.keys())
def test_a_bare_name_is_not_a_module_inside_a_package(tmp_path: Path, layout: tuple[str, ...]):
    """`pkg/yaml.py` is `pkg.yaml`. `from yaml import dump` is the installed `yaml`,
    which is #1858 again when a project file is named like its dependency. The control
    names the module in full and is a family."""
    module, *importers = layout
    files = {module: "def dump(value):\n    return value\n", "vendor/__init__.py": ""}
    bare = files | dict.fromkeys(importers, "from yaml import dump\n")
    dotted = "pkg." + module.removesuffix(".py").replace("/", ".")
    named = files | dict.fromkeys(importers, f"from {dotted} import dump\n")
    (tmp_path / "bare").mkdir()
    (tmp_path / "named").mkdir()

    assert _consumer_families(_new_project(tmp_path / "bare", bare)) == []
    assert _consumer_families(_new_project(tmp_path / "named", named)) == [
        ("dump", dotted, {"pkg.a", "pkg.b"})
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


def test_a_project_module_named_in_full_wins_over_the_script_beside(tmp_path: Path):
    """`from pkg import walk` in `tools/a.py`, with a `tools/pkg.py` beside it: the
    project's `pkg` is what the name says."""
    files = {
        "pkg.py": "def walk(node):\n    return None\n",
        "a.py": "from pkg import walk\n",
        "b.py": "from pkg import walk\n",
    }
    root = _scripts(tmp_path, files)
    (root / "pkg" / "__init__.py").write_text("def walk(node):\n    return node\n")

    assert _consumer_families(root) == [("walk", "pkg", {"tools.a", "tools.b"})]


RELATIVE = {
    # `from .tree` in `pkg/again.py` is `pkg.tree`.
    "in a module": {"again.py": "from .tree import walk\n", "tree.py": "def walk(): pass\n"},
    # `from .tree` in `pkg/again/__init__.py` is `pkg.again.tree`.
    "in a package": {
        "again/__init__.py": "from .tree import walk\n",
        "again/tree.py": "def walk(): pass\n",
    },
}


@pytest.mark.parametrize("files", RELATIVE.values(), ids=RELATIVE.keys())
def test_a_relative_reexport_is_followed_from_where_it_is_written(
    tmp_path: Path, files: dict[str, str]
):
    """`bush.py` defines `walk` too, so only following the re-export names a home."""
    home = "pkg.again.tree" if "again/tree.py" in files else "pkg.tree"
    files = files | {
        "bush.py": "def walk(): pass\n",
        "a.py": "from pkg.again import walk\n",
        "b.py": "from pkg.again import walk\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == [
        ("walk", home, {"pkg.a", "pkg.again", "pkg.b"})
    ]


def test_a_bare_name_that_ends_two_modules_is_neither(tmp_path: Path):
    files = {
        "x/core.py": "def helper():\n    return 1\n",
        "y/core.py": "def helper():\n    return 2\n",
    }
    root = _scripts(tmp_path, files)
    _importers(root, "from core import helper\n")

    assert _consumer_families(root) == []


def test_a_dotted_standard_library_name_is_the_standard_library(tmp_path: Path):
    """`tools/email/utils.py` ends in `email.utils`, and so does the library's."""
    root = _scripts(tmp_path, {"email/utils.py": "def parseaddr(text):\n    return text\n"})
    _importers(root, "from email.utils import parseaddr\n")

    assert _consumer_families(root) == []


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


SCOPES = {
    "an if": ("if True:\n    {}\n", True),
    "a with": ("with open('x'):\n    {}\n", True),
    "a for": ("for _ in [1]:\n    {}\n", True),
    "a while": ("while True:\n    {}\n    break\n", True),
    "a match": ("match 1:\n    case 1:\n        {}\n", True),
    "a class": ("class C:\n    {}\n", False),
    "an async function": ("async def f():\n    {}\n", False),
}


@pytest.mark.parametrize(("around", "module_scope"), SCOPES.values(), ids=SCOPES.keys())
def test_an_import_binds_in_the_module_under_a_statement_and_not_in_a_body(
    tmp_path: Path, around: str, module_scope: bool
):
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "m.py": around.format("from pkg.tree import walk"),
        "a.py": "from pkg.m import walk\n",
        "b.py": "from pkg.m import walk\n",
    }
    expected = [("walk", "pkg.tree", {"pkg.a", "pkg.b", "pkg.m"})] if module_scope else []

    assert _consumer_families(_new_project(tmp_path, files)) == expected


def test_a_function_import_does_not_borrow_a_module_import_of_the_same_name(tmp_path: Path):
    """`pkg.m` binds `walk` from `os`. Its function also imports a `walk`, from
    `pkg.tree`, and that one is not what `from pkg.m import walk` gets."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "m.py": "from os import walk\ndef f():\n    from pkg.tree import walk\n    return walk\n",
        "a.py": "from pkg.m import walk\n",
        "b.py": "from pkg.m import walk\n",
    }

    assert _consumer_families(_new_project(tmp_path, files)) == []


def test_an_importer_that_reaches_two_definitions_leaves_the_name_out(tmp_path: Path):
    """`a` gets `walk` from `pkg.tree` or `pkg.bush`. `pkg.tree`'s set would read
    `d1, d2, either` and be missing it, so the name is left out. Without `a` the same
    tree does report that set."""
    files = {
        "tree.py": "def walk(node):\n    return node\n",
        "bush.py": "def walk(node):\n    return None\n",
        "either.py": (
            "try:\n    from pkg.tree import walk\n"
            "except ImportError:\n    from pkg.bush import walk\n"
        ),
        "d1.py": "from pkg.tree import walk\n",
        "d2.py": "from pkg.tree import walk\n",
    }
    root = _new_project(tmp_path, files)

    assert ("walk", "pkg.tree", {"pkg.d1", "pkg.d2", "pkg.either"}) in _consumer_families(root)

    (root / "pkg" / "a.py").write_text("from pkg.either import walk\n")
    assert _consumer_families(root) == []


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

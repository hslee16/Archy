"""Two classes that share a name are two classes (#758).

Expected families are read off the fixture sources by hand.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from archy.conventions import compute_conventions
from archy.conventions_classes import ClassIndex
from archy.conventions_collect import _collect

HTTP = "class Error(Exception): pass\nclass NotFound(Error): pass\nclass Timeout(Error): pass\n"
DB = "class Error(Exception): pass\nclass Deadlock(Error): pass\nclass Integrity(Error): pass\n"


def _report(root: Path, files: dict[str, str]) -> dict:
    for name, body in files.items():
        path = root / "pkg" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    for folder in [root / "pkg", *(p for p in (root / "pkg").rglob("*") if p.is_dir())]:
        init = folder / "__init__.py"
        if not init.exists():
            init.write_text("", encoding="utf-8")
    return compute_conventions(root).model_dump()


def _index(root: Path) -> ClassIndex:
    files = sorted((root / "pkg").rglob("*.py"))
    return ClassIndex(
        _collect(
            ast.parse(path.read_bytes()),
            ".".join(path.relative_to(root).with_suffix("").parts).removesuffix(".__init__"),
            is_package=path.name == "__init__.py",
        )
        for path in files
    )


def _families(report: dict) -> set[tuple[str, str, tuple[str, ...]]]:
    return {(b["base"], b["home_module"], b["members"]) for b in report["bases"]}


def test_two_hierarchies_with_one_name_stay_apart(tmp_path: Path):
    # The fixture really collides: the same class name defined twice.
    roots = [ast.parse(source).body[0] for source in (HTTP, DB)]
    assert [node.name for node in roots if isinstance(node, ast.ClassDef)] == ["Error", "Error"]

    report = _report(
        tmp_path,
        {
            "http/errors.py": HTTP,
            "db/errors.py": DB,
            "http/__init__.py": (
                "from .errors import Error, NotFound, Timeout\n"
                '__all__ = ["Error", "NotFound", "Timeout"]\n'
            ),
        },
    )

    assert _families(report) == {
        ("Error", "pkg.http.errors", ("Error", "NotFound", "Timeout")),
        ("Error", "pkg.db.errors", ("Deadlock", "Error", "Integrity")),
    }
    assert report["export_gaps"] == ()


def test_siblings_with_the_same_names_do_not_make_a_gap_across_packages(tmp_path: Path):
    """Both hierarchies have `Error` and `NotFound`; a name match would cross them."""
    shared = "class Error(Exception): pass\nclass NotFound(Error): pass\n"
    report = _report(
        tmp_path,
        {
            "http/errors.py": shared + "class Timeout(Error): pass\n",
            "db/errors.py": shared + "class Deadlock(Error): pass\n",
            "http/__init__.py": (
                "from .errors import Error, NotFound, Timeout\n"
                '__all__ = ["Error", "NotFound", "Timeout"]\n'
            ),
        },
    )

    assert len(report["bases"]) == 2
    assert report["export_gaps"] == ()


def test_a_real_gap_is_still_reported_for_the_family_it_is_in(tmp_path: Path):
    report = _report(
        tmp_path,
        {
            "http/errors.py": HTTP,
            "db/errors.py": DB,
            "http/__init__.py": (
                'from .errors import Error, NotFound\n__all__ = ["Error", "NotFound"]\n'
            ),
        },
    )

    assert [(g["export_module"], g["missing"]) for g in report["export_gaps"]] == [
        ("pkg.http", ("Timeout",))
    ]


@pytest.mark.parametrize(
    "child",
    [
        "from pkg.base import Error\nclass B(Error): pass\nclass C(Error): pass\n",
        "from .base import Error as Root\nclass B(Root): pass\nclass C(Root): pass\n",
        "from pkg import base\nclass B(base.Error): pass\nclass C(base.Error): pass\n",
        "import pkg.base\nclass B(pkg.base.Error): pass\nclass C(pkg.base.Error): pass\n",
        "import pkg.base as b\nclass B(b.Error): pass\nclass C(b.Error): pass\n",
        "from pkg.api import Error\nclass B(Error): pass\nclass C(Error): pass\n",
        "from pkg.base import *\nclass B(Error): pass\nclass C(Error): pass\n",
    ],
    ids=["absolute", "renamed", "submodule", "dotted", "module-alias", "re-export", "star"],
)
def test_one_hierarchy_split_across_modules_is_still_one_family(tmp_path: Path, child: str):
    report = _report(
        tmp_path,
        {
            "base.py": "class Error(Exception): pass\n",
            "api/__init__.py": "from pkg.base import Error\n",
            "child.py": child,
        },
    )

    assert _families(report) == {("Error", "pkg.child", ("B", "C", "Error"))}


def test_an_outside_class_with_a_project_name_joins_nothing(tmp_path: Path):
    report = _report(
        tmp_path,
        {
            "base.py": "class Error(Exception): pass\nclass A(Error): pass\nclass Z(Error): pass\n",
            "other.py": (
                "from click import Error\nimport vendor\n"
                "class B(Error): pass\nclass C(vendor.Error): pass\n"
            ),
        },
    )

    assert _families(report) == {("Error", "pkg.base", ("A", "Error", "Z"))}


def test_a_class_named_like_its_imported_base_derives_from_the_import(tmp_path: Path):
    report = _report(
        tmp_path,
        {
            "base.py": "class Error(Exception): pass\n",
            "a.py": (
                "from pkg.base import Error\nclass Local(Error): pass\n"
                "class Error(Error): pass\nclass Other(Error): pass\n"
            ),
        },
    )

    # `Local` is written before the local `Error` exists, so it derives from the
    # import: the imported root takes in Error, Local and Other, and the local
    # class roots a family of its own with only Other under it (#1027).
    assert _families(report) == {
        ("Error", "pkg.a", ("Error", "Local", "Other")),
        ("Error", "pkg.a", ("Error", "Other")),
    }
    assert sorted(b["count"] for b in report["bases"]) == [2, 3]


def test_a_base_reached_through_a_star_re_export_is_followed(tmp_path: Path):
    """`networkx` publishes its exceptions this way; two `Error`s rule out guessing."""
    report = _report(
        tmp_path,
        {
            "lib/errors.py": "class Error(Exception): pass\n",
            "lib/__init__.py": "from pkg.lib.errors import *\n",
            "elsewhere.py": "class Error(Exception): pass\n",
            "child.py": (
                "import pkg.lib as lib\nclass B(lib.Error): pass\nclass C(lib.Error): pass\n"
            ),
        },
    )

    assert _families(report) == {("Error", "pkg.child", ("B", "C", "Error"))}


def test_a_cycle_of_re_exports_ends(tmp_path: Path):
    report = _report(
        tmp_path,
        {
            "a.py": "from pkg.b import *\n",
            "b.py": "from pkg.a import *\n",
            "child.py": "from pkg.a import Gone\nclass B(Gone): pass\nclass C(Gone): pass\n",
        },
    )

    assert report["bases"] == ()


def test_a_star_import_of_nothing_does_not_pick_between_two_names(tmp_path: Path):
    report = _report(
        tmp_path,
        {
            "one.py": "class Error(Exception): pass\n",
            "two.py": "class Error(Exception): pass\n",
            "child.py": "from vendor import *\nclass B(Error): pass\nclass C(Error): pass\n",
        },
    )

    assert report["bases"] == ()


TWO_ROOTS = {"a.py": "class Error(Exception): pass\n", "b.py": "class Error(Exception): pass\n"}
CHILDREN = "class B(Error): pass\nclass C(Error): pass\n"


@pytest.mark.parametrize(
    "preamble",
    [
        "from pkg.a import Error\ndef f():\n    from pkg.b import Error\n",
        "from pkg.a import Error\nclass H:\n    class Error: pass\n",
        "from pkg.a import Error\ndef f():\n    class Error: pass\n",
        "if flag:\n    from pkg.a import Error\nelse:\n    from pkg.b import Error\n",
        "try:\n    from pkg.a import Error\nexcept ImportError:\n    from pkg.b import Error\n",
        "from pkg.b import *\nfrom pkg.a import *\n",
        "class Error: pass\nfrom pkg.a import Error\n",
        "from pkg import a, b\nfrom pkg.b import Error\nError = a.Error\n",
        "from pkg import a\nRoot = a.Error\nError = Root\n",
        "with ctx():\n    from pkg.a import Error\n",
    ],
    ids=[
        "function-import",
        "nested-class",
        "function-class",
        "if-else",
        "try-except",
        "later-star",
        "import-after-class",
        "rebound",
        "alias-chain",
        "with",
    ],
)
def test_module_scope_decides_which_class_a_base_names(tmp_path: Path, preamble: str):
    report = _report(tmp_path, {**TWO_ROOTS, "child.py": preamble + CHILDREN})

    (family,) = [b for b in report["bases"] if "B" in b["members"]]
    # Rooted in `a`: its definition is what the family's other members name.
    assert family["members"] == ("B", "C", "Error")
    assert family["home_module"] == "pkg.child"
    index = _index(tmp_path)
    assert index.resolve("pkg.child", "Error") == ("pkg.a", "Error")


@pytest.mark.parametrize(
    "child",
    [
        "class X(TimeoutError): pass\nclass Y(TimeoutError): pass\n",
        "Error = ValueError\n" + CHILDREN,
        "from vendor import Error\n" + CHILDREN,
        "from json import *\nclass X(JSONDecodeError): pass\nclass Y(JSONDecodeError): pass\n",
        CHILDREN,
    ],
    ids=["builtin", "builtin-alias", "outside", "outside-star", "unbound"],
)
def test_a_name_nothing_in_the_project_explains_links_nowhere(tmp_path: Path, child: str):
    others = (
        "class Error(Exception): pass\nclass JSONDecodeError(Exception): pass\n"
        "class H:\n    class TimeoutError(Exception): pass\n"
    )

    report = _report(tmp_path, {"other.py": others, "child.py": child})

    assert report["bases"] == ()


@pytest.mark.parametrize(
    "child",
    [
        "from pkg import base\nclass B(base.Outer.Error): pass\nclass C(base.Outer.Error): pass\n",
        "from pkg.base import Outer\nclass B(Outer.Error): pass\nclass C(Outer.Error): pass\n",
    ],
    ids=["through-module", "through-class"],
)
def test_a_class_nested_in_a_class_is_followed(tmp_path: Path, child: str):
    base = "class Outer:\n    class Error(Exception): pass\n"

    report = _report(tmp_path, {"base.py": base, "child.py": child})

    assert _families(report) == {("Error", "pkg.child", ("B", "C", "Error"))}


def test_a_long_star_chain_ends_without_exhausting_the_stack(tmp_path: Path):
    files = {f"m{i}.py": f"from pkg.m{i + 1} import *\n" for i in range(200)}
    files["child.py"] = "from pkg.m0 import *\n" + CHILDREN

    assert _report(tmp_path, files)["bases"] == ()


def test_no_export_gap_with_nothing_to_add(tmp_path: Path):
    report = _report(
        tmp_path,
        {
            "http/errors.py": HTTP,
            "db/errors.py": HTTP,
            "http/__init__.py": (
                "from pkg.db.errors import Error, NotFound\nfrom pkg.http.errors import Timeout\n"
                '__all__ = ["Error", "NotFound", "Timeout"]\n'
            ),
        },
    )

    assert report["export_gaps"] == ()


def test_two_families_with_one_doc_gap_report_it_once(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "errors.md").write_text("`Error` and `NotFound`\n", encoding="utf-8")

    report = _report(tmp_path, {"http/errors.py": HTTP, "db/errors.py": HTTP})

    assert len(report["bases"]) == 2
    assert len(report["doc_gaps"]) == 1


def test_a_wide_package_does_not_use_up_the_chain_limit(tmp_path: Path):
    """The cap counted every module looked in, so 60 star imports hid the 61st."""
    files = {f"lib/m{i}.py": "X = 1\n" for i in range(60)}
    files["lib/errors.py"] = "class Error(Exception): pass\n"
    # The last star is tried first, so the real source goes first.
    stars = ["errors", *(f"m{i}" for i in range(60))]
    files["lib/__init__.py"] = "".join(f"from pkg.lib.{name} import *\n" for name in stars)
    files["child.py"] = (
        "import pkg.lib as lib\nclass B(lib.Error): pass\nclass C(lib.Error): pass\n"
    )

    assert _families(_report(tmp_path, files)) == {("Error", "pkg.child", ("B", "C", "Error"))}


@pytest.mark.parametrize("test", ["TYPE_CHECKING", "typing.TYPE_CHECKING"])
def test_under_type_checking_the_else_branch_is_the_class(tmp_path: Path, test: str):
    child = (
        f"if {test}:\n    from uuid import UUID as Base\nelse:\n"
        "    class Base: pass\n" + "class B(Base): pass\nclass C(Base): pass\n"
    )

    assert _families(_report(tmp_path, {"child.py": child})) == {
        ("Base", "pkg.child", ("B", "Base", "C"))
    }


def test_a_hierarchy_inside_a_function_is_still_a_family(tmp_path: Path):
    child = (
        "def build():\n    class Error(Exception): pass\n"
        "    class B(Error): pass\n    class C(Error): pass\n"
    )

    assert _families(_report(tmp_path, {"child.py": child})) == {
        ("Error", "pkg.child", ("B", "C", "Error"))
    }


def test_a_builtin_is_not_replaced_by_a_nested_class_of_that_name(tmp_path: Path):
    child = (
        "class H:\n    class TimeoutError(Exception): pass\n"
        "class X(TimeoutError): pass\nclass Y(TimeoutError): pass\n"
    )

    assert _report(tmp_path, {"child.py": child})["bases"] == ()


SPEED = "from pkg._speed import Error"
PURE = "from pkg.a import Error"


@pytest.mark.parametrize(
    "preamble",
    [
        f"try:\n    {SPEED}\nexcept ImportError:\n    {PURE}\n",
        f"{PURE}\nif speed:\n    {SPEED}\n",
        f"{PURE}\nif x:\n    try:\n        {SPEED}\n    except ImportError:\n        pass\n",
        f"if x:\n    {SPEED}\nelse:\n    {PURE}\n",
    ],
    ids=["try-fallback", "override-if", "override-nested", "if-else"],
)
def test_an_import_that_leads_nowhere_does_not_hide_the_one_that_does(
    tmp_path: Path, preamble: str
):
    """`wrapt` overrides its Python classes with a C extension when it has one."""
    _report(tmp_path, {"a.py": TWO_ROOTS["a.py"], "child.py": preamble + CHILDREN})

    assert _index(tmp_path).resolve("pkg.child", "Error") == ("pkg.a", "Error")


def test_a_later_plain_import_replaces_every_earlier_choice(tmp_path: Path):
    preamble = (
        "try:\n    from pkg.a import Error\nexcept ImportError:\n    from pkg.b import Error\n"
        "from vendor import Error\n"
    )

    _report(tmp_path, {**TWO_ROOTS, "child.py": preamble + CHILDREN})

    assert _index(tmp_path).resolve("pkg.child", "Error") is None


def test_a_class_remade_by_a_call_keeps_its_family(tmp_path: Path):
    child = (
        "class Setting: pass\nSetting = Meta('Setting', (Setting,), {})\n"
        "class B(Setting): pass\nclass C(Setting): pass\n"
    )

    assert _families(_report(tmp_path, {"child.py": child})) == {
        ("Setting", "pkg.child", ("B", "C", "Setting"))
    }


def test_a_very_long_elif_chain_does_not_exhaust_the_stack(tmp_path: Path):
    chain = "if x == 0:\n    pass\n" + "".join(f"elif x == {i}:\n    pass\n" for i in range(1, 600))

    report = _report(tmp_path, {"a.py": TWO_ROOTS["a.py"], "child.py": chain})

    assert report["modules_unparsed"] == 0


# --- #1027: what a base means is linked only when it is certain ---------------

ERR = "class Error(Exception): pass\n"
FROM_A = "from .a import Error\n"
CHILD = "class C(Error): pass\n"
IN_O = "class O:\n    "
DYNAMIC = "__all__ = []\n__all__ += sorted(x for x in [])\n" + ERR


def _base_of_c(root: Path, m: str, **files: str) -> str | None:
    """The module whose class `C` in `m.py` is linked to, or None for no link."""
    sources = {"a": ERR, "b": ERR, **files, "m": m}
    _report(root, {f"{name}.py": body for name, body in sources.items()})
    index = _index(root)
    (cls,) = [node for (_, name), node in index.nodes.items() if name == "C"]
    found = index.base_of("pkg.m", cls, cls.bases[0])
    return None if found is None else found[0].removeprefix("pkg.")


@pytest.mark.parametrize(
    "preamble",
    [
        pytest.param("del Error\n", id="del"),
        pytest.param("del (Error)\n", id="del-parenthesised"),
        pytest.param("for Error in []: pass\n", id="for"),
        pytest.param("for _i, Error in []: pass\n", id="for-tuple"),
        pytest.param("Error, _x = object, 1\n", id="tuple"),
        pytest.param("[*Error] = []\n", id="starred"),
        pytest.param("with open(__file__) as Error: pass\n", id="with"),
        pytest.param("match 1:\n    case Error: pass\n", id="match-capture"),
        pytest.param("match []:\n    case [*Error]: pass\n", id="match-star"),
        pytest.param("match {}:\n    case {**Error}: pass\n", id="match-rest"),
        pytest.param("match 1:\n    case 1:\n        from .b import Error\n", id="match-body"),
    ],
)
def test_a_name_rebound_in_a_way_not_followed_links_nowhere(tmp_path: Path, preamble: str):
    assert _base_of_c(tmp_path / "control", FROM_A + CHILD) == "a"
    assert _base_of_c(tmp_path / "case", FROM_A + preamble + CHILD) is None


@pytest.mark.parametrize(
    "preamble",
    [
        pytest.param("from .a import *\ndel Error\n", id="star-then-del"),
        pytest.param(
            "try:\n    from .a import Error\nexcept ImportError:\n"
            "    from .b import Error\ndel Error\n",
            id="del-drops-the-fallback-too",
        ),
    ],
)
def test_a_forgotten_name_is_not_recovered_from_elsewhere(tmp_path: Path, preamble: str):
    assert _base_of_c(tmp_path, preamble + CHILD) is None


def test_assigning_an_attribute_leaves_the_object_name_alone(tmp_path: Path):
    m = "from . import a\na.x, y = 1, 2\ndel a.x\nclass C(a.Error): pass\n"
    assert _base_of_c(tmp_path, m) == "a"


@pytest.mark.parametrize(
    "m",
    [
        pytest.param(
            "if sys.version_info < (3,):\n    from .a import Error\n"
            "else:\n    from .b import Error\n",
            id="if-else",
        ),
        pytest.param(
            "if sys.version_info[0] == 2:\n    from .a import Error\n"
            "elif X:\n    from .b import Error\n",
            id="subscript-elif",
        ),
        pytest.param(
            "if X:\n    from .a import Error\n"
            "elif sys.version_info < (3,):\n    from .b import Error\n",
            id="version-test-in-the-elif",
        ),
        pytest.param(
            "from .a import Error\nif version_info < (3,):\n    from .b import Error\n",
            id="over-an-earlier-import",
        ),
        pytest.param(
            "if sys.version_info < (3,):\n    from .a import Error\n"
            "elif X:\n    from .b import Error\nelse:\n    from .b import Error\n",
            id="a-third-arm-does-not-settle-it",
        ),
    ],
)
def test_disagreeing_version_arms_link_nowhere(tmp_path: Path, m: str):
    assert _base_of_c(tmp_path, m + CHILD) is None


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("    from .a import Error\nelse:\n    from .a import Error\n", id="agree"),
        pytest.param("    from .a import Error\n", id="only-one-arm"),
    ],
)
def test_version_arms_that_cannot_disagree_still_link(tmp_path: Path, body: str):
    m = "if sys.version_info < (3,):\n" + body + CHILD
    assert _base_of_c(tmp_path, m) == "a"


@pytest.mark.parametrize(
    "m",
    [
        pytest.param(IN_O + "from .b import Error\n    class C(Error): pass\n", id="import"),
        pytest.param(IN_O + "Error = object\n    class C(Error): pass\n", id="assignment"),
        pytest.param(IN_O + "class Error: pass\n    class C(Error): pass\n", id="class"),
        pytest.param(
            "def f():\n    class C(Error): pass\n    from .b import Error\n",
            id="function-local-anywhere",
        ),
        pytest.param("def f(Error):\n    class C(Error): pass\n", id="parameter"),
        pytest.param(
            "def f():\n    global Error\n    from .b import Error\n    class C(Error): pass\n",
            id="rebound-through-global",
        ),
        pytest.param(
            "def f(Error):\n    class O:\n        def g(self):\n            class C(Error): pass\n",
            id="enclosing-function",
        ),
    ],
)
def test_a_base_shadowed_in_its_scope_does_not_take_the_module_name(tmp_path: Path, m: str):
    assert _base_of_c(tmp_path, FROM_A + m) is None


@pytest.mark.parametrize(
    "m",
    [
        pytest.param(
            IN_O + "class C(Error): pass\n    from .b import Error\n", id="bound-afterwards"
        ),
        pytest.param(
            IN_O + "from .b import Error\n    class P:\n        class C(Error): pass\n",
            id="outer-class-body-is-not-visible",
        ),
        pytest.param(
            "def f():\n    from .b import Error\n" + IN_O + "class C(Error): pass\n",
            id="another-function",
        ),
    ],
)
def test_a_binding_the_base_cannot_see_changes_nothing(tmp_path: Path, m: str):
    assert _base_of_c(tmp_path, FROM_A + m) == "a"


def test_a_local_class_is_linked_when_the_module_has_no_such_name(tmp_path: Path):
    m = IN_O + "class Error: pass\n    class C(Error): pass\n"
    assert _base_of_c(tmp_path, m) == "m"


def test_a_local_import_is_not_swapped_for_a_class_nested_elsewhere(tmp_path: Path):
    m = (
        "def g():\n    class Error(Exception): pass\n"
        "def f():\n    from json import JSONDecodeError as Error\n    class C(Error): pass\n"
    )
    assert _base_of_c(tmp_path, m) is None


def test_a_local_class_a_star_could_be_confused_with_links_nowhere(tmp_path: Path):
    m = "from .a import *\n" + IN_O + "class Error: pass\n    class C(Error): pass\n"
    assert _base_of_c(tmp_path, m) is None


def test_a_class_in_a_function_does_not_become_its_own_base(tmp_path: Path):
    assert _base_of_c(tmp_path, "def f():\n    class C(C): pass\n") is None


@pytest.mark.parametrize(
    "hidden",
    [
        pytest.param("__all__ = ['x']\nx = 1\n" + ERR, id="left-out-of-all"),
        pytest.param("__all__ = []\n" + ERR, id="empty-all"),
    ],
)
def test_a_star_does_not_pass_on_a_name_all_omits(tmp_path: Path, hidden: str):
    m = "from .a import *\nfrom .b import *\n" + CHILD
    assert _base_of_c(tmp_path, m, b=hidden) == "a"


def test_a_star_does_not_pass_on_an_underscore_name(tmp_path: Path):
    private = "class _E(Exception): pass\n"
    m = "from .a import _E\nfrom .b import *\nclass C(_E): pass\n"
    assert _base_of_c(tmp_path, m, a=private, b=private) == "a"


def test_a_hidden_name_stays_hidden_through_a_re_export(tmp_path: Path):
    hub = "from .a import *\nfrom .b import *\n"
    m = "from .hub import Error\n" + CHILD
    assert _base_of_c(tmp_path, m, hub=hub, b="__all__ = []\n" + ERR) == "a"


@pytest.mark.parametrize(
    "m",
    [
        pytest.param("from .a import *\nfrom .b import *\n", id="earlier-star"),
        pytest.param("from .a import Error\nfrom .b import *\n", id="earlier-import"),
    ],
)
def test_a_partly_read_all_with_a_rival_links_nowhere(tmp_path: Path, m: str):
    assert _base_of_c(tmp_path, m + CHILD, b=DYNAMIC) is None
    assert _index(tmp_path).resolve("pkg.m", "Error") is None


def test_a_partly_read_all_with_no_rival_still_links(tmp_path: Path):
    assert _base_of_c(tmp_path, "from .b import *\n" + CHILD, b=DYNAMIC) == "b"


@pytest.mark.parametrize(
    "m",
    [
        pytest.param("from .b import Error\nfrom .b import *\n", id="its-own-import"),
        pytest.param("from .b import *\nfrom .hub import *\n", id="the-same-class-twice"),
    ],
)
def test_a_partly_read_all_that_cannot_change_the_answer_still_links(tmp_path: Path, m: str):
    hub = "from .b import Error\n__all__ = []\n__all__ += sorted(x for x in [])\n"
    assert _base_of_c(tmp_path, m + CHILD, b=DYNAMIC, hub=hub) == "b"


def test_a_partly_read_all_over_an_outside_import_links_nowhere(tmp_path: Path):
    m = "from json import JSONDecodeError as Error\nfrom .b import *\n" + CHILD
    assert _base_of_c(tmp_path, m, b=DYNAMIC) is None


def test_a_partly_read_all_does_not_replace_a_builtin(tmp_path: Path):
    shadow = DYNAMIC.replace("class Error", "class ValueError")
    m = "from .b import *\nclass C(ValueError): pass\n"
    assert _base_of_c(tmp_path, m, b=shadow) is None


def test_an_unsure_re_export_does_not_fall_back_to_another_branch(tmp_path: Path):
    hub = "from .a import *\nfrom .b import *\n"
    m = "try:\n    from .hub import Error\nexcept ImportError:\n    from .a import Error\n" + CHILD
    assert _base_of_c(tmp_path, m, hub=hub, b=DYNAMIC) is None


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(ERR + "for Error in []: pass\n", id="loop-target"),
        pytest.param(
            "if sys.version_info < (3,):\n    from .a import Error\n"
            "else:\n    from .c import Error\n",
            id="version-arms",
        ),
        pytest.param("Error = OSError\n", id="builtin-alias"),
    ],
)
def test_an_unknown_name_in_a_star_source_does_not_fall_to_an_earlier_star(
    tmp_path: Path, source: str
):
    m = "from .a import *\nfrom .b import *\n" + CHILD
    assert _base_of_c(tmp_path, m, b=source, c=ERR) is None


@pytest.mark.parametrize(
    "first",
    [
        pytest.param("from .a import Error\n", id="after-an-import"),
        pytest.param(ERR, id="after-a-local-class"),
    ],
)
def test_a_later_star_wins_inside_a_re_export_too(tmp_path: Path, first: str):
    m = "from .hub import Error\n" + CHILD
    assert _base_of_c(tmp_path, m, hub=first + "from .b import *\n") == "b"


def test_an_unsure_star_inside_a_re_export_competes_with_the_import(tmp_path: Path):
    m = "from .hub import Error\n" + CHILD
    hub = "from .a import Error\nfrom .b import *\n"
    assert _base_of_c(tmp_path, m, hub=hub, b=DYNAMIC) is None


@pytest.mark.parametrize(
    "later",
    [
        pytest.param("del Error\n", id="del"),
        pytest.param("from .a import Error\n", id="re-import"),
        pytest.param("from .a import *\n", id="star"),
        pytest.param("for Error in []: pass\n", id="loop"),
    ],
)
def test_a_base_of_this_modules_own_class_is_not_moved_by_what_follows(tmp_path: Path, later: str):
    assert _base_of_c(tmp_path, ERR + CHILD + later) == "m"


def test_a_class_nested_in_an_own_class_survives_a_later_del(tmp_path: Path):
    m = IN_O + "class Error(Exception): pass\nclass C(O.Error): pass\ndel O\n"
    assert _base_of_c(tmp_path, m) == "m"
    # The nested class, not the one holding it: both live in `m`.
    index = _index(tmp_path)
    cls = index.nodes["pkg.m", "C"]
    assert index.base_of("pkg.m", cls, cls.bases[0]) == ("pkg.m", "Error")


def test_a_partly_read_all_re_exporting_the_same_class_still_links_through_a_hub(tmp_path: Path):
    again = "from .a import Error\n__all__ = []\n__all__ += sorted(x for x in [])\n"
    hub = "from .a import Error\nfrom .b import *\n"
    m = "from .hub import Error\n" + CHILD
    assert _base_of_c(tmp_path, m, hub=hub, b=again) == "a"


def test_the_report_does_not_put_a_child_under_the_hidden_class(tmp_path: Path):
    sources = {
        "a.py": ERR + "class One(Error): pass\nclass Two(Error): pass\n",
        "b.py": "__all__ = []\n" + ERR,
        "m.py": "from .a import *\nfrom .b import *\nclass C(Error): pass\n",
    }
    assert _families(_report(tmp_path, sources)) == {
        ("Error", "pkg.a", ("C", "Error", "One", "Two"))
    }

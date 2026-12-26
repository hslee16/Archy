"""Tests for conventions: moduleview."""

from __future__ import annotations

import ast
from pathlib import Path
from textwrap import indent

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_render_conventions import _module_view_to_text
from archy.conventions import compute_module_view
from tests.conventions_helpers import (
    _nested_model_project,
    _new_project,
    _project,
    _src_import_project,
)


@pytest.mark.parametrize(
    "statement",
    [
        "from infra import cfg\n",
        "from infra.cfg import helper\n",
        "import infra.cfg\n",
        "import infra.cfg as config\n",
    ],
)
def test_module_view_src_rewrite_imports(tmp_path: Path, statement: str):
    root = _src_import_project(tmp_path)
    (root / "src" / "main.py").write_text(statement, encoding="utf-8")
    assert compute_module_view(root, "src.main").imports_internal == ("src.infra.cfg",)
    assert compute_module_view(root, "src.infra.cfg").imported_by == ("src.main",)


def test_module_view_src_rewrite_reexport(tmp_path: Path):
    root = _src_import_project(tmp_path, reexport=True)
    assert compute_module_view(root, "src.main").imports_internal == ("src.infra.cfg",)
    assert compute_module_view(root, "src.infra.cfg").imported_by == ("src.infra", "src.main")


@pytest.mark.parametrize("statement", ["import logging\n", "from logging import getLogger\n"])
def test_module_view_src_rewrite_preserves_stdlib(tmp_path: Path, statement: str):
    root = _src_import_project(tmp_path)
    (root / "src" / "logging.py").write_text("", encoding="utf-8")
    (root / "src" / "main.py").write_text(statement, encoding="utf-8")
    assert compute_module_view(root, "src.main").imports_internal == ()
    assert compute_module_view(root, "src.logging").imported_by == ()


def test_module_view_src_rewrite_preserves_top_level_package(tmp_path: Path):
    root = _src_import_project(tmp_path, reexport=True)
    infra = root / "infra"
    infra.mkdir()
    (infra / "__init__.py").write_text("def helper(): return 2\n", encoding="utf-8")
    (infra / "cfg.py").write_text("def helper(): return 3\n", encoding="utf-8")
    assert compute_module_view(root, "src.main").imports_internal == ("infra",)
    assert compute_module_view(root, "src.infra.cfg").imported_by == ()
    assert compute_module_view(root, "src.infra").imports_internal == ("infra.cfg",)


@pytest.mark.parametrize("statement", ["from .mod import Thing\n", "from . import Thing\n"])
def test_module_view_src_rewrite_preserves_relative_namespace_import(
    tmp_path: Path, statement: str
):
    # ns has no __init__.py; its name is absent from known modules. A same-named
    # src.ns must not redirect the already-resolved relative import.
    for prefix in ("ns", "src/ns"):
        pkg = tmp_path / prefix / "pkg"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("from .mod import Thing\n", encoding="utf-8")
        (pkg / "mod.py").write_text("class Thing: pass\n", encoding="utf-8")
    (tmp_path / "src" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "ns" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "ns" / "pkg" / "user.py").write_text(statement, encoding="utf-8")
    view = compute_module_view(tmp_path, "ns.pkg.user", extra_roots=("ns",))
    assert view.imports_internal == ("ns.pkg.mod",)


def test_module_view_src_rewrite_drops_only_the_importer(tmp_path: Path):
    root = _src_import_project(tmp_path)
    (root / "src" / "infra" / "cfg.py").write_text(
        "from infra import cfg, other\n", encoding="utf-8"
    )
    (root / "src" / "infra" / "other.py").write_text("", encoding="utf-8")
    assert compute_module_view(root, "src.infra.cfg").imports_internal == ("src.infra.other",)


def test_nested_model_module_view_lists_only_module_definitions(tmp_path: Path):
    root = _nested_model_project(tmp_path)
    # The fixture itself must hold a nested class and a method, or this proves nothing.
    model = ast.parse((root / "pkg" / "users.py").read_text()).body[0]
    assert isinstance(model, ast.ClassDef)
    assert any(isinstance(node, ast.ClassDef) for node in model.body)
    assert any(isinstance(node, ast.FunctionDef) for node in model.body)
    view = compute_module_view(root, "pkg.users")
    assert view.classes == ("UsersModel",)
    assert view.functions == ()
    assert view.suffix_families == ("Model",)
    result = CliRunner().invoke(main, ["conventions", str(root), "--module", "pkg.users"])
    assert result.exit_code == 0
    assert "COMPLETE" in result.output
    assert "UsersModel" in result.output
    assert "Meta" not in result.output
    assert "save" not in result.output


def test_nested_model_headers_do_not_claim_a_meta_mirror(tmp_path: Path):
    root = _nested_model_project(tmp_path)
    result = CliRunner().invoke(main, ["conventions", str(root), "--emit-headers"])
    assert result.exit_code == 0
    assert "UsersModel" in result.output
    assert "OrdersModel" in result.output
    assert "Meta" not in result.output
    assert "archy:mirrored-by" not in result.output


@pytest.mark.parametrize(
    ("block", "depth"),
    [
        ("{body}", 0),
        ("if TYPE_CHECKING:\n{body}", 1),
        ("if enabled:\n    pass\nelse:\n{body}", 1),
        ("try:\n{body}except ImportError:\n    pass\n", 1),
        ("try:\n    pass\nexcept ImportError:\n{body}", 1),
        ("try:\n    pass\nexcept ImportError:\n    pass\nelse:\n{body}", 1),
        ("try:\n    pass\nfinally:\n{body}", 1),
        ("with context():\n{body}", 1),
        ("for item in items:\n{body}", 1),
        ("while enabled:\n    pass\nelse:\n{body}", 1),
        ("match value:\n    case 1:\n{body}", 2),
    ],
)
def test_module_scope_definitions_stop_at_class_and_function_bodies(
    tmp_path: Path, block: str, depth: int
):
    body = (
        "class Public:\n"
        "    class Hidden: pass\n"
        "    def method(self): pass\n"
        "    async def async_method(self): pass\n"
        "def function():\n"
        "    class Local: pass\n"
        "    def nested(): pass\n"
        "async def coroutine():\n"
        "    async def nested_async(): pass\n"
    )
    root = _project(tmp_path, {"scope.py": block.format(body=indent(body, "    " * depth))})
    view = compute_module_view(root, "pkg.scope")
    assert view.classes == ("Public",)
    assert view.functions == ("coroutine", "function")


def test_module_view_refusal_suggests_modules_containing_the_name(tmp_path: Path):
    root = _new_project(tmp_path, {"risk.py": "", "risk_utils.py": ""})
    with pytest.raises(LookupError) as caught:
        compute_module_view(root, "risk")
    assert str(caught.value) == (
        f"no module 'risk' under {root}; did you mean pkg.risk, pkg.risk_utils?"
    )


def test_module_view_refusal_suggests_the_spelling_it_was_probably_meant_to_be(tmp_path: Path):
    """`pkg.risj` is in no module name, so this is answered by the misspelling leg."""
    root = _new_project(tmp_path, {"risk.py": ""})
    with pytest.raises(LookupError) as caught:
        compute_module_view(root, "pkg.risj")
    assert str(caught.value) == f"no module 'pkg.risj' under {root}; did you mean pkg.risk?"


def test_module_view_refusal_with_no_near_miss_names_none(tmp_path: Path):
    root = _new_project(tmp_path, {"risk.py": ""})
    with pytest.raises(LookupError) as caught:
        compute_module_view(root, "elsewhere.thing")
    assert str(caught.value) == f"no module 'elsewhere.thing' under {root}"


def test_module_view_answers_a_negative(tmp_path: Path):
    """The whole point. "Does `risk` import `hotspots`?" is answered by the
    ABSENCE of hotspots from a complete list; against the ranked report the same
    question scored zero, because `150; showing 12` makes absence meaningless."""
    root = _project(
        tmp_path,
        {
            "risk.py": "from pkg.instability import inst\n",
            "instability.py": "def inst(): ...\n",
            "hotspots.py": "def hot(): ...\n",
        },
    )
    view = compute_module_view(root, "pkg.risk")
    assert view.imports_internal == ("pkg.instability",)
    assert "pkg.hotspots" not in view.imports_internal


def test_module_view_resolves_relative_imports(tmp_path: Path):
    """A relative import is invisible to a plain name match, so an unresolved one
    would answer "no, it does not import that" about a module that plainly
    does -- the worst error a negative-answering lookup can make."""
    root = _project(
        tmp_path,
        {
            "a.py": "from . import b\nfrom .c import thing\n",
            "b.py": "",
            "c.py": "def thing(): ...\n",
        },
    )
    view = compute_module_view(root, "pkg.a")
    assert set(view.imports_internal) == {"pkg.b", "pkg.c"}


def test_module_view_resolves_relative_imports_inside_a_package_init(tmp_path: Path):
    """A package's own `__init__.py` is its own `__package__`, so `from . import x`
    there means the sibling INSIDE it. Stripping a level as if it were a plain
    submodule resolved to a name no module has, and the unknown name was then
    filtered out silently -- a false negative in the aggregating `__init__.py`
    that is the commonest place in a project to write a relative import."""
    root = _project(
        tmp_path, {"sub/__init__.py": "from . import x\n", "sub/x.py": "def f(): ...\n"}
    )
    assert compute_module_view(root, "pkg.sub").imports_internal == ("pkg.sub.x",)


def test_module_view_attributes_a_submodule_import_to_the_submodule(tmp_path: Path):
    """`from pkg import mod` is an edge to the MODULE, not to the package.

    Recording both made the lookup disagree with archy's own dependency graph:
    it reported `archy.install.base` importing `archy.install`, which `archy
    impact` says nothing does. A false positive is as corrosive here as a false
    negative, since the whole claim is that this list can be trusted exactly.
    """
    root = _project(
        tmp_path,
        {"sub/__init__.py": "", "sub/mod.py": "", "a.py": "from pkg.sub import mod\n"},
    )
    assert compute_module_view(root, "pkg.a").imports_internal == ("pkg.sub.mod",)


def test_module_view_falls_back_to_the_package_for_a_symbol_import(tmp_path: Path):
    """`from pkg import Symbol` really does import the package: no imported name
    is a module, so the package is what gets executed. The fallback exists for
    this case and must not be lost to the submodule rule above."""
    root = _project(
        tmp_path,
        {"sub/__init__.py": "class Thing: pass\n", "a.py": "from pkg.sub import Thing\n"},
    )
    assert compute_module_view(root, "pkg.a").imports_internal == ("pkg.sub",)


def test_module_view_follows_a_package_reexport_to_the_defining_module(tmp_path: Path):
    """`from pkg import Symbol` where the package re-exports Symbol is an edge to
    the module that DEFINES it, which is what `archy impact` reports.

    Reproduced on archy's own source before the fix: `archy/cli.py` does `from
    archy.install import run_install`, `archy/install/__init__.py` re-exports it
    from `archy.install.runner`, and the view said cli did not import runner
    while the dependency graph said it did. A false negative is the worst error
    this lookup can make, since its whole claim is that absence is an answer.
    """
    root = _project(
        tmp_path,
        {
            "sub/__init__.py": "from pkg.sub.impl import run\n",
            "sub/impl.py": "def run(): ...\n",
            "a.py": "from pkg.sub import run\n",
        },
    )
    view = compute_module_view(root, "pkg.a")
    assert view.imports_internal == ("pkg.sub.impl",)
    assert compute_module_view(root, "pkg.sub.impl").imported_by == ("pkg.a", "pkg.sub")


@pytest.mark.parametrize("collision", [False, True], ids=["plain", "collision"])
def test_module_view_renamed_reexport_chain_follows_the_source_name(
    tmp_path: Path, collision: bool
):
    """The local Helper alias must still follow Impl through pkg.sub (#742)."""
    init = "from .impl import Impl\n"
    if collision:
        init += "from .other import Helper\n"
    root = _project(
        tmp_path,
        {
            "__init__.py": "from .sub import Impl as Helper\n",
            "sub/__init__.py": init,
            "sub/impl.py": "class Impl: pass\n",
            "sub/other.py": "class Helper: pass\n",
            "user.py": "from pkg import Helper\n",
        },
    )

    # Hand-written from CPython's pkg.Helper.__module__, not the graph resolver.
    assert compute_module_view(root, "pkg.user").imports_internal == ("pkg.sub.impl",)
    assert "pkg.user" in compute_module_view(root, "pkg.sub.impl").imported_by
    assert "pkg.user" not in compute_module_view(root, "pkg.sub.other").imported_by


def test_module_view_reports_a_name_defined_in_the_package_init(tmp_path: Path):
    """`from . import NAME` where NAME lives in the `__init__.py` itself imports
    the PACKAGE. Suppressing the package fallback for every bare relative import
    made this report no imports at all, while `archy impact` reported the edge.
    The sibling-module case is already handled by preferring a real submodule,
    so the suppression bought nothing and cost a false negative.
    """
    root = _project(tmp_path, {"sub.py": "from . import DIRECT\n"})
    (tmp_path / "pkg" / "__init__.py").write_text("DIRECT = 1\n")
    assert compute_module_view(root, "pkg.sub").imports_internal == ("pkg",)
    assert compute_module_view(root, "pkg").imported_by == ("pkg.sub",)


def test_module_view_drops_a_relative_import_past_the_project_root(tmp_path: Path):
    """`from ... import x` in a shallow package escapes the root. Python rejects
    it at runtime and `graph._resolve_relative_base` drops it; emitting the bare
    suffix instead would invent an edge to whatever top-level module shares the
    name."""
    root = _project(tmp_path, {"a.py": "from ... import b\n", "b.py": ""})
    assert compute_module_view(root, "pkg.a").imports_internal == ()


def test_module_view_ignores_a_reexport_from_outside_the_package(tmp_path: Path):
    """Only a SELF-referential import re-exports. `graph._reexport_source` skips
    anything else, and treating a cross-package import as a re-export routed
    `from pkgA import Thing` straight to `pkgB.impl` and reported NOTHING
    importing `pkgA` -- while `archy impact` reports the `pkgA` edge. The
    existing re-export test only covers the same-package case, where the two
    rules happen to agree, so the divergence was invisible.
    """
    pkg_b = tmp_path / "pkgB"
    pkg_b.mkdir()
    (pkg_b / "__init__.py").write_text("")
    (pkg_b / "impl.py").write_text("class Thing: ...\n")
    pkg_a = tmp_path / "pkgA"
    pkg_a.mkdir()
    (pkg_a / "__init__.py").write_text("from pkgB.impl import Thing\n")
    (tmp_path / "consumer.py").write_text("from pkgA import Thing\n")
    assert compute_module_view(tmp_path, "consumer").imports_internal == ("pkgA",)
    assert compute_module_view(tmp_path, "pkgA").imported_by == ("consumer",)


def test_module_view_sees_plain_import_statements(tmp_path: Path):
    root = _project(tmp_path, {"a.py": "import pkg.b\n", "b.py": ""})
    assert compute_module_view(root, "pkg.a").imports_internal == ("pkg.b",)


def test_module_view_says_why_a_module_was_set_aside(tmp_path: Path):
    """A set-aside module must say so. Otherwise its emptiness reads as
    "nothing to report" when the truth is "not looked at"."""
    root = _project(tmp_path, {"tests/__init__.py": "", "tests/test_it.py": "def test_x(): ...\n"})
    assert "--include-tests" in compute_module_view(root, "pkg.tests.test_it").status
    assert compute_module_view(root, "pkg.tests.test_it", include_tests=True).status == "censused"


def test_module_view_counts_test_importers_even_when_tests_are_set_aside(tmp_path: Path):
    """ "Who imports me" is a question about the whole project. A module imported
    only by tests IS imported, and reporting it as unused because tests were set
    aside would be a false negative of exactly the kind this view prevents."""
    root = _project(
        tmp_path,
        {
            "thing.py": "def f(): ...\n",
            "tests/__init__.py": "",
            "tests/test_thing.py": "from pkg.thing import f\n",
        },
    )
    view = compute_module_view(root, "pkg.thing")
    assert view.imported_by == ("pkg.tests.test_thing",)


def test_module_view_suggests_near_matches_for_an_unknown_module(tmp_path: Path):
    root = _project(tmp_path, {"layers.py": ""})
    with pytest.raises(LookupError, match=r"pkg\.layers"):
        compute_module_view(root, "layers")


def test_module_view_drops_complete_claim_when_an_importer_is_unparsed(tmp_path: Path):
    # #666: an unparsable importer must not leave ModuleView claiming COMPLETE
    # with a truncated imported_by list. A SyntaxError fixture (always invalid)
    # stands in for newer syntax this interpreter cannot parse.
    project = _project(
        tmp_path,
        {
            "store.py": "class Store: pass\n",
            "cli.py": "from pkg.store import Store\n",
            # Final content: imports store so a successful parse would list it,
            # then a SyntaxError so this interpreter skips the module (#666).
            "cache.py": "from pkg.store import Store\n\ndef broken(\n",
        },
    )
    view = compute_module_view(project, "pkg.store")
    dumped = view.model_dump()
    assert dumped["census_complete"] is False
    assert list(dumped["imported_by"]) == ["pkg.cli"]
    assert [u["module"] for u in dumped["unparsed_modules"]] == ["pkg.cache"]
    assert all("python" in u and "reason" in u and "path" in u for u in dumped["unparsed_modules"])
    text = _module_view_to_text(view)
    assert "every list above is COMPLETE" not in text
    assert "pkg.cache" in text
    assert "INCOMPLETE" in text


def test_module_view_of_an_unparsed_module_names_the_skip_not_lookuperror(tmp_path: Path):
    project = _project(tmp_path, {"cache.py": "def broken(\n"})
    view = compute_module_view(project, "pkg.cache")
    dumped = view.model_dump()
    assert dumped["census_complete"] is False
    assert dumped["module"] == "pkg.cache"
    assert "could not be parsed" in dumped["status"]
    assert dumped["unparsed_modules"][0]["module"] == "pkg.cache"
    assert list(dumped["classes"]) == []


def test_module_view_sees_an_importer_hidden_behind_a_latin1_cookie(tmp_path: Path):
    """A Latin-1 module with a coding cookie died in read_text as a
    UnicodeDecodeError and silently vanished from a COMPLETE "imported by"
    answer, which is exactly the answer an agent acts on (#649)."""
    root = tmp_path
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    legacy = (
        '# -*- coding: latin-1 -*-\nGREETING = "Ol\xe1, caf\xe9"\nfrom pkg.store import Store\n'
    )
    legacy_path = pkg / "legacy.py"
    legacy_path.write_bytes(legacy.encode("latin-1"))
    with pytest.raises(UnicodeDecodeError):
        legacy_path.read_bytes().decode("utf-8")  # the fixture must exercise the bug
    (pkg / "store.py").write_text("class Store:\n    pass\n")
    view = compute_module_view(root, "pkg.store")
    assert view.imported_by == ("pkg.legacy",)


def test_module_view_resolves_a_file_path_to_its_module(tmp_path: Path):
    """The agent that just read `pkg/core.py` asks for its census by that path
    and gets the census, not a refusal. The expected values below are the
    fixture's own contents, asserted directly; the parity assertions the
    issue asks for (same view as the dotted name, on model_dump() and on the
    CLI text) come after them, so they cannot pass on an empty view."""
    root = _project(
        tmp_path,
        {
            "core.py": (
                "from pkg.helper import assist\n\nclass Core:\n    pass\n\ndef run():\n    ...\n"
            ),
            "helper.py": "def assist():\n    ...\n",
            "user.py": "from pkg.core import Core\n",
        },
    )
    view = compute_module_view(root, "pkg/core.py")
    assert view.module == "pkg.core"
    assert view.classes == ("Core",)
    assert view.functions == ("run",)
    assert view.imports_internal == ("pkg.helper",)
    assert view.imported_by == ("pkg.user",)
    by_name = compute_module_view(root, "pkg.core")
    assert view.model_dump() == by_name.model_dump()
    assert _module_view_to_text(view) == _module_view_to_text(by_name)


def test_module_view_resolves_an_init_path_to_its_package(tmp_path: Path):
    """A package is its `__init__.py`: the path names the package itself."""
    root = _project(
        tmp_path,
        {"sub/__init__.py": "class Thing:\n    pass\n", "sub/mod.py": ""},
    )
    view = compute_module_view(root, "pkg/sub/__init__.py")
    assert view.module == "pkg.sub"
    assert view.classes == ("Thing",)


def test_module_view_refusal_for_a_mistyped_path_names_the_module(tmp_path: Path):
    """`pkg/cor.py` names no file, so it still refuses, but the hint names the
    module the path was probably meant to be, not another path to guess at."""
    root = _new_project(tmp_path, {"core.py": ""})
    with pytest.raises(LookupError) as caught:
        compute_module_view(root, "pkg/cor.py")
    assert str(caught.value) == (f"no module 'pkg/cor.py' under {root}; did you mean pkg.core?")

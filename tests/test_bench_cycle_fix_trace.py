"""`bench/cycle_fix_trace.py`: is a deleted import line on a circle of imports (#1262)?

Every tree here is a few files in memory, and each expected chain was written out
by hand from them.
"""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path

import pytest

from tests import affected_recall_helpers  # noqa: F401  (puts `bench/` on `sys.path`)

cf = importlib.import_module("cycle_fix")
tr = importlib.import_module("cycle_fix_trace")


def tree(**files: str) -> dict[str, bytes]:
    """`pkg__a="..."` is the file `pkg/a.py`; every directory named is a package
    unless the test gives its own `__init__`."""
    sources = {name.replace("__", "/") + ".py": text.encode() for name, text in files.items()}
    for path in list(sources):
        parts = path.split("/")[:-1]
        for depth in range(1, len(parts) + 1):
            sources.setdefault("/".join([*parts[:depth], "__init__.py"]), b"")
    return sources


def said(sources: dict[str, bytes], path: str, *lines: int) -> dict:
    return tr.trace(sources, {path: list(lines)})


# --- names ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("pkg/a.py", "pkg.a"),
        ("pkg/__init__.py", "pkg"),
        ("pkg/sub/__init__.py", "pkg.sub"),
        ("pkg/sub/deep.py", "pkg.sub.deep"),
        ("loose/tool.py", "tool"),
        ("script.py", "script"),
    ],
)
def test_a_file_is_named_from_the_topmost_package_that_holds_it(path, expected):
    """`loose/` has no `__init__.py`, so `loose/tool.py` is the module `tool`."""
    files = frozenset(
        ["pkg/__init__.py", "pkg/a.py", "pkg/sub/__init__.py", "pkg/sub/deep.py", "loose/tool.py"]
    )
    assert tr.module_name(path, files | {"script.py"}) == expected


def test_a_source_directory_is_split_into_what_holds_it_and_its_own_name():
    assert tr._split("lib/ansible") == ("lib/", "ansible/")
    assert tr._split("torch") == ("", "torch/")
    assert tr._split("python_modules/dagster/dagster/") == ("python_modules/dagster/", "dagster/")


# --- circles -------------------------------------------------------------------------


def test_two_modules_that_import_each_other_are_a_circle():
    sources = tree(pkg__a="import os\nfrom pkg import b\n", pkg__b="from pkg import a\n")
    assert said(sources, "pkg/a.py", 2) == {
        "internal": 1,
        "on_circle": True,
        "chain": [["pkg.a", "pkg.b", "top"], ["pkg.b", "pkg.a", "top"]],
        "unparsed": 0,
    }


def test_an_import_nothing_leads_back_from_is_on_no_circle():
    sources = tree(pkg__a="from pkg import b\n", pkg__b="import os\n")
    assert said(sources, "pkg/a.py", 1) == {
        "internal": 1,
        "on_circle": False,
        "chain": None,
        "unparsed": 0,
    }


def test_only_the_deleted_line_is_asked_about():
    """Line 1 imports `b`, which imports `a` back; line 2 imports `c`, which does not."""
    sources = tree(
        pkg__a="from pkg import b\nfrom pkg import c\n", pkg__b="from pkg import a\n", pkg__c=""
    )
    assert said(sources, "pkg/a.py", 2)["on_circle"] is False
    assert said(sources, "pkg/a.py", 1)["on_circle"] is True
    assert said(sources, "pkg/a.py", 1, 2)["internal"] == 2


@pytest.mark.parametrize(
    ("back", "how"),
    [
        ("def f():\n    from pkg import a\n", "function"),
        ("async def f():\n    import pkg.a\n", "function"),
        ("class C:\n    def f(self):\n        import pkg.a\n", "function"),
        ("class C:\n    import pkg.a\n", "top"),
        (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg import a\n",
            "type_checking",
        ),
        ("import typing\nif typing.TYPE_CHECKING:\n    import pkg.a\n", "type_checking"),
        ("def f():\n    if TYPE_CHECKING:\n        import pkg.a\n", "type_checking"),
        ("X = 1\nif X:\n    pass\nelse:\n    import pkg.a\n", "top"),
        ("T = 1\nif TYPE_CHECKING:\n    pass\nelse:\n    import pkg.a\n", "top"),
    ],
)
def test_an_import_in_a_function_or_under_type_checking_closes_a_circle_and_is_named(back, how):
    sources = tree(pkg__a="from pkg import b\n", pkg__b=back)
    result = said(sources, "pkg/a.py", 1)
    assert result["on_circle"] is True
    assert result["chain"][1] == ["pkg.b", "pkg.a", how]


def test_a_circle_is_followed_through_as_many_modules_as_it_has_and_the_shortest_is_given():
    """a -> b -> c -> d -> a, and also c -> a: the chain given is the three-step one."""
    sources = tree(
        pkg__a="from pkg import b\n",
        pkg__b="from pkg import c\n",
        pkg__c="from pkg import d\nfrom pkg import a\n",
        pkg__d="from pkg import a\n",
    )
    assert said(sources, "pkg/a.py", 1)["chain"] == [
        ["pkg.a", "pkg.b", "top"],
        ["pkg.b", "pkg.c", "top"],
        ["pkg.c", "pkg.a", "top"],
    ]
    longer = {**sources, "pkg/c.py": b"from pkg import d\n"}
    assert len(said(longer, "pkg/a.py", 1)["chain"]) == 4


def test_the_chain_given_is_the_shortest_and_not_the_first_one_followed_to_its_end():
    """From `b` two ways lead back to `a`: `b -> x -> a`, and `b -> y -> z -> a`.
    `y` is the later import of `b`, so a search that follows the last import first
    would give the longer way."""
    sources = tree(
        pkg__a="from pkg import b\n",
        pkg__b="from pkg import x\nfrom pkg import y\n",
        pkg__x="from pkg import a\n",
        pkg__y="from pkg import z\n",
        pkg__z="from pkg import a\n",
    )
    assert said(sources, "pkg/a.py", 1)["chain"] == [
        ["pkg.a", "pkg.b", "top"],
        ["pkg.b", "pkg.x", "top"],
        ["pkg.x", "pkg.a", "top"],
    ]


def test_a_way_that_comes_back_through_its_own_start_does_not_change_the_chain():
    """`b -> c`, `c -> b` and `c -> a`. The chain is `a -> b -> c -> a`; the import
    of `b` by `c` is on no way from `b` to `a`."""
    sources = tree(
        pkg__a="from pkg import b\n",
        pkg__b="from pkg import c\n",
        pkg__c="from pkg import b\nfrom pkg import a\n",
    )
    assert said(sources, "pkg/a.py", 1)["chain"] == [
        ["pkg.a", "pkg.b", "top"],
        ["pkg.b", "pkg.c", "top"],
        ["pkg.c", "pkg.a", "top"],
    ]


# --- what an import statement names ---------------------------------------------------


@pytest.mark.parametrize(
    ("statement", "target"),
    [
        ("from . import b\n", "pkg.sub.b"),
        ("from .b import X\n", "pkg.sub.b"),
        ("from .. import c\n", "pkg.c"),
        ("from ..c import X\n", "pkg.c"),
        ("import pkg.c\n", "pkg.c"),
        ("import pkg.c.missing.deeper\n", "pkg.c"),
        ("from pkg.c import X\n", "pkg.c"),
        ("from pkg import c\n", "pkg.c"),
        ("from pkg import X\n", "pkg"),
        ("import os, pkg.c\n", "pkg.c"),
    ],
)
def test_a_statement_names_the_module_it_imports(statement, target):
    sources = tree(pkg__sub__a=statement, pkg__sub__b="", pkg__c="")
    found, unparsed = tr.steps(sources)
    assert unparsed == []
    named = [step.target for step in found["pkg/sub/a.py"] if not step.package]
    assert named == [target]


def test_a_relative_import_in_a_package_file_starts_at_the_package_itself():
    """In `pkg/sub/__init__.py`, `.` is `pkg.sub`; in `pkg/sub/a.py` it is too."""
    sources = {
        **tree(pkg__sub__b=""),
        "pkg/sub/__init__.py": b"from . import b\nfrom .. import c\n",
    }
    sources["pkg/c.py"] = b""
    found, _ = tr.steps(sources)
    assert [step.target for step in found["pkg/sub/__init__.py"]] == ["pkg.sub.b", "pkg.c"]


def test_a_module_that_imports_itself_takes_no_step():
    sources = tree(pkg__a="import pkg.a\nfrom pkg import a\n")
    found, _ = tr.steps(sources)
    assert found["pkg/a.py"] == []
    result = said(sources, "pkg/a.py", 1, 2)
    assert (result["internal"], result["on_circle"]) == (0, False)


def test_an_import_of_the_standard_library_is_not_internal():
    sources = tree(pkg__a="import os\nimport json.decoder\n", pkg__b="from pkg import a\n")
    assert said(sources, "pkg/a.py", 1, 2) == {
        "internal": 0,
        "on_circle": False,
        "chain": None,
        "unparsed": 0,
    }


def test_each_deleted_line_of_a_statement_over_several_lines_is_counted():
    """The statement is lines 1 to 4; the diff's import pattern marks line 1 only,
    and a deleted line inside the statement finds it as well."""
    text = "from pkg.b import (\n    X,\n    Y,\n)\nimport os\n"
    sources = tree(pkg__a=text, pkg__b="from pkg import a\n")
    assert said(sources, "pkg/a.py", 1)["internal"] == 1
    assert said(sources, "pkg/a.py", 3)["on_circle"] is True
    assert said(sources, "pkg/a.py", 2, 3, 5)["internal"] == 2


# --- the `__init__` a submodule import runs --------------------------------------------


def test_importing_a_submodule_runs_its_package_and_that_can_close_a_circle():
    """`tool` imports `pkg.sub.enums`; no statement leads back from `enums`. But the
    import runs `pkg/sub/__init__.py`, which imports `tool`."""
    sources = tree(tool="from pkg.sub import enums\n", pkg__sub__enums="")
    sources["pkg/sub/__init__.py"] = b"import tool\n"
    assert said(sources, "tool.py", 1) == {
        "internal": 1,
        "on_circle": True,
        "chain": [["tool", "pkg.sub", "top, package"], ["pkg.sub", "tool", "top"]],
        "unparsed": 0,
    }


def test_a_package_step_in_the_middle_of_a_chain_closes_a_circle_too():
    """vault -> constants -> (splitter, so `parsing/__init__`) -> vault."""
    sources = tree(
        app__vault="from app import constants\n",
        app__constants="from app.parsing import splitter\n",
        app__parsing__splitter="",
    )
    sources["app/parsing/__init__.py"] = b"from app import vault\n"
    assert said(sources, "app/vault.py", 1)["chain"] == [
        ["app.vault", "app.constants", "top"],
        ["app.constants", "app.parsing", "top, package"],
        ["app.parsing", "app.vault", "top"],
    ]


def test_every_package_above_the_submodule_is_run_and_not_only_the_nearest():
    """`tool` imports `pkg.sub.enums`. Only `pkg/__init__.py`, two levels up,
    imports `tool`."""
    sources = tree(tool="import pkg.sub.enums\n", pkg__sub__enums="")
    sources["pkg/__init__.py"] = b"import tool\n"
    assert said(sources, "tool.py", 1)["chain"] == [
        ["tool", "pkg", "top, package"],
        ["pkg", "tool", "top"],
    ]


def test_a_longer_chain_of_statements_is_given_before_a_shorter_one_through_a_package():
    """`a` imports `b` (deleted). `b` imports `pkg.sub.leaf`, which runs
    `pkg/sub/__init__.py`, which imports `a`: two steps back, one of them a
    package's. `b` also imports `c`, `c` imports `d`, `d` imports `a`: three steps
    back, all statements. The rule asks for a circle of statements first."""
    sources = tree(
        a="import b\n",
        b="import pkg.sub.leaf\nimport c\n",
        c="import d\n",
        d="import a\n",
        pkg__sub__leaf="",
    )
    sources["pkg/sub/__init__.py"] = b"import a\n"
    assert said(sources, "a.py", 1)["chain"] == [
        ["a", "b", "top"],
        ["b", "c", "top"],
        ["c", "d", "top"],
        ["d", "a", "top"],
    ]
    without = {**sources, "d.py": b""}
    assert said(without, "a.py", 1)["chain"] == [
        ["a", "b", "top"],
        ["b", "pkg.sub", "top, package"],
        ["pkg.sub", "a", "top"],
    ]


def test_a_pair_joined_by_a_statement_and_by_a_package_step_is_given_as_the_statement():
    """`tool` imports `pkg` by name and `pkg.sub`, which also runs `pkg`."""
    sources = tree(tool="import pkg.sub\nimport pkg\n", pkg__sub="")
    sources["pkg/__init__.py"] = b"import tool\n"
    assert said(sources, "tool.py", 2)["chain"] == [["tool", "pkg", "top"], ["pkg", "tool", "top"]]
    assert said(sources, "tool.py", 1)["chain"] == [
        ["tool", "pkg", "top, package"],
        ["pkg", "tool", "top"],
    ], "line 1 names `pkg.sub`, and reaches `pkg` only by running it"


def test_a_pair_in_a_longer_chain_is_given_as_its_statement_too():
    """`y` reaches `z` only by running it, on the way to `z.deep`. The way back is
    `z`, `x`, `pkg`, `y`, and `x` both imports `pkg` by name and runs it for
    `pkg.sub`: the chain gives the statement."""
    sources = tree(x="import pkg.sub\nimport pkg\n", y="import z.deep\n", pkg__sub="", z__deep="")
    sources["pkg/__init__.py"] = b"import y\n"
    sources["z/__init__.py"] = b"import x\n"
    assert said(sources, "y.py", 1)["chain"] == [
        ["y", "z", "top, package"],
        ["z", "x", "top"],
        ["x", "pkg", "top"],
        ["pkg", "y", "top"],
    ]


def test_a_package_step_is_tried_only_after_every_statement_with_package_steps_allowed():
    """Line 1 of `a` names `pkg.sub` and so runs `pkg`, which imports `a`: a way
    back for the package step. But the statement itself has one too, once package
    steps count (`pkg.sub` runs `q` for `q.r`, and `q` imports `a`), and the
    statement is the one given."""
    sources = tree(a="import pkg.sub\n", pkg__sub="import q.r\n", q__r="")
    sources["pkg/__init__.py"] = b"import a\n"
    sources["q/__init__.py"] = b"import a\n"
    assert said(sources, "a.py", 1)["chain"] == [
        ["a", "pkg.sub", "top"],
        ["pkg.sub", "q", "top, package"],
        ["q", "a", "top"],
    ]


def test_a_chain_of_statements_is_given_before_one_through_a_package():
    sources = tree(tool="from pkg.sub import enums\n", pkg__sub__enums="import tool\n")
    sources["pkg/sub/__init__.py"] = b"import tool\n"
    assert said(sources, "tool.py", 1)["chain"] == [
        ["tool", "pkg.sub.enums", "top"],
        ["pkg.sub.enums", "tool", "top"],
    ]


def test_a_module_does_not_step_to_its_own_package_by_importing_a_sibling():
    """`pkg/__init__` imports `coordinator`, which imports its sibling `const`.
    Importing `pkg.const` from inside `pkg` does not run `pkg` again, so nothing
    leads back to `pkg`."""
    sources = tree(pkg__coordinator="from pkg.const import X\n", pkg__const="X = 1\n")
    sources["pkg/__init__.py"] = b"from pkg.coordinator import C\n"
    assert said(sources, "pkg/__init__.py", 1)["on_circle"] is False
    found, _ = tr.steps(sources)
    assert [step.target for step in found["pkg/coordinator.py"]] == ["pkg.const"]


def test_a_statement_that_names_its_own_package_is_an_import_of_it():
    """`from pkg import X` inside `pkg.m`, with `pkg/__init__` importing `m`: the
    usual circular import, and here a statement says it."""
    sources = tree(pkg__m="from pkg import X\n")
    sources["pkg/__init__.py"] = b"from pkg.m import Y\nX = 1\n"
    assert said(sources, "pkg/m.py", 1)["chain"] == [
        ["pkg.m", "pkg", "top"],
        ["pkg", "pkg.m", "top"],
    ]


# --- what the trace cannot say ---------------------------------------------------------

PYTHON_2 = b"print 'hello'\nfrom pkg import a\n"


def test_a_deleted_file_that_does_not_parse_leaves_everything_unsaid():
    sources = {**tree(pkg__b="from pkg import a\n"), "pkg/a.py": PYTHON_2}
    assert said(sources, "pkg/a.py", 2) == {
        "internal": None,
        "on_circle": None,
        "chain": None,
        "unparsed": 1,
    }


def test_no_chain_in_a_tree_with_an_unparsed_file_is_unsaid_and_a_chain_found_is_said():
    """`b` would close the circle and does not parse: the trace cannot say "no"."""
    blind = {**tree(pkg__a="from pkg import b\n"), "pkg/b.py": PYTHON_2}
    assert said(blind, "pkg/a.py", 1) == {
        "internal": 1,
        "on_circle": None,
        "chain": None,
        "unparsed": 1,
    }
    seen = {
        **tree(pkg__a="from pkg import b\n", pkg__b="from pkg import a\n"),
        "pkg/c.py": PYTHON_2,
    }
    assert said(seen, "pkg/a.py", 1)["on_circle"] is True


def test_a_deleted_file_that_is_not_in_the_tree_leaves_everything_unsaid():
    assert said(tree(pkg__a=""), "pkg/gone.py", 1)["on_circle"] is None


# --- the parent's files ----------------------------------------------------------------


def _git(where: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_the_files_read_are_the_parents_and_start_at_the_source_directory(tmp_path, monkeypatch):
    clone = tmp_path / "toy"
    (clone / "lib" / "pkg").mkdir(parents=True)
    _git(clone, "init", "-q")
    _git(clone, "config", "user.email", "t@example.invalid")
    _git(clone, "config", "user.name", "t")
    (clone / "lib" / "pkg" / "a.py").write_text("from pkg import b\n")
    (clone / "lib" / "pkg" / "b.py").write_text("from pkg import a\n")
    (clone / "lib" / "pkg" / "__init__.py").write_text("")
    (clone / "lib" / "pkg" / "notes.txt").write_text("not python\n")
    (clone / "elsewhere.py").write_text("X = 1\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "parent")
    (clone / "lib" / "pkg" / "a.py").write_text("X = 1\n")
    _git(clone, "commit", "-q", "-am", "fix")
    monkeypatch.setattr(tr, "CLONES", tmp_path)
    unit = {"project": "toy", "commit": _git(clone, "rev-parse", "HEAD"), "deleted": {"a.py": [1]}}
    sources = tr.parent_sources(unit, "lib/pkg")
    assert sources == {
        "pkg/__init__.py": b"",
        "pkg/a.py": b"from pkg import b\n",
        "pkg/b.py": b"from pkg import a\n",
    }
    assert tr._deleted(unit, "lib/pkg") == {"pkg/a.py": [1]}
    assert tr.trace(sources, tr._deleted(unit, "lib/pkg"))["on_circle"] is True


# --- the committed trace and the labels --------------------------------------------------


def _committed() -> tuple[dict[str, dict], dict[str, dict]]:
    return json.loads(tr.TRACE.read_text())["commits"], json.loads(cf.LABELS.read_text())


def test_every_focused_commit_of_the_sample_has_a_trace():
    traced, _ = _committed()
    assert sorted(traced) == sorted(cf.key(unit) for unit in cf.units() if cf.focused(unit))


def test_a_commit_the_trace_finds_on_a_circle_is_labelled_a_cycle_fix():
    """The mechanical half of the label rule, held against the committed labels."""
    traced, labelled = _committed()
    on_circle = [name for name in labelled if traced[name]["on_circle"]]
    assert len(on_circle) >= 30, "the trace found circles to hold the labels against"
    assert {labelled[name]["label"] for name in on_circle} == {cf.REAL}


def test_a_cycle_fix_the_trace_finds_no_circle_for_is_in_doubt():
    """Where the parent parses and no chain leads back, the reader's label stands
    only as a doubtful one."""
    traced, labelled = _committed()
    real = [name for name, entry in labelled.items() if entry["label"] == cf.REAL]
    without = [name for name in real if traced[name]["on_circle"] is False]
    assert without, "the fixture has such a commit"
    assert all(labelled[name]["doubt"] for name in without)

"""Module resolution against CPython actually running the imports.

Each case writes a small package tree (subpackage, re-exports through
`__init__.py` with aliases and chains, absolute and relative consumers), builds
archy's graph, then executes every statement in CPython. Where an imported
object comes from (`__module__`, or the module's `__name__`) is the expected
edge target, and its `__name__` is the expected name on the edge.

`__init__.py` also re-exports submodules, and binds names its submodules have,
by import and by `def` (#1744, #1745). Each statement runs with nothing loaded,
since what one importer loads can rebind a name for the next.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import tempfile
import types
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.graph import build_graph
from archy.graph_resolve import resolve_relative_import
from tests.hegel_support import hegel_test

ROOT = "zroot"
PACKAGES = (ROOT, f"{ROOT}.sub")
# Modules that define functions and import nothing, so any import order works.
LEAVES = (f"{ROOT}.a", f"{ROOT}.b", f"{ROOT}.sub.c", f"{ROOT}.sub.d")
CONSUMERS = (f"{ROOT}.use", f"{ROOT}.sub.use2")
EXTERNAL_STATEMENTS = {
    "import os": ("os", None),
    "import json.decoder": ("json", None),
    "from os import sep": ("os", ("sep",)),
    "from os.path import join as j": ("os", ("path.join",)),
}


def leaf_of(module: str) -> str:
    return module.rpartition(".")[2]


def definitions(module: str) -> list[str]:
    stem = module.replace(".", "_")
    return [f"{stem}_0", f"{stem}_1"]


def package_of(module: str) -> str:
    return module if module in PACKAGES else module.rpartition(".")[0]


def spelled_from(tc: hegel.TestCase, importer: str, base: str, shapes: Counter[str]) -> str:
    """`base` as `importer` may write it: absolute, or relative with the right dots."""
    here = package_of(importer).split(".")
    target = base.split(".")
    common = common_prefix(here, target)
    if not tc.draw(gs.booleans()):
        shapes["absolute"] += 1
        return base
    level = len(here) - common + 1
    shapes[f"relative_{min(level, 2)}"] += 1
    return "." * level + ".".join(target[common:])


def common_prefix(here: list[str], target: list[str]) -> int:
    common = 0
    for mine, theirs in zip(here, target, strict=False):
        if mine != theirs:
            break
        common += 1
    return common


def offered_by(tc: hegel.TestCase, exports: dict[str, list[str]], base: str) -> list[str]:
    offered = exports.get(base) or definitions(base)
    # Favour what `base` itself re-exports, so chains are common.
    if len(offered) > 2 and tc.draw(gs.booleans()):
        return offered[2:]
    return offered


class Init:
    """One package's `__init__.py`, drawn a statement at a time."""

    def __init__(
        self,
        package: str,
        exports: dict[str, list[str]],
        chains: Chains,
        shapes: Counter[str],
    ) -> None:
        self.package = package
        self.exports = exports
        self.chains = chains
        self.shapes = shapes
        below = [m for m in LEAVES if m.startswith(f"{package}.")]
        self.bases = [*below, PACKAGES[1], PACKAGES[1]] if package == ROOT else below
        # Leaves only: with `sub` rebound, CPython refuses `import zroot.sub.c as m`.
        self.children = [leaf_of(m) for m in LEAVES if m.rpartition(".")[0] == package]
        self.exported = list(definitions(package))
        # `__init__` reading `from . import x` and also rebinding `x` is left out:
        # what it reads depends on the statement, and the oracle runs afterwards.
        self.read: set[str] = set()
        self.rebound: set[str] = set()
        self.statements: list[tuple[str, str]] = []

    def add(self, tc: hegel.TestCase, index: int) -> None:
        kind = tc.draw(gs.sampled_from(("name", "name", "module", "define")))
        if kind == "define":
            self.define(tc.draw(gs.sampled_from(self.children)))
            return
        base, name = self.draw_name(tc) if kind == "name" else self.draw_module(tc)
        # A repeated local name is deliberate: CPython keeps the last binding.
        renamed = f"r{index % 2}"
        local = tc.draw(gs.sampled_from((name, name, renamed, renamed, *self.children)))
        if not self.refused(base, name, local):
            self.reexport(tc, base, name, local)

    def define(self, local: str) -> None:
        if local in self.read:
            return
        self.rebound.add(local)
        self.shapes["defines_child"] += 1
        self.record(f"def {local}(): pass", local)

    def draw_name(self, tc: hegel.TestCase) -> tuple[str, str]:
        base = tc.draw(gs.sampled_from(self.bases))
        return base, tc.draw(gs.sampled_from(offered_by(tc, self.exports, base)))

    def draw_module(self, tc: hegel.TestCase) -> tuple[str, str]:
        if self.package == ROOT and tc.draw(gs.booleans()):
            self.shapes["module_from_sub"] += 1
            return PACKAGES[1], tc.draw(gs.sampled_from(("c", "d")))
        self.shapes["module_from_self"] += 1
        return self.package, tc.draw(gs.sampled_from(self.children))

    def refused(self, base: str, name: str, local: str) -> bool:
        """The shapes left out, noting what this statement reads and rebinds."""
        if base == PACKAGES[1] != self.package and name in self.chains.rebound_below:
            return True
        return self._refused_read(base, name, local) or self._refused_shadow(name, local)

    def _refused_read(self, base: str, name: str, local: str) -> bool:
        if base == self.package:
            if self.rebound & {name, local}:
                return True
            self.read.add(name)
        return False

    def _refused_shadow(self, name: str, local: str) -> bool:
        if local != name and local in self.children:
            if local in self.read:
                return True
            self.rebound.add(local)
            self.shapes["shadows_child"] += 1
        return False

    def reexport(self, tc: hegel.TestCase, base: str, name: str, local: str) -> None:
        clause = name if local == name else f"{name} as {local}"
        spelled = spelled_from(tc, self.package, base, self.shapes)
        if self.package != ROOT and local != name:
            self.chains.renamed_below.add(local)
        elif base == PACKAGES[1] and name in self.chains.renamed_below:
            self.chains.renamed.add(local)
        self.shapes["chain" if name not in definitions(base) else "reexport"] += 1
        self.record(f"from {spelled} import {clause}", local)

    def record(self, statement: str, local: str) -> None:
        self.statements.append((statement, "plain"))
        self.exported.append(local)


class Chains:
    """What the inner `__init__` did that the outer one's statements depend on."""

    def __init__(self) -> None:
        # Local names in the outer package that reach a leaf through two
        # `__init__`s, under a name the leaf does not use.
        self.renamed: set[str] = set()
        self.renamed_below: set[str] = set()
        # Names the inner package binds over its own submodules. The outer one
        # does not copy them: see `test_a_copy_taken_before_the_source_is_rebound`.
        self.rebound_below: set[str] = set()


class TreeDraw:
    """One package tree being drawn: what each module says, and what packages re-export."""

    def __init__(self, tc: hegel.TestCase, shapes: Counter[str]) -> None:
        self.tc = tc
        self.shapes = shapes
        self.exports: dict[str, list[str]] = {}
        self.source: dict[str, list[tuple[str, str]]] = {
            m: [] for m in (*PACKAGES, *LEAVES, *CONSUMERS)
        }
        self.chains = Chains()

    def package(self, package: str) -> None:
        init = Init(package, self.exports, self.chains, self.shapes)
        for index in range(self.tc.draw(gs.integers(0, 4))):
            init.add(self.tc, index)
        self.source[package] = init.statements
        self.exports[package] = list(dict.fromkeys(init.exported))
        if package != ROOT:
            self.chains.rebound_below |= init.rebound

    def consumer(self, consumer: str) -> None:
        for _ in range(self.tc.draw(gs.integers(1, 3))):
            form = self.tc.draw(gs.sampled_from(("from", "plain", "submodule", "star", "external")))
            statement = self._statement(consumer, form)
            self.shapes[form] += 1
            context = self.tc.draw(gs.sampled_from(("plain", "def", "guard")))
            self.shapes[context] += 1
            self.source[consumer].append((statement, context))

    def _statement(self, consumer: str, form: str) -> str:
        if form == "external":
            return self.tc.draw(gs.sampled_from(tuple(EXTERNAL_STATEMENTS)))
        if form == "plain":
            target = self.tc.draw(gs.sampled_from((*PACKAGES, *LEAVES)))
            suffix = " as m" if self.tc.draw(gs.booleans()) else ""
            return f"import {target}{suffix}"
        # Packages twice: re-exports are where resolution has work to do.
        base = self.tc.draw(gs.sampled_from((*PACKAGES, *PACKAGES, *LEAVES)))
        if form == "star":
            return f"from {spelled_from(self.tc, consumer, base, self.shapes)} import *"
        return self._named_import(consumer, form, base)

    def _named_import(self, consumer: str, form: str, base: str) -> str:
        offered = offered_by(self.tc, self.exports, base)
        if form == "submodule" and base in PACKAGES:
            children = [m for m in (*LEAVES, *PACKAGES) if m.rpartition(".")[0] == base]
            offered = [*offered, *map(leaf_of, children)]
        statement = self._from_statement(consumer, base, offered)
        imported = statement.split(" import ")[1].split(", ")
        if base == ROOT:
            self.shapes["renamed_chain"] += any(
                c.split()[0] in self.chains.renamed for c in imported
            )
        return statement

    def _from_statement(self, importer: str, base: str, offered: list[str]) -> str:
        names = self.tc.draw(
            gs.lists(gs.sampled_from(offered), min_size=1, max_size=3, unique=True)
        )
        clause = [
            f"{n} as {leaf_of(importer)}_{i}" if self.tc.draw(gs.booleans()) else n
            for i, n in enumerate(names)
        ]
        self.shapes["aliased"] += any(" as " in c for c in clause)
        spelled = spelled_from(self.tc, importer, base, self.shapes)
        return f"from {spelled} import {', '.join(clause)}"


@hegel.composite
def trees(tc: hegel.TestCase, shapes: Counter[str]) -> dict[str, list[tuple[str, str]]]:
    """module -> [(statement, context)]. `__init__` re-exports, consumers import."""
    tree = TreeDraw(tc, shapes)
    # The inner package first, so the outer one can re-export its re-exports.
    for package in (PACKAGES[1], PACKAGES[0]):
        tree.package(package)
    for consumer in CONSUMERS:
        tree.consumer(consumer)
    return tree.source


def context_of(statement: str, context: str) -> str:
    """A star import is illegal inside a function, so there it stays at module level."""
    return "plain" if "*" in statement and context == "def" else context


def rendered(statement: str, context: str) -> list[str]:
    if context_of(statement, context) == "def":
        return ["def later():", f"    {statement}"]
    if context == "guard":
        return ["if TYPE_CHECKING:", f"    {statement}"]
    return [statement]


def write(top: Path, source: dict[str, list[tuple[str, str]]]) -> None:
    for module, statements in source.items():
        relative = Path(*module.split("."))
        path = top / relative / "__init__.py" if module in PACKAGES else top / f"{relative}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["TYPE_CHECKING = False"]
        for statement, context in statements:
            lines += rendered(statement, context)
        lines += [f"def {name}():\n    pass" for name in definitions(module)]
        path.write_text("\n".join(lines) + "\n")


def run_in_cpython(importer: str, statement: str) -> list[tuple[str, str | None]]:
    """(defining module, name there or None for a whole module) per imported object."""
    forget_the_tree()
    namespace: dict = {"__name__": importer, "__package__": package_of(importer)}
    exec(statement, namespace)
    words = statement.split()
    if words[0] == "import":
        return [(words[1], None)]
    if statement.endswith("*"):
        base = words[1]
        base = importlib.util.resolve_name(base, package_of(importer))
        return [(base, None)]
    bound = [
        clause.split()[-1] for clause in statement.split(" import ", 1)[1].split(", ") if clause
    ]
    out: list[tuple[str, str | None]] = []
    for local in bound:
        value = namespace[local]
        if isinstance(value, types.ModuleType):
            out.append((value.__name__, None))
        else:
            out.append((value.__module__, value.__name__))
    return out


@contextmanager
def importable(top: Path) -> Generator[None]:
    """`top` on `sys.path` and no bytecode; the generated modules are forgotten after."""
    sys.path.insert(0, str(top))
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        importlib.invalidate_caches()
        yield
    finally:
        sys.path.remove(str(top))
        sys.dont_write_bytecode = saved
        forget_the_tree()


def forget_the_tree() -> None:
    for loaded in [m for m in sys.modules if m == ROOT or m.startswith(f"{ROOT}.")]:
        del sys.modules[loaded]


def imported_by(module: str, statement: str, prefix: str) -> list[tuple[str, str | None]]:
    """(target, name) per thing `statement` imports, as archy should name them."""
    if statement.startswith("def "):
        return []
    if statement in EXTERNAL_STATEMENTS:
        target, names = EXTERNAL_STATEMENTS[statement]
        return [(target, name) for name in names or (None,)]
    return [(prefix + target, name) for target, name in run_in_cpython(module, statement)]


def facts_of(module: str, statements: list[tuple[str, str]], prefix: str) -> list[tuple]:
    facts = []
    line = 2  # after `TYPE_CHECKING = False`
    for statement, context in statements:
        context = context_of(statement, context)
        line_of = line if context == "plain" else line + 1
        line = line_of + 1
        for target, name in imported_by(module, statement, prefix):
            facts.append((prefix + module, target, name, line_of, context, statement))
    return facts


def summarise(edge: dict) -> dict:
    type_checking_only = all(c == "guard" for c in edge["contexts"])
    return {
        "lines": sorted(edge["statements"]),
        "names": None if None in edge["names"] else sorted(set(edge["names"])),
        "is_relative": edge["relative"],
        "type_checking_only": type_checking_only,
        "deferred": "def" in edge["contexts"]
        and all(c in ("def", "guard") for c in edge["contexts"]),
    }


def expected_edges(
    top: Path, source: dict[str, list[tuple[str, str]]], prefix: str
) -> dict[tuple[str, str], dict]:
    """Run every statement and fold the results into one record per (importer, target)."""
    with importable(top):
        facts = [f for m, statements in source.items() for f in facts_of(m, statements, prefix)]

    edges: dict[tuple[str, str], dict] = {}
    for importer, target, name, line_of, context, statement in facts:
        edge = edges.setdefault(
            (importer, target),
            {"statements": {}, "names": [], "relative": False, "contexts": []},
        )
        edge["statements"][line_of] = statement
        edge["names"].append(name)
        edge["relative"] |= statement.startswith("from .")
        edge["contexts"].append(context)
    return {key: summarise(edge) for key, edge in edges.items()}


def graph_edges(top: Path) -> dict[tuple[str, str], dict]:
    graph = build_graph(top)
    return {
        (u, v): {
            "lines": sorted(d["lines"]),
            "names": None if d["names"] is None else sorted(d["names"]),
            "is_relative": d["is_relative"],
            "type_checking_only": d["type_checking_only"],
            "deferred": d["deferred"],
        }
        for u, v, d in graph.edges(data=True)
        if "import" in d["kinds"]
    }


def test_import_edges_match_what_cpython_imports() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=600)
    def run(tc: hegel.TestCase) -> None:
        source = tc.draw(trees(shapes))
        src_layout = tc.draw(gs.booleans())
        shapes["src_layout" if src_layout else "flat_layout"] += 1
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            top = project / "src" if src_layout else project
            write(top, source)
            if src_layout:
                (top / "__init__.py").write_text("")
            expected = expected_edges(top, source, "src." if src_layout else "")
            assert graph_edges(project) == expected, source

    run()
    wanted = {"absolute", "relative_1", "relative_2", "aliased", "chain", "reexport", "from"}
    wanted |= {"plain", "submodule", "star", "external", "def", "guard"}
    wanted |= {"src_layout", "flat_layout", "renamed_chain", "defines_child"}
    wanted |= {"module_from_sub", "module_from_self", "shadows_child"}
    assert wanted <= {k for k, v in shapes.items() if v}, shapes


def test_relative_resolution_matches_importlib() -> None:
    outcomes: Counter[str] = Counter()

    @hegel_test(test_cases=200)
    def run(tc: hegel.TestCase) -> None:
        part = gs.sampled_from(("a", "b", "c"))
        package = ".".join(tc.draw(gs.lists(part, min_size=1, max_size=4)))
        level = tc.draw(gs.integers(1, 6))
        module = ".".join(tc.draw(gs.lists(part, max_size=2)))
        try:
            expected = importlib.util.resolve_name("." * level + module, package)
        except ImportError:
            expected = None
        outcomes["refused" if expected is None else "resolved"] += 1
        assert resolve_relative_import(module or None, level, package) == expected

    run()
    assert outcomes["refused"] and outcomes["resolved"], outcomes


@pytest.mark.parametrize(
    ("init", "imported", "defining"),
    [
        ("from .sub import leaf", "leaf", "pkg.sub.leaf"),
        ("from .sub import leaf as other", "other", "pkg.sub.leaf"),
        ("from . import sub as other", "other", "pkg.sub"),
    ],
)
def test_reexported_submodule_routes_to_the_submodule(
    tmp_path: Path, init: str, imported: str, defining: str
) -> None:
    sub = tmp_path / "pkg" / "sub"
    sub.mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text(f"{init}\n")
    (sub / "__init__.py").write_text("")
    (sub / "leaf.py").write_text("")
    (tmp_path / "consumer.py").write_text(f"from pkg import {imported}\n")
    assert list(build_graph(tmp_path).successors("consumer")) == [defining]


def test_init_binding_shadows_a_same_named_submodule(tmp_path: Path) -> None:
    """CPython gives `consumer` the function from `pkg.other`; `pkg/util.py` never runs."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from .other import util\n")
    (tmp_path / "pkg" / "other.py").write_text("def util():\n    pass\n")
    (tmp_path / "pkg" / "util.py").write_text("")
    (tmp_path / "consumer.py").write_text("from pkg import util\n")
    assert list(build_graph(tmp_path).successors("consumer")) == ["pkg.other"]


@pytest.mark.parametrize(
    "init",
    [
        "from .other import util",
        "def util():\n    pass",
        "class util:\n    pass",
        "util = 1",
        "from .util import x\nfrom .other import util",
        "from .other import util\nfrom .util import x",
        "from .other import util\nfrom . import util",
        "from . import util\nfrom .other import util",
        "from .other import util\nimport pkg.util",
        "import pkg.util\nfrom .other import util",
        "from .other import util\nfrom . import loader",
        "from . import loader\nfrom .other import util",
        "from .other import *",
        "from .util import x\nfrom .other import *",
        "from .util import *",
        "from .listed import *",
        "from .unlisted import *",
        "from .other import util\ntry:\n    pass\nexcept ImportError:\n    util = None",
        "import os as util",
        "",
    ],
)
def test_the_name_init_leaves_bound_is_the_one_imported(tmp_path: Path, init: str) -> None:
    """`pkg.util` is a submodule; what `from pkg import util` gives depends on `__init__`."""
    files = {
        "pkg/__init__.py": init,
        "pkg/other.py": "def util():\n    pass",
        "pkg/util.py": "x = 1",
        "pkg/loader.py": "import pkg.util",
        "pkg/listed.py": "def util():\n    pass\n__all__ = []\n__all__ += ['util']",
        "pkg/unlisted.py": "def util():\n    pass\n__all__ = ['x']\nx = 1",
        "consumer.py": "",
    }
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"{text}\n")

    sys.path.insert(0, str(tmp_path))
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        importlib.invalidate_caches()
        namespace: dict = {}
        exec("from pkg import util", namespace)
        value = namespace["util"]
        if isinstance(value, types.ModuleType):
            expected = value.__name__ if value.__name__.startswith("pkg") else "pkg"
        else:
            expected = getattr(value, "__module__", "pkg")
    finally:
        sys.path.remove(str(tmp_path))
        sys.dont_write_bytecode = saved
        for loaded in [m for m in sys.modules if m == "pkg" or m.startswith("pkg.")]:
            del sys.modules[loaded]

    (tmp_path / "consumer.py").write_text("from pkg import util\n")
    assert list(build_graph(tmp_path).successors("consumer")) == [expected]


@pytest.mark.xfail(
    strict=True,
    reason="a re-export is followed to what its source holds at the end, not at the copy",
)
def test_a_copy_taken_before_the_source_is_rebound(tmp_path: Path) -> None:
    """`pkg.d` is the function `pkg.sub` had; loading `pkg.sub.d` later rebinds only `pkg.sub`."""
    sub = tmp_path / "pkg" / "sub"
    sub.mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text("from .sub import d\nfrom .sub.d import x\n")
    (sub / "__init__.py").write_text("def d():\n    pass\n")
    (sub / "d.py").write_text("x = 1\n")
    (tmp_path / "consumer.py").write_text("from pkg import d\n")
    assert list(build_graph(tmp_path).successors("consumer")) == ["pkg.sub"]

"""Module resolution against CPython actually running the imports.

Each case writes a small package tree (subpackage, re-exports through
`__init__.py` with aliases and chains, absolute and relative consumers), builds
archy's graph, then executes every statement in CPython. Where an imported
object comes from (`__module__`, or the module's `__name__`) is the expected
edge target, and its `__name__` is the expected name on the edge.

Two gaps are kept out of the generator and pinned by the strict xfail tests at
the end: a package re-exporting a SUBMODULE (only a direct child imported under
its own name is routed right), and a name `__init__.py` binds that is also a
submodule's name. A fix turns those tests XPASS, which fails the run: move the
shape into the generator then.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import tempfile
import types
from collections import Counter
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
    common = 0
    while common < min(len(here), len(target)) and here[common] == target[common]:
        common += 1
    if not tc.draw(gs.booleans()):
        shapes["absolute"] += 1
        return base
    level = len(here) - common + 1
    shapes[f"relative_{min(level, 2)}"] += 1
    return "." * level + ".".join(target[common:])


def from_statement(
    tc: hegel.TestCase,
    importer: str,
    base: str,
    offered: list[str],
    shapes: Counter[str],
) -> str:
    names = tc.draw(gs.lists(gs.sampled_from(offered), min_size=1, max_size=3, unique=True))
    clause = [
        f"{n} as {leaf_of(importer)}_{i}" if tc.draw(gs.booleans()) else n
        for i, n in enumerate(names)
    ]
    shapes["aliased"] += any(" as " in c for c in clause)
    return f"from {spelled_from(tc, importer, base, shapes)} import {', '.join(clause)}"


@hegel.composite
def trees(tc: hegel.TestCase, shapes: Counter[str]) -> dict[str, list[tuple[str, str]]]:
    """module -> [(statement, context)]. `__init__` re-exports, consumers import."""
    exports: dict[str, list[str]] = {}
    source: dict[str, list[tuple[str, str]]] = {m: [] for m in (*PACKAGES, *LEAVES, *CONSUMERS)}
    # Local names in the outer package that reach a leaf through two `__init__`s,
    # under a name the leaf does not use.
    renamed_chains: set[str] = set()
    renamed_below: set[str] = set()
    # The inner package first, so the outer one can re-export its re-exports.
    for package in (PACKAGES[1], PACKAGES[0]):
        below = [m for m in LEAVES if m.startswith(f"{package}.")]
        bases = [*below, PACKAGES[1], PACKAGES[1]] if package == ROOT else below
        exported = list(definitions(package))
        for index in range(tc.draw(gs.integers(0, 3))):
            base = tc.draw(gs.sampled_from(bases))
            offered = exports.get(base) or definitions(base)
            # Favour what `base` itself re-exports, so chains are common.
            if len(offered) > 2 and tc.draw(gs.booleans()):
                offered = offered[2:]
            name = tc.draw(gs.sampled_from(offered))
            # A repeated local name is deliberate: CPython keeps the last binding.
            local = f"r{index % 2}" if tc.draw(gs.booleans()) else name
            clause = name if local == name else f"{name} as {local}"
            statement = f"from {spelled_from(tc, package, base, shapes)} import {clause}"
            source[package].append((statement, "plain"))
            exported.append(local)
            if package != ROOT and local != name:
                renamed_below.add(local)
            elif base == PACKAGES[1] and name in renamed_below:
                renamed_chains.add(local)
            shapes["chain" if name not in definitions(base) else "reexport"] += 1
        exports[package] = list(dict.fromkeys(exported))
    for consumer in CONSUMERS:
        for _ in range(tc.draw(gs.integers(1, 3))):
            form = tc.draw(gs.sampled_from(("from", "plain", "submodule", "star", "external")))
            if form == "external":
                statement = tc.draw(gs.sampled_from(tuple(EXTERNAL_STATEMENTS)))
            elif form == "plain":
                target = tc.draw(gs.sampled_from((*PACKAGES, *LEAVES)))
                suffix = " as m" if tc.draw(gs.booleans()) else ""
                statement = f"import {target}{suffix}"
            else:
                # Packages twice: re-exports are where resolution has work to do.
                base = tc.draw(gs.sampled_from((*PACKAGES, *PACKAGES, *LEAVES)))
                if form == "star":
                    statement = f"from {spelled_from(tc, consumer, base, shapes)} import *"
                else:
                    offered = exports.get(base) or definitions(base)
                    if len(offered) > 2 and tc.draw(gs.booleans()):
                        offered = offered[2:]
                    if form == "submodule" and base in PACKAGES:
                        children = [m for m in (*LEAVES, *PACKAGES) if m.rpartition(".")[0] == base]
                        offered = [*offered, *map(leaf_of, children)]
                    statement = from_statement(tc, consumer, base, offered, shapes)
                    imported = statement.split(" import ")[1].split(", ")
                    if base == ROOT:
                        shapes["renamed_chain"] += any(
                            c.split()[0] in renamed_chains for c in imported
                        )
            shapes[form] += 1
            context = tc.draw(gs.sampled_from(("plain", "def", "guard")))
            shapes[context] += 1
            source[consumer].append((statement, context))
    return source


def context_of(statement: str, context: str) -> str:
    """A star import is illegal inside a function, so there it stays at module level."""
    return "plain" if "*" in statement and context == "def" else context


def write(top: Path, source: dict[str, list[tuple[str, str]]]) -> None:
    for module, statements in source.items():
        relative = Path(*module.split("."))
        path = top / relative / "__init__.py" if module in PACKAGES else top / f"{relative}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        for statement, context in statements:
            if context_of(statement, context) == "def":
                lines += ["def later():", f"    {statement}"]
            elif context == "guard":
                lines += ["if TYPE_CHECKING:", f"    {statement}"]
            else:
                lines.append(statement)
        lines = ["TYPE_CHECKING = False", *lines]
        lines += [f"def {name}():\n    pass" for name in definitions(module)]
        path.write_text("\n".join(lines) + "\n")


def run_in_cpython(importer: str, statement: str) -> list[tuple[str, str | None]]:
    """(defining module, name there or None for a whole module) per imported object."""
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


def expected_edges(
    top: Path, source: dict[str, list[tuple[str, str]]], prefix: str
) -> dict[tuple[str, str], dict]:
    """Run every statement and fold the results into one record per (importer, target)."""
    facts: list[tuple[str, str, str | None, int, str, str]] = []
    sys.path.insert(0, str(top))
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        importlib.invalidate_caches()
        for module, statements in source.items():
            line = 2  # after `TYPE_CHECKING = False`
            for statement, context in statements:
                context = context_of(statement, context)
                line_of = line if context == "plain" else line + 1
                line = line_of + 1
                if statement in EXTERNAL_STATEMENTS:
                    target, names = EXTERNAL_STATEMENTS[statement]
                    for name in names or (None,):
                        facts.append((prefix + module, target, name, line_of, context, statement))
                    continue
                for target, name in run_in_cpython(module, statement):
                    target = prefix + target
                    facts.append((prefix + module, target, name, line_of, context, statement))
    finally:
        sys.path.remove(str(top))
        sys.dont_write_bytecode = saved
        for loaded in [m for m in sys.modules if m == ROOT or m.startswith(f"{ROOT}.")]:
            del sys.modules[loaded]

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
    return {
        key: {
            "lines": sorted(edge["statements"]),
            "names": None if None in edge["names"] else sorted(set(edge["names"])),
            "is_relative": edge["relative"],
            "type_checking_only": all(c == "guard" for c in edge["contexts"]),
            "deferred": all(c == "def" for c in edge["contexts"]),
        }
        for key, edge in edges.items()
    }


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

    @hegel_test(test_cases=120)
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
    wanted |= {"src_layout", "flat_layout", "renamed_chain"}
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


@pytest.mark.xfail(
    strict=True,
    reason="bug #1744: a re-exported submodule is routed to the package holding it, not itself",
)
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


@pytest.mark.xfail(
    strict=True,
    reason="bug #1745: a submodule is preferred over the same-named attribute __init__ binds",
)
def test_init_binding_shadows_a_same_named_submodule(tmp_path: Path) -> None:
    """CPython gives `consumer` the function from `pkg.other`; `pkg/util.py` never runs."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from .other import util\n")
    (tmp_path / "pkg" / "other.py").write_text("def util():\n    pass\n")
    (tmp_path / "pkg" / "util.py").write_text("")
    (tmp_path / "consumer.py").write_text("from pkg import util\n")
    assert list(build_graph(tmp_path).successors("consumer")) == ["pkg.other"]

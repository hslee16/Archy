#!/usr/bin/env python
"""Is an import line a commit deletes on a circle of imports in the commit's parent (#1262)?

This is the mechanical half of the label rule in
`docs/research/CYCLE_FIX_PREREG.md`. It reads the parent's `.py` files with
Python's own `ast` and follows import statements; it never runs archy, so what it
says of a commit is independent of what the study measures.

An import statement at the top of a module, inside a function or under `if
TYPE_CHECKING:` is a step. Importing a submodule also runs the `__init__` of each
package above it, and that is a step too, from the importing module to the
package, unless the package is the importing module's own or one above it (which
is already being imported). A deleted line is on a circle when some chain of
steps leads from the module it imports back to the module it was deleted from.

For every focused commit of the sample (fix or control) the file written says how
many of its deleted lines import a module of the project, whether one of them is
on a circle, and one chain. `null` means the trace cannot say: a file the commit
deletes from does not parse, or no chain was found while other files of the tree
do not parse (Python 2 sources).

Usage:
    uv run python bench/cycle_fix_trace.py      # rewrites bench/cycle_fix_trace.json

archy:owns        Step, main, module_name, parent_sources, steps, trace, way_back
"""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
import tarfile
import warnings
from collections import deque
from typing import NamedTuple

from cycle_fix import CLONES, TRACE, focused, key, projects, units

TOP, FUNCTION, TYPE_CHECKING = "top", "function", "type_checking"


class Step(NamedTuple):
    """One import: `source` imports `target` by the statement on `lines` (first and
    last). `package` marks the running of a package's `__init__` that the statement
    causes, where no statement names the package."""

    source: str
    target: str
    lines: tuple[int, int]
    how: str
    package: bool


def module_name(path: str, files: frozenset[str]) -> str:
    """The dotted name Python gives the file: its path from the directory above the
    topmost package (a directory with an `__init__.py`) that holds it."""
    parts = path.removesuffix(".py").split("/")
    start = len(parts) - 1
    while start > 0 and "/".join([*parts[:start], "__init__.py"]) in files:
        start -= 1
    named = parts[start:]
    return ".".join(named[:-1] if named[-1] == "__init__" and len(named) > 1 else named)


def _known(name: str, modules: frozenset[str]) -> str | None:
    """The longest prefix of a dotted name that is a module of the tree."""
    while name and name not in modules:
        name = name.rpartition(".")[0]
    return name or None


def _above(module: str) -> list[str]:
    """The packages above a module, nearest first."""
    found = []
    while "." in module:
        module = module.rpartition(".")[0]
        found.append(module)
    return found


def _guards_typing(test: ast.expr) -> bool:
    names = (getattr(node, "id", None) or getattr(node, "attr", None) for node in ast.walk(test))
    return "TYPE_CHECKING" in names


class _Imports(ast.NodeVisitor):
    """The steps of one module."""

    def __init__(self, module: str, is_package: bool, modules: frozenset[str]) -> None:
        self.module, self.modules = module, modules
        self.package = module if is_package else module.rpartition(".")[0]
        self.depth = self.guarded = 0
        self.found: list[Step] = []

    def _add(self, name: str, node: ast.stmt) -> None:
        target = _known(name, self.modules)
        if target is None:
            return
        how = TYPE_CHECKING if self.guarded else FUNCTION if self.depth else TOP
        lines = (node.lineno, node.end_lineno or node.lineno)
        if target != self.module:
            self.found.append(Step(self.module, target, lines, how, False))
        own = (self.module, *_above(self.module))
        for package in _above(target):
            if package in self.modules and package not in own:
                self.found.append(Step(self.module, package, lines, how, True))

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.depth += 1
        self.generic_visit(node)
        self.depth -= 1

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_If(self, node: ast.If) -> None:
        guard = _guards_typing(node.test)
        self.guarded += guard
        for inner in node.body:
            self.visit(inner)
        self.guarded -= guard
        for inner in node.orelse:
            self.visit(inner)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._add(alias.name, node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        base = node.module or ""
        if node.level:
            package = self.package.split(".") if self.package else []
            kept = package[: len(package) - (node.level - 1)]
            base = ".".join([*kept, *([base] if base else [])])
        for alias in node.names:
            self._add(f"{base}.{alias.name}", node)


def steps(sources: dict[str, bytes]) -> tuple[dict[str, list[Step]], list[str]]:
    """Every module's steps, by the file's path, and the files that do not parse."""
    files = frozenset(sources)
    names = {path: module_name(path, files) for path in sources}
    modules = frozenset(names.values())
    found: dict[str, list[Step]] = {}
    unparsed = []
    for path, text in sorted(sources.items()):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(text)
        except (SyntaxError, ValueError):
            unparsed.append(path)
            continue
        reader = _Imports(names[path], path.endswith("/__init__.py"), modules)
        reader.visit(tree)
        found[path] = reader.found
    return found, unparsed


def way_back(edges: dict[str, dict[str, Step]], start: str, goal: str) -> list[Step] | None:
    """The shortest chain of steps from `start` to another module `goal`, if there
    is one."""
    came: dict[str, Step | None] = {start: None}
    queue = deque([start])
    while queue and goal not in came:
        here = queue.popleft()
        for there, step in edges.get(here, {}).items():
            if there not in came:
                came[there] = step
                queue.append(there)
    if goal not in came:
        return None
    chain: list[Step] = []
    at = goal
    while (step := came[at]) is not None:
        chain.append(step)
        at = step.source
    return chain[::-1]


def _edges(found: dict[str, list[Step]], *, packages: bool) -> dict[str, dict[str, Step]]:
    """One step for each pair of modules, a statement's before a package's."""
    edges: dict[str, dict[str, Step]] = {}
    for step in sorted((s for all_ in found.values() for s in all_), key=lambda s: s.package):
        if packages or not step.package:
            edges.setdefault(step.source, {}).setdefault(step.target, step)
    return edges


def _said(step: Step) -> list:
    return [step.source, step.target, step.how + (", package" if step.package else "")]


def _circle(found: dict[str, list[Step]], deleted: list[Step]) -> list[Step] | None:
    """The first deleted step with a way back, by statements alone if any has one."""
    for packages in (False, True):
        edges = _edges(found, packages=packages)
        tried = [step for step in deleted if packages or not step.package]
        chains = ((step, way_back(edges, step.target, step.source)) for step in tried)
        first = next(((step, chain) for step, chain in chains if chain is not None), None)
        if first is not None:
            return [first[0], *first[1]]
    return None


def _internal(gone: list[Step], found: dict[str, list[Step]], deleted: dict[str, list[int]]) -> int:
    """How many of the deleted lines are part of a statement that imports a module
    of the tree."""
    count = 0
    for path, lines in deleted.items():
        spans = {step.lines for step in found[path] if step in gone}
        count += sum(any(first <= line <= last for first, last in spans) for line in lines)
    return count


def trace(sources: dict[str, bytes], deleted: dict[str, list[int]]) -> dict:
    """What the parent's files say of the lines a commit deletes. `sources` and
    `deleted` name files the same way."""
    found, unparsed = steps(sources)
    if any(path in unparsed or path not in sources for path in deleted):
        return {"internal": None, "on_circle": None, "chain": None, "unparsed": len(unparsed)}
    gone = [
        step
        for path, lines in sorted(deleted.items())
        for step in found[path]
        if any(step.lines[0] <= line <= step.lines[1] for line in lines)
    ]
    circle = _circle(found, gone)
    return {
        "internal": _internal(gone, found, deleted),
        "on_circle": True if circle else None if unparsed else False,
        "chain": [_said(step) for step in circle] if circle else None,
        "unparsed": len(unparsed),
    }


def _split(src_dir: str) -> tuple[str, str]:
    """`lib/ansible` as `("lib/", "ansible/")`: what holds the source directory, and
    its own name, which may be the package's (`torch`)."""
    holder, _, last = src_dir.rstrip("/").rpartition("/")
    return (holder + "/" if holder else ""), last + "/"


def parent_sources(unit: dict, src_dir: str) -> dict[str, bytes]:
    """The `.py` files under `src_dir` in the commit's parent, by path from the
    directory that holds `src_dir`."""
    clone = CLONES / unit["project"]
    packed = subprocess.run(
        ["git", "-C", str(clone), "archive", f"{unit['commit']}^", src_dir],
        capture_output=True,
        check=True,
    ).stdout
    prefix = _split(src_dir)[0]
    sources = {}
    with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
        for member in archive:
            if member.isfile() and member.name.endswith(".py"):
                held = archive.extractfile(member)
                sources[member.name.removeprefix(prefix)] = held.read() if held else b""
    return sources


def _deleted(unit: dict, src_dir: str) -> dict[str, list[int]]:
    """The unit's deleted lines, with its files named as `parent_sources` names them."""
    return {_split(src_dir)[1] + path: lines for path, lines in unit["deleted"].items()}


def main() -> None:
    src_dirs = {project["name"]: project["src_dir"] for project in projects()}
    traced = {}
    for unit in filter(focused, units()):
        src_dir = src_dirs[unit["project"]]
        traced[key(unit)] = trace(parent_sources(unit, src_dir), _deleted(unit, src_dir))
        print(key(unit), traced[key(unit)]["internal"], traced[key(unit)]["on_circle"], flush=True)
    body = {"python": ".".join(map(str, sys.version_info[:2])), "commits": traced}
    TRACE.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()

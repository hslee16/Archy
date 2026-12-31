"""Who would break if a name left its module? A prototype, and the `grep` it must beat (#1722).

Given the text of every Python file of a tree and one top-level name of one module,
`listed` gives the places that name is reached from: `from` imports, attribute
uses through the module, uses inside the module itself, and strings that name it
(a patch target, a `setattr`). `grepped` gives every line that has the name as a
word, which is what an agent has today. Both are turned into the same unit, the
statement a line belongs to, so that one can be scored against the other.

This is a prototype for a study and is not part of archy. It reads text and
never imports or runs the code. The study is `bench/importers_by_name.py`.

archy:owns        Place, Target, grepped, listed, module_of, statement
archy:mirrored-by Target also in bench.equivalence
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from typing import NamedTuple

# How sure a listed place is. The bar is read on the first two.
CERTAIN, LIKELY, POSSIBLE = "certain", "likely", "possible"


class Target(NamedTuple):
    """A top-level name of a module: `archy.layers_check`, `compute_coverage`."""

    path: str
    module: str
    name: str
    line: int


class Place(NamedTuple):
    """One statement that reaches the name: its file, its first line, how, how sure."""

    path: str
    line: int
    how: str
    sure: str


def module_of(path: str) -> str:
    """`src/archy/install/runner.py` is `archy.install.runner`; a file outside
    `src/` is named by its path (`tests/test_x.py` is `tests.test_x`)."""
    parts = path.removesuffix(".py").split("/")
    if parts[0] == "src":
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _parsed(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


def _starts(tree: ast.Module) -> list[tuple[int, int, int]]:
    """Every statement as (first line, last line, the line it is known by). A
    decorated definition starts at its first decorator and is known by that
    line; a compound statement covers its body, and the body's own statements
    are found first because they are the narrower."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt):
            decorators = getattr(node, "decorator_list", [])
            first = min([node.lineno, *(d.lineno for d in decorators)])
            found.append((first, node.end_lineno or node.lineno, first))
    return found


def statement(tree: ast.Module | None, line: int) -> int:
    """The first line of the narrowest statement that holds `line`; the line itself
    when the file does not parse or no statement holds it (a comment)."""
    if tree is None:
        return line
    holding = [
        (last - first, known) for first, last, known in _starts(tree) if first <= line <= last
    ]
    return min(holding)[1] if holding else line


def _dotted(node: ast.AST) -> str | None:
    """`a.b.c` for a chain of names and attributes, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def _base(importer: str, is_package: bool, node: ast.ImportFrom) -> str:
    """The module a `from` statement names, a relative one resolved."""
    if not node.level:
        return node.module or ""
    package = importer.split(".") if is_package else importer.split(".")[:-1]
    kept = package[: len(package) - (node.level - 1)]
    return ".".join([*kept, *([node.module] if node.module else [])])


def _imported_module(call: ast.AST) -> str | None:
    """The module of `importlib.import_module("pkg.mod")`, given as a literal."""
    if not isinstance(call, ast.Call) or _dotted(call.func) not in (
        "importlib.import_module",
        "import_module",
    ):
        return None
    first = call.args[0] if call.args else None
    return first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None


class _Reader(ast.NodeVisitor):
    """What one file says of the target: the names it binds to the target's module,
    and the nodes that reach the target's name."""

    def __init__(self, path: str, target: Target) -> None:
        self.importer = module_of(path)
        self.is_package = path.endswith("/__init__.py")
        self.own = path == target.path
        self.target = target
        self.aliases: set[str] = set()
        self.imports_from_it = False
        self.reaches: list[tuple[ast.AST, str, str]] = []
        self.strings: list[ast.Constant] = []
        self.calls: list[ast.Call] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name == self.target.module:
                self.aliases.add(alias.asname or alias.name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        base = _base(self.importer, self.is_package, node)
        self.imports_from_it = self.imports_from_it or base == self.target.module
        for alias in node.names:
            if base == self.target.module and alias.name == self.target.name:
                self.reaches.append((alias, "import", CERTAIN))
            if f"{base}.{alias.name}" == self.target.module:
                self.aliases.add(alias.asname or alias.name)

    def visit_Assign(self, node: ast.Assign) -> None:
        if _imported_module(node.value) == self.target.module:
            self.aliases |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        self.reaches.append((node, "attribute", CERTAIN))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if self.own and node.id == self.target.name:
            self.reaches.append((node, "own", CERTAIN))

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, str):
            self.strings.append(node)

    def visit_Call(self, node: ast.Call) -> None:
        self.calls.append(node)
        self.generic_visit(node)


def _names_it(text: str, target: Target) -> bool:
    """A string that is the dotted path of the name, or of something under it:
    `pkg.mod.name`, `pkg.mod.name.method`, `pkg.mod:name`."""
    whole = f"{target.module}.{target.name}"
    return text in (whole, f"{target.module}:{target.name}") or text.startswith(whole + ".")


def _through_module(reader: _Reader) -> Iterator[tuple[ast.AST, str, str]]:
    """Attribute uses that are the target's name on one of the module's names."""
    wanted = {f"{alias}.{reader.target.name}" for alias in reader.aliases}
    for node, how, sure in reader.reaches:
        if how != "attribute" or _dotted(node) in wanted:
            yield node, how, sure


def _passed_by_name(reader: _Reader) -> Iterator[tuple[ast.AST, str, str]]:
    """Calls given the module and the name as a string: `setattr(mod, "name", x)`."""
    for call in reader.calls:
        given = [*call.args, *(keyword.value for keyword in call.keywords)]
        named = any(isinstance(a, ast.Constant) and a.value == reader.target.name for a in given)
        if named and any(_dotted(a) in reader.aliases for a in given):
            yield call, "name string", LIKELY


def _bare(reader: _Reader) -> str | None:
    """How sure a string that is the bare name is: likely in the module itself
    (`__all__`), possible in a file that imports the module or something from
    it, and nothing elsewhere."""
    if reader.own:
        return LIKELY
    return POSSIBLE if reader.aliases or reader.imports_from_it else None


def _in_strings(reader: _Reader) -> Iterator[tuple[ast.AST, str, str]]:
    """Strings that are the name's dotted path, and strings that are the bare name."""
    bare = _bare(reader)
    for node in reader.strings:
        if _names_it(node.value, reader.target):
            yield node, "dotted string", LIKELY
        elif node.value == reader.target.name and bare is not None:
            yield node, "bare string", bare


ORDER = (CERTAIN, LIKELY, POSSIBLE)


def _places(path: str, tree: ast.Module, target: Target) -> dict[int, tuple[str, str]]:
    """The statements of one file that reach the name, each with the surest way."""
    reader = _Reader(path, target)
    reader.visit(tree)
    found: dict[int, tuple[str, str]] = {}
    for source in (_through_module, _passed_by_name, _in_strings):
        for node, how, sure in source(reader):
            line = statement(tree, node.lineno)
            if line not in found or ORDER.index(sure) < ORDER.index(found[line][1]):
                found[line] = (how, sure)
    if reader.own:
        found.pop(statement(tree, target.line), None)
    return found


def listed(sources: dict[str, str], target: Target) -> list[Place]:
    """Every statement that reaches the target's name, apart from its definition."""
    places = []
    for path, text in sorted(sources.items()):
        tree = _parsed(text)
        if tree is not None:
            found = _places(path, tree, target)
            places += [Place(path, line, how, sure) for line, (how, sure) in sorted(found.items())]
    return places


def grepped(sources: dict[str, str], target: Target) -> list[tuple[str, int]]:
    """What `grep -w name` gives, as statements: every one with a line that has
    the name as a word, apart from the definition."""
    word = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(target.name)}(?![A-Za-z0-9_])")
    found = set()
    for path, text in sources.items():
        tree = _parsed(text)
        hits = [number for number, line in enumerate(text.splitlines(), 1) if word.search(line)]
        found |= {(path, statement(tree, number)) for number in hits}
    defined = (target.path, statement(_parsed(sources[target.path]), target.line))
    return sorted(found - {defined})

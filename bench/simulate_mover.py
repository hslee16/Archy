"""Perform a real module move on a copy of a tree, for `bench/simulate_moves.py` (#1550).

Deliberately independent of `archy.simulate_rewrite`: it reads each file with the
standard library `ast`, rewrites the import statements, attribute paths and
import strings that name the moved module, then moves the file or directory.
`dirty` lists what made the move more than a change of absolute import
statements, as `docs/research/SIMULATE_MOVE_PREREG.md` defines it.

archy:owns        Move, Tree, import_names, perform
"""

from __future__ import annotations

import ast
import shutil
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class Tree(BaseModel):
    """The scanned tree as it stands: its root and each module's file."""

    model_config = ConfigDict(frozen=True)

    root: Path
    files: dict[str, Path]
    packages: frozenset[str]


class Move(BaseModel):
    model_config = ConfigDict(frozen=True)

    old: str
    new: str

    def covers(self, name: str) -> bool:
        return name == self.old or name.startswith(f"{self.old}.")

    def apply(self, name: str) -> str:
        return self.new + name[len(self.old) :] if self.covers(name) else name


class _Edit(BaseModel):
    """Replace the source bytes of one node."""

    model_config = ConfigDict(frozen=True)

    start: tuple[int, int]
    end: tuple[int, int]
    text: str
    reason: str | None = None


class _File(BaseModel):
    """One module being rewritten."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    name: str
    is_package: bool
    tree: ast.Module
    move: Move


def _span(node: ast.AST) -> tuple[tuple[int, int], tuple[int, int]]:
    start = node.lineno, node.col_offset  # ty: ignore[unresolved-attribute]
    end = node.end_lineno, node.end_col_offset  # ty: ignore[unresolved-attribute]
    return start, end


def _edit(node: ast.AST, text: str, reason: str | None) -> _Edit:
    start, end = _span(node)
    return _Edit(start=start, end=end, text=text, reason=reason)


def _resolve(name: str, is_package: bool, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    parts = name.split(".")
    if not is_package:
        parts = parts[:-1]
    parts = parts[: len(parts) - (node.level - 1)]
    return ".".join([*parts, node.module] if node.module else parts)


def _spelled(alias: ast.alias, name: str) -> str:
    return f"{name} as {alias.asname}" if alias.asname else name


def _from_target(move: Move, base: str, alias: ast.alias) -> tuple[str, str]:
    """(base, rendered alias) for one name of a `from` statement after the move."""
    full = f"{base}.{alias.name}"
    if full != move.old:
        return move.apply(base), _spelled(alias, alias.name)
    parent, _, leaf = move.new.rpartition(".")
    local = alias.asname or alias.name
    return parent, leaf if local == leaf else f"{leaf} as {local}"


def _statement(base: str, names: list[str]) -> str:
    if base:
        return f"from {base} import {', '.join(names)}"
    return f"import {', '.join(names)}"


def _as_written(node: ast.ImportFrom, base: str) -> list[tuple[str, str]]:
    return [(base, _spelled(a, a.name)) for a in node.names]


def _keeps_meaning(file: _File, node: ast.ImportFrom, pairs: list[tuple[str, str]]) -> bool:
    """Whether the statement as written already gives `pairs` after the move."""
    reader = file.name
    if node.level and file.move.covers(file.name):
        reader = file.move.apply(file.name)
    return pairs == _as_written(node, _resolve(reader, file.is_package, node))


def _rewrite_from(file: _File, node: ast.ImportFrom) -> _Edit | None:
    base = _resolve(file.name, file.is_package, node)
    pairs = [_from_target(file.move, base, alias) for alias in node.names]
    if _keeps_meaning(file, node, pairs):
        return None
    grouped: dict[str, list[str]] = {}
    for target, text in pairs:
        grouped.setdefault(target, []).append(text)
    statements = "; ".join(_statement(b, n) for b, n in grouped.items())
    return _edit(node, statements, _reason(file, bool(node.level)))


def _rewrite_import(file: _File, node: ast.Import) -> _Edit | None:
    names = [_spelled(a, file.move.apply(a.name)) for a in node.names]
    if names == [_spelled(a, a.name) for a in node.names]:
        return None
    return _edit(node, f"import {', '.join(names)}", _reason(file, False))


def _reason(file: _File, relative: bool) -> str | None:
    if relative:
        return "relative"
    return "init" if file.is_package else None


def _dotted(node: ast.expr) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id, *reversed(parts)])


def _plain_imports(tree: ast.Module) -> list[ast.alias]:
    return [a for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]


def _attribute_edits(file: _File) -> list[_Edit]:
    """`a.old.f` in a file where `import a...` binds `a`."""
    plain = [a for a in _plain_imports(file.tree) if not a.asname]
    bound = {a.name.split(".")[0] for a in plain}
    named = any(file.move.covers(a.name) for a in plain)
    reason = None if named else "attribute"
    out: list[_Edit] = []
    for node in ast.walk(file.tree):
        if not isinstance(node, ast.Attribute):
            continue
        chain = _dotted(node)
        if chain == file.move.old and chain.split(".")[0] in bound:
            out.append(_edit(node, file.move.new, reason))
    return out


def _is_import_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call) or not node.args:
        return False
    name = _dotted(node.func) or ""
    return name.split(".")[-1] in {"import_module", "__import__"}


def _moved_strings(file: _File) -> list[ast.Constant]:
    calls = (n for n in ast.walk(file.tree) if _is_import_call(n))
    args = (n.args[0] for n in calls)  # ty: ignore[unresolved-attribute]
    literals = [a for a in args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return [a for a in literals if file.move.covers(str(a.value))]


def _string_edits(file: _File) -> list[_Edit]:
    return [_edit(a, repr(file.move.apply(str(a.value))), "string") for a in _moved_strings(file)]


def _edits(file: _File) -> list[_Edit]:
    out: list[_Edit] = []
    for node in ast.walk(file.tree):
        if isinstance(node, ast.ImportFrom):
            out.append(_rewrite_from(file, node))  # ty: ignore[invalid-argument-type]
        elif isinstance(node, ast.Import):
            out.append(_rewrite_import(file, node))  # ty: ignore[invalid-argument-type]
    return [e for e in out if e] + _attribute_edits(file) + _string_edits(file)


def _apply_edits(source: bytes, edits: list[_Edit]) -> bytes:
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))

    def offset(point: tuple[int, int]) -> int:
        return starts[point[0] - 1] + point[1]

    for edit in sorted(edits, key=lambda e: e.start, reverse=True):
        source = source[: offset(edit.start)] + edit.text.encode() + source[offset(edit.end) :]
    return source


def _rewrite_file(tree: Tree, move: Move, name: str) -> set[str]:
    path = tree.files[name]
    source = path.read_bytes()
    try:
        parsed = ast.parse(source)
    except SyntaxError:
        return set()
    file = _File(name=name, is_package=name in tree.packages, tree=parsed, move=move)
    edits = _edits(file)
    if not edits:
        return set()
    written = _apply_edits(source, edits)
    ast.parse(written)  # a harness failure, not a sample, if this raises
    path.write_bytes(written)
    return {e.reason for e in edits if e.reason}


def _top(tree: Tree, name: str) -> Path:
    depth = len(name.split(".")) - 1 + (name in tree.packages)
    return tree.files[name].parents[depth]


def _add_packages(tree: Tree, move: Move) -> None:
    if move.old.rpartition(".")[0] not in tree.packages:
        return
    top = _top(tree, move.old)
    parts = move.new.split(".")[:-1]
    for end in range(1, len(parts) + 1):
        folder = top.joinpath(*parts[:end])
        if not folder.exists():
            folder.mkdir()
            (folder / "__init__.py").write_text("")


def _relocate(tree: Tree, move: Move) -> None:
    source = tree.files[move.old]
    home = _top(tree, move.old).joinpath(*move.new.split("."))
    _add_packages(tree, move)
    if move.old in tree.packages:
        shutil.move(source.parent, home)
    else:
        home.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(source, home.with_suffix(".py"))


def perform(tree: Tree, move: Move, skip: frozenset[str] = frozenset()) -> set[str]:
    """Rewrite every module but `skip` and move the files; return why it was not clean."""
    dirty: set[str] = set()
    for name in tree.files:
        if name not in skip:
            dirty |= _rewrite_file(tree, move, name)
    if move.old not in skip:
        _relocate(tree, move)
    return dirty


def import_names(source: str) -> set[tuple[str, int, str]]:
    """What the import statements of `source` name, for comparing two files."""
    out: set[tuple[str, int, str]] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            out |= {(node.module or "", node.level, a.name) for a in node.names}
        elif isinstance(node, ast.Import):
            out |= {("", 0, a.name) for a in node.names}
    return out - {("typing", 0, "TYPE_CHECKING"), ("__future__", 0, "annotations")}

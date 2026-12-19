"""Split one module into several along a spec, moving definitions without retyping them (#912).

    uv run python bench/split_module.py --spec SPEC.toml [--dry-run]

The spec names the source file, what each new module receives and, optionally, a
facade that re-exports names so existing importers keep working:

    source = "src/pkg/big.py"

    [modules.big_models]
    docstring = "The value objects."
    names = ["Foo", "FOO_LIMIT"]

    [modules.big_check]
    docstring = "The checks."
    names = ["check", "_helper"]

    [facade]
    names = ["Foo", "check"]

The tool refuses, before writing anything, a spec that leaves a definition
unassigned or assigns it twice, a source with a top-level statement it does not
know how to move, a plan whose new modules import each other in a cycle (it names
the definitions that make the edges), and a split that would lose a line. A
definition moves verbatim, with the comments directly above it and its decorators;
no body is edited. Imports are rebuilt from the source's own: each new module keeps
those it uses and imports a name another new module owns from that module.

It proves the code moved, not that behaviour is unchanged: the PR still needs the
output-equivalence proof (`bench/equivalence.py`), and the split itself stays a
design decision. Run `ruff check --fix --select I` and `ruff format` on the result
to order the imports. The source file becomes the facade, or is removed without one.

archy:owns        Plan, Segment, Source, SplitError, main, plan_split, write_plan
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections import Counter
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class SplitError(Exception):
    """A spec or a plan that must not be written; the message says what to change."""


class Segment(BaseModel):
    """One top-level definition: its names and its source lines, comments included."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    names: tuple[str, ...]
    lines: tuple[str, ...]
    node: ast.stmt


class Plan(BaseModel):
    """The files a split would write, keyed by path."""

    model_config = ConfigDict(frozen=True)

    files: dict[Path, str]
    removed: tuple[Path, ...]


def _names_of(node: ast.stmt) -> list[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    return []


def _start_line(node: ast.stmt, lines: list[str]) -> int:
    """The 1-based first line of `node`: its decorators and the comment lines above it."""
    first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
    while first > 1 and lines[first - 2].lstrip().startswith("#"):
        first -= 1
    return first


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _is_type_checking(node: ast.If) -> bool:
    return ast.unparse(node.test) in {"TYPE_CHECKING", "typing.TYPE_CHECKING"}


class Source(BaseModel):
    """A parsed source: its imports, its definitions and the lines nothing accounts for."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    imports: tuple[ast.stmt, ...]
    type_checking: tuple[ast.stmt, ...]
    segments: tuple[Segment, ...]
    future: bool
    stray: tuple[str, ...]


def _span(node: ast.stmt) -> range:
    return range(node.lineno, (node.end_lineno or node.lineno) + 1)


def _import_kind(node: ast.stmt) -> str | None:
    if isinstance(node, ast.ImportFrom) and node.module == "__future__":
        return "future"
    return "import" if isinstance(node, (ast.Import, ast.ImportFrom)) else None


def _kind(node: ast.stmt) -> str:
    """What a top-level statement is to the split, or a refusal for one that cannot move."""
    if _is_docstring(node):
        return "docstring"
    if kind := _import_kind(node):
        return kind
    if isinstance(node, ast.If) and _is_type_checking(node):
        return "checking"
    if _names_of(node):
        return "definition"
    raise SplitError(
        f"line {node.lineno}: a top-level {type(node).__name__} statement "
        "cannot be moved; make it a definition or move it by hand first"
    )


def _checking_imports(node: ast.stmt) -> list[ast.stmt]:
    body: list[ast.stmt] = getattr(node, "body", [])
    return [b for b in body if isinstance(b, (ast.Import, ast.ImportFrom))]


def _read_source(path: Path) -> Source:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    imports: list[ast.stmt] = []
    checking: list[ast.stmt] = []
    segments: list[Segment] = []
    covered: set[int] = set()
    future = False
    for node in ast.parse(text).body:
        kind = _kind(node)
        if kind == "definition":
            start = _start_line(node, lines)
            segments.append(
                Segment(
                    names=tuple(_names_of(node)),
                    lines=tuple(lines[start - 1 : _span(node).stop - 1]),
                    node=node,
                )
            )
            covered.update(range(start, _span(node).stop))
            continue
        covered.update(_span(node))
        if kind == "future":
            future = True
        elif kind == "import":
            imports.append(node)
        elif kind == "checking":
            checking.extend(_checking_imports(node))
    stray = [
        f"line {i}: {line.strip()}"
        for i, line in enumerate(lines, start=1)
        if i not in covered and line.strip()
    ]
    return Source(
        imports=tuple(imports),
        type_checking=tuple(checking),
        segments=tuple(segments),
        future=future,
        stray=tuple(stray),
    )


def _assign(spec: dict, defined: set[str]) -> dict[str, str]:
    owner: dict[str, str] = {}
    for module, body in spec["modules"].items():
        for name in body["names"]:
            if name not in defined:
                raise SplitError(f"{module}: {name!r} is not defined at the top of the source")
            if name in owner:
                raise SplitError(f"{name!r} is assigned to both {owner[name]} and {module}")
            owner[name] = module
    return owner


def _refuse_split_statement(segments: list[Segment], owner: dict[str, str]) -> None:
    for seg in segments:
        if len({owner.get(n) for n in seg.names}) > 1:
            raise SplitError(f"{', '.join(seg.names)} are one statement; assign them together")


def _owners(spec: dict, source: Source) -> dict[str, str]:
    """Map each defined name to the module that receives it, refusing a bad assignment."""
    defined = {n for seg in source.segments for n in seg.names}
    owner = _assign(spec, defined)
    _refuse_split_statement(source.segments, owner)
    unassigned = sorted(defined - owner.keys())
    if unassigned:
        raise SplitError(f"the spec leaves these definitions unassigned: {', '.join(unassigned)}")
    return owner


def _used_names(segments: Sequence[Segment]) -> set[str]:
    used: set[str] = set()
    for seg in segments:
        for node in ast.walk(seg.node):
            if isinstance(node, ast.Name):
                used.add(node.id)
    return used


def _bound(alias: ast.alias) -> str:
    return alias.asname or alias.name.split(".")[0]


def _render_import(node: ast.stmt, keep: list[ast.alias]) -> str:
    parts = ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in keep)
    if isinstance(node, ast.ImportFrom):
        return f"from {'.' * node.level}{node.module or ''} import {parts}"
    return f"import {parts}"


def _kept_imports(nodes: Sequence[ast.stmt], used: set[str]) -> list[str]:
    out: list[str] = []
    for node in nodes:
        assert isinstance(node, (ast.Import, ast.ImportFrom))
        keep = [a for a in node.names if _bound(a) in used]
        if keep:
            out.append(_render_import(node, keep))
    return out


def _cross_imports(module: str, used: set[str], owner: dict[str, str]) -> dict[str, list[str]]:
    """The names `module` takes from each other new module, by that module."""
    wanted: dict[str, list[str]] = {}
    for name in sorted(used):
        other = owner.get(name)
        if other is not None and other != module:
            wanted.setdefault(other, []).append(name)
    return wanted


def _visit(
    node: str, edges: dict[str, set[str]], state: dict[str, int], stack: list[str]
) -> list[str] | None:
    state[node] = 1
    stack.append(node)
    for nxt in sorted(edges.get(node, ())):
        if found := _step(nxt, edges, state, stack):
            return found
    stack.pop()
    state[node] = 2
    return None


def _step(
    nxt: str, edges: dict[str, set[str]], state: dict[str, int], stack: list[str]
) -> list[str] | None:
    """The cycle closed by the edge into `nxt`, or the one found below it, else None."""
    if state.get(nxt) == 1:
        return [*stack[stack.index(nxt) :], nxt]
    return None if nxt in state else _visit(nxt, edges, state, stack)


def _find_cycle(edges: dict[str, set[str]]) -> list[str] | None:
    """A cycle as the modules along it, the first repeated at the end, or None."""
    state: dict[str, int] = {}
    for start in sorted(edges):
        if start not in state and (found := _visit(start, edges, state, [])):
            return found
    return None


def _refuse_cycle(cross: dict[str, dict[str, list[str]]]) -> None:
    cycle = _find_cycle({m: set(d) for m, d in cross.items()})
    if cycle is None:
        return
    steps = [f"{a} imports {', '.join(cross[a][b])} from {b}" for a, b in pairwise(cycle)]
    raise SplitError(
        "the plan creates an import cycle: "
        + "; ".join(steps)
        + ". Move one of the named definitions to the module that needs it."
    )


def _module_text(
    head: list[str], imports: list[str], checking: list[str], segments: Sequence[Segment]
) -> str:
    if checking:
        imports = [*imports, "from typing import TYPE_CHECKING"]
    head = [*head, *imports]
    if checking:
        head += ["", "if TYPE_CHECKING:", *(f"    {c}" for c in checking)]
    body = "\n\n\n".join("\n".join(seg.lines) for seg in segments)
    return "\n".join(head).rstrip() + "\n\n\n" + body + "\n"


def _head(docstring: str, future: bool) -> list[str]:
    head = [f'"""{docstring}"""', ""]
    return [*head, "from __future__ import annotations", ""] if future else head


def _facade_text(docstring: str, names: list[str], owner: dict[str, str], package: str) -> str:
    """The source file as a re-export of `names` from the modules that now own them."""
    by_module: dict[str, list[str]] = {}
    for name in names:
        if name not in owner:
            raise SplitError(f"facade: {name!r} is not a definition of the source")
        by_module.setdefault(owner[name], []).append(name)
    lines = _head(docstring, future=True)
    for module in sorted(by_module):
        parts = ", ".join(f"{n} as {n}" for n in by_module[module])
        lines.append(f"from {package}.{module} import {parts}")
    return "\n".join(lines) + "\n"


def _package_of(path: Path) -> str:
    parts: list[str] = []
    folder = path.resolve().parent
    while (folder / "__init__.py").exists():
        parts.append(folder.name)
        folder = folder.parent
    return ".".join(reversed(parts))


def _assert_nothing_lost(source: Source, files: dict[Path, str]) -> None:
    """Every definition line must appear in the output as often as in the source."""
    wanted = Counter(line.strip() for seg in source.segments for line in seg.lines if line.strip())
    have = Counter(line.strip() for text in files.values() for line in text.splitlines())
    missing = wanted - have
    if missing:
        raise SplitError("the split would lose: " + "; ".join(sorted(missing)))


def _imports_for(source: Source, used: set[str]) -> tuple[list[str], list[str]]:
    return _kept_imports(source.imports, used), _kept_imports(source.type_checking, used)


def _refuse_stray(source: Source) -> None:
    if source.stray:
        raise SplitError(
            "these lines belong to no definition and would be lost: " + "; ".join(source.stray)
        )


def _facade_for(spec: dict, owner: dict[str, str], package: str) -> str | None:
    """The source as a re-export module when the spec has a facade, else None."""
    if "facade" not in spec:
        return None
    doc = spec["facade"].get("docstring", "Re-exports, so existing importers keep working.")
    return _facade_text(doc, spec["facade"]["names"], owner, package)


def plan_split(spec: dict, base: Path) -> Plan:
    """Build the files a spec describes, or raise `SplitError`; nothing is written."""
    source_path = base / spec["source"]
    source = _read_source(source_path)
    _refuse_stray(source)
    owner = _owners(spec, source)
    package = _package_of(source_path)
    by_module = {m: [s for s in source.segments if owner[s.names[0]] == m] for m in spec["modules"]}
    cross = {m: _cross_imports(m, _used_names(segs), owner) for m, segs in by_module.items()}
    _refuse_cycle(cross)
    files: dict[Path, str] = {}
    for module, segs in by_module.items():
        head = _head(spec["modules"][module]["docstring"], source.future)
        imports, checking = _imports_for(source, _used_names(segs))
        imports += [f"from {package}.{o} import {', '.join(n)}" for o, n in cross[module].items()]
        files[source_path.with_name(f"{module}.py")] = _module_text(head, imports, checking, segs)
    _assert_nothing_lost(source, files)
    facade = _facade_for(spec, owner, package)
    if facade is None:
        return Plan(files=files, removed=(source_path,))
    files[source_path] = facade
    return Plan(files=files, removed=())


def write_plan(plan: Plan) -> None:
    """Write every file of the plan and remove what it replaces."""
    for path, text in plan.files.items():
        path.write_text(text, encoding="utf-8")
    for path in plan.removed:
        path.unlink()


def _load_spec(path: Path) -> dict:
    """The spec file; `tomllib` is 3.11+, so it is imported only when a spec is read."""
    import tomllib

    return tomllib.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true", help="plan and check, write nothing")
    args = parser.parse_args(argv)
    spec = _load_spec(args.spec)
    try:
        plan = plan_split(spec, Path.cwd())
    except SplitError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    for path in plan.files:
        print(f"{'would write' if args.dry_run else 'write'} {path}")
    if not args.dry_run:
        write_plan(plan)
    return 0


if __name__ == "__main__":
    sys.exit(main())

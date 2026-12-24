"""Check `names` on import edges against an `ast`-only oracle (#1720).

Bar 1 of docs/research/EDGE_NAMES_PREREG.md. Parsing and resolution here are this
file's own, on the standard library `ast`; archy is only run as a subprocess, for
`graph --format json`, which also supplies the module set.

    uv run --python 3.14 python bench/edge_names_oracle.py --repos DIR [--seed DIR] [names...]

Run it on the newest Python in the corpus: `ast` reads only its own grammar, and
home-assistant uses 3.14's.

`--repos` receives each project's tree at its pin. `--seed` is an existing set of
clones to export from without touching them; a project not there is cloned.

archy:owns        Mod, Project, main, materialize, measure
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from _common import REPO_ROOT, load_manifest
from pydantic import BaseModel, ConfigDict

_REEXPORT_DEPTH = 8
# A target's names are unknown once any statement behind the pair hides them.
_UNKNOWN = None

Pair = tuple[str, str]
Take = tuple[str, str | None]


class Mod(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    name: str
    is_package: bool
    tree: ast.Module


class Project(BaseModel):
    """The module set, and each package's re-exports as `name -> (module, name there)`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    known: frozenset[str]
    reexports: dict[str, dict[str, tuple[str, str]]] = {}


def materialize(proj: dict, repos: Path, seed: Path | None) -> Path | None:
    """The project's tree at its pin under `repos`; None if it cannot be had."""
    target = repos / proj["name"]
    if target.is_dir():
        return target
    if proj["name"] == "archy":
        source, ref = REPO_ROOT, "origin/main"
    else:
        source, ref = (seed or repos) / proj["name"], proj["sha"]
        if not _has(source, ref):
            source = repos / "_clones" / proj["name"]
            url = f"https://github.com/{proj['repo']}.git"
            if not source.is_dir():
                subprocess.run(["git", "clone", "--quiet", url, str(source)], check=False)
    if not _has(source, ref):
        return None
    target.mkdir(parents=True)
    archive = subprocess.run(
        ["git", "-C", str(source), "archive", ref], capture_output=True, check=True
    )
    subprocess.run(["tar", "-x", "-C", str(target)], input=archive.stdout, check=True)
    return target


def _has(clone: Path, ref: str) -> bool:
    command = ["git", "-C", str(clone), "cat-file", "-e", f"{ref}^{{commit}}"]
    return clone.is_dir() and subprocess.run(command, capture_output=True).returncode == 0


def _prefix(dotted: str, known: frozenset[str]) -> str:
    """The longest module in the project that `dotted` starts with, else its top name."""
    parts = dotted.split(".")
    for end in range(len(parts), 0, -1):
        if ".".join(parts[:end]) in known:
            return ".".join(parts[:end])
    return parts[0]


def _under(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


def _relative_base(node: ast.ImportFrom, mod: Mod) -> str | None:
    package = mod.name.split(".") if mod.is_package else mod.name.split(".")[:-1]
    up = node.level - 1
    if up >= len(package):
        return None
    base = package[: len(package) - up]
    return ".".join([*base, node.module] if node.module else base)


def _sibling(written: str, source: str, known: frozenset[str]) -> str:
    """A bare name in a directory that is not a package means the file beside it."""
    head = written.split(".")[0]
    folder = source.rpartition(".")[0]
    if not _is_foreign(head, written, known) or not _is_loose_folder(folder, known):
        return written
    return f"{folder}.{written}" if f"{folder}.{head}" in known else written


def _is_foreign(head: str, written: str, known: frozenset[str]) -> bool:
    return head not in known and _prefix(written, known) == head


def _is_loose_folder(folder: str, known: frozenset[str]) -> bool:
    return bool(folder) and folder not in known


def _src(written: str, known: frozenset[str]) -> str:
    top = written.split(".")[0]
    if _keeps_its_name(top, known):
        return written
    return f"src.{written}" if f"src.{top}" in known else written


def _keeps_its_name(top: str, known: frozenset[str]) -> bool:
    return top in sys.stdlib_module_names or top in known


def _fallback(base: str, mod: Mod, known: frozenset[str]) -> str | None:
    """Where an import of `base` lands; None for a false import of a holding package."""
    target = _prefix(base, known)
    return None if _holds_importer(target, base, mod, known) else target


def _holds_importer(target: str, base: str, mod: Mod, known: frozenset[str]) -> bool:
    return target != base and target in known and _under(mod.name, target)


def _takes(base: str, names: list[str], mod: Mod, project: Project) -> list[Take]:
    """`(target, entry)` for each name of `from base import names`; entry None is unknown."""
    found: list[Take] = []
    missed: list[str] = []
    for name in names:
        take = _routed(base, name, project)
        if take is None:
            missed.append(name)
        else:
            found.append(take)
    if found and base not in project.known:
        return found
    return found + _left_on_base(base, missed, mod, project.known)


def _routed(base: str, name: str, project: Project) -> Take | None:
    """A submodule or a re-export, which leaves `base`; None for a name that stays."""
    if name != "*" and f"{base}.{name}" in project.known:
        return f"{base}.{name}", _UNKNOWN
    return project.reexports.get(base, {}).get(name)


def _left_on_base(base: str, names: list[str], mod: Mod, known: frozenset[str]) -> list[Take]:
    target = base if base in known else _fallback(base, mod, known)
    if target is None:
        return []
    return [
        (target, _UNKNOWN if name == "*" else f"{base}.{name}".removeprefix(f"{target}."))
        for name in names
    ]


def _from_takes(node: ast.ImportFrom, mod: Mod, project: Project) -> list[Take]:
    names = [alias.name for alias in node.names]
    if node.level:
        base = _relative_base(node, mod)
        return [] if base is None else _takes(base, names, mod, project)
    written = _sibling(node.module or "", mod.name, project.known)
    base = _src(written, project.known)
    takes = _takes(base, names, mod, project)
    if base == written:
        return takes
    others = [take for take in takes if take[0] != mod.name]
    return others or _takes(written, names, mod, project)


def _plain_targets(node: ast.Import, mod: Mod, known: frozenset[str]) -> Iterator[str]:
    for alias in node.names:
        written = _sibling(alias.name, mod.name, known)
        base = _src(written, known)
        target = _fallback(base, mod, known)
        if base != written and target in (None, mod.name):
            target = _fallback(written, mod, known)
        if target is not None:
            yield target


def _literal_import(node: ast.Call) -> str | None:
    """The absolute module an import call spells out, if it does."""
    if ast.unparse(node.func) not in ("importlib.import_module", "import_module", "__import__"):
        return None
    value = getattr(node.args[0], "value", None) if node.args else None
    if not isinstance(value, str):
        return None
    return None if value.startswith(".") else value


def _dynamic_target(node: ast.Call, known: frozenset[str]) -> str | None:
    value = _literal_import(node)
    target = None if value is None else _src(value, known)
    return target if target in known else None


def _reexports(modules: list[Mod], known: frozenset[str]) -> dict[str, dict[str, tuple[str, str]]]:
    packages = (m for m in modules if m.is_package)
    maps = {m.name: dict(_package_bindings(m, known)) for m in packages}
    for package, bindings in maps.items():
        for local, binding in bindings.items():
            bindings[local] = _chased(maps, package, binding)
    return maps


def _package_bindings(mod: Mod, known: frozenset[str]) -> Iterator[tuple[str, tuple[str, str]]]:
    imports = (n for n in ast.walk(mod.tree) if isinstance(n, ast.ImportFrom))
    for node in imports:
        base = _reexport_base(node, mod, known)
        if base in known:
            yield from _bound_names(node, base)


def _bound_names(node: ast.ImportFrom, base: str) -> Iterator[tuple[str, tuple[str, str]]]:
    for alias in node.names:
        if alias.name != "*":
            yield alias.asname or alias.name, (base, alias.name)


def _reexport_base(node: ast.ImportFrom, mod: Mod, known: frozenset[str]) -> str | None:
    if node.level:
        return _relative_base(node, mod)
    base = _src(node.module or "", known)
    return base if _under(base, mod.name) else None


def _chased(
    maps: dict[str, dict[str, tuple[str, str]]], package: str, binding: tuple[str, str]
) -> tuple[str, str]:
    """Follow a re-export of a re-export to the module that has the name."""
    target, name = binding
    seen = {package}
    for _ in range(_REEXPORT_DEPTH):
        deeper = maps.get(target, {}).get(name)
        if deeper is None or deeper[0] in seen:
            break
        seen.add(target)
        target, name = deeper
    return target, name


def _expected(modules: list[Mod], known: frozenset[str]) -> dict[Pair, set[str | None] | None]:
    """Entries per pair from `from` statements, with None added where one hides them."""
    project = Project(known=known, reexports=_reexports(modules, known))
    from_entries: dict[Pair, set[str | None]] = {}
    hidden: set[Pair] = set()
    for mod in modules:
        for node in ast.walk(mod.tree):
            for target, entry in _named_takes(node, mod, project):
                from_entries.setdefault((mod.name, target), set()).add(entry)
            hidden |= {(mod.name, t) for t in _hidden_targets(node, mod, known)}
    return {
        pair: _UNKNOWN if pair in hidden or _UNKNOWN in entries else entries
        for pair, entries in from_entries.items()
    }


def _named_takes(node: ast.AST, mod: Mod, project: Project) -> list[Take]:
    # `__future__` is a compiler directive: archy makes no edge for it.
    if not isinstance(node, ast.ImportFrom) or node.module == "__future__":
        return []
    return _from_takes(node, mod, project)


def _hidden_targets(node: ast.AST, mod: Mod, known: frozenset[str]) -> Iterator[str]:
    """What `node` imports whole: `import x`, or a literal import call."""
    if isinstance(node, ast.Import):
        yield from _plain_targets(node, mod, known)
    elif isinstance(node, ast.Call) and (target := _dynamic_target(node, known)):
        yield target


def _load(nodes: list[dict]) -> tuple[list[Mod], set[str]]:
    modules: list[Mod] = []
    unparsed: set[str] = set()
    for node in nodes:
        # A `.pyi` or extension leaf is a node with no imports of its own.
        if node.get("external") or not node["path"].endswith(".py"):
            continue
        try:
            tree = ast.parse(Path(node["path"]).read_bytes())
        except (SyntaxError, ValueError):
            unparsed.add(node["id"])
            continue
        modules.append(Mod(name=node["id"], is_package=node["is_package"], tree=tree))
    return modules, unparsed


def measure(root: Path) -> dict:
    command = [sys.executable, "-m", "archy.cli", "graph", str(root), "--format", "json"]
    out = subprocess.run(command, capture_output=True, text=True, check=True)
    graph = json.loads(out.stdout)
    known = frozenset(n["id"] for n in graph["nodes"] if not n.get("external"))
    modules, unparsed = _load(graph["nodes"])
    expected = _expected(modules, known)
    actual = {
        (e["source"], e["target"]): e["names"]
        for e in graph["edges"]
        if e["source"] not in unparsed
    }
    pairs = set(expected) | {pair for pair, names in actual.items() if names is not None}
    return {
        "pairs": len(pairs),
        "named": sum(1 for p in pairs if isinstance(actual.get(p), list)),
        "unparsed": len(unparsed),
        "mismatches": _mismatches(pairs, expected, actual),
    }


def _mismatches(pairs: set[Pair], expected: dict, actual: dict) -> list[dict]:
    found = []
    for pair in sorted(pairs):
        entries = expected.get(pair, "no from-import")
        want = sorted(e for e in entries if e is not None) if isinstance(entries, set) else entries
        got = actual.get(pair, "no edge")
        if want != got:
            found.append({"source": pair[0], "target": pair[1], "oracle": want, "archy": got})
    return found


def _measure_project(proj: dict, repos: Path, seed: Path | None) -> dict | None:
    """One project's row, or None, having said why, if it could not be measured."""
    tree = materialize(proj, repos, seed)
    if tree is None:
        return None
    try:
        return measure(tree / proj["src_dir"])
    except subprocess.CalledProcessError as exc:
        print(f"{proj['name']}: not measured: {exc.stderr[-300:]}", flush=True)
        return None


def _report(name: str, row: dict) -> dict[str, int]:
    """Print a project's row and its first mismatches; return its counts."""
    found = row.pop("mismatches")
    print(f"{name}: {row} mismatches={len(found)}", flush=True)
    for mismatch in found[:10]:
        print(f"    {mismatch}", flush=True)
    return row | {"mismatches": len(found)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=Path, required=True)
    parser.add_argument("--seed", type=Path)
    parser.add_argument("names", nargs="*")
    args = parser.parse_args(argv)
    args.repos.mkdir(parents=True, exist_ok=True)
    totals: Counter[str] = Counter(pairs=0, named=0, unparsed=0, mismatches=0)
    skipped: list[str] = []
    for proj in load_manifest():
        if args.names and proj["name"] not in args.names:
            continue
        row = _measure_project(proj, args.repos.resolve(), args.seed)
        if row is None:
            skipped.append(proj["name"])
        else:
            totals.update(_report(proj["name"], row))
    print(f"total: {dict(totals)} not measured: {skipped}")
    return 1 if totals["mismatches"] or skipped else 0


if __name__ == "__main__":
    raise SystemExit(main())

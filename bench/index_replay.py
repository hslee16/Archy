#!/usr/bin/env python
"""Replay real commit transitions: the warm MCP graph must equal a cold build (#1261).

For each repository, one server-side index manager (with its watcher) and one
`.archy/index.db` live through a sequence of working-tree states. After each
transition the graph is asked for twice through the MCP tools' own warm path and
compared with a cold `build_graph`, the score (with and without externals, each
asked for twice) and the score `snapshot`, `diff` and `simulate` reuse with a cold
`compute_score`, and the cached file rows with `discover_modules` (the inventory,
not only the answers).

The states are real first-parent commits, chosen for renames, deletions,
additions and package/module swaps, followed by scripted edits for what history
rarely contains: files under excluded directories, unreadable directories,
`archy.yaml` and `pyproject.toml` changes, and a same-size edit with a restored
mtime. This is the acceptance test for anything cached above the parse layer
(#814): it must report N of N.

Each transition is one ledger row, so an interrupted run resumes. The recorded
run for #814 is `bench/index_replay.jsonl`.

Usage:
    uv run python bench/index_replay.py --repo flask --repo msgspec
    uv run python bench/index_replay.py --repo django --max-seconds 500   # rerun to resume

Exit 0 when every measured transition matches, 1 on a mismatch, 3 when stopped by
`--max-seconds` with transitions left.

archy:owns        Run, Unit, compare, history_units, main, plan_units, replay,
                  scripted_units, summarise
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from _common import REPO_ROOT, load_manifest
from _supervise import Ledger
from pydantic import BaseModel, ConfigDict

from archy import mcp_runs_core, watcher
from archy.graph import (
    DEFAULT_IGNORED_DIRS,
    build_graph,
    discover_modules,
    graph_to_dict,
    internal_subgraph,
)
from archy.scan_config import graph_kwargs, resolve_max_modules
from archy.score import compute_score

DEFAULT_CACHE = Path("/tmp/archy_replay")
DEFAULT_LEDGER = REPO_ROOT / "bench" / "cache" / "index_replay.jsonl"
HISTORY_DEPTH = 3000
PER_CATEGORY = 3
# Trees a whole-repository scan refuses (two files, one module name). The tools
# get a manager only for a repository root, so these are excluded, not avoided
# by scanning a subdirectory.
BASE_EXCLUDE: dict[str, tuple[str, ...]] = {"flask": ("examples",)}


class Unit(BaseModel):
    """One transition: how to reach the next working-tree state."""

    model_config = ConfigDict(frozen=True)

    label: str
    apply: Callable[[Path], None]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


# --- real history -------------------------------------------------------------


def _moved(changes: list[list[str]]) -> tuple[set[str], set[str], set[str]]:
    """`(paths gone, paths new, kinds of change)` for the `.py` files of a commit."""
    gone: set[str] = set()
    new: set[str] = set()
    kinds: set[str] = set()
    names = {"R": "rename", "D": "delete", "A": "add"}
    for status, *paths in changes:
        if status[0] not in names or not paths[-1].endswith(".py"):
            continue
        kinds.add(names[status[0]])
        if status[0] != "A":
            gone.add(paths[0])
        if status[0] != "D":
            new.add(paths[-1])
    return gone, new, kinds


def _under_excluded_dir(path: str) -> bool:
    return any(p in DEFAULT_IGNORED_DIRS or p.startswith(".") for p in Path(path).parts[:-1])


def _became_packages(modules: set[str], packages: set[str]) -> bool:
    return any(f"{p[:-3]}/__init__.py" in packages for p in modules)


def _categories(changes: list[list[str]]) -> set[str]:
    """What a commit's name-status lines exercise."""
    gone, new, found = _moved(changes)
    if any(map(_under_excluded_dir, new)):
        found.add("excluded-dir")
    if _became_packages(gone, new):
        found.add("module-to-package")
    if _became_packages(new, gone):
        found.add("package-to-module")
    return found


def _history(root: Path, tip: str) -> list[tuple[str, set[str]]]:
    """First-parent commits below `tip`, newest first, with their categories."""
    log = _git(
        root,
        "log",
        "--first-parent",
        "--diff-merges=first-parent",
        "-M",
        "--name-status",
        "--format=%x01%H",
        f"-n{HISTORY_DEPTH}",
        tip,
    )
    commits = []
    for block in log.split("\x01")[1:]:
        lines = block.strip().splitlines()
        changes = [line.split("\t") for line in lines[1:] if "\t" in line]
        commits.append((lines[0], _categories(changes)))
    return commits


def _choose(commits: list[tuple[str, set[str]]], recent: int) -> list[tuple[str, str]]:
    """`(sha, why)` for the commits to replay, oldest first."""
    chosen: dict[str, str] = {sha: "recent" for sha, _ in commits[:recent]}
    seen: Counter[str] = Counter()
    # The oldest commit fetched has no parent to start from when history is short.
    for sha, found in commits[:-1]:
        for category in sorted(found - {"add"}):
            if seen[category] < PER_CATEGORY:
                seen[category] += 1
                chosen[sha] = category
    return [(sha, chosen[sha]) for sha, _ in reversed(commits) if sha in chosen]


def history_units(root: Path, tip: str, recent: int, exclude: tuple[str, ...]) -> list[Unit]:
    """Checkouts, oldest first: each chosen commit preceded by its first parent."""
    steps: list[tuple[str, str]] = []
    for sha, why in _choose(_history(root, tip), recent):
        parents = _git(root, "rev-list", "--parents", "-n1", sha).split()[1:]
        steps += [(parents[0] if parents else sha, "parent"), (sha, why)]
    units: list[Unit] = []
    at = ""
    for target, label in steps:
        if target != at:
            units.append(Unit(label=f"{label}:{target[:10]}", apply=_checkout(target, exclude)))
            at = target
    return units


def _config(root: Path, exclude: tuple[str, ...], roots: tuple[str, ...] = ()) -> None:
    """The scratch `archy.yaml` a repository is scanned under, if it needs one."""
    if not exclude and not roots:
        (root / "archy.yaml").unlink(missing_ok=True)
        return
    _write(
        root,
        "archy.yaml",
        f"exclude: [{', '.join(exclude)}]\nroots: [{', '.join(roots)}]\n"
        "layers:\n  all:\n    modules: ['zz_none.**']\n",
    )


def _checkout(sha: str, exclude: tuple[str, ...]) -> Callable[[Path], None]:
    def apply(root: Path) -> None:
        _git(root, "checkout", "--quiet", "--force", sha)
        _git(root, "clean", "-fdxq", "-e", ".archy")
        _config(root, exclude)

    return apply


# --- scripted transitions -----------------------------------------------------


def _target_package(root: Path) -> str:
    """The shallowest scanned package, relative to `root`, to script edits in."""
    resolved = root.resolve()
    packages = [
        m.path.parent.relative_to(resolved)
        for m in discover_modules(root, **graph_kwargs(root))
        if m.is_package and m.path.parent != resolved and m.path.is_relative_to(resolved)
    ]
    best = min(packages, key=lambda p: ("test" in p.as_posix(), len(p.parts), p.as_posix()))
    return best.as_posix()


class _Script(BaseModel):
    """Cumulative edits for the cases real history rarely contains, in `SCRIPT` order."""

    model_config = ConfigDict(frozen=True)

    pkg: str
    exclude: tuple[str, ...]

    @property
    def name(self) -> str:
        return Path(self.pkg).name

    @property
    def probe(self) -> str:
        return f"{self.pkg}/zz_probe"

    @property
    def other(self) -> str:
        return f"{self.pkg}/zz_other.py"

    def add_modules(self, r: Path) -> None:
        _write(r, self.other, "VALUE = 1\n")
        _write(r, f"{self.probe}.py", f"from {self.name} import zz_other\n")

    def module_to_package(self, r: Path) -> None:
        (r / f"{self.probe}.py").unlink()
        _write(r, f"{self.probe}/__init__.py", f"from {self.name} import zz_other\n")
        _write(r, f"{self.probe}/inner.py", f"from {self.name}.zz_probe import zz_other\n")

    def package_to_module(self, r: Path) -> None:
        shutil.rmtree(r / self.probe)
        _write(r, f"{self.probe}.py", "import os\n")

    def rename(self, r: Path) -> None:
        (r / self.other).rename(r / f"{self.pkg}/zz_renamed.py")

    def excluded_dirs(self, r: Path) -> None:
        for folder in ("build/lib", ".hidden", "node_modules", f"{self.pkg}/__pycache__"):
            _write(r, f"{folder}/zz_ignored.py", "import os\n")

    def excluded_becomes_package(self, r: Path) -> None:
        _write(r, "build/__init__.py", "")
        _write(r, "build/lib/__init__.py", "")

    def excluded_again(self, r: Path) -> None:
        (r / "build/__init__.py").unlink()
        (r / "build/lib/__init__.py").unlink()

    def same_size_restored_mtime(self, r: Path) -> None:
        path = r / f"{self.probe}.py"
        before = path.stat()
        path.write_text("import re\n", encoding="utf-8")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    def stub_leaf(self, r: Path) -> None:
        _write(r, f"{self.pkg}/zz_stub.pyi", f"from {self.name} import zz_renamed\nimport os\n")
        _write(r, f"{self.probe}.py", f"from {self.name} import zz_stub\n")

    def unreadable(self, r: Path) -> None:
        _write(r, f"{self.pkg}/zz_locked/__init__.py", "")
        _write(r, f"{self.pkg}/zz_locked/inside.py", "import os\n")
        (r / f"{self.pkg}/zz_locked").chmod(0)

    def readable(self, r: Path) -> None:
        (r / f"{self.pkg}/zz_locked").chmod(0o755)

    def delete_dir(self, r: Path) -> None:
        shutil.rmtree(r / f"{self.pkg}/zz_locked")

    def pyproject_script(self, r: Path) -> None:
        _write(
            r, "zz_tool/pyproject.toml", f'[project.scripts]\nzz = "{self.name}.zz_renamed:VALUE"\n'
        )
        _write(r, "zz_tool/zz_pkg/__init__.py", "")

    def pyproject_broken(self, r: Path) -> None:
        _write(r, "zz_tool/pyproject.toml", "[project\n")

    def pyproject_gone(self, r: Path) -> None:
        (r / "zz_tool/pyproject.toml").unlink()

    def namespace_import(self, r: Path) -> None:
        _write(r, "zz_space/zz_member/__init__.py", "import zz_space\n")

    def namespace_closed(self, r: Path) -> None:
        _write(r, "zz_space/__init__.py", "")

    def config_exclude(self, r: Path) -> None:
        _config(r, (*self.exclude, "zz_space"))

    def config_roots(self, r: Path) -> None:
        (r / "zz_space/__init__.py").unlink()
        _config(r, self.exclude, ("zz_space",))

    def config_gone(self, r: Path) -> None:
        _config(r, self.exclude)

    def symlinked_file(self, r: Path) -> None:
        (r / f"{self.pkg}/zz_link.py").symlink_to(r / f"{self.probe}.py")

    def nothing(self, r: Path) -> None:
        pass

    def restore(self, r: Path) -> None:
        _checkout("HEAD", self.exclude)(r)


SCRIPT = (
    "add_modules",
    "module_to_package",
    "package_to_module",
    "rename",
    "excluded_dirs",
    "excluded_becomes_package",
    "excluded_again",
    "same_size_restored_mtime",
    "stub_leaf",
    "unreadable",
    "readable",
    "delete_dir",
    "pyproject_script",
    "pyproject_broken",
    "pyproject_gone",
    "namespace_import",
    "namespace_closed",
    "config_exclude",
    "config_roots",
    "config_gone",
    "symlinked_file",
    "nothing",
    "restore",
)


def scripted_units(root: Path, exclude: tuple[str, ...] = ()) -> list[Unit]:
    script = _Script(pkg=_target_package(root), exclude=exclude)
    return [Unit(label=f"scripted:{step}", apply=getattr(script, step)) for step in SCRIPT]


# --- comparison ---------------------------------------------------------------


def _view(graph) -> dict:
    """Everything a consumer can read off a graph, iteration order included."""
    return {
        "dict": graph_to_dict(graph),
        "nodes": list(graph.nodes),
        "edges": list(graph.edges),
        "predecessors": {n: list(graph.pred[n]) for n in graph.nodes},
        "graph": dict(graph.graph),
    }


def _rows(view: dict, kind: str) -> dict:
    """The serialized nodes or edges of `view`, keyed so two builds line up."""
    return {(row.get("id", row.get("source")), row.get("target")): row for row in view[kind]}


def _first_row_difference(warm: dict, cold: dict) -> str:
    for kind in ("nodes", "edges"):
        ours, theirs = _rows(warm, kind), _rows(cold, kind)
        for name in sorted(set(ours) | set(theirs), key=str):
            if ours.get(name) != theirs.get(name):
                return f"{kind} {name[0]}: warm {ours.get(name)} cold {theirs.get(name)}"
    return "dict differs"


def _first_difference(warm: dict, cold: dict) -> str:
    key = next((k for k, value in cold.items() if warm[k] != value), None)
    if key is None:
        return ""
    return _first_row_difference(warm[key], cold[key]) if key == "dict" else f"{key} differs"


def _attempt(build: Callable[[], object]) -> tuple[object, str | None]:
    try:
        return build(), None
    except Exception as exc:  # the comparison is that both sides refuse alike
        return None, f"{type(exc).__name__}: {exc}"


def _cached_paths(root: Path) -> set[str]:
    conn = sqlite3.connect(root / ".archy" / "index.db")
    try:
        return {row[0] for row in conn.execute("SELECT path FROM files")}
    finally:
        conn.close()


def _warm_graph(root: Path):
    return mcp_runs_core._build_graph(
        root, max_modules=resolve_max_modules(root), **graph_kwargs(root)
    )


def _warm_score(root: Path, graph, *, internal_only: bool):
    """The score `archy_score` would answer: the memoized one where there is one."""
    scored = getattr(mcp_runs_core, "_load_scored", None)
    if scored is None:
        return compute_score(internal_subgraph(graph) if internal_only else graph)
    return scored(root, internal_only=internal_only)[1]


class _Assemblies:
    """Counts assemblies, so a run that never reused a graph cannot read as a pass."""

    def __init__(self) -> None:
        self.calls = 0
        self._real = watcher.assemble_from_inputs

    def __enter__(self) -> _Assemblies:
        def counting(*args, **kwargs):
            self.calls += 1
            return self._real(*args, **kwargs)

        watcher.assemble_from_inputs = counting
        return self

    def __exit__(self, *exc: object) -> None:
        watcher.assemble_from_inputs = self._real


@dataclass
class _Warm:
    """The two warm calls on one state, and whether the second assembled anything."""

    first: object
    second: object
    error: str | None
    reused: bool


def _warm_twice(root: Path) -> _Warm:
    with _Assemblies() as assemblies:
        first, first_error = _attempt(lambda: _warm_graph(root))
        after_first = assemblies.calls
        second, second_error = _attempt(lambda: _warm_graph(root))
        reused = second_error is None and assemblies.calls == after_first
    return _Warm(first, second, first_error or second_error, reused)


def _graph_mismatch(root: Path, warm: _Warm, cold, kwargs: dict) -> str:
    expected = _view(cold)
    for label, graph in (("first", warm.first), ("second", warm.second)):
        if difference := _first_difference(_view(graph), expected):
            return f"{label} warm call: {difference}"
    return ""


def _score_mismatch(root: Path, warm: _Warm, cold, kwargs: dict) -> str:
    """Both scopes `archy_score` offers, each asked for twice so one is a memo hit."""
    for internal_only in (True, False):
        score = compute_score(internal_subgraph(cold) if internal_only else cold)
        for label in ("first", "second"):
            ours = _warm_score(root, warm.first, internal_only=internal_only)
            if ours != score:
                scope = f"internal_only={internal_only}"
                return f"{label} score ({scope}): warm {ours.overall} cold {score.overall}"
    return ""


def _pair_score_mismatch(root: Path, warm: _Warm, cold, kwargs: dict) -> str:
    """The score `snapshot` and `diff` take from `_load_scored_pair`, asked for twice (#814)."""
    score = compute_score(internal_subgraph(cold))
    for label in ("first", "second"):
        ours = mcp_runs_core._load_scored_pair(root)[2]
        if ours != score:
            return f"{label} snapshot score: warm {ours.overall} cold {score.overall}"
    # `simulate` reads a score only if one is kept, and must then read the same one.
    known = mcp_runs_core._load_graph_pair_and_known_score(root)[2]
    if known is not None and known != score:
        return f"known score for simulate: warm {known.overall} cold {score.overall}"
    return ""


def _inventory_mismatch(root: Path, warm: _Warm, cold, kwargs: dict) -> str:
    inventory = {str(m.path) for m in discover_modules(root, **kwargs)}
    rows = _cached_paths(root)
    if rows == inventory:
        return ""
    return f"inventory: only cached {rows - inventory} only discovered {inventory - rows}"


def _failed(match: bool, detail: str, *, refused: bool) -> dict:
    return {"match": match, "refused": refused, "reused": False, "detail": detail}


def _first_mismatch(root: Path, warm: _Warm, cold, kwargs: dict) -> str:
    checks = (_graph_mismatch, _score_mismatch, _pair_score_mismatch, _inventory_mismatch)
    found = (check(root, warm, cold, kwargs) for check in checks)
    return next(filter(None, found), "")


def compare(root: Path) -> dict:
    """Warm (twice) against cold for the current state of `root`."""
    warm = _warm_twice(root)
    kwargs, config_error = _attempt(lambda: graph_kwargs(root))
    cold, cold_error = _attempt(lambda: build_graph(root, **(kwargs or {})))
    if refusal := config_error or cold_error:
        same = warm.error == refusal
        detail = "" if same else f"warm {warm.error!r} cold {refusal!r}"
        return _failed(same, detail, refused=True)
    if warm.error:
        return _failed(False, warm.error, refused=False)
    if mcp_runs_core._manager_for(root, **kwargs) is None:
        raise RuntimeError(f"{root} got no index manager, so this would compare cold with cold")
    detail = _first_mismatch(root, warm, cold, kwargs)
    return {
        "match": not detail,
        "refused": False,
        "reused": warm.reused,
        "detail": detail,
        "modules": len(discover_modules(root, **kwargs)),
    }


# --- driver -------------------------------------------------------------------


def _stop_managers() -> None:
    with mcp_runs_core._MANAGERS_LOCK:
        managers = list(mcp_runs_core._MANAGERS.values())
        mcp_runs_core._MANAGERS.clear()
    for manager in managers:
        manager.stop()


def plan_units(root: Path, tip: str, recent: int, exclude: tuple[str, ...] = ()) -> list[Unit]:
    history = history_units(root, tip, recent, exclude)
    _checkout(tip, exclude)(root)
    return [*history, *scripted_units(root, exclude)]


class Run(BaseModel):
    """Where finished transitions are recorded, for which code, and until when."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    ledger: Ledger
    code: str
    deadline: float = float("inf")


def _measure(name: str, root: Path, unit: Unit, position: str) -> dict:
    unit.apply(root)
    row = {"repo": name, "label": unit.label, **compare(root)}
    verdict = "match" if row["match"] else f"MISMATCH {row['detail']}"
    print(f"  {name} {position} {unit.label}: {verdict}", flush=True)
    return row


def replay(name: str, root: Path, units: list[Unit], run: Run) -> tuple[list[dict], bool]:
    """Run the units not yet recorded; return every unit's row and whether all ran.

    States are cumulative, so a resumed run re-applies the finished units without
    measuring them and warms the index at the last one before going on.
    """
    plan = hashlib.sha256("\n".join(u.label for u in units).encode()).hexdigest()[:8]
    rows: list[dict] = []
    cold_start = True
    try:
        for i, unit in enumerate(units):
            key = f"{name}:{run.code}:{plan}:{i:03d}"
            if done := run.ledger.get(key):
                unit.apply(root)
                rows.append(done)
                cold_start = True
                continue
            if time.monotonic() > run.deadline:
                return rows, False
            if cold_start and i:
                _attempt(lambda: _warm_graph(root))
            cold_start = False
            row = _measure(name, root, unit, f"{i + 1}/{len(units)}")
            run.ledger.record(key, row)
            rows.append(row)
        return rows, True
    finally:
        _stop_managers()
        _unlock(root)


def _code_fingerprint() -> str:
    """So a ledger written by other `src/archy` code does not count for this one."""
    digest = hashlib.sha256()
    for path in sorted((REPO_ROOT / "src" / "archy").rglob("*.py")):
        digest.update(path.read_bytes())
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()[:10]


def _unlock(root: Path) -> None:
    """Give back the permissions a scripted unit took, so git and rmtree can work."""
    for folder in root.rglob("zz_locked"):
        with suppress(OSError):
            folder.chmod(0o755)


def _clone(project: dict, cache: Path, exclude: tuple[str, ...], *, resume: bool) -> Path:
    target = cache / project["name"]
    if not (target / ".git").is_dir():
        shutil.rmtree(target, ignore_errors=True)
        cache.mkdir(parents=True, exist_ok=True)
        url = f"https://github.com/{project['repo']}.git"
        subprocess.run(["git", "clone", "--quiet", url, str(target)], check=True)
    _unlock(target)
    if not resume:
        shutil.rmtree(target / ".archy", ignore_errors=True)
    _checkout(project["sha"], exclude)(target)
    return target.resolve()


def summarise(rows: list[dict]) -> str:
    matched = sum(r["match"] for r in rows)
    reused = sum(r["reused"] for r in rows)
    refused = sum(r["refused"] for r in rows)
    modules = max((r.get("modules", 0) for r in rows), default=0)
    return (
        f"{matched} of {len(rows)} transitions match "
        f"({reused} second calls reused the graph, {refused} refused by both sides, "
        f"up to {modules} modules)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", action="append", help="name in bench/projects.yaml")
    parser.add_argument("--recent", type=int, default=8, help="most recent commits to replay")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE, help="clone directory")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    parser.add_argument("--max-seconds", type=float, default=float("inf"))
    args = parser.parse_args(argv)
    manifest = {p["name"]: p for p in load_manifest()}
    names = args.repo or ["flask", "httpx", "msgspec"]
    deadline = time.monotonic() + args.max_seconds
    ledger = Ledger(args.ledger)
    code = _code_fingerprint()
    ok = complete = True
    for name in names:
        resume = ledger.has_prefix(f"{name}:{code}:")
        exclude = BASE_EXCLUDE.get(name, ())
        root = _clone(manifest[name], args.cache.resolve(), exclude, resume=resume)
        units = plan_units(root, manifest[name]["sha"], args.recent, exclude)
        rows, finished = replay(name, root, units, Run(ledger=ledger, code=code, deadline=deadline))
        print(f"{name}: {summarise(rows)}; {len(units) - len(rows)} not yet run", flush=True)
        for row in rows:
            if not row["match"]:
                print(f"  first mismatch at {row['label']}: {row['detail']}")
                break
        ok &= all(r["match"] for r in rows)
        complete &= finished
    if not ok:
        return 1
    return 0 if complete else 3


if __name__ == "__main__":
    sys.exit(main())

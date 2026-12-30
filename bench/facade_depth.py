"""The study pre-registered in docs/research/FACADE_DEPTH_PREREG.md (#1164).

    uv run python bench/facade_depth.py validity   # replay archy's own four splits
    uv run python bench/facade_depth.py run        # every project, resuming the ledger
    uv run python bench/facade_depth.py report     # the ledger as JSON, with the verdict

State is in bench/cache/facade_depth/ (gitignored); delete it to start over. One
project is one unit, run in its own process group with a time limit. The ledger gets
one row per finished unit, written whole in a single append; only a row with status
"ok" counts as done, so an error or a stall is run again next time.

archy:owns        axes, both_arms, corpus, eligible, internal_graph, is_test_file,
                  label, main, measure, on_longest_path, replay, report, run, unit,
                  validity, verdict
archy:gates       exit 130 (hardcoded), non-zero exit (hardcoded)
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import statistics
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import networkx as nx  # type: ignore[import-untyped]
from _common import CloneFailure, checkout_pin, git_env, load_manifest, worktree_at
from _supervise import Ledger
from facade_split import Cut, SplitRefused, code_lines, definitions, halves, split_module

from archy.graph import build_graph
from archy.graph_models import DEFAULT_IGNORED_DIRS
from archy.score import compute_score

REPO_ROOT = Path(__file__).resolve().parent.parent
STATE = REPO_ROOT / "bench" / "cache" / "facade_depth"
LEDGER = STATE / "ledger.jsonl"
ARCHY_PIN = "1e40555b"

# Fixed by the pre-registration.
TOLERANCE = 0.02
MIN_DEFINITIONS = 8
MIN_CODE_LINES = 300
MIN_ELIGIBLE = 3
TRIPLE = 3  # how many splits the three-split reading applies in turn
MIN_PROJECTS = 20
VALIDITY_LIMIT = 0.005

# The harness's time limit for one project; not part of the pre-registration.
UNIT_SECONDS = 4 * 3600

# archy's own splits: (module, the commit that split it), per the pre-registration.
OWN_SPLITS = [
    ("archy.cli", "9abc0a8b"),
    ("archy.conventions", "c8ae7a50"),
    ("archy.cli_render", "b7887be6"),
    ("archy.layers", "64946cc0"),
]
AXES = ("depth", "modularity", "overall")
# The axes a verdict is read on, and the ones the validity check compares.
VERDICT_AXES = ("depth", "modularity")


# --- one graph ---------------------------------------------------------------


def internal_graph(root: Path, exclude: frozenset[str] = frozenset()) -> nx.DiGraph:
    graph = build_graph(root, ignored_dirs=DEFAULT_IGNORED_DIRS | exclude)
    graph.remove_nodes_from([n for n, d in graph.nodes(data=True) if d.get("external")])
    return graph


def axes(graph: nx.DiGraph) -> dict:
    score = compute_score(graph, call_weighted=False)
    return {
        "depth": score.depth,
        "modularity": score.modularity,
        "overall": score.overall,
        "max_depth": score.inputs.max_depth,
    }


def is_test_file(path: Path) -> bool:
    name = path.name
    in_test_dir = bool({"test", "tests", "testing"} & set(path.parts[:-1]))
    return in_test_dir or name.startswith("test_") or name in ("conftest.py",) or "_test." in name


def _source(data: dict) -> str | None:
    """The source of a module that may be split: one with a file that reads and
    parses, and that is neither a package `__init__` nor a test file."""
    path = data.get("path")
    if not path:
        return None
    if data.get("is_package") or is_test_file(Path(path)):
        return None
    try:
        source = Path(path).read_text(encoding="utf-8")
        definitions(source)
    except (OSError, UnicodeError, SyntaxError, ValueError):
        return None
    return source


def _large_enough(row: tuple[str, int, int]) -> bool:
    return row[1] >= MIN_CODE_LINES and row[2] >= MIN_DEFINITIONS


def eligible(graph: nx.DiGraph) -> list[tuple[str, int, int]]:
    """(module, code lines, definitions), largest first, ties by name.

    A module qualifies with 8 or more top-level definitions and 300 or more code
    lines, when it is not a package `__init__` and not a test file.
    """
    sources = {module: _source(data) for module, data in graph.nodes(data=True)}
    sized = [(m, code_lines(s), len(definitions(s))) for m, s in sources.items() if s is not None]
    return sorted(filter(_large_enough, sized), key=lambda row: (-row[1], row[0]))


def _links_above(dag: nx.DiGraph) -> dict[int, int]:
    """For each node, the links in the longest chain that ends at it."""
    run = dict.fromkeys(dag, 0)
    for node in nx.topological_sort(dag):
        for successor in dag.successors(node):
            run[successor] = max(run[successor], run[node] + 1)
    return run


def on_longest_path(graph: nx.DiGraph, module: str) -> bool:
    """Whether some longest chain of the condensation passes through `module`."""
    condensation = nx.condensation(graph)
    above = _links_above(condensation)
    below = _links_above(condensation.reverse())
    component = condensation.graph["mapping"][module]
    return above[component] + below[component] == max(above.values(), default=0)


def both_arms(graph: nx.DiGraph, module: str) -> tuple[nx.DiGraph, nx.DiGraph]:
    """(arm A, arm B) for the pre-registered cut of `module`. Raises SplitRefused."""
    source = Path(graph.nodes[module]["path"]).read_text(encoding="utf-8")
    cut = Cut(module=module, source=source, assignment=halves(definitions(source), module))
    return split_module(graph, cut, facade=True), split_module(graph, cut, facade=False)


def _change(base: dict, after: dict) -> dict:
    return {**{axis: after[axis] - base[axis] for axis in AXES}, "max_depth": after["max_depth"]}


def _splits(graph: nx.DiGraph, candidates: list[tuple[str, int, int]], base: dict) -> dict:
    """The first three candidates whose split is not refused, each measured alone,
    and the two graphs with all of them applied in turn."""
    splits, refused = [], []
    triple_a = triple_b = graph
    for module, lines, count in candidates:
        try:
            arm_a, arm_b = both_arms(graph, module)
            triple_a = both_arms(triple_a, module)[0]
            triple_b = both_arms(triple_b, module)[1]
        except SplitRefused as refusal:
            refused.append(str(refusal))
            continue
        splits.append(
            {
                "module": module,
                "code_lines": lines,
                "definitions": count,
                "on_longest_path": on_longest_path(graph, module),
                "A": _change(base, axes(arm_a)),
                "B": _change(base, axes(arm_b)),
            }
        )
        if len(splits) == TRIPLE:
            break
    return {"splits": splits, "refused": refused, "triple": (triple_a, triple_b)}


def _cells(found: dict, base: dict) -> dict:
    """The primary, second and three-split cells from what `_splits` found."""
    splits = found["splits"]
    padded = [*splits, None, None]
    triple = None
    if len(splits) == TRIPLE:
        triple = {
            "modules": [split["module"] for split in splits],
            "A": _change(base, axes(found["triple"][0])),
            "B": _change(base, axes(found["triple"][1])),
        }
    return {"primary": padded[0], "second": padded[1], "triple": triple}


def measure(graph: nx.DiGraph) -> dict:
    """Everything the study reports for one project's graph.

    The primary cell splits the largest eligible module the split is not refused
    for. `second` is the same for the next one. `triple` applies the first three in
    turn, each arm on the graph its previous split left.
    """
    candidates = eligible(graph)
    base = axes(graph)
    row: dict = {"modules": graph.number_of_nodes(), "eligible": len(candidates), "base": base}
    if len(candidates) < MIN_ELIGIBLE:
        return {**row, "dropped": f"{len(candidates)} eligible modules, fewer than {MIN_ELIGIBLE}"}
    found = _splits(graph, candidates, base)
    row["refused"] = found["refused"]
    if not found["splits"]:
        return {**row, "dropped": "every eligible module's split was refused"}
    return {**row, **_cells(found, base)}


# --- the verdict ---------------------------------------------------------------


def _reading(n: int, conditions: dict[str, bool], both_move: bool) -> str:
    if n < MIN_PROJECTS:
        return "inconclusive"
    if all(conditions.values()):
        return "metric defect"
    return "the split itself costs, not the facade" if both_move else "not a defect"


def verdict(cells: list[dict], axis: str) -> dict:
    """The fixed rule on one axis, over cells that each hold an "A" and a "B" change."""
    n = len(cells)
    a_down = sum(cell["A"][axis] < -TOLERANCE for cell in cells)
    b_still = sum(abs(cell["B"][axis]) <= TOLERANCE for cell in cells)
    gaps = [cell["A"][axis] - cell["B"][axis] for cell in cells]
    median_gap = statistics.median(gaps) if gaps else 0.0
    a_majority = a_down > n / 2
    conditions = {
        "A_moves_down_in_a_majority": a_majority,
        "B_does_not_move_in_a_majority": b_still > n / 2,
        "median_gap_below_minus_tolerance": median_gap < -TOLERANCE,
    }
    b_moves_in_a_majority = n - b_still > n / 2
    return {
        "n": n,
        "A_down": a_down,
        "B_still": b_still,
        "median_gap": median_gap,
        "conditions": conditions,
        "reading": _reading(n, conditions, a_majority and b_moves_in_a_majority),
    }


def _present(rows: list[dict], key: str) -> list[dict]:
    return [row[key] for row in rows if row.get(key)]


def report(rows: list[dict]) -> dict:
    primary = _present(rows, "primary")
    cells = {
        "primary": primary,
        "primary_on_longest_path": [cell for cell in primary if cell["on_longest_path"]],
        "second": _present(rows, "second"),
        "triple": _present(rows, "triple"),
    }
    return {
        "tolerance": TOLERANCE,
        "archy_pin": ARCHY_PIN,
        "projects": rows,
        "dropped": {row["name"]: row["dropped"] for row in rows if "dropped" in row},
        "verdicts": {
            name: {axis: verdict(group, axis) for axis in VERDICT_AXES}
            for name, group in cells.items()
        },
    }


# --- validity ------------------------------------------------------------------


def _git(*args: str) -> str:
    """git's answer about this repository. A failure raises, because an empty answer
    would read as "the commit changed nothing"; `GIT_*` is dropped, because an inherited
    `GIT_DIR` wins over `-C`."""
    command = ["git", "-C", str(REPO_ROOT), *args]
    done = subprocess.run(command, check=True, capture_output=True, text=True, env=git_env())
    return done.stdout


def _changed_modules(commit: str) -> dict[str, str]:
    """module name -> source at `commit`, for the `src/archy` Python files the commit
    added or modified."""
    status = _git("diff-tree", "--no-commit-id", "--name-status", "-r", f"{commit}^", commit)
    paths = [line.split("\t")[-1] for line in status.splitlines() if line[0] in "AM"]
    return {
        path.removeprefix("src/").removesuffix(".py").replace("/", "."): _git(
            "show", f"{commit}:{path}"
        )
        for path in paths
        if path.startswith("src/archy/") and path.endswith(".py")
    }


def _homes(commit: str) -> dict[str, str]:
    """Each top-level name defined in exactly one module the commit added or modified,
    mapped to that module."""
    homes: dict[str, list[str]] = {}
    for module, source in _changed_modules(commit).items():
        for definition in definitions(source):
            homes.setdefault(definition.name, []).append(module)
    return {name: where[0] for name, where in homes.items() if len(where) == 1}


def replay(module: str, commit: str) -> dict:
    """Edit the graph before one of archy's real splits the way the split went, and
    set it beside the real graph after."""
    with worktree_at(REPO_ROOT, f"{commit}^") as before, worktree_at(REPO_ROOT, commit) as after:
        graph = internal_graph(before / "src")
        real = axes(internal_graph(after / "src"))
        source = Path(graph.nodes[module]["path"]).read_text(encoding="utf-8")
    cut = Cut(module=module, source=source, assignment=_homes(commit))
    edited = axes(split_module(graph, cut, facade=True))
    gaps = {axis: edited[axis] - real[axis] for axis in VERDICT_AXES}
    return {
        "module": module,
        "commit": commit,
        "edited": edited,
        "real": real,
        "gap": gaps,
        "passed": all(abs(gap) <= VALIDITY_LIMIT for gap in gaps.values()),
    }


def validity() -> list[dict]:
    return [replay(module, commit) for module, commit in OWN_SPLITS]


# --- the run -------------------------------------------------------------------


def corpus() -> list[dict]:
    """The manifest, with archy read at a fixed commit and not from the working tree."""
    return [
        {**p, "name": "archy-pinned", "sha": ARCHY_PIN} if p["name"] == "archy" else p
        for p in load_manifest()
    ]


def label(project: dict) -> str:
    return "archy" if project["name"] == "archy-pinned" else project["name"]


def unit(name: str) -> None:
    """Measure one project and leave its row beside the ledger for the parent."""
    project = next(p for p in corpus() if label(p) == name)
    checkout = checkout_pin(project)
    if isinstance(checkout, CloneFailure):
        raise SystemExit(f"{name}: {checkout.reason}")
    graph = internal_graph(checkout / project["src_dir"], frozenset(project.get("exclude", ())))
    row = {"name": name, "sha": project["sha"], **measure(graph)}
    partial = STATE / f"{name}.partial"
    partial.write_text(json.dumps(row, sort_keys=True))
    partial.replace(STATE / f"{name}.json")


def _kill(group: int) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signal.SIGKILL)


class _InFlight:
    """The process groups of the units now running. Each is in its own session and
    never sees the terminal's Ctrl-C, so an interrupt has to end them itself."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._groups: set[int] = set()
        self.stopped = False

    def add(self, group: int) -> None:
        """A unit that starts after the stop is ended at once."""
        with self._lock:
            self._groups.add(group)
            if self.stopped:
                _kill(group)

    def discard(self, group: int) -> None:
        with self._lock:
            self._groups.discard(group)

    def stop(self) -> None:
        with self._lock:
            self.stopped = True
            for group in self._groups:
                _kill(group)


def _run_unit(name: str, flight: _InFlight) -> dict:
    """Run `unit` in its own process group; the ledger row for what happened."""
    command = [sys.executable, str(Path(__file__).resolve()), "unit", name]
    result = STATE / f"{name}.json"
    result.unlink(missing_ok=True)
    with subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONHASHSEED": "0"},
        start_new_session=True,
    ) as process:
        flight.add(process.pid)
        try:
            _, error = process.communicate(timeout=UNIT_SECONDS)
        except BaseException as stopped:
            _kill(process.pid)
            if not isinstance(stopped, subprocess.TimeoutExpired):
                raise
            return {"name": name, "status": "stalled", "error": f"no result in {UNIT_SECONDS}s"}
        finally:
            flight.discard(process.pid)
    if process.returncode == 0 and result.exists():
        return {"status": "ok", **json.loads(result.read_text())}
    last = error.strip().splitlines()[-1] if error.strip() else "failed"
    return {"name": name, "status": "error", "error": last}


def run(workers: int) -> None:
    """Measure every project the ledger does not already hold an "ok" row for. An
    interrupt ends the units in flight without recording them, so they run again."""
    STATE.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(LEDGER)
    todo = [label(p) for p in corpus() if not ledger.is_done(label(p))]
    lock = threading.Lock()
    flight = _InFlight()

    def one(name: str) -> None:
        if flight.stopped:
            return
        try:
            row = _run_unit(name, flight)
        except Exception as crash:  # one bad unit must not end the batch
            row = {"name": name, "status": "error", "error": repr(crash)}
        with lock:
            if flight.stopped:  # ended by the interrupt: not a result
                return
            ledger.record(name, row, status=row["status"])
        print(f"{row['status']} {name} {row.get('error', '')}".rstrip(), flush=True)

    pool = ThreadPoolExecutor(workers)
    try:
        list(pool.map(one, todo))
    except KeyboardInterrupt:
        flight.stop()
        pool.shutdown(cancel_futures=True)
        print("interrupted; run the same command again to resume", file=sys.stderr)
        raise SystemExit(130) from None
    pool.shutdown()


def _validity_stage() -> None:
    rows = validity()
    print(json.dumps(rows, indent=2))
    raise SystemExit(0 if all(row["passed"] for row in rows) else 1)


def _report_stage() -> None:
    ledger = Ledger(LEDGER)
    rows = [row for p in corpus() if (row := ledger.get(label(p)))]
    print(json.dumps(report(rows), indent=2, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["validity", "run", "unit", "report"])
    parser.add_argument("args", nargs="*")
    parser.add_argument("--workers", type=int, default=3)
    given = parser.parse_args()
    stages = {
        "validity": _validity_stage,
        "report": _report_stage,
        "run": lambda: run(given.workers),
        "unit": lambda: unit(*given.args),
    }
    stages[given.stage]()


if __name__ == "__main__":
    main()

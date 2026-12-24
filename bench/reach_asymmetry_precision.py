"""Precision pilot for #387 item 4: does "some siblings reach it, some do not" name real gaps?

Pre-registration, written and committed before this file existed:
[`docs/research/REACH_ASYMMETRY_PRECISION.md`](../docs/research/REACH_ASYMMETRY_PRECISION.md).
The sensor ships only if precision >= 0.40, lift over the below-band control
>= 2.0, and there are >= 30 scorable firings from >= 5 projects.

Static and git-only, so it spends no agent time. Each project is extracted at
two snapshots (`T0`, a year before the pinned SHA, and `T1`, the pinned SHA)
with `git archive`, so the cached clones under `bench/repo_cache/` are read
and never checked out or modified.

    uv run --with pyyaml python bench/reach_asymmetry_precision.py --canary
    uv run --with pyyaml python bench/reach_asymmetry_precision.py --count-only
    uv run --with pyyaml python bench/reach_asymmetry_precision.py

archy:owns        Firing, firings, main, run_project, score, summarize
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import random
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path

import networkx as nx
from _artifacts import refuse_artifacts
from _common import REPO_ROOT, load_manifest
from pydantic import BaseModel, ConfigDict

from archy.graph import build_graph
from archy.path_kinds import is_test_path
from archy.reach import with_package_init_edges

CACHE = REPO_ROOT / "bench" / "repo_cache"
LEDGER = REPO_ROOT / "bench" / "reach_asymmetry_precision.jsonl"

# Every value below is fixed by the pre-registration. Changing one after the
# run is a different hypothesis, not a tuning step.
MIN_SIBLINGS = 6
BAND = (0.2, 0.8)
MIN_SIDE = 2
WINDOW_DAYS = 365
GATE_PRECISION = 0.40
GATE_LIFT = 2.0
GATE_FIRINGS = 30
GATE_PROJECTS = 5


class Firing(BaseModel):
    """One reach-set class inside one package: the unit a reader would see."""

    model_config = ConfigDict(frozen=True)

    package: str
    siblings: frozenset[str]
    reaching: frozenset[str]
    targets: frozenset[str]

    @property
    def missing(self) -> frozenset[str]:
        return self.siblings - self.reaching


def _internal(graph: nx.DiGraph, src_root: Path) -> set[str]:
    """Internal non-test modules. Test status is judged on the path RELATIVE to
    the snapshot root, because the absolute path runs through a temp directory
    whose own components could otherwise match a test-directory name."""
    keep = set()
    base = src_root.resolve()  # macOS temp dirs sit behind a /private symlink
    for node, data in graph.nodes(data=True):
        if data.get("external"):
            continue
        path = data.get("path")
        rel = Path(path).resolve().relative_to(base) if path else Path(node.replace(".", "/"))
        if not is_test_path(str(rel)):
            keep.add(node)
    return keep


def _parent(module: str) -> str | None:
    return module.rsplit(".", 1)[0] if "." in module else None


def _ancestors(module: str) -> set[str]:
    parts = module.split(".")
    return {".".join(parts[:i]) for i in range(1, len(parts))}


def _children(internal: set[str]) -> dict[str, set[str]]:
    """Package -> its internal direct submodules."""
    children: dict[str, set[str]] = defaultdict(set)
    for module in internal:
        parent = _parent(module)
        if parent is not None and parent in internal:
            children[parent].add(module)
    return children


def _reach_classes(
    reach_graph: nx.DiGraph, package: str, siblings: set[str], internal: set[str]
) -> dict[frozenset[str], set[str]]:
    """Targets outside the package's own family, grouped by which siblings reach them."""
    excluded = siblings | {package} | _ancestors(package)
    reached_by: dict[str, set[str]] = defaultdict(set)
    for sibling in siblings:
        for target in nx.descendants(reach_graph, sibling) & internal:
            if target not in excluded:
                reached_by[target].add(sibling)
    classes: dict[frozenset[str], set[str]] = defaultdict(set)
    for target, reaching in reached_by.items():
        classes[frozenset(reaching)].add(target)
    return classes


def _package_firings(
    package: str, siblings: set[str], classes: dict[frozenset[str], set[str]]
) -> tuple[list[Firing], list[Firing]]:
    """Split one package's reach classes into in-band firings and control classes."""
    n = len(siblings)
    fired: list[Firing] = []
    control: list[Firing] = []
    # Sorted so the ledger order does not depend on the per-process hash seed
    # of the frozenset keys; a seeded sample of the ledger is then reproducible.
    for reaching, targets in sorted(classes.items(), key=lambda kv: sorted(kv[0])):
        k = len(reaching)
        item = Firing(
            package=package,
            siblings=frozenset(siblings),
            reaching=reaching,
            targets=frozenset(targets),
        )
        if BAND[0] <= k / n <= BAND[1] and min(k, n - k) >= MIN_SIDE:
            fired.append(item)
        elif k / n < BAND[0]:
            control.append(item)
    return fired, control


def firings(graph: nx.DiGraph, src_root: Path) -> tuple[list[Firing], list[Firing]]:
    """(in-band firings, below-band control classes) for one snapshot."""
    reach_graph = with_package_init_edges(graph)
    internal = _internal(graph, src_root)

    fired: list[Firing] = []
    control: list[Firing] = []
    for package, siblings in sorted(_children(internal).items()):
        if len(siblings) < MIN_SIBLINGS:
            continue
        classes = _reach_classes(reach_graph, package, siblings, internal)
        in_band, below = _package_firings(package, siblings, classes)
        fired += in_band
        control += below
    return fired, control


def score(item: Firing, reach_graph: nx.DiGraph, later_internal: set[str]) -> str:
    """'tp' / 'fp' / 'unscorable' under the propagation oracle, plus whether the
    split was retracted instead (reported, never gating). `reach_graph` is the
    LATER snapshot already widened by `with_package_init_edges`; it is built once
    per project, not per firing, because the copy dominates on large graphs."""
    missing = item.missing & later_internal
    targets = item.targets & later_internal
    if not missing or not targets:
        return "unscorable"
    for module in sorted(missing):
        if nx.descendants(reach_graph, module) & targets:
            return "tp"
    reaching = item.reaching & later_internal
    if reaching and not any(nx.descendants(reach_graph, m) & targets for m in reaching):
        return "fp_retracted"
    return "fp"


def _git(clone: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(clone), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _extract(clone: Path, sha: str, src_dir: str, into: Path) -> Path | None:
    """`src_dir` at `sha` under `into`, or None when it did not exist then."""
    res = subprocess.run(
        ["git", "-C", str(clone), "archive", sha, "--", src_dir], capture_output=True
    )
    if res.returncode != 0 or not res.stdout:
        return None
    with tarfile.open(fileobj=io.BytesIO(res.stdout)) as tar:
        tar.extractall(into, filter="data")
    root = into / src_dir
    return root if root.is_dir() else None


def _snapshot(clone: Path, sha: str, src_dir: str, workdir: Path):
    root = _extract(clone, sha, src_dir, workdir)
    if root is None:
        return None
    graph = build_graph(root, max_modules=0)
    return graph, root


def run_project(proj: dict, count_only: bool) -> dict:
    name, src_dir = proj["name"], proj["src_dir"]
    clone = CACHE / name
    if not clone.is_dir():
        return {"project": name, "status": "skipped", "reason": "no cached clone"}
    t1 = _git(clone, "rev-parse", f"{proj['sha']}^{{commit}}")
    t1_date = dt.datetime.fromisoformat(_git(clone, "log", "-1", "--format=%cI", t1))
    cutoff = (t1_date - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    t0 = _git(clone, "rev-list", "--first-parent", "-1", f"--before={cutoff}", t1)
    if not t0:
        return {"project": name, "status": "skipped", "reason": "no commit a year before T1"}
    with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
        before = _snapshot(clone, t0, src_dir, Path(a))
        if before is None:
            return {"project": name, "status": "skipped", "reason": f"{src_dir} absent at T0"}
        fired, control = firings(*before)
        row: dict = {
            "project": name,
            "status": "ok",
            "t0": t0[:12],
            "t1": t1[:12],
            "firings": len(fired),
            "control": len(control),
        }
        if count_only:
            return row
        after = _snapshot(clone, t1, src_dir, Path(b))
        if after is None:
            return {**row, "status": "skipped", "reason": f"{src_dir} absent at T1"}
        later, later_root = after
        later_internal = _internal(later, later_root)
        later_reach = with_package_init_edges(later)
        row["fired"] = [_record(f, score(f, later_reach, later_internal)) for f in fired]
        row["control_scores"] = [score(c, later_reach, later_internal) for c in control]
    return row


def _record(item: Firing, verdict: str) -> dict:
    return {
        "package": item.package,
        "n": len(item.siblings),
        "k": len(item.reaching),
        "targets": sorted(item.targets)[:5],
        "target_count": len(item.targets),
        "missing": sorted(item.missing)[:5],
        "verdict": verdict,
    }


def _command_body(i: int) -> str:
    """The imports of `cmd{i}` in the incident fixture."""
    body = ""
    if i < 11:
        body = "from app.core import registry\n"
    elif i == 11:
        body = "from app.core import billing\n"
    elif i == 12:
        body = "from app.core.models import user\n"
    # 8 of 34 share a sibling helper, in band, so the canary goes red
    # if siblings stop being excluded as targets.
    if i < 8:
        body += "from app.commands import cmd33\n"
    # 30 of 34 use a logger: above the band, so neither a firing nor a
    # control, and the canary goes red if the control takes every class.
    if i < 30:
        body += "from app.core import log\n"
    # Straddling the lower band edge: 6 of 34 (0.18) is control, 7 of 34
    # (0.21) fires, so moving or dropping that edge goes red.
    if 13 <= i < 19:
        body += "from app.core import cache\n"
    if 19 <= i < 26:
        body += "from app.core import audit\n"
    return body


def _write_incident(root: Path) -> None:
    (root / "commands").mkdir(parents=True)
    (root / "core").mkdir()
    for path in ("__init__.py", "commands/__init__.py", "core/__init__.py"):
        (root / path).write_text("")
    (root / "core" / "registry.py").write_text("")
    (root / "core" / "log.py").write_text("")
    (root / "core" / "cache.py").write_text("")
    (root / "core" / "audit.py").write_text("")
    (root / "core" / "billing.py").write_text("from app.core import registry\n")
    # The second transitive reacher gets there only through a package
    # `__init__`, so the canary goes red if the init edges are dropped.
    (root / "core" / "models").mkdir()
    (root / "core" / "models" / "__init__.py").write_text("from app.core import registry\n")
    (root / "core" / "models" / "user.py").write_text("")
    for i in range(34):
        (root / "commands" / f"cmd{i:02}.py").write_text(_command_body(i))


def _bands_hold(fired: list[Firing], control: list[Firing], hit: list[Firing]) -> bool:
    transitive = {"app.commands.cmd11", "app.commands.cmd12"}
    ok = (
        len(hit) == 1
        and len(hit[0].missing) == 21
        and transitive <= hit[0].reaching
        and {f.targets for f in fired}
        == {frozenset({"app.core.registry"}), frozenset({"app.core.audit"})}
    )
    # The control is exactly the two single-reacher classes, and never the
    # in-band registry class.
    return ok and {c.targets for c in control} == {
        frozenset({"app.core.billing"}),
        frozenset({"app.core.models", "app.core.models.user"}),
        frozenset({"app.core.cache"}),
    }


def _later_verdict(root: Path, firing: Firing | None) -> str:
    """Score `firing` against the fixture as it is on disk now."""
    later = build_graph(root, max_modules=0)
    if firing is None:
        return "none"
    return score(firing, with_package_init_edges(later), _internal(later, root))


def _oracle_outcomes(root: Path, firing: Firing | None) -> tuple[str, ...]:
    """Edit the fixture into each future the oracle must tell apart, scoring each."""
    unchanged = _later_verdict(root, firing)
    # Propagates only through a package `__init__`, so the oracle is tested on
    # init-edge reach too, not just on a direct import.
    (root / "commands" / "cmd20.py").write_text("from app.core.models import user\n")
    propagated = _later_verdict(root, firing)
    (root / "commands" / "cmd20.py").write_text("")
    # Unscorable when every missing module is gone. (Deleting the registry
    # alone is not enough: `app.core` shares its reach class, via the init
    # edges, and survives as a target.)
    missing = (
        [root / "commands" / f"{m.rsplit('.', 1)[1]}.py" for m in firing.missing] if firing else []
    )
    for path in missing:
        path.unlink()
    gone = _later_verdict(root, firing)
    for path in missing:
        path.write_text("")
    # Unscorable when every target is gone, even with the missing side intact.
    (root / "core").rename(root.parent / "core_aside")
    no_targets = _later_verdict(root, firing)
    (root.parent / "core_aside").rename(root / "core")
    # Retracted when the reaching side stops reaching, rather than plain fp.
    reaching = sorted(root / "commands" / f"cmd{i:02}.py" for i in range(13))
    bodies = {path: path.read_text() for path in reaching}
    for path in reaching:
        path.write_text("")
    retracted = _later_verdict(root, firing)
    for path, body in bodies.items():
        path.write_text(body)
    return (unchanged, propagated, gone, no_targets, retracted)


def _registry_hits(fired: list[Firing]) -> list[Firing]:
    return [f for f in fired if "app.core.registry" in f.targets]


def _canary() -> bool:
    """The incident, rebuilt: 34 commands, 11 import the registry, 2 reach it via
    an unrelated module, 21 do not. Then score it against edited futures, and
    remove one reaching edge. Every branch below was checked by mutation."""
    with tempfile.TemporaryDirectory() as tmp:
        # Under a directory named `tests`, so test filtering on the absolute path
        # instead of the snapshot-relative one would drop every module.
        root = Path(tmp) / "tests" / "app"
        _write_incident(root)
        fired, control = firings(build_graph(root, max_modules=0), root)
        hit = _registry_hits(fired)
        ok = _bands_hold(fired, control, hit)
        outcomes = _oracle_outcomes(root, hit[0] if hit else None)
        ok = ok and outcomes == ("fp", "tp", "unscorable", "unscorable", "fp_retracted")

        (root / "commands" / "cmd00.py").write_text("")
        fired, _ = firings(build_graph(root, max_modules=0), root)
        hit2 = _registry_hits(fired)
        ok = ok and len(hit2) == 1 and len(hit2[0].missing) == 22
    print(f"canary: {'PASS' if ok else 'FAIL'}")
    return ok


def _done() -> dict[str, dict]:
    if not LEDGER.exists():
        return {}
    rows = [json.loads(line) for line in LEDGER.read_text().splitlines() if line.strip()]
    return {r["project"]: r for r in rows if r.get("status") in {"ok", "skipped"}}


def _print_samples(rows: list[dict]) -> None:
    misses = [(r["project"], f) for r in rows for f in r.get("fired", []) if f["verdict"] != "tp"]
    misses = [m for m in misses if m[1]["verdict"] != "unscorable"]
    hits = [(r["project"], f) for r in rows for f in r.get("fired", []) if f["verdict"] == "tp"]
    rng = random.Random(387)
    for label, pool, size in (("miss", misses, 12), ("tp", hits, 5)):
        for project, f in rng.sample(pool, min(size, len(pool))):
            extra = f" (+{f['target_count'] - 1})" if f["target_count"] > 1 else ""
            print(
                f"{label:4} {f['verdict']:12} {project:10} {f['package']:44} "
                f"{f['k']}/{f['n']:<3} {f['targets'][0]}{extra}"
            )


def _print_control_rates(rows: list[dict]) -> None:
    by_project = {}
    for r in rows:
        scores = [v for v in r.get("control_scores", []) if v != "unscorable"]
        if scores:
            by_project[r["project"]] = (sum(v == "tp" for v in scores), len(scores))
    for project, (tp, n) in sorted(by_project.items()):
        print(f"control {project:15} {tp:3}/{n:<4} {tp / n:.3f}")


def _examples() -> None:
    """The seeded sample quoted in the results doc: 12 non-true-positive firings
    and 5 true positives, drawn in ledger order with `random.seed(387)`."""
    rows = [r for r in _done().values() if r.get("status") == "ok"]
    _print_samples(rows)
    _print_control_rates(rows)


def _control_counts(rows: list[dict]) -> tuple[int, int]:
    """(scorable control classes, how many of those were true positives)."""
    control = _ok_values(rows, "control_scores")
    control_scorable = [v for v in control if v != "unscorable"]
    return len(control_scorable), sum(v == "tp" for v in control_scorable)


def _lift(precision: float, base: float) -> float:
    if base:
        return precision / base
    return float("inf") if precision else 0.0


def _reported_lift(lift: float) -> float | str:
    """Infinity is not JSON, so it is reported as a string."""
    return round(lift, 2) if lift != float("inf") else "inf"


def _gate_verdict(powered: bool, passed: bool) -> str:
    if passed:
        return "PASS"
    return "FAIL" if powered else "UNDERPOWERED (no verdict)"


def _ok_values(rows: list[dict], key: str) -> list:
    """The entries under `key` across every row that ran to completion."""
    return [value for r in rows if r.get("status") == "ok" for value in r.get(key, [])]


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _scored_projects(rows: list[dict]) -> set[str]:
    """Projects with at least one firing the oracle could score."""
    return {
        r["project"] for r in rows if any(f["verdict"] != "unscorable" for f in r.get("fired", []))
    }


def summarize(rows: list[dict]) -> dict:
    fired = _ok_values(rows, "fired")
    scorable = [f for f in fired if f["verdict"] != "unscorable"]
    tp = sum(f["verdict"] == "tp" for f in scorable)
    control_scorable, control_tp = _control_counts(rows)
    precision = _ratio(tp, len(scorable))
    base = _ratio(control_tp, control_scorable)
    lift = _lift(precision, base)
    projects = _scored_projects(rows)
    powered = len(scorable) >= GATE_FIRINGS and len(projects) >= GATE_PROJECTS
    passed = powered and precision >= GATE_PRECISION and lift >= GATE_LIFT
    return {
        "firings": len(fired),
        "scorable": len(scorable),
        "unscorable": len(fired) - len(scorable),
        "tp": tp,
        "retracted": sum(f["verdict"] == "fp_retracted" for f in scorable),
        "precision": round(precision, 3),
        "control_scorable": control_scorable,
        "control_tp": control_tp,
        "control_rate": round(base, 3),
        "lift": _reported_lift(lift),
        "projects_scored": len(projects),
        "verdict": _gate_verdict(powered, passed),
    }


def _sweep(projects: list[dict]) -> None:
    """Run every project the ledger does not already hold, appending as it goes."""
    done = _done()
    for proj in projects:
        if proj["name"] in done:
            continue
        try:
            row = run_project(proj, count_only=False)
        except Exception as exc:  # one bad project must not end the sweep
            row = {
                "project": proj["name"],
                "status": "error",
                "reason": f"{type(exc).__name__}: {exc}"[:200],
            }
        with LEDGER.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(f"{row['project']}: {row['status']} {row.get('reason', '')}", flush=True)


def _refuse_artifacts(rows: list[dict]) -> None:
    refuse_artifacts(
        # All firings, so a run with only unscorable ones still reports why.
        units=sum(len(r.get("fired", [])) for r in rows),
        canary_fired=None,  # `main` already stops when `_canary` fails
        # Not per-project precision: a few firings can rightly give 0 or 1 in several.
        per_project={"firings": [len(r["fired"]) for r in rows if r.get("status") == "ok"]},
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--canary", action="store_true", help="Run only the incident canary.")
    parser.add_argument("--count-only", action="store_true", help="T0 population sizes, no oracle.")
    parser.add_argument("--only", nargs="*", help="Restrict to these project names.")
    parser.add_argument(
        "--examples", action="store_true", help="Print the seeded FP/TP sample from the ledger."
    )
    args = parser.parse_args()

    if args.examples:
        _examples()
        return 0

    if not _canary():
        return 1
    if args.canary:
        return 0
    projects = [p for p in load_manifest() if not args.only or p["name"] in args.only]
    if args.count_only:
        for proj in projects:
            print(json.dumps(run_project(proj, count_only=True)), flush=True)
        return 0

    _sweep(projects)
    rows = list(_done().values())
    summary = summarize(rows)
    _refuse_artifacts(rows)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""The `--move` half of `bench/simulate_oracle.py` (#1550).

Performs each sampled move for real on a copy of a project (`simulate_mover`, and
`split_module` for the `split` kind), rescans, and compares the real diff with
what `simulate --move` predicted. Samples, what counts as clean, and the bars are
pre-registered in `docs/research/SIMULATE_MOVE_PREREG.md`.

    uv run python bench/simulate_oracle.py --moves CORPUS_DIR

`CORPUS_DIR/<name>` is a checkout of that project at the `bench/projects.yaml` pin.

archy:owns        Outcome, Sample, run_moves
archy:mirrored-by Outcome also in bench.equivalence
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict
from simulate_match import matches_diff
from simulate_mover import Move, Tree, import_names, perform
from split_module import SplitError, _read_source, plan_split, write_plan

from archy.diff import compute_diff, take_snapshot
from archy.graph import build_graph, internal_subgraph
from archy.simulate import find_simulate_with_moves
from archy.simulate_move import MoveRefused, move_graph

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = [
    "starlette",
    "httpx",
    "click",
    "rich",
    "flask",
    "requests",
    "pytest",
    "pydantic",
    "aiohttp",
    "anyio",
    "datasette",
    "mkdocs",
    "scrapy",
]


class Sample(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: str
    moves: tuple[Move, ...]


class Outcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    project: str
    sample: Sample
    dirty: frozenset[str]
    match: bool
    coverage: str
    named: int
    importers: int
    mismatched: tuple[str, ...]
    reasons: tuple[str, ...]


def _scan(root: Path):
    return internal_subgraph(build_graph(root))


def _tree(root: Path) -> Tree:
    g = _scan(root)
    return Tree(
        root=root,
        files={n: Path(d["path"]) for n, d in g.nodes(data=True)},
        packages=frozenset(n for n, d in g.nodes(data=True) if d["is_package"]),
    )


def _stride(seq: list, n: int) -> list:
    if len(seq) <= n:
        return seq
    step = len(seq) / n
    return [seq[int(i * step)] for i in range(n)]


def _identifier(name: str) -> bool:
    return all(part.isidentifier() for part in name.split("."))


def _open_to(q: str, module: str, g) -> bool:
    """Whether `module` could move into package `q`: another one, not inside it, leaf free."""
    parent, _, leaf = module.rpartition(".")
    inside = q == module or q.startswith(f"{module}.")
    return not any((q == parent, inside, f"{q}.{leaf}" in g))


def _other_package(packages: list[str], g, module: str) -> str | None:
    """The next package in name order that `module` could move into."""
    parent = module.rpartition(".")[0]
    start = packages.index(parent) if parent in packages else 0
    after = packages[start + 1 :] + packages[: start + 1]
    return next((q for q in after if _open_to(q, module, g)), None)


def _one(kind: str, old: str, new: str) -> Sample:
    return Sample(kind=kind, moves=(Move(old=old, new=new),))


def _into(kind: str, packages: list[str], g, name: str) -> list[Sample]:
    """The move of `name` into the next package open to it, if there is one."""
    q = _other_package(packages, g, name)
    return [] if q is None else [_one(kind, name, f"{q}.{name.rpartition('.')[2]}")]


def _candidates(g) -> list[str]:
    return sorted(
        n
        for n, d in g.nodes(data=True)
        if not d["is_package"] and g.degree(n) and _identifier(n) and "." in n
    )


def _module_samples(packages: list[str], g) -> tuple[list[Sample], Counter]:
    chosen = _stride(_candidates(g), 8)
    renames = [_one("rename", m, f"{m}_moved") for m in chosen]
    fresh = [_one("newpkg", m, ".moved_pkg.".join(m.rsplit(".", 1))) for m in chosen]
    cross = [s for m in chosen for s in _into("cross", packages, g, m)]
    chains = [
        Sample(kind="chain", moves=a.moves + b.moves)
        for a, b in zip(cross[0::2], cross[1::2], strict=False)
    ][:3]
    splits = [Sample(kind="split", moves=s.moves) for s in renames]
    missing = Counter({"cross": len(chosen) - len(cross)})
    return renames + fresh + cross + chains + splits, missing


def _package_samples(packages: list[str], g) -> tuple[list[Sample], Counter]:
    chosen = _stride([p for p in packages if "." in p and _identifier(p)], 4)
    renames = [_one("package", p, f"{p}_moved") for p in chosen]
    into = [s for p in chosen for s in _into("package", packages, g, p)]
    missing = Counter({"package": int(not chosen), "package_into": len(chosen) - len(into)})
    return renames + into, missing


def _samples(g) -> tuple[list[Sample], Counter]:
    packages = sorted(n for n, d in g.nodes(data=True) if d["is_package"])
    modules, no_module = _module_samples(packages, g)
    subpackages, no_package = _package_samples(packages, g)
    return modules + subpackages, +(no_module + no_package)


def _config(root: Path, g, sample: Sample) -> Path:
    """One layer per package (its direct children), every ordered pair forbidden."""
    packages = {n for n, d in g.nodes(data=True) if d["is_package"]}
    for move in sample.moves:
        packages |= {move.apply(p) for p in packages}
        packages.add(move.new.rpartition(".")[0])
    names = sorted(p for p in packages if p)
    layers = {p.replace(".", "_"): {"modules": [f"{p}.*"]} for p in names}
    forbid = [{"from": a, "to": b} for a in layers for b in layers if a != b]
    path = root / "archy.yaml"
    path.write_text(yaml.safe_dump({"layers": layers, "forbid": forbid}))
    return path


def _perform_split(tree: Tree, move: Move) -> set[str]:
    """Move by `split_module`, one new module taking every definition; raises SplitError."""
    source = tree.files[move.old]
    before = source.read_text(encoding="utf-8")
    names = [n for seg in _read_source(source).segments for n in seg.names]
    leaf = move.new.rpartition(".")[2]
    spec = {"source": source.name, "modules": {leaf: {"docstring": "Moved.", "names": names}}}
    plan = plan_split(spec, source.parent)
    dirty = perform(tree, move, skip=frozenset({move.old}))
    write_plan(plan)
    after = next(iter(plan.files.values()))
    return dirty | ({"split"} if import_names(before) != import_names(after) else set())


def _perform(root: Path, sample: Sample) -> set[str]:
    dirty: set[str] = set()
    for move in sample.moves:
        tree = _tree(root)
        if sample.kind == "split":
            dirty |= _perform_split(tree, move)
        else:
            dirty |= perform(tree, move)
    return dirty


def _report_matches(sim, g0, g1, cfg: Path) -> bool:
    real = compute_diff(take_snapshot(g0, config_path=cfg), take_snapshot(g1, config_path=cfg))
    return matches_diff(sim, real, g0, g1)


def _mismatches(checks: dict[str, bool], predicted, real) -> tuple[str, ...]:
    """The failed checks, then a few edges only one side has."""
    extra = sorted(set(predicted.edges()) - set(real.edges()))[:3]
    absent = sorted(set(real.edges()) - set(predicted.edges()))[:3]
    wrong = [k for k, ok in checks.items() if not ok]
    return (*wrong, *(f"extra {e}" for e in extra), *(f"missing {e}" for e in absent))


def _compare(project: str, work: Path, sample: Sample) -> Outcome:
    g0 = _scan(work)
    cfg = _config(work, g0, sample)
    pairs = [(m.old, m.new) for m in sample.moves]
    sim = find_simulate_with_moves(g0, pairs, project_root=work, config_path=cfg)
    predicted = internal_subgraph(move_graph(g0, pairs, work)[0])
    importers = sum(g0.in_degree(m.old) for m in sample.moves)
    dirty = _perform(work, sample)
    g1 = _scan(work)
    checks = {
        "nodes": set(predicted) == set(g1),
        "edges": set(predicted.edges()) == set(g1.edges()),
        "report": _report_matches(sim, g0, g1, cfg),
    }
    sites = [s for m in sim.applied.moves for s in m.unresolved]
    return Outcome(
        project=project,
        sample=sample,
        dirty=frozenset(dirty),
        match=all(checks.values()),
        coverage=sim.applied.coverage,
        named=len(sites),
        importers=importers,
        mismatched=_mismatches(checks, predicted, g1),
        reasons=tuple(sorted({s.reason for s in sites})),
    )


def _run_project(name: str, source: Path) -> tuple[list[Outcome], Counter, list[str]]:
    with tempfile.TemporaryDirectory() as tmp:
        pristine = Path(tmp) / "pristine" / source.name
        shutil.copytree(source, pristine, ignore=shutil.ignore_patterns("__pycache__"))
        samples, missing = _samples(_scan(pristine))
        outcomes: list[Outcome] = []
        errors: list[str] = []
        for i, sample in enumerate(samples):
            work = Path(tmp) / str(i) / source.name
            shutil.copytree(pristine, work)
            label = f"{name} {sample.kind} {[(m.old, m.new) for m in sample.moves]}"
            try:
                outcomes.append(_compare(name, work, sample))
            except SplitError as exc:
                missing[f"split refused: {str(exc)[:40]}"] += 1
            except (MoveRefused, SyntaxError, OSError, ValueError) as exc:
                errors.append(f"{label}: {type(exc).__name__}: {exc}")
            shutil.rmtree(work.parent)
    return outcomes, missing, errors


def _score(outcomes: list[Outcome]) -> str:
    return f"{sum(o.match for o in outcomes)}/{len(outcomes)}"


def _bar_lines(outcomes: list[Outcome], silent: list[Outcome]) -> list[str]:
    clean = [o for o in outcomes if not o.dirty]
    unclean = [o for o in outcomes if o.dirty]
    share = 100 * len(unclean) / max(len(outcomes), 1)
    with_importer = sum(o.importers > 0 for o in clean)
    return [
        "# simulate --move oracle",
        "",
        f"Samples: {len(outcomes)} ({len(clean)} clean, {len(unclean)} unclean, "
        f"{share:.0f}% unclean).",
        f"Bar 1, clean samples matched: {_score(clean)}.",
        f"Bar 2, silent misses: {len(silent)}.",
        f"Bar 3: {len(clean)} clean from {len({o.project for o in clean})} projects, "
        f"{with_importer} with an importer.",
        f"Unclean samples that match anyway: {_score(unclean)}.",
        f"False alarms (clean but partial): {sum(o.coverage != 'complete' for o in clean)}.",
    ]


def _kind_lines(outcomes: list[Outcome]) -> list[str]:
    lines = ["", "| kind | clean matched | unclean matched |", "|---|--:|--:|"]
    for kind in sorted({o.sample.kind for o in outcomes}):
        of_kind = [o for o in outcomes if o.sample.kind == kind]
        clean = _score([o for o in of_kind if not o.dirty])
        lines.append(f"| {kind} | {clean} | {_score([o for o in of_kind if o.dirty])} |")
    return lines


def _miss_lines(title: str, misses: list[Outcome]) -> list[str]:
    lines = ["", f"## {title}: {len(misses)}"]
    return lines + [
        f"- {o.project} {o.sample.kind} {[(m.old, m.new) for m in o.sample.moves]} "
        f"dirty={sorted(o.dirty)} {o.mismatched}"
        for o in misses[:30]
    ]


def _report(outcomes: list[Outcome], missing: Counter, errors: list[str]) -> str:
    silent = [o for o in outcomes if o.dirty and not (o.named and o.coverage != "complete")]
    lines = _bar_lines(outcomes, silent) + _kind_lines(outcomes)
    lines += _cause_lines(outcomes, missing, errors)
    lines += _miss_lines("Clean misses", [o for o in outcomes if not o.dirty and not o.match])
    lines += _miss_lines("Silent misses", silent)
    return "\n".join(lines) + "\n"


def _cause_lines(outcomes: list[Outcome], missing: Counter, errors: list[str]) -> list[str]:
    dirty = Counter(r for o in outcomes for r in o.dirty)
    named = Counter(r for o in outcomes for r in o.reasons)
    lines = ["", f"Unclean by reason: {dict(dirty)}", f"Named by simulate: {dict(named)}"]
    lines += [f"Not sampled: {dict(missing)}", f"Harness errors: {len(errors)}"]
    return lines + [f"- {e}" for e in errors[:20]]


def run_moves(corpus: Path, only: list[str] | None = None) -> str:
    manifest = yaml.safe_load((ROOT / "bench" / "projects.yaml").read_text())
    src_dirs = {p["name"]: p["src_dir"] for p in manifest["projects"]}
    outcomes: list[Outcome] = []
    missing: Counter = Counter()
    errors: list[str] = []
    for name in only or PROJECTS:
        source = corpus / name / src_dirs[name]
        if not source.is_dir():
            errors.append(f"{name}: not checked out")
            continue
        print(f"moving in {name} ...", file=sys.stderr, flush=True)
        done, absent, failed = _run_project(name, source)
        outcomes += done
        missing += absent
        errors += failed
    return _report(outcomes, missing, errors)

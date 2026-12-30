"""Does a reference-graph split of a module's definitions predict a human split? (#923)

The study is pre-registered in docs/research/LOW_COHESION_PREREG.md. This file computes
the measurement: the candidate detector, the ground truth read from git history, the
baseline, and the numbers the two bars are read against. It does not decide pass or
fail: the bars are in the pre-registration, and CodeScene's verdicts are in
low_cohesion_labels.json. It needs `git`, and nothing outside the standard library
but pydantic.

    uv run python bench/low_cohesion.py truth   # ground truth and baseline, no detector
    uv run python bench/low_cohesion.py dev     # the detector on the development sample
    uv run python bench/low_cohesion.py run     # everything, as JSON on stdout

`truth` and `dev` exist so the control arm could be piloted before the bars were fixed
without looking at the detector's answer on the test sample.

archy:owns        Definition, adjusted_rand, definitions, flag_report, flagged, main,
                  pair_precision_recall, partition, predicted_labels,
                  source_order_baseline, split_report, truth
archy:mirrored-by Definition also in bench.facade_split
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from collections import Counter
from math import comb
from pathlib import Path

from pydantic import BaseModel, ConfigDict

REPO = Path(__file__).resolve().parent.parent
LABELS = Path(__file__).resolve().parent / "low_cohesion_labels.json"

# Fixed by the pre-registration. Changing either after the run voids it.
HUB_K = 3  # a definition named by this many others is shared, and is set aside
SIZE_FLOOR = 4  # a component counts as a responsibility at this many definitions

# (name, pre-split file, the commit that split it, role)
SPLITS = [
    ("layers", "src/archy/layers.py", "64946cc0", "dev"),
    ("cli", "src/archy/cli.py", "9abc0a8b", "test"),
    ("conventions", "src/archy/conventions.py", "c8ae7a50", "test"),
    ("cli_render", "src/archy/cli_render.py", "b7887be6", "test"),
    ("mcp_runs", "src/archy/mcp_runs.py", "68e9e434", "test"),
    ("mcp_runs_check", "src/archy/mcp_runs_check.py", "4fd8b95e", "test"),
]


class Definition(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    refs: frozenset[str]


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout


def _show(commit: str, path: str) -> str:
    return _git("show", f"{commit}:{path}")


def _bound_names(node: ast.stmt) -> list[str]:
    """The module-level names one top-level statement defines."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    else:
        return []
    names = [t.id for t in targets if isinstance(t, ast.Name)]
    return [n for n in names if not (n.startswith("__") and n.endswith("__"))]


def definitions(source: str) -> list[Definition]:
    """Top-level functions, classes and simple assignments, in source order.

    An assignment to a dunder name such as `__all__` is skipped. A definition's refs are
    every `ast.Name` id inside its statement except its own name, decorators and
    annotations included.
    A name bound twice keeps its first position and the union of the refs.
    """
    refs: dict[str, set[str]] = {}  # insertion order is source order
    for node in ast.parse(source).body:
        used = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
        for name in _bound_names(node):
            refs.setdefault(name, set()).update(used)
    return [Definition(name=n, refs=frozenset(used - {n})) for n, used in refs.items()]


def _hubs(defs: list[Definition], hub_k: int) -> list[str]:
    """The definitions named by `hub_k` or more others, in source order."""
    known = {d.name for d in defs}
    named_by = Counter(ref for d in defs for ref in d.refs & known)
    return [d.name for d in defs if named_by[d.name] >= hub_k]


def _find(parent: dict[str, str], name: str) -> str:
    """The root of `name`'s set, halving the path on the way up."""
    while parent[name] != name:
        parent[name] = parent[parent[name]]
        name = parent[name]
    return name


def partition(defs: list[Definition], hub_k: int = HUB_K) -> tuple[list[list[str]], list[str]]:
    """The detector: (components, hubs).

    An edge joins two definitions when one names the other. A definition named by
    `hub_k` or more others is a hub and is set aside. Components are the connected
    components of what is left, largest first, members in source order.
    """
    hubs = _hubs(defs, hub_k)
    kept = [d for d in defs if d.name not in hubs]
    position = {d.name: i for i, d in enumerate(kept)}
    parent = {d.name: d.name for d in kept}
    for d in kept:
        for ref in d.refs & position.keys():
            parent[_find(parent, d.name)] = _find(parent, ref)
    groups: dict[str, list[str]] = {}
    for d in kept:
        groups.setdefault(_find(parent, d.name), []).append(d.name)
    components = sorted(groups.values(), key=lambda g: (-len(g), position[g[0]]))
    return components, hubs


def flagged(components: list[list[str]], size_floor: int = SIZE_FLOOR) -> bool:
    """Two or more components at or above the size floor."""
    return sum(len(c) >= size_floor for c in components) >= 2


def predicted_labels(defs: list[Definition], hub_k: int = HUB_K) -> dict[str, str]:
    """One cluster id per definition: its component, or itself when it is a hub."""
    components, hubs = partition(defs, hub_k)
    labels = {h: f"hub:{h}" for h in hubs}
    for i, comp in enumerate(components):
        labels.update(dict.fromkeys(comp, f"c{i}"))
    return labels


def _homes(commit: str) -> dict[str, list[str]]:
    """For each top-level name, the `src/archy` files the commit added or modified
    that define it at that commit."""
    status = _git("diff-tree", "--no-commit-id", "--name-status", "-r", f"{commit}^", commit)
    changed = [line.split("\t")[-1] for line in status.splitlines() if line[0] in "AM"]
    homes: dict[str, list[str]] = {}
    for path in changed:
        if path.startswith("src/archy/") and path.endswith(".py"):
            for d in definitions(_show(commit, path)):
                homes.setdefault(d.name, []).append(path)
    return homes


def truth(pre_path: str, commit: str) -> tuple[dict[str, str], dict[str, int]]:
    """Where each pre-split definition lives after the split commit.

    Candidate destinations are the `src/archy` Python files the commit added or
    modified. A name found in exactly one of them is mapped; a name found in none
    (renamed or deleted) or in several is dropped and counted.
    """
    homes = _homes(commit)
    names = [d.name for d in definitions(_show(f"{commit}^", pre_path))]
    mapped = {n: homes[n][0] for n in names if len(homes.get(n, [])) == 1}
    dropped = {
        "gone": sum(n not in homes for n in names),
        "ambiguous": sum(len(homes.get(n, [])) > 1 for n in names),
    }
    return mapped, dropped


def _pairs_within(groups: Counter) -> int:
    """How many pairs fall inside one group, given the group sizes."""
    return sum(comb(n, 2) for n in groups.values())


def adjusted_rand(a: dict[str, str], b: dict[str, str]) -> float:
    """Adjusted Rand index of two labelings over the keys of `a`.

    Hand check: a = {w:1, x:1, y:2, z:2}, b = {w:1, x:1, y:1, z:2}. Pairs together in
    both: (w,x) = 1. Row sums C(2,2)+C(2,2) = 2, column sums C(3,2)+C(1,2) = 3, all
    pairs C(4,2) = 6. Expected = 2*3/6 = 1, max = (2+3)/2 = 2.5, so
    ARI = (1 - 1) / (2.5 - 1) = 0.0.
    """
    index = _pairs_within(Counter((a[k], b[k]) for k in a))
    rows = _pairs_within(Counter(a.values()))
    cols = _pairs_within(Counter(b[k] for k in a))
    total = comb(len(a), 2)
    expected = rows * cols / total if total else 0.0
    maximum = (rows + cols) / 2
    # 0/0: both labelings are all singletons, or both one group, or there are under two
    # keys. Scored 0.0, not the 1.0 some libraries give, so that a grouping which says
    # nothing earns nothing.
    if maximum == expected:
        return 0.0
    return (index - expected) / (maximum - expected)


def pair_precision_recall(pred: dict[str, str], true: dict[str, str]) -> tuple[float, float]:
    """Of the pairs the prediction puts together, the share the split kept together;
    and of the pairs the split kept together, the share the prediction found."""
    keys = list(true)
    both = pred_pairs = true_pairs = 0
    for i, x in enumerate(keys):
        for y in keys[i + 1 :]:
            p = pred[x] == pred[y]
            t = true[x] == true[y]
            pred_pairs += p
            true_pairs += t
            both += p and t
    return (
        both / pred_pairs if pred_pairs else 0.0,
        both / true_pairs if true_pairs else 0.0,
    )


def source_order_baseline(order: list[str], k: int) -> dict[str, str]:
    """Cut the definitions, in source order, into k runs of near-equal length.

    The baseline is told the true number of modules, which the detector is not.
    """
    n = len(order)
    return {name: f"run{i * k // n}" for i, name in enumerate(order)}


def split_report(name: str, pre_path: str, commit: str, *, detector: bool) -> dict:
    defs = definitions(_show(f"{commit}^", pre_path))
    mapped, dropped = truth(pre_path, commit)
    order = [d.name for d in defs if d.name in mapped]
    sizes = Counter(mapped.values())
    out: dict = {
        "module": name,
        "definitions": len(defs),
        "mapped": len(mapped),
        "dropped": dropped,
        "true_modules": dict(sorted(sizes.items(), key=lambda kv: -kv[1])),
        "baseline_ari": round(adjusted_rand(mapped, source_order_baseline(order, len(sizes))), 4),
    }
    if detector:
        for k in (2, 3, 4):
            labels = predicted_labels(defs, k)
            components, hubs = partition(defs, k)
            precision, recall = pair_precision_recall(labels, mapped)
            out[f"k{k}"] = {
                "ari": round(adjusted_rand(mapped, labels), 4),
                "pair_precision": round(precision, 4),
                "pair_recall": round(recall, 4),
                "hubs": len(hubs),
                "component_sizes": [len(c) for c in components if len(c) > 1],
                "singletons": sum(len(c) == 1 for c in components),
                "flagged": flagged(components),
            }
        out["components"] = _named_components(defs, mapped)
    return out


def _named_components(defs: list[Definition], mapped: dict[str, str]) -> list[dict]:
    """Each pre-registered-K component at the size floor, with where its members went."""
    components, _ = partition(defs)
    return [
        {
            "size": len(c),
            "went_to": dict(Counter(Path(mapped[n]).stem for n in c if n in mapped)),
        }
        for c in components
        if len(c) >= SIZE_FLOOR
    ]


def _side(role: str, low_cohesion: bool, eligible: bool) -> str:
    """Which side of Bar 2 a labelled file is on, if either."""
    if role == "test":
        return "positive" if low_cohesion else "unused"
    if role == "head":
        return "negative" if eligible else "unused"
    return "reported"


def _flag_row(entry: dict) -> dict:
    """One labelled file: CodeScene's verdict beside the detector's."""
    defs = definitions(_show(entry["commit"], entry["path"]))
    components, _ = partition(defs)
    eligible = len(defs) >= 2 * SIZE_FLOOR
    return {
        "file": f"{entry['commit']}:{entry['path']}",
        "side": _side(entry["role"], entry["low_cohesion"], eligible),
        "codescene_low_cohesion": entry["low_cohesion"],
        "definitions": len(defs),
        "flagged": flagged(components),
        "component_sizes": [len(c) for c in components if len(c) >= SIZE_FLOOR],
    }


def flag_report() -> dict:
    """Bar 2: does the flag agree with the recorded CodeScene labels?"""
    sides: dict[str, list[dict]] = {"positive": [], "negative": [], "reported": [], "unused": []}
    for entry in json.loads(LABELS.read_text())["files"]:
        row = _flag_row(entry)
        sides[row["side"]].append(row)
    negatives = sides["negative"]
    false_alarms = list(filter(lambda r: r["flagged"], negatives))
    return {
        "positives": sides["positive"],
        "positives_flagged": sum(r["flagged"] for r in sides["positive"]),
        "negatives_eligible": len(negatives),
        "negatives_flagged": len(false_alarms),
        "false_alarm_rate": round(len(false_alarms) / max(len(negatives), 1), 4),
        "false_alarms": false_alarms,
        "reported_only": sides["reported"],
    }


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    if mode not in ("truth", "dev", "run"):
        print(__doc__, file=sys.stderr)
        return 2
    reports = []
    for name, pre_path, commit, role in SPLITS:
        detector = mode == "run" or (mode == "dev" and role == "dev")
        reports.append({"role": role, **split_report(name, pre_path, commit, detector=detector)})
    out: dict = {"hub_k": HUB_K, "size_floor": SIZE_FLOOR, "splits": reports}
    if mode == "run":
        out["flag"] = flag_report()
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

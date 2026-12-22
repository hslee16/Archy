"""Measure what `names` costs the MCP graph tool (#1720).

Bar 2 of docs/research/EDGE_NAMES_PREREG.md. Run once per source tree, over the
same project trees, then compare:

    PYTHONPATH=MAIN/src uv run python bench/edge_names_budget.py sizes --repos DIR --out a.json
    uv run python bench/edge_names_budget.py sizes --repos DIR --out b.json
    uv run python bench/edge_names_budget.py compare a.json b.json

`--repos` is what bench/edge_names_oracle.py filled.

archy:owns        compare, main, sizes
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from _common import load_manifest

from archy.graph_models import QualnameCollisionError
from archy.mcp_runs_graph import run_graph

_FOCUSED_MODULES = 5
_BUDGET = {"summary": 0.0, "full": 0.15, "full_external": 0.15, "focused": 0.15}


def _size(root: Path, response_format: str, **options) -> int:
    arguments = {"focus": None, "depth": 2, "direction": "both", "internal_only": True} | options
    payload = run_graph(
        root, response_format=response_format, max_nodes=10**9, top_n=20, **arguments
    )
    return len(payload.model_dump_json().encode())


def _busiest(root: Path) -> list[str]:
    """The internal modules with the highest fan-in, ties broken by name."""
    payload = run_graph(
        root,
        response_format="full",
        focus=None,
        depth=2,
        direction="both",
        internal_only=True,
        max_nodes=10**9,
        top_n=20,
    ).model_dump()
    fan_in = dict.fromkeys((n["id"] for n in payload["nodes"]), 0)
    for edge in payload["edges"]:
        fan_in[edge["target"]] += 1
    return sorted(fan_in, key=lambda m: (-fan_in[m], m))[:_FOCUSED_MODULES]


def sizes(root: Path) -> dict[str, int]:
    return {
        "summary": _size(root, "summary"),
        "full": _size(root, "full"),
        "full_external": _size(root, "full", internal_only=False),
        "focused": sum(_size(root, "summary", focus=[m]) for m in _busiest(root)),
    }


def compare(before: dict, after: dict) -> int:
    over = 0
    worst = dict.fromkeys(_BUDGET, 0.0)
    for name, row in before.items():
        cells = []
        for view, limit in _BUDGET.items():
            growth = after[name][view] / row[view] - 1
            worst[view] = max(worst[view], growth)
            over += growth > limit
            cells.append(f"{view} {row[view]} -> {after[name][view]} ({growth:+.1%})")
        print(f"{name}: " + ", ".join(cells))
    totals = {v: sum(r[v] for r in after.values()) / sum(r[v] for r in before.values()) - 1
              for v in _BUDGET}  # fmt: skip
    print("worst: " + ", ".join(f"{v} {g:+.1%}" for v, g in worst.items()))
    print("all projects: " + ", ".join(f"{v} {g:+.1%}" for v, g in totals.items()))
    print(f"cells over budget: {over}")
    return 1 if over else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measure = commands.add_parser("sizes")
    measure.add_argument("--repos", type=Path, required=True)
    measure.add_argument("--out", type=Path, required=True)
    both = commands.add_parser("compare")
    both.add_argument("before", type=Path)
    both.add_argument("after", type=Path)
    args = parser.parse_args(argv)
    if args.command == "compare":
        return compare(json.loads(args.before.read_text()), json.loads(args.after.read_text()))
    out = {}
    for proj in load_manifest():
        root = args.repos.resolve() / proj["name"] / proj["src_dir"]
        if not root.is_dir():
            print(f"{proj['name']}: not measured")
            continue
        try:
            out[proj["name"]] = sizes(root)
        except QualnameCollisionError as exc:
            print(f"{proj['name']}: not measured: {exc}", flush=True)
            continue
        print(f"{proj['name']}: {out[proj['name']]}", flush=True)
    args.out.write_text(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

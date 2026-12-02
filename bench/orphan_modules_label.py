#!/usr/bin/env python
"""Apply the #599 oracle procedure to the labelling sample and write the labels.

The procedure is the five routes in `docs/research/ORPHAN_MODULES_PRECISION.md`. A
module is `live` (the finding is a false positive) when any route holds, recording the
first one that does, and `dead` otherwise. Every row carries the evidence behind its
label so a reader can re-grade it, and ambiguous evidence scores as `live`.

    uv run python bench/orphan_modules_label.py

Reads `bench/orphan_modules_data/sample.json`, writes `labels.jsonl` beside it.

archy:owns        label_finding, main
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from _common import WORKDIR, load_manifest
from orphan_modules_precision import parent_dynamic

DATA = Path(__file__).resolve().parent / "orphan_modules_data"
TEXT_SUFFIXES = {".md", ".rst", ".txt", ".toml", ".cfg", ".ini", ".yaml", ".yml", ".json"}


def _repo_files(repo: Path) -> dict[str, str]:
    from orphan_modules_precision import _tracked_text  # the scanner's own file reader

    return _tracked_text(repo)


def _script_mentions(files: dict[str, str], own: str, leaf: str) -> list[str]:
    """Route 4: non-Python files that name the file by its `leaf.py` spelling or backticks."""
    pattern = re.compile(rf"(?<![\w.]){re.escape(leaf)}\.py\b|`{re.escape(leaf)}`")
    return sorted(
        rel
        for rel, text in files.items()
        if rel != own and Path(rel).suffix in TEXT_SUFFIXES and pattern.search(text)
    )[:5]


def _outside_imports(files: dict[str, str], own: str, leaf: str) -> list[str]:
    """Route 5: Python files anywhere in the repo whose import line names the leaf."""
    pattern = re.compile(
        rf"^\s*(?:from\s+\S*\b{re.escape(leaf)}\b|import\s+\S*\b{re.escape(leaf)}\b)", re.M
    )
    return sorted(
        rel
        for rel, text in files.items()
        if rel != own and rel.endswith(".py") and pattern.search(text)
    )[:5]


def label_finding(row: dict, files: dict[str, str]) -> dict:
    leaf = row["module"].split(".")[-1]
    evidence: dict[str, list[str] | bool] = {
        "1": row["last_segment_strings"],
        "2": list(parent_dynamic(files, row["path"])[:5]),
        "3": row["conventional"],
        "4": _script_mentions(files, row["path"], leaf),
        "5": _outside_imports(files, row["path"], leaf),
    }
    rule = next((k for k, v in evidence.items() if v), None)
    return {
        "project": row["project"],
        "module": row["module"],
        "label": "dead" if rule is None else "live",
        **({"oracle_rule": int(rule)} if rule else {}),
        "evidence": {k: v for k, v in evidence.items() if v},
    }


def main() -> int:
    sample = json.loads((DATA / "sample.json").read_text())
    repos = {p["name"]: WORKDIR / p["name"] for p in load_manifest()}
    cache: dict[str, dict[str, str]] = {}
    out = []
    for row in sample:
        name = row["project"]
        repo = repos[name] if name != "archy" else Path(__file__).resolve().parent.parent
        files = cache.setdefault(name, _repo_files(repo))
        out.append(label_finding(row, files))
    (DATA / "labels.jsonl").write_text("".join(json.dumps(r) + "\n" for r in out))
    dead = sum(r["label"] == "dead" for r in out)
    print(f"{len(out)} labelled, {dead} dead, {len(out) - dead} live")
    return 0


if __name__ == "__main__":
    sys.exit(main())

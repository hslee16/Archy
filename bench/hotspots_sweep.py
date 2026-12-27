"""Sweep `archy hotspots` across the 27 bench projects at multiple
`--since` windows and report top-K overlap.

There's no labelled ground truth on the bench (nobody has tagged
"these files should be hotspots"), so this script measures two
window-choice proxies:

* **Window stability** -- Jaccard of top-K hotspot module sets between
  full history, 12 months, and 6 months. If the window doesn't move
  the top-K set, the default doesn't matter much.

* **Recency contamination** -- fraction of full-history top-K modules
  whose 12-month churn is zero. A high fraction means full history is
  biased toward complex-but-dead files; a low fraction means full
  history is already fine.

Output: a markdown report at `bench/hotspots_results.md` with a
per-project table and aggregate medians.

Limitations (these bound what the numbers prove; issue #179):

* **Validates the window default, not hotspot correctness.** With no
  labelled ground truth, a stable top-K across windows shows the
  `--since` choice is low-stakes, not that the ranked files are the
  "right" hotspots. This is a window-robustness proxy, not an accuracy
  measure.
* **`TOP_K = 20` is a fixed, unswept cutoff.** The overlap numbers are
  reported at one K; they are not swept over K (e.g. 5/10/20/40), so the
  reader cannot see whether stability is a knee or an artifact of this
  particular K. A K-sensitivity sweep is unrun future work.
* **Single point in time, no temporal validation.** Each project is
  scored once at its pinned SHA across `--since` windows; the script does
  not check whether the hotspot set itself drifts as the repo evolves
  over calendar time. It measures window-choice stability, not hotspot
  persistence.
* **Low-activity projects inflate or zero the Jaccard.** A repo with few
  recently-churned files can post a degenerate overlap (all-or-nothing),
  so the aggregate medians mix high- and low-activity repos without
  stratifying by churn volume.

Usage:
    uv run --with pyyaml python bench/hotspots_sweep.py
    uv run --with pyyaml python bench/hotspots_sweep.py --stdout

archy:owns        jaccard, main, run_hotspots
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import subprocess
import sys
from pathlib import Path

from _artifacts import refuse_artifacts
from _common import REPO_ROOT, clone_or_update, load_manifest

RESULTS = REPO_ROOT / "bench" / "hotspots_results.md"

TOP_K = 20
WINDOWS: tuple[tuple[str, str | None], ...] = (
    ("full", None),
    ("12mo", "12.months"),
    ("6mo", "6.months"),
)


def run_hotspots(root: Path, *, since: str | None) -> list[dict]:
    """Invoke `archy hotspots <root> --top TOP_K --format json` and
    return the parsed `hotspots` list. Empty on any failure."""
    cmd = ["uv", "run", "archy", "hotspots", str(root), "--top", str(TOP_K), "--format", "json"]
    if since:
        cmd += ["--since", since]
    res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    if res.returncode != 0:
        return []
    try:
        return json.loads(res.stdout).get("hotspots", [])
    except json.JSONDecodeError:
        return []


def jaccard(a: set[str], b: set[str]) -> float:
    """Jaccard index, with the conventional `1.0` for two empty sets
    (no disagreement to measure) so a missing-window project doesn't
    poison the median."""
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="write the markdown report to stdout instead of bench/hotspots_results.md",
    )
    args = parser.parse_args()

    manifest = load_manifest()
    print(
        f"# hotspots sweep over {len(manifest)} projects, windows: "
        f"{', '.join(name for name, _ in WINDOWS)}",
        file=sys.stderr,
    )

    rows = [row for proj in manifest if (row := _sweep_project(proj)) is not None]
    refuse_artifacts(
        units=len(rows),
        canary_fired=None,  # this sweep has no canary
        # Not the `top_*` sizes: TOP_K caps them, so most projects rightly report 20.
        per_project={k: [r[k] for r in rows] for k in ("j_full_12mo", "j_full_6mo")},
    )
    report = _report(rows)
    if args.stdout:
        sys.stdout.write(report)
    else:
        RESULTS.write_text(report)
        print(f"# wrote {RESULTS.relative_to(REPO_ROOT)}", file=sys.stderr)
    return 0


def _sweep_project(proj: dict) -> dict | None:
    name = proj["name"]
    print(f"# {name:13s}", end="", file=sys.stderr, flush=True)
    root = clone_or_update(proj)
    if root is None:
        print("  SKIP (clone/checkout failed)", file=sys.stderr)
        return None
    try:
        results = {wname: run_hotspots(root, since=since) for wname, since in WINDOWS}
    except Exception as exc:
        print(f"  SKIP (sweep error: {exc})", file=sys.stderr)
        return None
    modules: dict[str, set[str]] = {
        wname: {h["module"] for h in results[wname]} for wname, _ in WINDOWS
    }
    row = _window_row(name, proj["sha"], modules)
    print(
        f"  full={len(modules['full'])} 12mo={len(modules['12mo'])} "
        f"j(full,12mo)={row['j_full_12mo']:.2f} "
        f"stale_frac={row['stale_full_frac']:.2f}",
        file=sys.stderr,
    )
    return row


def _window_row(name: str, sha: str, modules: dict[str, set[str]]) -> dict:
    full_mods = modules["full"]
    twelve = modules["12mo"]
    return {
        "name": name,
        "sha": sha,
        "top_full": len(full_mods),
        "top_12mo": len(twelve),
        "top_6mo": len(modules["6mo"]),
        "j_full_12mo": jaccard(full_mods, twelve),
        "j_full_6mo": jaccard(full_mods, modules["6mo"]),
        "j_12mo_6mo": jaccard(twelve, modules["6mo"]),
        "stale_full_count": len(full_mods - twelve),
        "stale_full_frac": (
            len(full_mods - twelve) / len(full_mods) if full_mods else float("nan")
        ),
    }


def _median(rows: list[dict], key: str) -> str:
    vals = [r[key] for r in rows if isinstance(r[key], float) and r[key] == r[key]]
    return f"{statistics.median(vals):.3f}" if vals else "n/a"


def _report(rows: list[dict]) -> str:
    out_lines: list[str] = []

    def emit(line: str = "") -> None:
        out_lines.append(line)

    today = dt.date.today().isoformat()
    emit("# Hotspots window sweep")
    emit()
    emit(f"Output of `uv run --with pyyaml python bench/hotspots_sweep.py`. Captured {today}.")
    emit()
    emit(f"Top-K = {TOP_K}. Windows: full history, 12 months, 6 months. ")
    emit("Jaccard = |A intersect B| / |A union B| on the per-window top-K module sets. ")
    emit(
        "`stale_full_frac` = fraction of full-history top-K modules that "
        "are NOT in the 12-month top-K (the recency-contamination proxy: "
        "high means full-history is dominated by complex-but-dead files)."
    )
    emit()
    emit("## Per-project results")
    emit()
    cols = [
        "project",
        "sha",
        "|full|",
        "|12mo|",
        "|6mo|",
        "J(full,12mo)",
        "J(full,6mo)",
        "J(12mo,6mo)",
        "stale_full_frac",
    ]
    emit("| " + " | ".join(cols) + " |")
    emit("| " + " | ".join("---" if c in ("project", "sha") else "---:" for c in cols) + " |")
    for r in rows:
        emit(_table_row(r))

    emit()
    emit("## Aggregate (median across projects)")
    emit()

    emit("| metric | median |")
    emit("| --- | ---: |")
    emit(f"| J(full, 12mo) | {_median(rows, 'j_full_12mo')} |")
    emit(f"| J(full, 6mo)  | {_median(rows, 'j_full_6mo')} |")
    emit(f"| J(12mo, 6mo)  | {_median(rows, 'j_12mo_6mo')} |")
    emit(f"| stale_full_frac | {_median(rows, 'stale_full_frac')} |")

    return "\n".join(out_lines) + "\n"


def _table_row(r: dict) -> str:
    stale = r["stale_full_frac"]
    # NaN is the only value unequal to itself.
    shown = f"{stale:.2f}" if stale == stale else "n/a"
    return (
        f"| {r['name']} | `{r['sha']}` | {r['top_full']} | {r['top_12mo']} | {r['top_6mo']} | "
        f"{r['j_full_12mo']:.2f} | {r['j_full_6mo']:.2f} | {r['j_12mo_6mo']:.2f} | {shown} |"
    )


if __name__ == "__main__":
    sys.exit(main())

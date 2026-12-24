"""Run the archy benchmark across the projects pinned in projects.yaml.

Writes a markdown table of per-project scores plus pairwise Pearson
correlations of the four sub-metrics to bench/results.md. Used to
refresh SCORING.md after formula changes; and `--vulture` to refresh
RESEARCH_METRICS.md §12.

Usage:
    uv run --with networkx --with pyyaml python bench/run.py
    uv run --with networkx --with pyyaml python bench/run.py --vulture
    uv run --with networkx --with pyyaml python bench/run.py --stdout

The report itself and the axis-independence gate live in `run_report.py`.

archy:owns        archy_score, clone_or_update, fetch_head_sha, load_manifest, loc,
                  main, update_shas, vulture_count
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from run_report import axis_correlations, moderate_pairs, pearson, redundant_pairs, render_report

__all__ = [
    "REPO_ROOT",
    "archy_score",
    "clone_or_update",
    "fetch_head_sha",
    "load_manifest",
    "loc",
    "main",
    "pearson",
    "update_shas",
    "vulture_count",
]

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "bench" / "projects.yaml"
RESULTS = REPO_ROOT / "bench" / "results.md"
# Clones are cached in-repo (gitignored) and reused across runs: a healthy
# checkout is just fetched + re-pinned, not re-cloned. Override with
# ARCHY_BENCH_CACHE for a throwaway location.
WORKDIR = Path(os.environ.get("ARCHY_BENCH_CACHE", REPO_ROOT / "bench" / "repo_cache"))


def load_manifest() -> list[dict]:
    return yaml.safe_load(MANIFEST.read_text())["projects"]


def _is_git_repo(path: Path) -> bool:
    """True only for a usable clone. An interrupted clone leaves a directory
    that exists but has no valid .git, which would fail every checkout; treat
    that as a cache miss so it gets wiped and re-cloned."""
    if not path.exists():
        return False
    return (
        subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--git-dir"],
            capture_output=True,
        ).returncode
        == 0
    )


def _clone(repo: str, target: Path) -> None:
    WORKDIR.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "clone", "--quiet", f"https://github.com/{repo}.git", str(target)],
        check=True,
    )


def _checkout_clean(target: Path, sha: str) -> None:
    # Ensure the pinned commit is present; GitHub rejects fetches of short
    # SHAs as a refspec, so fetch all refs and let checkout resolve it.
    present = subprocess.run(
        ["git", "-C", str(target), "cat-file", "-e", sha],
        capture_output=True,
    )
    if present.returncode != 0:
        subprocess.run(["git", "-C", str(target), "fetch", "--quiet", "origin"], check=False)
    subprocess.run(["git", "-C", str(target), "checkout", "--quiet", sha], check=True)
    # Force a clean tree at the pinned SHA. Untracked .py files left over
    # from a previous checkout at a different ref would otherwise be parsed
    # as phantom modules, inflating module and edge counts.
    subprocess.run(["git", "-C", str(target), "reset", "--hard", "--quiet", sha], check=True)
    subprocess.run(["git", "-C", str(target), "clean", "-fdx", "--quiet"], check=True)


def clone_or_update(proj: dict) -> Path:
    name = proj["name"]
    sha = proj["sha"]
    if name == "archy" and sha == "HEAD":
        # Dev convenience: when the manifest deliberately tracks HEAD, use
        # the working tree so iterating on archy itself doesn't require
        # repeated clones. Anything else (a tag or commit SHA) goes through
        # the normal clone+checkout path so the result is reproducible.
        return REPO_ROOT
    target = WORKDIR / name
    # Drop a corrupt/partial cache entry so it gets re-cloned instead of
    # failing checkout on every future run (the bug that motivated the move
    # off /tmp: an interrupted run left non-git dirs that poisoned the cache).
    if target.exists() and not _is_git_repo(target):
        shutil.rmtree(target, ignore_errors=True)
    if not target.exists():
        _clone(proj["repo"], target)
    try:
        _checkout_clean(target, sha)
    except subprocess.CalledProcessError:
        # Cached repo too damaged to check out (e.g. truncated packfile):
        # wipe and re-clone once, then retry.
        shutil.rmtree(target, ignore_errors=True)
        _clone(proj["repo"], target)
        _checkout_clean(target, sha)
    return target


def archy_score(src: Path) -> dict:
    out = subprocess.check_output(
        ["uv", "run", "archy", "score", "--format", "json", str(src)],
        cwd=REPO_ROOT,
    )
    return json.loads(out)


def vulture_count(src: Path, min_confidence: int = 60) -> int:
    if shutil.which("vulture") is None:
        return -1
    res = subprocess.run(
        ["vulture", "--min-confidence", str(min_confidence), str(src)],
        capture_output=True,
        text=True,
    )
    # vulture exit codes: 0=no findings, 1=findings, 2=usage error,
    # 3=syntax error in some target file. Code 3 still produces valid
    # output for the parseable files, so accept it.
    if res.returncode not in (0, 1, 3):
        return -1
    return len([line for line in res.stdout.splitlines() if line.strip()])


def loc(src: Path) -> int:
    if not src.exists():
        return 0
    total = 0
    for py in src.rglob("*.py"):
        # Skip vendored test directories that explode the count.
        parts = set(py.parts)
        if any(p in parts for p in ("tests", "test", "_test", ".venv")):
            continue
        try:
            total += sum(1 for _ in py.open(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
    return total


def fetch_head_sha(repo: str) -> str | None:
    """Return the short SHA of the remote HEAD, or None on failure.

    Uses git ls-remote so no clone is required.
    """
    res = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{repo}", "HEAD"],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return None
    line = res.stdout.strip().split("\n", 1)[0]
    if not line:
        return None
    return line.split()[0][:7]


def update_shas() -> int:
    """Refresh the `sha:` field of every non-tag-pinned project in the manifest.

    Tag-pinned entries (sha starts with "v") are deliberate and skipped so a
    refresh can't silently turn archy's self-pin into a moving HEAD again.
    """
    manifest = load_manifest()
    text = MANIFEST.read_text()
    updated = 0
    for proj in manifest:
        old_sha = proj["sha"]
        if old_sha.startswith("v"):
            print(f"# {proj['name']:13s}  skipped (tag-pinned: {old_sha})", file=sys.stderr)
            continue
        new_sha = fetch_head_sha(proj["repo"])
        if new_sha is None:
            print(f"# {proj['name']:13s}  FETCH FAILED", file=sys.stderr)
            continue
        if new_sha == old_sha:
            print(f"# {proj['name']:13s}  unchanged ({old_sha})", file=sys.stderr)
            continue
        text = text.replace(f'sha: "{old_sha}"', f'sha: "{new_sha}"', 1)
        updated += 1
        print(f"# {proj['name']:13s}  {old_sha} -> {new_sha}", file=sys.stderr)
    MANIFEST.write_text(text)
    print(f"# updated {updated} SHA(s)", file=sys.stderr)
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--vulture", action="store_true", help="also run vulture")
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="write the markdown report to stdout instead of bench/results.md",
    )
    parser.add_argument(
        "--update-shas",
        action="store_true",
        help="refresh non-tag-pinned project SHAs to remote HEAD and exit",
    )
    args = parser.parse_args()
    return args


def _neutralize_parent_config() -> None:
    # archy's OWN archy.yaml (repo root) excludes `repo_cache` (#213), so that a
    # self-score does not descend into the vendored clones. But `archy score`
    # discovers config by walking UP from the target, and the clones carry no
    # archy.yaml of their own, so scoring `repo_cache/<proj>/src/...` would climb
    # into archy's repo root, inherit that exclude, and score every corpus project
    # as 0 modules. Drop a neutral (empty-exclude) archy.yaml at the cache root so
    # discovery stops there. Skipped when the cache lives outside the repo
    # (ARCHY_BENCH_CACHE), where archy's config is never on the path anyway.
    if WORKDIR == REPO_ROOT / "bench" / "repo_cache":
        WORKDIR.mkdir(parents=True, exist_ok=True)
        (WORKDIR / "archy.yaml").write_text("exclude: []\n")


def _score_project(proj: dict) -> tuple[Path, dict] | None:
    """Clone, pin and score one project; None (after saying why) if any step fails."""
    try:
        root = clone_or_update(proj)
    except subprocess.CalledProcessError as exc:
        print(f"  CLONE/CHECKOUT FAILED: {exc}", file=sys.stderr)
        return None
    src = root / proj["src_dir"]
    if not src.exists():
        print(f"  SRC MISSING: {src}", file=sys.stderr)
        return None
    try:
        return src, archy_score(src)
    except subprocess.CalledProcessError as exc:
        print(f"  ARCHY FAILED: {exc}", file=sys.stderr)
        return None


def _score_row(proj: dict, src: Path, score: dict) -> dict:
    comp = score["components"]
    inputs = score["inputs"]
    row = {
        "name": proj["name"],
        "sha": proj["sha"],
        "loc": loc(src),
        "modules": inputs["module_count"],
        "edges": inputs["edge_count"],
        "overall": score["overall"],
        "modularity": comp["modularity"],
        "acyclicity": comp["acyclicity"],
        "depth": comp["depth"],
        "equality": comp["equality"],
        # complexity was promoted from diagnostic to score axis in v0.20.
        # Default to 1.0 (the vacuous case the axis uses) for older
        # archy that doesn't surface it; the bench should always run
        # against current archy so this is just defensive.
        "complexity": comp.get("complexity", 1.0),
        "cycle_count": inputs["cycle_count"],
        "tangle_ratio": inputs.get("tangle_ratio", 0.0),
        "propagation_cost": inputs.get("propagation_cost", 0.0),
        "call_edge_count": inputs.get("call_edge_count", 0),
        "total_calls": inputs.get("total_calls", 0),
        "calls_per_edge": inputs.get("calls_per_edge", 0.0),
        "function_count": inputs.get("function_count", 0),
        "cc_total": inputs.get("cc_total", 0),
        "cc_max": inputs.get("cc_max", 0),
        "cc_mean": inputs.get("cc_mean", 0.0),
        # Call-weighted Newman Q diagnostic shipped in v0.21. The gap
        # between unweighted and weighted raw Q is the load-bearing
        # signal; see docs/research/CALL_WEIGHTED_Q_EMPIRICS.md.
        "raw_modularity": inputs.get("raw_modularity", 0.0),
        "raw_modularity_weighted": inputs.get("raw_modularity_weighted", 0.0),
    }
    return row


def _collect_rows(vulture: bool) -> list[dict]:
    manifest = load_manifest()
    _neutralize_parent_config()
    rows: list[dict] = []
    print(f"# benchmark over {len(manifest)} projects", file=sys.stderr)
    for proj in manifest:
        print(f"# {proj['name']:13s} ", end="", file=sys.stderr, flush=True)
        scored = _score_project(proj)
        if scored is None:
            continue
        src, score = scored
        row = _score_row(proj, src, score)
        if vulture:
            row["vulture_60"] = vulture_count(src, 60)
            row["vulture_90"] = vulture_count(src, 90)
        rows.append(row)
        msg = f"  overall={score['overall']:.3f}  modules={row['modules']}"
        print(msg, file=sys.stderr)
    return rows


def _write_report(report: str, stdout: bool) -> None:
    if stdout:
        sys.stdout.write(report)
    else:
        RESULTS.write_text(report)
        print(f"# wrote {RESULTS.relative_to(REPO_ROOT)}", file=sys.stderr)


def _gate_exit_code(rows: list[dict]) -> int:
    """1 if a pair of axes is redundant (issue #177); warns on the moderate band."""
    corrs = axis_correlations(rows)
    redundant = redundant_pairs(corrs)
    moderate = moderate_pairs(corrs)
    if redundant:
        print(
            f"# AXIS-INDEPENDENCE GATE FAILED: {len(redundant)} pair(s) over |r|=0.7: "
            + ", ".join(f"{p} ({r:+.3f})" for p, r in redundant),
            file=sys.stderr,
        )
        return 1
    if moderate:
        print(
            f"# axis-independence gate passed; {len(moderate)} pair(s) in the moderate band "
            + ", ".join(f"{p} ({r:+.3f})" for p, r in moderate),
            file=sys.stderr,
        )
    return 0


def main() -> int:
    args = _parse_args()
    if args.update_shas:
        return update_shas()
    rows = _collect_rows(args.vulture)
    rows.sort(key=lambda r: -r["overall"])
    report = render_report(rows, today=dt.date.today().isoformat(), vulture=args.vulture)
    _write_report(report, args.stdout)
    return _gate_exit_code(rows)


if __name__ == "__main__":
    sys.exit(main())

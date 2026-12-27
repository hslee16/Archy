#!/usr/bin/env python
"""Precision of an "unimported module" finding, as pre-registered in #599.

The thresholds, definitions and labelling procedure are in
`docs/research/ORPHAN_MODULES_PRECISION.md`; this file only implements them.

Three stages, each resumable:

    uv run python bench/orphan_modules_precision.py scan      # findings with their evidence fields
    uv run python bench/orphan_modules_precision.py sample    # the labelling sheet
    uv run python bench/orphan_modules_precision.py report    # precision and verdict

`scan` writes one row per project to `bench/orphan_modules_data/projects.jsonl` as
it finishes (a crash loses only the project in flight; a project recorded as `ok` or
`skipped` is not scanned again, and a failed one is retried). `report` reads hand labels from
`bench/orphan_modules_data/labels.jsonl`, rows of `{"project", "module", "label"}`
where `label` is `dead` or `live` and `oracle_rule` (1 to 5) names the route that made
a live module live; `report` prints the count of false positives per rule.

archy:owns        OrphanFinding, OrphanVerdict, ProjectRow, cmd_report, cmd_sample,
                  cmd_scan, is_finding, main, parent_dynamic, sample_findings,
                  scan_project, text_references, verdict, wilson_lower
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import subprocess
import sys
from collections import Counter
from functools import partial
from pathlib import Path

import networkx as nx
from _artifacts import refuse_artifacts
from _common import REPO_ROOT, clone_or_update, load_manifest
from pydantic import BaseModel, ConfigDict

from archy.graph import build_graph
from archy.graph_models import ScanTooLargeError

DATA = REPO_ROOT / "bench" / "orphan_modules_data"
SAMPLE_PER_PROJECT = 15
SEED = 599
MAX_MODULES = 20_000
SKIP_REASON = "scan exceeded 60 minutes of CPU and was killed (amendment 2026-12-02)"
MAX_TEXT_BYTES = 2_000_000
TEST_SEGMENTS = {"test", "tests", "testing", "conftest"}
VENDORED_STUBS = "typeshed"  # amendment 2: a vendored stub tree is data, not modules to import
CONVENTIONAL = {
    "settings", "urls", "admin", "apps", "models", "wsgi", "asgi", "conftest", "setup", "noxfile",
}  # fmt: skip
CONVENTIONAL_PARENTS = {"commands", "migrations"}
DYNAMIC = re.compile(r"iter_modules|walk_packages|import_module|__import__|entry_points|listdir")
MIN_PROJECTS, MIN_PER_PROJECT, MIN_LABELLED = 10, 5, 100
PRECISION_BAR, WILSON_BAR, FIRING_CEILING = 0.80, 0.70, 0.25


class OrphanFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    project: str
    module: str
    path: str
    rule_r: bool  # passes every condition including "not named by a registry or config"
    named_in: tuple[str, ...]  # files that name the dotted name or path
    last_segment_strings: tuple[str, ...]  # files quoting the last segment (oracle rule 1)
    parent_dynamic: tuple[str, ...]  # parent-package files that import dynamically (rule 2)
    conventional: bool  # oracle rule 3 by name


class ProjectRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    project: str
    status: str  # "ok", "skipped", "clone_failed", "scan_refused", "error"
    detail: str = ""
    modules: int = 0
    findings: tuple[OrphanFinding, ...] = ()


class OrphanVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    outcome: str  # "ships", "closes", "underpowered", "artifact"
    reasons: tuple[str, ...]
    precision: float | None
    lower: float | None
    labelled: int
    projects_powered: int


def wilson_lower(successes: int, n: int, z: float = 1.96) -> float:
    """Lower bound of the Wilson score interval for a proportion."""
    if n == 0:
        return 0.0
    p = successes / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre - spread) / (1 + z * z / n)


def is_finding(graph: nx.DiGraph, module: str) -> bool:
    """Conditions 1 to 4 of rule R0 (and amendment 2): fan-in 0, and not a package init, main,
    entry point, test or vendored typeshed stub."""
    data = graph.nodes[module]
    segments = module.split(".")
    leaf = segments[-1]
    return (
        not data.get("external")
        and not data.get("is_package")
        and graph.in_degree(module) == 0
        and leaf not in {"__init__", "__main__"}
        and module not in graph.graph.get("entrypoints", {})
        and not (TEST_SEGMENTS & set(segments))
        and VENDORED_STUBS not in segments
        and not leaf.startswith("test_")
    )


def sample_findings(modules: list[str], k: int = SAMPLE_PER_PROJECT, seed: int = SEED) -> list[str]:
    """All of `modules` when there are at most `k`, else a seeded sample, sorted."""
    ordered = sorted(modules)
    if len(ordered) <= k:
        return ordered
    return sorted(random.Random(seed).sample(ordered, k))


def _tracked_text(repo: Path) -> dict[str, str]:
    listing = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=False
    ).stdout.decode("utf-8", "replace")
    files: dict[str, str] = {}
    for rel in filter(None, listing.split("\0")):
        path = repo / rel
        try:
            if path.is_file() and path.stat().st_size <= MAX_TEXT_BYTES:
                files[rel] = path.read_text(errors="ignore")
        except OSError:
            continue
    return files


def text_references(files: dict[str, str], needles: tuple[str, ...], own: str) -> tuple[str, ...]:
    """Tracked files other than `own` that contain any of `needles`."""
    return tuple(
        sorted(rel for rel, text in files.items() if rel != own and any(n in text for n in needles))
    )


def _quoted_last(files: dict[str, str], leaf: str, own: str) -> tuple[str, ...]:
    pattern = re.compile(rf"""["'](?:[\w.]*\.)?{re.escape(leaf)}["']""")
    return tuple(sorted(rel for rel, text in files.items() if rel != own and pattern.search(text)))


def parent_dynamic(files: dict[str, str], rel: str) -> tuple[str, ...]:
    """Python files in the same directory as `rel` that import modules dynamically (route 2).

    Compared by repo-relative path: the graph reports resolved absolute paths, which differ
    from the checkout path wherever a directory is a symlink (`/tmp` on macOS).
    """
    directory = str(Path(rel).parent)
    return tuple(
        sorted(
            other
            for other, text in files.items()
            if other.endswith(".py")
            and str(Path(other).parent) == directory
            and DYNAMIC.search(text)
        )
    )


def _findings_for(project: str, repo: Path, graph: nx.DiGraph) -> tuple[OrphanFinding, ...]:
    files = _tracked_text(repo)
    out: list[OrphanFinding] = []
    for module in sorted(n for n in graph.nodes if is_finding(graph, n)):
        path = Path(graph.nodes[module]["path"])
        rel = str(path.resolve().relative_to(repo.resolve()))
        segments = module.split(".")
        leaf = segments[-1]
        named = text_references(files, (module, rel), rel)
        out.append(
            OrphanFinding(
                project=project,
                module=module,
                path=rel,
                rule_r=not named,
                named_in=named[:5],
                last_segment_strings=_quoted_last(files, leaf, rel)[:5],
                parent_dynamic=parent_dynamic(files, rel)[:5],
                conventional=leaf in CONVENTIONAL
                or bool(CONVENTIONAL_PARENTS & set(segments[:-1])),
            )
        )
    return tuple(out)


def scan_project(proj: dict) -> ProjectRow:
    name = proj["name"]
    repo = clone_or_update(proj)
    if repo is None:
        return ProjectRow(project=name, status="clone_failed")
    root = repo / proj["src_dir"]
    try:
        graph = build_graph(root, max_modules=MAX_MODULES)
    except ScanTooLargeError as exc:
        return ProjectRow(project=name, status="scan_refused", detail=str(exc)[:200])
    except Exception as exc:  # one project's failure must not end the sweep
        return ProjectRow(project=name, status="error", detail=f"{type(exc).__name__}: {exc}"[:200])
    internal = [n for n, d in graph.nodes(data=True) if not d.get("external")]
    return ProjectRow(
        project=name,
        status="ok",
        modules=len(internal),
        findings=_findings_for(name, repo, graph),
    )


def _read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _projects() -> list[ProjectRow]:
    """The recorded rows, the latest one per project (a rescan appends, never rewrites)."""
    latest = {r["project"]: ProjectRow(**r) for r in _read_rows(DATA / "projects.jsonl")}
    return list(latest.values())


def _record(row: ProjectRow) -> None:
    """Append one row, with its newline, in a single write."""
    with (DATA / "projects.jsonl").open("a") as fh:
        fh.write(row.model_dump_json() + "\n")
    r_count = sum(f.rule_r for f in row.findings)
    print(f"{row.project}: {row.status} {row.modules} modules, R0={len(row.findings)} R={r_count}")


def _scan_or_skip(proj: dict, skip: tuple[str, ...]) -> ProjectRow:
    if proj["name"] in skip:
        return ProjectRow(project=proj["name"], status="skipped", detail=SKIP_REASON)
    return scan_project(proj)


def cmd_scan(skip: tuple[str, ...] = ()) -> int:
    """Scan every manifest project not yet recorded; `skip` names projects to record as
    `skipped` (a scan that exceeded the time budget and was killed), never as findings."""
    DATA.mkdir(exist_ok=True)
    done = {r.project for r in _projects() if r.status in {"ok", "skipped"}}
    for proj in (p for p in load_manifest() if p["name"] not in done):
        _record(_scan_or_skip(proj, skip))
    return 0


def cmd_sample() -> int:
    rows = []
    for row in _projects():
        if row.status != "ok":
            continue
        by_module = {f.module: f for f in row.findings if f.rule_r}
        for module in sample_findings(list(by_module)):
            rows.append(by_module[module].model_dump())
    # No canary; per-project metrics are checked by `report`.
    refuse_artifacts(units=len(rows), canary_fired=None, per_project={})
    (DATA / "sample.json").write_text(json.dumps(rows, indent=1))
    print(f"{len(rows)} findings to label in {DATA / 'sample.json'}")
    return 0


def _artifact_reasons(
    per_project: dict[str, tuple[int, int, int]], modules: dict[str, int]
) -> list[str]:
    """Artifacts: no module fires anywhere, or one project fires above the ceiling."""
    rates = [v[0] / modules[p] for p, v in per_project.items() if modules.get(p)]
    reasons = []
    if rates and all(r == 0 for r in rates):
        reasons.append("rule R fires on no module in any project (artifact until explained)")
    if any(r > FIRING_CEILING for r in rates):
        reasons.append(f"a project's firing rate exceeds {FIRING_CEILING:.0%} (audit the oracle)")
    return reasons


def _power_reason(powered: int, labelled: int) -> str | None:
    if powered >= MIN_PROJECTS and labelled >= MIN_LABELLED:
        return None
    return (
        f"underpowered: {powered} projects with >= {MIN_PER_PROJECT} findings "
        f"(need {MIN_PROJECTS}), {labelled} labelled (need {MIN_LABELLED}); no verdict"
    )


def _decide(precision: float, lower: float) -> tuple[str, str]:
    """The outcome and its reason once the run is powered and free of artifacts."""
    if precision < PRECISION_BAR:
        return "closes", f"precision {precision:.3f} < {PRECISION_BAR}"
    if lower < WILSON_BAR:
        return "closes", (
            f"precision {precision:.3f} clears {PRECISION_BAR} but "
            f"Wilson lower {lower:.3f} < {WILSON_BAR}"
        )
    return "ships", f"precision {precision:.3f}, Wilson lower {lower:.3f}"


def verdict(per_project: dict[str, tuple[int, int, int]], modules: dict[str, int]) -> OrphanVerdict:
    """The pre-registered decision. `per_project[p] = (r_findings, labelled, dead)`."""
    labelled = sum(v[1] for v in per_project.values())
    dead = sum(v[2] for v in per_project.values())
    powered = sum(1 for v in per_project.values() if v[0] >= MIN_PER_PROJECT)
    make = partial(OrphanVerdict, labelled=labelled, projects_powered=powered)
    artifact = _artifact_reasons(per_project, modules)
    if artifact:
        return make(outcome="artifact", reasons=tuple(artifact), precision=None, lower=None)
    weak = _power_reason(powered, labelled)
    if weak:
        return make(outcome="underpowered", reasons=(weak,), precision=None, lower=None)
    precision, lower = dead / labelled, wilson_lower(dead, labelled)
    outcome, reason = _decide(precision, lower)
    return make(outcome=outcome, reasons=(reason,), precision=precision, lower=lower)


def _project_line(row: ProjectRow, mine: list[dict], r_count: int, dead: int) -> str:
    return f"{row.project:14}{row.modules:8}{len(row.findings):6}{r_count:5}{len(mine):7}{dead:6}"


def _print_footer(v: OrphanVerdict, live_rules: Counter[str]) -> None:
    print(
        f"\nlabelled {v.labelled}, projects with >= {MIN_PER_PROJECT} findings: "
        f"{v.projects_powered}"
    )
    if live_rules:
        shares = ", ".join(f"rule {k}: {n}" for k, n in sorted(live_rules.items()))
        print(f"false positives by oracle rule: {shares}")
    print(f"VERDICT: {v.outcome}: " + "; ".join(v.reasons))
    for r in (r for r in _projects() if r.status != "ok"):
        print(f"not scanned: {r.project} ({r.status}) {r.detail}")


def _row_labels(row: ProjectRow, labels: dict[tuple[str, str], dict]) -> tuple[int, list[dict]]:
    """How many rule R findings the project has, and the labels recorded for them."""
    r_mods = [f.module for f in row.findings if f.rule_r]
    return len(r_mods), [labels[(row.project, m)] for m in r_mods if (row.project, m) in labels]


def _refuse_artifacts(rows: list[ProjectRow], per_project: dict[str, tuple[int, int, int]]) -> None:
    refuse_artifacts(
        units=len(rows),
        canary_fired=None,  # this study has no canary
        per_project={
            "modules": [r.modules for r in rows],
            "R findings": [per_project[r.project][0] for r in rows],
        },
    )


def cmd_report() -> int:
    rows = [r for r in _projects() if r.status == "ok"]
    labels = {(r["project"], r["module"]): r for r in _read_rows(DATA / "labels.jsonl")}
    per_project: dict[str, tuple[int, int, int]] = {}
    live_rules: Counter[str] = Counter()
    print(f"{'project':14}{'modules':>8}{'R0':>6}{'R':>5}{'label':>7}{'dead':>6}")
    for row in rows:
        r_count, mine = _row_labels(row, labels)
        dead = sum(1 for lab in mine if lab["label"] == "dead")
        per_project[row.project] = (r_count, len(mine), dead)
        print(_project_line(row, mine, r_count, dead))
        live_rules.update(
            str(lab.get("oracle_rule", "?")) for lab in mine if lab["label"] == "live"
        )
    # After the table, so a refusal still shows which projects caused it.
    _refuse_artifacts(rows, per_project)
    _print_footer(verdict(per_project, {r.project: r.modules for r in rows}), live_rules)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stage", choices=["scan", "sample", "report"])
    ap.add_argument("--skip", nargs="*", default=[], help="projects to record as skipped (scan)")
    ns = ap.parse_args(argv)
    if ns.stage == "scan":
        return cmd_scan(tuple(ns.skip))
    return {"sample": cmd_sample, "report": cmd_report}[ns.stage]()


if __name__ == "__main__":
    sys.exit(main())

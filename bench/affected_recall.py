"""How often `archy affected` leaves out a test file that executes the changed code (#1177).

The sample and the truth are the NameRTS replication package (arXiv 2605.25356): 500
commits of 10 projects, each with the test files that execute a function the commit
modified, and the selection of EkstaP, a file-level import-closure selector, for the
same commit. `affected` is asked the question an agent asks, `--since <parent>
--quiet` on a checkout of the commit, once with no depth limit and once at depth 5.

Stages, run in this order (`docs/research/AFFECTED_RECALL_PREREG.md` fixes the rest):

    uv run python bench/affected_recall.py fetch        # the dataset and ten clones
    uv run python bench/affected_recall.py reference    # reading check: exits 1 if off
    uv run python bench/affected_recall.py run [project ...]
    uv run python bench/affected_recall.py report

`run` keeps one ledger per project under `bench/cache/affected_recall/`, so several
projects can run at once in separate processes, and running it again resumes.

archy:owns        clone_of, diagnose, is_safe, key, main, measure, misses, outcome,
                  reference_table, report, run, select, skipped, units, universe
archy:gates       exit 130 (hardcoded), non-zero exit (config:done.returncode),
                  non-zero exit (hardcoded)
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import statistics
import subprocess
import sys
from pathlib import Path

from _common import git, git_env, worktree_at
from _supervise import Ledger

REPO_ROOT = Path(__file__).resolve().parent.parent
STATE = REPO_ROOT / "bench" / "cache" / "affected_recall"
DATASET = STATE / "NameRTS"
DATASET_URL = "https://github.com/ZJU-CTAG/NameRTS.git"
DATASET_PIN = "f1acdae0f2b2d1ed6e3e2956d510db49bb7c276f"

# project -> (repository, ground-truth file, EkstaP result file), as the dataset names them.
PROJECTS = {
    "dask": ("dask/dask", "gt_dask.json", "EkstaP_RTSTest_DAS.json"),
    "loguru": ("Delgan/loguru", "gt_loguru.json", "EkstaP_RTSTest_LOG.json"),
    "matplotlib": ("matplotlib/matplotlib", "gt_matplotlib.json", "EkstaP_RTSTest_MA.json"),
    "pvlib": ("pvlib/pvlib-python", "gt_pvlib.json", "EkstaP_RTSTest_PVL.json"),
    "pylint": ("pylint-dev/pylint", "gt_pylint.json", "EkstaP_RTSTest_PYL.json"),
    "sklearn": ("scikit-learn/scikit-learn", "gt_sklearn.json", "EkstaP_RTSTest_SC.json"),
    "seaborn": ("mwaskom/seaborn", "gt_seaborn.json", "EkstaP_RTSTest_SE.json"),
    "sphinx": ("sphinx-doc/sphinx", "gt_sphinx.json", "EkstaP_RTSTest_SPH.json"),
    "sympy": ("sympy/sympy", "gt_sympy.json", "EkstaP_RTSTest_SY.json"),
    "xarray": ("pydata/xarray", "gt_xarray.json", "EkstaP_RTSTest_XA.json"),
}

# Fixed by the pre-registration.
ARMS = {"unbounded": None, "depth5": 5}
VERDICT_ARM = "unbounded"
AGREES_AT = 0.99
NOT_SAFE_BELOW = 0.95
MIN_ANSWERED = 0.95
MIN_JUDGED = 300
# What the dataset must reproduce before anything is measured against it: the
# paper's Table 2 row for EkstaP.
REFERENCE = {"commits": 500, "empty": 51, "safe": 500, "mean_skipped": 0.0742}

# The harness's time limit for one `archy affected` call; not part of the pre-registration.
CALL_SECONDS = 1800


# --- the dataset -----------------------------------------------------------------


def _load(folder: str, name: str) -> list[dict]:
    return json.loads((DATASET / folder / name).read_text(encoding="utf-8"))


def units(project: str) -> list[dict]:
    """The project's sampled commits: the ones EkstaP has a result for, each with its
    truth set. The ground-truth files hold more commits than the paper sampled."""
    _, truth_file, reference_file = PROJECTS[project]
    truth = {row["current"]: row for row in _load("ground truth", truth_file)}
    return [
        {
            "project": project,
            "current": row["current"],
            "true_parent": row["true_parent"],
            "truth": sorted(truth[row["current"]]["tests_to_run"]),
            "total_tests": truth[row["current"]]["total_tests"],
            "reference": sorted(row["tests_to_run"]),
        }
        for row in _load("results/rq1/ekstap", reference_file)
    ]


def key(unit: dict) -> str:
    return f"{unit['project']}@{unit['current']}"


def is_safe(truth: list[str], selected: list[str]) -> bool:
    """A selection is safe when it holds every test file of the truth set."""
    return set(truth) <= set(selected)


def skipped(selected: list[str], universe: set[str], total_tests: int) -> float:
    """The share of the commit's test files the selection leaves out. Only files the
    dataset knows as tests count as selected, so a helper module under `tests/` that
    `affected` lists does not lower the rate."""
    return 1 - len(set(selected) & universe) / total_tests


def universe(project_units: list[dict]) -> set[str]:
    """Every test file the dataset names for the project, in a truth set or in
    EkstaP's selection. The dataset gives a commit's test files as a count only."""
    return {path for unit in project_units for path in (*unit["truth"], *unit["reference"])}


def reference_table() -> dict:
    """EkstaP's row of the paper's Table 2, recomputed from the dataset."""
    rates = []
    counts = {"commits": 0, "empty": 0, "safe": 0}
    for project in PROJECTS:
        sample = units(project)
        counts["commits"] += len(sample)
        counts["empty"] += sum(not unit["truth"] for unit in sample)
        counts["safe"] += sum(is_safe(unit["truth"], unit["reference"]) for unit in sample)
        selected = sum(len(unit["reference"]) for unit in sample)
        rates.append(1 - selected / sum(unit["total_tests"] for unit in sample))
    return {**counts, "mean_skipped": round(statistics.mean(rates), 4)}


# --- one commit --------------------------------------------------------------------


def clone_of(project: str) -> Path:
    return STATE / "repos" / project


def _archy(*args: str) -> subprocess.CompletedProcess[str]:
    """`archy` as a child in its own process group, killed whole at the time limit."""
    command = [sys.executable, "-m", "archy", *args]
    env = {**git_env(), "PYTHONHASHSEED": "0"}
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    ) as process:
        try:
            out, err = process.communicate(timeout=CALL_SECONDS)
        except BaseException:
            os.killpg(process.pid, signal.SIGKILL)
            raise
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def _relative(paths: str, tree: Path) -> list[str]:
    root = tree.resolve()
    return sorted(
        Path(line).resolve().relative_to(root).as_posix() for line in paths.splitlines() if line
    )


def select(tree: Path, since: str, depth: int | None) -> dict:
    """What `affected --since --quiet` prints for the checkout: the test files, the
    exit code and the notes it writes beside them."""
    limit = [] if depth is None else ["--depth", str(depth)]
    done = _archy("affected", str(tree), "--since", since, "--quiet", *limit)
    said = done.stderr.strip().splitlines()
    return {
        "exit": done.returncode,
        "selected": _relative(done.stdout, tree),
        "said": said[:1],
        "notes": said[-5:],
    }


DIAGNOSTICS = (
    "run_all",
    "whole_suite_reason",
    "nothing_resolved",
    "partly_resolved",
    "unresolved",
    "deleted",
    "unparsed_files",
)


def diagnose(tree: Path, since: str) -> dict:
    """The fields of the JSON form that say why a selection is what it is."""
    done = _archy("affected", str(tree), "--since", since, "--json")
    if done.returncode != 0:
        return {"exit": done.returncode}
    payload = json.loads(done.stdout)
    return {"exit": 0, "changed": len(payload["changed"])} | {
        name: payload[name] for name in DIAGNOSTICS
    }


def measure(unit: dict) -> dict:
    """Both arms and the diagnostics for one commit, on a checkout of it."""
    with worktree_at(clone_of(unit["project"]), unit["current"]) as tree:
        arms = {arm: select(tree, unit["true_parent"], depth) for arm, depth in ARMS.items()}
        return {**unit, "arms": arms, "diagnostics": diagnose(tree, unit["true_parent"])}


REFUSAL_EXIT = 2


def _arm_outcome(arm: dict) -> str:
    if arm["exit"] == 0:
        return "selection"
    usage = any(line.startswith("Usage:") for line in arm["said"])
    return "refusal" if arm["exit"] == REFUSAL_EXIT and not usage else "failure"


def outcome(row: dict) -> str:
    """What `affected` gave for the commit: a "selection" in both arms, a "refusal"
    (it exits 2 and says why it will not answer), or a "failure" (a crash, or a
    command line it did not accept, which is the harness's fault)."""
    kinds = {_arm_outcome(arm) for arm in row["arms"].values()}
    return kinds.pop() if len(kinds) == 1 else "failure"


# --- the report --------------------------------------------------------------------


def _reading(rate: float, answered: float, judged: int) -> str:
    if answered < MIN_ANSWERED:
        return "inconclusive: too few commits answered"
    if judged < MIN_JUDGED:
        return "inconclusive: too few selections to judge"
    if rate >= AGREES_AT:
        return "agrees with the reference"
    if rate >= NOT_SAFE_BELOW:
        return "graph defects: safe on fewer commits than the reference"
    return "not safe as a selector"


def _arm_summary(rows: list[dict], arm: str, tests: set[str]) -> dict:
    """Safety on every measured commit and on the ones with a truth set, and the
    share of test files left out."""
    with_truth = [row for row in rows if row["truth"]]
    safe = [row for row in rows if is_safe(row["truth"], row["arms"][arm]["selected"])]
    safe_with_truth = [row for row in safe if row["truth"]]
    chosen = sum(len(set(row["arms"][arm]["selected"]) & tests) for row in rows)
    total = sum(row["total_tests"] for row in rows)
    return {
        "commits": len(rows),
        "safe": len(safe),
        "with_truth": len(with_truth),
        "safe_with_truth": len(safe_with_truth),
        "skipped": 1 - chosen / total if total else None,
    }


def misses(rows: list[dict], arm: str) -> dict[str, list[str]]:
    """Each truth-set file an arm left out, as `project:file`, with the commits it was
    left out of. One cause repeated over neighbouring commits shows as one entry."""
    found: dict[str, list[str]] = {}
    for row in rows:
        for path in sorted(set(row["truth"]) - set(row["arms"][arm]["selected"])):
            found.setdefault(f"{row['project']}:{path}", []).append(row["current"])
    return found


def _pooled(per_project: dict[str, dict]) -> dict:
    keys = ("commits", "safe", "with_truth", "safe_with_truth")
    total = {name: sum(summary[name] for summary in per_project.values()) for name in keys}
    rates = [s["skipped"] for s in per_project.values() if s["skipped"] is not None]
    total["mean_skipped"] = statistics.mean(rates) if rates else None
    return total


def _without_whole_suite(rows: list[dict]) -> dict:
    """The commits where a run-all rule selected every test, and the verdict arm's
    safe rate on the rest: a rule that fires often would make any selector look safe."""
    fired = [row for row in rows if row["diagnostics"].get("run_all")]
    rest = [row for row in rows if row["truth"] and not row["diagnostics"].get("run_all")]
    safe = sum(is_safe(row["truth"], row["arms"][VERDICT_ARM]["selected"]) for row in rest)
    return {
        "commits": sorted(key(row) for row in fired),
        "with_truth_otherwise": len(rest),
        "safe_otherwise": safe,
    }


def _refusals(rows: list[dict]) -> dict[str, list[str]]:
    """Why `affected` refused, by its own first line, with the commits it said it on."""
    found: dict[str, list[str]] = {}
    for row in rows:
        if outcome(row) == "refusal":
            said = next(arm["said"] for arm in row["arms"].values() if arm["exit"])
            found.setdefault(f"{row['project']}: {' '.join(said)}", []).append(row["current"])
    return found


def _arm_report(rows_by_project: dict[str, list[dict]], arm: str) -> dict:
    """One arm, judged on the commits with a selection."""
    kept = {
        project: [row for row in rows if outcome(row) == "selection"]
        for project, rows in rows_by_project.items()
    }
    per_project = {
        project: _arm_summary(rows, arm, universe(rows_by_project[project]))
        for project, rows in kept.items()
    }
    selections = [row for rows in kept.values() for row in rows]
    return {
        "per_project": per_project,
        "all": _pooled(per_project),
        "misses": misses(selections, arm),
    }


def report(rows_by_project: dict[str, list[dict]], sample_size: int) -> dict:
    """The numbers the pre-registration names, per arm. Only a commit with a
    selection is judged; refusals and failures are counted and listed."""
    recorded = [row for rows in rows_by_project.values() for row in rows]
    selections = [row for row in recorded if outcome(row) == "selection"]
    refusals = _refusals(recorded)
    refused = sum(len(commits) for commits in refusals.values())
    arms = {arm: _arm_report(rows_by_project, arm) for arm in ARMS}
    verdict = arms[VERDICT_ARM]["all"]
    judged = verdict["with_truth"]
    rate = verdict["safe_with_truth"] / judged if judged else 0.0
    answered = (len(selections) + refused) / sample_size if sample_size else 0.0
    return {
        "sample": sample_size,
        "selections": len(selections),
        "refused": refused,
        "refusals": refusals,
        "failures": sorted(key(row) for row in recorded if outcome(row) == "failure"),
        "arms": arms,
        "safe_rate": rate,
        "whole_suite": _without_whole_suite(selections),
        "reading": _reading(rate, answered, judged),
    }


# --- stages ------------------------------------------------------------------------


def _must(done: subprocess.CompletedProcess[str]) -> str:
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(done.args)}: {done.stderr.strip()}")
    return done.stdout


def _clone(url: str, where: Path) -> None:
    if not where.exists():
        where.parent.mkdir(parents=True, exist_ok=True)
        _must(git("clone", "--quiet", "--no-checkout", url, str(where)))


def _absent(project: str) -> list[str]:
    """The sampled commits, and their parents, that the clone does not hold."""
    wanted = {sha for unit in units(project) for sha in (unit["current"], unit["true_parent"])}
    clone = str(clone_of(project))
    return sorted(
        sha
        for sha in wanted
        if git("-C", clone, "cat-file", "-e", f"{sha}^{{commit}}").returncode != 0
    )


def _fetch_stage() -> None:
    _clone(DATASET_URL, DATASET)
    _must(git("-C", str(DATASET), "checkout", "--quiet", "--detach", DATASET_PIN))
    for project, (repository, _, _) in PROJECTS.items():
        _clone(f"https://github.com/{repository}.git", clone_of(project))
        # A commit no branch reaches any more is not in a clone, but the host still
        # serves it by name.
        for sha in _absent(project):
            git("-C", str(clone_of(project)), "fetch", "--quiet", "origin", sha)
        print(f"{project}: {len(_absent(project))} sampled commits absent", flush=True)


def _reference_stage() -> None:
    table = reference_table()
    print(json.dumps({"dataset": table, "paper": REFERENCE}, indent=2))
    raise SystemExit(0 if table == REFERENCE else 1)


def _ledger(project: str) -> Ledger:
    return Ledger(STATE / f"ledger_{project}.jsonl")


def run(projects: list[str]) -> None:
    """Measure every sampled commit of `projects` that has no "ok" row yet."""
    try:
        for project in projects:
            ledger = _ledger(project)
            for unit in units(project):
                if not ledger.is_done(key(unit)):
                    _record(ledger, unit)
    except KeyboardInterrupt:
        print("interrupted; run the same command again to resume", file=sys.stderr)
        raise SystemExit(130) from None


def _record(ledger: Ledger, unit: dict) -> None:
    try:
        ledger.record(key(unit), measure(unit))
        status = "ok"
    except Exception as crash:  # one bad commit must not end the batch
        ledger.record(key(unit), {"error": repr(crash)}, status="error")
        status = f"error {crash!r}"
    print(f"{status} {key(unit)}", flush=True)


def _report_stage() -> None:
    rows = {}
    for project in PROJECTS:
        ledger = _ledger(project)
        rows[project] = [row for unit in units(project) if (row := ledger.get(key(unit)))]
    sample_size = sum(len(units(project)) for project in PROJECTS)
    print(json.dumps(report(rows, sample_size), indent=2, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["fetch", "reference", "run", "report"])
    parser.add_argument("projects", nargs="*", choices=[*PROJECTS, []])
    given = parser.parse_args()
    stages = {
        "fetch": _fetch_stage,
        "reference": _reference_stage,
        "run": lambda: run(given.projects or list(PROJECTS)),
        "report": _report_stage,
    }
    stages[given.stage]()


if __name__ == "__main__":
    main()

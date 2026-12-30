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

archy:owns        archy_identity, clone_of, diagnose, is_safe, is_whole, key, main,
                  measure, misses, outcome, reference_table, report, run, select,
                  units, universe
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
MIN_NARROW = 30
# The files the paper's regex-based selector missed, as (project, end of the path).
CANARIES = (
    ("loguru", "tests/test_defaults.py"),
    ("xarray", "test_duck_array_wrapping.py"),
    ("sphinx", "test_templating.py"),
)
# What the dataset must reproduce before anything is measured against it: the
# paper's Table 2 row for EkstaP, and how many of EkstaP's selections are the whole
# suite (as many test files as the commit has), which the pre-registration quotes.
REFERENCE = {
    "commits": 500,
    "empty": 51,
    "safe": 500,
    "mean_skipped": 0.0742,
    "whole_suite": 462,
    "whole_suite_with_truth": 432,
}

# The time limit for one `archy affected` call: the pre-registration's 30 minutes.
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


def universe(project_units: list[dict]) -> set[str]:
    """Every test file the dataset names for the project, in a truth set or in
    EkstaP's selection. The dataset gives a commit's test files as a count only, so
    the skip rate counts a file as selected only when it is one of these: a helper
    module under `tests/` that `affected` lists does not lower the rate."""
    return {path for unit in project_units for path in (*unit["truth"], *unit["reference"])}


def reference_table() -> dict:
    """EkstaP's row of the paper's Table 2, recomputed from the dataset."""
    rates = []
    counts = {"commits": 0, "empty": 0, "safe": 0, "whole_suite": 0, "whole_suite_with_truth": 0}
    for project in PROJECTS:
        sample = units(project)
        whole = [unit for unit in sample if len(unit["reference"]) >= unit["total_tests"]]
        counts["commits"] += len(sample)
        counts["empty"] += sum(not unit["truth"] for unit in sample)
        counts["safe"] += sum(is_safe(unit["truth"], unit["reference"]) for unit in sample)
        counts["whole_suite"] += len(whole)
        counts["whole_suite_with_truth"] += sum(bool(unit["truth"]) for unit in whole)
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


def archy_identity() -> dict:
    """Which archy is being measured: its version, the commit of this checkout, and
    whether tracked files differ from that commit."""
    here = ("-C", str(REPO_ROOT))
    return {
        "version": _must(_archy("--version")).strip(),
        "commit": _must(git(*here, "rev-parse", "HEAD")).strip(),
        "dirty": bool(_must(git(*here, "status", "--porcelain", "--untracked-files=no")).strip()),
    }


def _relative(paths: str, tree: Path) -> list[str]:
    """The printed paths, relative to the checkout. Only the directory is resolved:
    a test file that is itself a symlink keeps its own name, as archy names it."""
    root = tree.resolve()
    files = [Path(line) for line in paths.splitlines() if line]
    return sorted(
        (file.parent.resolve() / file.name).relative_to(root).as_posix() for file in files
    )


def _reason(said: list[str]) -> list[str]:
    """archy's own line for why it stopped: the first that starts `Error:` (warnings
    can come before it), else the last line it wrote."""
    errors = [line for line in said if line.startswith("Error:")]
    return (errors or said[-1:])[:1]


def select(tree: Path, since: str, depth: int | None) -> dict:
    """What `affected --since --quiet` prints for the checkout: the test files, the
    exit code and what it wrote beside them."""
    limit = [] if depth is None else ["--depth", str(depth)]
    done = _archy("affected", str(tree), "--since", since, "--quiet", *limit)
    said = done.stderr.strip().splitlines()
    return {
        "exit": done.returncode,
        "selected": _relative(done.stdout, tree),
        "usage": any(line.startswith("Usage:") for line in said),
        "said": _reason(said),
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


def _span(clone: Path, unit: dict) -> int:
    """How many commits lie between the parent and the commit. The dataset's parent
    is an ancestor, not always the direct one. Raises when either is not in the clone,
    so a missing commit is a failure of the harness and not a refusal by archy."""
    between = f"{unit['true_parent']}..{unit['current']}"
    counted = git("-C", str(clone), "rev-list", "--count", between)
    if counted.returncode != 0:
        raise LookupError(f"{between} is not in {clone.name}: {counted.stderr.strip()}")
    return int(counted.stdout)


def measure(unit: dict, identity: dict) -> dict:
    """Both arms and the diagnostics for one commit, on a checkout of it."""
    clone = clone_of(unit["project"])
    span = _span(clone, unit)
    with worktree_at(clone, unit["current"]) as tree:
        arms = {arm: select(tree, unit["true_parent"], depth) for arm, depth in ARMS.items()}
        diagnostics = diagnose(tree, unit["true_parent"])
    return {**unit, "span": span, "archy": identity, "arms": arms, "diagnostics": diagnostics}


REFUSAL_EXIT = 2


def _arm_outcome(arm: dict) -> str:
    if arm["usage"]:
        return "failure"
    return {0: "selection", REFUSAL_EXIT: "refusal"}.get(arm["exit"], "crash")


def outcome(row: dict) -> str:
    """What `affected` gave for the commit.

    - "selection": exit 0 in both arms, and the JSON form answered too.
    - "refusal": exit 2 in both arms; archy says why it will not answer.
    - "crash": any other exit code in both arms; archy's own defect.
    - "failure": the harness's fault, or nothing to judge: a command line archy did
      not accept, arms that disagree, a selection whose JSON form failed.
    """
    kinds = {_arm_outcome(arm) for arm in row["arms"].values()}
    if len(kinds) != 1:
        return "failure"
    kind = kinds.pop()
    if kind == "selection" and row["diagnostics"]["exit"] != 0:
        return "failure"
    return kind


# --- the report --------------------------------------------------------------------


def _bar(rate: float) -> str:
    if rate >= AGREES_AT:
        return "agrees with the reference"
    if rate >= NOT_SAFE_BELOW:
        return "graph defects: safe on fewer commits than the reference"
    return "not safe as a selector"


def _reading(rate: float, answered: float, judged: int) -> str:
    if answered < MIN_ANSWERED:
        return "inconclusive: too few commits answered"
    if judged < MIN_JUDGED:
        return "inconclusive: too few selections to judge"
    return _bar(rate)


def _narrow_reading(safe: int, judged: int) -> str:
    """The same bars on the selections narrower than the whole suite, which are the
    only ones that could have left a test out."""
    if judged < MIN_NARROW:
        return f"uninformative: {judged} narrow selections with a truth set, under {MIN_NARROW}"
    return _bar(safe / judged)


def is_whole(row: dict, arm: str, tests: set[str]) -> bool:
    """The selection holds as many of the dataset's test files as the commit has."""
    return len(set(row["arms"][arm]["selected"]) & tests) >= row["total_tests"]


def _safe_of(rows: list[dict], arm: str) -> dict:
    """How many of `rows` have a truth set, and on how many of those the arm is safe."""
    judged = [row for row in rows if row["truth"]]
    safe = sum(is_safe(row["truth"], row["arms"][arm]["selected"]) for row in judged)
    return {"with_truth": len(judged), "safe_with_truth": safe}


def _arm_summary(rows: list[dict], arm: str, tests: set[str]) -> dict:
    """One project in one arm: safety on every commit with a selection, on the ones
    with a truth set, and on the ones whose selection is narrower than the whole
    suite; and how many of the dataset's test files (`tests`) were chosen."""
    narrow = [row for row in rows if not is_whole(row, arm, tests)]
    return {
        "commits": len(rows),
        "safe": sum(is_safe(row["truth"], row["arms"][arm]["selected"]) for row in rows),
        **_safe_of(rows, arm),
        "whole_suite": len(rows) - len(narrow),
        "narrow_with_truth": _safe_of(narrow, arm)["with_truth"],
        "narrow_safe_with_truth": _safe_of(narrow, arm)["safe_with_truth"],
        "chosen": sum(len(set(row["arms"][arm]["selected"]) & tests) for row in rows),
        "test_files": sum(row["total_tests"] for row in rows),
    }


COUNTS = (
    "commits",
    "safe",
    "with_truth",
    "safe_with_truth",
    "whole_suite",
    "narrow_with_truth",
    "narrow_safe_with_truth",
    "chosen",
    "test_files",
)


def _skipped(summary: dict) -> float | None:
    """The share of test files a summary's selections left out; None with no test files."""
    if not summary["test_files"]:
        return None
    return 1 - summary["chosen"] / summary["test_files"]


def _pooled(per_project: dict[str, dict]) -> dict:
    """The projects added up, with the skip rate both ways: over all the commits
    together, and as the mean of the projects' rates, which is how the paper gives it."""
    total: dict = {name: sum(s[name] for s in per_project.values()) for name in COUNTS}
    rates = [rate for s in per_project.values() if (rate := _skipped(s)) is not None]
    total["skipped"] = _skipped(total)
    total["mean_skipped"] = statistics.mean(rates) if rates else None
    return total


def misses(rows: list[dict], arm: str) -> dict[str, list[str]]:
    """Each truth-set file an arm left out, as `project:file`, with the commits it was
    left out of. A file missed over neighbouring commits shows as one entry; one cause
    can still span several files."""
    found: dict[str, list[str]] = {}
    for row in rows:
        for path in sorted(set(row["truth"]) - set(row["arms"][arm]["selected"])):
            found.setdefault(f"{row['project']}:{path}", []).append(row["current"])
    return found


def _stopped(rows: list[dict], kind: str) -> dict[str, list[str]]:
    """The commits with outcome `kind` ("refusal" or "crash"), under archy's own line
    for why."""
    found: dict[str, list[str]] = {}
    for row in rows:
        if outcome(row) == kind:
            said = row["arms"][VERDICT_ARM]["said"]
            found.setdefault(f"{row['project']}: {' '.join(said)}", []).append(row["current"])
    return found


def _arm_report(selections: dict[str, list[dict]], sample: dict[str, list[dict]], arm: str) -> dict:
    """One arm, judged on the commits with a selection."""
    per_project = {
        project: _arm_summary(rows, arm, universe(sample[project]))
        for project, rows in selections.items()
    }
    for summary in per_project.values():
        summary["skipped"] = _skipped(summary)
    everything = [row for rows in selections.values() for row in rows]
    missed = misses(everything, arm)
    return {
        "per_project": per_project,
        "all": _pooled(per_project),
        "misses": missed,
        "missed_files": len(missed),
    }


def _by_span(rows: list[dict]) -> dict:
    """The verdict arm's safety where the dataset's parent is the direct parent and
    where it is further back, since a range also holds the commits the dataset
    stepped over (test-only and non-Python ones)."""
    single = [row for row in rows if row["span"] == 1]
    ranged = [row for row in rows if row["span"] != 1]
    return {"single": _safe_of(single, VERDICT_ARM), "range": _safe_of(ranged, VERDICT_ARM)}


def _canaries(rows: list[dict]) -> dict:
    """For each file BabelRTS missed in the paper: the commits whose truth set holds
    it, and the ones among them where the verdict arm selected it."""
    found = {}
    for project, name in CANARIES:
        holds = [
            (row["current"], path)
            for row in rows
            if row["project"] == project
            for path in row["truth"]
            if path.endswith(name)
        ]
        by_commit = {row["current"]: row for row in rows if row["project"] == project}
        selected = [
            commit
            for commit, path in holds
            if path in by_commit[commit]["arms"][VERDICT_ARM]["selected"]
        ]
        found[f"{project}:{name}"] = {"in_truth": len(holds), "selected": len(selected)}
    return found


def _whole_suite_reasons(rows: list[dict]) -> dict[str, int]:
    """archy's own reason for selecting every test, counted over the selections."""
    counts: dict[str, int] = {}
    for row in rows:
        reason = row["diagnostics"].get("whole_suite_reason")
        if reason:
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def _verdict(arms: dict, answered: float, identities: int) -> dict:
    total = arms[VERDICT_ARM]["all"]
    judged, narrow = total["with_truth"], total["narrow_with_truth"]
    rate = total["safe_with_truth"] / judged if judged else 0.0
    reading = _reading(rate, answered, judged)
    if identities > 1:
        reading = "inconclusive: rows from more than one archy"
    return {
        "safe_rate": rate,
        "reading": reading,
        "narrow_reading": _narrow_reading(total["narrow_safe_with_truth"], narrow),
    }


def _selections(rows_by_project: dict[str, list[dict]]) -> dict[str, list[dict]]:
    return {
        project: [row for row in rows if outcome(row) == "selection"]
        for project, rows in rows_by_project.items()
    }


def _flat(by_project: dict[str, list[dict]]) -> list[dict]:
    return [row for rows in by_project.values() for row in rows]


def _identities(rows: list[dict]) -> list[dict]:
    """Each distinct archy the rows were measured with."""
    distinct = sorted({json.dumps(row["archy"], sort_keys=True) for row in rows})
    return [json.loads(identity) for identity in distinct]


def report(rows_by_project: dict[str, list[dict]], sample: dict[str, list[dict]]) -> dict:
    """The numbers the pre-registration names. `sample` is every sampled commit by
    project; `rows_by_project` holds the rows recorded as answered. Only a commit with
    a selection is judged. Refusals and crashes are counted and listed, and so is
    every sampled commit with no answer, whether it failed or was never reached."""
    recorded = _flat(rows_by_project)
    selections = _selections(rows_by_project)
    selected = _flat(selections)
    answered = {key(row) for row in recorded if outcome(row) != "failure"}
    sampled = {key(unit) for unit in _flat(sample)}
    identities = _identities(recorded)
    arms = {arm: _arm_report(selections, sample, arm) for arm in ARMS}
    return {
        "sample": len(sampled),
        "selections": len(selected),
        "refusals": _stopped(recorded, "refusal"),
        "crashes": _stopped(recorded, "crash"),
        "unanswered": sorted(sampled - answered),
        "archy": identities,
        "arms": arms,
        "by_span": _by_span(selected),
        "canaries": _canaries(selected),
        "whole_suite_reasons": _whole_suite_reasons(selected),
        **_verdict(arms, len(answered) / max(len(sampled), 1), len(identities)),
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
    absent = 0
    for project, (repository, _, _) in PROJECTS.items():
        _clone(f"https://github.com/{repository}.git", clone_of(project))
        # A commit no branch reaches any more is not in a clone, but the host still
        # serves it by name.
        for sha in _absent(project):
            git("-C", str(clone_of(project)), "fetch", "--quiet", "origin", sha)
        still = len(_absent(project))
        absent += still
        print(f"{project}: {still} sampled commits absent", flush=True)
    raise SystemExit(1 if absent else 0)


def _reference_stage() -> None:
    table = reference_table()
    print(json.dumps({"dataset": table, "paper": REFERENCE}, indent=2))
    raise SystemExit(0 if table == REFERENCE else 1)


def _ledger(project: str) -> Ledger:
    return Ledger(STATE / f"ledger_{project}.jsonl")


def run(projects: list[str]) -> None:
    """Measure every sampled commit of `projects` that has no "ok" row yet."""
    identity = archy_identity()
    try:
        for project in projects:
            ledger = _ledger(project)
            for unit in units(project):
                if not ledger.is_done(key(unit)):
                    _record(ledger, unit, identity)
    except KeyboardInterrupt:
        print("interrupted; run the same command again to resume", file=sys.stderr)
        raise SystemExit(130) from None


def _record(ledger: Ledger, unit: dict, identity: dict) -> None:
    """One ledger row for the commit. A selection, a refusal or a crash of archy is
    "ok" and so done; a failure, returned or raised, is an "error" row and is tried
    again."""
    try:
        row = measure(unit, identity)
        status = "error" if outcome(row) == "failure" else "ok"
    except Exception as crash:  # one bad commit must not end the batch
        row = {"error": repr(crash)}
        status = "error"
    ledger.record(key(unit), row, status=status)
    print(f"{status} {key(unit)} {row.get('error', '')}".rstrip(), flush=True)


def _report_stage() -> None:
    sample = {project: units(project) for project in PROJECTS}
    rows = {}
    for project, project_units in sample.items():
        ledger = _ledger(project)
        rows[project] = [row for unit in project_units if (row := ledger.get(key(unit)))]
    print(json.dumps(report(rows, sample), indent=2, sort_keys=True))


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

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

archy:owns        archy_identity, breadth, clone_of, diagnose, is_safe, key, main,
                  measure, misses, outcome, reference_table, report, run, select,
                  units, universe
archy:mirrored-by _measurable -> bench.check_labels, bench.cycle_fix,
                  _must -> bench.check_labels, bench.cycle_fix,
                  archy_identity -> bench.check_labels, bench.cycle_fix
archy:gates       exit 1 (hardcoded), exit 130 (hardcoded),
                  non-zero exit (config:done.returncode), non-zero exit (hardcoded),
                  non-zero exit (param:identity)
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
# A selection is narrow when it holds under this share of the commit's test files.
NARROW_BELOW = 0.5
# Three of the files BabelRTS missed (the regex-based selector the paper compares
# against), the ones the paper names, as (project, end of the path).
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
    "canaries": [16, 18, 40],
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
    """Every test file the given commits name, in a truth set or in EkstaP's
    selection. The dataset gives a commit's test files as a count only, so
    the skip rate counts a file as selected only when it is one of these: a helper
    module under `tests/` that `affected` lists does not lower the rate."""
    return {path for unit in project_units for path in (*unit["truth"], *unit["reference"])}


def _reference_counts(sample: list[dict]) -> dict:
    """One project's part of the reference row."""
    whole = [unit for unit in sample if len(unit["reference"]) >= unit["total_tests"]]
    return {
        "commits": len(sample),
        "empty": sum(not unit["truth"] for unit in sample),
        "safe": sum(is_safe(unit["truth"], unit["reference"]) for unit in sample),
        "whole_suite": len(whole),
        "whole_suite_with_truth": sum(bool(unit["truth"]) for unit in whole),
    }


def _reference_skipped(sample: list[dict]) -> float:
    selected = sum(len(unit["reference"]) for unit in sample)
    return 1 - selected / sum(unit["total_tests"] for unit in sample)


def reference_table() -> dict:
    """EkstaP's row of the paper's Table 2, recomputed from the dataset, with how
    many of its selections are the whole suite and how many sampled commits hold
    each canary file in their truth set."""
    samples = [units(project) for project in PROJECTS]
    counts = [_reference_counts(sample) for sample in samples]
    rates = [_reference_skipped(sample) for sample in samples]
    return {
        **{name: sum(count[name] for count in counts) for name in counts[0]},
        "mean_skipped": round(statistics.mean(rates), 4),
        "canaries": [_canary_commits(project, name) for project, name in CANARIES],
    }


def _canary_commits(project: str, name: str) -> int:
    """How many of the project's sampled commits have the canary file in their truth
    set; 0 for a project the dataset in use does not have."""
    if project not in PROJECTS:
        return 0
    return sum(any(path.endswith(name) for path in unit["truth"]) for unit in units(project))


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
    """Which archy is being measured: its version, the commit of this checkout,
    whether tracked files differ from that commit, and whether the commit is on
    `origin/main`. archy runs from this checkout, so these are what it is."""
    here = ("-C", str(REPO_ROOT))
    on_main = git(*here, "merge-base", "--is-ancestor", "HEAD", "origin/main")
    return {
        "version": _must(_archy("--version")).strip(),
        "commit": _must(git(*here, "rev-parse", "HEAD")).strip(),
        "dirty": bool(_must(git(*here, "status", "--porcelain", "--untracked-files=no")).strip()),
        "on_main": on_main.returncode == 0,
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
    """The fields of the JSON form that say why a selection is what it is. It only
    describes the selection, so when it cannot be had (a non-zero exit, a call that
    outlasts its time, output that is not the JSON expected) that is recorded here
    and the selection is still judged."""
    try:
        done = _archy("affected", str(tree), "--since", since, "--json")
        if done.returncode != 0:
            return {"exit": done.returncode}
        payload = json.loads(done.stdout)
        return {"exit": 0, "changed": len(payload["changed"])} | {
            name: payload[name] for name in DIAGNOSTICS
        }
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as failed:
        return {"exit": None, "error": repr(failed)}


def _span(clone: Path, unit: dict) -> int:
    """How many commits lie between the parent and the commit. The dataset's parent
    is an ancestor, not always the direct one. Raises when either is not in the clone,
    so a missing commit is a failure of the harness and not a refusal by archy."""
    between = f"{unit['true_parent']}..{unit['current']}"
    counted = git("-C", str(clone), "rev-list", "--count", between)
    if counted.returncode != 0:
        raise LookupError(f"{between} is not in {clone.name}: {counted.stderr.strip()}")
    return int(counted.stdout)


REFUSAL_EXIT = 2


def _arm_outcome(arm: dict) -> str:
    if arm["usage"] or arm["exit"] < 0:
        return "failure"
    return {0: "selection", REFUSAL_EXIT: "refusal"}.get(arm["exit"], "crash")


def _settled(tree: Path, since: str, depth: int | None) -> dict:
    """One arm's answer, asked again when it is a crash. A crash that repeats, with
    the same exit code and last line, is archy's; one that does not is something
    passing in the environment, and raises so the commit is tried again."""
    first = select(tree, since, depth)
    if _arm_outcome(first) != "crash":
        return first
    again = select(tree, since, depth)
    if (again["exit"], again["said"]) != (first["exit"], first["said"]):
        raise RuntimeError(f"a crash did not repeat: {first['said']} then {again['said']}")
    return first


def measure(unit: dict, identity: dict) -> dict:
    """Both arms and the diagnostics for one commit, on a checkout of it."""
    clone = clone_of(unit["project"])
    span = _span(clone, unit)
    with worktree_at(clone, unit["current"]) as tree:
        arms = {arm: _settled(tree, unit["true_parent"], depth) for arm, depth in ARMS.items()}
        diagnostics = diagnose(tree, unit["true_parent"])
    return {**unit, "span": span, "archy": identity, "arms": arms, "diagnostics": diagnostics}


def outcome(row: dict, arm: str = VERDICT_ARM) -> str:
    """What `affected` gave for the commit in one arm.

    - "selection": exit 0.
    - "refusal": exit 2; archy says why it will not answer.
    - "crash": any other exit code of archy's own; its defect.
    - "failure": the harness's fault: a command line archy did not accept, or a child
      ended by a signal (a negative exit code).
    """
    return _arm_outcome(row["arms"][arm])


# --- the report --------------------------------------------------------------------

AGREES = "agrees with the reference"
DEFECTS = "graph defects: safe on fewer commits than the reference"
NOT_SAFE = "not safe as a selector"


def _bar(rate: float) -> str:
    if rate >= AGREES_AT:
        return AGREES
    return DEFECTS if rate >= NOT_SAFE_BELOW else NOT_SAFE


def _reading(rate: float, answered: float, judged: int) -> str:
    if answered < MIN_ANSWERED:
        return "inconclusive: too few commits answered"
    if judged < MIN_JUDGED:
        return "inconclusive: too few selections to judge"
    return _bar(rate)


def _narrow_reading(safe: int, judged: int) -> str:
    """The same bars on the narrow selections. Under the floor nothing is said for the
    narrowing, but a narrow selection that left a test out is still said."""
    if judged >= MIN_NARROW:
        return _bar(safe / judged)
    if safe < judged:
        return f"left tests out: {judged - safe} of {judged} narrow selections with a truth set"
    return f"uninformative: {judged} narrow selections with a truth set, under {MIN_NARROW}"


NO_CLAIM = "neither claim may be made"
ROWS = (AGREES, DEFECTS, NOT_SAFE)


def _claim(reading: str, narrow: str, unsafe: int) -> str:
    """What the result may say about safety: from both readings, and from how many
    selections with a truth set left a test out."""
    if reading.startswith("inconclusive"):
        return "nothing: the run is inconclusive"
    if reading != AGREES:
        return NO_CLAIM
    if narrow == AGREES:
        return f"safe on this sample by both readings; {unsafe} selections left a test out"
    if narrow.startswith("uninformative") and unsafe == 0:
        return "safe on this sample; its narrowing is untested"
    return NO_CLAIM


def _row(reading: str) -> int:
    """Where a reading sits among the verdict table's rows: its own row when it names
    one, the "graph defects" row for "left tests out", and the first otherwise."""
    if reading in ROWS:
        return ROWS.index(reading)
    return 1 if reading.startswith("left tests out") else 0


def _consequence(reading: str, narrow: str) -> str:
    """The verdict table's row whose consequences apply: the lower of the two
    readings' rows."""
    if reading.startswith("inconclusive"):
        return "none: the run is inconclusive"
    return ROWS[max(_row(reading), _row(narrow))]


def _chosen(row: dict, arm: str, tests: set[str]) -> int:
    """How many of the dataset's test files (`tests`) the arm selected."""
    return len(set(row["arms"][arm]["selected"]) & tests)


BREADTHS = ("whole", "near_whole", "narrow")


def breadth(row: dict, arm: str, tests: set[str]) -> str:
    """How much of the commit's test files a selection holds: "whole" (as many of the
    dataset's test files as the commit has), "narrow" (under half of them) or
    "near_whole" (the rest)."""
    chosen, total = _chosen(row, arm, tests), row["total_tests"]
    if chosen >= total:
        return "whole"
    return "narrow" if chosen < NARROW_BELOW * total else "near_whole"


def _safe_of(rows: list[dict], arm: str) -> dict:
    """How many of `rows` have a truth set, and on how many of those the arm is safe."""
    judged = [row for row in rows if row["truth"]]
    safe = sum(is_safe(row["truth"], row["arms"][arm]["selected"]) for row in judged)
    return {"with_truth": len(judged), "safe_with_truth": safe}


def _arm_summary(rows: list[dict], arm: str, tests: set[str]) -> dict:
    """One project in one arm: safety on every commit with a selection, on the ones
    with a truth set, and on those by how much of the suite was selected; and how many
    of the dataset's test files (`tests`) the arm and the reference chose."""
    by_breadth = {
        name: _safe_of([row for row in rows if breadth(row, arm, tests) == name], arm)
        for name in BREADTHS
    }
    return {
        "commits": len(rows),
        "safe": sum(is_safe(row["truth"], row["arms"][arm]["selected"]) for row in rows),
        **_safe_of(rows, arm),
        "whole_suite": sum(breadth(row, arm, tests) == "whole" for row in rows),
        "near_whole_with_truth": by_breadth["near_whole"]["with_truth"],
        "near_whole_safe_with_truth": by_breadth["near_whole"]["safe_with_truth"],
        "narrow_with_truth": by_breadth["narrow"]["with_truth"],
        "narrow_safe_with_truth": by_breadth["narrow"]["safe_with_truth"],
        "chosen": sum(_chosen(row, arm, tests) for row in rows),
        "reference_chosen": sum(len(row["reference"]) for row in rows),
        "test_files": sum(row["total_tests"] for row in rows),
    }


COUNTS = (
    "commits",
    "safe",
    "with_truth",
    "safe_with_truth",
    "whole_suite",
    "near_whole_with_truth",
    "near_whole_safe_with_truth",
    "narrow_with_truth",
    "narrow_safe_with_truth",
    "chosen",
    "reference_chosen",
    "test_files",
)
# skip rate -> the count it is made from: the arm's own, and the reference's on the
# same commits, so the two are like for like when a project has no selections.
SKIP_RATES = {"skipped": "chosen", "reference_skipped": "reference_chosen"}


def _skipped(summary: dict, chosen: str = "chosen") -> float | None:
    """The share of test files a summary's selections left out; None with no test files."""
    if not summary["test_files"]:
        return None
    return 1 - summary[chosen] / summary["test_files"]


def _pooled(per_project: dict[str, dict]) -> dict:
    """The projects added up, with each skip rate both ways: over all the commits
    together, and as the mean of the projects' rates, which is how the paper gives it."""
    total: dict = {name: sum(s[name] for s in per_project.values()) for name in COUNTS}
    for name, chosen in SKIP_RATES.items():
        rates = [rate for s in per_project.values() if (rate := _skipped(s, chosen)) is not None]
        total[name] = _skipped(total, chosen)
        total[f"mean_{name}"] = statistics.mean(rates) if rates else None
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
    """The commits whose verdict arm ended as `kind` ("refusal" or "crash"), under
    archy's own line for why."""
    found: dict[str, list[str]] = {}
    for row in rows:
        if outcome(row) == kind:
            said = row["arms"][VERDICT_ARM]["said"]
            found.setdefault(f"{row['project']}: {' '.join(said)}", []).append(row["current"])
    return found


def _flat(by_project: dict[str, list[dict]]) -> list[dict]:
    return [row for rows in by_project.values() for row in rows]


def _arm_report(
    rows_by_project: dict[str, list[dict]], tests: dict[str, set[str]], arm: str
) -> dict:
    """One arm, judged on the commits it gave a selection for."""
    selections = {
        project: [row for row in rows if outcome(row, arm) == "selection"]
        for project, rows in rows_by_project.items()
    }
    per_project = {
        project: _arm_summary(rows, arm, tests[project]) for project, rows in selections.items()
    }
    for summary in per_project.values():
        for name, chosen in SKIP_RATES.items():
            summary[name] = _skipped(summary, chosen)
    missed = misses(_flat(selections), arm)
    return {
        "per_project": per_project,
        "all": _pooled(per_project),
        "misses": missed,
        "missed_files": len(missed),
    }


def _by_span(rows: list[dict]) -> dict:
    """The verdict arm's safety where the diff holds one commit and where it holds
    more, since a range also holds the commits the dataset stepped over (test-only and
    non-Python ones)."""
    single = [row for row in rows if row["span"] == 1]
    ranged = [row for row in rows if row["span"] != 1]
    return {"single": _safe_of(single, VERDICT_ARM), "range": _safe_of(ranged, VERDICT_ARM)}


def _canaries(rows: list[dict]) -> dict:
    """For each canary file: the commits whose truth set holds it, and the ones among
    them where the verdict arm selected it."""
    found = {}
    for project, name in CANARIES:
        holds = [
            (row, path)
            for row in rows
            if row["project"] == project
            for path in row["truth"]
            if path.endswith(name)
        ]
        selected = sum(path in row["arms"][VERDICT_ARM]["selected"] for row, path in holds)
        found[f"{project}:{name}"] = {"in_truth": len(holds), "selected": selected}
    return found


def _by_share(rows: list[dict], tests: dict[str, set[str]]) -> dict[str, dict]:
    """The verdict arm's selections by the tenth of the commit's test files they
    hold ("0" is under a tenth, "10" the whole suite), each with its safety, so
    "narrow" and "near the whole suite" can be seen and not only named."""
    found: dict[str, list[dict]] = {str(tenth): [] for tenth in range(11)}
    for row in rows:
        chosen = _chosen(row, VERDICT_ARM, tests[row["project"]])
        total = row["total_tests"]
        tenth = 10 if chosen >= total else chosen * 10 // total
        found[str(tenth)].append(row)
    return {
        tenth: {"commits": len(held), **_safe_of(held, VERDICT_ARM)}
        for tenth, held in found.items()
    }


def _whole_suite_reasons(rows: list[dict]) -> dict[str, int]:
    """archy's own reason for selecting every test, counted over the selections."""
    counts: dict[str, int] = {}
    for row in rows:
        reason = row["diagnostics"].get("whole_suite_reason")
        if reason:
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def _reference_narrow(rows: list[dict], tests: dict[str, set[str]]) -> dict[str, dict]:
    """The commits with a truth set where the reference selected less than the whole
    suite, which carry all the evidence that its narrowing is safe: each with how
    many test files the reference and the verdict arm chose."""
    found = {}
    for row in rows:
        if row["truth"] and len(row["reference"]) < row["total_tests"]:
            found[key(row)] = {
                "reference": len(row["reference"]),
                "selected": _chosen(row, VERDICT_ARM, tests[row["project"]]),
                "test_files": row["total_tests"],
                "safe": is_safe(row["truth"], row["arms"][VERDICT_ARM]["selected"]),
            }
    return found


def _verdict(total: dict, answered: float, identities: int) -> dict:
    judged = total["with_truth"]
    rate = total["safe_with_truth"] / judged if judged else 0.0
    reading = _reading(rate, answered, judged)
    if identities > 1:
        reading = "inconclusive: rows from more than one archy"
    narrow = _narrow_reading(total["narrow_safe_with_truth"], total["narrow_with_truth"])
    if reading.startswith("inconclusive"):
        narrow = "not read: the run is inconclusive"
    return {
        "safe_rate": rate,
        "reading": reading,
        "narrow_reading": narrow,
        "claim": _claim(reading, narrow, judged - total["safe_with_truth"]),
        "consequence": _consequence(reading, narrow),
    }


def _identities(rows: list[dict]) -> list[dict]:
    """Each distinct archy the rows were measured with."""
    distinct = sorted({json.dumps(row["archy"], sort_keys=True) for row in rows})
    return [json.loads(identity) for identity in distinct]


def report(rows_by_project: dict[str, list[dict]], sample: dict[str, list[dict]]) -> dict:
    """The numbers the pre-registration names. `sample` is every sampled commit by
    project; `rows_by_project` holds the rows recorded as answered. An arm is judged
    on the commits it gave a selection for, and the verdict on the `unbounded` arm's.
    Refusals and crashes are counted and listed, and so is every sampled commit with
    no answer, whether it failed or was never reached."""
    recorded = _flat(rows_by_project)
    selected = [row for row in recorded if outcome(row) == "selection"]
    answered = {key(row) for row in recorded if outcome(row) != "failure"}
    sampled = {key(unit) for unit in _flat(sample)}
    identities = _identities(recorded)
    tests = {project: universe(project_units) for project, project_units in sample.items()}
    arms = {arm: _arm_report(rows_by_project, tests, arm) for arm in ARMS}
    share = len(answered) / max(len(sampled), 1)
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
        "reference_narrow": _reference_narrow(selected, tests),
        "by_share": _by_share(selected, tests),
        **_verdict(arms[VERDICT_ARM]["all"], share, len(identities)),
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


def _check_dataset() -> None:
    """Stop unless the dataset is the pinned commit, unedited, and gives the paper's
    row."""
    head = _must(git("-C", str(DATASET), "rev-parse", "HEAD")).strip()
    edited = _must(git("-C", str(DATASET), "status", "--porcelain")).strip()
    wrong = (head != DATASET_PIN, bool(edited), reference_table() != REFERENCE)
    if any(wrong):
        raise SystemExit("the dataset is not the pinned one, or does not give the paper's row")


def _measurable(identity: dict) -> dict:
    """Stop unless archy is a clean checkout of a commit on `origin/main`."""
    if identity["dirty"] or not identity["on_main"]:
        raise SystemExit(f"archy must be a clean checkout of a commit on origin/main: {identity}")
    return identity


def _done(ledger: Ledger, unit: dict, identity: dict) -> bool:
    """Whether the commit has an "ok" row. Stops the run if another archy measured
    it: the archy of the first recorded row is the one the sample is finished on."""
    row = ledger.get(key(unit))
    if row is not None and row["archy"] != identity:
        raise SystemExit(
            f"{key(unit)} was measured with another archy ({row['archy']}); run from that "
            "commit, or start again from empty ledgers and say so in the result"
        )
    return row is not None


def run(projects: list[str]) -> None:
    """Measure every sampled commit of `projects` that has no "ok" row. Exits 1
    when any commit is left with an error."""
    _check_dataset()
    identity = _measurable(archy_identity())
    errors = 0
    try:
        for project in projects:
            ledger = _ledger(project)
            for unit in units(project):
                if not _done(ledger, unit, identity):
                    errors += _record(ledger, unit, identity) == "error"
    except KeyboardInterrupt:
        print("interrupted; run the same command again to resume", file=sys.stderr)
        raise SystemExit(130) from None
    if errors:
        print(f"{errors} commits left with an error; run again to retry them", file=sys.stderr)
        raise SystemExit(1)


def _record(ledger: Ledger, unit: dict, identity: dict) -> str:
    """One ledger row for the commit, and its status. A selection, a refusal or a
    crash of archy is "ok" and so done; a failure in either arm, returned or raised,
    is an "error" row and is tried again. Stops the run, recording nothing, if the
    checkout archy runs from changed while the commit was measured."""
    try:
        row = measure(unit, identity)
        failed = any(outcome(row, arm) == "failure" for arm in ARMS)
        status = "error" if failed else "ok"
    except Exception as crash:  # one bad commit must not end the batch
        row = {"error": repr(crash)}
        status = "error"
    if archy_identity() != identity:
        raise SystemExit(f"archy changed under the run at {key(unit)}; it is not recorded")
    ledger.record(key(unit), row, status=status)
    print(f"{status} {key(unit)} {row.get('error', '')}".rstrip(), flush=True)
    return status


def _report_stage() -> None:
    _check_dataset()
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

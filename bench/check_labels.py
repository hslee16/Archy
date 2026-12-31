"""Does `archy check` agree with human labels on documented dependency rules? (#1265)

The rules are the Python ones a human reviewed in the replication package of
"Does the Agent's Map Match the Territory?" (arXiv 2611.29916): a sentence from a
project's agent context file, the commit to read the code at, and a label saying
whether the code broke the rule. Each sentence is translated to an `archy.yaml`
by a reader that does not see the label; this script checks that the translated
rule can fire (a canary import), runs `archy check`, and compares.

    uv run python bench/check_labels.py rules     # write the rule list from the package
    uv run python bench/check_labels.py run       # canary and check every rule
    uv run python bench/check_labels.py report

Pre-registered in docs/research/CHECK_LABELS_PREREG.md, which fixes the rules,
the translation procedure and the bars before `archy check` runs on any of them.

archy:owns        agrees, build_pilot, build_rules, canary, check, checkout, labels,
                  main, measure, package, report, rules, translations, verdict
archy:gates       non-zero exit (config:strip), non-zero exit (hardcoded)
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from _common import REPO_ROOT, git
from _supervise import Ledger, run_ledgered
from affected_recall import _archy, _measurable, _must, archy_identity

PACKAGE_URL = "https://github.com/bachan48/github-context-mining"
PACKAGE_PIN = "04b8605826f667b687e7019bc4d5324340313c15"
STATE = REPO_ROOT / "bench" / "cache" / "check_labels"
RULES = REPO_ROOT / "bench" / "check_labels_rules.json"
TRANSLATIONS = REPO_ROOT / "bench" / "check_labels_translations.json"

# The two sheets of human-reviewed rules, and what a label says about the code.
SHEETS = {
    "R3": "manual_review/R3_rules_broken_when_written.csv",
    "R4": "manual_review/R4_rules_that_held.csv",
}
BROKEN = ("CONFIRMED_BROKEN", "MISSED_VIOLATION")
HOLDS = ("HOLDS",)
SNAPSHOT = re.compile(r"/tree/([0-9a-f]{40})")
# Why a sentence has no translation.
SHAPES = ("external_submodule", "imported_name", "other")
# What `archy check` said of a translated rule, or why it said nothing.
VERDICTS = ("broken", "holds", "inexpressible", "dead", "unmeasured")

COVERED_AT_LEAST = 0.75
AGREE_AT_LEAST = 0.90
MIN_MEASURED = 15


# --- the package ---------------------------------------------------------------------


def package() -> Path:
    """The replication package at its pinned commit, cloned once and unedited."""
    where = STATE / "package"
    if not where.exists():
        where.parent.mkdir(parents=True, exist_ok=True)
        _must(git("clone", "--quiet", PACKAGE_URL, str(where)))
        _must(git("-C", str(where), "checkout", "--quiet", "--detach", PACKAGE_PIN))
    head = _must(git("-C", str(where), "rev-parse", "HEAD")).strip()
    edited = _must(git("-C", str(where), "status", "--porcelain")).strip()
    if head != PACKAGE_PIN or edited:
        raise SystemExit(f"{where} is not the package at {PACKAGE_PIN}, unedited")
    return where


def _table(where: Path, name: str) -> list[dict]:
    csv.field_size_limit(1 << 30)
    with (where / name).open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _python_repos(where: Path) -> set[str]:
    projects = _table(where, "data/processed/projects.csv")
    return {row["repo"] for row in projects if row["main_language"] == "Python"}


def _reviewed(where: Path) -> list[tuple[str, dict]]:
    """Every reviewed rule of a Python project, with the sheet it is on."""
    python = _python_repos(where)
    return [
        (sheet, row)
        for sheet, name in SHEETS.items()
        for row in _table(where, name)
        if row["repo"] in python
    ]


def _commit(sheet: str, row: dict, written: dict[str, str]) -> str:
    """Where the label was made: the commit the rule was written at for a rule that
    was broken then, the snapshot for a rule that held."""
    if sheet == "R3":
        return written[row["rule_id"]]
    found = SNAPSHOT.search(row["code_at_snapshot"])
    if found is None:
        raise SystemExit(f"{row['review_id']} names no snapshot commit")
    return found.group(1)


def build_rules(where: Path) -> list[dict]:
    """What a translator is given for each reviewed rule: no label, and none of the
    package's structured fields except `part`, the subject of a row whose sentence
    the package split over several rows."""
    all_rules = _table(where, "data/processed/dependency_rules.csv")
    written = {row["rule_id"]: row["written_commit"] for row in all_rules}
    reviewed = _reviewed(where)
    times = Counter((row["repo"], row["rule_text"]) for _, row in reviewed)
    return [
        {
            "id": row["review_id"],
            "sheet": sheet,
            "repo": row["repo"],
            "commit": _commit(sheet, row, written),
            "context_file": row["context_file"],
            "rule_text": row["rule_text"],
            "part": row["applies_to"] if times[(row["repo"], row["rule_text"])] > 1 else None,
        }
        for sheet, row in reviewed
    ]


def build_pilot(where: Path) -> list[dict]:
    """The Python rules nobody reviewed, in repositories that have no reviewed rule:
    the only rules `archy check` may be run on before the bars are fixed."""
    reviewed = {row["repo"] for _, row in _reviewed(where)}
    python = _python_repos(where) - reviewed
    return [
        {
            "id": f"P-{row['rule_id']}",
            "sheet": "pilot",
            "repo": row["repo"],
            "commit": row["written_commit"],
            "context_file": row["context_file"],
            "rule_text": row["rule_text"],
            "part": None,
        }
        for row in _table(where, "data/processed/dependency_rules.csv")
        if row["repo"] in python and row["language"] == "Python"
    ]


def labels(where: Path) -> dict[str, str]:
    """The human label of each reviewed rule. Read only to make the report."""
    return {row["review_id"]: row["final_label"] for _, row in _reviewed(where)}


def rules() -> dict[str, list[dict]]:
    return json.loads(RULES.read_text())


def translations() -> dict[str, dict]:
    return json.loads(TRANSLATIONS.read_text())


# --- one rule ------------------------------------------------------------------------


def _url(repo: str) -> str:
    return f"https://github.com/{repo}"


def checkout(rule: dict) -> Path:
    """The rule's repository at its commit, fetched once, with nothing left in it."""
    where = STATE / "repos" / f"{rule['repo'].replace('/', '__')}@{rule['commit'][:12]}"
    here = ("-C", str(where))
    if not where.exists():
        where.mkdir(parents=True)
        _must(git(*here, "init", "--quiet"))
        _must(git(*here, "fetch", "--quiet", "--depth", "1", _url(rule["repo"]), rule["commit"]))
        _must(git(*here, "checkout", "--quiet", "--detach", "FETCH_HEAD"))
    head = _must(git(*here, "rev-parse", "HEAD")).strip()
    if head != rule["commit"] or _must(git(*here, "status", "--porcelain")).strip():
        raise SystemExit(f"{where} is not {rule['repo']} at {rule['commit']}, unedited")
    return where


def _violation(found: dict) -> dict:
    kept = ("source", "target", "path", "lines")
    return {**{name: found[name] for name in kept}, "rule": found["rule"]["from"]}


def _read(done: subprocess.CompletedProcess[str]) -> dict:
    """What one `archy check --format json` said. Exit 0 and 1 are verdicts, 2 is a
    refusal with its reason, anything else is a crash."""
    if done.returncode in (0, 1):
        printed = json.loads(done.stdout)
        violations = [_violation(found) for found in printed["violations"]]
        return {"status": "ok", "passed": printed["passed"], "violations": violations}
    lines = [line for line in done.stderr.splitlines() if line.strip()]
    reason = next((line for line in lines if line.startswith("Error:")), "".join(lines[-1:]))
    return {"status": "refused" if done.returncode == 2 else "crashed", "reason": reason}


def check(root: Path, name: str, translation: dict) -> dict:
    """`archy check` on the translated rule, with the configuration kept outside the
    checkout so that the tree is the project's own."""
    config = STATE / "configs" / f"{name}.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(translation["config"])
    scan = str(root / translation["scan"])
    try:
        return _read(_archy("check", scan, "--config", str(config), "--format", "json"))
    except subprocess.TimeoutExpired:
        return {"status": "timed_out"}


def _pairs(done: dict) -> set[tuple[str, str]]:
    return {(found["source"], found["target"]) for found in done.get("violations", [])}


def canary(root: Path, name: str, translation: dict, before: dict) -> str:
    """Whether the translated rule can fire: one file with a deliberately violating
    import is added, `archy check` must report a violation it did not report
    before, and the file is removed. "fired" or "dead"."""
    planted = root / translation["canary"]["path"]
    if planted.exists():
        raise ValueError(f"the canary would overwrite {planted}")
    planted.parent.mkdir(parents=True, exist_ok=True)
    planted.write_text(translation["canary"]["source"])
    try:
        after = check(root, name, translation)
    finally:
        planted.unlink()
    return "fired" if _pairs(after) - _pairs(before) else "dead"


def measure(rule: dict, identity: dict) -> dict:
    """One rule's row: its translation's fate, the check on the project as it was,
    and whether the canary fired."""
    translation = translations()[rule["id"]]
    if translation["status"] == "inexpressible":
        if translation["shape"] not in SHAPES:
            raise ValueError(f"{rule['id']} has the shape {translation['shape']!r}")
        return {"archy": identity, "translated": False, "shape": translation["shape"]}
    root = checkout(rule)
    scan = check(root, rule["id"], translation)
    fired = canary(root, rule["id"], translation, scan)
    return {"archy": identity, "translated": True, "scan": scan, "canary": fired}


# --- reading the rows ----------------------------------------------------------------


def verdict(row: dict) -> str:
    """What archy said of the rule, the first that applies: no translation; a
    translation that cannot fire; a scan that gave no verdict; or the verdict."""
    if not row["translated"]:
        return "inexpressible"
    if row["scan"]["status"] != "ok":
        return "unmeasured"
    if row["canary"] != "fired":
        return "dead"
    return "broken" if row["scan"]["violations"] else "holds"


def agrees(label: str, said: str) -> bool | None:
    """Whether archy's verdict is the label's; None when either says nothing about
    the code."""
    if said not in ("broken", "holds") or label not in (*BROKEN, *HOLDS):
        return None
    return (said == "broken") == (label in BROKEN)


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _line(rule: dict, row: dict, label: str | None) -> dict:
    """One line of the report's table of rules. `by_use_only` marks a rule broken
    only by violations with no line: archy read each from a dotted use of a module
    (`pkg.sub.f()` after `import pkg.other`), where no import statement names it."""
    said = verdict(row)
    violations = row["scan"]["violations"] if said in ("broken", "holds") else []
    return {
        "id": rule["id"],
        "repo": rule["repo"],
        "label": label,
        "verdict": said,
        "shape": row.get("shape"),
        "agrees": None if label is None else agrees(label, said),
        "by_use_only": bool(violations) and not any(found["lines"] for found in violations),
        "violations": violations,
    }


def _coverage(lines: list[dict]) -> dict:
    """Of the rules whose label speaks about the code, how many got a verdict."""
    judged = [line for line in lines if line["label"] in (*BROKEN, *HOLDS)]
    covered = [line for line in judged if line["agrees"] is not None]
    share = _share(len(covered), len(judged))
    return {
        "judged": len(judged),
        "covered": len(covered),
        "share": share,
        "reading": "covers" if share is not None and share >= COVERED_AT_LEAST else "falls_short",
    }


def _ids(covered: list[dict], said: str) -> list[str]:
    """The rules whose verdict is `said` and is not the label's."""
    return sorted(line["id"] for line in covered if not line["agrees"] and line["verdict"] == said)


def _agreement(lines: list[dict]) -> dict:
    """Of the rules with a verdict and such a label, how many verdicts match it."""
    covered = [line for line in lines if line["agrees"] is not None]
    if len(covered) < MIN_MEASURED:
        return {"covered": len(covered), "reading": "inconclusive"}
    agreed = sum(line["agrees"] for line in covered)
    share = _share(agreed, len(covered))
    return {
        "covered": len(covered),
        "agreed": agreed,
        "share": share,
        "reading": "agrees" if share >= AGREE_AT_LEAST else "disagrees",
        "missed": _ids(covered, "holds"),
        "false_alarms": _ids(covered, "broken"),
    }


def report(listed: list[dict], rows: dict[str, dict], known: dict[str, str]) -> dict:
    """The numbers the pre-registration names, and every rule with its verdict.
    `known` is the human label of each reviewed rule; a pilot rule has none. The two
    readings are withheld until every listed rule has a row."""
    lines = [
        _line(rule, rows[rule["id"]], known.get(rule["id"]))
        for rule in listed
        if rule["id"] in rows
    ]
    complete = len(lines) == len(listed)
    withheld = {"reading": "withheld"}
    return {
        "listed": len(listed),
        "rows": len(lines),
        "complete": complete,
        "verdicts": dict(sorted(Counter(line["verdict"] for line in lines).items())),
        "shapes": dict(sorted(Counter(line["shape"] for line in lines if line["shape"]).items())),
        "coverage": _coverage(lines) if complete else withheld,
        "agreement": _agreement(lines) if complete else withheld,
        "broken_by_use_only": [line["id"] for line in lines if line["by_use_only"]],
        "rules": lines,
    }


# --- stages --------------------------------------------------------------------------


def _ledger() -> Ledger:
    return Ledger(STATE / "ledger.jsonl")


def _rules_stage(_group: str) -> None:
    where = package()
    listed = {"package": PACKAGE_PIN, "reviewed": build_rules(where), "pilot": build_pilot(where)}
    RULES.write_text(json.dumps(listed, indent=1) + "\n")
    print(f"{len(listed['reviewed'])} reviewed and {len(listed['pilot'])} pilot rules written")


def _run_stage(group: str) -> None:
    run_ledgered(
        rules()[group],
        _ledger(),
        key=lambda rule: rule["id"],
        measure=measure,
        identity=lambda: _measurable(archy_identity()),
    )


def _report_stage(group: str) -> None:
    ledger = _ledger()
    listed = rules()[group]
    rows = {rule["id"]: row for rule in listed if (row := ledger.get(rule["id"]))}
    known = labels(package()) if group == "reviewed" else {}
    print(json.dumps(report(listed, rows, known), indent=2, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["rules", "run", "report"])
    parser.add_argument("--group", choices=["reviewed", "pilot"], default="reviewed")
    args = parser.parse_args()
    {"rules": _rules_stage, "run": _run_stage, "report": _report_stage}[args.stage](args.group)


if __name__ == "__main__":
    main()

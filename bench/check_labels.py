"""Does `archy check` agree with human labels on documented dependency rules? (#1265)

The rules are the Python ones a human reviewed in the replication package of
"Does the Agent's Map Match the Territory?" (arXiv 2611.29916): a sentence from a
project's agent context file, the commit to read the code at, and a label saying
whether the code broke the rule. Each sentence is translated to an `archy.yaml`
by a reader that does not see the label; this script checks that the translated
rule can fire (a canary import), runs `archy check`, and compares.

    uv run python bench/check_labels.py rules     # write the rule list from the package
    uv run python bench/check_labels.py run       # check every rule and plant its canary
    uv run python bench/check_labels.py canary    # what the translator is told, and no more
    uv run python bench/check_labels.py report

Before the translations are frozen, `run --draft FILE` and `canary --draft FILE`
try a draft that is not committed: its rows go to a ledger of their own, and keep
only the line the translator is told, never what `archy check` found.

Pre-registered in docs/research/CHECK_LABELS_PREREG.md, which fixes the rules,
the translation procedure and the bars before `archy check` runs on any of them.

archy:owns        NotFetched, agrees, build_pilot, build_rules, canary, check,
                  checkout, digest, draft, frozen, labels, main, measure, package,
                  report, revised, rules, told, translations, unit, verdict
archy:gates       non-zero exit (hardcoded), non-zero exit (param:listed)
"""

from __future__ import annotations

import argparse
import csv
import functools
import hashlib
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from _common import REPO_ROOT, git
from _study import archy as _archy
from _study import archy_identity
from _study import measurable as _measurable
from _study import must as _must
from _supervise import Ledger, run_ledgered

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
RULED_OUT = "FALSE_MAPPING"
SNAPSHOT = re.compile(r"/tree/([0-9a-f]{40})")
# Why a sentence has no translation.
SHAPES = ("external_submodule", "imported_name", "other")
# What `archy check` said of a translated rule, or why it said nothing.
VERDICTS = ("broken", "holds", "inexpressible", "dead", "unmeasured")
# What a translated configuration may say. Any other key of `archy.yaml` can fail
# a check without a layer violation, which would read as a rule that holds.
CONFIG_KEYS = frozenset({"layers", "forbid", "exclude"})
# archy refuses a tree of more than 10,000 modules. The harness lifts that for
# every rule, so that the size of a project is not a verdict.
NO_SIZE_LIMIT = "max_modules: 0\n"

COVERED_AT_LEAST = 0.75
AGREE_AT_LEAST = 0.90
# Agreement is read only with this many held rules covered. Without it, saying
# "broken" of every rule could pass: 17 broken and 1 held covered is 94%.
HELD_COVERED_AT_LEAST = 4


class NotFetched(RuntimeError):
    """A repository or a commit that could not be fetched."""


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


def _entry(prefix: str, row: dict, commit: str, part: str | None) -> dict:
    """What a translator is given for one rule. The id is a hash of what the entry
    says, so that neither it nor the order of the list tells which sheet, and so
    which label, the rule has."""
    said = [row["repo"], row["context_file"], row["rule_text"], part or ""]
    digest = hashlib.sha256("\n".join(said).encode()).hexdigest()[:8]
    return {
        "id": f"{prefix}-{digest}",
        "repo": row["repo"],
        "commit": commit,
        "context_file": row["context_file"],
        "rule_text": row["rule_text"],
        "part": part,
    }


def _in_id_order(entries: list[tuple[dict, str]]) -> list[tuple[dict, str]]:
    ids = [entry["id"] for entry, _ in entries]
    if len(set(ids)) != len(ids):
        raise SystemExit("two rules of the package have the same sentence, file and part")
    return sorted(entries, key=lambda pair: pair[0]["id"])


def _labelled(where: Path) -> list[tuple[dict, str]]:
    """Each reviewed rule as the translator gets it, with its label beside it.
    `part` is the subject of a row whose sentence the package split over several."""
    all_rules = _table(where, "data/processed/dependency_rules.csv")
    written = {row["rule_id"]: row["written_commit"] for row in all_rules}
    reviewed = _reviewed(where)
    times = Counter((row["repo"], row["rule_text"]) for _, row in reviewed)
    return _in_id_order(
        [
            (
                _entry(
                    "R",
                    row,
                    _commit(sheet, row, written),
                    row["applies_to"] if times[(row["repo"], row["rule_text"])] > 1 else None,
                ),
                row["final_label"],
            )
            for sheet, row in reviewed
        ]
    )


def build_rules(where: Path) -> list[dict]:
    """What a translator is given for each reviewed rule: no label, no sheet, and
    none of the package's structured fields except `part`."""
    return [entry for entry, _ in _labelled(where)]


def build_pilot(where: Path) -> list[dict]:
    """The Python rules nobody reviewed, in repositories that have no reviewed rule:
    the only rules `archy check` may be run on before the bars are fixed."""
    reviewed = {row["repo"] for _, row in _reviewed(where)}
    python = _python_repos(where) - reviewed
    found = [
        (_entry("P", row, row["written_commit"], None), "")
        for row in _table(where, "data/processed/dependency_rules.csv")
        if row["repo"] in python and row["language"] == "Python"
    ]
    return [entry for entry, _ in _in_id_order(found)]


def labels(where: Path) -> dict[str, str]:
    """The human label of each reviewed rule. Read only to make the report."""
    return {entry["id"]: label for entry, label in _labelled(where)}


def rules() -> dict[str, list[dict]]:
    return json.loads(RULES.read_text())


def translations() -> dict[str, dict]:
    return json.loads(TRANSLATIONS.read_text())


# --- one rule ------------------------------------------------------------------------


def _valid(name: str, translation: dict) -> dict:
    """The translation, or an error that says what is wrong with it."""
    status = translation.get("status")
    if status == "translated":
        return _stated(name, translation)
    if status != "inexpressible":
        raise ValueError(f"{name} has the status {status!r}")
    if translation.get("shape") not in SHAPES:
        raise ValueError(f"{name} has the shape {translation.get('shape')!r}")
    return translation


def _stated(name: str, translation: dict) -> dict:
    """A translation that gives a configuration: only the keys allowed, a directory
    to scan and a canary."""
    extra = sorted(set(_config(name, translation)) - CONFIG_KEYS)
    if extra:
        raise ValueError(f"{name} sets {extra}; a translation may set {sorted(CONFIG_KEYS)}")
    if not isinstance(translation.get("scan"), str) or not _is_canary(translation.get("canary")):
        raise ValueError(f"{name} needs a `scan` and a `canary` with a `path` and a `source`")
    return translation


def _config(name: str, translation: dict) -> dict:
    text = translation.get("config")
    config = yaml.safe_load(text) if isinstance(text, str) else None
    if not isinstance(config, dict):
        raise ValueError(f"{name} has a `config` that is not a mapping in YAML")
    return config


def _is_canary(planted: object) -> bool:
    return isinstance(planted, dict) and all(
        isinstance(planted.get(part), str) for part in ("path", "source")
    )


def digest(translation: dict) -> str:
    """What a row is tied to: a translation that changes is measured again. Its
    `notes` are for a reader and are no part of it."""
    stated = {key: value for key, value in translation.items() if key != "notes"}
    return hashlib.sha256(json.dumps(stated, sort_keys=True).encode()).hexdigest()[:12]


def unit(rule: dict) -> str:
    """The ledger key of a rule under its translation as it now stands."""
    return f"{rule['id']}@{digest(translations()[rule['id']])}"


def _url(repo: str) -> str:
    return f"https://github.com/{repo}"


def _fetched(rule: dict, where: Path) -> None:
    """A shallow clone of the one commit; nothing is left behind when it fails."""
    here = ("-C", str(where))
    where.mkdir(parents=True)
    steps = (
        ("init", "--quiet"),
        ("fetch", "--quiet", "--depth", "1", _url(rule["repo"]), rule["commit"]),
        ("checkout", "--quiet", "--detach", "FETCH_HEAD"),
    )
    for step in steps:
        done = git(*here, *step)
        if done.returncode != 0:
            shutil.rmtree(where)
            why = done.stderr.strip()[-300:]
            raise NotFetched(f"{rule['repo']} at {rule['commit']} was not fetched: {why}")


def checkout(rule: dict) -> Path:
    """The rule's repository at its commit, fetched once, with nothing left in it."""
    where = STATE / "repos" / f"{rule['repo'].replace('/', '__')}@{rule['commit'][:12]}"
    if not where.exists():
        _fetched(rule, where)
    here = ("-C", str(where))
    head = _must(git(*here, "rev-parse", "HEAD")).strip()
    left = _must(git(*here, "status", "--porcelain", "--ignored")).strip()
    if head != rule["commit"] or left:
        raise RuntimeError(f"{where} is not {rule['repo']} at {rule['commit']}, unedited")
    return where


def _violation(found: dict) -> dict:
    kept = ("source", "target", "path", "lines")
    return {**{name: found[name] for name in kept}, "rule": found["rule"]["from"]}


def _reason(stderr: str) -> str:
    lines = [line for line in stderr.splitlines() if line.strip()]
    return next((line for line in lines if line.startswith("Error:")), "".join(lines[-1:]))


def _verdict_of(printed: dict) -> dict:
    """What a finished `archy check` printed, kept for the row."""
    violations = [_violation(found) for found in printed["violations"]]
    if not printed["passed"] and not violations:
        return {"status": "failed_without_violation", "reason": "exit 1 and no layer violation"}
    return {
        "status": "ok",
        "passed": printed["passed"],
        "violations": violations,
        "empty_layers": printed["coverage"]["empty_layers"],
        "unparsed_files": len(printed["unparsed_files"]),
    }


def _read(done: subprocess.CompletedProcess[str]) -> dict:
    """What one `archy check --format json` said. Exit 0 and 1 are verdicts when
    they print one, 2 is a refusal with its reason, anything else is a crash."""
    if done.returncode == 2:
        return {"status": "refused", "reason": _reason(done.stderr)}
    try:
        printed = json.loads(done.stdout) if done.returncode in (0, 1) else None
    except json.JSONDecodeError:
        printed = None
    if printed is None:
        return {"status": "crashed", "reason": _reason(done.stderr)}
    return _verdict_of(printed)


def check(root: Path, name: str, translation: dict) -> dict:
    """`archy check` on the translated rule, with the configuration kept outside the
    checkout so that the tree is the project's own."""
    config = STATE / "configs" / f"{name}.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(translation["config"].rstrip("\n") + "\n" + NO_SIZE_LIMIT)
    scan = str(root / translation["scan"])
    try:
        return _read(_archy("check", scan, "--config", str(config), "--format", "json"))
    except subprocess.TimeoutExpired:
        return {"status": "timed_out", "reason": "archy check passed its time limit"}


def _planted(root: Path, translation: dict) -> tuple[Path, list[Path]]:
    """Where the canary file goes, and the directories that must be made for it."""
    planted = root / translation["canary"]["path"]
    if planted.exists():
        raise ValueError(f"the canary would overwrite {planted}")
    made = [folder for folder in planted.parents if root in folder.parents and not folder.exists()]
    return planted, made


def canary(root: Path, name: str, translation: dict) -> dict:
    """Whether the translated rule can fire: one file with a deliberately violating
    import is added, `archy check` must report a violation in that file, and the
    file is removed with every directory made for it. "fired", "dead", or
    "unmeasured" with the reason when the check with the file in place gave no
    verdict."""
    planted, made = _planted(root, translation)
    inside = planted.relative_to(root / translation["scan"]).as_posix()
    planted.parent.mkdir(parents=True, exist_ok=True)
    planted.write_text(translation["canary"]["source"])
    try:
        after = check(root, name, translation)
    finally:
        planted.unlink()
        for folder in made:
            folder.rmdir()
    if after["status"] != "ok":
        return {"canary": "unmeasured", "canary_reason": f"{after['status']}: {after['reason']}"}
    fired = any(found["path"] == inside for found in after["violations"])
    return {"canary": "fired" if fired else "dead"}


def measure(rule: dict, identity: dict, *, give_up: bool = False) -> dict:
    """One rule's row: its translation's fate, the check on the project as it was,
    and whether the canary fired. With `give_up`, a repository or commit that
    cannot be fetched is a row of its own and not an error to try again."""
    translation = _valid(rule["id"], translations()[rule["id"]])
    row = {"archy": identity, "translation": digest(translation)}
    if translation["status"] == "inexpressible":
        return {**row, "translated": False, "shape": translation["shape"]}
    try:
        root = checkout(rule)
    except NotFetched as gone:
        if not give_up:
            raise
        scan = {"status": "unavailable", "reason": str(gone)}
        return {**row, "translated": True, "scan": scan, "canary": "unmeasured"}
    scan = check(root, rule["id"], translation)
    return {**row, "translated": True, "scan": scan, **canary(root, rule["id"], translation)}


# --- reading the rows ----------------------------------------------------------------


def verdict(row: dict) -> str:
    """What archy said of the rule, the first that applies: no translation; a scan
    or a canary that gave no verdict; a translation that cannot fire; or the
    verdict."""
    if not row["translated"]:
        return "inexpressible"
    if row["scan"]["status"] != "ok" or row["canary"] == "unmeasured":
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
    (`pkg.sub.f()` after `import pkg.other`), where no import statement names it.
    `suspect` marks a verdict from a scan with an empty layer or an unparsed file."""
    said = verdict(row)
    scan = row["scan"] if said in ("broken", "holds") else {}
    violations = scan.get("violations", [])
    return {
        "id": rule["id"],
        "repo": rule["repo"],
        "label": label,
        "verdict": said,
        "shape": row.get("shape"),
        "agrees": None if label is None else agrees(label, said),
        "by_use_only": bool(violations) and not any(found["lines"] for found in violations),
        "suspect": bool(scan.get("empty_layers") or scan.get("unparsed_files")),
        "violations": violations,
    }


def _coverage(lines: list[dict]) -> dict:
    """Of the rules whose label speaks about the code, how many got a verdict, and
    what the others got."""
    judged = [line for line in lines if line["label"] in (*BROKEN, *HOLDS)]
    covered = [line for line in judged if line["agrees"] is not None]
    share = _share(len(covered), len(judged))
    lost = Counter(line["verdict"] for line in judged if line["agrees"] is None)
    return {
        "judged": len(judged),
        "covered": len(covered),
        "share": share,
        "not_covered": dict(sorted(lost.items())),
        "reading": "covers" if share is not None and share >= COVERED_AT_LEAST else "falls_short",
    }


def _ids(covered: list[dict], said: str) -> list[str]:
    """The rules whose verdict is `said` and is not the label's."""
    return sorted(line["id"] for line in covered if not line["agrees"] and line["verdict"] == said)


def _tally(covered: list[dict]) -> dict:
    return {"covered": len(covered), "agreed": sum(line["agrees"] for line in covered)}


def _agreement(lines: list[dict], coverage: dict) -> dict:
    """Of the rules with a verdict and such a label, how many verdicts match it.
    Not read when coverage falls short: the figure would be about the rules archy
    happened to be able to state. Not read with too few held rules covered either.
    `always_broken` is what saying "broken" of every covered rule would score."""
    covered = [line for line in lines if line["agrees"] is not None]
    held = [line for line in covered if line["label"] in HOLDS]
    if coverage["reading"] != "covers":
        return {"covered": len(covered), "reading": "not_read", "why": "coverage"}
    if len(held) < HELD_COVERED_AT_LEAST:
        return {"covered": len(covered), "reading": "not_read", "why": "held_rules"}
    counted = _tally(covered)
    share = _share(counted["agreed"], counted["covered"])
    return {
        **counted,
        "share": share,
        "reading": "agrees" if share is not None and share >= AGREE_AT_LEAST else "disagrees",
        "always_broken": _share(len(covered) - len(held), len(covered)),
        "labelled_broken": _tally([line for line in covered if line["label"] in BROKEN]),
        "labelled_held": _tally(held),
        "missed": _ids(covered, "holds"),
        "false_alarms": _ids(covered, "broken"),
    }


def _by_repo(lines: list[dict]) -> dict[str, dict]:
    """The judged rules of each repository: the 24 are not 24 independent units."""
    found: dict[str, dict] = {}
    for line in lines:
        if line["label"] in (*BROKEN, *HOLDS):
            counted = found.setdefault(line["repo"], {"judged": 0, "covered": 0, "agreed": 0})
            counted["judged"] += 1
            counted["covered"] += line["agrees"] is not None
            counted["agreed"] += bool(line["agrees"])
    return dict(sorted(found.items()))


def _named(lines: list[dict]) -> dict[str, list[str]]:
    """The rules a reader must look at before believing a number."""
    ruled_out = [line for line in lines if line["label"] == RULED_OUT]
    return {
        "broken_by_use_only": [line["id"] for line in lines if line["by_use_only"]],
        "suspect": [line["id"] for line in lines if line["suspect"]],
        "ruled_out_and_broken": [line["id"] for line in ruled_out if line["verdict"] == "broken"],
    }


def _identities(rows: dict[str, dict]) -> list[dict]:
    found: list[dict] = []
    for row in rows.values():
        if row["archy"] not in found:
            found.append(row["archy"])
    return found


def _readings(lines: list[dict]) -> dict:
    coverage = _coverage(lines)
    return {
        "coverage": coverage,
        "agreement": _agreement(lines, coverage),
        "by_repo": _by_repo(lines),
        **_named(lines),
        "rules": lines,
    }


def report(listed: list[dict], rows: dict[str, dict], known: dict[str, str]) -> dict:
    """The numbers the pre-registration names, and every rule with its verdict.
    `rows` is by rule id and `known` is the human label of each reviewed rule; a
    pilot rule has none. Until every listed rule has a row, and while the rows come
    from more than one archy, only the counts are given: no reading, and no rule
    beside its label."""
    lines = [
        _line(rule, rows[rule["id"]], known.get(rule["id"]))
        for rule in listed
        if rule["id"] in rows
    ]
    complete = len(lines) == len(listed)
    builds = _identities(rows)
    return {
        "listed": len(listed),
        "rows": len(lines),
        "complete": complete,
        "package": PACKAGE_PIN,
        "archy": builds,
        "translations": {name: row["translation"] for name, row in sorted(rows.items())},
        "verdicts": dict(sorted(Counter(line["verdict"] for line in lines).items())),
        "shapes": dict(sorted(Counter(line["shape"] for line in lines if line["shape"]).items())),
        **(_readings(lines) if complete and len(builds) == 1 else {"reading": "withheld"}),
    }


def told(listed: list[dict], rows: dict[str, dict]) -> list[str]:
    """What the translator is told of each rule that has a row, for the one retry:
    whether its canary fired, and archy's refusal line when a check gave no
    verdict. Nothing of what `archy check` found in the project."""
    return [f"{rule['id']} {_told(rows[rule['id']])}" for rule in listed if rule["id"] in rows]


def _told(row: dict) -> str:
    if "told" in row:
        return row["told"]
    if not row["translated"]:
        return "inexpressible"
    if row["scan"]["status"] != "ok":
        return f"unmeasured {row['scan']['status']}: {row['scan']['reason']}"
    if row["canary"] == "unmeasured":
        return f"unmeasured {row['canary_reason']}"
    return row["canary"]


def draft(rule: dict, identity: dict, *, give_up: bool = False) -> dict:
    """A draft translation's row: what the translator is told of it, and nothing
    that `archy check` found in the project."""
    row = measure(rule, identity, give_up=give_up)
    return {"archy": identity, "translation": row["translation"], "told": _told(row)}


def revised(listed: list[dict], drafts: list[dict]) -> dict[str, list[str]]:
    """Every rule whose draft changed, with what the translator was told of each
    draft in the order they ran. The procedure allows one change, and only to a
    rule that was dead or unmeasured."""
    ids = {rule["id"] for rule in listed}
    seen: dict[str, dict[str, str]] = {}
    for row in drafts:
        name, _, version = row["key"].partition("@")
        if name in ids:
            seen.setdefault(name, {}).setdefault(version, row["told"])
    return {name: list(said.values()) for name, said in sorted(seen.items()) if len(said) > 1}


def _versions(listed: list[dict], rows: list[dict]) -> dict[str, list[str]]:
    """The translations each listed rule has a finished row under, in the order
    they first ran."""
    found: dict[str, list[str]] = {rule["id"]: [] for rule in listed}
    for row in rows:
        name, _, version = row["key"].partition("@")
        if name in found and version not in found[name]:
            found[name].append(version)
    return found


def frozen(listed: list[dict], drafts: list[dict], results: list[dict]) -> dict[str, list[str]]:
    """Where the committed translations depart from the procedure: a rule whose
    committed translation is not its last draft (or that had no draft), and a rule
    the result ledger holds under more than one translation, which is a committed
    file that changed after it was measured."""
    said = translations()
    last = {name: (seen[-1] if seen else None) for name, seen in _versions(listed, drafts).items()}
    return {
        "not_the_last_draft": sorted(
            name for name, version in last.items() if name in said and digest(said[name]) != version
        ),
        "measured_under_two": sorted(
            name for name, seen in _versions(listed, results).items() if len(seen) > 1
        ),
    }


# --- stages --------------------------------------------------------------------------


def _ledger(drafting: bool = False) -> Ledger:
    return Ledger(STATE / ("drafts.jsonl" if drafting else "ledger.jsonl"))


# What a draft row says made it. A draft is not a result, so the two draft runs
# need not come from one archy, and the run does not stop when it changed.
DRAFT = {"draft": True}


def _finished(drafting: bool) -> list[dict]:
    """Every finished row of a ledger, in the order they were written."""
    path = _ledger(drafting).path
    lines = path.read_text().splitlines() if path.exists() else []
    rows = [json.loads(line) for line in lines if line.strip()]
    return [row for row in rows if row.get("status") == "ok"]


def _drafting(args: argparse.Namespace) -> bool:
    """Whether this run tries a draft; if so, translations are read from it."""
    global TRANSLATIONS
    if args.draft is None:
        return False
    TRANSLATIONS = Path(args.draft)
    return True


def _rows(listed: list[dict], drafting: bool = False) -> dict[str, dict]:
    """The row of each listed rule under its translation as it now stands."""
    ledger = _ledger(drafting)
    stated = [rule for rule in listed if rule["id"] in translations()]
    return {rule["id"]: row for rule in stated if (row := ledger.get(unit(rule)))}


def _translated(listed: list[dict]) -> list[dict]:
    """The listed rules, or a refusal that names those with no translation."""
    missing = sorted({rule["id"] for rule in listed} - set(translations()))
    if missing:
        raise SystemExit(f"{TRANSLATIONS} has no translation of {', '.join(missing)}")
    return listed


def _rules_stage(_args: argparse.Namespace) -> None:
    where = package()
    listed = {"package": PACKAGE_PIN, "reviewed": build_rules(where), "pilot": build_pilot(where)}
    RULES.write_text(json.dumps(listed, indent=1) + "\n")
    print(f"{len(listed['reviewed'])} reviewed and {len(listed['pilot'])} pilot rules written")


def _run_stage(args: argparse.Namespace) -> None:
    """The result is measured from the committed translations by a clean archy on
    `origin/main`. A draft is not a result, so it may run from any checkout."""
    drafting = _drafting(args)
    run_ledgered(
        _translated(rules()[args.group]),
        _ledger(drafting),
        key=unit,
        measure=functools.partial(draft if drafting else measure, give_up=args.give_up_on_fetch),
        identity=(lambda: DRAFT) if drafting else lambda: _measurable(archy_identity()),
    )


def _canary_stage(args: argparse.Namespace) -> None:
    drafting = _drafting(args)
    listed = _translated(rules()[args.group])
    print("\n".join(told(listed, _rows(listed, drafting))))


def _labels_of(listed: list[dict]) -> dict[str, str]:
    """The label of every reviewed rule, or a refusal: a list that is not the
    package's, or a rule with no label, would change what the shares are out of."""
    where = package()
    known = labels(where)
    if listed != build_rules(where) or {rule["id"] for rule in listed} - set(known):
        raise SystemExit("the reviewed rules are not the package's, each with its label")
    return known


def _report_stage(args: argparse.Namespace) -> None:
    listed = rules()[args.group]
    known = _labels_of(listed) if args.group == "reviewed" else {}
    said = report(listed, _rows(listed), known)
    drafts = _finished(drafting=True)
    said["revised"] = revised(listed, drafts)
    said["frozen"] = frozen(listed, drafts, _finished(drafting=False))
    print(json.dumps(said, indent=2, sort_keys=True))


STAGES = {
    "rules": _rules_stage,
    "run": _run_stage,
    "canary": _canary_stage,
    "report": _report_stage,
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=sorted(STAGES))
    parser.add_argument("--group", choices=["reviewed", "pilot"], default="reviewed")
    parser.add_argument(
        "--give-up-on-fetch",
        action="store_true",
        help="record a repository or commit that cannot be fetched as unmeasured",
    )
    parser.add_argument(
        "--draft",
        metavar="FILE",
        help="with `run` or `canary`: try the translations of FILE, which is not committed",
    )
    args = parser.parse_args()
    if args.draft is not None and args.stage not in ("run", "canary"):
        parser.error("--draft goes with `run` or `canary`")
    STAGES[args.stage](args)


if __name__ == "__main__":
    main()

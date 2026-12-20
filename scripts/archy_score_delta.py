"""Post archy's score change for a pull request as ONE sticky comment (#604).

Compares two `archy score --format json` runs, the base commit and the PR head,
renders the overall and per-axis change as Markdown, and upserts it as a single
comment keyed by a hidden marker, so a PR carries one comment that is updated in
place rather than one per push. Standard library only, so it runs under
`uv run --no-project`.

It reports and never gates: a drop past the tolerance is flagged in the text, not
turned into a failure. Where a comment cannot be written (a fork PR's token is
read-only) the same Markdown goes to the job summary instead, so the number is
still visible. Both runs must be scored by the SAME archy, or the delta measures
the scorer and not the code; the workflow scores both with the checkout's own.

A fork PR's job token cannot write, so the comment is posted from a second,
trusted workflow (`score-comment.yml`, on `workflow_run`) that never runs PR code.
The scoring job hands it the two score files as an artifact. Everything in that
artifact is untrusted: it is read as numbers only, size-capped, and the PR it is
posted on is looked up from the run's head branch and SHA, never named by the
artifact.

Usage:
    python archy_score_delta.py BASE.json HEAD.json BASE_SHA --pr 123
    python archy_score_delta.py BASE.json HEAD.json BASE_SHA --head OWNER:BRANCH --head-sha SHA

A second, optional block reports smells in the files the PR changed (#1119), from two
`archy health --format json` runs (head with `--since BASE`, and the base on the same
files). It is a count of findings, never a score: `archy health` has no validated 1 to 10
number. Both files are untrusted: every field is type-checked, text is sanitized and
size-capped, and a finding is rebuilt from its fields rather than echoed.

archy:owns        Client, Unavailable, find_comment, find_pr, load, load_health, main,
                  render, render_smells, upsert
archy:mirrored-by Client also in scripts.archy_history
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

MARKER = "<!-- archy-score-delta -->"
BOT = "github-actions[bot]"
AXES = ("modularity", "acyclicity", "depth", "equality", "complexity")
# Below this absolute overall change the score counts as unchanged: it is noise.
NOISE = 0.0005
# A drop past this is flagged as a regression. Mirrors `archy score --strict`'s
# default tolerance, so the comment and the gate agree on what counts.
TOLERANCE = 0.02
API_DEFAULT = "https://api.github.com"
NO_CHANGE = "\N{HEAVY MINUS SIGN}"
# A real score file is a few hundred bytes; anything near this is not one.
MAX_SCORE_BYTES = 1_000_000
# A health report lists every finding in the changed files, so it can be larger.
MAX_HEALTH_BYTES = 5_000_000
# Findings listed in the comment; the rest are counted, never silently dropped.
MAX_LISTED = 20
MAX_TEXT = 120


def load(path: str) -> dict[str, object] | None:
    """The score JSON, or None for a missing, malformed, or failed run (`{}`)."""
    try:
        if Path(path).stat().st_size > MAX_SCORE_BYTES:
            return None
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("overall"), float | int):
        return data
    return None


def _components(score: dict[str, object]) -> dict[str, float]:
    raw = score.get("components")
    if not isinstance(raw, dict):
        return {}
    return {k: float(v) for k, v in raw.items() if isinstance(v, float | int)}


def _overall(score: dict[str, object]) -> float:
    value = score["overall"]
    return float(value) if isinstance(value, float | int) else 0.0


def _delta(d: float) -> str:
    return f"+{d:.4f}" if d > 0 else f"{d:.4f}"


def _arrow(d: float) -> str:
    if abs(d) < NOISE:
        return NO_CHANGE
    return "🔺" if d > 0 else "🔻"


def _verdict(d: float) -> str:
    if d <= -TOLERANCE:
        return f"🔴 **regression** (drop of {TOLERANCE:g} or more)"
    if d < -NOISE:
        return "⚠️ slight drop"
    if d > NOISE:
        return "✅ improved"
    return f"{NO_CHANGE} no change"


def render(base: dict[str, object] | None, head: dict[str, object] | None, base_sha: str) -> str:
    """The comment body. Says so, in words, when a number could not be computed."""
    lines = [MARKER, "## 🏛️ Architecture score (archy)", ""]
    if head is None:
        lines.append("⚠️ Could not score this PR's head (the archy run failed). See the job log.")
        return "\n".join(lines) + "\n"
    head_overall = _overall(head)
    head_axes = _components(head)
    if base is None:
        lines += [
            f"**Overall: {head_overall:.4f}** (no comparable score on base `{base_sha}`)",
            "",
            "| Axis | this PR |",
            "|------|--------:|",
        ]
        lines += [f"| {a} | {head_axes[a]:.4f} |" for a in AXES if a in head_axes]
        return "\n".join(lines) + "\n"
    base_overall = _overall(base)
    base_axes = _components(base)
    change = head_overall - base_overall
    lines += [
        f"**Overall: {base_overall:.4f} → {head_overall:.4f} ({_delta(change)})** "
        f"{_verdict(change)}",
        "",
        f"| Axis | base (`{base_sha}`) | this PR | Δ |",
        "|------|--------:|--------:|--------:|",
    ]
    for axis in AXES:
        if axis not in base_axes or axis not in head_axes:
            lines.append(f"| {axis} | n/a | n/a | n/a |")
            continue
        d = head_axes[axis] - base_axes[axis]
        lines.append(
            f"| {axis} | {base_axes[axis]:.4f} | {head_axes[axis]:.4f} | {_arrow(d)} {_delta(d)} |"
        )
    lines += [
        "",
        "_Both scored by this PR's archy, so the delta is the code and not the scorer. "
        f"Non-blocking; a drop of {TOLERANCE:g} or more overall is flagged. Higher is better._",
    ]
    return "\n".join(lines) + "\n"


Finding = tuple[str, str, str]  # (path, function, smell): a finding's identity


def _text(value: object) -> str:
    """Untrusted text made safe to put in a comment: one line, no backticks, capped."""
    cleaned = re.sub(r"[`\r\n\t]+", " ", str(value)).strip()
    return cleaned[:MAX_TEXT]


def _checked_finding(raw: object) -> dict[str, object] | None:
    """One finding rebuilt from checked fields, or None if any field has the wrong type."""
    if not isinstance(raw, dict):
        return None
    fields = (raw.get("path"), raw.get("function"), raw.get("smell"), raw.get("unit"))
    numbers = (raw.get("line"), raw.get("value"), raw.get("threshold"))
    if not all(isinstance(f, str) for f in fields):
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in numbers):
        return None
    return {
        "path": _text(raw["path"]),
        "function": _text(raw["function"]),
        "smell": _text(raw["smell"]),
        "unit": _text(raw["unit"]),
        "line": raw["line"],
        "value": raw["value"],
        "threshold": raw["threshold"],
    }


def _checked_findings(entries: object) -> list[dict[str, object]] | None:
    """Every finding in a list rebuilt by `_checked_finding`, or None if one fails."""
    if not isinstance(entries, list):
        return None
    checked: list[dict[str, object]] = []
    for raw in entries:
        entry = _checked_finding(raw)
        if entry is None:
            return None
        checked.append(entry)
    return checked


def load_health(path: str) -> dict[str, object] | None:
    """A health report, or None for a missing, oversized, malformed or failed run (`{}`).

    Every visible or suppressed finding is rebuilt as
    `{path, line, function, smell, value, threshold, unit}` with each field checked,
    so nothing the PR's code wrote is passed on unchecked. Older reports without
    `suppressed` load as having no suppressed findings.
    """
    try:
        if Path(path).stat().st_size > MAX_HEALTH_BYTES:
            return None
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("findings"), list):
        return None
    checked: dict[str, list[dict[str, object]]] = {}
    for name in ("findings", "suppressed"):
        entries = _checked_findings(data.get(name, []))
        if entries is None:
            return None
        checked[name] = entries
    files = data.get("files")
    skipped = data.get("skipped")
    removed = data.get("since_removed")
    raw_loosened = data.get("loosened", [])
    if not isinstance(raw_loosened, list) or not all(
        isinstance(rule, str) for rule in raw_loosened
    ):
        return None
    return {
        "findings": checked["findings"],
        "suppressed": checked["suppressed"],
        "files_scanned": len(files) if isinstance(files, list) else 0,
        "skipped": len(skipped) if isinstance(skipped, list) else 0,
        "removed": len(removed) if isinstance(removed, list) else 0,
        "loosened": [_text(rule) for rule in raw_loosened],
    }


def _identity(f: dict[str, object]) -> Finding:
    return (str(f["path"]), str(f["function"]), str(f["smell"]))


def _finding_line(f: dict[str, object]) -> str:
    return (
        f"- `{f['path']}:{f['line']}` `{f['function']}`: {f['smell']} "
        f"({f['value']} {f['unit']}, flagged at {f['threshold']} or more)"
    )


def _listed(heading: str, items: list[dict[str, object]]) -> list[str]:
    if not items:
        return []
    shown = sorted(items, key=lambda f: (str(f["path"]), int(str(f["line"]))))[:MAX_LISTED]
    lines = ["", f"**{heading} ({len(items)}):**", *(_finding_line(f) for f in shown)]
    if len(items) > len(shown):
        lines.append(f"- ... and {len(items) - len(shown)} more not shown")
    return lines


def _loosened_by(finding: dict[str, object], rules: list[str]) -> bool:
    """Whether a new loosening on the head side affects this finding's smell."""
    prefix = f"{finding['smell']}: "
    return any(prefix in rule for rule in rules)


def _listed_loosenings(rules: list[str]) -> list[str]:
    if not rules:
        return []
    shown = rules[:MAX_LISTED]
    lines = ["", f"**Loosened thresholds ({len(rules)}):**", *(f"- {rule}" for rule in shown)]
    if len(rules) > len(shown):
        lines.append(f"- ... and {len(rules) - len(shown)} more not shown")
    return lines


def render_smells(base: dict[str, object] | None, head: dict[str, object] | None) -> str:
    """The smells block, or "" when no health file was handed over at all.

    Says in words when a number could not be computed or when nothing was in scope: an
    empty block must never read as a clean result.
    """
    if head is None and base is None:
        return ""
    lines = ["", "### Smells in changed files (archy health)", ""]
    if head is None:
        lines.append("⚠️ Could not run `archy health` on this PR's head. See the job log.")
        return "\n".join(lines) + "\n"
    findings = head["findings"]
    suppressed = head["suppressed"]
    assert isinstance(findings, list)
    assert isinstance(suppressed, list)
    scanned = int(str(head["files_scanned"]))
    if scanned == 0:
        lines.append(
            "No Python file in scope changed in this PR, so there is nothing to compare. "
            "That says nothing about the rest of the project."
        )
        return "\n".join(lines) + "\n"
    if base is None:
        lines.append(
            f"**{len(findings)} finding(s)** in {scanned} changed file(s) "
            "(no comparable report on the base)."
        )
        lines += _listed("Findings", findings)
        lines += _listed("Suppressed by `# archy: disable`", suppressed)
        return "\n".join(lines) + "\n"
    base_findings = base["findings"]
    base_suppressed = base["suppressed"]
    assert isinstance(base_findings, list)
    assert isinstance(base_suppressed, list)
    base_ids = {_identity(f) for f in base_findings}
    head_ids = {_identity(f) for f in findings}
    base_suppressed_ids = {_identity(f) for f in base_suppressed}
    head_suppressed_ids = {_identity(f) for f in suppressed}
    base_loosened = base.get("loosened", [])
    head_loosened = head.get("loosened", [])
    assert isinstance(base_loosened, list)
    assert isinstance(head_loosened, list)
    newly_loosened = [rule for rule in head_loosened if rule not in base_loosened]
    new = [f for f in findings if _identity(f) not in base_ids]
    fixed = [
        f
        for f in base_findings
        if _identity(f) not in head_ids
        and _identity(f) not in head_suppressed_ids
        and not _loosened_by(f, newly_loosened)
    ]
    newly_suppressed = [f for f in suppressed if _identity(f) not in base_suppressed_ids]
    change = len(findings) - len(base_findings)
    lines.append(
        f"**Findings: {len(base_findings)} → {len(findings)} ({change:+d})** "
        f"in {scanned} changed file(s)"
    )
    lines += _listed("New", new)
    lines += _listed("Fixed", fixed)
    lines += _listed("Newly suppressed by `# archy: disable`", newly_suppressed)
    lines += _listed_loosenings(newly_loosened)
    notes = [
        "Counts only the files this PR changed, by (file, function, smell). A moved or "
        "renamed function shows as one fixed and one new finding.",
        "Complex Method is not reported (it did not reproduce CodeScene's count, #870), "
        "so its absence is not a clean result.",
        "Non-blocking.",
    ]
    if int(str(head["skipped"])):
        notes.insert(1, f"{head['skipped']} file(s) could not be parsed and are left out.")
    lines += ["", "_" + " ".join(notes) + "_"]
    return "\n".join(lines) + "\n"


class Unavailable(Exception):
    """The comment could not be written (read-only token, no PR, network)."""


class Client:
    def __init__(self, api: str, repo: str, token: str) -> None:
        self.api = api.rstrip("/")
        self.repo = repo
        self.token = token

    def request(
        self, method: str, path: str, body: dict[str, str] | None = None
    ) -> tuple[int, object]:
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "User-Agent": "archy-score-delta",
        }
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"{self.api}/repos/{self.repo}/{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            return exc.code, None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise Unavailable(f"could not reach {self.api}: {exc}") from exc


def find_comment(client: Client, pr: int) -> int | None:
    """The id of OUR marker comment. Authorship is checked, so a comment from anyone
    else that merely contains the marker can neither be edited nor hide ours."""
    page = 1
    while True:
        status, payload = client.request("GET", f"issues/{pr}/comments?per_page=100&page={page}")
        if status != 200 or not isinstance(payload, list):
            raise Unavailable(f"listing PR comments failed: HTTP {status}")
        for comment in payload:
            user = comment.get("user") if isinstance(comment, dict) else None
            if (
                isinstance(comment, dict)
                and isinstance(user, dict)
                and user.get("login") == BOT
                and MARKER in str(comment.get("body", ""))
            ):
                return int(comment["id"])
        if len(payload) < 100:
            return None
        page += 1


def find_pr(client: Client, head: str, head_sha: str) -> int | None:
    """The open PR whose head is `head` (`OWNER:BRANCH`) at exactly `head_sha`.

    Looked up rather than read from the artifact, so a PR cannot point the comment
    at someone else's. A newer push to the branch has a different head SHA, so a
    stale run finds nothing and posts nothing."""
    status, payload = client.request("GET", f"pulls?state=open&per_page=100&head={head}")
    if status != 200 or not isinstance(payload, list):
        raise Unavailable(f"looking up the PR failed: HTTP {status}")
    for pr in payload:
        pr_head = pr.get("head") if isinstance(pr, dict) else None
        if isinstance(pr_head, dict) and pr_head.get("sha") == head_sha:
            return int(pr["number"])
    return None


def upsert(client: Client, pr: int, body: str) -> str:
    existing = find_comment(client, pr)
    if existing is None:
        status, _ = client.request("POST", f"issues/{pr}/comments", {"body": body})
        verb = "created"
    else:
        status, _ = client.request("PATCH", f"issues/comments/{existing}", {"body": body})
        verb = "updated"
    if status not in (200, 201):
        raise Unavailable(f"writing the comment failed: HTTP {status}")
    return verb


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("base_json")
    parser.add_argument("head_json")
    parser.add_argument("base_sha")
    parser.add_argument("--pr", type=int, default=None)
    parser.add_argument("--head", help="OWNER:BRANCH of the PR head, to find the PR")
    parser.add_argument("--head-sha", help="the head SHA that was scored, with --head")
    parser.add_argument("--health-base", help="`archy health --format json` for the base")
    parser.add_argument("--health-head", help="`archy health --format json` for the PR head")
    args = parser.parse_args(argv)

    base_sha = args.base_sha.strip()
    # Cosmetic, but it lands in a comment, so only a hex SHA is echoed.
    base_sha = base_sha[:7] if re.fullmatch(r"[0-9a-f]{7,40}", base_sha) else "unknown"
    body = render(load(args.base_json), load(args.head_json), base_sha)
    if args.health_base or args.health_head:
        body += render_smells(
            load_health(args.health_base) if args.health_base else None,
            load_health(args.health_head) if args.health_head else None,
        )
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(body.replace(MARKER + "\n", "", 1))

    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if (args.pr is None and not (args.head and args.head_sha)) or not token or not repo:
        print("::notice::no PR comment written (no PR number or token); see the job summary")
        return 0
    client = Client(os.environ.get("GITHUB_API_URL", API_DEFAULT), repo, token)
    try:
        pr = args.pr if args.pr is not None else find_pr(client, args.head, args.head_sha)
        if pr is None:
            print("::notice::no open PR at that head (closed or superseded); nothing to comment")
            return 0
        print(f"{upsert(client, pr, body)} the archy score comment")
    except Unavailable as exc:
        # Normal on a fork PR, whose token cannot write. The job summary has it.
        print(f"::notice::no PR comment written ({exc}); see the job summary")
    return 0


if __name__ == "__main__":
    sys.exit(main())

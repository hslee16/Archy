"""Refuse a release whose commit has not passed the checks `main` requires (#1888).

`publish.yml` runs on a published release and used to build and upload without
looking at CI at all. This reads the status checks the branch rules require and
the check runs on the release commit, waits while any is still running, and
exits 1 naming each one that did not succeed.

A required check with no run on the commit is "not run", which fails once the
wait is over: a tag on a commit CI never saw must not publish. A rule set that
requires nothing is refused too, because a gate with no checks passes everything.

The commit must be on `main` (its tip or an ancestor): a branch commit can
carry green checks from its pull request, which tested the merge, not that tree.

Standard library only: it runs before anything is installed.

archy:owns        ChecksError, Pace, Repo, gate, main, problems, required_contexts,
                  states, waiting
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

API_DEFAULT = "https://api.github.com"
NOT_RUN = "not run"
# One bad answer in up to forty polls must not refuse a release.
RETRY_PAUSES = (0, 5, 15)
# Seconds to wait for running checks. `publish.yml` gives the job 30 minutes,
# and the build and the smoke run come after this.
WAIT_SECONDS = 1200


class ChecksError(Exception):
    """The gate could not be evaluated; never a pass."""


def _is_checks_rule(rule: object) -> bool:
    return isinstance(rule, dict) and rule.get("type") == "required_status_checks"


def required_contexts(rules: object) -> list[str]:
    """The status-check names the branch's rules require, in a stable order."""
    found = [rule for rule in (rules if isinstance(rules, list) else []) if _is_checks_rule(rule)]
    try:
        checks = [check for rule in found for check in rule["parameters"]["required_status_checks"]]
        return sorted({check["context"] for check in checks})
    except (KeyError, TypeError) as exc:
        raise ChecksError(f"the branch rules are not in the shape expected ({exc!r})") from exc


def _state(run: dict) -> str:
    return run["conclusion"] if run.get("status") == "completed" else "pending"


def states(required: list[str], runs: list[dict]) -> dict[str, str]:
    """Each required check's state on the commit: a conclusion, `pending` or `not run`.

    Several runs can carry one name. A re-run is one case, and the newest
    decides. The other is a second workflow run on the same commit in which the
    job did not run: the nightly schedule adds a `skipped` run, newer than the
    push's real one, to whichever commit is the tip of `main`. A skipped run
    says nothing about the commit, so it counts only when it is all there is.
    """
    newest: dict[str, dict] = {}
    for run in sorted(runs, key=lambda run: (_state(run) != "skipped", run["id"])):
        newest[run["name"]] = run
    return {name: _state(newest[name]) if name in newest else NOT_RUN for name in required}


def waiting(found: dict[str, str]) -> list[str]:
    """The checks that may still succeed. A failure anywhere ends the wait."""
    if any(state not in ("success", "pending", NOT_RUN) for state in found.values()):
        return []
    return [name for name, state in found.items() if state in ("pending", NOT_RUN)]


def problems(found: dict[str, str]) -> list[str]:
    return [f"{name}: {state}" for name, state in found.items() if state != "success"]


def _get(url: str, token: str | None) -> object:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    error: Exception = ChecksError("not tried")
    for pause in RETRY_PAUSES:
        time.sleep(pause)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read())
        except (OSError, http.client.HTTPException, ValueError) as exc:
            error = exc
            if not _worth_retrying(exc):
                break
    raise ChecksError(f"{url}: {error}") from error


def _worth_retrying(exc: Exception) -> bool:
    """A refusal (4xx) will not change; a server error or a dropped connection may."""
    return not isinstance(exc, urllib.error.HTTPError) or exc.code >= 500


@dataclass(frozen=True)
class Repo:
    """Where the rules and the check runs are read from."""

    get: Callable[[str], object]
    base: str

    def required(self, branch: str) -> list[str]:
        return required_contexts(self.get(f"{self.base}/rules/branches/{branch}"))

    def on_branch(self, sha: str, branch: str) -> bool:
        """Whether ``sha`` is ``branch``'s tip or an ancestor of it.

        A branch commit can be green too: its pull request's checks ran on
        that commit, but they tested the merge with `main`, not this tree.
        """
        body = self.get(f"{self.base}/compare/{branch}...{sha}")
        status = body.get("status") if isinstance(body, dict) else None
        if not isinstance(status, str):
            raise ChecksError("the compare answer has no status")
        return status in ("identical", "behind")

    def check_runs(self, sha: str) -> list[dict]:
        runs: list[dict] = []
        for page in range(1, 11):
            body = self.get(f"{self.base}/commits/{sha}/check-runs?per_page=100&page={page}")
            batch = body.get("check_runs") if isinstance(body, dict) else None
            if not isinstance(batch, list):
                raise ChecksError("the check-runs answer is not a list of runs")
            runs.extend(batch)
            if len(batch) < 100:
                return runs
        raise ChecksError("more than 1000 check runs on one commit")


@dataclass(frozen=True)
class Pace:
    """How long to wait for running checks, and how often to look."""

    wait: float
    every: float
    sleep: Callable[[float], None] = time.sleep


def gate(repo: Repo, sha: str, branch: str, pace: Pace) -> list[str]:
    """What stops the release: empty when every required check succeeded."""
    if not repo.on_branch(sha, branch):
        return [f"{sha} is not on `{branch}`, so the checks on it are not the checks of a merge"]
    required = repo.required(branch)
    if not required:
        return [f"the rules for `{branch}` require no status check, so nothing was checked"]
    waited = 0.0
    while True:
        found = states(required, repo.check_runs(sha))
        pending = waiting(found)
        if not pending or waited >= pace.wait:
            return problems(found)
        print(f"waiting for {len(pending)} check(s): {', '.join(pending)}", flush=True)
        pace.sleep(pace.every)
        waited += pace.every


def _stopped(args: argparse.Namespace) -> list[str]:
    api = os.environ.get("GITHUB_API_URL", API_DEFAULT)
    token = os.environ.get("GITHUB_TOKEN")
    repo = Repo(lambda url: _get(url, token), f"{api}/repos/{args.repo}")
    try:
        return gate(repo, args.sha, args.branch, Pace(args.wait, args.every))
    except ChecksError as exc:
        return [f"could not read the checks: {exc}"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--sha", default=os.environ.get("GITHUB_SHA"))
    parser.add_argument("--branch", default="main")
    parser.add_argument(
        "--wait", type=float, default=WAIT_SECONDS, help="seconds to wait for running checks"
    )
    parser.add_argument("--every", type=float, default=30)
    args = parser.parse_args(argv)
    if not args.repo or not args.sha:
        parser.error("--repo and --sha (or GITHUB_REPOSITORY and GITHUB_SHA) are required")
    stopped = _stopped(args)
    if not stopped:
        print(f"every check `{args.branch}` requires succeeded on {args.sha}")
        return 0
    print(f"not publishing {args.sha}: a required check did not succeed", file=sys.stderr)
    for line in stopped:
        print(f"  {line}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

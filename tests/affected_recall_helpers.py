"""What the tests of the `affected` recall study's harness (#1177) share: a small
dataset, ledger rows worked by hand, and a real repository of empty commits."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import _study as study  # ty: ignore[unresolved-import]  (added to sys.path above)
import affected_recall as ar  # ty: ignore[unresolved-import]  (added to sys.path above)

__all__ = ["ar", "study"]


IDENTITY = {"version": "archy 1", "commit": "abc", "dirty": False, "on_main": True}


def write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows))


def build_dataset(monkeypatch, tmp_path: Path) -> None:
    """Two projects.

    `one` has three ground-truth commits, of which EkstaP sampled two: c1 (truth a;
    EkstaP chose a and b of 4 test files) and c2 (no truth, nothing chosen, 4 files).

    `two` has three, all sampled, each with 2 test files: d1 (truth x and y; EkstaP
    chose only x), d2 (truth x; EkstaP chose both) and d3 (no truth; EkstaP chose
    both).

    Every row's `direct_parent` differs from its `true_parent`.
    """
    monkeypatch.setattr(ar, "DATASET", tmp_path)
    monkeypatch.setattr(
        ar,
        "PROJECTS",
        {"one": ("o/one", "gt_one.json", "E_ONE.json"), "two": ("o/two", "gt_two.json", "E2.json")},
    )

    def parents(current: str) -> dict:
        return {
            "current": current,
            "true_parent": f"{current}-parent",
            "direct_parent": f"{current}-direct",
        }

    def truth(current: str, tests: list[str], total: int) -> dict:
        return {**parents(current), "tests_to_run": tests, "total_tests": total}

    def chosen(current: str, tests: list[str]) -> dict:
        return {**parents(current), "tests_to_run": tests}

    write(
        tmp_path / "ground truth" / "gt_one.json",
        [truth("c1", ["a"], 4), truth("c2", [], 4), truth("unsampled", ["a", "b"], 4)],
    )
    write(tmp_path / "results/rq1/ekstap/E_ONE.json", [chosen("c1", ["b", "a"]), chosen("c2", [])])
    write(
        tmp_path / "ground truth" / "gt_two.json",
        [truth("d1", ["y", "x"], 2), truth("d2", ["x"], 2), truth("d3", [], 2)],
    )
    write(
        tmp_path / "results/rq1/ekstap/E2.json",
        [chosen("d1", ["x"]), chosen("d2", ["x", "y"]), chosen("d3", ["y", "x"])],
    )


def answer(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["archy"], code, out, err)


GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.com",
    "PATH": os.environ["PATH"],
}


def git_in(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=GIT_ENV
    )
    return done.stdout.strip()


def commits(repo: Path, count: int) -> list[str]:
    """A repository with `count` empty commits; their hashes, oldest first."""
    git_in(repo, "init", "-q")
    made = []
    for number in range(count):
        git_in(repo, "commit", "-q", "--allow-empty", "-m", str(number))
        made.append(git_in(repo, "rev-parse", "HEAD"))
    return made


def arm(selected: list[str], code: int = 0, said: str = "", *, usage: bool = False) -> dict:
    return {
        "exit": code,
        "selected": selected,
        "usage": usage,
        "said": [said] if said else [],
        "notes": [],
    }


def row(current: str, truth: list[str], *arms: dict, **extra) -> dict:
    """A ledger row; `arms` are the unbounded arm and then the depth 5 arm."""
    unbounded, depth5 = arms
    return {
        "project": extra.get("project", "one"),
        "current": current,
        "true_parent": f"{current}-parent",
        "truth": truth,
        "total_tests": extra.get("total", 4),
        "reference": extra.get("reference", ["a", "b", "c", "d"]),
        "span": extra.get("span", 1),
        "archy": extra.get("archy", IDENTITY),
        "arms": {"unbounded": unbounded, "depth5": depth5},
        "diagnostics": {
            "exit": extra.get("json_exit", unbounded["exit"]),
            "whole_suite_reason": extra.get("reason"),
        },
    }


REFUSED = arm([], 2, "Error: 5 module names map to more than one file")


CRASHED = arm([], 1, "RuntimeError: boom")


USAGE = arm([], 2, "Error: No such option", usage=True)


def one_sample(*names: str) -> dict[str, list[dict]]:
    """A sample of project `one` whose commits name the test files a, b, c, d and e."""
    files = ["a", "b", "c", "d", "e"]
    return {
        "one": [
            {"project": "one", "current": name, "truth": [], "reference": files} for name in names
        ]
    }


def answered(unit: dict, *, code: int = 0) -> dict:
    """What `measure` returns when both arms and the JSON form exit with `code`."""
    arms = {"unbounded": arm([], code), "depth5": arm([], code)}
    return {**unit, "archy": IDENTITY, "arms": arms, "diagnostics": {"exit": code}}


def ledger_rows(path: Path) -> list[tuple[str, str]]:
    return [(r["key"], r["status"]) for r in map(json.loads, path.read_text().splitlines())]

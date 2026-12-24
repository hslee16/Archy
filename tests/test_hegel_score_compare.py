"""`score --compare-to` loads the base at the ref it was given (#1737, #1742).

The CLI and the MCP surface each inject the baseline loader. Every commit of the
generated history holds a different number of modules, and the base's cycles,
depth and acyclicity are worked out from the generated import statements.
"""

from __future__ import annotations

import json
import tempfile
from collections import Counter
from pathlib import Path

import pytest

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs_check import run_score_comparison
from tests.git_helpers import git, init_git_repo
from tests.hegel_oracles import depth, groups, in_cycles
from tests.hegel_support import Project, hegel_test, projects


def _facts(project: Project) -> tuple[list[str], list[tuple[str, str]]]:
    nodes = ["app", *project.modules]
    edges = {
        (module, s.target)
        for module, found in project.statements.items()
        for s in found
        if s.form != "external"
    }
    return nodes, sorted(edges)


def _cycles(project: Project) -> set[tuple[str, ...]]:
    return {g for g in groups(*_facts(project)).values() if len(g) > 1}


def _replace(root: Path, project: Project) -> None:
    for old in (root / "app").glob("*.py"):
        old.unlink()
    project.write(root)


@hegel.composite
def histories(tc: hegel.TestCase) -> list[Project]:
    """Three commits, oldest first, then the working tree; module counts differ."""
    sizes = tc.draw(gs.permutations([2, 3, 4]))
    sizes = [*sizes, tc.draw(gs.sampled_from([2, 3, 4]))]
    return [tc.draw(projects(min_modules=n, max_modules=n)) for n in sizes]


def _through_cli(root: Path, ref: str) -> dict:
    result = CliRunner().invoke(main, ["score", str(root), "--compare-to", ref, "--format", "json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)["comparison"]


def _through_mcp(root: Path, ref: str) -> dict:
    comparison = run_score_comparison(root, ref).comparison
    assert comparison is not None
    return comparison.model_dump(mode="json")


def test_the_base_is_the_project_at_the_given_ref() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=12)
    def run(tc: hegel.TestCase) -> None:
        history = tc.draw(histories())
        back = tc.draw(gs.integers(0, 2))
        surface = tc.draw(gs.sampled_from([_through_cli, _through_mcp]))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git_repo(root)
            for i, project in enumerate(history[:3]):
                _replace(root, project)
                git(root, "add", "-A")
                git(root, "commit", "-q", "--allow-empty", "-m", f"c{i}")
            current = history[3]
            _replace(root, current)
            comparison = surface(root, f"HEAD~{back}")

        base = history[2 - back]
        nodes, edges = _facts(base)
        assert not comparison.get("not_compared")
        assert comparison["current_modules"] == len(current.modules) + 1  # and app
        assert comparison["base_modules"] == len(base.modules) + 1
        assert comparison["base"]["depth"] == pytest.approx(1 / (1 + depth(nodes, edges) / 8))
        assert comparison["base"]["acyclicity"] == pytest.approx(
            1 - len(in_cycles(nodes, edges)) / len(nodes)
        )
        for side, expected in (
            ("added", _cycles(current) - _cycles(base)),
            ("resolved", _cycles(base) - _cycles(current)),
        ):
            assert {tuple(sorted(c["modules"])) for c in comparison["cycles"][side]} == expected
            seen[side] += bool(expected)
        seen[f"back {back}"] += 1
        seen[surface.__name__] += 1
        # The case #1742 is about: HEAD would have given another answer.
        seen["older ref, different cycles"] += back > 0 and _cycles(base) != _cycles(history[2])

    run()
    for shape in (
        "added",
        "resolved",
        "back 0",
        "back 1",
        "back 2",
        "_through_cli",
        "_through_mcp",
        "older ref, different cycles",
    ):
        assert seen[shape] > 0, (shape, seen)

"""`archy affected` is unbounded by default, and a `--depth` names what it left out (#1197)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.affected import find_affected
from archy.cli import main
from archy.graph import build_graph
from archy.impact import STATIC_ONLY_CAVEAT
from archy.mcp import create_server
from tests.mcp_helpers import call_tool

CHANGED = "pkg/m0.py"


@pytest.fixture
def chain(tmp_path: Path) -> Path:
    """pkg.m0 <- m1 <- ... <- m5 <- tests.test_far, so that test is 6 hops from m0.

    `tests.test_near` imports m0 itself (1 hop). Within depth 1: test_near and
    m1. Beyond it: test_far (1 test) and m2..m5 (4 modules).
    """
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "m0.py").write_text("x = 1\n")
    for i in range(1, 6):
        (pkg / f"m{i}.py").write_text(f"from pkg import m{i - 1}\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("")
    (tests / "test_near.py").write_text("from pkg import m0\n")
    (tests / "test_far.py").write_text("from pkg import m5\n")
    return tmp_path


def _run(project: Path, *args: str):
    result = CliRunner().invoke(main, ["affected", str(project), CHANGED, *args])
    assert result.exit_code == 0, result.output
    return result


def _names(paths: str) -> list[str]:
    return [Path(line).name for line in paths.splitlines()]


def _mcp(project: Path, **extra: object) -> dict:
    _, wire = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(project), "files": [CHANGED], "mode": "affected", **extra},
    )
    assert wire is not None
    return wire["result"]


def test_the_default_selects_a_test_six_hops_away(chain: Path):
    result = find_affected(build_graph(chain), [chain / CHANGED], project_root=chain)
    assert result.impacted_tests == ("tests.test_far", "tests.test_near")
    assert result.depth is None
    assert (result.tests_beyond_depth, result.modules_beyond_depth) == (0, 0)


def test_cli_default_json_text_and_quiet_are_unbounded_and_do_not_mention_a_cap(chain: Path):
    payload = json.loads(_run(chain, "--json").stdout)
    assert payload["impacted_tests"] == ["tests.test_far", "tests.test_near"]
    assert payload["depth"] is None
    text = _run(chain).stdout
    assert text.splitlines()[0] == "# 2 test(s), 5 module(s) affected by 1 changed module(s)"
    assert "depth" not in text
    quiet = _run(chain, "--quiet")
    assert _names(quiet.stdout) == ["test_far.py", "test_near.py"]
    assert quiet.stderr == ""


def test_cli_depth_counts_what_lies_beyond_in_text_json_and_quiet(chain: Path):
    line = "# beyond depth=1: 1 test(s), 4 module(s); omit --depth to select them"
    payload = json.loads(_run(chain, "-d", "1", "--json").stdout)
    assert payload["impacted_tests"] == ["tests.test_near"]
    assert (payload["depth"], payload["tests_beyond_depth"], payload["modules_beyond_depth"]) == (
        1,
        1,
        4,
    )
    assert _run(chain, "-d", "1").stdout.splitlines()[:2] == [
        "# depth=1, 1 test(s), 1 module(s) affected by 1 changed module(s)",
        line,
    ]
    quiet = _run(chain, "-d", "1", "--quiet")
    assert _names(quiet.stdout) == ["test_near.py"]
    assert quiet.stderr.splitlines() == [line]


def test_a_depth_that_leaves_nothing_out_says_so(chain: Path):
    # test_far is exactly 6 hops away, so depth 6 is the first that holds everything.
    line = "# beyond depth=6: 0 test(s), 0 module(s)"
    assert _run(chain, "-d", "6").stdout.splitlines()[1] == line
    assert _run(chain, "-d", "6", "--quiet").stderr.splitlines() == [line]
    assert json.loads(_run(chain, "-d", "5", "--json").stdout)["tests_beyond_depth"] == 1


def test_nothing_analysed_reports_nothing_beyond_the_cap(chain: Path):
    result = CliRunner().invoke(main, ["affected", str(chain), "setup.cfg", "-d", "1"])
    assert result.exit_code == 0, result.output
    assert "nothing analysed" in result.stdout
    assert "beyond" not in result.stdout


def test_mcp_is_unbounded_by_default_and_counts_what_a_depth_left_out(chain: Path):
    unbounded = _mcp(chain)
    assert unbounded["impacted_tests"] == ["tests.test_far", "tests.test_near"]
    assert unbounded["depth"] is None
    capped = _mcp(chain, depth=1)
    assert capped["impacted_tests"] == ["tests.test_near"]
    assert (capped["tests_beyond_depth"], capped["modules_beyond_depth"]) == (1, 4)


def test_a_selection_emptied_by_the_cap_does_not_claim_no_edge_reaches_a_test(chain: Path):
    (chain / "tests" / "test_near.py").unlink()
    graph = build_graph(chain)
    capped = find_affected(graph, [chain / CHANGED], project_root=chain, depth=1).model_dump()
    assert capped["impacted_tests"] == ()
    assert capped["empty_caveat"] == (
        "1 test file(s) lie beyond depth=1, so the cap cut this selection short. "
        "Omit the depth to select them."
    )
    # With no test beyond the cap either, the static-only caveat is the true one.
    (chain / "tests" / "test_far.py").unlink()
    graph = build_graph(chain)
    none = find_affected(graph, [chain / CHANGED], project_root=chain, depth=1)
    assert none.empty_caveat == STATIC_ONLY_CAVEAT


def test_beyond_counts_the_tests_a_conftest_past_the_cap_serves(chain: Path):
    """conftest imports m1 (2 hops from m0), and serves two tests that import nothing.

    Two, so that counting the conftest itself (1) cannot match.
    """
    (chain / "tests" / "test_far.py").unlink()
    (chain / "tests" / "conftest.py").write_text("from pkg import m1\n")
    (chain / "tests" / "test_plain.py").write_text("x = 1\n")
    (chain / "tests" / "test_plain2.py").write_text("x = 1\n")
    graph = build_graph(chain)
    capped = find_affected(graph, [chain / CHANGED], project_root=chain, depth=1)
    assert capped.impacted_tests == ("tests.test_near",)
    assert capped.tests_beyond_depth == 2
    assert find_affected(graph, [chain / CHANGED], project_root=chain).impacted_tests == (
        "tests.test_near",
        "tests.test_plain",
        "tests.test_plain2",
    )

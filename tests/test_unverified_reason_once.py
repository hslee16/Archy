"""One sentence says why a clean result does not prove the `forbid` rules (#1876).

It was written four times and the copies disagreed: `archy brief` on the command
line said "this check" although brief runs no check, and pointed at `archy check
--contracts`. Every expected sentence below is written out by hand, so a test
cannot pass by two surfaces agreeing on the wrong text.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.layers_models import ExactPatternHint
from archy.mcp_runs_brief import archy_brief
from archy.mcp_runs_check import archy_check
from archy.mcp_runs_diff import run_diff
from tests.git_helpers import git, init_git_repo

CHECK_WHAT = "1 forbid rule declared, but this check governs too little of the graph to verify them"
BRIEF_WHAT = (
    "1 forbid rule declared, but this brief runs no direct-edge check and the layers "
    "govern too little of the graph to verify them"
)
REMEDY = (
    "evaluates them transitively via import-linter, which sees paths a direct-edge check cannot."
)
WHAT = {"check": CHECK_WHAT, "brief": BRIEF_WHAT}
UTIL_HINT = (
    "layer 'util' matches pkg.util exactly; 2 descendant modules are unlayered "
    '(pkg.util.a, pkg.util.b). Did you mean "pkg.util.**"?'
)
API_HINT = (
    "layer 'api' matches pkg.api exactly; 1 descendant module is unlayered "
    '(pkg.api.views). Did you mean "pkg.api.**"?'
)
CONFIG = """\
layers:
  util:
    modules: ["pkg.util"]
  api:
    modules: ["pkg.api"]
forbid:
  - {from: util, to: api}
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Two layers whose patterns match a package and none of its modules."""
    root = tmp_path / "p"
    for package in ("pkg", "pkg/util", "pkg/api"):
        (root / package).mkdir(parents=True, exist_ok=True)
        (root / package / "__init__.py").write_text("")
    (root / "pkg" / "util" / "a.py").write_text("x = 1\n")
    (root / "pkg" / "util" / "b.py").write_text("from pkg.util import a\n")
    (root / "pkg" / "api" / "views.py").write_text("from pkg.util import a, b\n")
    (root / "pkg" / "main.py").write_text("from pkg.api import views\n")
    (root / "archy.yaml").write_text(CONFIG)
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "one")
    return root


def _cli(*argv: str) -> str:
    result = CliRunner().invoke(main, list(argv))
    assert result.exit_code == 0, result.output
    return result.stdout


def _cli_reason(command: str, project: Path) -> str:
    """The reason from a separate process, so it shares no state with the MCP call."""
    done = subprocess.run(
        [sys.executable, "-m", "archy", command, str(project), "--format", "json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(done.stdout)["transitive_unverified_reason"]


def _mcp_reason(command: str, project: Path) -> str:
    tool = {"check": archy_check, "brief": archy_brief}[command]
    return tool(str(project)).model_dump()["transitive_unverified_reason"]


@pytest.mark.parametrize("command", ["check", "brief"])
def test_the_command_line_reason_names_its_own_command(project: Path, command: str):
    assert _cli_reason(command, project) == (
        f"{WHAT[command]}; `archy {command} --contracts` {REMEDY}"
    )


@pytest.mark.parametrize("command", ["check", "brief"])
def test_the_mcp_reason_names_its_own_tool(project: Path, command: str):
    assert _mcp_reason(command, project) == (
        f"{WHAT[command]}; archy_{command}(contracts=True) {REMEDY}"
    )


@pytest.mark.parametrize("command", ["check", "brief"])
def test_the_two_surfaces_differ_only_in_how_they_spell_the_flag(project: Path, command: str):
    on_the_command_line = _cli_reason(command, project)
    flag = f"`archy {command} --contracts`"

    assert flag in on_the_command_line
    assert on_the_command_line.replace(flag, f"archy_{command}(contracts=True)") == _mcp_reason(
        command, project
    )


def test_check_text_prints_the_reason_as_two_lines(project: Path):
    out = _cli("check", str(project))

    assert (
        f"#   {UTIL_HINT}\n#   {API_HINT}\n"
        f"#   {CHECK_WHAT}.\n#   `archy check --contracts` {REMEDY}\n"
    ) in out


def test_brief_text_speaks_of_the_brief_and_its_own_flag(project: Path):
    out = _cli("brief", str(project))

    assert f"  {BRIEF_WHAT}.\n  `archy brief --contracts` {REMEDY}\n" in out
    assert "this check governs" not in out
    assert "archy check --contracts" not in out


def test_a_strict_diff_prints_the_pattern_hints_under_its_coverage_line(project: Path):
    out = _cli("diff", str(project), "--since", "HEAD", "--strict")

    assert f"layer coverage: 0 of 4 internal edges governed\n  {UTIL_HINT}\n  {API_HINT}\n" in out


def test_a_strict_diff_carries_the_hints_in_its_reason_on_both_payloads(project: Path):
    cli = json.loads(_cli("diff", str(project), "--since", "HEAD", "--strict", "--format", "json"))
    mcp = run_diff(project, since="HEAD", strict=True).model_dump()

    for reason in (cli["strict"]["reason"], mcp["strict"]["reason"]):
        assert reason.endswith(
            f"layer coverage: 0 of 4 internal edges governed\n  {UTIL_HINT}\n  {API_HINT}"
        )


def test_a_strict_diff_without_such_a_pattern_prints_no_hint(project: Path):
    (project / "archy.yaml").write_text(CONFIG.replace('"pkg.util"', '"pkg.util.**"'))
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "two")

    out = _cli("diff", str(project), "--since", "HEAD", "--strict")

    assert "layer coverage:" in out
    assert "pkg.util exactly" not in out
    assert f"  {API_HINT}\n" in out


def _hint(*descendants: str) -> ExactPatternHint:
    return ExactPatternHint(
        layer="core",
        pattern="app.core",
        unlayered_descendants=descendants,
        suggestion="app.core.**",
    )


def test_advice_names_one_descendant_in_the_singular():
    assert _hint("app.core.a").advice() == (
        "layer 'core' matches app.core exactly; 1 descendant module is unlayered "
        '(app.core.a). Did you mean "app.core.**"?'
    )


def test_advice_names_three_descendants_in_full():
    assert _hint("app.core.a", "app.core.b", "app.core.c").advice() == (
        "layer 'core' matches app.core exactly; 3 descendant modules are unlayered "
        '(app.core.a, app.core.b, app.core.c). Did you mean "app.core.**"?'
    )


def test_advice_shows_three_of_more_and_counts_the_rest():
    advice = _hint("app.core.a", "app.core.b", "app.core.c", "app.core.d", "app.core.e").advice()

    assert advice == (
        "layer 'core' matches app.core exactly; 5 descendant modules are unlayered "
        '(app.core.a, app.core.b, app.core.c, ... (+2 more)). Did you mean "app.core.**"?'
    )

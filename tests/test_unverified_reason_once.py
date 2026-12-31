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
from archy.diff import DiffReport
from archy.forbid_handoff import no_verdict
from archy.layers_models import ExactPatternHint
from archy.mcp_runs_brief import archy_brief
from archy.mcp_runs_check import archy_check
from archy.mcp_runs_diff import run_diff
from archy.ratchet import StrictVerdict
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


def _cli_reason(command: str, project: Path, *flags: str) -> str:
    """The reason from a separate process, so it shares no state with the MCP call."""
    done = subprocess.run(
        [sys.executable, "-m", "archy", command, str(project), "--format", "json", *flags],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(done.stdout)["transitive_unverified_reason"]


def _mcp_reason(command: str, project: Path, *, contracts: bool = False) -> str:
    tool = {"check": archy_check, "brief": archy_brief}[command]
    return tool(str(project), contracts=contracts).model_dump()["transitive_unverified_reason"]


def _without_a_verdict(project: Path) -> str:
    """Give the project a contracts config import-linter cannot use; what it then says."""
    pytest.importorskip("importlinter")
    config = project / ".importlinter"
    config.write_text("[importlinter]\nroot_package = nosuchpkg\n")
    return f"{config}: Could not find package 'nosuchpkg' in your Python path."


@pytest.mark.parametrize(
    ("error", "wrapped"),
    [
        ("import-linter is not installed.", "import-linter is not installed"),
        ("no contracts config found", "no contracts config found"),
    ],
)
def test_no_verdict_ends_with_exactly_one_full_stop(error: str, wrapped: str):
    assert no_verdict("`archy check --contracts`", error) == (
        f"`archy check --contracts` produced no transitive verdict ({wrapped})."
    )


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


@pytest.mark.parametrize("command", ["check", "brief"])
def test_a_pass_that_gave_no_verdict_is_named_by_its_own_flag_on_each_surface(
    project: Path, command: str
):
    """`archy_check` kept a fifth copy of this one, without the count of rules."""
    error = _without_a_verdict(project)
    still = "1 forbid rule declared and still unverified:"
    tail = f"produced no transitive verdict ({error.removesuffix('.')})."

    on_the_command_line = _cli_reason(command, project, "--contracts")
    over_mcp = _mcp_reason(command, project, contracts=True)

    assert Path(error.split(": ")[0]).is_file()
    assert on_the_command_line == f"{still} `archy {command} --contracts` {tail}"
    assert over_mcp == f"{still} archy_{command}(contracts=True) {tail}"


def test_with_no_rule_declared_the_pass_that_gave_no_verdict_still_names_the_command(
    project: Path,
):
    (project / "archy.yaml").write_text('layers:\n  util:\n    modules: ["pkg.util"]\n')
    error = _without_a_verdict(project)
    opening = "no rule is declared, so no rule here can fire."
    tail = f"produced no transitive verdict ({error.removesuffix('.')})."

    assert _cli_reason("check", project, "--contracts") == (
        f"{opening} `archy check --contracts` {tail}"
    )
    assert _mcp_reason("check", project, contracts=True) == (
        f"{opening} archy_check(contracts=True) {tail}"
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


def test_without_a_forbid_rule_the_hints_stand_without_a_coverage_line(project: Path):
    """The payload carries them in that case too, so text must not say less."""
    (project / "archy.yaml").write_text('layers:\n  util:\n    modules: ["pkg.util"]\n')
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "no rule")

    out = _cli("diff", str(project), "--since", "HEAD", "--strict")

    assert "layer coverage:" not in out
    assert f"\n{UTIL_HINT}\n" in out


def test_the_hints_sit_between_the_coverage_line_and_the_other_notes(project: Path):
    measured = run_diff(project, since="HEAD", strict=True)
    assert isinstance(measured, DiffReport)
    assert measured.strict is not None

    verdict = StrictVerdict(
        baseline="base",
        coverage=measured.strict.coverage,
        forbid_rules=1,
        forbid_rules_checkable=1,
        rules_hint="RULES",
        smells_unchecked="SMELLS",
    )

    assert verdict.model_dump()["reason"].split("\n")[1:] == [
        "layer coverage: 0 of 4 internal edges governed",
        f"  {UTIL_HINT}",
        f"  {API_HINT}",
        "RULES",
        "SMELLS",
    ]


def test_a_refused_verdict_carries_no_hint(project: Path):
    measured = run_diff(project, since="HEAD", strict=True)
    assert isinstance(measured, DiffReport)
    assert measured.strict is not None
    coverage = measured.strict.coverage
    assert coverage is not None
    assert coverage.exact_pattern_hints, "the fixture has a hint to leave out"

    refused = StrictVerdict(baseline="base", coverage=measured.strict.coverage, refused="why")

    assert refused.model_dump()["reason"] == "strict diff refused against base: why"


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


def test_advice_counts_one_beyond_the_three_it_shows():
    advice = _hint("app.core.a", "app.core.b", "app.core.c", "app.core.d").advice()

    assert advice == (
        "layer 'core' matches app.core exactly; 4 descendant modules are unlayered "
        '(app.core.a, app.core.b, app.core.c, ... (+1 more)). Did you mean "app.core.**"?'
    )


def test_advice_shows_three_of_more_and_counts_the_rest():
    advice = _hint("app.core.a", "app.core.b", "app.core.c", "app.core.d", "app.core.e").advice()

    assert advice == (
        "layer 'core' matches app.core exactly; 5 descendant modules are unlayered "
        '(app.core.a, app.core.b, app.core.c, ... (+2 more)). Did you mean "app.core.**"?'
    )

"""A dead `health.paths` glob is refused by snapshot and every diff surface (#1608)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from archy.cli import main
from archy.layers_config import health_rules
from archy.mcp import create_server
from archy.mcp_runs import run_diff
from archy.smell_diff import collect_smells
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

DEAD = (
    "health:\n"
    "  paths:\n"
    '    "nomatch/**":\n'
    "      smells:\n"
    '        "Complex Conditional": {enabled: false}\n'
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "m.py").write_text("def f(a, b, c):\n    if a and b and c:\n        return 1\n")
    (root / "archy.yaml").write_text(DEAD)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "dead glob")
    return root


def test_collect_smells_refuses_a_dead_section(project: Path):
    with pytest.raises(ValueError, match=r"nomatch/\*\*"):
        collect_smells(project, thresholds=health_rules(project))


@pytest.mark.parametrize("command", ["snapshot", "diff"])
def test_cli_refuses_a_dead_section(project: Path, command: str):
    args = [command, str(project)] + (["--since", "HEAD"] if command == "diff" else [])

    result = CliRunner().invoke(main, args)

    assert result.exit_code == 2, result.output
    assert "nomatch/**" in result.output
    assert "matches no Python file" in result.output
    assert "Traceback" not in result.output


def test_mcp_diff_reports_a_dead_section(project: Path):
    server = create_server()

    _, structured = call_tool(server, "archy_diff", {"path": str(project), "since": "HEAD"})

    assert structured is not None
    error = structured.get("error") or structured.get("result", {}).get("error")
    assert error is not None
    assert "nomatch/**" in error
    assert "matches no Python file" in error


# A section that is new since the baseline (#1835). The limits then differ from the
# baseline's, so the tree is not measured; the section is still checked.

NEW_SECTION = {
    "matches no Python file": '    "nomatch/**":\n',
    "matches only files an earlier section claims": '    "pkg/**":\n' + '    "pkg/m.py":\n',
}
LIVE = '    "pkg/**":\n'
LIMITS = '      smells:\n        "Complex Conditional": {enabled: false}\n'


def _sections(globs: str) -> str:
    return "health:\n  paths:\n" + "".join(line + LIMITS for line in globs.splitlines(True))


@pytest.fixture
def no_sections(project: Path) -> Path:
    """`project` whose committed config has no `health.paths` section."""
    (project / "archy.yaml").write_text("health: {}\n")
    git(project, "commit", "-q", "-a", "-m", "no sections")
    return project


@pytest.mark.parametrize("why", NEW_SECTION)
@pytest.mark.parametrize("strict", [[], ["--strict", "--strict-smells"]])
def test_diff_since_refuses_a_dead_section_the_ref_did_not_have(
    no_sections: Path, why: str, strict: list[str]
):
    (no_sections / "archy.yaml").write_text(_sections(NEW_SECTION[why]))

    result = CliRunner().invoke(main, ["diff", str(no_sections), "--since", "HEAD", *strict])

    assert result.exit_code == 2, result.output
    assert why in result.output
    assert "not compared" not in result.output


@pytest.mark.parametrize("kind", [[], ["--findings-only"]], ids=["full", "no smells stored"])
def test_diff_refuses_a_dead_section_a_baseline_file_did_not_have(
    no_sections: Path, kind: list[str]
):
    baseline = no_sections / "base.json"
    stored = CliRunner().invoke(main, ["snapshot", str(no_sections), "--out", str(baseline), *kind])
    assert stored.exit_code == 0, stored.output
    (no_sections / "archy.yaml").write_text(_sections(NEW_SECTION["matches no Python file"]))

    result = CliRunner().invoke(main, ["diff", str(no_sections), "--baseline", str(baseline)])

    assert result.exit_code == 2, result.output
    assert "matches no Python file" in result.output


def test_mcp_diff_reports_a_dead_section_the_ref_did_not_have(no_sections: Path):
    (no_sections / "archy.yaml").write_text(_sections(NEW_SECTION["matches no Python file"]))

    _, structured = call_tool(
        create_server(), "archy_diff", {"path": str(no_sections), "since": "HEAD", "strict": True}
    )

    assert structured is not None
    error = structured.get("error") or structured.get("result", {}).get("error")
    assert error is not None
    assert "matches no Python file" in error


def test_a_working_section_the_ref_did_not_have_is_still_only_not_compared(no_sections: Path):
    """The control: the refusal is for a section that reaches no file, not for any new one."""
    (no_sections / "archy.yaml").write_text(_sections(LIVE))

    result = CliRunner().invoke(main, ["diff", str(no_sections), "--since", "HEAD"])

    assert result.exit_code == 0, result.output
    assert "smells not compared" in result.output


# The check walks the tree with the scan options of `archy.yaml`, as `health` does.


def _since_head(root: Path) -> Result:
    return CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD"])


def test_a_new_section_under_a_declared_hidden_root_is_not_refused(no_sections: Path):
    (no_sections / ".hid").mkdir()
    (no_sections / ".hid" / "m.py").write_text("X = 1\n")
    (no_sections / "archy.yaml").write_text("roots: [.hid]\n" + _sections('    ".hid/**":\n'))

    result = _since_head(no_sections)

    assert result.exit_code == 0, result.output
    assert "smells not compared" in result.output


def test_a_new_section_under_an_excluded_directory_is_refused(no_sections: Path):
    (no_sections / "sib").mkdir()
    (no_sections / "sib" / "m.py").write_text("X = 1\n")
    (no_sections / "archy.yaml").write_text("exclude: [sib]\n" + _sections('    "sib/**":\n'))

    result = _since_head(no_sections)

    assert result.exit_code == 2, result.output
    assert "matches no Python file" in result.output


def test_mcp_diff_against_a_baseline_file_gives_the_reason(no_sections: Path):
    stored = CliRunner().invoke(main, ["snapshot", str(no_sections)])
    assert stored.exit_code == 0, stored.output
    (no_sections / "archy.yaml").write_text(_sections(NEW_SECTION["matches no Python file"]))

    with pytest.raises(ValueError, match="matches no Python file"):
        run_diff(no_sections)

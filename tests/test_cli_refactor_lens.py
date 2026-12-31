"""The refactor command selects the same lenses as its MCP tool."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import _git, _init_git_repo, call_tool


@pytest.fixture(params=[True, False], ids=["git", "no-git"])
def lens_project(tmp_path: Path, request: pytest.FixtureRequest) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    for name, source in {
        "__init__": "",
        "dep": "",
        "a": "from pkg.hub import f\n",
        "b": "from pkg.hub import f\n",
        "hub": "from pkg import dep\n",
        "leaf": "",
        "tiny": "def f(): return 0\n",
    }.items():
        (pkg / f"{name}.py").write_text(source, encoding="utf-8")
    for name, branches in [("hub", 9), ("leaf", 29)]:
        with (pkg / f"{name}.py").open("a", encoding="utf-8") as out:
            out.write("def f(x):\n")
            for i in range(branches):
                out.write(f"    if x == {i}: return {i}\n")
            out.write("    return -1\n")
    if request.param:
        _init_git_repo(tmp_path)
        _git(tmp_path, "add", ".")
        _git(tmp_path, "commit", "-q", "-m", "initial")
        with (pkg / "hub.py").open("a", encoding="utf-8") as out:
            out.write("# changed\n")
        _git(tmp_path, "commit", "-qam", "change hub")
    return tmp_path


def _expected_modules(lens: str, has_git: bool) -> list[str]:
    if lens == "structural" or not has_git:
        return [] if lens == "behavioral" else ["pkg.hub"]
    if lens == "behavioral":
        return ["pkg.leaf", "pkg.hub"]
    return ["pkg.hub", "pkg.leaf", "pkg.tiny"]


def _assert_behavioral_refusal(result) -> None:
    # Like `archy hotspots`: the CLI refuses rather than exiting 0 on a note.
    assert result.exit_code == 2, result.output
    assert "the behavioral lens needs git history" in result.output
    assert "--lens structural" in result.output


def _assert_structural_row(first: dict) -> None:
    assert first["lenses"] == ["edit_risk"]
    # hub is the only risky module and its risk is under 0.5, so it is doubled.
    assert first["priority"] == pytest.approx(first["edit_risk"] / 0.5)
    assert all(first[key] is None for key in ("cc_sum", "churn", "hotspot_score"))


def _assert_git_row(first: dict, lens: str) -> None:
    # hub: CC 10 * 2 commits = 20; leaf: CC 30 * 1 commit = 30.
    assert (first["cc_sum"], first["churn"], first["hotspot_score"]) == (
        (30, 1, 30) if lens == "behavioral" else (10, 2, 20)
    )
    if lens != "fused":
        return
    assert first["lenses"] == ["hotspot", "edit_risk"]
    assert first["priority"] == pytest.approx(20 / 30 + first["edit_risk"] / 0.5)
    # Seven modules; hub reaches itself and two importers, fan-in 2, I=1/3.
    assert first["edit_risk"] == pytest.approx((3 / 7 * 2 / 6 * 1 / 3) ** (1 / 3))


def _assert_text_output(args: list[str], cli: dict, lens: str, shown: list[str]) -> None:
    text = CliRunner().invoke(main, args)
    assert text.exit_code == 0, text.output
    rows = [line.split()[1] for line in text.output.splitlines() if line[:1].isdigit()]
    assert rows == shown
    if not shown:
        assert text.output == f"# {cli['note']}\n"
    if lens == "structural":
        assert "not a git repo" not in text.output
        assert "churn" not in text.output and "hotspot" not in text.output


@pytest.mark.parametrize("lens", ["fused", "behavioral", "structural"])
@pytest.mark.parametrize("top", [1, 10])
def test_cli_refactor_lens_matches_mcp(lens_project: Path, lens: str, top: int):
    args = ["what-to-refactor-next", str(lens_project), "--lens", lens]
    args += ["--min-risk", "0.1", "--top", str(top)]
    result = CliRunner().invoke(main, [*args, "--format", "json"])
    has_git = (lens_project / ".git").exists()
    if lens == "behavioral" and not has_git:
        _assert_behavioral_refusal(result)
        return
    assert result.exit_code == 0, result.output
    cli = json.loads(result.output)
    tool_args = {"path": str(lens_project), "lens": lens, "min_risk": 0.1, "top_n": top}
    _, mcp = call_tool(create_server(), "archy_what_to_refactor_next", tool_args)
    assert cli == mcp
    expected = _expected_modules(lens, has_git)
    assert cli["total"] == len(expected)
    assert cli["shown"] == min(top, len(expected))
    assert [r["module"] for r in cli["priorities"]] == expected[:top]
    assert cli["git_available"] is (None if lens == "structural" else has_git)
    if lens == "structural":
        _assert_structural_row(cli["priorities"][0])
    elif has_git:
        _assert_git_row(cli["priorities"][0], lens)
    _assert_text_output(args, cli, lens, expected[:top])


def test_cli_refactor_structural_validates_since(tmp_path: Path):
    _init_git_repo(tmp_path)
    args = ["what-to-refactor-next", str(tmp_path), "--lens", "structural"]
    result = CliRunner().invoke(main, [*args, "--since", "not-a-date-or-ref"])
    assert result.exit_code == 2, result.output
    assert "not-a-date-or-ref" in result.output
    assert "No such option" not in result.output


def test_cli_refactor_refuses_unknown_lens(tmp_path: Path):
    result = CliRunner().invoke(main, ["what-to-refactor-next", str(tmp_path), "--lens", "bogus"])
    assert result.exit_code == 2
    assert "Invalid value for '--lens'" in result.output


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_cli_refactor_default_is_fused(lens_project: Path, fmt: str):
    args = ["what-to-refactor-next", str(lens_project), "--format", fmt]
    default = CliRunner().invoke(main, args)
    fused = CliRunner().invoke(main, [*args, "--lens", "fused"])
    assert default.exit_code == fused.exit_code == 0
    assert default.output == fused.output


_EMPTY_LENS_NOTES = {
    # behavioral runs with --since HEAD, a window that holds no commits.
    "behavioral": (
        "No commits in the --since window (HEAD). "
        "Widen the window or omit --since to use full history."
    ),
    "structural": (
        "No module is central and fragile above min_risk=1.0. "
        "Lower min_risk (pass 0 to surface every module) to widen the lens."
    ),
}


@pytest.mark.parametrize("lens", ["behavioral", "structural"])
def test_cli_refactor_empty_lens_note_matches_mcp(lens_project: Path, lens: str):
    since = "HEAD" if (lens_project / ".git").exists() else None
    if lens == "behavioral" and since is None:
        pytest.skip("behavioral without git is refused; test_cli_refactor_lens_matches_mcp")
    args = ["what-to-refactor-next", str(lens_project), "--lens", lens, "--min-risk", "1"]
    if since:
        args += ["--since", since]
    result = CliRunner().invoke(main, [*args, "--format", "json"])
    assert result.exit_code == 0, result.output
    cli = json.loads(result.output)
    tool_args = {"path": str(lens_project), "lens": lens, "min_risk": 1.0, "since": since}
    _, mcp = call_tool(create_server(), "archy_what_to_refactor_next", tool_args)
    assert mcp is not None
    assert {**cli, "note": None} == {**mcp, "note": None}
    assert cli["priorities"] == []
    assert cli["note"] == _EMPTY_LENS_NOTES[lens]
    # The same note, naming the tool's argument where the CLI names its flag (#1804).
    assert mcp["note"] == _EMPTY_LENS_NOTES[lens].replace("--since", "since")
    text = CliRunner().invoke(main, args)
    assert text.exit_code == 0, text.output
    assert text.output == f"# {cli['note']}\n"


def test_cli_refactor_help_lists_lenses():
    result = CliRunner().invoke(main, ["what-to-refactor-next", "--help"])
    assert result.exit_code == 0
    assert "--lens [fused|behavioral|structural]" in result.output
    assert "[default: fused]" in result.output


def test_cli_refactor_structural_skips_churn(lens_project: Path, monkeypatch: pytest.MonkeyPatch):
    from archy import refactor_lens

    def unexpected_churn(*args, **kwargs):
        pytest.fail("the structural lens must not read churn")

    monkeypatch.setattr(refactor_lens, "git_churn", unexpected_churn)
    args = ["what-to-refactor-next", str(lens_project), "--lens", "structural"]
    since = "HEAD" if (lens_project / ".git").exists() else "2024-01-01"
    result = CliRunner().invoke(main, [*args, "--since", since])
    assert result.exit_code == 0, result.output
    assert "pkg.hub" in result.output


@pytest.mark.parametrize("lens_project", [True], ids=["git"], indirect=True)
def test_cli_refactor_behavioral_text_shows_its_ranking_score(lens_project: Path):
    args = ["what-to-refactor-next", str(lens_project), "--lens", "behavioral"]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    rows = [line for line in result.output.splitlines() if line[:1].isdigit()]
    # leaf: CC 30 x 1 commit = 30 ranks above hub: CC 10 x 2 commits = 20.
    assert rows == [
        "1. pkg.leaf  [hotspot]  hotspot_score=30",
        "2. pkg.hub  [hotspot+edit_risk]  hotspot_score=20",
    ]
    assert "priority=" not in result.output


def test_cli_refactor_behavioral_no_commits_is_refused(tmp_path: Path):
    _init_git_repo(tmp_path)
    (tmp_path / "m.py").write_text("x = 1\n", encoding="utf-8")
    result = CliRunner().invoke(
        main, ["what-to-refactor-next", str(tmp_path), "--lens", "behavioral"]
    )
    assert result.exit_code == 2, result.output
    assert "has no commit history yet" in result.output

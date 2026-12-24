"""A removed `# archy: disable=` directive is visible on every diff surface (#1613)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool
from tests.smell_diff_helpers import ARGS, wide

DISABLE = f"# archy: disable={ARGS}\n"
REASON = f"{ARGS} (5 parameters, flagged at 5 or more)"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    init_git_repo(root)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "m.py").write_text(wide("f"))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def _invoke(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.output


@pytest.mark.parametrize("source", ["snapshot", "since"])
def test_a_change_that_removes_a_suppression_says_so_on_every_surface(project: Path, source: str):
    (project / "pkg" / "m.py").write_text(DISABLE + wide("f"))
    git(project, "add", "-A")
    git(project, "commit", "-qm", "suppressed")
    server = create_server()
    args: dict = {"path": str(project)}
    cli: list[str] = []
    if source == "snapshot":
        _invoke("snapshot", str(project))
    else:
        args["since"] = "HEAD"
        cli = ["--since", "HEAD"]
    (project / "pkg" / "m.py").write_text(wide("f"))

    payload = json.loads(_invoke("diff", str(project), "--format", "json", *cli))
    smells = payload["smells"]
    assert (smells["gained"], smells["cleared"]) == ([], [])
    assert smells["newly_suppressed"] == []
    assert [(f["path"], f["function"], f["smell"]) for f in smells["newly_unsuppressed"]] == [
        ("pkg/m.py", "f", ARGS)
    ]
    headline = payload["summary"]["headline"]
    assert "smells no longer suppressed 1" in headline.split("; ")
    assert "smells +" not in headline

    lines = _invoke("diff", str(project), *cli).splitlines()
    assert f"# summary: {headline}" in lines
    assert (
        "# smells: +0 gained, -0 cleared, 1 no longer suppressed "
        "(report only, never fails the diff)" in lines
    )
    assert f"  ^ pkg/m.py:1 f: {REASON}  no longer suppressed" in lines

    _, structured = call_tool(server, "archy_diff", args)
    assert structured is not None
    assert "smells no longer suppressed 1" in structured["result"]["summary"]["headline"]
    assert len(structured["result"]["smells"]["newly_unsuppressed"]) == 1

"""archy_health answers with the worst entries by default, and says what it left out (#1968)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool


def _project(root: Path) -> Path:
    """25 files with one function each over the parameter limit, and a clean one.

    `f24` takes the most parameters, so it is the furthest past the threshold.
    """
    (root / "pkg").mkdir()
    (root / "pkg" / "clean.py").write_text("x = 1\n")
    for i in range(25):
        parameters = ", ".join(f"p{k}" for k in range(6 + (i == 24) * 6))
        (root / "pkg" / f"f{i:02}.py").write_text(f"def g({parameters}):\n    return 1\n")
    return root


def _health(root: Path, **arguments: object) -> dict:
    _content, wire = call_tool(create_server(), "archy_health", {"path": str(root)} | arguments)
    assert wire is not None
    return wire


def test_the_default_answer_is_the_worst_twenty_and_counts_the_rest(tmp_path: Path):
    answer = _health(_project(tmp_path))

    assert (answer["findings_shown"], answer["findings_total"]) == (20, 25)
    assert (answer["files_shown"], answer["files_scanned"]) == (20, 26)
    assert answer["files_with_findings"] == 25
    # Two lines in each of 25 files, and one in the clean file.
    assert answer["code_lines"] == 51
    assert answer["findings_per_kloc"] == round(1000 * 25 / 51, 2)
    assert answer["findings"][0]["path"] == "pkg/f24.py"
    assert "pkg/clean.py" not in {f["path"] for f in answer["files"]}
    assert any("20 worst" in note for note in answer["notes"])
    assert "uncut" not in answer


def test_top_n_moves_the_cut(tmp_path: Path):
    answer = _health(_project(tmp_path), top_n=2)

    assert [f["path"] for f in answer["findings"]] == ["pkg/f24.py", "pkg/f00.py"]
    assert answer["findings_total"] == 25


def test_nothing_is_said_when_no_finding_was_left_out(tmp_path: Path):
    answer = _health(_project(tmp_path), top_n=25)

    assert answer["findings_shown"] == 25
    assert not any("worst" in note for note in answer["notes"])


def test_named_files_get_everything_including_a_clean_row(tmp_path: Path):
    root = _project(tmp_path)

    answer = _health(root, files=["pkg/clean.py"])

    assert [f["path"] for f in answer["files"]] == ["pkg/clean.py"]
    assert answer["files_shown"] == 1
    assert len(_health(root, files=["pkg"])["findings"]) == 25


def test_top_n_below_one_is_refused(tmp_path: Path):
    with pytest.raises(ToolError, match="top_n must be >= 1"):
        _health(_project(tmp_path), top_n=0)


def test_the_cli_lists_everything_unless_asked_to_cut(tmp_path: Path):
    root = _project(tmp_path)
    run = CliRunner().invoke

    whole = json.loads(run(main, ["health", str(root), "--format", "json"]).stdout)
    cut = json.loads(run(main, ["health", str(root), "--top", "3", "--format", "json"]).stdout)
    text = run(main, ["health", str(root), "--top", "3"]).stdout
    refused = run(main, ["health", str(root), "--top", "0"])

    assert (whole["findings_shown"], whole["files_shown"]) == (25, 26)
    assert (cut["findings_shown"], cut["findings_total"]) == (3, 25)
    assert "# 25 finding(s) in 25 of 26 file(s)" in text
    assert refused.exit_code == 2 and "--top must be >= 1" in refused.output


def test_since_is_a_lookup_and_gets_everything(tmp_path: Path):
    root = _project(tmp_path)
    init_git_repo(root)
    git(root, "add", "pkg/clean.py")
    git(root, "commit", "-qm", "first")

    answer = _health(root, since="HEAD")

    assert (answer["findings_shown"], answer["findings_total"]) == (25, 25)


def test_a_cut_keeps_the_churn_and_suppression_totals(tmp_path: Path):
    """25 files in one commit, and `f00` in a second: (24*1*1 + 2*1) / 26 = 1.0.

    With one suppressed finding per file as well, the cut lists 2 of the 3.
    """
    root = _project(tmp_path)
    (root / "pkg" / "quiet.py").write_text(
        "".join(
            "# archy: disable=Excess Number of Function Arguments\n"
            f"def q{i}(a, b, c, d, e, f):\n    return 1\n"
            for i in range(3)
        )
    )
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "first")
    (root / "pkg" / "clean.py").write_text("x = 2\n")
    git(root, "commit", "-qam", "second")

    whole = _health(root, churn=True, top_n=100)
    cut = _health(root, churn=True, top_n=2)
    text = CliRunner().invoke(main, ["health", str(root), "--top", "2"]).stdout

    assert (cut["suppressed_shown"], cut["suppressed_total"]) == (2, 3)
    assert cut["findings_per_commit"] == whole["findings_per_commit"]
    assert cut["findings_per_commit"] != round(
        sum(f["commits"] * f["findings"] for f in cut["files"])
        / sum(f["commits"] for f in cut["files"]),
        3,
    )
    assert "3 suppressed by archy directive(s), 2 listed above" in text

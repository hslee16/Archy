"""An empty `--since` window is said so on a non-empty fused ranking too (#1215).

`what-to-refactor-next --since HEAD` ranks modules on structure alone because no
commit falls in the window, but printed `not a churn hotspot` per row and no
note, as if the churn lens had looked and found the files quiet. The control is
the same project without `--since`, where the lens ran and the claim stands.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs import run_what_to_refactor_next
from tests.git_helpers import git, init_git_repo


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`b` and `c` import `util`, `a` imports `b`: `b` clears the structural floor."""
    init_git_repo(tmp_path)
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "util.py").write_text("X = 1\n", encoding="utf-8")
    (pkg / "b.py").write_text("from app import util\n", encoding="utf-8")
    (pkg / "c.py").write_text("from app import util\n", encoding="utf-8")
    (pkg / "a.py").write_text("from app import b\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def _json(repo: Path, *args: str) -> dict:
    out = CliRunner().invoke(main, ["what-to-refactor-next", str(repo), *args, "--format", "json"])
    assert out.exit_code == 0, out.output
    return json.loads(out.output)


def test_an_empty_window_with_rows_carries_the_note_and_no_churn_claim(repo: Path):
    payload = _json(repo, "--since", "HEAD")
    assert payload["priorities"], "the fixture must leave structural rows to rank"
    assert "No commits in the --since window (HEAD)" in payload["note"]
    assert "ranked on structure alone" in payload["note"]
    for row in payload["priorities"]:
        assert "not a churn hotspot" not in row["rationale"]
        assert "did not run" in row["rationale"]


def test_text_header_says_the_ranking_is_structural_only(repo: Path):
    out = CliRunner().invoke(main, ["what-to-refactor-next", str(repo), "--since", "HEAD"]).output
    assert "(structural-only: no commits in the --since window)" in out.splitlines()[0]


def test_mcp_carries_the_note_with_its_own_argument_and_the_same_rationale(repo: Path):
    payload = run_what_to_refactor_next(
        repo, lens="fused", top_n=10, since="HEAD", min_risk=0.0
    ).model_dump()
    assert payload["priorities"]
    # The tool takes `since`; `--since` is a flag this caller cannot pass (#1804).
    assert payload["note"] == (
        "No commits in the since window (HEAD), so the churn lens was not evaluated "
        "and these rows are ranked on structure alone. "
        "Widen the window or omit since to use full history."
    )
    assert all("not a churn hotspot" not in p["rationale"] for p in payload["priorities"])


def test_without_since_the_churn_lens_ran_and_the_claim_stands(repo: Path):
    payload = _json(repo)
    assert payload["note"] is None
    assert any("not a churn hotspot" in p["rationale"] for p in payload["priorities"])


def test_a_window_that_holds_the_commit_is_not_called_empty(repo: Path):
    payload = _json(repo, "--since", "2000-01-01")
    assert payload["priorities"]
    assert payload["note"] is None
    assert all("did not run" not in p["rationale"] for p in payload["priorities"])

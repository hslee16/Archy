"""#1372: a removed `required:` rule resolves its violation row, but no import was added.

`archy diff` must not tell the reader that the module now reaches the target.
"""

from __future__ import annotations

import json
from pathlib import Path

import networkx as nx
from click.testing import CliRunner

from archy.cli import main
from archy.diff import CycleSetDiff, DiffReport, ReachViolationSetDiff, ScoreDelta, ViolationSetDiff
from archy.diff_summary import summarize_diff
from archy.layers_models import ReachViolation, RequiredRule
from tests.git_helpers import git, init_git_repo

LAYERS = "layers:\n  app:\n    modules: [p.**]\n"
REQUIRED = "required:\n  - source: p.m\n    must_reach: p.must\n"


def _repo(
    tmp_path: Path, *, keep_rule: bool, add_import: bool, base_required: str = REQUIRED
) -> Path:
    """`p.m` fails its rule at HEAD; the working tree drops the rule or adds the import."""
    root = tmp_path / "repo"
    (root / "p").mkdir(parents=True)
    init_git_repo(root)
    for name in ("__init__.py", "m.py", "must.py"):
        (root / "p" / name).write_text("")
    (root / "archy.yaml").write_text(LAYERS + base_required)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    if not keep_rule:
        (root / "archy.yaml").write_text(LAYERS)
    if add_import:
        (root / "p" / "m.py").write_text("from p import must\n")
    return root


def _diff(root: Path, fmt: str) -> str:
    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD", "--format", fmt])
    assert result.exit_code == 0, result.output
    return result.output


def _reach_items(payload: dict) -> list[dict]:
    items = payload["summary"]["top_improvements"]
    return [i for i in items if i["kind"] == "required_reach_violation_resolved"]


def test_a_removed_rule_is_not_reported_as_now_reaching(tmp_path: Path):
    root = _repo(tmp_path, keep_rule=False, add_import=False)

    text = _diff(root, "text")
    assert "now reaches" not in text
    assert "  - no longer reported: p.m (rule: p.m must reach p.must)" in text.splitlines()

    (item,) = _reach_items(json.loads(_diff(root, "json")))
    assert "now reaches" not in item["description"]
    assert "now reaches" not in item["prompt"]
    assert item["description"] == (
        "required-reach violation no longer reported: p.m (rule: p.m must reach p.must)"
    )


def test_an_added_import_is_reported_the_same_way(tmp_path: Path):
    """The report row carries no cause, so a real fix reads the same, not as a claim."""
    fixed = _diff(_repo(tmp_path, keep_rule=True, add_import=True), "text")

    assert "  - no longer reported: p.m (rule: p.m must reach p.must)" in fixed.splitlines()


def test_a_narrowed_rule_names_the_old_rule_on_the_resolved_row(tmp_path: Path):
    """Narrowing `p.**` to `p.m` resolves the old rule's row and adds the same failure
    under the new rule; the resolved row must not read as if `p.m` now passes."""
    broad = "required:\n  - source: p.**\n    must_reach: p.must\n"
    root = _repo(tmp_path, keep_rule=True, add_import=False, base_required=broad)
    (root / "archy.yaml").write_text(LAYERS + REQUIRED)

    payload = json.loads(_diff(root, "json"))
    added = payload["required_violations"]["added"]
    assert [(v["module"], v["rule"]["source"]) for v in added] == [("p.m", "p.m")]
    resolved = [i for i in _reach_items(payload) if i["modules"] == ["p.m"]]
    assert [i["description"] for i in resolved] == [
        "required-reach violation no longer reported: p.m (rule: p.** must reach p.must)"
    ]
    assert "`p.** must reach p.must`" in resolved[0]["prompt"]
    assert "The failure of" not in resolved[0]["prompt"]

    text = _diff(root, "text").splitlines()
    assert "  - no longer reported: p.m (rule: p.** must reach p.must)" in text
    assert "  - no longer reported: p.m (rule: p.m must reach p.must)" not in text


def test_the_summary_of_a_whole_rule_row_does_not_say_it_can_be_checked_again():
    rule = RequiredRule(source="@entrypoints", must_reach="p.must")
    report = DiffReport(
        score_delta=ScoreDelta(
            overall=0, modularity=0, acyclicity=0, depth=0, equality=0, complexity=0
        ),
        cycles=CycleSetDiff(),
        violations=ViolationSetDiff(),
        required_violations=ReachViolationSetDiff(
            resolved=(ReachViolation(rule=rule, module=None, detail="dead"),)
        ),
    )

    (item,) = summarize_diff(report, nx.DiGraph()).top_improvements
    assert item.description == (
        "required-reach report that the rule could not fire is gone "
        "(@entrypoints must reach p.must)"
    )
    assert "checked again" not in item.prompt
    assert "evaluated again" not in item.prompt

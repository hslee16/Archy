"""`archy score --compare-to REF` (#604): findings added and resolved first, the score second.

Every repository is built here and each expectation is read off it by hand.

The base fixture holds one cycle (`a`, `b`) and one layer violation
(`low.x -> high.y`). The change removes the cycle and adds a second one
(`c`, `d`), so a count of cycles is 1 on both sides and only identity shows
that one was swapped for another.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import networkx as nx
import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_app import _load_graph_pair
from archy.cli_render_compare import _compare_to_markdown, _compare_to_text, _direction
from archy.cycles import Cycle
from archy.diff import (
    CycleSetDiff,
    DiffReport,
    ReachViolationSetDiff,
    ScoreDelta,
    SdpViolationSetDiff,
    ViolationSetDiff,
)
from archy.diff_summary import summarize_diff
from archy.health_models import Finding
from archy.layers_models import ReachViolation, RequiredRule, SdpViolation
from archy.mcp import create_server
from archy.mcp_runs import run_score_comparison
from archy.mcp_tool_descriptions import ARCHY_SCORE_DESCRIPTION
from archy.score_compare import (
    NO_CONFIG_NOTE,
    NOT_ANCESTOR_NOTE,
    RULES_CHANGED_NOTE,
    AxisScores,
    ScoreComparison,
    Surface,
    compare_to_ref,
    score_verdict,
)
from archy.score_compare_models import NOISE, TOLERANCE, fell, rose
from archy.smell_compare import SmellDiff
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

RULES = """layers:
  low:
    modules: ["pkg.low.**"]
  high:
    modules: ["pkg.high.**"]
forbid:
  - {from: low, to: high}
"""

BASE = {
    "archy.yaml": RULES,
    "pkg/__init__.py": "",
    "pkg/a.py": "from pkg import b\n",
    "pkg/b.py": "from pkg import a\n",
    "pkg/c.py": "from pkg import d\n",
    "pkg/d.py": "X = 1\n",
    "pkg/low/__init__.py": "",
    "pkg/low/x.py": "from pkg.high import y\n",
    "pkg/high/__init__.py": "",
    "pkg/high/y.py": "Y = 1\n",
}

# A module is only discovered inside a package.
ONE_MODULE = {"pkg/__init__.py": "", "pkg/m.py": "X = 1\n"}

CHANGE = {
    "pkg/b.py": "X = 1\n",
    "pkg/d.py": "from pkg import c\nX = 1\n",
    # Five parameters is the `Excess Number of Function Arguments` threshold.
    "pkg/low/x.py": "def f(a, b, c, d, e):\n    return a\n",
}


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


def _repo(root: Path, base: dict[str, str], change: dict[str, str]) -> Path:
    root.mkdir()
    init_git_repo(root)
    _write(root, base)
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", "base")
    _write(root, change)
    return root


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path / "repo", BASE, CHANGE)


def _run(repo: Path, *args: str):
    return CliRunner().invoke(main, ["score", str(repo), *args])


def _json(repo: Path, ref: str = "HEAD") -> dict:
    result = _run(repo, "--compare-to", ref, "--format", "json")
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def _text(repo: Path, fmt: str, ref: str = "HEAD") -> str:
    result = _run(repo, "--compare-to", ref, "--format", fmt)
    assert result.exit_code == 0, result.output
    return result.stdout


def _members(comparison: dict, side: str) -> list[list[str]]:
    return [sorted(c["modules"]) for c in comparison["cycles"][side]]


def test_findings_are_added_and_resolved_by_identity(repo: Path):
    c = _json(repo)["comparison"]

    assert c["compared"] is True and c["not_compared"] is None
    assert _members(c, "added") == [["pkg.c", "pkg.d"]]
    assert _members(c, "resolved") == [["pkg.a", "pkg.b"]]
    assert [v["source"] for v in c["violations"]["resolved"]] == ["pkg.low.x"]
    assert [f["function"] for f in c["smells"]["gained"]] == ["f"]
    # Added: one cycle and one smell. Resolved: one cycle and one violation.
    assert (c["findings_added"], c["findings_resolved"]) == (2, 2)


def test_the_delta_is_current_minus_base_and_the_base_is_the_ref(repo: Path, tmp_path: Path):
    """The base numbers must be the ones a plain `score` of the base tree gives."""
    alone = _repo(tmp_path / "alone", BASE, {})
    base_score = json.loads(_run(alone, "--format", "json").stdout)
    payload = _json(repo)
    c = payload["comparison"]

    assert c["base"]["overall"] == pytest.approx(base_score["overall"])
    assert c["current"]["overall"] == payload["overall"]
    assert c["base"]["overall"] != c["current"]["overall"]  # the fixture moves the score
    assert c["delta"]["overall"] == pytest.approx(c["current"]["overall"] - c["base"]["overall"])
    assert c["verdict"] == score_verdict(c["current"]["overall"] - c["base"]["overall"])
    assert c["base_modules"] == base_score["modules_scanned"]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (0.0, "no change"),
        (0.0004, "no change"),
        (0.0005, "no change"),
        (0.0006, "improved"),
        (-0.0004, "no change"),
        (-0.0005, "no change"),
        (-0.0006, "slight drop"),
        (-0.0199, "slight drop"),
        (-0.02, "slight drop"),
        (-0.0201, "regression"),
        (-0.3, "regression"),
    ],
)
def test_the_noise_band_and_tolerance(change: float, expected: str):
    assert score_verdict(change) == expected


def _script():
    script = Path(__file__).parent.parent / "scripts" / "archy_score_delta.py"
    spec = importlib.util.spec_from_file_location("score_delta_script", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_constants_match_the_script_that_still_posts_archys_own_comment():
    module = _script()

    assert (NOISE, TOLERANCE) == (module.NOISE, module.TOLERANCE) == (0.0005, 0.02)


@pytest.mark.parametrize("fmt", ["text", "markdown"])
def test_findings_come_before_the_score(repo: Path, fmt: str):
    out = _text(repo, fmt)
    payload = _json(repo)["comparison"]

    score_at = out.index("# score:" if fmt == "text" else "### Score")
    for row in ("cycle: ", "layer violation: ", "smell: "):
        assert out.index(row) < score_at
    assert "2 added, 2 resolved" in out
    assert f"{payload['base']['overall']:.4f} -> {payload['current']['overall']:.4f}" in out
    assert payload["verdict"] in out
    assert f"{payload['base_modules']}" in out


def test_markdown_puts_each_finding_under_the_side_it_is_on(repo: Path):
    out = _text(repo, "markdown")
    added, resolved = out.split("Resolved (2):")

    assert "Added (2):" in added
    assert "- cycle: `pkg.c`, `pkg.d`" in added
    assert "`pkg/low/x.py:1` `f`: Excess Number of Function Arguments" in added
    assert "- cycle: `pkg.a`, `pkg.b`" in resolved
    assert "- layer violation: `pkg.low.x -> pkg.high.y` (rule `low -> high`)" in resolved


def test_a_newly_added_violation_is_listed_with_its_line(tmp_path: Path):
    clean = {**BASE, "pkg/low/x.py": "X = 1\n"}
    root = _repo(tmp_path / "repo", clean, {"pkg/low/x.py": BASE["pkg/low/x.py"]})

    out = _text(root, "markdown")

    assert "- layer violation: `pkg/low/x.py:1` `pkg.low.x -> pkg.high.y`" in out


def test_markdown_caps_a_long_list_and_says_how_many_are_left(tmp_path: Path):
    """22 new functions over the argument threshold: 20 are listed, 2 counted."""
    many = "".join(f"def f{i}(a, b, c, d, e):\n    return a\n\n\n" for i in range(22))
    root = _repo(tmp_path / "repo", ONE_MODULE, {"pkg/m.py": many})

    out = _text(root, "markdown")

    assert "Added (22):" in out
    assert out.count("- smell: ") == 20
    assert "- ... and 2 more not shown" in out


def test_comparing_reports_and_never_fails(repo: Path):
    """New findings and a worse score still exit 0."""
    payload = _json(repo)["comparison"]
    assert payload["findings_added"] > 0

    assert _run(repo, "--compare-to", "HEAD").exit_code == 0
    assert not (repo / ".archy" / "history.jsonl").exists()


def test_an_unchanged_tree_is_short_and_says_no_change(tmp_path: Path):
    root = _repo(tmp_path / "repo", BASE, {})

    c = _json(root)["comparison"]
    out = _text(root, "markdown")

    assert (c["findings_added"], c["findings_resolved"], c["verdict"]) == (0, 0, "no change")
    assert "0 added, 0 resolved" in out
    assert "Added (" not in out and "Resolved (" not in out


# A base that cannot be compared says why, and never reads as "no change".

NOT_COMPARABLE = {
    "no module at the ref": ({"README.md": "x"}, ONE_MODULE, "no Python module was found"),
    "base config is broken": (
        {**ONE_MODULE, "archy.yaml": "layers: [\n"},
        {"archy.yaml": "layers: {}\n"},
        "could not be scanned",
    ),
}


@pytest.mark.parametrize("case", sorted(NOT_COMPARABLE))
def test_a_base_that_cannot_be_compared_says_why_on_every_surface(tmp_path: Path, case: str):
    base, change, reason = NOT_COMPARABLE[case]
    root = _repo(tmp_path / "repo", base, change)

    payload = _json(root)
    c = payload["comparison"]
    text = _text(root, "text")
    markdown = _text(root, "markdown")
    wire = run_score_comparison(root, "HEAD").model_dump()["comparison"]

    for side in (c, wire):
        assert side["compared"] is False
        assert reason in side["not_compared"]
        assert side["base"] is None and side["delta"] is None and side["verdict"] is None
        assert side["findings_added"] is None and side["findings_resolved"] is None
        assert side["current"]["overall"] == payload["overall"]
    assert "NOT COMPARED" in text and reason in text
    assert "**Not compared:**" in markdown and reason in markdown
    assert f"**{payload['overall']:.4f}**" in markdown
    for out in (text, markdown):
        assert "no change" not in out
        assert "0 added" not in out


def test_the_reason_names_files_relative_to_the_checkout(tmp_path: Path):
    base, change, _ = NOT_COMPARABLE["base config is broken"]
    root = _repo(tmp_path / "repo", base, change)

    reason = _json(root)["comparison"]["not_compared"]

    assert "archy.yaml" in reason
    assert "archy-at-ref-" not in reason


def test_a_current_tree_with_no_module_is_not_an_improvement(tmp_path: Path):
    """Its score is a vacuous 1.000, which would otherwise read as a gain over any base."""
    root = _repo(tmp_path / "repo", ONE_MODULE, {})
    for name in ONE_MODULE:
        (root / name).unlink()

    c = _json(root)["comparison"]

    assert c["compared"] is False and c["verdict"] is None
    assert "0 internal modules" in c["not_compared"]
    assert any("vacuous" in note for note in c["notes"])


def test_a_ref_that_is_not_a_commit_is_refused(repo: Path):
    result = _run(repo, "--compare-to", "no-such-ref", "--format", "markdown")

    assert result.exit_code == 2
    assert "'no-such-ref' is not a git ref" in result.output
    assert "Architecture compared" not in result.output
    with pytest.raises(ValueError, match="'no-such-ref' is not a git ref"):
        run_score_comparison(repo, "no-such-ref")


def test_outside_git_the_refusal_names_the_option_that_was_passed(tmp_path: Path):
    _write(tmp_path, ONE_MODULE)

    result = _run(tmp_path, "--compare-to", "HEAD")

    assert result.exit_code == 2
    assert "--compare-to compares against a git ref" in result.output
    with pytest.raises(ValueError, match="compare_to compares against a git ref"):
        run_score_comparison(tmp_path, "HEAD")


@pytest.mark.parametrize(
    ("args", "named"),
    [
        (["--strict"], "--strict"),
        (["--strict-tolerance", "0.02"], "--strict-tolerance"),
        (["--record"], "--record"),
        (["--all"], "--all"),
    ],
)
def test_the_cli_refuses_to_combine_a_comparison_with_a_gate(
    repo: Path, args: list[str], named: str
):
    result = _run(repo, "--compare-to", "HEAD", *args)

    assert result.exit_code == 2
    assert f"cannot be combined with {named}." in result.output


def test_markdown_without_a_ref_is_refused(repo: Path):
    result = _run(repo, "--format", "markdown")

    assert result.exit_code == 2
    assert "pass --compare-to REF" in result.output


def test_a_plain_score_carries_no_comparison(repo: Path):
    payload = json.loads(_run(repo, "--format", "json").stdout)

    assert "comparison" not in payload


def test_a_removed_rule_is_not_presented_as_a_clean_fix(tmp_path: Path):
    """The import is still there; only the rule went, so the violation "resolves"."""
    root = _repo(tmp_path / "repo", BASE, {"archy.yaml": RULES.split("forbid:")[0]})

    c = _json(root)["comparison"]

    assert [v["source"] for v in c["violations"]["resolved"]] == ["pkg.low.x"]
    assert RULES_CHANGED_NOTE in c["notes"]
    assert RULES_CHANGED_NOTE in _text(root, "markdown")


def test_a_changed_sdp_setting_counts_as_a_rule_change(tmp_path: Path):
    root = _repo(tmp_path / "repo", BASE, {"archy.yaml": RULES + "sdp:\n  enabled: true\n"})

    assert RULES_CHANGED_NOTE in _json(root)["comparison"]["notes"]


def test_the_same_rules_carry_no_rule_note(repo: Path):
    notes = _json(repo)["comparison"]["notes"]

    assert RULES_CHANGED_NOTE not in notes and NO_CONFIG_NOTE not in notes


def test_no_config_says_the_rules_were_not_checked(tmp_path: Path):
    root = _repo(tmp_path / "repo", ONE_MODULE, {})

    assert NO_CONFIG_NOTE in _json(root)["comparison"]["notes"]
    assert f"# note: {NO_CONFIG_NOTE}" in _text(root, "text")


def test_a_file_unreadable_at_the_ref_is_named(tmp_path: Path):
    root = _repo(
        tmp_path / "repo",
        {**ONE_MODULE, "pkg/broken.py": "def (:\n    pass\n"},
        {"pkg/broken.py": "X = 2\n"},
    )

    c = _json(root)["comparison"]

    assert c["base_unparsed_files"] == ["pkg/broken.py"]  # the fixture does not parse at HEAD
    assert c["unparsed_files"] == []
    assert "did not parse cleanly at `HEAD`: `pkg/broken.py`" in _text(root, "markdown")
    assert "did not parse cleanly at HEAD: pkg/broken.py" in _text(root, "text")


def test_mcp_returns_the_same_comparison_as_the_cli(repo: Path):
    _, wire = call_tool(create_server(), "archy_score", {"path": str(repo), "compare_to": "HEAD"})
    cli = _json(repo)

    assert wire is not None
    body = wire.get("result", wire)
    assert body["comparison"]["findings_added"] == 2
    assert body["comparison"] == cli["comparison"]
    assert body["overall"] == cli["overall"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"strict": True}, "cannot be combined with strict\\."),
        ({"strict_tolerance": 0.5}, "cannot be combined with strict_tolerance\\."),
        ({"record": True}, "cannot be combined with record\\."),
        ({"internal_only": False}, "cannot be combined with internal_only=False\\."),
        ({"view": "history"}, "compare_to needs view='current'"),
    ],
)
def test_mcp_refuses_to_combine_a_comparison_with_a_gate(repo: Path, args: dict, message: str):
    with pytest.raises(Exception, match=message):
        call_tool(create_server(), "archy_score", {"path": str(repo), "compare_to": "HEAD", **args})
    assert not (repo / ".archy" / "history.jsonl").exists()


def test_a_broken_current_config_is_an_error_and_not_a_comparison(tmp_path: Path):
    root = _repo(tmp_path / "repo", ONE_MODULE, {"archy.yaml": "layers: [\n"})

    result = _run(root, "--compare-to", "HEAD")

    assert result.exit_code == 2
    assert result.output.startswith("Error:")


OVERLAPPING = (
    'layers:\n  one:\n    modules: ["pkg.**"]\n  two:\n    modules: ["pkg.m"]\n'
    "forbid:\n  - {from: one, to: two}\n"
)
# A layer match happens along an import, so the overlap needs one to be seen.
ONE_IMPORT = {**ONE_MODULE, "pkg/m.py": "from pkg import n\n", "pkg/n.py": "X = 1\n"}
ONE_LAYER = 'layers:\n  one:\n    modules: ["pkg.**"]\n'


def test_overlapping_layers_in_the_current_tree_are_a_one_line_error(tmp_path: Path):
    """This config parses; it only fails once a module is matched against it."""
    root = _repo(tmp_path / "repo", ONE_IMPORT, {"archy.yaml": OVERLAPPING})

    result = _run(root, "--compare-to", "HEAD")

    assert result.exit_code == 2
    assert result.output.startswith("Error:") and "pkg.m" in result.output


def test_overlapping_layers_at_the_ref_are_a_reason_not_to_compare(tmp_path: Path):
    base = {**ONE_IMPORT, "archy.yaml": OVERLAPPING}
    root = _repo(tmp_path / "repo", base, {"archy.yaml": ONE_LAYER})

    c = _json(root)["comparison"]

    assert c["compared"] is False
    assert "could not be scanned" in c["not_compared"] and "pkg.m" in c["not_compared"]


def _comparison_of(**fields) -> ScoreComparison:
    axes = AxisScores(
        overall=0.5, modularity=0.5, acyclicity=0.5, depth=0.5, equality=0.5, complexity=0.5
    )
    flat = ScoreDelta(overall=0, modularity=0, acyclicity=0, depth=0, equality=0, complexity=0)
    defaults = {
        "ref": "HEAD",
        "current": axes,
        "base": axes,
        "delta": flat,
        "verdict": "no change",
        "current_modules": 1,
        "base_modules": 1,
    }
    return ScoreComparison.model_validate({**defaults, **fields})


def _finding(function: str = "f") -> Finding:
    return Finding(
        path="m.py", function=function, line=3, smell="S", value=9, threshold=5, unit="parameters"
    )


def test_sdp_and_newly_suppressed_findings_are_rendered_and_counted():
    sdp = SdpViolation(
        source="a",
        target="b",
        source_instability=0.1,
        target_instability=0.9,
        lines=(7,),
        path="a.py",
    )
    c = _comparison_of(
        sdp_violations=SdpViolationSetDiff(added=(sdp,)),
        smells=SmellDiff(newly_suppressed=(_finding("hidden"),)),
    )

    for out in (_compare_to_text(c), _compare_to_markdown(c)):
        assert "stable-dependencies violation: " in out
        assert "Newly hidden by" in out and "hidden" in out
    assert "`a.py:7` `a -> b`" in _compare_to_markdown(c)
    # A suppression is neither added nor resolved.
    assert (c.findings_added, c.findings_resolved) == (1, 0)


def test_a_cleared_smell_is_counted_and_listed_as_resolved():
    c = _comparison_of(smells=SmellDiff(cleared=(_finding("gone"),)))

    assert (c.model_dump()["findings_added"], c.model_dump()["findings_resolved"]) == (0, 1)
    added_part, resolved_part = _compare_to_markdown(c).split("Resolved (1):")
    assert "gone" in resolved_part and "gone" not in added_part


def test_markdown_keeps_a_name_from_the_project_inside_its_code_span():
    c = _comparison_of(smells=SmellDiff(gained=(_finding("x`\n@someone"),)))

    assert "`x @someone`" in _compare_to_markdown(c)


def test_a_resolved_row_for_a_whole_rule_does_not_claim_a_fix():
    rule = RequiredRule(source="pkg.cmd.*", must_reach="pkg.must", reason="r")
    dead = ReachViolation(rule=rule, module=None, detail="d")
    c = _comparison_of(required_violations=ReachViolationSetDiff(resolved=(dead,)))

    out = _compare_to_markdown(c)
    assert (
        "the report that the rule `pkg.cmd.*` must reach `pkg.must` could not fire is gone"
    ) in out
    assert "is no longer reported" not in out


def test_a_regression_says_how_large_a_drop_earns_the_name():
    c = _comparison_of(verdict=score_verdict(-0.1))

    for out in (_compare_to_text(c), _compare_to_markdown(c)):
        assert "regression (a drop of more than 0.02)" in out


def test_markdown_names_only_the_first_members_of_a_large_cycle():
    members = tuple(f"m{i:02d}" for i in range(13))
    c = _comparison_of(cycles=CycleSetDiff(added=(Cycle(modules=members, edges=()),)))

    assert "`m09` and 3 more" in _compare_to_markdown(c)
    assert "m10" not in _compare_to_markdown(c)
    assert "m12" in _compare_to_text(c)


def test_required_reach_findings_are_listed_both_ways(tmp_path: Path):
    """`pkg.m` stops importing `pkg.must`, and later imports it again."""
    rules = 'layers:\n  all:\n    modules: ["pkg.**"]\nrequired:\n'
    rules += '  - {source: "pkg.m", must_reach: "pkg.must", reason: r}\n'
    imports = "from pkg import must\n"
    base = {**ONE_MODULE, "archy.yaml": rules, "pkg/must.py": "X = 1\n", "pkg/m.py": imports}
    root = _repo(tmp_path / "repo", base, {"pkg/m.py": "X = 1\n"})

    c = _json(root)["comparison"]

    assert [v["module"] for v in c["required_violations"]["added"]] == ["pkg.m"]
    assert c["findings_added"] == 1
    assert "- required reach: `" in _text(root, "markdown")

    git(root, "commit", "-q", "-a", "-m", "broken")
    _write(root, {"pkg/m.py": imports})

    assert _json(root)["comparison"]["findings_resolved"] == 1
    assert (
        "- required reach: the failure of `pkg.m` to reach `pkg.must` is no longer reported"
    ) in _text(root, "markdown")


def test_a_file_that_could_not_be_measured_for_smells_is_noted(tmp_path: Path):
    """A `disable` naming no smell makes the file unmeasurable."""
    directive = "# archy: disable=Nonsense\nX = 1\n"
    root = _repo(tmp_path / "repo", ONE_MODULE, {"pkg/m.py": directive})

    c = _json(root)["comparison"]

    assert [s["path"] for s in c["smells"]["skipped"]] == ["pkg/m.py"]  # the fixture is skipped
    assert any("could not be measured for smells on at least one side" in n for n in c["notes"])


# Text from the project or the ref must not become live markup or a mention.


def _outside_code_spans(markdown: str) -> str:
    return re.sub(r"`[^`\n]*`", "", markdown)


def test_markdown_quotes_a_ref_named_like_a_mention_or_a_tag(tmp_path: Path):
    root = _repo(tmp_path / "repo", {**ONE_MODULE, "pkg/broken.py": "def (:\n    pass\n"}, {})
    git(root, "branch", "@octocat<img>")

    out = _text(root, "markdown", ref="@octocat<img>")

    assert "did not parse cleanly at `@octocat<img>`" in out  # the label is reached
    assert "@octocat" not in _outside_code_spans(out)
    assert "<img>" not in _outside_code_spans(out)


def test_markdown_quotes_the_directories_a_namespace_warning_names(tmp_path: Path):
    """`ns` has no `__init__.py`, so `import ns.core` resolves to nothing."""
    base = {
        **ONE_MODULE,
        "@octocat/src/ns/core/__init__.py": "",
        # The reason lists package names outside any backticks of its own.
        "@octocat/src/ns/@team/__init__.py": "",
        "pkg/m.py": "import ns.core\n",
    }
    root = _repo(tmp_path / "repo", base, {})

    c = _json(root)["comparison"]
    out = _text(root, "markdown")

    (warning,) = c["namespace_warnings"]
    assert "@octocat/src/ns" in warning and "@team" in warning  # the fixture produces the gap
    assert not any("@octocat" in note for note in c["notes"])
    assert "@octocat/src/ns" in out
    assert "@octocat" not in _outside_code_spans(out)
    assert "@team" in out and "@team" not in _outside_code_spans(out)
    assert out.rstrip().count("roots: [@octocat/src/ns]") == 1  # quoted whole, not capped
    assert f"# warning: {warning}" in _text(root, "text")


# A resolved required-reach row claims only that the failure is gone.

REQUIRED = (
    'layers:\n  all:\n    modules: ["pkg.**"]\nrequired:\n'
    '  - {source: "pkg.cmd.*", must_reach: "pkg.must", reason: r}\n'
)


@pytest.mark.parametrize("how", ["the rule is removed", "the module is deleted"])
def test_a_resolved_required_reach_row_does_not_claim_a_fix(tmp_path: Path, how: str):
    # `good` keeps the rule alive once the failing module is gone.
    base = {
        **ONE_MODULE,
        "archy.yaml": REQUIRED,
        "pkg/must.py": "X = 1\n",
        "pkg/cmd/__init__.py": "",
        "pkg/cmd/bad.py": "X = 1\n",
        "pkg/cmd/good.py": "from pkg import must\n",
    }
    removed = how == "the rule is removed"
    root = _repo(tmp_path / "repo", base, {"archy.yaml": ONE_LAYER} if removed else {})
    if not removed:
        (root / "pkg" / "cmd" / "bad.py").unlink()

    resolved = _json(root)["comparison"]["required_violations"]["resolved"]
    assert [v["module"] for v in resolved] == ["pkg.cmd.bad"]  # the row exists
    for fmt in ("text", "markdown"):
        out = _text(root, fmt)
        assert "is no longer reported" in out
        assert "now reaches" not in out and "can be checked again" not in out


# A ref that cannot be extracted is a reason, never a traceback.


def _commit_link(root: Path, name: str, target: str) -> None:
    """A committed symlink, written through git so no filesystem link is needed."""
    sha = subprocess.run(
        ["git", "-C", str(root), "hash-object", "-w", "--stdin"],
        input=target,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    git(root, "update-index", "--add", "--cacheinfo", f"120000,{sha},{name}")
    git(root, "commit", "-q", "-m", "link")


def _unextractable(tmp_path: Path, how: str) -> tuple[Path, str]:
    if how == "empty tree":
        return _repo(tmp_path / "repo", {}, ONE_MODULE), "is its tree empty?"
    root = _repo(tmp_path / "repo", ONE_MODULE, {})
    _commit_link(root, "pkg/outside", "../../outside")
    return root, "pkg/outside"


@pytest.mark.parametrize("how", ["empty tree", "link out of the tree"])
def test_a_ref_that_cannot_be_extracted_is_not_compared(tmp_path: Path, how: str):
    root, reason = _unextractable(tmp_path, how)

    c = _json(root)["comparison"]
    wire = run_score_comparison(root, "HEAD").model_dump()["comparison"]

    for side in (c, wire):
        assert side["compared"] is False and side["verdict"] is None
        assert "could not extract 'HEAD' from git" in side["not_compared"]
        assert reason in side["not_compared"]


@pytest.mark.parametrize("how", ["empty tree", "link out of the tree"])
def test_diff_since_a_ref_that_cannot_be_extracted_is_a_one_line_error(tmp_path: Path, how: str):
    root, reason = _unextractable(tmp_path, how)

    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD"])

    assert result.exit_code == 2
    assert result.output.startswith("Error: could not extract 'HEAD' from git")
    assert reason in result.output
    assert isinstance(result.exception, SystemExit)


def test_a_rule_that_can_fire_now_and_fails_is_not_also_called_passing(tmp_path: Path):
    """No module matches the rule at the base; the one added now does not reach the target."""
    base = {**ONE_MODULE, "archy.yaml": REQUIRED, "pkg/must.py": "X = 1\n"}
    added = {"pkg/cmd/__init__.py": "", "pkg/cmd/bad.py": "X = 1\n"}
    root = _repo(tmp_path / "repo", base, added)

    c = _json(root)["comparison"]
    out = _text(root, "markdown")

    assert [v["module"] for v in c["required_violations"]["added"]] == ["pkg.cmd.bad"]
    assert [v["module"] for v in c["required_violations"]["resolved"]] == [None]  # both rows
    assert "could not fire is gone" in out
    assert "to reach `pkg.must` is no longer reported" not in out


def test_a_name_this_filesystem_cannot_hold_is_a_reason_and_not_a_traceback(tmp_path: Path):
    """300 characters is over the filename limit; git stores it without writing the file."""
    root = _repo(tmp_path / "repo", ONE_MODULE, {})
    sha = subprocess.run(
        ["git", "-C", str(root), "hash-object", "-w", "--stdin"],
        input="x",
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    git(root, "update-index", "--add", "--cacheinfo", f"100644,{sha},pkg/{'n' * 300}")
    git(root, "commit", "-q", "-m", "long name")

    c = _json(root)["comparison"]
    result = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD"])

    assert c["compared"] is False
    assert "could not extract 'HEAD' from git" in c["not_compared"]
    assert result.exit_code == 2 and isinstance(result.exception, SystemExit)
    assert result.output.startswith("Error: could not extract 'HEAD' from git")
    # The refused file is named as the repository has it, not inside the temporary copy.
    for message in (c["not_compared"], result.output):
        assert f"'pkg/{'n' * 300}'" in message
        assert "archy-at-ref-" not in message


def test_markdown_does_not_link_archys_ticket_numbers_to_the_readers_issues(repo: Path):
    c = _json(repo)["comparison"]
    markdown = _text(repo, "markdown")

    assert any("#1160" in note for note in c["notes"])  # the note is there, and JSON keeps it bare
    assert "`#1160`" in markdown
    assert not re.search(r"#\d", _outside_code_spans(markdown))
    assert "#1160" in _text(repo, "text") and "`#1160`" not in _text(repo, "text")


def test_a_negated_ref_is_refused_like_any_other_non_commit(repo: Path):
    result = _run(repo, "--compare-to", "^HEAD")

    assert result.exit_code == 2
    assert "'^HEAD' is not a git ref" in result.output
    assert "NOT COMPARED" not in result.output
    with pytest.raises(Exception, match=r"'\^HEAD' is not a git ref"):
        call_tool(create_server(), "archy_score", {"path": str(repo), "compare_to": "^HEAD"})


# A file nobody could read puts a caution beside the verdict.


@pytest.mark.parametrize("side", ["base", "current"])
def test_an_unparsed_file_is_cautioned_beside_the_verdict(tmp_path: Path, side: str):
    broken = {"pkg/broken.py": "def (:\n    pass\n"}
    fine = {"pkg/broken.py": "X = 2\n"}
    first, then = (broken, fine) if side == "base" else (fine, broken)
    root = _repo(tmp_path / "repo", {**ONE_MODULE, **first}, then)

    c = _json(root)["comparison"]
    wire = run_score_comparison(root, "HEAD").model_dump()["comparison"]

    assert c["verdict_caveat"].startswith("1 unread path(s)")
    assert wire["verdict_caveat"] == c["verdict_caveat"]
    caution = f"(CAUTION: {c['verdict_caveat']})"
    for fmt, verdict_line, count_line in (
        ("text", "# score: ", "# findings: "),
        ("markdown", "**Overall: ", " resolved**"),
    ):
        lines = _text(root, fmt).splitlines()
        assert [ln.endswith(caution) for ln in lines if verdict_line in ln] == [True]
        assert [ln.endswith(caution) for ln in lines if count_line in ln] == [True]


def test_a_comparison_with_nothing_unread_carries_no_caution(repo: Path):
    assert _json(repo)["comparison"]["verdict_caveat"] is None
    assert "CAUTION" not in _text(repo, "markdown")


# The ref's tip is not where the branch left it.


def test_a_ref_that_is_not_an_ancestor_of_head_is_noted(tmp_path: Path):
    root = _repo(tmp_path / "repo", ONE_MODULE, {})
    git(root, "checkout", "-q", "-b", "other")
    git(root, "commit", "-q", "--allow-empty", "-m", "moved on")
    git(root, "checkout", "-q", "main")
    git(root, "commit", "-q", "--allow-empty", "-m", "this branch")

    assert NOT_ANCESTOR_NOTE in _json(root, "other")["comparison"]["notes"]
    assert NOT_ANCESTOR_NOTE in _text(root, "markdown", ref="other")
    assert NOT_ANCESTOR_NOTE not in _json(root, "HEAD~1")["comparison"]["notes"]


def test_an_exclude_change_is_named_as_a_possible_cause(tmp_path: Path):
    """Excluding the cycle's directory "resolves" it with the code untouched."""
    base = {
        **ONE_MODULE,
        "archy.yaml": ONE_LAYER,
        "pkg/old/__init__.py": "",
        "pkg/old/a.py": "from pkg.old import b\n",
        "pkg/old/b.py": "from pkg.old import a\n",
    }
    root = _repo(tmp_path / "repo", base, {"archy.yaml": ONE_LAYER + "exclude: [old]\n"})

    c = _json(root)["comparison"]

    assert _members(c, "resolved") == [["pkg.old.a", "pkg.old.b"]]
    assert RULES_CHANGED_NOTE in c["notes"]
    for word in ("`exclude:`", "cycles", "smells", "violations", "score"):
        assert word in RULES_CHANGED_NOTE


def test_the_mcp_description_says_which_tolerance_is_refused():
    assert "no non-default strict_tolerance" in ARCHY_SCORE_DESCRIPTION


@pytest.mark.parametrize("compared", [True, False])
def test_the_markdown_tables_leave_acyclicity_out_and_the_terminal_keeps_it(compared: bool):
    blank = {"not_compared": "no base", "base": None, "delta": None, "verdict": None}
    c = _comparison_of(**({} if compared else blank))

    markdown = _compare_to_markdown(c)

    assert "| modularity |" in markdown
    assert "| acyclicity |" not in markdown
    assert "acyclicity" in _compare_to_text(c)


def test_the_base_comes_from_the_loader_the_caller_passes(repo: Path):
    def scan(_folder: Path) -> dict:
        return {}

    asked: list[tuple] = []

    def loader(path, ref, load_pair, scan_options):
        asked.append((path, ref, load_pair(path), scan_options))
        raise ValueError("the injected loader was asked")

    surface = Surface(
        load_pair=_load_graph_pair, scan=scan, option="--compare-to", load_baseline=loader
    )
    comparison = compare_to_ref(repo, "HEAD", surface).comparison

    [(path, ref, (graph, _full), scan_options)] = asked
    assert (path, ref, scan_options) == (repo, "HEAD", scan)
    assert len(graph) > 0  # the pair it was handed scans the folder
    assert comparison.not_compared is not None
    assert comparison.not_compared.endswith("the injected loader was asked")


@pytest.mark.parametrize(
    ("base", "head", "expected"),
    [
        # Each difference is a threshold in decimal and misses it in binary (#1750).
        (0.03, 0.01, "slight drop"),
        (0.62, 0.60, "slight drop"),
        (0.0006, 0.0011, "no change"),
        (0.0011, 0.0006, "no change"),
    ],
)
def test_a_change_exactly_on_a_threshold_is_judged_as_written(
    base: float, head: float, expected: str
):
    change = head - base
    assert change not in (-TOLERANCE, NOISE, -NOISE)  # the fixture does miss
    assert score_verdict(change) == expected
    assert _direction(change) == ("down" if expected == "slight drop" else "unchanged")

    delta = ScoreDelta(**dict.fromkeys(ScoreDelta.model_fields, change))
    summary = summarize_diff(
        DiffReport(cycles=CycleSetDiff(), violations=ViolationSetDiff(), score_delta=delta),
        nx.DiGraph(),
    )
    assert bool(summary.top_regressions) == (expected == "slight drop")
    assert not summary.top_improvements
    assert expected in _script()._verdict(change)


def test_a_change_past_the_noise_band_still_counts():
    assert (rose(0.0006), fell(-0.0006), rose(-0.0006), fell(0.0006)) == (True, True, False, False)

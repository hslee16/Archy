"""The `health:` block of archy.yaml (#873 phase 2): thresholds, `enabled`, and what is reported.

Sources are sized by hand. `WIDE` has five parameters, so one Excess Number of
Function Arguments finding at the default of 5. `COND` has a three-operand `and`, which
is two boolean operators, so one Complex Conditional finding at the default of 2.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.health import SMELL_ARGUMENTS, SMELL_CONDITIONAL, SMELL_LARGE, compute_health
from archy.layers import LayerConfigError, load_config
from archy.layers_config import health_thresholds
from archy.mcp_runs import run_health
from archy.smell_compare import SmellInventory, compare_smells
from archy.smell_diff import collect_smells
from archy.smell_thresholds import Thresholds

WIDE = "def wide(a, b, c, d, e):\n    return a\n"
COND = "def cond(a, b, c):\n    if a and b and c:\n        return 1\n"


def _project(tmp_path: Path, health: str = "", source: str = WIDE) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "m.py").write_text(source)
    (tmp_path / "archy.yaml").write_text(f"layers: {{}}\nforbid: []\n{health}")
    return tmp_path


def _rules(body: str) -> str:
    return "health:\n  smells:\n" + body


def test_no_health_block_means_the_defaults(tmp_path: Path):
    root = _project(tmp_path)
    assert health_thresholds(root) == Thresholds()
    assert health_thresholds(tmp_path / "pkg") == Thresholds()


def test_no_config_at_all_means_the_defaults(tmp_path: Path):
    assert health_thresholds(tmp_path) == Thresholds()


def test_a_threshold_and_an_off_switch_are_read(tmp_path: Path):
    root = _project(
        tmp_path,
        _rules(
            f"    {SMELL_ARGUMENTS}: {{threshold: 6}}\n"
            f"    {SMELL_CONDITIONAL}: {{enabled: false}}\n"
        ),
    )
    assert health_thresholds(root) == Thresholds(min_arguments=6, disabled=(SMELL_CONDITIONAL,))


def test_enabled_true_is_the_default_and_loosens_nothing(tmp_path: Path):
    root = _project(tmp_path, _rules(f"    {SMELL_LARGE}: {{enabled: true}}\n"))
    assert health_thresholds(root) == Thresholds()


@pytest.mark.parametrize(
    ("health", "needle"),
    [
        (_rules("    Large Methd: {threshold: 90}\n"), "Large Method"),
        (_rules(f"    {SMELL_LARGE}: {{treshold: 90}}\n"), "threshold"),
        (_rules(f"    {SMELL_LARGE}: {{threshold: 0}}\n"), "positive whole number"),
        (_rules(f"    {SMELL_LARGE}: {{threshold: true}}\n"), "positive whole number"),
        (_rules(f"    {SMELL_LARGE}: {{threshold: '90'}}\n"), "positive whole number"),
        (_rules(f"    {SMELL_LARGE}: {{enabled: 'no'}}\n"), "true or false"),
        ("health:\n  smell: {}\n", "smells"),
        ("health: 3\n", "mapping"),
    ],
)
def test_a_malformed_health_block_is_refused_with_the_reason(
    tmp_path: Path, health: str, needle: str
):
    root = _project(tmp_path, health)
    with pytest.raises(LayerConfigError, match=needle):
        load_config(root / "archy.yaml")


def _health_on(tmp_path: Path, source: str, health: str = ""):
    sub = tmp_path / f"p{len(list(tmp_path.iterdir()))}"
    sub.mkdir()
    return compute_health(_project(sub, health, source))


def test_a_raised_threshold_stops_a_function_being_flagged_and_is_reported_as_loosened(
    tmp_path: Path,
):
    source = WIDE
    default = _health_on(tmp_path, source)
    assert [f.smell for f in default.findings] == [SMELL_ARGUMENTS]
    assert default.loosened == ()
    loosened = _health_on(tmp_path, source, _rules(f"    {SMELL_ARGUMENTS}: {{threshold: 6}}\n"))
    assert loosened.findings == ()
    assert loosened.loosened == (
        f"{SMELL_ARGUMENTS}: flagged from 6 parameters (default: flagged from 5 parameters)",
    )


def test_a_function_exactly_at_a_raised_threshold_is_still_flagged(tmp_path: Path):
    report = _health_on(tmp_path, WIDE, _rules(f"    {SMELL_ARGUMENTS}: {{threshold: 5}}\n"))
    assert len(report.findings) == 1
    assert report.loosened == ()


def test_a_switched_off_smell_is_not_flagged_and_is_named_as_loosened(tmp_path: Path):
    on = _health_on(tmp_path, COND)
    assert [f.smell for f in on.findings] == [SMELL_CONDITIONAL]
    off = _health_on(tmp_path, COND, _rules(f"    {SMELL_CONDITIONAL}: {{enabled: false}}\n"))
    assert off.findings == ()
    assert off.loosened == (
        f"{SMELL_CONDITIONAL}: switched off (default: flagged from 2 boolean operators)",
    )


def test_a_lowered_threshold_flags_more_and_is_not_a_loosening(tmp_path: Path):
    report = _health_on(
        tmp_path,
        "def f(a, b, c):\n    return a\n",
        _rules(f"    {SMELL_ARGUMENTS}: {{threshold: 3}}\n"),
    )
    assert [f.smell for f in report.findings] == [SMELL_ARGUMENTS]
    assert report.findings[0].threshold == 3
    assert report.loosened == ()


def test_the_cli_reads_the_block_and_prints_the_loosened_rule_in_text_and_json(tmp_path: Path):
    root = _project(tmp_path, _rules(f"    {SMELL_ARGUMENTS}: {{threshold: 6}}\n"))
    text = CliRunner().invoke(main, ["health", str(root)])
    assert text.exit_code == 0, text.output
    assert "warn:" not in text.output
    assert (
        f"loosened: {SMELL_ARGUMENTS}: flagged from 6 parameters "
        "(default: flagged from 5 parameters)"
    ) in text.output
    assert "1 rule(s) loosened by archy.yaml, listed above" in text.output
    payload = json.loads(CliRunner().invoke(main, ["health", str(root), "--format", "json"]).output)
    assert payload["findings_total"] == 0
    assert payload["loosened"] == [
        f"{SMELL_ARGUMENTS}: flagged from 6 parameters (default: flagged from 5 parameters)"
    ]


def test_the_cli_without_a_block_is_unchanged_and_says_nothing_of_loosening(tmp_path: Path):
    root = _project(tmp_path)
    result = CliRunner().invoke(main, ["health", str(root)])
    assert "warn:" in result.output
    assert "loosened" not in result.output


def test_a_malformed_block_is_a_one_line_cli_error(tmp_path: Path):
    root = _project(tmp_path, _rules("    Large Methd: {threshold: 90}\n"))
    result = CliRunner().invoke(main, ["health", str(root)])
    assert result.exit_code != 0
    assert "Large Method" in result.output
    assert "Traceback" not in result.output


def test_the_mcp_payload_carries_the_loosened_rule_on_the_wire(tmp_path: Path):
    root = _project(tmp_path, _rules(f"    {SMELL_ARGUMENTS}: {{enabled: false}}\n"))
    dumped = run_health(root).model_dump()
    assert dumped["findings"] == ()
    assert dumped["loosened"] == (
        f"{SMELL_ARGUMENTS}: switched off (default: flagged from 5 parameters)",
    )


def test_collect_smells_measures_with_the_given_limits(tmp_path: Path):
    root = _project(tmp_path)
    assert len(collect_smells(root).records) == 1
    inventory = collect_smells(root, thresholds=Thresholds(min_arguments=6))
    assert inventory.records == ()
    assert inventory.thresholds == Thresholds(min_arguments=6)


def test_a_baseline_under_other_limits_is_refused_naming_each_difference(tmp_path: Path):
    root = _project(tmp_path)
    baseline = collect_smells(root)
    current = collect_smells(
        root, thresholds=Thresholds(min_arguments=6, disabled=(SMELL_CONDITIONAL,))
    )
    diff = compare_smells(baseline, current)
    assert diff.not_compared == (
        "the baseline used different smell thresholds than `archy.yaml` sets now "
        f"({SMELL_ARGUMENTS}: flagged from 6 parameters now, flagged from 5 parameters in the "
        f"baseline; {SMELL_CONDITIONAL}: switched off now, flagged from 2 boolean operators in "
        "the baseline); re-run `archy snapshot`"
    )
    assert (diff.gained, diff.cleared) == ((), ())


def test_the_same_limits_on_both_sides_still_compare(tmp_path: Path):
    root = _project(tmp_path)
    limits = Thresholds(min_arguments=6)
    diff = compare_smells(
        collect_smells(root, thresholds=limits), collect_smells(root, thresholds=limits)
    )
    assert diff.compared


def _run(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_editing_the_block_after_a_snapshot_makes_diff_refuse_and_name_the_change(tmp_path: Path):
    root = _project(tmp_path)
    _run("snapshot", str(root))
    (root / "archy.yaml").write_text(
        "layers: {}\nforbid: []\n" + _rules(f"    {SMELL_ARGUMENTS}: {{threshold: 6}}\n")
    )
    smells = json.loads(_run("diff", str(root), "--format", "json"))["smells"]
    assert smells["compared"] is False
    assert f"{SMELL_ARGUMENTS}: flagged from 6 parameters now" in smells["not_compared"]
    assert (smells["gained"], smells["cleared"]) == ([], [])


def test_an_unchanged_block_after_a_snapshot_still_compares(tmp_path: Path):
    root = _project(tmp_path, _rules(f"    {SMELL_ARGUMENTS}: {{threshold: 6}}\n"))
    _run("snapshot", str(root))
    (root / "pkg" / "n.py").write_text("def wider(a, b, c, d, e, f):\n    return a\n")
    smells = json.loads(_run("diff", str(root), "--format", "json"))["smells"]
    assert smells["compared"] is True
    assert [f["function"] for f in smells["gained"]] == ["wider"]
    assert smells["gained"][0]["threshold"] == 6


def test_a_dormant_limit_on_a_smell_switched_off_on_both_sides_is_not_a_difference():
    off = (SMELL_ARGUMENTS,)
    before = Thresholds(min_arguments=6, disabled=off)
    after = Thresholds(min_arguments=9, disabled=off)
    assert after.differences(before) == ()
    assert compare_smells(
        SmellInventory(thresholds=before), SmellInventory(thresholds=after)
    ).compared

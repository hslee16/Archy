"""The smells block of the PR score comment (#1119), in `scripts/archy_score_delta.py`.

Every expectation is worked out by hand from the findings each test builds. The health
files are untrusted input from the PR's own code, so the loader's refusals are tested as
carefully as the rendering.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "archy_score_delta.py"
_spec = importlib.util.spec_from_file_location("archy_score_delta_smells", SCRIPT)
assert _spec is not None and _spec.loader is not None
asd = importlib.util.module_from_spec(_spec)
sys.modules["archy_score_delta_smells"] = asd
_spec.loader.exec_module(asd)

ARGS = "Excess Number of Function Arguments"


def finding(path: str, function: str, *, smell: str = ARGS, line: int = 1) -> dict:
    return {
        "path": path,
        "function": function,
        "smell": smell,
        "line": line,
        "value": 5,
        "threshold": 5,
        "unit": "parameters",
    }


def report(
    findings: list[dict],
    *,
    suppressed: list[dict] | None = None,
    loosened: list[str] | None = None,
    **counts: int,
) -> dict:
    """The parsed form `load_health` returns; counts are files, skipped and removed."""
    assert set(counts) <= {"files", "skipped", "removed"}, counts
    return {
        "findings": findings,
        "suppressed": suppressed if suppressed is not None else [],
        "files_scanned": counts.get("files", 1),
        "skipped": counts.get("skipped", 0),
        "removed": counts.get("removed", 0),
        "loosened": loosened if loosened is not None else [],
    }


def write(path: Path, findings: list[dict], **extra: object) -> str:
    data = {
        "findings": findings,
        "files": [{"path": "m.py"}],
        "skipped": [],
        "since_removed": [],
        **extra,
    }
    path.write_text(json.dumps(data))
    return str(path)


def test_new_and_fixed_findings_are_named_with_their_reason_and_the_count_change():
    base = report([finding("a.py", "old"), finding("a.py", "kept")], files=2)
    head = report([finding("a.py", "kept"), finding("b.py", "added", line=7)], files=2)

    block = asd.render_smells(base, head)

    # base {old, kept} -> head {kept, added}: 2 -> 2, one new, one fixed.
    assert "**Findings: 2 → 2 (+0)** in 2 changed file(s)" in block
    assert f"- `b.py:7` `added`: {ARGS} (5 parameters, flagged at 5 or more)" in block
    assert "**New (1):**" in block
    assert "**Fixed (1):**" in block
    assert "`a.py:1` `old`" in block
    assert "`kept`" not in block  # present on both sides, so neither new nor fixed


def test_a_growing_count_shows_a_signed_delta():
    base = report([finding("a.py", "f")])
    head = report([finding("a.py", "f"), finding("a.py", "g", line=9)])

    assert "**Findings: 1 → 2 (+1)**" in asd.render_smells(base, head)
    assert "**Findings: 2 → 1 (-1)**" in asd.render_smells(head, base)


def test_a_finding_hidden_by_a_disable_comment_is_newly_suppressed_not_fixed():
    base = report([finding("m.py", "f")])
    head = report([], suppressed=[finding("m.py", "f", line=2)])

    block = asd.render_smells(base, head)

    # The comment moves f down a line, but does not remove its five parameters.
    assert "**Findings: 1 → 0 (-1)**" in block
    assert "Fixed" not in block
    assert "**Newly suppressed by `# archy: disable` (1):**" in block
    assert f"- `m.py:2` `f`: {ARGS} (5 parameters, flagged at 5 or more)" in block
    assert "**New (" not in block


def test_a_new_finding_already_suppressed_is_listed_as_newly_suppressed():
    block = asd.render_smells(report([]), report([], suppressed=[finding("m.py", "f")]))

    assert "**Findings: 0 → 0 (+0)**" in block
    assert "**Newly suppressed by `# archy: disable` (1):**" in block
    assert "`m.py:1` `f`" in block
    assert "**New (" not in block
    assert "Fixed" not in block


def test_a_finding_suppressed_on_both_sides_is_not_listed():
    base = report([], suppressed=[finding("m.py", "f")])
    head = report([], suppressed=[finding("m.py", "f", line=2)])

    block = asd.render_smells(base, head)

    assert "**Findings: 0 → 0 (+0)**" in block
    assert "Newly suppressed" not in block
    assert "`f`" not in block
    assert "Fixed" not in block


def test_a_real_fix_beside_a_suppression_lists_each_under_its_own_heading():
    base = report([finding("m.py", "fixed"), finding("m.py", "hidden", line=8)])
    head = report([], suppressed=[finding("m.py", "hidden", line=9)])

    block = asd.render_smells(base, head)

    assert "**Findings: 2 → 0 (-2)**" in block
    assert "**Fixed (1):**\n- `m.py:1` `fixed`:" in block
    assert "**Newly suppressed by `# archy: disable` (1):**\n- `m.py:9` `hidden`:" in block
    assert "`m.py:8`" not in block


def test_a_finding_removed_only_by_a_loosened_threshold_is_not_fixed():
    base = report([finding("m.py", "f")])
    head = report([], loosened=[f"{ARGS}: switched off (default: flagged from 5 parameters)"])

    block = asd.render_smells(base, head)

    assert "**Findings: 1 → 0 (-1)**" in block
    assert "**Fixed (1):**" not in block
    assert "**Loosened thresholds (1):**" in block
    assert f"- {ARGS}: switched off" in block


def test_no_comparable_base_lists_head_suppressed_findings_without_calling_them_new():
    block = asd.render_smells(None, report([], suppressed=[finding("m.py", "f")]))

    # Without a base nothing says the suppression is new.
    assert "no comparable report on the base" in block
    assert "**Suppressed by `# archy: disable` (1):**" in block
    assert "Newly suppressed" not in block
    assert "`m.py:1` `f`" in block
    assert "nothing to compare" not in block
    assert "Fixed" not in block


def test_a_moved_function_is_one_fixed_and_one_new_and_the_comment_says_so():
    base = report([finding("old.py", "f")])
    head = report([finding("new.py", "f")])

    block = asd.render_smells(base, head)

    assert "**New (1):**" in block
    assert "**Fixed (1):**" in block
    assert "A moved or renamed function shows as one fixed and one new finding" in block


def test_the_same_function_with_a_different_smell_is_a_different_finding():
    base = report([finding("a.py", "f", smell="Large Method")])
    head = report([finding("a.py", "f", smell=ARGS)])

    block = asd.render_smells(base, head)

    assert "**New (1):**" in block
    assert "**Fixed (1):**" in block


def test_a_window_with_no_changed_file_says_it_is_not_a_clean_result():
    block = asd.render_smells(report([], files=0), report([], files=0))

    assert "nothing to compare" in block
    assert "says nothing about the rest of the project" in block
    assert "Findings:" not in block


def test_a_complex_method_finding_has_no_contradicting_not_reported_note():
    complex_method = {
        "path": "m.py",
        "function": "f",
        "smell": "Complex Method (CodeScene count)",
        "line": 4,
        "value": 9,
        "threshold": 9,
        "unit": "branches",
    }

    block = asd.render_smells(report([]), report([complex_method]))

    assert "**New (1):**" in block
    assert "Complex Method (CodeScene count) (9 branches, flagged at 9 or more)" in block
    assert "Complex Method is not reported" not in block


def test_a_failed_head_run_is_said_in_words_and_never_rendered_as_clean():
    block = asd.render_smells(report([]), None)

    assert "Could not run `archy health` on this PR's head" in block
    assert "Findings:" not in block


def test_no_health_files_at_all_adds_nothing():
    assert asd.render_smells(None, None) == ""


def test_no_comparable_base_lists_the_head_findings_and_says_so():
    block = asd.render_smells(None, report([finding("a.py", "f")]))

    assert "no comparable report on the base" in block
    assert "`a.py:1` `f`" in block
    assert "→" not in block


def test_the_listing_is_capped_and_the_rest_are_counted_not_dropped():
    many = [finding("a.py", f"f{i:02d}", line=i + 1) for i in range(asd.MAX_LISTED + 5)]

    block = asd.render_smells(report([], files=1), report(many, files=1))

    assert block.count("- `a.py:") == asd.MAX_LISTED
    assert "- ... and 5 more not shown" in block
    assert f"**New ({asd.MAX_LISTED + 5}):**" in block
    # The listing is by file then line, so the first line number is shown and the last is cut.
    assert "`a.py:1` `f00`" in block
    assert f"`a.py:{asd.MAX_LISTED + 5}`" not in block


def test_unparsed_files_are_named_as_left_out():
    block = asd.render_smells(report([]), report([], skipped=2))

    assert "2 file(s) could not be parsed and are left out." in block


def test_hostile_text_cannot_break_out_of_the_code_span_or_the_line(tmp_path: Path):
    hostile = finding("x`@everyone\n- injected.py", "f`\nboom")
    head = asd.load_health(write(tmp_path / "h.json", [hostile]))
    assert head is not None

    block = asd.render_smells(report([]), head)

    listed = [ln for ln in block.splitlines() if ln.startswith("- ")]
    assert len(listed) == 1  # the newline did not start a second list item
    # Exactly the four backticks of the two code spans: none came from the input.
    assert listed[0].count("`") == 4
    assert listed[0].startswith("- `x @everyone - injected.py:1` `f boom`:")


def test_load_health_rebuilds_findings_from_checked_fields(tmp_path: Path):
    path = write(tmp_path / "h.json", [finding("a.py", "f", line=3)])

    loaded = asd.load_health(path)

    assert loaded == report([finding("a.py", "f", line=3)], files=1)


def test_load_health_carries_loosened_rules(tmp_path: Path):
    rule = f"{ARGS}: switched off (default: flagged from 5 parameters)"
    loaded = asd.load_health(write(tmp_path / "h.json", [], loosened=[rule]))

    assert loaded is not None
    assert loaded["loosened"] == [rule]


def test_load_health_refuses_non_string_loosened_rules(tmp_path: Path):
    assert asd.load_health(write(tmp_path / "h.json", [], loosened=[5])) is None


def test_load_health_missing_suppressed_key_means_no_suppressed_findings(tmp_path: Path):
    loaded = asd.load_health(write(tmp_path / "h.json", []))

    assert loaded is not None
    assert loaded["suppressed"] == []


def test_load_health_rebuilds_suppressed_findings_and_ignores_the_reason(tmp_path: Path):
    hidden = {**finding("m.py", "f", line=2), "reason": "unchecked`\ntext", "extra": "ignored"}
    path = write(tmp_path / "h.json", [], suppressed=[hidden])

    loaded = asd.load_health(path)

    assert loaded == report([], suppressed=[finding("m.py", "f", line=2)])


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        "nope",
        ["not a dict"],
        [{**finding("m.py", "f"), "line": "2"}],
        [{**finding("m.py", "f"), "line": True}],
        [{**finding("m.py", "f"), "value": True}],
        [{**finding("m.py", "f"), "threshold": False}],
        [{**finding("m.py", "f"), "path": 3}],
        [{**finding("m.py", "f"), "function": None}],
        [{**finding("m.py", "f"), "smell": []}],
        [{**finding("m.py", "f"), "unit": 5}],
    ],
)
def test_load_health_refuses_malformed_suppressed(tmp_path: Path, bad: object):
    path = write(tmp_path / "h.json", [], suppressed=bad)

    assert asd.load_health(path) is None


def test_suppressed_text_is_cleaned_and_capped_before_listing(tmp_path: Path):
    hidden = finding("m.py", "f`\nboom" + "x" * asd.MAX_TEXT)
    head = asd.load_health(write(tmp_path / "h.json", [], suppressed=[hidden]))
    assert head is not None
    assert head["suppressed"] == [finding("m.py", "f boom" + "x" * (asd.MAX_TEXT - 6))]

    block = asd.render_smells(report([]), head)

    listed = [ln for ln in block.splitlines() if ln.startswith("- ")]
    assert len(listed) == 1
    assert listed[0].count("`") == 4
    assert listed[0].startswith("- `m.py:1` `f boom")


@pytest.mark.parametrize(
    "bad",
    [
        {"findings": "nope"},
        {"findings": [["not", "a", "dict"]]},
        {"findings": [{**finding("a.py", "f"), "line": True}]},
        {"findings": [{**finding("a.py", "f"), "value": "5"}]},
        {"findings": [{**finding("a.py", "f"), "path": 3}]},
        {},
    ],
)
def test_load_health_refuses_anything_that_is_not_a_health_report(tmp_path: Path, bad: dict):
    path = tmp_path / "h.json"
    path.write_text(json.dumps(bad))

    assert asd.load_health(str(path)) is None


def test_load_health_refuses_missing_malformed_and_oversized_files(tmp_path: Path):
    assert asd.load_health(str(tmp_path / "absent.json")) is None
    garbage = tmp_path / "g.json"
    garbage.write_text("{not json")
    assert asd.load_health(str(garbage)) is None
    big = tmp_path / "big.json"
    big.write_text(json.dumps({"findings": [], "pad": "x" * asd.MAX_HEALTH_BYTES}))
    assert big.stat().st_size > asd.MAX_HEALTH_BYTES  # the size is what is refused
    assert asd.load_health(str(big)) is None


def test_main_appends_the_block_to_the_summary_only_when_health_files_are_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    score = tmp_path / "s.json"
    score.write_text(json.dumps({"overall": 0.5, "components": {"modularity": 0.5}}))
    base = write(tmp_path / "hb.json", [finding("a.py", "old")])
    head = write(tmp_path / "hh.json", [finding("a.py", "old"), finding("a.py", "new", line=4)])
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    asd.main([str(score), str(score), "abc1234", "--health-base", base, "--health-head", head])
    with_health = summary.read_text()
    summary.write_text("")
    asd.main([str(score), str(score), "abc1234"])
    without = summary.read_text()

    assert "### Smells in changed files (archy health)" in with_health
    assert "**Findings: 1 → 2 (+1)**" in with_health
    assert "Smells in changed files" not in without
    assert with_health.startswith(without.rstrip("\n"))  # the score block is unchanged


def test_untrusted_text_is_capped_so_one_finding_cannot_flood_the_comment(tmp_path: Path):
    head = asd.load_health(write(tmp_path / "h.json", [finding("a.py", "f" * 10 * asd.MAX_TEXT)]))
    assert head is not None
    findings = head["findings"]
    assert isinstance(findings, list)

    assert findings[0]["function"] == "f" * asd.MAX_TEXT


def test_main_reports_a_suppression_from_health_json_in_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    score = tmp_path / "s.json"
    score.write_text(json.dumps({"overall": 0.5}))
    base = write(tmp_path / "hb.json", [finding("m.py", "f")])
    head = write(tmp_path / "hh.json", [], suppressed=[finding("m.py", "f", line=2)])
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    assert (
        asd.main([str(score), str(score), "abc1234", "--health-base", base, "--health-head", head])
        == 0
    )

    block = summary.read_text()
    assert "**Findings: 1 → 0 (-1)**" in block
    assert "**Newly suppressed by `# archy: disable` (1):**" in block
    assert "`m.py:2` `f`" in block
    assert "Fixed" not in block


def test_values_outside_code_spans_cannot_link_or_mention() -> None:
    line = asd._finding_line(
        {
            "path": "a.py",
            "line": 1,
            "function": "f",
            "smell": "@octocat [click](https://evil.example)",
            "value": 9,
            "unit": "![x](https://evil.example/p.png) <b>",
            "threshold": 1,
        }
    )

    assert "[click]" not in line and "![x]" not in line
    assert "://" not in line
    assert "<b>" not in line
    assert "@octocat" not in line

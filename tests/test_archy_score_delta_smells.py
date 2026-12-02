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


def finding(path: str, function: str, *, smell: str = ARGS, line: int = 1, value: int = 5) -> dict:
    return {
        "path": path,
        "function": function,
        "smell": smell,
        "line": line,
        "value": value,
        "threshold": 5,
        "unit": "parameters",
    }


def report(findings: list[dict], *, files: int = 1, skipped: int = 0, removed: int = 0) -> dict:
    """The parsed form `load_health` returns."""
    return {
        "findings": findings,
        "files_scanned": files,
        "skipped": skipped,
        "removed": removed,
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

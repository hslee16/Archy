"""Bumpy Road and Overall Code Complexity (#1338, #1339).

Every expected value is what `cs review` 1.0.58 reported for the same source.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.health import file_findings, function_findings
from archy.health_models import SMELL_BUMPY, SMELL_OVERALL, Thresholds
from archy.mcp_runs import run_health
from archy.smell_compare import compare_smells
from archy.smell_diff import collect_smells


def _source(*lines: str) -> str:
    return "def f(x):\n" + "".join(f"    {line}\n" for line in lines)


def _indent(block: tuple[str, ...], by: int = 1) -> tuple[str, ...]:
    return tuple("    " * by + line for line in block)


LOOP = ("for a in x:", "    if a:", "        print(a)")  # one chunk at depth 2
FLAT = ("if x:", "    print(1)")
DEEP = ("if x.q:", "    print(1)")
ARMS = ("if a:", "    print(1)", "else:", "    if a.b:", "        print(2)")
TERNARY = "y = 1 if x else 2"
SWALLOW = ("try:", "    pass", "except E:", "    print(1)")


@pytest.mark.parametrize(
    ("lines", "bumps"),
    [
        pytest.param((*LOOP, *LOOP), 2, id="two-loops"),
        pytest.param((*LOOP, *LOOP, *LOOP), 3, id="three-loops"),
        pytest.param(LOOP, 1, id="one-loop"),
        pytest.param((*FLAT, *FLAT), 0, id="two-shallow"),
        pytest.param(("for z in x:", *_indent(FLAT + FLAT)), 1, id="shallow-siblings"),
        pytest.param(("for z in x:", *_indent(LOOP + LOOP)), 2, id="deep-siblings-split"),
        pytest.param(("for z in x:", *_indent(ARMS)), 2, id="nested-if-then-deep-else"),
        pytest.param(ARMS, 1, id="top-if-then-deep-else"),
        pytest.param(("if a:", *_indent(DEEP), "else:", *_indent(DEEP)), 2, id="both-arms"),
        pytest.param(("if a:", *_indent(DEEP), "elif b:", "    print(1)"), 1, id="flat-elif"),
        pytest.param(("if a:", *_indent(DEEP), "elif b:", *_indent(DEEP)), 2, id="deep-elif"),
        pytest.param(("for a in x:", "    print(a)", "else:", *_indent(LOOP)), 1, id="for-else"),
        pytest.param(
            ("for a in x:", *_indent(FLAT), "else:", *_indent(FLAT)), 1, id="one-loop-else"
        ),
        pytest.param(("with x:", *_indent(FLAT), "with x:", *_indent(FLAT)), 0, id="with"),
        pytest.param(("try:", *_indent(LOOP), "finally:", *_indent(LOOP)), 2, id="try"),
        pytest.param(("for a in x:", *_indent(SWALLOW)) * 2, 2, id="except-is-a-level"),
        pytest.param(("if x:", f"    {TERNARY}", "for a in x:", f"    {TERNARY}"), 2, id="ternary"),
        pytest.param(("if x:", "    return 1 if x else 2") * 2, 0, id="returned-ternary"),
        pytest.param(("if x:", "    g(1) if x else g(2)") * 2, 2, id="ternary-called"),
        pytest.param(("async for a in x:", "    if a:", "        print(a)") * 2, 2, id="async-for"),
        pytest.param(("if x:", "    g(1) if x else g(2)") * 2, 2, id="ternary-called"),
        pytest.param(("async for a in x:", "    if a:", "        print(a)") * 2, 2, id="async-for"),
        pytest.param(("def g(y):", *_indent(LOOP + LOOP)), 2, id="nested-def"),
    ],
)
def test_bumps_match_cs(lines: tuple[str, ...], bumps: int):
    found = [f for f in function_findings(_source(*lines)) if f.smell == SMELL_BUMPY]
    # One bump is not a finding, so 0 and 1 both report nothing; 1 is told apart by
    # lowering the limit.
    assert [f.value for f in found] == ([bumps] if bumps >= 2 else [])
    lowered = file_findings(_source(*lines), thresholds=Thresholds(min_bumps=1)).kept
    assert [f.value for f in lowered if f.smell == SMELL_BUMPY] == ([bumps] if bumps else [])


def _module(*complexities: int) -> str:
    """One function per entry, each with that cyclomatic count."""
    return "".join(
        f"def f{i}(x):\n"
        + "".join(f"    if x == {j}:\n        return {j}\n" for j in range(n - 1))
        + "    return x\n"
        for i, n in enumerate(complexities)
    )


def _overall(source: str) -> list[tuple[str, int, float]]:
    found = file_findings(source).kept
    return [(f.function, f.line, f.value) for f in found if f.smell == SMELL_OVERALL]


def test_a_mean_above_four_over_seven_functions_is_flagged():
    assert _overall(_module(*[5] * 7)) == [("<module>", 1, 5.0)]
    assert _overall(_module(*[5] * 6)) == []  # six functions, never flagged
    assert _overall(_module(*[4] * 10)) == []  # exactly 4 is not above 4
    assert _overall(_module(*[4] * 9, 5)) == [("<module>", 1, 4.1)]
    assert _overall(_module(*[4] * 999, 5)) == [("<module>", 1, 4.01)]  # not rounded to 4.0


def test_a_directive_does_not_suppress_a_file_level_finding():
    source = f"# archy: disable={SMELL_OVERALL}\n" + _module(*[5] * 7)
    found = file_findings(source, "m.py")
    assert [f.smell for f in found.kept] == [SMELL_OVERALL] and found.suppressed == ()
    assert [n for n in found.notes if "disable=" in n or "directive" in n] == [
        "m.py:1: disable=Overall Code Complexity does nothing; "
        "a file-level smell can only be turned off in archy.yaml"
    ]


def test_a_file_level_finding_reaches_text_json_mcp_and_can_be_switched_off(tmp_path: Path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "m.py").write_text(_module(*[5] * 7), encoding="utf-8")
    reason = (
        "Overall Code Complexity (5.0 mean cyclomatic complexity per function, flagged above 4)"
    )
    text = CliRunner().invoke(main, ["health", str(root)]).output
    assert f"warn: m.py:1: <module>: {reason}" in text
    cli = json.loads(CliRunner().invoke(main, ["health", str(root), "--format", "json"]).output)
    assert [(f["value"], f["reason"]) for f in cli["findings"]] == [(5.0, reason)]
    wire = run_health(root).model_dump()
    assert [(f["value"], f["reason"]) for f in wire["findings"]] == [(5.0, reason)]
    (root / "archy.yaml").write_text(
        f'health:\n  smells:\n    "{SMELL_OVERALL}": {{threshold: 5}}\n', encoding="utf-8"
    )
    raised = run_health(root).model_dump()
    assert raised["findings"] == ()
    assert raised["loosened"] == (
        f"{SMELL_OVERALL}: flagged above 5 mean cyclomatic complexity per function "
        f"(default: flagged above 4 mean cyclomatic complexity per function)",
    )


def test_a_bumpy_function_reaches_text_json_and_mcp(tmp_path: Path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "m.py").write_text(_source(*LOOP, *LOOP), encoding="utf-8")
    reason = "Bumpy Road Ahead (2 bumps, flagged at 2 or more)"
    assert f"warn: m.py:1: f: {reason}" in CliRunner().invoke(main, ["health", str(root)]).output
    cli = json.loads(CliRunner().invoke(main, ["health", str(root), "--format", "json"]).output)
    assert [f["reason"] for f in cli["findings"]] == [reason]
    assert [f["reason"] for f in run_health(root).model_dump()["findings"]] == [reason]


def test_two_files_flagged_as_a_whole_are_not_called_a_possible_move(tmp_path: Path):
    """A file-level finding is matched on the whole file, so different files stay apart."""
    before, after = tmp_path / "before", tmp_path / "after"
    for root, name, n in ((before, "a.py", 5), (after, "b.py", 6)):
        root.mkdir()
        (root / name).write_text(_module(*[n] * 7), encoding="utf-8")
    old, new = collect_smells(before), collect_smells(after)
    assert [r.finding.function for r in old.records] == ["<module>"]
    assert old.records[0].fingerprint != new.records[0].fingerprint
    diff = compare_smells(old, new)
    assert [f.path for f in diff.gained] == ["b.py"] and diff.possibly_moved == ()


def test_a_switched_off_overall_complexity_is_not_reported():
    off = Thresholds(disabled=(SMELL_OVERALL,))
    assert file_findings(_module(*[5] * 7), thresholds=off).kept == ()


def test_a_file_level_disable_below_every_function_gets_one_note():
    source = _module(*[5] * 7) + f"# archy: disable={SMELL_OVERALL}\n"
    assert file_findings(source, "m.py").notes == (
        f"m.py:{len(source.splitlines())}: disable={SMELL_OVERALL} does nothing; "
        "a file-level smell can only be turned off in archy.yaml",
    )

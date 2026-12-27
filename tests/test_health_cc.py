"""CodeScene's cyclomatic count and the smell built on it (#1160).

Every expected value is worked by hand from the rule in
docs/research/COMPLEX_METHOD_PREREG.md: start at 1, add one per counted construct.
"""

from __future__ import annotations

import ast
import textwrap

import pytest

from archy.health import Thresholds, file_findings
from archy.health_cc import cs_cyclomatic
from archy.health_models import SMELL_COMPLEX_METHOD, SMELLS


def _cc(body: str) -> int:
    fn = ast.parse("async def f(a, b, c, y, x):\n" + textwrap.indent(textwrap.dedent(body), "    "))
    return cs_cyclomatic(fn.body[0])


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("pass", 1),
        ("if a:\n    pass", 2),
        # the outer `if` has an `elif` (1) and the `elif` has an `else:` (1 + 1): 1 + 1 + 2
        ("if a:\n    pass\nelif b:\n    pass\nelse:\n    pass", 4),
        ("if a:\n    pass\nelse:\n    pass", 3),
        ("if a: pass\nelif b: pass", 3),
        ("if a: pass\nelse:\n    if b: pass", 4),
        ("if a: pass\nelse:\n    if b: pass\n    x = 1", 4),
        ("for i in y:\n    pass", 2),
        ("while a:\n    pass", 2),
        ("async for i in y:\n    pass", 2),
        ("raise ValueError", 2),
        ("try:\n    pass\nexcept A:\n    pass\nexcept B:\n    pass", 3),
        ("a and b and c", 3),
        ("a and b or c", 3),
        ("[i for i in y for j in i]", 3),
        ("def g():\n    if a:\n        pass", 2),
    ],
)
def test_each_counted_construct_adds_what_cs_adds(body: str, expected: int):
    assert _cc(body) == expected


@pytest.mark.parametrize(
    "body",
    [
        "for i in y:\n    pass\nelse:\n    pass",  # else of a loop: 2, not 3
        "try:\n    pass\nfinally:\n    pass",
        "p = a if b else c",
        "assert a",
        "with a:\n    pass",
        "match a:\n    case 1:\n        pass",
        "not a",
        "a < b < c",
        "return a",
    ],
)
def test_constructs_cs_does_not_count_add_nothing(body: str):
    assert _cc(body) == (2 if body.startswith("for") else 1)  # the loop's own `for`


def test_a_comprehension_filter_is_not_counted_but_its_for_clause_is():
    assert _cc("[i for i in y if i]") == 2
    assert _cc("[i for i in y if i and a]") == 3  # the `for` clause, plus the `and`


def _ifs(n: int) -> str:
    return "def f(a):\n" + "".join(f"    if a == {i}:\n        pass\n" for i in range(n))


def _flagged(source: str, thresholds: Thresholds | None = None) -> list[tuple[str, float, int]]:
    found = file_findings(source, thresholds=thresholds).kept
    return [(f.smell, f.value, f.threshold) for f in found if f.smell == SMELL_COMPLEX_METHOD]


def test_the_smell_is_flagged_from_nine_and_not_from_eight():
    assert _flagged(_ifs(8)) == [(SMELL_COMPLEX_METHOD, 9, 9)]
    assert _flagged(_ifs(7)) == []  # 1 + 7 = 8


def test_the_limit_and_the_off_switch_apply_to_it():
    assert _flagged(_ifs(8), Thresholds(min_cyclomatic=10)) == []
    assert _flagged(_ifs(8), Thresholds(disabled=(SMELL_COMPLEX_METHOD,))) == []
    assert _flagged(_ifs(3), Thresholds(min_cyclomatic=4)) == [(SMELL_COMPLEX_METHOD, 4, 4)]


def test_a_directive_suppresses_it_by_name():
    source = f"# archy: disable={SMELL_COMPLEX_METHOD}\n" + _ifs(8)
    found = file_findings(source)
    assert [f.smell for f in found.suppressed] == [SMELL_COMPLEX_METHOD]
    assert SMELL_COMPLEX_METHOD not in [f.smell for f in found.kept]


def test_it_is_one_of_the_smells_and_has_a_limit_field():
    assert SMELL_COMPLEX_METHOD in SMELLS
    assert Thresholds().limit(SMELL_COMPLEX_METHOD) == 9
    assert "cyclomatic complexity" in Thresholds().describe(SMELL_COMPLEX_METHOD)


def test_all_three_surfaces_carry_it_with_its_reason(tmp_path):
    import json

    from click.testing import CliRunner

    from archy.cli import main
    from archy.mcp_runs import run_health

    (tmp_path / "m.py").write_text(_ifs(8))
    want = {"smell": SMELL_COMPLEX_METHOD, "value": 9, "threshold": 9}

    text = CliRunner().invoke(main, ["health", str(tmp_path)]).output
    cli = json.loads(CliRunner().invoke(main, ["health", str(tmp_path), "--format", "json"]).output)
    mcp = run_health(tmp_path).model_dump()

    assert "9 cyclomatic complexity, flagged at 9 or more" in text
    for dumped in (cli, mcp):
        finding = dumped["findings"][0]
        assert {k: finding[k] for k in want} == want

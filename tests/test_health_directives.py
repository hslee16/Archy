"""`# archy: disable=<smell>` (#873, phase 1): a suppression is listed, never silent.

Every expectation is read off the fixture source by hand.
"""

from __future__ import annotations

import json
import tokenize
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.health import SMELL_ARGUMENTS, SMELL_LARGE, compute_health, file_findings
from archy.health_directives import DirectiveError
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_health
from tests.mcp_helpers import call_tool

OFF = "# archy: disable=Excess Number of Function Arguments\n"
FIVE = "def f(a, b, c, d, e):\n    return a\n"


def _project(root: Path, source: str) -> Path:
    (root / "m.py").write_text(source, encoding="utf-8")
    return root


def test_a_directive_above_a_function_moves_its_finding_to_suppressed():
    both = file_findings(FIVE)
    assert [f.smell for f in both.kept] == [SMELL_ARGUMENTS]  # the fixture has the smell

    found = file_findings(OFF + FIVE)

    assert found.kept == ()
    assert [(f.function, f.smell, f.value) for f in found.suppressed] == [("f", SMELL_ARGUMENTS, 5)]
    assert found.notes == ()


def test_a_directive_turns_off_only_the_smell_it_names():
    many = "def f(a, b, c, d, e):\n" + "    x = 1\n" * 70  # five parameters, 71 code lines
    assert {f.smell for f in file_findings(many).kept} == {SMELL_ARGUMENTS, SMELL_LARGE}

    found = file_findings(OFF + many)

    assert [f.smell for f in found.kept] == [SMELL_LARGE]
    assert [f.smell for f in found.suppressed] == [SMELL_ARGUMENTS]


def test_directives_stack_and_a_decorator_does_not_hide_them():
    source = (
        "# archy: disable=Large Method\n" + OFF + "@staticmethod\n"
        "def f(a, b, c, d, e):\n" + "    x = 1\n" * 70
    )
    found = file_findings(source)

    assert found.kept == ()
    assert {f.smell for f in found.suppressed} == {SMELL_ARGUMENTS, SMELL_LARGE}


def test_a_directive_one_function_away_does_not_reach_the_next():
    source = OFF + "def a():\n    return 1\n\n" + "def f(a, b, c, d, e):\n    return a\n"

    found = file_findings(source)

    assert [f.function for f in found.kept] == ["f"]
    assert found.suppressed == ()


def test_a_directive_that_suppresses_nothing_is_named():
    found = file_findings(OFF + "def f():\n    return 1\n", "pkg/m.py")

    assert found.notes == (
        "pkg/m.py:1: disable=Excess Number of Function Arguments on f suppresses nothing",
    )


def test_a_directive_above_no_function_is_named():
    found = file_findings("x = 1\n" + OFF + "y = 2\n", "pkg/m.py")

    assert found.notes == ("pkg/m.py:2: an archy directive above no function does nothing",)


def test_an_inline_directive_is_named_as_unsupported():
    source = (
        "def f(a, b, c, d, e):  # archy: disable=Excess Number of Function Arguments\n"
        "    return a\n"
    )

    found = file_findings(source, "pkg/m.py")

    assert [f.smell for f in found.kept] == [SMELL_ARGUMENTS]  # not suppressed, but not silent
    assert found.suppressed == ()
    assert found.notes == (
        "pkg/m.py:1: an archy directive after code is not supported; "
        "put it on its own line above the function",
    )


def test_a_misspelled_smell_above_no_function_is_refused():
    with pytest.raises(DirectiveError, match=r"m\.py:2: unknown smell 'Bogus Smell'"):
        file_findings("x = 1\n# archy: disable=Bogus Smell\ny = 2\n", "m.py")


def test_a_misspelled_smell_after_code_is_refused():
    with pytest.raises(DirectiveError, match=r"m\.py:1: unknown smell 'Bogus Smell'"):
        file_findings("x = 1  # archy: disable=Bogus Smell\n", "m.py")


def test_a_directive_inside_a_docstring_is_not_a_directive():
    source = 'def g():\n    """Docs.\n\n    # archy: disable=Large Method\n    """\n'
    found = file_findings(source + "    return 1\n\n" + FIVE, "pkg/m.py")

    assert found.notes == ()
    assert [f.smell for f in found.kept] == [SMELL_ARGUMENTS]


def test_a_directive_inside_a_string_above_a_function_suppresses_nothing():
    # The line directly above `def f` starts with `#` but ends a string literal.
    source = 'TEXT = """\nfoo\n# archy: disable=Excess Number of Function Arguments"""\n'

    found = file_findings(source + FIVE, "pkg/m.py")

    assert found.notes == ()
    assert found.suppressed == ()
    assert [f.smell for f in found.kept] == [SMELL_ARGUMENTS]


def test_prose_quoting_the_syntax_is_not_a_directive():
    source = "# Findings a `# archy: disable=<smell>` comment turned off\nx = 1\n"

    assert file_findings(source, "pkg/m.py").notes == ()


def test_a_doc_comment_quoting_the_syntax_is_not_a_directive():
    source = "#: Use `# archy: disable=Bogus` here.\nx = 1\n"

    assert file_findings(source, "pkg/m.py").notes == ()


def test_a_directive_shaped_text_inside_an_f_string_is_not_a_directive():
    source = 'n = 1\ntext = f"a {n} # archy: disable=Bogus"\n'

    assert file_findings(source, "pkg/m.py").notes == ()


def test_an_inline_directive_after_a_string_default_is_still_named():
    source = (
        'def f(a, b, c, d, e="x"):  # archy: disable=Excess Number of Function Arguments\n'
        "    return a\n"
    )

    found = file_findings(source, "pkg/m.py")

    assert found.notes == (
        "pkg/m.py:1: an archy directive after code is not supported; "
        "put it on its own line above the function",
    )


def test_a_directive_with_a_trailing_reason_suppresses_the_smell():
    source = "# archy: disable=Excess Number of Function Arguments  # why\n" + FIVE

    found = file_findings(source, "pkg/m.py")

    assert found.notes == ()
    assert [f.smell for f in found.suppressed] == [SMELL_ARGUMENTS]


def test_a_directive_with_a_reason_after_two_hyphens_suppresses_the_smell():
    source = "# archy: disable=Excess Number of Function Arguments -- why\n" + FIVE

    found = file_findings(source, "pkg/m.py")

    assert found.notes == ()
    assert [f.smell for f in found.suppressed] == [SMELL_ARGUMENTS]


def test_a_trailing_reason_on_an_inline_directive_is_named_not_refused():
    source = "x = 1  # archy: disable=Large Method  # why\n"

    found = file_findings(source, "pkg/m.py")

    assert found.notes == (
        "pkg/m.py:1: an archy directive after code is not supported; "
        "put it on its own line above the function",
    )


def test_a_directive_chained_after_another_pragma_suppresses_the_smell():
    source = "# noqa  # archy: disable=Excess Number of Function Arguments\n" + FIVE

    found = file_findings(source, "pkg/m.py")

    assert found.notes == ()
    assert [f.smell for f in found.suppressed] == [SMELL_ARGUMENTS]


def test_a_chained_directive_above_no_function_is_named():
    source = "# noqa  # archy: disable=Large Method\nx = 1\n"

    found = file_findings(source, "pkg/m.py")

    assert found.notes == ("pkg/m.py:1: an archy directive above no function does nothing",)


def test_an_inline_directive_chained_after_another_pragma_is_named_as_unsupported():
    source = (
        "def f(a, b, c, d, e):  # noqa  # archy: disable=Excess Number of Function Arguments\n"
        "    return a\n"
    )

    found = file_findings(source, "pkg/m.py")

    assert [f.smell for f in found.kept] == [SMELL_ARGUMENTS]
    assert found.notes == (
        "pkg/m.py:1: an archy directive after code is not supported; "
        "put it on its own line above the function",
    )


def test_a_form_feed_before_an_inline_directive_keeps_it_inline():
    """`split("\n")` counts the lines tokenize counts; `splitlines()` also splits on a form feed."""
    source = (
        'def g():\n    """Docs with a form feed.\x0c"""\n\nx = 1  # archy: disable=Large Method\n'
    )

    found = file_findings(source, "pkg/m.py")

    assert found.notes == (
        "pkg/m.py:4: an archy directive after code is not supported; "
        "put it on its own line above the function",
    )


def test_a_misspelled_smell_is_refused_with_the_nearest_names():
    with pytest.raises(
        DirectiveError, match=r"m\.py:1: unknown smell 'Larg Method'.*'Large Method'"
    ):
        file_findings("# archy: disable=Larg Method\ndef f():\n    return 1\n", "m.py")


def test_a_misspelled_smell_is_not_a_skipped_file(tmp_path: Path):
    """compute_health refuses; it does not list the file under `skipped` as unmeasurable."""
    _project(tmp_path, "# archy: disable=Nonsense\ndef f():\n    return 1\n")

    with pytest.raises(DirectiveError, match="unknown smell 'Nonsense'"):
        compute_health(tmp_path)


def test_suppressed_findings_are_in_no_total(tmp_path: Path):
    _project(tmp_path, OFF + FIVE)
    report = compute_health(tmp_path)

    assert report.suppressed_total == 1
    assert report.findings_total == 0
    assert report.findings_per_kloc == 0.0
    assert [(f.path, f.findings) for f in report.files] == [("m.py", 0)]
    assert report.files_with_findings == 0


def test_text_lists_each_suppressed_finding_and_counts_them(tmp_path: Path):
    _project(tmp_path, OFF + FIVE)

    result = CliRunner().invoke(main, ["health", str(tmp_path)])

    assert result.exit_code == 0
    assert (
        "suppressed: m.py:2: f: Excess Number of Function Arguments "
        "(5 parameters, flagged at 5 or more)"
    ) in result.output
    assert "1 suppressed by archy directive(s), listed above" in result.output


def test_json_carries_the_suppressed_list_and_count(tmp_path: Path):
    _project(tmp_path, OFF + FIVE)

    result = CliRunner().invoke(main, ["health", str(tmp_path), "--format", "json"])

    payload = json.loads(result.output)
    assert payload["suppressed_total"] == 1
    assert [(f["function"], f["smell"]) for f in payload["suppressed"]] == [("f", SMELL_ARGUMENTS)]


def test_mcp_payload_and_wire_carry_the_suppressed_list(tmp_path: Path):
    _project(tmp_path, OFF + FIVE)

    assert run_health(tmp_path).model_dump()["suppressed_total"] == 1
    _content, wire = call_tool(create_server(), "archy_health", {"path": str(tmp_path)})
    assert wire is not None
    assert wire["suppressed_total"] == 1
    assert [f["function"] for f in wire["suppressed"]] == ["f"]
    assert wire["findings"] == []


def test_cli_and_mcp_refuse_a_misspelled_smell(tmp_path: Path):
    _project(tmp_path, "# archy: disable=Nonsense\ndef f():\n    return 1\n")

    result = CliRunner().invoke(main, ["health", str(tmp_path)])
    assert result.exit_code != 0
    assert "unknown smell 'Nonsense'" in result.output
    with pytest.raises(ToolError, match="unknown smell 'Nonsense'"):
        call_tool(create_server(), "archy_health", {"path": str(tmp_path)})


def test_only_a_source_that_may_hold_a_directive_is_tokenized(monkeypatch: pytest.MonkeyPatch):
    tokenized: list[str] = []
    real = tokenize.generate_tokens

    def spy(readline):
        tokenized.append("called")
        return real(readline)

    monkeypatch.setattr(tokenize, "generate_tokens", spy)
    assert file_findings("# archy:owns f\n" + FIVE).suppressed == ()
    assert tokenized == []
    # No space and extra space are both directives, so both must get through.
    for comment in (
        f"#archy:disable={SMELL_ARGUMENTS}",
        f"#   archy:  disable = {SMELL_ARGUMENTS}",
    ):
        found = file_findings(f"{comment}\n" + FIVE)
        assert [f.function for f in found.suppressed] == ["f"], comment
    assert len(tokenized) == 2

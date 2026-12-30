"""`archy health` (#871): per-function smells, the LoC-weighted number, and the three surfaces.

Every threshold is tested on both sides of its boundary, on source whose count is
worked out by hand. The serialized form is asserted through `model_dump()`, because
FastMCP sends that and drops a plain `@property`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.health import (
    SMELL_ARGUMENTS,
    SMELL_CONDITIONAL,
    SMELL_LARGE,
    SMELL_NESTING,
    compute_health,
    function_findings,
)
from archy.health_models import DEFAULT_MIN_CODE_LINES
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_health
from archy.mcp_tool_descriptions import ARCHY_HEALTH_DESCRIPTION
from archy.source_files import read_source_text
from tests.mcp_helpers import call_tool


def _smells(source: str) -> set[str]:
    return {f.smell for f in function_findings(source)}


def _body(code_lines: int) -> str:
    """A function with exactly `code_lines` code lines (the `def` plus the statements)."""
    return "def f():\n" + "    x = 1\n" * (code_lines - 1)


def test_arguments_flag_at_five_not_four():
    four = "def f(a, b, c, d):\n    return a\n"
    five = "def f(a, b, c, d, e):\n    return a\n"
    assert SMELL_ARGUMENTS not in _smells(four)
    flagged = [f for f in function_findings(five) if f.smell == SMELL_ARGUMENTS]
    assert [(f.value, f.threshold, f.unit) for f in flagged] == [(5, 5, "parameters")]


def test_a_methods_self_and_cls_are_not_counted_but_a_plain_functions_first_parameter_is():
    method_four = "class C:\n    def m(self, a, b, c, d):\n        return a\n"
    method_five = "class C:\n    def m(self, a, b, c, d, e):\n        return a\n"
    classmethod_five = "class C:\n    def m(cls, a, b, c, d, e):\n        return a\n"
    plain_self_named = "def m(self, a, b, c, d):\n    return a\n"
    assert SMELL_ARGUMENTS not in _smells(method_four)
    assert SMELL_ARGUMENTS in _smells(method_five)
    assert SMELL_ARGUMENTS in _smells(classmethod_five)
    assert SMELL_ARGUMENTS in _smells(plain_self_named)  # 5 parameters, none is a receiver


def test_star_and_keyword_only_parameters_count():
    source = "def f(a, b, *args, c, **kw):\n    return a\n"  # a, b, args, c, kw
    assert SMELL_ARGUMENTS in _smells(source)


def test_large_method_flags_at_70_code_lines_not_69():
    assert SMELL_LARGE not in _smells(_body(69))
    flagged = [f for f in function_findings(_body(70)) if f.smell == SMELL_LARGE]
    assert [(f.value, f.threshold) for f in flagged] == [(70, 70)]
    assert flagged[0].model_dump()["threshold"] == 70


def test_large_method_threshold_is_the_one_the_descriptions_state():
    phrase = f"{DEFAULT_MIN_CODE_LINES} or more code lines"
    assert phrase in ARCHY_HEALTH_DESCRIPTION
    root = Path(__file__).resolve().parent.parent
    for rel in ("docs/MCP.md", "skills/archy/SKILL.md", "plugins/claude/skills/archy/SKILL.md"):
        assert phrase in (root / rel).read_text(encoding="utf-8"), rel


def test_blank_and_comment_lines_are_not_code_lines():
    # 69 code lines (the def plus 68 statements), with a comment and a blank line
    # after each statement, so 205 physical lines.
    padded = "def f():\n" + "    x = 1\n    # note\n\n" * 68
    assert len(padded.splitlines()) == 1 + 68 * 3
    assert SMELL_LARGE not in _smells(padded)
    assert SMELL_LARGE in _smells(padded + "    x = 1\n")  # one more real line flips it


def test_form_feed_and_u2028_do_not_shift_the_large_method_window():
    source = 'import os\n\x0c\nMESSAGE = "before\u2028after"\n\ndef f():\n' + "    x = 1\n" * 69

    flagged = [f for f in function_findings(source) if f.smell == SMELL_LARGE]

    assert [(f.line, f.value, f.threshold) for f in flagged] == [(5, 70, 70)]


def test_nesting_flags_at_four_levels_not_three():
    three = (
        "def f(a):\n    if a:\n        for _ in a:\n            while a:\n                pass\n"
    )
    four = (
        "def f(a):\n    if a:\n        for _ in a:\n            while a:\n"
        "                if a:\n                    pass\n"
    )
    assert SMELL_NESTING not in _smells(three)
    flagged = [f for f in function_findings(four) if f.smell == SMELL_NESTING]
    assert [(f.value, f.threshold) for f in flagged] == [(4, 4)]


def test_elif_with_and_try_add_no_nesting():
    elifs = "def f(a):\n    if a == 1:\n        pass\n" + "    elif a == 2:\n        pass\n" * 6
    wrapped = (
        "def f(a):\n    with a:\n        try:\n            if a:\n                for _ in a:\n"
        "                    pass\n        except Exception:\n            pass\n"
    )
    assert SMELL_NESTING not in _smells(elifs)  # an elif chain is one level, however long
    assert SMELL_NESTING not in _smells(wrapped)  # with and try add nothing; if + for is 2


def test_else_then_nested_if_does_add_a_level():
    source = (
        "def f(a):\n    if a:\n        pass\n    else:\n        if a:\n            for _ in a:\n"
        "                while a:\n                    pass\n"
    )
    flagged = [f for f in function_findings(source) if f.smell == SMELL_NESTING]
    assert [f.value for f in flagged] == [4]


def test_except_and_conditional_expression_add_nesting_unlike_finally_or_boolop():
    three_loops = "def f(a, r, q):\n    for _ in a:\n        for _ in a:\n            for _ in a:\n"
    with_except = (
        three_loops
        + "                try:\n                    pass\n"
        + "                except Exception:\n                    pass\n"
    )
    with_ternary = three_loops + "                x = 1 if r else 2\n"
    with_finally = (
        three_loops
        + "                try:\n                    pass\n"
        + "                finally:\n                    pass\n"
    )
    with_comp = three_loops + "                x = [i for i in a]\n"
    with_boolop = three_loops + "                x = r and q\n"

    assert [f.value for f in function_findings(with_except) if f.smell == SMELL_NESTING] == [4]
    assert [f.value for f in function_findings(with_ternary) if f.smell == SMELL_NESTING] == [4]
    assert SMELL_NESTING not in _smells(with_finally)
    assert SMELL_NESTING not in _smells(with_comp)
    assert SMELL_NESTING not in _smells(with_boolop)


def test_except_and_ternary_do_not_deepen_children_or_non_assign_expr_contexts():
    three_loops = (
        "def f(a, r, q, s):\n"
        + "    for _ in a:\n"
        + "        for _ in a:\n"
        + "            for _ in a:\n"
    )
    handler_body = (
        "def f(a, b, c):\n"
        "    try:\n        pass\n"
        "    except Exception:\n"
        "        if a:\n            if b:\n                if c:\n                    pass\n"
    )
    ternary_chain = (
        "def f(a, r, q, s):\n" + "    x = 1 if a else 2 if r else 3 if q else 4 if s else 5\n"
    )
    aug_assign = three_loops + "                x += 1 if r else 2\n"
    ret_ternary = three_loops + "                return 1 if r else 2\n"
    call_ternary = three_loops + "                g(1 if r else 2)\n"
    expr_ternary = three_loops + "                1 if r else 2\n"

    for clean in (handler_body, ternary_chain, aug_assign, ret_ternary, call_ternary):
        assert SMELL_NESTING not in _smells(clean)
    assert [f.value for f in function_findings(expr_ternary) if f.smell == SMELL_NESTING] == [4]


def test_complex_conditional_flags_at_two_boolean_operators_in_one_condition():
    one = "def f(a, b):\n    if a and b:\n        pass\n"
    two = "def f(a, b, c):\n    if a and b and c:\n        pass\n"
    mixed = "def f(a, b, c):\n    while a and b or c:\n        pass\n"
    assert SMELL_CONDITIONAL not in _smells(one)
    assert SMELL_CONDITIONAL in _smells(two)
    assert [f.value for f in function_findings(mixed) if f.smell == SMELL_CONDITIONAL] == [2]


def test_two_conditions_with_one_operator_each_are_not_a_complex_conditional():
    source = "def f(a, b):\n    if a and b:\n        pass\n    if a or b:\n        pass\n"
    assert SMELL_CONDITIONAL not in _smells(source)  # the most in one condition is 1, not 2


def test_nested_functions_are_skipped_and_methods_are_qualified():
    source = (
        "def outer():\n    def inner(a, b, c, d, e, f):\n        return a\n    return inner\n\n"
        "class K:\n    def m(self, a, b, c, d, e):\n        return a\n"
    )
    found = function_findings(source, "pkg/m.py")
    assert [(f.path, f.function, f.line) for f in found] == [("pkg/m.py", "K.m", 7)]


def test_a_nested_functions_depth_is_charged_to_the_function_around_it():
    """`cs` counts two loops outside a nested def and two inside as a depth of 4 (#1243)."""
    source = (
        "def outer(x):\n    for a in x:\n        for b in a:\n            def inner(y):\n"
        "                for c in y:\n"
        "                    for d in c:\n                        pass\n"
    )
    found = [f for f in function_findings(source) if f.smell == SMELL_NESTING]
    assert [(f.function, f.value) for f in found] == [("outer", 4)]
    method = source.replace("def inner(y):", "class K:")
    assert [f.value for f in function_findings(method) if f.smell == SMELL_NESTING] == [4]
    lambda_source = "def f(a):\n    return lambda: [1 for _ in a if a]\n"
    assert SMELL_NESTING not in _smells(lambda_source)


def test_functions_under_module_blocks_and_in_nested_classes_are_measured():
    """Each block holds one five-parameter function; a def inside a def is not one (#1243)."""

    def five(name: str, indent: int = 1) -> str:
        pad = "    " * indent
        return f"{pad}def {name}(a, b, c, d, e):\n{pad}    pass\n"

    source = "".join(
        [
            "if X:\n",
            five("in_if"),
            "else:\n",
            five("in_else"),
            "try:\n",
            five("in_try"),
            "except E:\n",
            five("in_except"),
            "finally:\n",
            five("in_finally"),
            "with X:\n",
            five("in_with"),
            "for _ in X:\n",
            five("in_for"),
            "while X:\n",
            five("in_while"),
            "match X:\n    case 1:\n",
            five("in_match", 2),
            "class Outer:\n    class Inner:\n        if X:\n",
            five("deep", 3),
            "def holder():\n    class C:\n",
            five("hidden", 2),
        ]
    )
    assert [f.function for f in function_findings(source)] == [
        "in_if",
        "in_else",
        "in_try",
        "in_except",
        "in_finally",
        "in_with",
        "in_for",
        "in_while",
        "in_match",
        "Outer.Inner.deep",
    ]


@pytest.mark.parametrize(
    ("signature", "counted"),
    [
        ("a, b, c, d, /, **kw", None),
        ("a, b, /, c, d, e", None),
        ("a, b, c, d, /, *, e", None),
        ("a, b, c, d, e, /, f", 5),
        ("a, b, c, d, e, f, /", 6),
    ],
)
def test_nothing_after_a_positional_only_marker_is_counted(signature: str, counted: int | None):
    """`cs review` 1.0.58 reports these values, and nothing for the None rows."""
    found = function_findings(f"def f({signature}):\n    pass\n")
    assert [f.value for f in found] == ([] if counted is None else [counted])


def test_a_positional_only_receiver_is_not_counted():
    source = "class C:\n    def f(self, a, b, c, d, /, e):\n        pass\n"
    assert function_findings(source) == []


def test_a_finding_serializes_its_reason():
    (finding,) = function_findings("def f(a, b, c, d, e):\n    return a\n", "m.py")
    dumped = finding.model_dump()
    assert dumped["reason"] == (
        "Excess Number of Function Arguments (5 parameters, flagged at 5 or more)"
    )
    assert dumped["value"] == 5
    assert dumped["threshold"] == 5


def test_project_number_is_weighted_by_code_lines_not_averaged_across_files(tmp_path: Path):
    """A 2-line file with 1 finding and a 98-line file with none.

    Weighted: 1000 * 1 finding / 100 code lines = 10.0. A mean of per-file densities
    would be (500 + 0) / 2 = 250.0, which lets the tiny file speak for the project.
    """
    (tmp_path / "tiny.py").write_text("def f(a, b, c, d, e):\n    return a\n")
    (tmp_path / "big.py").write_text("x = 1\n" * 98)
    report = compute_health(tmp_path)

    assert {f.path: f.code_lines for f in report.files} == {"tiny.py": 2, "big.py": 98}
    assert {f.path: f.findings for f in report.files} == {"tiny.py": 1, "big.py": 0}
    assert report.findings_per_kloc == 10.0


def test_report_counts_agree_with_the_findings_on_a_real_project(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "wide.py").write_text("def f(a, b, c, d, e):\n    return a\n")
    (tmp_path / "pkg" / "clean.py").write_text("def g(a):\n    return a\n")
    report = compute_health(tmp_path)

    assert report.findings_total == 1
    assert report.files_with_findings == 1
    assert report.files_scanned == 3  # __init__.py is a scanned, empty file
    assert report.code_lines == 4  # 2 + 2 + 0
    assert report.findings_per_kloc == 250.0  # 1000 * 1 / 4
    assert sum(f.findings for f in report.files) == report.findings_total
    dumped = report.model_dump()
    # computed fields reach the wire; a plain property would be missing here
    assert {"findings_total", "findings_per_kloc", "files_scanned", "code_lines"} <= set(dumped)
    assert dumped["findings_per_kloc"] == 250.0


@pytest.mark.parametrize("encoding", ["utf-8-sig", "latin-1"])
def test_health_respects_python_source_encoding(tmp_path: Path, encoding: str):
    header = "# coding: latin-1\n" if encoding == "latin-1" else ""
    source = header + "def café(a, b, c, d, e):\n    return a\n"
    (tmp_path / "m.py").write_bytes(source.encode(encoding))
    report = compute_health(tmp_path)
    assert [(f.path, f.code_lines, f.findings) for f in report.files] == [("m.py", 2, 1)]


def test_a_files_code_lines_leave_out_blank_and_comment_lines(tmp_path: Path):
    """The density denominator counts code only: 2 code lines of 6 physical lines."""
    (tmp_path / "m.py").write_text("# header\n\ndef f(a, b, c, d, e):\n    # why\n\n    return a\n")
    report = compute_health(tmp_path)
    assert [(f.path, f.code_lines) for f in report.files] == [("m.py", 2)]
    assert report.findings_per_kloc == 500.0  # 1 finding in 2 code lines


def test_no_code_gives_no_density_rather_than_zero(tmp_path: Path):
    (tmp_path / "empty.py").write_text("")
    report = compute_health(tmp_path)
    assert report.code_lines == 0
    assert report.findings_per_kloc is None


def test_unparseable_file_is_skipped_with_a_reason_and_not_counted_clean(tmp_path: Path):
    (tmp_path / "ok.py").write_text("def f():\n    return 1\n")
    (tmp_path / "bad.py").write_text("def f(:\n")
    report = compute_health(tmp_path)
    assert [s.path for s in report.skipped] == ["bad.py"]
    assert report.skipped[0].reason.startswith("SyntaxError")
    assert [f.path for f in report.files] == ["ok.py"]  # not scored, so not clean
    assert report.code_lines == 2


def test_the_report_says_what_the_complex_method_figure_is(tmp_path: Path):
    (tmp_path / "m.py").write_text("def f():\n    return 1\n")
    notes = compute_health(tmp_path).notes
    assert any("CodeScene count" in n and "archy score" in n for n in notes)


def _project(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "wide.py").write_text("def f(a, b, c, d, e):\n    return a\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_wide.py").write_text("def test_f(a, b, c, d, e):\n    return a\n")
    return tmp_path


def test_test_files_are_left_out_unless_asked_for(tmp_path: Path):
    root = _project(tmp_path)
    assert {f.path for f in compute_health(root).findings} == {"pkg/wide.py"}
    with_tests = compute_health(root, include_tests=True)
    assert {f.path for f in with_tests.findings} == {"pkg/wide.py", "tests/test_wide.py"}


def test_naming_a_test_file_explicitly_scans_it(tmp_path: Path):
    root = _project(tmp_path)
    report = compute_health(root, files=("tests/test_wide.py",))
    assert [f.path for f in report.findings] == ["tests/test_wide.py"]


def test_a_directory_scopes_to_the_files_under_it(tmp_path: Path):
    root = _project(tmp_path)
    report = compute_health(root, files=("pkg",))
    assert [f.path for f in report.files] == ["pkg/__init__.py", "pkg/wide.py"]


@pytest.fixture
def sibling_packages(tmp_path: Path) -> Path:
    for package, module in (("app", "core.py"), ("app2", "other.py")):
        folder = tmp_path / package
        folder.mkdir()
        (folder / "__init__.py").touch()
        (folder / module).write_text("def f(a, b, c, d, e, g): return a\n")
    return tmp_path


def test_directory_filter_matches_a_whole_path_segment(sibling_packages: Path):
    root = sibling_packages
    assert {f.path for f in compute_health(root).findings} == {"app/core.py", "app2/other.py"}

    report = compute_health(root, files=("app",))
    assert report.files_scanned == 2
    assert [f.path for f in report.findings] == ["app/core.py"]
    with pytest.raises(ValueError, match="No scanned Python file"):
        compute_health(root, files=("ap",))

    server = create_server()
    _content, wire = call_tool(server, "archy_health", {"path": str(root), "files": ["app"]})
    assert wire is not None
    assert wire["files_scanned"] == 2
    assert [f["path"] for f in wire["findings"]] == ["app/core.py"]
    with pytest.raises(ToolError, match="No scanned Python file"):
        call_tool(server, "archy_health", {"path": str(root), "files": ["ap"]})


def test_unreadable_file_is_skipped_and_the_scan_continues(
    sibling_packages: Path, monkeypatch: pytest.MonkeyPatch
):
    root = sibling_packages
    blocked = root / "app" / "core.py"
    read = read_source_text

    # chmod cannot reliably deny a read on Windows or when running as root.
    def refuse(self: Path, *args, **kwargs):
        if self == blocked:
            raise PermissionError("denied")
        return read(self, *args, **kwargs)

    monkeypatch.setattr("archy.health.read_source_text", refuse)
    runner = CliRunner()
    text = runner.invoke(main, ["health", str(root)])
    assert text.exit_code == 0, text.output
    assert "warn: app2/other.py:1: f:" in text.output
    assert "skipped: app/core.py: PermissionError" in text.output
    assert "1 finding(s) in 1 of 3 file(s)" in text.output

    result = runner.invoke(main, ["health", str(root), "--format", "json"])
    assert result.exit_code == 0, result.output
    _content, wire = call_tool(create_server(), "archy_health", {"path": str(root)})
    assert wire is not None
    for payload in (json.loads(result.output), wire):
        assert payload["files_scanned"] == 3
        assert [f["path"] for f in payload["findings"]] == ["app2/other.py"]
        assert [s["path"] for s in payload["skipped"]] == ["app/core.py"]
        assert payload["skipped"][0]["reason"].startswith("PermissionError")


def test_a_name_that_matches_nothing_is_refused_with_near_misses(tmp_path: Path):
    root = _project(tmp_path)
    with pytest.raises(
        ValueError, match=r"No scanned Python file matches 'pkg/wid\.py'.*pkg/wide\.py"
    ):
        compute_health(root, files=("pkg/wid.py",))


def test_cli_text_is_one_lint_style_line_per_finding(tmp_path: Path):
    root = _project(tmp_path)
    result = CliRunner().invoke(main, ["health", str(root)])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == (
        "warn: pkg/wide.py:1: f: Excess Number of Function Arguments "
        "(5 parameters, flagged at 5 or more)"
    )
    assert lines[1].startswith("# 1 finding(s) in 1 of 2 file(s); 2 code lines; 500.0 findings")


def test_cli_json_carries_the_reason_and_the_computed_numbers(tmp_path: Path):
    root = _project(tmp_path)
    result = CliRunner().invoke(main, ["health", str(root), "--format", "json"])
    payload = json.loads(result.output)
    assert payload["findings"][0]["reason"].startswith("Excess Number of Function Arguments")
    assert payload["findings_total"] == 1
    assert payload["findings_per_kloc"] == 500.0  # 1 finding in 2 code lines


def test_cli_refuses_an_unmatched_file_with_a_nonzero_exit(tmp_path: Path):
    root = _project(tmp_path)
    result = CliRunner().invoke(main, ["health", str(root), "--file", "pkg/wid.py"])
    assert result.exit_code == 2
    assert "pkg/wide.py" in result.output


def test_mcp_wire_form_carries_every_field_the_cli_json_does(tmp_path: Path):
    root = _project(tmp_path)
    _content, wire = call_tool(create_server(), "archy_health", {"path": str(root)})
    assert wire is not None
    cli = json.loads(CliRunner().invoke(main, ["health", str(root), "--format", "json"]).output)
    assert set(wire) == set(cli)
    assert wire["findings"][0]["reason"] == cli["findings"][0]["reason"]
    assert wire["findings_total"] == 1  # a computed field, absent if it were a plain property
    assert wire["notes"] == cli["notes"]


def test_mcp_refusal_keeps_its_reason_on_both_calls(tmp_path: Path):
    root = _project(tmp_path)
    with pytest.raises(ValueError, match=r"matches 'nope\.py'"):
        run_health(root, files=("nope.py",))
    with pytest.raises(ToolError, match=r"matches 'nope\.py'"):
        call_tool(create_server(), "archy_health", {"path": str(root), "files": ["nope.py"]})


def test_the_released_threshold_names_still_import_from_health():
    from archy.health import (
        DEFAULT_MIN_ARGUMENTS,
        DEFAULT_MIN_BOOL_OPS,
        DEFAULT_MIN_CODE_LINES,
        DEFAULT_MIN_NESTING,
    )

    # `cs`'s Python thresholds (#870), as the smallest value flagged.
    assert (
        DEFAULT_MIN_ARGUMENTS,
        DEFAULT_MIN_CODE_LINES,
        DEFAULT_MIN_NESTING,
        DEFAULT_MIN_BOOL_OPS,
    ) == (5, 70, 4, 2)


def test_a_very_deep_expression_is_reported_not_a_recursion_error(tmp_path: Path):
    """#1571: `_nesting_depth` must use an explicit stack on a 1,500-term expression."""
    (tmp_path / "pkg").mkdir()
    source = "def f():\n    return " + "+".join(["1"] * 1500) + "\n"
    (tmp_path / "pkg" / "big.py").write_text(source)

    result = CliRunner().invoke(main, ["health", str(tmp_path), "--format", "json"])

    assert result.exit_code == 0, result.output
    assert "RecursionError" not in result.output
    assert json.loads(result.output)["findings_total"] == 0


def test_a_conditionally_defined_function_reaches_text_json_and_mcp(tmp_path: Path):
    """#1243: the same function on all three surfaces, not "0 findings" on any."""
    root = tmp_path / "p"
    root.mkdir()
    (root / "cond.py").write_text(
        "import sys\nif sys.platform:\n    def f(a, b, c, d, e):\n        return a\n",
        encoding="utf-8",
    )
    text = CliRunner().invoke(main, ["health", str(root)]).output
    assert "cond.py:3: f: Excess Number of Function Arguments" in text
    cli = json.loads(CliRunner().invoke(main, ["health", str(root), "--format", "json"]).output)
    assert [(f["function"], f["line"]) for f in cli["findings"]] == [("f", 3)]
    wire = run_health(root).model_dump()
    assert [(f["function"], f["line"]) for f in wire["findings"]] == [("f", 3)]

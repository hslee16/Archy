"""`--format github` on `archy diff` and `archy check` (#884): annotations on a PR's diff.

Expected text is worked out by hand from GitHub's workflow-command syntax: a message
escapes `%`, CR and LF; a property also escapes `,` and `:`. The cap is GitHub's 10
annotations per level per step, and a run past it must say how many were not shown.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.cli_render_github import (
    MAX_PER_LEVEL,
    Annotation,
    check_annotations,
    diff_annotations,
    escape_data,
    escape_property,
    github_lines,
)
from archy.cycles import Cycle, CycleEdge
from archy.diff import (
    CycleSetDiff,
    DiffReport,
    ReachViolationSetDiff,
    SdpViolationSetDiff,
    ViolationSetDiff,
)
from archy.layers_models import ForbidRule, ReachViolation, RequiredRule, SdpViolation, Violation
from archy.ratchet import StrictEdge, StrictFinding, StrictVerdict
from tests.cli_helpers import (
    _make_absent_layers_project,
    _make_layered_project,
    _make_sdp_violating_project,
    _make_two_cycle_project,
    _snapshot_findings_only,
    _strict,
)
from tests.git_helpers import git
from tests.git_helpers import init_git_repo as _init_git_repo

RULE = ForbidRule(from_layer="core", to_layer="cli")


def violation(path: str = "pkg/a.py", lines: tuple[int, ...] = (3,)) -> Violation:
    return Violation(rule=RULE, source="pkg.a", target="pkg.b", lines=lines, path=path)


def error(n: int) -> Annotation:
    return Annotation(level="error", title="t", message=f"m{n}", path="a.py", line=n)


def test_escaping_follows_githubs_rules_and_escapes_percent_first():
    assert escape_data("50%\r\nx") == "50%25%0D%0Ax"
    # A literal `%0A` in the input must stay literal, not become a newline.
    assert escape_data("%0A") == "%250A"
    assert escape_property("a,b:c\n") == "a%2Cb%3Ac%0A"
    # `:` and `,` are fine in a message, which GitHub reads to the end of the line.
    assert escape_data("a,b:c") == "a,b:c"


def test_a_command_has_file_line_title_and_message():
    note = Annotation(level="warning", title="T", message="M", path="src/x.py", line=7)

    assert github_lines([note]) == ["::warning file=src/x.py,line=7,title=T::M"]


def test_a_finding_with_no_file_is_still_emitted_without_one():
    note = Annotation(level="error", title="T", message="M")

    assert github_lines([note]) == ["::error title=T::M"]


def test_a_newline_in_a_message_cannot_inject_a_second_command():
    hostile = Annotation(
        level="error", title="t,file=evil.py", message="ok\n::error::pwned", path="a:b,c.py"
    )

    [line] = github_lines([hostile])

    assert "\n" not in line
    assert line == "::error file=a%3Ab%2Cc.py,title=t%2Cfile=evil.py::ok%0A::error::pwned"


def test_exactly_the_cap_is_all_annotated_with_no_overflow_notice():
    lines = github_lines([error(n) for n in range(1, MAX_PER_LEVEL + 1)])

    assert len(lines) == MAX_PER_LEVEL
    assert all(line.startswith("::error ") for line in lines)


def test_past_the_cap_a_notice_counts_what_was_not_shown_and_the_rest_are_listed():
    lines = github_lines([error(n) for n in range(1, 13)])  # 12 errors

    annotated = [line for line in lines if line.startswith("::")]
    plain = [line for line in lines if not line.startswith("::")]
    # The notice is its own level, so all 10 error slots are used and 2 are not shown.
    assert sum(line.startswith("::error ") for line in annotated) == MAX_PER_LEVEL
    assert annotated[-1].startswith("::notice ")
    assert "2 more error(s) not annotated (GitHub shows 10 per level)" in annotated[-1]
    assert plain == ["archy: a.py:11: t: m11", "archy: a.py:12: t: m12"]


def test_the_cap_is_per_level_so_warnings_are_not_crowded_out_by_errors():
    warnings = [Annotation(level="warning", title="t", message=f"w{n}") for n in range(3)]

    lines = github_lines([*[error(n) for n in range(1, 13)], *warnings])

    assert sum(line.startswith("::warning ") for line in lines) == 3


def test_a_diff_reports_each_added_finding_and_none_that_were_resolved():
    cycle = Cycle(
        modules=("pkg.a", "pkg.b"),
        edges=(CycleEdge(source="pkg.a", target="pkg.b", lines=(2,), path="pkg/a.py"),),
    )
    result = DiffReport(
        score_delta=None,
        cycles=CycleSetDiff(added=(cycle,), resolved=(cycle,)),
        violations=ViolationSetDiff(added=(violation(),), resolved=(violation("pkg/old.py"),)),
        required_violations=ReachViolationSetDiff(
            added=(
                ReachViolation(
                    rule=RequiredRule(source="pkg.**", must_reach="pkg.reg"),
                    module="pkg.a",
                    detail="pkg.a does not reach pkg.reg",
                ),
            )
        ),
    )

    lines = github_lines(diff_annotations(result, strict=True, root=Path.cwd()))

    assert lines == [
        "::error file=pkg/a.py,line=3,title=archy layer violation::pkg.a imports pkg.b, "
        "which breaks core -> cli; the baseline has no such edge",
        "::error title=archy required-reach violation::pkg.a does not reach pkg.reg"
        "; the baseline did not have it",
        "::error file=pkg/a.py,line=2,title=archy new cycle::new import cycle of 2 module(s): "
        "pkg.a, pkg.b",
    ]


def test_without_strict_a_diff_finding_is_a_warning_because_the_exit_code_is_zero():
    result = DiffReport(
        score_delta=None,
        cycles=CycleSetDiff(),
        violations=ViolationSetDiff(added=(violation(),)),
    )

    [line] = github_lines(diff_annotations(result, strict=False, root=Path.cwd()))

    assert line.startswith("::warning file=pkg/a.py,line=3,")


def test_a_violation_with_no_recorded_path_is_emitted_without_a_file():
    [note] = check_annotations([violation(path="", lines=())], [], root=Path.cwd())

    assert note.path == ""
    assert note.line is None


def test_check_annotates_a_layer_violation_at_its_import_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = _make_layered_project(tmp_path, with_violation=True)
    monkeypatch.chdir(project)

    result = CliRunner().invoke(main, ["check", str(project), "--format", "github"])

    assert result.exit_code == 1
    assert result.stdout.splitlines()[0] == (
        "::error file=myapp/core/api.py,line=1,title=archy layer violation::myapp.core.api "
        "imports myapp.cli.runner, which breaks core -> cli"
    )
    assert "layer violation(s)" in result.stdout  # the text report still follows


@pytest.mark.parametrize("mode", [None, "error", "warn"])
def test_check_annotates_sdp_only_when_it_fails_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str | None
):
    _init_git_repo(tmp_path)
    sub = tmp_path / "services"
    sub.mkdir()
    project = _make_sdp_violating_project(sub)
    (project / "archy.yaml").write_text(
        "layers: {}\nforbid: []\nsdp:\n  enabled: true\n" + (f"  mode: {mode}\n" if mode else ""),
        encoding="utf-8",
    )
    monkeypatch.chdir(sub)

    result = CliRunner().invoke(main, ["check", ".", "--format", "github"])

    assert "1 SDP violation(s)" in result.stdout  # the fixture must exercise SDP
    errors = [line for line in result.stdout.splitlines() if line.startswith("::error ")]
    if mode == "warn":
        assert result.exit_code == 0
        assert errors == []
    else:
        assert result.exit_code == 1
        assert errors == [
            "::error file=services/myapp/a.py,line=1,title=archy SDP violation::"
            "myapp.a (I=0.25) imports myapp.b (I=0.75, gap=+0.50)"
        ]


@pytest.mark.parametrize("minimum", [0, 2])
def test_check_annotates_a_presence_shortfall_without_a_file(tmp_path: Path, minimum: int):
    project = _make_absent_layers_project(tmp_path)
    config = project / "archy.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "min_layers_present: 2", f"min_layers_present: {minimum}"
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(main, ["check", str(project), "--format", "github"])

    errors = [line for line in result.stdout.splitlines() if line.startswith("::error ")]
    if minimum == 2:
        assert result.exit_code == 1
        message = "FAIL: 0 layer(s) present, min_layers_present is 2"
        assert errors == [f"::error title=archy layer presence::{message}"]
        assert f"#   {message}" in result.stdout
    else:
        assert result.exit_code == 0
        assert errors == []


def test_check_sdp_annotations_reuse_anchoring_and_escaping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(tmp_path)
    sdp = SdpViolation(
        source="pkg.a\n::error::injected",
        target="pkg.b",
        source_instability=0.25,
        target_instability=0.75,
        path="pkg/a%,:b.py",
        lines=(3, 9),
    )

    notes = check_annotations([], [], sdp_violations=[sdp, sdp], root=tmp_path / "sub")

    assert (
        github_lines(notes)
        == [
            "::error file=sub/pkg/a%25%2C%3Ab.py,line=3,title=archy SDP violation::"
            "pkg.a%0A::error::injected (I=0.25) imports pkg.b (I=0.75, gap=+0.50)"
        ]
        * 2
    )


@pytest.mark.parametrize("path, lines", [("", ()), ("../external.py", (4,))])
def test_check_sdp_preserves_the_existing_anchor_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, lines: tuple[int, ...]
):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    sdp = SdpViolation(
        source="pkg.a",
        target="pkg.b",
        source_instability=0.25,
        target_instability=0.75,
        path=path,
        lines=lines,
    )

    [note] = check_annotations([], [], sdp_violations=[sdp], root=repo)

    assert (note.path, note.line) == (path, lines[0] if lines else None)
    assert len(github_lines([note])) == 1


def test_a_project_in_a_subdirectory_is_annotated_relative_to_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    (tmp_path / "services").mkdir()
    project = _make_layered_project(tmp_path / "services", with_violation=True)
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, ["check", str(project), "--format", "github"])

    first = result.stdout.splitlines()[0]
    # The file is repo-relative (`services/myapp/...`), or GitHub puts it on no file at all.
    assert first.startswith("::error file=services/myapp/core/api.py,line=1,")


def test_a_clean_check_prints_no_annotation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    project = _make_layered_project(tmp_path, with_violation=False)
    monkeypatch.chdir(project)

    result = CliRunner().invoke(main, ["check", str(project), "--format", "github"])

    assert result.exit_code == 0
    assert "::" not in result.stdout


def test_strict_diff_annotates_each_new_cycle_as_an_error_and_still_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = _make_two_cycle_project(tmp_path)
    monkeypatch.chdir(project)

    result = _strict(project, "--format", "github")

    assert result.exit_code == 1
    errors = [ln for ln in result.stdout.splitlines() if ln.startswith("::error ")]
    assert len(errors) == 2  # a<->b and c<->d are the two new cycles
    assert all("title=archy new cycle" in ln and "file=pkg/" in ln for ln in errors)
    assert "# strict: FAIL" in result.stdout


def test_strict_diff_annotates_a_refused_verdict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    project = _make_layered_project(tmp_path, with_violation=True)
    monkeypatch.chdir(project)
    assert _snapshot_findings_only(project).exit_code == 0
    (project / "archy.yaml").unlink()

    result = _strict(project, "--format", "github")

    assert result.exit_code == 1, result.output
    errors = [ln for ln in result.stdout.splitlines() if ln.startswith("::error ")]
    assert len(errors) == 1
    assert errors[0].startswith(
        "::error title=archy strict verdict refused::the baseline records 1 layer violation(s)"
    )
    assert "no archy.yaml was found" in errors[0]
    assert "# strict: FAIL" in result.stdout


def test_diff_without_strict_annotates_warnings_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = _make_two_cycle_project(tmp_path)
    monkeypatch.chdir(project)

    result = CliRunner().invoke(
        main,
        ["diff", str(project), "--baseline", str(project / "base.json"), "--format", "github"],
    )

    assert result.exit_code == 0
    assert sum(ln.startswith("::warning ") for ln in result.stdout.splitlines()) == 2
    assert "::error" not in result.stdout


def test_diff_json_and_text_formats_carry_no_workflow_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    project = _make_two_cycle_project(tmp_path)
    monkeypatch.chdir(project)
    base = ["diff", str(project), "--baseline", str(project / "base.json")]

    for fmt in ("text", "json"):
        result = CliRunner().invoke(main, [*base, "--format", fmt])
        assert "::warning" not in result.stdout
        assert "::error" not in result.stdout


def test_the_annotation_goes_on_the_first_import_line_when_an_edge_is_imported_twice():
    [note] = check_annotations([violation(lines=(3, 9))], [], root=Path.cwd())

    assert note.line == 3


def test_check_annotates_an_unsatisfied_required_reach_rule_without_a_file():
    unsatisfied = ReachViolation(
        rule=RequiredRule(source="pkg.**", must_reach="pkg.reg"),
        module="pkg.a",
        detail="pkg.a does not reach pkg.reg",
    )

    [note] = check_annotations([], [unsatisfied], root=Path.cwd())

    assert (note.level, note.path, note.line) == ("error", "", None)
    assert note.message == "pkg.a does not reach pkg.reg"


def test_diff_annotates_added_sdp_violations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sub = tmp_path / "sub"
    sub.mkdir()
    monkeypatch.chdir(tmp_path)
    sdp = SdpViolation(
        source="pkg.stable",
        target="pkg.unstable",
        source_instability=0.0,
        target_instability=0.75,
        lines=(4,),
        path="pkg/stable.py",
    )
    report = DiffReport(
        score_delta=None,
        cycles=CycleSetDiff(),
        violations=ViolationSetDiff(),
        sdp_violations=SdpViolationSetDiff(added=(sdp,), resolved=()),
    )

    [err] = diff_annotations(report, strict=True, root=sub)
    [warn] = diff_annotations(report, strict=False, root=sub)

    assert (err.level, err.title, err.path, err.line) == (
        "warning",
        "archy SDP violation",
        "sub/pkg/stable.py",
        4,
    )
    assert err.message == (
        "pkg.stable (I=0.00) imports pkg.unstable (I=0.75, gap=+0.75); "
        "not an SDP violation in the baseline"
    )
    assert warn.level == "warning"


def test_diff_places_cycles_before_sdp_annotations():
    sdp = SdpViolation(
        source="pkg.stable",
        target="pkg.unstable",
        source_instability=0.0,
        target_instability=0.75,
        lines=(4,),
        path="pkg/stable.py",
    )
    cycle = Cycle(
        modules=("pkg.a", "pkg.b"),
        edges=(CycleEdge(source="pkg.a", target="pkg.b", path="pkg/a.py", lines=(1,)),),
    )
    report = DiffReport(
        score_delta=None,
        cycles=CycleSetDiff(added=(cycle,), resolved=()),
        violations=ViolationSetDiff(),
        sdp_violations=SdpViolationSetDiff(added=(sdp,), resolved=()),
    )

    notes = diff_annotations(report, strict=False, root=Path.cwd())
    assert [n.title for n in notes] == ["archy new cycle", "archy SDP violation"]


def test_github_annotations_anchor_to_git_root_from_subdirectory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    _init_git_repo(tmp_path)
    sub = tmp_path / "app"
    sub.mkdir()
    _make_layered_project(sub, with_violation=True)
    monkeypatch.chdir(sub)

    result = CliRunner().invoke(main, ["check", ".", "--format", "github"])

    first = result.stdout.splitlines()[0]
    assert first.startswith("::error file=app/myapp/core/api.py,line=1,")


def test_github_annotations_prefer_git_root_over_github_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    _make_layered_project(repo, with_violation=True)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.chdir(repo)

    result = CliRunner().invoke(main, ["check", ".", "--format", "github"])

    first = result.stdout.splitlines()[0]
    assert first.startswith("::error file=myapp/core/api.py,line=1,")


def test_github_annotations_fall_back_to_github_workspace_without_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    sub = tmp_path / "services" / "api"
    sub.mkdir(parents=True)
    project = _make_layered_project(sub, with_violation=True)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path))
    monkeypatch.chdir(sub)

    result = CliRunner().invoke(main, ["check", str(project), "--format", "github"])

    first = result.stdout.splitlines()[0]
    assert first.startswith("::error file=services/api/myapp/core/api.py,line=1,")


def test_github_annotations_skip_stale_github_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    sub = tmp_path / "app"
    sub.mkdir()
    _make_layered_project(sub, with_violation=True)
    monkeypatch.setenv("GITHUB_WORKSPACE", str(tmp_path / "nonexistent-workspace"))
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(main, ["check", str(sub), "--format", "github"])

    first = result.stdout.splitlines()[0]
    assert first.startswith("::error file=app/myapp/core/api.py,line=1,")


def test_github_diff_annotations_anchor_violation_and_cycle_from_subdirectory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("GITHUB_WORKSPACE", raising=False)
    _init_git_repo(tmp_path)
    sub = tmp_path / "app"
    sub.mkdir()
    _make_layered_project(sub, with_violation=False)
    (sub / "myapp" / "a.py").write_text("", encoding="utf-8")
    (sub / "myapp" / "b.py").write_text("", encoding="utf-8")
    snap = _snapshot_findings_only(sub)
    assert snap.exit_code == 0, snap.output

    # Add both a layer violation and a new cycle on top of the baseline.
    (sub / "myapp" / "core" / "api.py").write_text(
        "from myapp.cli.runner import go\n", encoding="utf-8"
    )
    (sub / "myapp" / "a.py").write_text("import myapp.b\n", encoding="utf-8")
    (sub / "myapp" / "b.py").write_text("import myapp.a\n", encoding="utf-8")
    monkeypatch.chdir(sub)

    result = CliRunner().invoke(
        main, ["diff", ".", "--baseline", "base.json", "--format", "github"]
    )

    lines = result.stdout.splitlines()
    assert any(line.startswith("::warning file=app/myapp/core/api.py,line=1,") for line in lines), (
        result.stdout
    )
    assert any(
        line.startswith("::warning file=app/myapp/a.py,line=1,")
        or line.startswith("::warning file=app/myapp/b.py,line=1,")
        for line in lines
    ), result.stdout


def test_strict_annotations_follow_the_verdict_on_each_cycle(tmp_path: Path):
    """HEAD has a <-> b. Growing it through c is carried by the ratchet, so it is
    a warning; a new d <-> e cycle fails, at an edge no baseline cycle had."""
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("import pkg.b\n")
    (pkg / "b.py").write_text("import pkg.a\n")
    (pkg / "d.py").write_text("import pkg.e\n")
    (pkg / "e.py").write_text("")
    _init_git_repo(tmp_path)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    (pkg / "a.py").write_text("import pkg.b\nimport pkg.c\n")
    (pkg / "c.py").write_text("import pkg.a\n")
    (pkg / "e.py").write_text("import pkg.d\n")

    result = CliRunner().invoke(
        main, ["diff", str(tmp_path), "--since", "HEAD", "--strict", "--format", "github"]
    )

    cycles = [ln for ln in result.output.splitlines() if "import cycle of" in ln]
    errors = [ln for ln in cycles if ln.startswith("::error ")]
    warnings = [ln for ln in cycles if ln.startswith("::warning ")]
    assert result.exit_code == 1, result.output
    assert errors == [
        "::error file=pkg/d.py,line=1,title=archy new cycle::new import cycle of 2 module(s): "
        "pkg.d, pkg.e"
    ]
    assert len(warnings) == 1, result.output
    assert (
        "carried by the ratchet::import cycle of 3 module(s): pkg.a, pkg.b, pkg.c" in (warnings[0])
    )


def test_a_strict_cycle_error_is_anchored_on_a_closing_edge():
    """a -> b was already in a cycle, so only c -> a closed this one."""
    cycle = Cycle(
        modules=("pkg.a", "pkg.b", "pkg.c"),
        edges=(
            CycleEdge(source="pkg.a", target="pkg.b", lines=(1,), path="pkg/a.py"),
            CycleEdge(source="pkg.c", target="pkg.a", lines=(2,), path="pkg/c.py"),
        ),
    )
    finding = StrictFinding(
        kind="cycle",
        modules=cycle.modules,
        edges=(StrictEdge(source="pkg.c", target="pkg.a"),),
        detail="",
    )
    result = DiffReport(
        score_delta=None,
        cycles=CycleSetDiff(added=(cycle,), resolved=()),
        violations=ViolationSetDiff(added=(), resolved=()),
        strict=StrictVerdict(baseline="HEAD", findings=(finding,)),
    )

    (note,) = diff_annotations(result, strict=True, root=Path.cwd())

    assert (note.level, note.path, note.line) == ("error", "pkg/c.py", 2)

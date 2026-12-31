from __future__ import annotations

import json
from pathlib import Path

from archy.cycles import Cycle, CycleEdge
from archy.diff import (
    compute_diff,
    read_snapshot,
    take_snapshot,
    write_snapshot,
)
from archy.diff_sets import cycle_set_diff, sdp_violation_set_diff
from archy.graph import build_graph
from archy.layers import ReachViolation, RequiredRule, SdpViolation


def _make_clean(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("from pkg.b import thing\n")
    (pkg / "b.py").write_text("")
    return tmp_path


def test_snapshot_round_trip_through_disk(tmp_path: Path):
    project = _make_clean(tmp_path)
    target = project / ".archy" / "baseline.json"
    write_snapshot(take_snapshot(build_graph(project)), target)
    loaded = read_snapshot(target)
    assert loaded is not None
    assert loaded.score is not None
    assert loaded.score.overall > 0


def test_read_snapshot_returns_none_when_missing(tmp_path: Path):
    assert read_snapshot(tmp_path / ".archy" / "baseline.json") is None


def test_diff_clean_baseline_clean_current_is_zero(tmp_path: Path):
    project = _make_clean(tmp_path)
    g = build_graph(project)
    snap = take_snapshot(g)
    result = compute_diff(snap, snap)
    assert result.score_delta is not None
    assert result.score_delta.overall == 0.0
    assert result.cycles.added == ()
    assert result.cycles.resolved == ()
    assert result.violations.added == ()
    assert result.violations.resolved == ()


def test_diff_flags_newly_introduced_cycle(tmp_path: Path):
    project = _make_clean(tmp_path)
    baseline = take_snapshot(build_graph(project))
    # Adding `from pkg.a` here turns the existing a -> b chain into a 2-cycle,
    # which is what we want compute_diff to surface as cycles.added.
    (project / "pkg" / "b.py").write_text("from pkg.a import thing\n")
    current = take_snapshot(build_graph(project))
    result = compute_diff(baseline, current)
    assert result.score_delta is not None
    assert result.score_delta.acyclicity < 0
    assert len(result.cycles.added) == 1
    assert set(result.cycles.added[0].modules) == {"pkg.a", "pkg.b"}
    assert result.cycles.resolved == ()


def test_diff_flags_resolved_cycle(tmp_path: Path):
    project = _make_clean(tmp_path)
    # The baseline must already contain the cycle; otherwise compute_diff would
    # flag the post-edit state as `added` rather than the baseline-only state
    # as `resolved`.
    (project / "pkg" / "b.py").write_text("from pkg.a import thing\n")
    baseline = take_snapshot(build_graph(project))
    (project / "pkg" / "b.py").write_text("")
    current = take_snapshot(build_graph(project))
    result = compute_diff(baseline, current)
    assert result.cycles.added == ()
    assert len(result.cycles.resolved) == 1


def _make_sdp_pattern(tmp_path: Path, *, a_imports_b: bool) -> Path:
    # See test_run_check_reports_sdp_violations_when_enabled in test_mcp for
    # the I-calculation of this pattern; a -> b is the violation edge.
    pkg = tmp_path / "myapp"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("from myapp.b import thing\n" if a_imports_b else "")
    (pkg / "b.py").write_text("from myapp import y1, y2, y3\n")
    for name in ("y1", "y2", "y3"):
        (pkg / f"{name}.py").write_text("")
    for name in ("x1", "x2", "x3"):
        (pkg / f"{name}.py").write_text("from myapp.a import thing\n")
    return tmp_path


def test_snapshot_captures_sdp_violations_when_enabled(tmp_path: Path):
    project = _make_sdp_pattern(tmp_path, a_imports_b=True)
    config_path = project / "archy.yaml"
    config_path.write_text("layers: {}\nforbid: []\nsdp:\n  enabled: true\n  tolerance: 0.0\n")
    snap = take_snapshot(build_graph(project), config_path=config_path)
    [sdp_v] = [v for v in snap.sdp_violations if v.source == "myapp.a"]
    assert sdp_v.target == "myapp.b"
    target = project / ".archy" / "baseline.json"
    write_snapshot(snap, target)
    loaded = read_snapshot(target)
    assert loaded is not None
    [loaded_v] = [v for v in loaded.sdp_violations if v.source == "myapp.a"]
    assert loaded_v.target == "myapp.b"


def test_diff_flags_newly_introduced_sdp_violation(tmp_path: Path):
    project = _make_sdp_pattern(tmp_path, a_imports_b=False)
    config_path = project / "archy.yaml"
    config_path.write_text("layers: {}\nforbid: []\nsdp:\n  enabled: true\n  tolerance: 0.0\n")
    baseline = take_snapshot(build_graph(project), config_path=config_path)
    assert baseline.sdp_violations == ()
    (project / "myapp" / "a.py").write_text("from myapp.b import thing\n")
    current = take_snapshot(build_graph(project), config_path=config_path)
    result = compute_diff(baseline, current)
    [added] = [v for v in result.sdp_violations.added if v.source == "myapp.a"]
    assert added.target == "myapp.b"
    assert result.sdp_violations.resolved == ()


def test_diff_flags_newly_introduced_violation(tmp_path: Path):
    pkg = tmp_path / "myapp"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    core = pkg / "core"
    core.mkdir()
    (core / "__init__.py").write_text("")
    (core / "api.py").write_text("")
    cli = pkg / "cli"
    cli.mkdir()
    (cli / "__init__.py").write_text("")
    (cli / "runner.py").write_text("")
    config_path = tmp_path / "archy.yaml"
    config_path.write_text(
        "layers:\n"
        "  core: {modules: [myapp.core.**]}\n"
        "  cli: {modules: [myapp.cli.**]}\n"
        "forbid:\n"
        "  - {from: core, to: cli}\n"
    )
    baseline = take_snapshot(build_graph(tmp_path), config_path=config_path)
    assert baseline.violations == ()
    # core -> cli is the forbidden direction; this edit lets find_violations
    # report a violation that compute_diff should flag as violations.added.
    (core / "api.py").write_text("from myapp.cli.runner import go\n")
    current = take_snapshot(build_graph(tmp_path), config_path=config_path)
    result = compute_diff(baseline, current)
    assert len(result.violations.added) == 1
    [added] = result.violations.added
    assert added.rule.from_layer == "core"
    assert added.rule.to_layer == "cli"
    assert result.violations.resolved == ()


def _make_registry_project(tmp_path: Path, *, bootstrap: str) -> Path:
    app = tmp_path / "app"
    (app / "core").mkdir(parents=True)
    (app / "commands").mkdir(parents=True)
    (app / "__init__.py").write_text("")
    (app / "core" / "__init__.py").write_text("")
    (app / "core" / "model_registry.py").write_text("REGISTRY = {}\n")
    (app / "commands" / "__init__.py").write_text(bootstrap)
    (app / "commands" / "setup_user.py").write_text("x = 1\n")
    (tmp_path / "archy.yaml").write_text(
        "layers: {}\nforbid: []\n"
        "required:\n"
        "  - source: 'app.commands.*'\n"
        "    must_reach: app.core.model_registry\n"
        "    reason: standalone entrypoints need the full mapper registry\n"
    )
    return tmp_path


def test_diff_flags_a_removed_bootstrap_import(tmp_path: Path):
    """The ratchet: deleting a seemingly-unused import must show as a regression.

    This is the shape the feature exists to catch on the second pass. To every
    other tool -- and to an agent tidying imports -- that line is dead code.
    """
    bootstrap = "from app.core import model_registry\n"
    project = _make_registry_project(tmp_path, bootstrap=bootstrap)
    config_path = project / "archy.yaml"
    baseline = take_snapshot(build_graph(project), config_path=config_path)
    assert baseline.required_violations == ()

    (project / "app" / "commands" / "__init__.py").write_text("")
    current = take_snapshot(build_graph(project), config_path=config_path)

    result = compute_diff(baseline, current)
    [added] = result.required_violations.added
    assert added.module == "app.commands.setup_user"
    assert added.rule.reason == "standalone entrypoints need the full mapper registry"
    assert result.required_violations.resolved == ()


def test_diff_flags_a_restored_bootstrap_import_as_resolved(tmp_path: Path):
    project = _make_registry_project(tmp_path, bootstrap="")
    config_path = project / "archy.yaml"
    baseline = take_snapshot(build_graph(project), config_path=config_path)
    assert len(baseline.required_violations) == 1

    (project / "app" / "commands" / "__init__.py").write_text(
        "from app.core import model_registry\n"
    )
    current = take_snapshot(build_graph(project), config_path=config_path)

    result = compute_diff(baseline, current)
    assert result.required_violations.added == ()
    assert [v.module for v in result.required_violations.resolved] == ["app.commands.setup_user"]


def test_snapshot_roundtrips_required_violations(tmp_path: Path):
    """The baseline is written to disk and read back by a later process."""
    project = _make_registry_project(tmp_path, bootstrap="")
    snap = take_snapshot(build_graph(project), config_path=project / "archy.yaml")
    target = tmp_path / ".archy" / "baseline.json"
    write_snapshot(snap, target)

    restored = read_snapshot(target)

    assert restored is not None
    assert restored.required_violations == snap.required_violations


def test_snapshot_roundtrips_an_entrypoints_rule_scope(tmp_path: Path):
    """`within` is part of the rule's identity on disk, not dropped on write."""
    project = _make_registry_project(tmp_path, bootstrap="")
    (project / "app" / "worker.py").write_text('if __name__ == "__main__":\n    pass\n')
    (project / "archy.yaml").write_text(
        "layers: {}\nforbid: []\n"
        "required:\n"
        "  - source: '@entrypoints'\n"
        "    within: 'app.**'\n"
        "    must_reach: app.core.database.model_registry\n"
    )
    snap = take_snapshot(build_graph(project), config_path=project / "archy.yaml")
    target = tmp_path / ".archy" / "baseline.json"
    write_snapshot(snap, target)

    restored = read_snapshot(target)

    assert restored is not None
    assert [v.rule.within for v in snap.required_violations] == ["app.**"]
    assert restored.required_violations == snap.required_violations


def test_diff_keys_reach_violations_by_rule_scope(tmp_path: Path):
    """Two rules that differ only in `within` are different rules: moving a
    module's failure from one to the other is a resolve plus an add."""
    rule = RequiredRule(source="@entrypoints", must_reach="core.registry", within="app.**")
    old = ReachViolation(rule=rule, module="app.worker", detail="x")
    new = ReachViolation(
        rule=rule.model_copy(update={"within": "app.workers.**"}), module="app.worker", detail="x"
    )

    base = take_snapshot(build_graph(_make_clean(tmp_path)))
    result = compute_diff(
        base.model_copy(update={"required_violations": (old,)}),
        base.model_copy(update={"required_violations": (new,)}),
    )

    assert result.required_violations.added == (new,)
    assert result.required_violations.resolved == (old,)


def test_diff_does_not_resolve_failures_of_a_rule_that_went_dead(tmp_path: Path):
    """A rule that could not be evaluated now says nothing about its modules.

    Before: `app.worker` fails. After: pyproject.toml is unreadable, so the
    rule yields one `module=None` row. The worker's failure is unknown, not
    fixed, so it must not be reported as resolved; the dead row is the news.
    """
    rule = RequiredRule(source="@entrypoints", must_reach="core.registry")
    failing = ReachViolation(rule=rule, module="app.worker", detail="x")
    dead = ReachViolation(rule=rule, module=None, detail="pyproject.toml could not be read")
    base = take_snapshot(build_graph(_make_clean(tmp_path)))

    result = compute_diff(
        base.model_copy(update={"required_violations": (failing,)}),
        base.model_copy(update={"required_violations": (dead,)}),
    )

    assert result.required_violations.resolved == ()
    assert result.required_violations.added == (dead,)


def test_snapshot_reads_a_baseline_written_before_required_reach_existed(tmp_path: Path):
    """An old baseline.json has no `required_violations` key at all.

    It must load rather than raise, and read as "none at baseline" so a current
    failure surfaces as `added`. Over-reporting a regression is the safe
    direction; silently dropping one is not.
    """
    project = _make_registry_project(tmp_path, bootstrap="")
    snap = take_snapshot(build_graph(project), config_path=project / "archy.yaml")
    target = tmp_path / ".archy" / "baseline.json"
    write_snapshot(snap, target)
    payload = json.loads(target.read_text())
    del payload["required_violations"]
    target.write_text(json.dumps(payload))

    restored = read_snapshot(target)

    assert restored is not None
    assert restored.required_violations == ()
    assert len(compute_diff(restored, snap).required_violations.added) == 1


def test_findings_only_baseline_round_trips_without_score_or_lines(tmp_path: Path):
    """The committed form keeps what identifies a finding and nothing that
    churns: the cycle, its edges and the module list survive, the score and
    line numbers do not."""
    project = _make_clean(tmp_path)
    (project / "pkg" / "b.py").write_text("from pkg.a import thing\n")
    snap = take_snapshot(build_graph(project))
    assert snap.cycles and snap.cycles[0].edges[0].lines  # the fixture has lines to drop
    target = tmp_path / "archy-baseline.json"
    write_snapshot(snap, target, findings_only=True)

    restored = read_snapshot(target)

    assert restored is not None
    assert restored.score is None
    assert restored.modules == snap.modules
    assert [c.modules for c in restored.cycles] == [c.modules for c in snap.cycles]
    assert all(e.lines == () for c in restored.cycles for e in c.edges)


def test_diff_against_a_findings_only_baseline_has_no_score_delta(tmp_path: Path):
    project = _make_clean(tmp_path)
    snap = take_snapshot(build_graph(project))
    target = tmp_path / "archy-baseline.json"
    write_snapshot(snap, target, findings_only=True)
    restored = read_snapshot(target)
    assert restored is not None

    result = compute_diff(restored, snap)

    assert result.score_delta is None


def test_strict_refuses_any_archy_snapshot_file_not_only_the_scans_own(tmp_path: Path):
    """`archy snapshot .` from a parent writes its own .archy/baseline.json,
    which an agent's next snapshot rewrites just the same."""
    from archy.diff import strict_baseline_problem

    parent_file = tmp_path / ".archy" / "baseline.json"
    problem = strict_baseline_problem(
        tmp_path / "app", parent_file, suggested=Path("archy-baseline.json")
    )

    assert problem is not None
    assert "the file `archy snapshot` overwrites" in problem


def test_strict_baseline_check_survives_an_unreadable_snapshot_dir(tmp_path: Path, monkeypatch):
    """Python 3.10's `Path.exists` raises on an unreadable parent; the check
    must treat that as "not the same file", not crash the gate."""
    from archy.diff import strict_baseline_problem

    good = tmp_path / "good.json"
    good.write_text("{}")
    (tmp_path / ".archy").mkdir()
    (tmp_path / ".archy" / "baseline.json").write_text("{}")

    def boom(self, other):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "samefile", boom)

    assert strict_baseline_problem(tmp_path, good, suggested=Path("x.json")) is None


def test_create_baseline_command_quotes_paths_with_spaces(tmp_path: Path):
    from archy.diff import create_baseline_command

    command = create_baseline_command(Path("my proj"), Path("my proj/base.json"))

    assert command == "archy snapshot 'my proj' --findings-only --out 'my proj/base.json'"


def _sdp(source: str, target: str, *, lines: tuple[int, ...] = (1,)) -> SdpViolation:
    return SdpViolation(
        source=source,
        target=target,
        source_instability=0.1,
        target_instability=0.9,
        lines=lines,
    )


def _cycle(*modules: str, lines: tuple[int, ...] = (1,)) -> Cycle:
    edges = tuple(
        CycleEdge(source=m, target=modules[(i + 1) % len(modules)], lines=lines)
        for i, m in enumerate(modules)
    )
    return Cycle(modules=modules, edges=edges)


def test_sdp_diff_identity_is_the_ordered_source_target_pair():
    # Hand-worked: a->b is kept (same pair, different line numbers and
    # instability are NOT a change); a->c is new; b->a is a DIFFERENT pair from
    # a->b, so it is added rather than matched; a->d is gone.
    baseline = (_sdp("a", "b", lines=(3,)), _sdp("a", "d"))
    current = (_sdp("a", "b", lines=(9,)), _sdp("a", "c"), _sdp("b", "a"))
    diff = sdp_violation_set_diff(baseline, current)
    assert {(v.source, v.target) for v in diff.added} == {("a", "c"), ("b", "a")}
    assert {(v.source, v.target) for v in diff.resolved} == {("a", "d")}


def test_cycle_diff_identity_is_the_module_set_not_the_rotation():
    # The same three modules found starting from a different member is the same
    # cycle; a different member set is a different cycle.
    baseline = (_cycle("a", "b", "c"), _cycle("x", "y"))
    current = (_cycle("b", "c", "a"), _cycle("p", "q"))
    diff = cycle_set_diff(baseline, current)
    assert [set(c.modules) for c in diff.added] == [{"p", "q"}]
    assert [set(c.modules) for c in diff.resolved] == [{"x", "y"}]


def test_findings_only_rows_for_required_reach_drop_the_prose_detail_and_sort():
    """`detail` can embed an absolute path or a derived reason, so a committed baseline omits it."""
    from archy.diff import _required_rows_without_detail

    rows = [
        {"source": "b", "must_reach": "x", "module": "b.m", "detail": "/abs/path says why"},
        {"source": "a", "must_reach": "x", "module": "a.m", "detail": "another reason"},
    ]

    assert _required_rows_without_detail(rows) == [
        {"source": "a", "must_reach": "x", "module": "a.m"},
        {"source": "b", "must_reach": "x", "module": "b.m"},
    ]

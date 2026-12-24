from __future__ import annotations

from pathlib import Path

import pytest

from archy.diff import compute_diff, take_snapshot
from archy.graph import UnresolvedHint, build_graph
from archy.simulate import EdgeSpec, find_simulate


def _internal(root: Path):
    g = build_graph(root)
    g.remove_nodes_from([n for n, d in g.nodes(data=True) if d.get("external")])
    return g


def _make_pkg(tmp_path: Path, files: dict[str, str]) -> Path:
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for name, body in files.items():
        (pkg / name).write_text(body)
    return tmp_path


def test_simulate_does_not_pay_for_the_call_weighted_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """`score_delta` has no such field. A snapshot that is kept still records it."""
    g = _internal(_make_pkg(tmp_path, {"a.py": "from app import b\n", "b.py": ""}))
    assert take_snapshot(g).score.inputs.modularity_weighted_community_count > 0

    def _unwanted(graph):
        raise AssertionError("call-weighted modularity was computed")

    monkeypatch.setattr("archy.score.compute_modularity_weighted", _unwanted)

    report = find_simulate(g, add=[("app.b", "app.a")], remove=[])

    assert report.applied.added_edges
    with pytest.raises(AssertionError, match="call-weighted"):
        take_snapshot(g)


# --- delta classification -----------------------------------------------------


def test_add_edge_that_closes_a_cycle_is_reported(tmp_path: Path):
    # Minimal indirect (3-node) cycle so the test exercises transitive closure,
    # not just a direct back-edge: a -> b, c -> a, and the added b -> c closes it.
    project = _make_pkg(
        tmp_path,
        {"a.py": "from app.b import x\n", "b.py": "", "c.py": "from app.a import y\n"},
    )
    g = _internal(project)
    result = find_simulate(g, add=[("app.b", "app.c")], remove=[], project_root=project)
    assert [(e.source, e.target) for e in result.applied.added_edges] == [("app.b", "app.c")]
    [cycle] = result.cycles.added
    assert set(cycle.modules) == {"app.a", "app.b", "app.c"}
    assert result.score_delta.acyclicity < 0
    assert result.propagation_cost.after > result.propagation_cost.before


def test_remove_edge_that_breaks_a_cycle_is_reported(tmp_path: Path):
    project = _make_pkg(
        tmp_path,
        {"a.py": "from app.b import x\n", "b.py": "from app.a import y\n"},
    )
    g = _internal(project)
    result = find_simulate(g, add=[], remove=[("app.a", "app.b")], project_root=project)
    [cycle] = result.cycles.resolved
    assert set(cycle.modules) == {"app.a", "app.b"}


@pytest.mark.parametrize(("source", "target"), [("app.b", "app.a"), ("app.a", "app.z")])
def test_run_simulate_serializes_cycle_closing_edge_in_both_name_orders(
    tmp_path: Path, source: str, target: str
):
    from archy.mcp_runs import run_simulate

    project = _make_pkg(
        tmp_path,
        {
            source.rsplit(".", 1)[1] + ".py": "X = 1\n",
            target.rsplit(".", 1)[1] + ".py": f"from app import {source.rsplit('.', 1)[1]}\n",
        },
    )

    payload = run_simulate(
        project, add=[EdgeSpec.model_validate({"from": source, "to": target})], remove=[]
    ).model_dump()

    assert payload["new_back_edges"] == ({"source": source, "target": target},)


def test_unresolved_endpoint_reported_and_skipped(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(g, add=[("app.a", "app.nope")], remove=[], project_root=project)
    assert "app.nope" in result.applied.unresolved
    assert result.applied.added_edges == ()


def test_unresolved_endpoints_are_deduplicated(tmp_path: Path):
    # Regression for #165: a name that fails to resolve across several specs is
    # one failed endpoint, not several. The echoed `unresolved` tuple must list
    # it once (matching the de-dup already applied to resolved pairs).
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g,
        add=[("bad", "app.a"), ("bad", "app.b")],
        remove=[("bad", "app.a")],
        project_root=project,
    )
    assert result.applied.unresolved == ("bad",)


def test_self_loop_removal_is_simulable(tmp_path: Path):
    # archy's resolver does produce self-edges (e.g. `from . import a as a`),
    # so removing one must be simulable, not rejected. Regression for a bug the
    # oracle bench caught on rich.box.
    project = _make_pkg(tmp_path, {"a.py": "from app import a as a\n"})
    g = _internal(project)
    # Precondition: the resolver must actually produce a self-edge, else the
    # removal under test is moot and the regression would silently pass.
    assert g.has_edge("app.a", "app.a")
    result = find_simulate(g, add=[], remove=[("app.a", "app.a")], project_root=project)
    assert [(e.source, e.target) for e in result.applied.removed_edges] == [("app.a", "app.a")]
    assert result.applied.rejected == ()


def test_self_loop_add_is_simulable(tmp_path: Path):
    # Mirror of removal: an add of {from: x, to: x} must land in applied, not
    # rejected. Pins #567 against the old docstring that listed self-loops as
    # rejected.
    project = _make_pkg(tmp_path, {"a.py": ""})
    g = _internal(project)
    assert not g.has_edge("app.a", "app.a")
    result = find_simulate(g, add=[("app.a", "app.a")], remove=[], project_root=project)
    assert [(e.source, e.target) for e in result.applied.added_edges] == [("app.a", "app.a")]
    assert result.applied.rejected == ()


def test_self_import_lowers_overall_without_rewarding_modularity(tmp_path: Path):
    imports = "import app.a\nimport app.b\n"
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": "", "c.py": imports, "d.py": imports})
    g = _internal(project)

    result = find_simulate(g, add=[("app.a", "app.a")], remove=[], project_root=project)

    [cycle] = result.cycles.added
    assert tuple(cycle.modules) == ("app.a",)
    assert result.score_delta.modularity == 0.0
    assert result.score_delta.acyclicity == pytest.approx(-1 / 5)
    assert result.score_delta.overall < 0


def test_duplicate_remove_does_not_crash(tmp_path: Path):
    # Regression: a repeated remove used to call remove_edge twice and raise.
    project = _make_pkg(tmp_path, {"a.py": "from app.b import x\n", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[], remove=[("app.a", "app.b"), ("app.a", "app.b")], project_root=project
    )
    assert [(e.source, e.target) for e in result.applied.removed_edges] == [("app.a", "app.b")]


def test_duplicate_add_is_deduped_in_echo(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.b"), ("app.a", "app.b")], remove=[], project_root=project
    )
    assert [(e.source, e.target) for e in result.applied.added_edges] == [("app.a", "app.b")]


def test_add_and_remove_same_edge_cancels(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "from app.b import x\n", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.b")], remove=[("app.a", "app.b")], project_root=project
    )
    assert result.applied.added_edges == ()
    assert result.applied.removed_edges == ()
    assert any("both add and remove" in r for r in result.applied.rejected)
    # A cancel must be a true no-op: the hypothetical graph equals the baseline,
    # so no cycle signal may fire either way.
    assert result.cycles.added == () and result.cycles.resolved == ()


def test_no_op_add_and_remove_classified(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "from app.b import x\n", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g,
        add=[("app.a", "app.b")],  # already exists
        remove=[("app.b", "app.a")],  # does not exist
        project_root=project,
    )
    assert [(e.source, e.target) for e in result.applied.no_op_adds] == [("app.a", "app.b")]
    assert [(e.source, e.target) for e in result.applied.no_op_removes] == [("app.b", "app.a")]
    assert result.applied.added_edges == ()
    assert result.applied.removed_edges == ()


def test_added_layer_violation_is_surfaced(tmp_path: Path):
    pkg = tmp_path / "myapp"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for sub in ("core", "cli"):
        (pkg / sub).mkdir()
        (pkg / sub / "__init__.py").write_text("")
    (pkg / "core" / "api.py").write_text("")
    (pkg / "cli" / "runner.py").write_text("")
    (tmp_path / "archy.yaml").write_text(
        "layers:\n"
        "  core: {modules: [myapp.core.**]}\n"
        "  cli: {modules: [myapp.cli.**]}\n"
        "forbid:\n"
        "  - {from: core, to: cli}\n"
    )
    g = _internal(tmp_path)
    result = find_simulate(
        g,
        add=[("myapp.core.api", "myapp.cli.runner")],
        remove=[],
        config_path=tmp_path / "archy.yaml",
        project_root=tmp_path,
    )
    [v] = result.violations.added
    assert (v.rule.from_layer, v.rule.to_layer) == ("core", "cli")


def test_prompts_are_conditional_mood(tmp_path: Path):
    project = _make_pkg(
        tmp_path,
        {"a.py": "from app.b import x\n", "b.py": "", "c.py": "from app.a import y\n"},
    )
    g = _internal(project)
    result = find_simulate(g, add=[("app.b", "app.c")], remove=[], project_root=project)
    cycle_item = next(i for i in result.summary.top_regressions if i.kind == "cycle_added")
    assert "would" in cycle_item.prompt.lower()
    assert "Proceed" in cycle_item.prompt


# --- the validation oracle: simulate(delta) == diff(after writing delta) ------


def test_oracle_add_matches_real_edit(tmp_path: Path):
    # Three sinks so an added edge is a clean, re-export-free import.
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": "", "c.py": ""})
    g0 = _internal(project)
    sim = find_simulate(g0, add=[("app.a", "app.b")], remove=[], project_root=project)

    # Materialize the simulated edit so the oracle compares against a real re-parse.
    (project / "app" / "a.py").write_text("import app.b\n")
    g1 = _internal(project)
    real = compute_diff(take_snapshot(g0), take_snapshot(g1))

    assert sim.cycles == real.cycles
    assert sim.violations == real.violations
    assert sim.sdp_violations == real.sdp_violations
    assert sim.score_delta == real.score_delta


def test_oracle_remove_matches_real_edit(tmp_path: Path):
    project = _make_pkg(
        tmp_path,
        {"a.py": "from app.b import x\n", "b.py": "from app.a import y\n"},
    )
    g0 = _internal(project)
    sim = find_simulate(g0, add=[], remove=[("app.a", "app.b")], project_root=project)

    # Materialize the simulated removal so the oracle compares against a real re-parse.
    (project / "app" / "a.py").write_text("")
    g1 = _internal(project)
    real = compute_diff(take_snapshot(g0), take_snapshot(g1))

    assert sim.cycles == real.cycles
    assert sim.violations == real.violations
    assert sim.score_delta == real.score_delta


def test_oracle_complexity_axis_is_always_zero_for_edge_delta(tmp_path: Path):
    # The equivalence boundary: an import-only delta cannot move the
    # content-derived complexity axis, on either the simulated or the real side.
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g0 = _internal(project)
    sim = find_simulate(g0, add=[("app.a", "app.b")], remove=[], project_root=project)
    assert sim.score_delta.complexity == 0.0


# --- coverage: was any requested edge actually simulated? ---------------------


def test_unresolved_endpoint_gets_a_hint_and_nothing_is_simulated(tmp_path: Path):
    """`app.bb` vs `app.b`: 5 matched characters of 6 + 5, ratio 10/11 = 0.91. `app.a`
    matches only `app.` (4 of 6 + 5, ratio 8/11 = 0.73), under the 0.8 floor, so only
    `app.b` is offered."""
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(g, add=[("app.a", "app.bb")], remove=[], project_root=project)
    applied = result.applied
    assert applied.skipped == ("add app.a -> app.bb",)
    assert applied.unresolved_hints == (UnresolvedHint(ref="app.bb", did_you_mean=("app.b",)),)
    assert applied.coverage == "none"
    assert applied.added_edges == ()


def test_a_run_that_simulates_some_edges_and_skips_others_is_partial(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.b"), ("app.a", "app.bb")], remove=[], project_root=project
    )
    assert [(e.source, e.target) for e in result.applied.added_edges] == [("app.a", "app.b")]
    assert result.applied.skipped == ("add app.a -> app.bb",)
    assert result.applied.coverage == "partial"


def test_a_no_op_edge_counts_as_simulated_when_judging_coverage(tmp_path: Path):
    """`app.a` already imports `app.b`, so adding it is a real answer ("already
    there"), and the typo'd sibling spec leaves the run partial, not none."""
    project = _make_pkg(tmp_path, {"a.py": "from app.b import x\n", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.b"), ("app.a", "app.bb")], remove=[], project_root=project
    )
    assert result.applied.added_edges == ()
    assert [(e.source, e.target) for e in result.applied.no_op_adds] == [("app.a", "app.b")]
    assert result.applied.coverage == "partial"


def test_an_answered_remove_beside_an_unresolved_add_is_partial(tmp_path: Path):
    """The remove is a real answer (the edge existed and was removed), so the typo'd
    add leaves the run partial, not none."""
    project = _make_pkg(tmp_path, {"a.py": "from app.b import x\n", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.bb")], remove=[("app.a", "app.b")], project_root=project
    )
    assert [(e.source, e.target) for e in result.applied.removed_edges] == [("app.a", "app.b")]
    assert result.applied.added_edges == ()
    assert result.applied.no_op_adds == ()
    assert result.applied.no_op_removes == ()
    assert result.applied.coverage == "partial"


def test_a_no_op_remove_beside_an_unresolved_add_is_partial(tmp_path: Path):
    """Removing an edge that is absent is an answer ("not there"), listed under
    no_op_removes, so it keeps the run partial."""
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.bb")], remove=[("app.b", "app.a")], project_root=project
    )
    assert [(e.source, e.target) for e in result.applied.no_op_removes] == [("app.b", "app.a")]
    assert result.applied.removed_edges == ()
    assert result.applied.added_edges == ()
    assert result.applied.no_op_adds == ()
    assert result.applied.coverage == "partial"


def test_the_same_unresolved_spec_given_twice_is_reported_once(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.bb"), ("app.a", "app.bb")], remove=[], project_root=project
    )
    assert result.applied.skipped == ("add app.a -> app.bb",)


def test_a_fully_resolved_delta_is_complete(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    resolved = find_simulate(g, add=[("app.a", "app.b")], remove=[], project_root=project)
    assert resolved.applied.skipped == ()
    assert resolved.applied.coverage == "complete"


def test_an_empty_delta_is_refused(tmp_path: Path):
    """Empty add/remove must not report coverage complete / +0.000 (#661)."""
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    with pytest.raises(ValueError, match="pass at least one add or remove edge"):
        find_simulate(g, add=[], remove=[], project_root=project)


def test_an_unresolved_remove_is_skipped_too(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "from app.b import x\n", "b.py": ""})
    g = _internal(project)
    result = find_simulate(g, add=[], remove=[("app.a", "app.bb")], project_root=project)
    assert result.applied.skipped == ("remove app.a -> app.bb",)
    assert result.applied.coverage == "none"
    # Named even when no add spec failed beside it.
    assert result.applied.unresolved == ("app.bb",)


def test_a_file_path_endpoint_is_answered_with_a_file_path_in_the_form_typed(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(g, add=[("app/a.py", "app/bb.py")], remove=[], project_root=project)
    assert result.applied.unresolved_hints == (
        UnresolvedHint(ref="app/bb.py", did_you_mean=("app/b.py",)),
    )


def test_coverage_survives_model_dump(tmp_path: Path):
    """FastMCP sends `model_dump()`; a plain property would drop the verdict."""
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(g, add=[("app.a", "app.bb")], remove=[], project_root=project)
    applied = result.model_dump()["applied"]
    assert applied["coverage"] == "none"
    assert applied["skipped"] == ("add app.a -> app.bb",)


def test_an_all_rejected_delta_reports_none_coverage(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": ""})
    g = _internal(project)
    result = find_simulate(
        g, add=[("app.a", "app.b")], remove=[("app.a", "app.b")], project_root=project
    )
    assert result.applied.rejected == ("app.a -> app.b (both add and remove)",)
    assert result.applied.coverage == "none"
    assert result.model_dump()["applied"]["coverage"] == "none"


def test_a_partially_rejected_delta_reports_partial_coverage(tmp_path: Path):
    project = _make_pkg(tmp_path, {"a.py": "", "b.py": "", "c.py": ""})
    g = _internal(project)
    result = find_simulate(
        g,
        add=[("app.a", "app.b"), ("app.b", "app.c")],
        remove=[("app.a", "app.b")],
        project_root=project,
    )
    assert result.applied.rejected == ("app.a -> app.b (both add and remove)",)
    assert result.applied.coverage == "partial"

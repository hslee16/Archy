from __future__ import annotations

from pathlib import Path

import networkx as nx

from archy.diff import (
    CycleSetDiff,
    DiffReport,
    ScoreDelta,
    SdpViolationSetDiff,
    ViolationSetDiff,
    compute_diff,
    take_snapshot,
)
from archy.diff_models import DiffSummaryItem
from archy.diff_summary import _format_modules, _rank, summarize_diff
from archy.graph import build_graph
from archy.layers import ReachViolation, RequiredRule, SdpViolation
from archy.simulate import find_simulate


def _make_clean(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("from pkg.b import thing\n")
    (pkg / "b.py").write_text("")
    return tmp_path


def _make_cycle_summary(tmp_path: Path):
    project = _make_clean(tmp_path)
    baseline = take_snapshot(build_graph(project))
    (project / "pkg" / "b.py").write_text("from pkg.a import thing\n")
    current_graph = build_graph(project)
    current = take_snapshot(current_graph)
    diff = compute_diff(baseline, current)
    return summarize_diff(diff, current_graph)


def test_equal_rounded_risks_rank_by_description_before_the_cutoff():
    def item(description: str, risk: float) -> DiffSummaryItem:
        return DiffSummaryItem(
            kind="cycle", risk=risk, modules=(), description=description, prompt=""
        )

    items = [item("zeta", 0.504), item("alpha", 0.501), item("mid", 0.9)]

    assert [i.description for i in _rank(items, 2)] == ["mid", "alpha"]


def test_cycle_description_truncates_only_after_five_members():
    names = ["a", "b", "c", "d", "e"]
    assert _format_modules(names) == "a, b, c, d, e"
    assert _format_modules([*names, "f"]) == "a, b, c, d, e (+1 more)"


def test_summary_on_clean_diff_is_empty_lists(tmp_path: Path):
    project = _make_clean(tmp_path)
    g = build_graph(project)
    snap = take_snapshot(g)
    diff = compute_diff(snap, snap)
    summary = summarize_diff(diff, g)
    assert summary.top_regressions == ()
    assert summary.top_improvements == ()
    assert "overall +0.000" in summary.headline


def test_summary_ranks_new_cycle_as_regression(tmp_path: Path):
    summary = _make_cycle_summary(tmp_path)
    kinds = [item.kind for item in summary.top_regressions]
    assert "cycle_added" in kinds
    assert summary.top_improvements == () or all(
        item.kind != "cycle_added" for item in summary.top_improvements
    )


def test_summary_ranks_resolved_cycle_as_improvement(tmp_path: Path):
    project = _make_clean(tmp_path)
    (project / "pkg" / "b.py").write_text("from pkg.a import thing\n")
    baseline = take_snapshot(build_graph(project))
    (project / "pkg" / "b.py").write_text("")
    current_graph = build_graph(project)
    current = take_snapshot(current_graph)
    diff = compute_diff(baseline, current)
    summary = summarize_diff(diff, current_graph)
    kinds = [item.kind for item in summary.top_improvements]
    assert "cycle_resolved" in kinds


def test_summary_top_n_cutoff(tmp_path: Path):
    # Build a project with many small cycles so the regression list overflows top_n.
    project = tmp_path
    pkg = project / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    pair_count = 8
    for i in range(pair_count):
        (pkg / f"a{i}.py").write_text("")
        (pkg / f"b{i}.py").write_text("")
    baseline = take_snapshot(build_graph(project))
    for i in range(pair_count):
        (pkg / f"a{i}.py").write_text(f"from pkg.b{i} import thing\n")
        (pkg / f"b{i}.py").write_text(f"from pkg.a{i} import thing\n")
    current_graph = build_graph(project)
    current = take_snapshot(current_graph)
    diff = compute_diff(baseline, current)
    summary = summarize_diff(diff, current_graph, top_n=3)
    assert len(summary.top_regressions) <= 3


def test_equal_displayed_risks_break_ties_by_description_before_truncation():
    delta = ScoreDelta(
        overall=-0.1,
        modularity=0.0,
        acyclicity=0.0,
        depth=0.8 - 1.0,
        equality=-0.25,
        complexity=0.0,
    )

    summary = summarize_diff(_report(score_delta=delta), nx.DiGraph(), top_n=1)

    assert summary.top_regressions[0].description == "depth dropped -0.200"


def test_summary_orders_by_risk_descending(tmp_path: Path):
    summary = _make_cycle_summary(tmp_path)
    risks = [item.risk for item in summary.top_regressions]
    assert risks == sorted(risks, reverse=True)


def test_summary_headline_mentions_overall_delta(tmp_path: Path):
    summary = _make_cycle_summary(tmp_path)
    assert "overall" in summary.headline
    assert "cycles +1/-0" in summary.headline


def test_score_component_drop_appears_as_regression(tmp_path: Path):
    summary = _make_cycle_summary(tmp_path)
    kinds = {item.kind for item in summary.top_regressions}
    assert "score_component_drop" in kinds


def test_giant_cycle_description_is_truncated(tmp_path: Path):
    # Builds a 10-module cycle so the description hits the truncation path.
    # `modules` field must still carry the full list.
    project = tmp_path
    pkg = project / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    n = 10
    for i in range(n):
        (pkg / f"m{i}.py").write_text("")
    baseline = take_snapshot(build_graph(project))
    for i in range(n):
        nxt = (i + 1) % n
        (pkg / f"m{i}.py").write_text(f"from pkg.m{nxt} import x\n")
    current_graph = build_graph(project)
    current = take_snapshot(current_graph)
    diff = compute_diff(baseline, current)
    summary = summarize_diff(diff, current_graph)
    [cycle_item] = [it for it in summary.top_regressions if it.kind == "cycle_added"]
    assert "more)" in cycle_item.description
    assert len(cycle_item.modules) == n


def test_every_summary_item_carries_a_judgment_prompt(tmp_path: Path):
    summary = _make_cycle_summary(tmp_path)
    items = summary.top_regressions + summary.top_improvements
    assert items  # the new-cycle diff produces at least one regression
    for item in items:
        assert item.prompt
        assert item.prompt != item.description


def test_new_cycle_prompt_is_a_causal_question(tmp_path: Path):
    summary = _make_cycle_summary(tmp_path)
    [cycle_item] = [it for it in summary.top_regressions if it.kind == "cycle_added"]
    # The prompt states the "because" (the cycle) and asks for a decision,
    # rather than just reporting a number.
    assert "cycle" in cycle_item.prompt.lower()
    assert "?" in cycle_item.prompt


def test_layer_violation_prompt_names_the_forbidden_boundary(tmp_path: Path):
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
    (tmp_path / "archy.yaml").write_text(
        "layers:\n"
        "  core: {modules: [myapp.core.**]}\n"
        "  cli: {modules: [myapp.cli.**]}\n"
        "forbid:\n"
        "  - {from: core, to: cli}\n"
    )
    config_path = tmp_path / "archy.yaml"
    baseline = take_snapshot(build_graph(tmp_path), config_path=config_path)
    (core / "api.py").write_text("from myapp.cli.runner import go\n")
    current_graph = build_graph(tmp_path)
    current = take_snapshot(current_graph, config_path=config_path)
    summary = summarize_diff(compute_diff(baseline, current), current_graph)
    [v_item] = [it for it in summary.top_regressions if it.kind == "violation_added"]
    assert "core -> cli" in v_item.prompt
    assert "?" in v_item.prompt


def test_dead_entrypoints_rule_is_named_with_its_scope_and_cause(tmp_path: Path):
    """A dead rule has no module, so the summary names the rule, `within`
    included (two scoped rules would otherwise read alike), and gives the
    detail as the cause. "No longer reaches" would send the reader looking for
    a removed import when the cause is a config or pyproject problem."""
    project = _make_clean(tmp_path)
    graph = build_graph(project)
    baseline = take_snapshot(graph)
    rule = RequiredRule(source="@entrypoints", must_reach="pkg.b", within="app.**")
    dead = ReachViolation(rule=rule, module=None, detail="pyproject.toml could not be read")
    current = baseline.model_copy(update={"required_violations": (dead,)})

    summary = summarize_diff(compute_diff(baseline, current), graph)

    [item] = [i for i in summary.top_regressions if i.kind == "required_reach_violation_added"]
    assert item.description == (
        "required-reach rule can no longer be checked "
        "(@entrypoints within app.** must reach pkg.b): pyproject.toml could not be read"
    )
    assert "bootstrap import" not in item.prompt


def test_headline_without_a_baseline_score_says_so(tmp_path: Path):
    """A findings-only baseline has no score, so the headline cannot state an
    overall delta and must not invent one."""
    project = _make_clean(tmp_path)
    graph = build_graph(project)
    current = take_snapshot(graph)
    baseline = current.model_copy(update={"score": None})

    summary = summarize_diff(compute_diff(baseline, current), graph)

    assert summary.headline.startswith("score not in baseline")
    assert not any(i.kind.startswith("score_component") for i in summary.top_regressions)


_NOT_A_GAIN = "a new cycle can raise depth by collapsing its modules, so not a real gain"


def _summary_after(tmp_path: Path, before: dict[str, str], after: dict[str, str]):
    """Diff a four-module chain-or-not against the same package after `after` edits."""
    pkg = tmp_path / "app"
    pkg.mkdir()
    for name, body in {"__init__": "", **before}.items():
        (pkg / f"{name}.py").write_text(body)
    baseline = take_snapshot(build_graph(tmp_path))
    for name, body in after.items():
        (pkg / f"{name}.py").write_text(body)
    graph = build_graph(tmp_path)
    report = compute_diff(baseline, take_snapshot(graph))
    return report, summarize_diff(report, graph, top_n=20)


_CHAIN = {"a": "from app import b\n", "b": "from app import c\n", "c": "from app import d\n"}
_WITH_SHORTCUT = {**_CHAIN, "a": "from app import b, c\n", "d": ""}


def test_adding_only_the_cycle_edge_keeps_the_warning_outside_the_gain_list(tmp_path: Path):
    report, summary = _summary_after(tmp_path, {**_CHAIN, "d": ""}, {"d": "from app import a\n"})
    assert report.cycles.added and report.score_delta.depth > 0
    assert f"depth: {_NOT_A_GAIN}" in summary.headline
    assert "Even unused imports" in summary.headline
    assert not any(i.kind == "score_component_gain" for i in summary.top_improvements)


def test_a_depth_rise_beside_a_new_cycle_is_not_presented_as_a_gain(tmp_path: Path):
    """`d -> a` closes the chain into one cycle, so the longest path vanishes (#1057)."""
    # Also remove a shortcut so the score items are ranked as usual.
    report, summary = _summary_after(
        tmp_path, _WITH_SHORTCUT, {"a": _CHAIN["a"], "d": "from app import a\n"}
    )
    assert report.cycles.added and report.score_delta.depth > 0  # the fixture reaches the case

    assert f"depth: {_NOT_A_GAIN}" in summary.headline
    [item] = [i for i in summary.top_improvements if i.description.startswith("depth")]
    assert item.description.endswith(_NOT_A_GAIN)
    assert item.prompt.startswith("depth rose +") and item.prompt.endswith("Look at the new cycle.")


def test_a_depth_rise_without_a_new_cycle_is_reported_as_before(tmp_path: Path):
    report, summary = _summary_after(tmp_path, {**_CHAIN, "d": ""}, {"c": ""})
    assert not report.cycles.added and report.score_delta.depth > 0

    assert _NOT_A_GAIN not in summary.headline
    [item] = [i for i in summary.top_improvements if i.description.startswith("depth")]
    assert item.description == f"depth improved {report.score_delta.depth:+.3f}"


def test_a_new_cycle_that_does_not_raise_depth_adds_no_note(tmp_path: Path):
    """`x <-> y` sits beside the chain, which stays the longest path."""
    report, summary = _summary_after(
        tmp_path,
        {**_CHAIN, "d": "", "x": "from app import y\n", "y": ""},
        {"y": "from app import x\n"},
    )
    assert report.cycles.added and report.score_delta.depth <= 0

    assert _NOT_A_GAIN not in summary.headline


def test_simulating_such_an_edge_says_would(tmp_path: Path):
    report, _ = _summary_after(tmp_path, _WITH_SHORTCUT, {})
    assert not report.cycles.added
    graph = build_graph(tmp_path)

    simulated = find_simulate(graph, add=[("app.d", "app.a")], remove=[("app.a", "app.c")])

    assert _NOT_A_GAIN in simulated.summary.headline
    [item] = [i for i in simulated.summary.top_improvements if i.description.startswith("depth")]
    assert item.prompt.startswith("depth would rise +")


def test_diff_text_lists_sdp_section_and_headline_matches_sections(tmp_path: Path):
    from archy.cli_render_history import _diff_to_text

    pkg = tmp_path / "app"
    pkg.mkdir()
    for name, body in {
        "__init__": "",
        "c1": "from app import stable\n",
        "c2": "from app import stable\n",
        "c3": "from app import stable\n",
        "stable": "",
        "u1": "",
        "u2": "",
        "unstable": "from app import u1, u2\n",
    }.items():
        (pkg / f"{name}.py").write_text(body)
    cfg_path = tmp_path / "archy.yaml"
    cfg_path.write_text("layers: {}\nforbid: []\nsdp:\n  enabled: true\n  tolerance: 0.0\n")
    baseline = take_snapshot(build_graph(tmp_path), config_path=cfg_path)

    (pkg / "stable.py").write_text("from app import unstable\n")
    graph = build_graph(tmp_path)
    report = compute_diff(baseline, take_snapshot(graph, config_path=cfg_path))
    summary = summarize_diff(report, graph, top_n=2)
    report = report.model_copy(update={"summary": summary})
    assert report.sdp_violations.added
    assert not report.violations.added

    text = _diff_to_text(report)
    assert "sdp +1/-0" in summary.headline
    assert "violations +" not in summary.headline
    assert "# summary: " in text and "sdp +1/-0" in text
    assert "# violations: +0 added, -0 resolved" in text
    assert "# sdp: +1 added, -0 resolved" in text
    assert "  + app/stable.py:1: app.stable (I=" in text
    assert "-> app.unstable (I=" in text and "gap=+" in text


def test_resolved_sdp_violation_and_required_reach_headline(tmp_path: Path):
    from archy.cli_render_history import _diff_to_text

    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for name, body in {
        "c1": "from app import stable\n",
        "c2": "from app import stable\n",
        "c3": "from app import stable\n",
        "u1": "",
        "u2": "",
        "unstable": "from app import u1, u2\n",
        "stable": "from app import unstable\n",
    }.items():
        (pkg / f"{name}.py").write_text(body)
    cfg_path = tmp_path / "archy.yaml"
    cfg_path.write_text("layers: {}\nforbid: []\nsdp:\n  enabled: true\n  tolerance: 0.0\n")
    baseline = take_snapshot(build_graph(tmp_path), config_path=cfg_path)

    (pkg / "stable.py").write_text("")
    graph = build_graph(tmp_path)
    report = compute_diff(baseline, take_snapshot(graph, config_path=cfg_path))
    summary = summarize_diff(report, graph, top_n=2)
    text = _diff_to_text(report.model_copy(update={"summary": summary}))
    assert "sdp +0/-1" in summary.headline
    assert "# sdp: +0 added, -1 resolved" in text
    assert "  - app.stable -> app.unstable  resolved" in text


def test_required_reach_headline_counts_added_violations():
    from archy.diff import ReachViolationSetDiff
    from archy.layers_models import ReachViolation, RequiredRule

    rv = ReachViolation(
        rule=RequiredRule(source="app.**", must_reach="app.reg"),
        module="app.a",
        detail="app.a does not reach app.reg",
    )
    report = _report(required_violations=ReachViolationSetDiff(added=(rv,), resolved=()))
    summary = summarize_diff(report, nx.DiGraph())
    assert "required-reach +1/-0" in summary.headline


def _report(**fields: object) -> DiffReport:
    """A hand-built delta: empty but for the given fields."""
    empty = {"score_delta": None, "cycles": CycleSetDiff(), "violations": ViolationSetDiff()}
    return DiffReport.model_validate({**empty, **fields})


def test_headline_names_the_three_largest_absolute_changes():
    delta = ScoreDelta(
        overall=0.1,
        modularity=0.01,
        acyclicity=-0.009,
        depth=0.5,
        equality=-0.2,
        complexity=0.3,
    )

    summary = summarize_diff(_report(score_delta=delta), nx.DiGraph())

    assert summary.headline == (
        "overall +0.100; driven by depth +0.50, complexity +0.30, equality -0.20"
    )


def test_headline_keeps_component_order_for_ties_and_includes_the_threshold():
    delta = ScoreDelta(
        overall=0.0,
        modularity=0.01,
        acyclicity=-0.009,
        depth=-0.01,
        equality=0.0,
        complexity=0.0,
    )

    summary = summarize_diff(_report(score_delta=delta), nx.DiGraph())

    assert summary.headline == "overall +0.000; driven by modularity +0.01, depth -0.01"


def test_simulating_a_stability_violation_asks_in_conditional_mood():
    violation = SdpViolation(
        source="app.a",
        target="app.b",
        source_instability=0.25,
        target_instability=0.75,
        lines=(1,),
    )
    report = _report(sdp_violations=SdpViolationSetDiff(added=(violation,)))

    [item] = summarize_diff(report, nx.DiGraph(), hypothetical=True).top_regressions

    assert item.prompt == (
        "app.a would depend on the less-stable app.b (I=0.25 -> 0.75). "
        "Proceed, or keep the dependency in the stable direction?"
    )

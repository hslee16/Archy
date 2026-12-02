"""`bench/orphan_modules_precision.py` (#599): the rule, the sample and the verdict.

The numbers are worked by hand in each docstring, because an expected value the code
produced would pass whatever the code did.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import networkx as nx
import pytest

sys.path.append(str(Path(__file__).resolve().parent.parent / "bench"))

import orphan_modules_precision as om  # ty: ignore[unresolved-import]  (added to sys.path above)


def _graph() -> nx.DiGraph:
    """`a` imports `b`; `pkg` is a package; `main` is an entry point; the rest are traps."""
    g = nx.DiGraph()
    names = ("a", "b", "main", "tests.helpers", "x.test_y", "x.leaf", "x.__main__")
    for name in (*names, "mypy.typeshed.stdlib._ast"):
        g.add_node(name, external=False, is_package=False)
    g.add_node("pkg", external=False, is_package=True)
    g.add_node("requests", external=True)
    g.add_edge("a", "b")
    g.graph["entrypoints"] = {"main": "console script"}
    return g


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        ("a", True),  # nothing imports it
        ("x.leaf", True),
        ("b", False),  # `a` imports it
        ("pkg", False),  # a package init
        ("main", False),  # an entry point
        ("tests.helpers", False),  # a `tests` segment
        ("x.test_y", False),  # a `test_` prefix
        ("x.__main__", False),
        ("mypy.typeshed.stdlib._ast", False),  # amendment 2: a vendored stub tree
        ("requests", False),  # external
    ],
)
def test_is_finding_applies_each_condition(module: str, expected: bool) -> None:
    graph = _graph()
    assert graph.in_degree("a") == 0  # the fixture reaches the fan-in-0 branch
    assert om.is_finding(graph, module) is expected


def test_wilson_lower_matches_the_hand_worked_interval() -> None:
    """85 of 100: p = 0.85, z^2 = 3.8416.

    centre = 0.85 + 3.8416 / 200 = 0.869208
    spread = 1.96 * sqrt(0.85 * 0.15 / 100 + 3.8416 / 40000) = 1.96 * 0.037027 = 0.072573
    lower  = (0.869208 - 0.072573) / (1 + 0.038416) = 0.76716
    """
    assert om.wilson_lower(85, 100) == pytest.approx(0.76716, abs=1e-4)
    assert om.wilson_lower(0, 0) == 0.0
    assert om.wilson_lower(0, 10) == pytest.approx(0.0, abs=1e-9)


def test_sample_keeps_every_module_up_to_the_cap_and_is_seeded() -> None:
    few = [f"m{i}" for i in range(10)]
    assert om.sample_findings(few[::-1]) == sorted(few)

    many = [f"m{i:02d}" for i in range(40)]
    first = om.sample_findings(many)
    assert len(first) == om.SAMPLE_PER_PROJECT == 15
    assert first == sorted(first)
    assert set(first) <= set(many)
    assert om.sample_findings(list(reversed(many))) == first  # order of input is irrelevant
    assert om.sample_findings(many, seed=1) != first  # the seed is what fixes it


def test_text_references_excludes_the_module_itself() -> None:
    files = {
        "pkg/mod.py": "# pkg.mod documents itself",
        "setup.cfg": "plugins = pkg.mod",
        "docs/a.md": "nothing here",
    }
    assert om.text_references(files, ("pkg.mod", "pkg/mod.py"), "pkg/mod.py") == ("setup.cfg",)


def _per_project(dead_each: int, projects: int = 10, findings: int = 6, labelled: int = 10):
    per = {f"p{i}": (findings, labelled, dead_each) for i in range(projects)}
    return per, {name: 100 for name in per}


@pytest.mark.parametrize(
    ("dead_each", "outcome"),
    [
        (8, "ships"),  # 80 of 100 is exactly the bar (0.80 is not below it); Wilson lower 0.711
        (9, "ships"),  # 90 of 100
        (7, "closes"),  # 70 of 100 < 0.80
    ],
)
def test_verdict_applies_the_precision_bar(dead_each: int, outcome: str) -> None:
    per, modules = _per_project(dead_each)
    v = om.verdict(per, modules)
    assert v.labelled == 100
    assert v.projects_powered == 10
    assert v.outcome == outcome


def test_verdict_is_underpowered_without_enough_projects_or_labels() -> None:
    per, modules = _per_project(12, projects=9, labelled=12)  # 108 labelled, only 9 projects
    v = om.verdict(per, modules)
    assert v.labelled >= om.MIN_LABELLED  # so the project count is what makes it underpowered
    assert v.outcome == "underpowered"
    per, modules = _per_project(10, labelled=9)  # 10 projects but 90 labelled: below 100
    v = om.verdict(per, modules)
    assert v.labelled == 90
    assert v.outcome == "underpowered"
    per, modules = _per_project(5, findings=4)  # no project has the 5 findings needed
    v = om.verdict(per, modules)
    assert v.projects_powered == 0
    assert v.outcome == "underpowered"


def test_verdict_treats_an_always_zero_or_huge_firing_rate_as_an_artifact() -> None:
    per, modules = _per_project(10, findings=0, labelled=0)
    assert om.verdict(per, modules).outcome == "artifact"

    per, modules = _per_project(10)
    per["p0"] = (30, 10, 10)  # 30 of its 100 modules fire: above the 25% ceiling
    v = om.verdict(per, modules)
    assert v.outcome == "artifact"
    assert v.precision is None


def test_report_counts_false_positives_by_oracle_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Six findings: five pass rule R (m5 is baseline R0 only), four of those are labelled.

    The labelled four are one dead, two live by rule 1 and one live by rule 3, so the row
    reads 10 modules, R0 = 6, R = 5, labelled = 4, dead = 1. The project fires on 5 of its
    10 modules, which is above the 25% ceiling, so the verdict is an artifact.
    """
    rows = [
        om.OrphanFinding(
            project="p",
            module=f"p.m{i}",
            path=f"p/m{i}.py",
            rule_r=i != 5,
            named_in=(),
            last_segment_strings=(),
            parent_dynamic=(),
            conventional=False,
        )
        for i in range(6)
    ]
    project = om.ProjectRow(project="p", status="ok", modules=10, findings=tuple(rows))
    (tmp_path / "projects.jsonl").write_text(project.model_dump_json() + "\n")
    labels = [
        {"project": "p", "module": "p.m0", "label": "dead"},
        {"project": "p", "module": "p.m1", "label": "live", "oracle_rule": 1},
        {"project": "p", "module": "p.m2", "label": "live", "oracle_rule": 1},
        {"project": "p", "module": "p.m3", "label": "live", "oracle_rule": 3},
    ]
    (tmp_path / "labels.jsonl").write_text("\n".join(json.dumps(r) for r in labels) + "\n")
    monkeypatch.setattr(om, "DATA", tmp_path)

    assert om.cmd_report() == 0
    out = capsys.readouterr().out
    assert "p                   10     6    5      4     1" in out
    assert "false positives by oracle rule: rule 1: 2, rule 3: 1" in out
    assert "VERDICT: artifact" in out


def test_decide_closes_when_the_wilson_bound_is_below_its_bar() -> None:
    """A point estimate over 0.80 with a lower bound under 0.70 closes (not reachable at
    the 100 labelled the run requires, so it is exercised directly)."""
    assert om._decide(0.81, 0.65)[0] == "closes"
    assert om._decide(0.81, 0.72)[0] == "ships"
    assert om._decide(0.79, 0.75)[0] == "closes"


def test_scan_records_a_skipped_project_without_scanning_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skipped project is written as `skipped` with its reason, never scanned, never
    counted as findings, and is not scanned again on the next run."""
    scanned: list[str] = []

    def fake_scan(proj: dict) -> om.ProjectRow:
        scanned.append(proj["name"])
        return om.ProjectRow(project=proj["name"], status="ok", modules=1)

    monkeypatch.setattr(om, "DATA", tmp_path)
    monkeypatch.setattr(om, "load_manifest", lambda: [{"name": "big"}, {"name": "small"}])
    monkeypatch.setattr(om, "scan_project", fake_scan)

    assert om.cmd_scan(skip=("big",)) == 0
    assert scanned == ["small"]
    rows = {r.project: r for r in om._projects()}
    assert rows["big"].status == "skipped"
    assert rows["big"].detail == om.SKIP_REASON
    assert rows["big"].findings == ()

    assert om.cmd_scan() == 0  # both are recorded, so neither is scanned again
    assert scanned == ["small"]


def test_projects_keeps_the_latest_row_per_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rescan appends a second row; the report must read the second, once."""
    monkeypatch.setattr(om, "DATA", tmp_path)
    first = om.ProjectRow(project="p", status="error", detail="first")
    second = om.ProjectRow(project="p", status="ok", modules=7)
    other = om.ProjectRow(project="q", status="ok", modules=1)
    lines = [r.model_dump_json() for r in (first, other, second)]
    (tmp_path / "projects.jsonl").write_text("\n".join(lines) + "\n")

    rows = {r.project: r for r in om._projects()}
    assert len(om._projects()) == 2
    assert rows["p"].status == "ok"
    assert rows["p"].modules == 7


def test_parent_dynamic_finds_siblings_that_import_by_computed_name() -> None:
    """`pkg/data/__init__.py` calls `import_module(...)`, so a module beside it is loaded
    by name. A file in another directory with the same call does not count, and neither
    does a sibling that never imports dynamically."""
    files = {
        "pkg/data/__init__.py": "from importlib import import_module\nimport_module(name)",
        "pkg/data/u10.py": "VALUE = 1",
        "pkg/data/plain.py": "x = 1",
        "pkg/data/notes.md": "call import_module(name) to load",
        "pkg/other/__init__.py": "import_module(name)",
    }
    assert om.parent_dynamic(files, "pkg/data/u10.py") == ("pkg/data/__init__.py",)
    assert om.parent_dynamic(files, "pkg/other/leaf.py") == ("pkg/other/__init__.py",)
    assert om.parent_dynamic(files, "pkg/data/sub/leaf.py") == ()

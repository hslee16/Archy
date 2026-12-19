"""A committed baseline that holds fixed findings (#1182): `diff` says so, `--shrink-only` fixes it.

The fixture is the ticket's reproduction: `app.a` imports `app.b` against a
`forbid` rule, so the baseline records one violation.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.diff import Snapshot, compute_diff, read_snapshot
from archy.mcp import create_server
from archy.stale_baseline import stale_findings, with_stale_baseline
from tests.mcp_helpers import call_tool

BAD = "import app.b\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "b.py").write_text("")
    (tmp_path / "app" / "a.py").write_text(BAD)
    (tmp_path / "archy.yaml").write_text(
        'layers:\n  a: {modules: ["app.a"]}\n  b: {modules: ["app.b"]}\n'
        "forbid:\n  - {from: a, to: b}\n"
    )
    return tmp_path


def _read(path: Path) -> Snapshot:
    snap = read_snapshot(path)
    assert snap is not None
    return snap


def _run(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == code, result.output
    return result.output


def _baseline_at(root: Path) -> Path:
    out = root / "base.json"
    _run("snapshot", str(root), "--findings-only", "--out", str(out))
    return out


def _baseline(project: Path) -> Path:
    out = _baseline_at(project)
    assert len(_read(out).violations) == 1, "the fixture must start with one violation"
    return out


def _fix(project: Path) -> None:
    (project / "app" / "a.py").write_text("")


def _diff_json(project: Path, base: Path, *flags: str) -> dict:
    return json.loads(
        _run("diff", str(project), "--baseline", str(base), "--format", "json", *flags)
    )


def test_a_baseline_with_a_fixed_finding_says_so_in_text(project: Path):
    base = _baseline(project)
    _fix(project)

    out = _run("diff", str(project), "--baseline", str(base))

    assert "# stale baseline: 1 finding(s) in the baseline no longer exist" in out
    assert f"--shrink-only --out {base}" in out


def test_the_json_carries_the_count_and_the_command(project: Path):
    base = _baseline(project)
    _fix(project)

    stale = _diff_json(project, base)["stale_baseline"]

    assert stale["findings"] == 1
    assert stale["command"].startswith("archy snapshot ")
    assert "--shrink-only" in stale["command"]
    assert "1 finding(s)" in stale["note"]


def test_the_mcp_payload_carries_it_on_the_wire(project: Path):
    base = _baseline(project)
    _fix(project)

    _, structured = call_tool(
        create_server(), "archy_diff", {"path": str(project), "baseline": base.name}
    )

    assert structured is not None
    stale = structured["result"]["stale_baseline"]
    assert stale["findings"] == 1
    assert "--shrink-only" in stale["command"]


def test_a_baseline_that_is_not_stale_says_nothing(project: Path):
    base = _baseline(project)

    assert "stale baseline" not in _run("diff", str(project), "--baseline", str(base))
    assert _diff_json(project, base)["stale_baseline"] is None


def test_a_baseline_read_from_git_has_no_file_to_name(project: Path):
    base = _read(_baseline(project))
    _fix(project)
    now = project / "now.json"
    _run("snapshot", str(project), "--findings-only", "--out", str(now))
    current = _read(now)
    report = compute_diff(base, current)
    assert stale_findings(report) == 1, "the fixture must have a fixed finding"

    assert with_stale_baseline(report, base, root=project, target=None).stale_baseline is None
    named = with_stale_baseline(report, base, root=project, target=project / "base.json")
    assert named.stale_baseline is not None


def test_a_full_snapshot_is_regenerated_wholesale_so_it_is_not_called_stale(project: Path):
    full = project / "full.json"
    _run("snapshot", str(project), "--out", str(full))
    _fix(project)

    assert _diff_json(project, full)["stale_baseline"] is None


def test_shrink_only_drops_the_fixed_finding_and_matches_a_fresh_baseline(project: Path):
    base = _baseline(project)
    _fix(project)
    fresh = project / "fresh.json"
    _run("snapshot", str(project), "--findings-only", "--out", str(fresh))

    out = _run("snapshot", str(project), "--shrink-only", "--out", str(base))

    assert "1 fixed finding(s) removed" in out
    assert base.read_text() == fresh.read_text()
    assert "stale baseline" not in _run("diff", str(project), "--baseline", str(base))


def test_shrink_only_locks_the_fix_in(project: Path):
    base = _baseline(project)
    _fix(project)
    _run("snapshot", str(project), "--shrink-only", "--out", str(base))

    (project / "app" / "a.py").write_text(BAD)  # the finding comes back

    _run("diff", str(project), "--baseline", str(base), "--strict", code=1)


def test_shrink_only_never_adds_a_finding(project: Path):
    base = _baseline(project)
    (project / "app" / "c.py").write_text("import app.b\n")
    (project / "archy.yaml").write_text(
        'layers:\n  a: {modules: ["app.a", "app.c"]}\n  b: {modules: ["app.b"]}\n'
        "forbid:\n  - {from: a, to: b}\n"
    )
    before = base.read_text()

    out = _run("snapshot", str(project), "--shrink-only", "--out", str(base))

    assert "no fixed findings" in out
    assert base.read_text() == before
    assert len(_read(base).violations) == 1


def test_shrink_only_keeps_what_is_still_present(project: Path):
    (project / "app" / "c.py").write_text(BAD)
    (project / "archy.yaml").write_text(
        'layers:\n  a: {modules: ["app.a", "app.c"]}\n  b: {modules: ["app.b"]}\n'
        "forbid:\n  - {from: a, to: b}\n"
    )
    base = project / "base.json"
    _run("snapshot", str(project), "--findings-only", "--out", str(base))
    assert len(_read(base).violations) == 2, "the fixture needs two findings"
    _fix(project)

    _run("snapshot", str(project), "--shrink-only", "--out", str(base))

    kept = _read(base).violations
    assert [v.source for v in kept] == ["app.c"]


def test_shrink_only_needs_a_findings_only_baseline(project: Path):
    missing = project / "nope.json"
    assert "is not there" in _run(
        "snapshot", str(project), "--shrink-only", "--out", str(missing), code=1
    )

    full = project / "full.json"
    _run("snapshot", str(project), "--out", str(full))
    assert "a full snapshot" in _run(
        "snapshot", str(project), "--shrink-only", "--out", str(full), code=1
    )


def test_shrink_only_refuses_with_smells(project: Path):
    base = _baseline(project)

    out = _run(
        "snapshot",
        str(project),
        "--shrink-only",
        "--findings-only",
        "--with-smells",
        "--out",
        str(base),
        code=2,
    )

    assert "would record new ones" in out


def _other_findings(tmp_path: Path) -> Path:
    """A cycle (`p.x` and `p.y`) and a failed required-reach rule (`p.m` never reaches `p.must`)."""
    (tmp_path / "p").mkdir()
    for name, body in (("__init__", ""), ("m", ""), ("must", ""), ("x", "import p.y\n")):
        (tmp_path / "p" / f"{name}.py").write_text(body)
    (tmp_path / "p" / "y.py").write_text("import p.x\n")
    (tmp_path / "archy.yaml").write_text(
        "layers: {}\nforbid: []\nrequired:\n  - source: p.m\n    must_reach: p.must\n"
    )
    return tmp_path


def _fix_other_findings(root: Path) -> None:
    (root / "p" / "y.py").write_text("")
    (root / "p" / "m.py").write_text("import p.must\n")


def test_a_fixed_cycle_and_a_fixed_reach_rule_are_stale_too(tmp_path: Path):
    root = _other_findings(tmp_path)
    base = _baseline_at(root)
    held = _read(base)
    assert (len(held.cycles), len(held.required_violations)) == (1, 1), "the fixture needs both"
    _fix_other_findings(root)

    assert _diff_json(root, base)["stale_baseline"]["findings"] == 2


def test_shrink_only_drops_a_fixed_cycle_and_a_fixed_reach_rule(tmp_path: Path):
    root = _other_findings(tmp_path)
    base = _baseline_at(root)
    _fix_other_findings(root)

    _run("snapshot", str(root), "--shrink-only", "--out", str(base))

    left = _read(base)
    assert (left.cycles, left.required_violations) == ((), ())


def test_shrink_only_keeps_the_smells_a_baseline_recorded(project: Path):
    (project / "app" / "w.py").write_text("def f(a, b, c, d, e):\n    return a\n")
    base = project / "base.json"
    _run("snapshot", str(project), "--findings-only", "--with-smells", "--out", str(base))
    before = _read(base).smells
    assert before is not None and before.records, "the baseline needs a recorded smell"
    _fix(project)

    _run("snapshot", str(project), "--shrink-only", "--out", str(base))

    assert _read(base).smells == before
    assert _read(base).violations == ()

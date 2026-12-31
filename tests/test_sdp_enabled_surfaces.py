"""`snapshot`, `diff` and `simulate` say whether the SDP check ran (#1836).

With `sdp.enabled` off an empty `sdp_violations` used to read as clean, and a diff
against a baseline that had checked it called every baseline violation resolved.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp_runs import run_diff, run_simulate, run_snapshot
from archy.simulate import EdgeSpec
from tests.git_helpers import git, init_git_repo

LAYERS = "layers:\n  p: {modules: [p.**]}\n"
ON = LAYERS + "sdp: {enabled: true}\n"
OFF = LAYERS
CONFIGS = {"on": ON, "off": OFF, "no config": None}
RAN = {"on": True, "off": False, "no config": False}


def _project(root: Path, config: str | None) -> Path:
    """`a` has two dependents and one import (I = 1/3) and imports `b`, which has one
    dependent and three imports (I = 3/4): one SDP violation whenever SDP is checked."""
    (root / "p").mkdir(parents=True)
    imports = {"u": "p.a", "v": "p.a", "a": "p.b", "c": "", "d": "", "e": "", "__init__": ""}
    for name, target in imports.items():
        (root / "p" / f"{name}.py").write_text(f"import {target}\n" if target else "")
    (root / "p" / "b.py").write_text("import p.c\nimport p.d\nimport p.e\n")
    if config is not None:
        (root / "archy.yaml").write_text(config)
    return root


def _cli_json(*args: str) -> dict:
    result = CliRunner().invoke(main, [*args, "--format", "json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def _stored(root: Path, *flags: str) -> dict:
    out = root / "base.json"
    result = CliRunner().invoke(main, ["snapshot", str(root), "--out", str(out), *flags])
    assert result.exit_code == 0, result.output
    return json.loads(out.read_text())


@pytest.fixture(params=CONFIGS)
def case(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Path, bool]:
    return _project(tmp_path / "repo", CONFIGS[request.param]), RAN[request.param]


def test_a_snapshot_file_says_whether_sdp_ran(case: tuple[Path, bool]):
    root, ran = case

    stored = _stored(root)

    assert stored["sdp_enabled"] is ran
    assert len(stored["sdp_violations"]) == (1 if ran else 0)  # the fixture has one to find


def test_a_findings_only_file_records_no_sdp_at_all(tmp_path: Path):
    stored = _stored(_project(tmp_path / "repo", ON), "--findings-only")

    assert "sdp_enabled" not in stored
    assert "sdp_violations" not in stored


def test_mcp_snapshot_says_whether_sdp_ran(case: tuple[Path, bool]):
    root, ran = case

    assert run_snapshot(root).model_dump()["sdp_enabled"] is ran


def test_simulate_says_whether_sdp_ran(case: tuple[Path, bool]):
    root, ran = case

    assert _cli_json("simulate", str(root), "--remove", "p.u:p.a")["sdp_enabled"] is ran
    assert (
        run_simulate(
            root, add=[], remove=[EdgeSpec.model_validate({"from": "p.u", "to": "p.a"})]
        ).model_dump()["sdp_enabled"]
        is ran
    )


def test_diff_says_whether_sdp_ran_on_each_side(case: tuple[Path, bool]):
    root, ran = case
    _stored(root)
    baseline = str(root / "base.json")

    reports = [
        _cli_json("diff", str(root), "--baseline", baseline),
        run_diff(root, baseline=baseline).model_dump(),
    ]

    assert [(r["sdp_enabled"], r["baseline_sdp_enabled"]) for r in reports] == [(ran, ran)] * 2


@pytest.fixture
def switched_off(tmp_path: Path) -> Path:
    """A baseline that checked SDP and found the violation, and a config that no longer does."""
    root = _project(tmp_path / "repo", ON)
    assert len(_stored(root)["sdp_violations"]) == 1
    (root / "archy.yaml").write_text(OFF)
    return root


def test_a_violation_is_not_called_resolved_when_sdp_was_switched_off(switched_off: Path):
    baseline = str(switched_off / "base.json")

    reports = [
        _cli_json("diff", str(switched_off), "--baseline", baseline),
        run_diff(switched_off, baseline=baseline).model_dump(mode="json"),
    ]

    for report in reports:
        assert report["sdp_violations"] == {"added": [], "resolved": []}
        assert (report["sdp_enabled"], report["baseline_sdp_enabled"]) == (False, True)
        assert "sdp_violation_resolved" not in json.dumps(report["summary"])


def test_diff_text_says_sdp_was_not_compared_when_switched_off(switched_off: Path):
    result = CliRunner().invoke(
        main, ["diff", str(switched_off), "--baseline", str(switched_off / "base.json")]
    )

    assert result.exit_code == 0, result.output
    assert (
        "# sdp: not compared (the baseline checked it; `sdp.enabled` is off now)" in result.output
    )
    assert "# sdp: +" not in result.output


def test_diff_text_is_silent_about_sdp_when_neither_side_checked_it(tmp_path: Path):
    root = _project(tmp_path / "repo", OFF)
    _stored(root)

    result = CliRunner().invoke(main, ["diff", str(root), "--baseline", str(root / "base.json")])

    assert result.exit_code == 0, result.output
    assert "sdp" not in result.output


@pytest.mark.parametrize(
    ("drop", "said"),
    [(("sdp_enabled",), True), (("sdp_enabled", "sdp_violations"), None)],
    ids=["a violation says it ran", "nothing says"],
)
def test_a_baseline_written_before_the_flag(tmp_path: Path, drop: tuple[str, ...], said: object):
    root = _project(tmp_path / "repo", ON)
    stored = _stored(root)
    (root / "base.json").write_text(json.dumps({k: v for k, v in stored.items() if k not in drop}))

    report = run_diff(root, baseline=str(root / "base.json")).model_dump()

    assert report["baseline_sdp_enabled"] is said
    assert report["sdp_enabled"] is True


def test_since_a_ref_that_did_not_check_sdp(tmp_path: Path):
    """The ref's tree is judged by today's rules too, so SDP did run for the baseline."""
    root = _project(tmp_path / "repo", OFF)
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    (root / "archy.yaml").write_text(ON)

    report = run_diff(root, since="HEAD").model_dump()

    assert (report["sdp_enabled"], report["baseline_sdp_enabled"]) == (True, True)
    assert report["sdp_violations"]["added"] == ()


def test_since_a_ref_that_did_not_check_sdp_and_had_nothing_to_find(tmp_path: Path):
    """No violation at the ref to show that SDP ran there: the flag has to say it."""
    root = _project(tmp_path / "repo", OFF)
    (root / "p" / "b.py").write_text("")  # `b` imports nothing now, so `a -> b` is stable
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    (root / "archy.yaml").write_text(ON)

    report = run_diff(root, since="HEAD").model_dump()

    assert report["sdp_violations"] == {"added": (), "resolved": ()}
    assert (report["sdp_enabled"], report["baseline_sdp_enabled"]) == (True, True)


def test_a_findings_only_baseline_does_not_say_whether_sdp_ran(tmp_path: Path):
    root = _project(tmp_path / "repo", ON)
    _stored(root, "--findings-only")

    report = run_diff(root, baseline=str(root / "base.json")).model_dump()

    assert (report["sdp_enabled"], report["baseline_sdp_enabled"]) == (True, None)


def test_diff_text_has_no_not_compared_line_when_both_sides_checked_sdp(tmp_path: Path):
    root = _project(tmp_path / "repo", ON)
    _stored(root)

    result = CliRunner().invoke(main, ["diff", str(root), "--baseline", str(root / "base.json")])

    assert result.exit_code == 0, result.output
    assert "not compared" not in result.output


def test_score_compare_says_whether_sdp_ran(case: tuple[Path, bool]):
    root, ran = case
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")

    comparison = _cli_json("score", str(root), "--compare-to", "HEAD")["comparison"]

    assert comparison["not_compared"] is None
    assert comparison["sdp_enabled"] is ran


# What the first review's surviving mutants showed was unpinned.


def _ref_on_today_off(root: Path, *, clean: bool) -> Path:
    """A commit that checked SDP, and a working tree whose config no longer does."""
    _project(root, ON)
    if clean:
        (root / "p" / "b.py").write_text("")  # `b` imports nothing, so nothing to find
    init_git_repo(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    (root / "archy.yaml").write_text(OFF)
    return root


@pytest.mark.parametrize("clean", [False, True], ids=["one violation", "nothing to find"])
def test_since_a_ref_that_checked_sdp_when_today_does_not(tmp_path: Path, clean: bool):
    root = _ref_on_today_off(tmp_path / "repo", clean=clean)

    report = run_diff(root, since="HEAD").model_dump()
    text = CliRunner().invoke(main, ["diff", str(root), "--since", "HEAD"]).output

    assert (report["sdp_enabled"], report["baseline_sdp_enabled"]) == (False, True)
    assert report["sdp_violations"] == {"added": (), "resolved": ()}
    assert "# sdp: not compared (the baseline checked it; `sdp.enabled` is off now)" in text


@pytest.mark.parametrize("fmt", ["text", "markdown", "json"])
def test_score_compare_says_sdp_was_not_compared(tmp_path: Path, fmt: str):
    root = _ref_on_today_off(tmp_path / "repo", clean=False)

    result = CliRunner().invoke(main, ["score", str(root), "--compare-to", "HEAD", "--format", fmt])

    assert result.exit_code == 0, result.output
    assert "SDP violations were not compared: the baseline checked it" in result.output
    if fmt == "json":
        comparison = json.loads(result.output)["comparison"]
        assert (comparison["sdp_enabled"], comparison["baseline_sdp_enabled"]) == (False, True)
        assert comparison["sdp_violations"] == {"added": [], "resolved": []}


@pytest.mark.parametrize("stored", ["true", 1, None, [1]], ids=repr)
def test_a_stored_flag_that_is_not_a_bool_says_nothing(tmp_path: Path, stored: object):
    root = _project(tmp_path / "repo", OFF)
    (root / "base.json").write_text(json.dumps(_stored(root) | {"sdp_enabled": stored}))

    report = run_diff(root, baseline=str(root / "base.json")).model_dump()

    assert report["baseline_sdp_enabled"] is None
    assert report["sdp_enabled"] is False


def test_diff_text_does_not_say_an_unknown_baseline_checked_sdp(tmp_path: Path):
    root = _project(tmp_path / "repo", OFF)
    stored = _stored(root)
    del stored["sdp_enabled"]
    (root / "base.json").write_text(json.dumps(stored))

    result = CliRunner().invoke(main, ["diff", str(root), "--baseline", str(root / "base.json")])

    assert result.exit_code == 0, result.output
    assert "sdp" not in result.output


def test_diff_text_says_why_a_findings_only_baseline_has_no_sdp(tmp_path: Path):
    root = _project(tmp_path / "repo", ON)
    _stored(root, "--findings-only")

    result = CliRunner().invoke(main, ["diff", str(root), "--baseline", str(root / "base.json")])

    assert result.exit_code == 0, result.output
    assert "# sdp: not compared (the baseline records findings only)" in result.output

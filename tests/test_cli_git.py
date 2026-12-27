"""The git-history commands: hotspots, coupling, duplicates, what-to-refactor-next."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import (
    _coupling_to_text,
    _duplicates_to_text,
    _hotspots_to_text,
    main,
)
from archy.coupling import CouplingPair
from archy.hotspots import Hotspot
from tests.cli_helpers import (
    _dup_group,
    _fresh_git_repo_without_commits,
    _make_empty_package_project,
)
from tests.git_helpers import git, init_git_repo


@pytest.mark.parametrize("bad", ["0", "-1"])
def test_hotspots_top_rejects_invalid_values(tmp_path: Path, bad: str):
    # --top was unvalidated: 0 showed nothing and -1 sliced off the
    # lowest-score row while mislabeling the count. The guard runs before the
    # git check, so a non-git tmp dir still exercises it.
    _make_empty_package_project(tmp_path)
    result = CliRunner().invoke(main, ["hotspots", str(tmp_path), "--top", bad])
    assert result.exit_code != 0
    assert f"--top must be >= 1; got {bad}" in result.output


@pytest.mark.parametrize("bad", ["0", "-1"])
def test_what_to_refactor_next_top_rejects_invalid_values(tmp_path: Path, bad: str):
    _make_empty_package_project(tmp_path)
    result = CliRunner().invoke(main, ["what-to-refactor-next", str(tmp_path), "--top", bad])
    assert result.exit_code != 0
    assert f"--top must be >= 1; got {bad}" in result.output


@pytest.mark.parametrize("bad", ["1.5", "-0.1"])
def test_what_to_refactor_next_min_risk_rejects_out_of_range(tmp_path: Path, bad: str):
    _make_empty_package_project(tmp_path)
    result = CliRunner().invoke(main, ["what-to-refactor-next", str(tmp_path), "--min-risk", bad])
    assert result.exit_code != 0
    assert "--min-risk must be in [0, 1]" in result.output


def test_duplicates_text_sections_have_header_blank_columns_then_rows():
    rows = [
        _dup_group("duplicate", exact=True),
        _dup_group("variant"),
        _dup_group("near_miss", similarity=0.75),
    ]
    text = _duplicates_to_text(rows, top_n=5, min_nodes=5, modules_scanned=2)
    assert text.splitlines() == [
        "# 1 exact duplicate(s) (byte-identical; high confidence); showing top 1 (min-nodes 5)",
        "",
        "  redund  size  count  members",
        "      12    12      2  pkg.a:3 alpha",
        "                       pkg.b:7 beta",
        "",
        "# 1 likely-intentional variant(s) (same-class / boilerplate / "
        "test / vendored / independent; showing top 1)",
        "",
        "  redund  size  count  reason      members",
        "      12    12      2  test        pkg.a:3 alpha",
        "                                   pkg.b:7 beta",
        "",
        "# 1 possible near-miss (Type-3, gapped) cluster(s) (LOWER confidence; showing top 1)",
        "",
        "   sim  count  members",
        "  0.75      2  pkg.a:3 alpha",
        "               pkg.b:7 beta",
    ]


@pytest.mark.parametrize(("since", "suffix"), [(None, ""), ("2026-01-01", " since 2026-01-01")])
def test_hotspots_and_coupling_headers_count_total_and_shown(since, suffix):
    hotspots = [
        Hotspot(module=f"pkg.m{i}", path=f"m{i}.py", cc_sum=2, churn=3, score=6) for i in range(3)
    ]
    pairs = [
        CouplingPair(
            module_a=f"pkg.a{i}",
            module_b=f"pkg.b{i}",
            path_a="a.py",
            path_b="b.py",
            support=4,
            confidence=0.5,
            count_a=8,
            count_b=8,
        )
        for i in range(3)
    ]
    hot = _hotspots_to_text(hotspots, top_n=2, since=since).splitlines()[0]
    cpl = _coupling_to_text(pairs, top_n=2, since=since, min_support=2).splitlines()[0]
    assert hot == f"# 3 hotspot(s); showing top 2{suffix}"
    assert cpl == f"# 3 hidden-coupling pair(s); showing top 2{suffix}"


def test_hotspots_names_missing_commit_history_not_missing_repo(tmp_path: Path):
    # #648: a fresh `git init` (no commits) is a repository, not a missing
    # one. The error must point the user at committing, not at their git
    # install, and must not leak a traceback.
    repo = tmp_path / "repo"
    _fresh_git_repo_without_commits(repo)
    result = CliRunner().invoke(main, ["hotspots", str(repo)])
    assert result.exit_code != 0
    assert "no commit history" in result.output
    assert "Traceback" not in result.output


def test_what_to_refactor_next_names_missing_commit_history(tmp_path: Path):
    # #648: fused lens on a zero-commit repo degrades to structural-only, but
    # the degraded header must not claim there is no git repository.
    repo = tmp_path / "repo"
    _fresh_git_repo_without_commits(repo)
    result = CliRunner().invoke(main, ["what-to-refactor-next", str(repo)])
    assert result.exit_code == 0, result.output
    assert "not a git repo" not in result.output.lower()
    assert "No commit history yet" in result.output


@pytest.mark.parametrize(
    "command",
    [
        ["hotspots"],
        ["coupling"],
        ["what-to-refactor-next"],
        ["what-to-refactor-next", "--lens", "structural"],
        ["what-to-refactor-next", "--lens", "behavioral"],
    ],
)
@pytest.mark.parametrize("fmt", ["text", "json"])
def test_since_refusal_message_and_status(tmp_path: Path, command: list[str], fmt: str):
    init_git_repo(tmp_path)
    (tmp_path / "m.py").write_text("def f(x):\n    return x if x else 1\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial")
    runner = CliRunner()

    result = runner.invoke(
        main, [*command, str(tmp_path), "--since", "no-such-ref", "--format", fmt]
    )

    assert result.exit_code == 2
    expected = "invalid --since value 'no-such-ref': not a git ref and not a date git understands"
    assert result.output == f"Error: {expected}\n"
    valid = runner.invoke(main, [*command, str(tmp_path), "--since", "HEAD", "--format", fmt])
    assert valid.exit_code == 0, valid.output


@pytest.mark.parametrize(
    "command",
    [["hotspots"], ["coupling"], ["what-to-refactor-next"]],
)
def test_since_window_reaches_the_json_payload(tmp_path: Path, command: list[str]):
    """The window the user asked for is echoed back, so a dropped `since` cannot hide."""
    init_git_repo(tmp_path)
    (tmp_path / "m.py").write_text("def f(x):\n    return x if x else 1\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial")

    unwindowed = CliRunner().invoke(main, [*command, str(tmp_path), "--format", "json"])
    windowed = CliRunner().invoke(
        main, [*command, str(tmp_path), "--since", "HEAD", "--format", "json"]
    )

    assert unwindowed.exit_code == 0 and windowed.exit_code == 0, windowed.output
    assert json.loads(unwindowed.output)["since"] is None
    assert json.loads(windowed.output)["since"] == "HEAD"


def test_coupling_min_confidence_filters_a_pair_the_default_floor_would_keep(tmp_path: Path):
    """pkg.a and pkg.b share 3 of their 5 commits each (the first plus two together): 0.6."""
    init_git_repo(tmp_path)
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / "pkg" / name).write_text(f"def {name[0]}(x):\n    return x\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "initial")
    commits = [("a.py", "b.py")] * 2 + [("a.py",)] * 2 + [("b.py",)] * 2
    for n, touched in enumerate(commits):
        for name in touched:
            body = f"def {name[0]}(x):\n    return x + {n}\n"
            (tmp_path / "pkg" / name).write_text(body, encoding="utf-8")
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-qm", f"change {n}")

    def pairs(min_confidence: str) -> list[dict]:
        result = CliRunner().invoke(
            main,
            [
                *["coupling", str(tmp_path), "--min-support", "2"],
                *["--min-confidence", min_confidence, "--format", "json"],
                "--include-tests",  # tmp_path's own name looks like a test dir
            ],
        )
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["pairs"]

    [pair] = pairs("0.5")
    assert pair["confidence"] == 0.6, "fixture must reach the floor before asserting the filter"
    assert pairs("0.7") == []


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--top", "0"], "--top must be >= 1; got 0"),
        (["--top", "-1"], "--top must be >= 1; got -1"),
        (["--members", "1"], "--members must be >= 2; got 1"),
        (["--members", "0"], "--members must be >= 2; got 0"),
    ],
)
def test_duplicates_rejects_out_of_range_flags_with_the_clean_error(
    tmp_path: Path, args: list[str], message: str
):
    """`--members 1` used to reach `duplicates.py` and print a raw ValueError traceback."""
    _make_empty_package_project(tmp_path)

    result = CliRunner().invoke(main, ["duplicates", str(tmp_path), *args])

    assert result.exit_code == 2
    assert message in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize(
    "command",
    [
        ["hotspots"],
        ["coupling"],
        ["what-to-refactor-next"],
        ["what-to-refactor-next", "--lens", "structural"],
        ["what-to-refactor-next", "--lens", "behavioral"],
    ],
)
def test_bad_since_is_refused_before_building_graph(
    tmp_path: Path, monkeypatch, command: list[str]
):
    init_git_repo(tmp_path)
    (tmp_path / "m.py").write_text("x = 1\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial")

    def forbidden_scan(*_args, **_kwargs):
        raise AssertionError("must refuse before scanning the project")

    monkeypatch.setattr("archy.cli_app.build_graph", forbidden_scan)
    result = CliRunner().invoke(main, [*command, str(tmp_path), "--since", "no-such-ref"])
    assert result.exit_code == 2, result.output
    assert result.output == (
        "Error: invalid --since value 'no-such-ref': not a git ref and not a date git understands\n"
    )


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (["hotspots"], "`archy hotspots` needs git history to compute per-file churn."),
        (["coupling"], "`archy coupling` needs git history to compute co-change."),
        (
            ["what-to-refactor-next", "--lens", "behavioral"],
            "the behavioral lens needs git history.",
        ),
    ],
)
def test_missing_repo_is_refused_before_building_graph(
    tmp_path: Path, monkeypatch, command, reason
):
    (tmp_path / "m.py").write_text("x = 1\n")

    def forbidden_scan(*_args, **_kwargs):
        raise AssertionError("must refuse before scanning the project")

    monkeypatch.setattr("archy.cli_app.build_graph", forbidden_scan)
    result = CliRunner().invoke(main, [*command, str(tmp_path)])
    assert result.exit_code == 2, result.output
    assert reason in result.output


@pytest.mark.parametrize(
    "command", [["hotspots"], ["coupling"], ["what-to-refactor-next", "--lens", "behavioral"]]
)
@pytest.mark.parametrize("has_repo", [False, True])
def test_history_preflight_preserves_bad_config_refusal(
    tmp_path: Path, monkeypatch, command, has_repo
):
    if has_repo:
        init_git_repo(tmp_path)
        (tmp_path / "m.py").write_text("x = 1\n")
        git(tmp_path, "add", ".")
        git(tmp_path, "commit", "-qm", "initial")
    (tmp_path / "archy.yaml").write_text("layers: [\n")

    def forbidden_scan(*_args, **_kwargs):
        raise AssertionError("must refuse before scanning the project")

    monkeypatch.setattr("archy.cli_app.build_graph", forbidden_scan)
    args = [*command, str(tmp_path)]
    if has_repo:
        args.extend(["--since", "no-such-ref"])
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 2, result.output
    assert "archy.yaml" in result.output
    assert "Traceback" not in result.output

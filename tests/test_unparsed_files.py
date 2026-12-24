"""A file that does not parse cleanly is named beside every verdict (#1187)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner
from pydantic import BaseModel

from archy import mcp_runs_graph
from archy.cli import main
from archy.cli_render_github import check_annotations, github_lines
from archy.dsm import build_dsm, render_json
from archy.graph import UnparsedFileWarning, build_graph
from archy.graph_assemble import unparsed_files
from archy.graph_discovery import Module
from archy.index import build_graph_cached
from archy.mcp_payloads import DSMTooLargePayload
from archy.mcp_runs import (
    run_affected,
    run_check,
    run_cycles,
    run_diff,
    run_dsm,
    run_impact,
    run_score,
    run_simulate,
    run_snapshot,
)
from archy.parser import parse_file
from archy.simulate import EdgeSpec

_BROKEN = "import app.a\ndef broken(:\n    pass\nclass X(\n"
# The path under the scan root, not the qualname `graph` lists (`app.bad`).
_NAMED = ["src/app/bad.py"]
_LINE = "did not parse cleanly, so edges may be missing: src/app/bad.py"


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)


def _commit(root: Path) -> None:
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "one"]):
        subprocess.run([*git, *args], check=True, capture_output=True)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    _write(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/a.py": "",
            "src/app/bad.py": _BROKEN,
            "archy.yaml": "layers:\n  app: {modules: ['app.**']}\n",
            ".gitignore": ".archy/\n",
        },
    )
    assert parse_file(tmp_path / "src/app/bad.py").has_errors, "the fixture must not parse"
    assert not parse_file(tmp_path / "src/app/a.py").has_errors
    assert CliRunner().invoke(main, ["snapshot", str(tmp_path)]).exit_code == 0
    _commit(tmp_path)
    return tmp_path


def _args(root: Path, command: str) -> list[str]:
    a = str(root / "src/app/a.py")
    return {
        "check": ["check", str(root)],
        "cycles": ["cycles", str(root)],
        "score": ["score", str(root)],
        "diff": ["diff", str(root)],
        "impact": ["impact", str(root), "--file", a],
        "affected": ["affected", str(root), a],
        "affected-quiet": ["affected", str(root), a, "-q"],
        "graph": ["graph", str(root)],
        "duplicates": ["duplicates", str(root)],
    }[command]


@pytest.mark.parametrize(
    "command",
    [
        "check",
        "cycles",
        "score",
        "diff",
        "impact",
        "affected",
        "affected-quiet",
        "graph",
        "duplicates",
    ],
)
def test_every_parsing_command_names_the_file_once_on_stderr(project: Path, command: str):
    result = CliRunner().invoke(main, _args(project, command))

    # The verdict and the exit code are what they were: the note only informs.
    assert result.exit_code == 0, result.output
    assert result.stderr.count(_LINE) == 1, result.stderr
    assert result.stderr.count("parse") == 1, result.stderr
    assert "did not parse" not in result.stdout


@pytest.mark.parametrize(
    ("command", "json_flag"),
    [
        ("check", ["--format", "json"]),
        ("cycles", ["--format", "json"]),
        ("score", ["--format", "json"]),
        ("diff", ["--format", "json"]),
        ("impact", ["--format", "json"]),
        ("affected", ["--json"]),
    ],
)
def test_the_verdict_commands_name_it_in_json(project: Path, command: str, json_flag: list[str]):
    result = CliRunner().invoke(main, [*_args(project, command), *json_flag])

    assert json.loads(result.stdout)["unparsed_files"] == _NAMED, result.output


def test_the_mcp_payloads_name_it_on_the_wire(project: Path):
    a = project / "src/app/a.py"
    check = run_check(project, config_path=None)
    assert isinstance(check, BaseModel)
    cycles = run_cycles(project, min_size=2, internal_only=True)
    assert isinstance(cycles, BaseModel), "the bare list would leave no room for the note"
    payloads = {
        "check": check,
        "cycles": cycles,
        "score": run_score(
            project, internal_only=True, record=False, strict=False, strict_tolerance=0.0
        ),
        "diff": run_diff(project),
        "diff-since": run_diff(project, since="HEAD"),
        "impact": run_impact(project, files=[a]),
        "affected": run_affected(project, files=[a], depth=3, test_filter=None),
    }

    for name, payload in payloads.items():
        assert list(payload.model_dump()["unparsed_files"]) == _NAMED, name
    assert payloads["check"].model_dump()["passed"] is True


def test_a_clean_project_says_nothing_and_cycles_stays_a_list(project: Path):
    (project / "src/app/bad.py").write_text("import app.a\n")

    result = CliRunner().invoke(main, ["cycles", str(project), "--format", "json"])

    assert json.loads(result.stdout) == []
    assert "parse" not in result.stderr
    assert run_cycles(project, min_size=2, internal_only=True) == []
    check = CliRunner().invoke(main, ["check", str(project), "--format", "json"])
    assert json.loads(check.stdout)["unparsed_files"] == []


def test_cycles_keeps_the_note_when_type_checking_edges_are_excluded(project: Path):
    result = CliRunner().invoke(
        main, ["cycles", str(project), "--format", "json", "--exclude-type-checking"]
    )

    assert json.loads(result.stdout)["unparsed_files"] == _NAMED, result.output


def test_a_file_broken_only_at_the_ref_is_said_to_be_broken_there(project: Path):
    """The working tree is fine, so the line must not read as being about it."""
    (project / "src/app/bad.py").write_text("import app.a\n")

    result = CliRunner().invoke(main, ["diff", str(project), "--since", "HEAD", "--format", "json"])

    assert "1 file(s) at HEAD did not parse cleanly" in result.stderr, result.stderr
    assert result.stderr.count("did not parse") == 1, result.stderr
    assert json.loads(result.stdout)["unparsed_files"] == []
    # The label does not outlive the scan of the ref.
    (project / "src/app/bad.py").write_text(_BROKEN)
    later = CliRunner().invoke(main, ["check", str(project)])
    assert "1 file(s) did not parse cleanly" in later.stderr, later.stderr


@pytest.mark.parametrize(("count", "tail"), [(10, ""), (12, ", and 2 more")])
def test_a_long_list_is_cut_on_stderr_and_whole_in_json(tmp_path: Path, count: int, tail: str):
    names = [f"app/bad{i:02}.py" for i in range(count)]
    _write(tmp_path, {"app/__init__.py": "", **dict.fromkeys(names, "def broken(:\n")})

    result = CliRunner().invoke(main, ["score", str(tmp_path), "--format", "json"])

    assert json.loads(result.stdout)["unparsed_files"] == names
    assert result.stderr.strip().endswith(f"{', '.join(names[:10])}{tail}"), result.stderr
    assert f"{count} file(s) did not parse" in result.stderr


def test_a_module_resolving_outside_the_root_is_named_by_its_full_path(tmp_path: Path):
    """A scan root that is itself a package names a link to a sibling of the root,
    which then has no path under it."""
    outside = tmp_path / "elsewhere.py"
    outside.write_text("def broken(:\n")
    root = tmp_path / "project"
    _write(root, {"__init__.py": ""})
    try:
        (root / "linked.py").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are not available")

    with pytest.warns(UserWarning, match="did not parse cleanly"):
        graph = build_graph(root)

    assert graph.graph["parse_errors"], "the link must be a module"
    assert not set(graph.graph["parse_errors"]) & set(graph.graph["relative_paths"])
    assert graph.graph["unparsed_files"] == (outside.resolve().as_posix(),)


def test_the_cached_build_carries_them_too(project: Path, tmp_path_factory):
    db = tmp_path_factory.mktemp("index") / "index.db"

    graph = build_graph_cached(project, db_path=db)

    assert graph.graph["parse_errors"] == ("app.bad",)
    assert list(graph.graph["unparsed_files"]) == _NAMED


_MCP_NAMING = [
    lambda root: run_snapshot(root),
    lambda root: run_simulate(root, add=[EdgeSpec(**{"from": "app.a", "to": "app"})], remove=[]),
    lambda root: _dsm(root, "summary"),
    lambda root: _dsm(root, "full"),
    lambda root: _dsm(root, "summary", focus="app.a"),
    lambda root: _dsm(root, "summary", package="app"),
]


@pytest.mark.parametrize("call", _MCP_NAMING)
def test_the_other_mcp_payloads_name_it(project: Path, call):
    assert call(project).model_dump(mode="json")["unparsed_files"] == _NAMED


def test_a_dsm_diff_names_what_the_current_tree_did_not_parse(project: Path):
    graph = build_graph(project)
    (project / "before.json").write_text(json.dumps(render_json(build_dsm(graph))))

    diffed = _dsm(project, "summary", baseline_path="before.json")

    assert diffed.model_dump(mode="json")["unparsed_files"] == _NAMED


def test_dsm_json_from_the_cli_names_it(project: Path):
    result = CliRunner().invoke(main, ["dsm", str(project), "--format", "json"])

    assert json.loads(result.stdout)["unparsed_files"] == _NAMED, result.output


def test_a_dsm_too_large_to_send_still_names_it(project: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mcp_runs_graph, "DEFAULT_MAX_DSM_CELLS", -1)

    capped = _dsm(project, "full")

    assert isinstance(capped, DSMTooLargePayload)
    assert list(capped.unparsed_files) == _NAMED


def test_a_dsm_diff_names_what_the_saved_dsm_did_not_parse(project: Path):
    saved = run_dsm_json(project)
    (project / "before.json").write_text(saved)
    (project / "src/app/bad.py").write_text("")

    diffed = _dsm(project, "summary", baseline_path="before.json").model_dump(mode="json")

    assert diffed["base_unparsed_files"] == _NAMED
    assert diffed["unparsed_files"] == []


def run_dsm_json(root: Path) -> str:
    result = CliRunner().invoke(main, ["dsm", str(root), "--format", "json"])
    assert result.exit_code == 0, result.output
    return result.stdout


def test_a_snapshot_file_does_not_record_it(project: Path):
    written = run_snapshot(project).baseline_path

    assert "unparsed_files" not in json.loads(Path(written).read_text())


def test_diff_since_names_a_file_broken_only_at_the_ref(project: Path):
    (project / "src/app/bad.py").write_text("")

    since = run_diff(project, since="HEAD").model_dump(mode="json")

    assert since["base_unparsed_files"] == _NAMED
    assert since["unparsed_files"] == []


def test_diff_against_a_file_baseline_has_no_base_list(project: Path):
    assert run_diff(project).model_dump(mode="json")["base_unparsed_files"] == []


def test_the_file_is_named_under_the_root_when_the_root_is_relative(
    project: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.chdir(project)

    with pytest.warns(UnparsedFileWarning, match=r": src/app/bad\.py$"):
        graph = build_graph(Path())

    assert list(graph.graph["unparsed_files"]) == _NAMED


def test_the_names_are_sorted_whatever_order_the_modules_came_in(tmp_path: Path):
    for name in ("b.py", "a.py"):
        (tmp_path / name).write_text(_BROKEN)
    modules = [Module(qualname=n[0], path=tmp_path / n, is_package=False) for n in ("b.py", "a.py")]
    parsed = {m.qualname: parse_file(m.path) for m in modules}

    assert unparsed_files(modules, parsed, tmp_path.resolve()) == ("a.py", "b.py")


def _dsm(root: Path, response_format: str, **scope) -> BaseModel:
    arguments = {"focus": None, "package": None, "baseline_path": None, **scope}
    return run_dsm(
        root,
        response_format=response_format,
        group_by="community",
        weight="imports",
        focus_depth=1,
        **arguments,
    )


@pytest.mark.parametrize("command", ["check", "diff"])
def test_github_format_annotates_the_file_as_a_warning(project: Path, command: str):
    result = CliRunner().invoke(main, [*_args(project, command), "--format", "github"])

    assert result.exit_code == 0, result.output
    assert (
        "::warning file=src/app/bad.py,title=archy file did not parse::"
        "did not parse cleanly, so edges may be missing"
    ) in result.stdout.splitlines()


def test_a_newline_in_a_name_past_the_cap_starts_no_workflow_command(tmp_path: Path):
    hostile = "z\n::error title=injected::boom.py"
    files = [f"a{i:02}.py" for i in range(10)] + [hostile]
    lines = github_lines(check_annotations((), (), root=tmp_path, unparsed_files=files))

    printed = "\n".join(lines).splitlines()
    assert any("::error" in line for line in printed), "the hostile name must be printed"
    assert not any(line.startswith("::error") for line in printed)


def test_a_file_listed_twice_is_annotated_once(tmp_path: Path):
    lines = github_lines(check_annotations((), (), root=tmp_path, unparsed_files=["v.py", "v.py"]))

    assert len(lines) == 1

"""`affected.run_all_when_changed` selects the whole suite and says why (#1178)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.affected import find_affected
from archy.cli import main
from archy.graph import build_graph
from archy.layers import LayerConfigError, load_config
from archy.mcp import create_server
from archy.run_all import RunAllRule
from tests.mcp_helpers import call_tool

ALL_TESTS = ["test_a.py", "test_b.py"]
CONFIG = "affected:\n  run_all_when_changed:\n    - uv.lock\n    - tests/data/**\n"
REASON = (
    "uv.lock changed and matches `uv.lock` in affected.run_all_when_changed, "
    "so every test file archy found is selected"
)
MATCH = [{"file": "uv.lock", "pattern": "uv.lock"}]


def _project(root: Path, config: str = CONFIG) -> Path:
    """pkg.a <- tests.test_a, pkg.b <- tests.test_b: a change to `a` selects one test."""
    for rel, text in {
        "pkg/__init__.py": "",
        "pkg/a.py": "x = 1\n",
        "pkg/b.py": "y = 1\n",
        "tests/__init__.py": "",
        "tests/test_a.py": "from pkg import a\n",
        "tests/test_b.py": "from pkg import b\n",
        "tests/data/rows.json": "[]\n",
        "uv.lock": "",
        "README.md": "",
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    if config:
        (root / "archy.yaml").write_text(config)
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return _project(tmp_path)


def _run(root: Path, *args: str):
    result = CliRunner().invoke(main, ["affected", str(root), *args])
    assert result.exit_code == 0, result.output
    return result


def _json(root: Path, *args: str) -> dict:
    return json.loads(_run(root, *args, "--json").stdout)


def _names(paths) -> list[str]:
    return sorted(Path(p).name for p in paths)


def test_json_selects_every_test_and_names_the_file(project: Path):
    payload = _json(project, "uv.lock")
    assert payload["run_all"] is True
    assert payload["run_all_matches"] == MATCH
    assert payload["whole_suite_reason"] == REASON
    assert payload["impacted_tests"] == ["tests.test_a", "tests.test_b"]
    # The matched file is answered for, so it is not also reported as not looked up.
    assert payload["unresolved"] == []
    assert payload["nothing_resolved"] is False
    assert payload["partly_resolved"] is False
    assert payload["empty_caveat"] is None
    assert payload["run_all_unmatched_patterns"] == []


def test_text_says_so(project: Path):
    text = _run(project, "uv.lock").stdout
    assert text.splitlines()[0] == (
        "# run_all, whole suite: 2 test(s), 0 module(s) affected by 0 changed module(s)"
    )
    assert f"# {REASON}" in text
    assert "  * uv.lock (pattern uv.lock)" in text
    assert "did not resolve" not in text and "nothing analysed" not in text
    assert "  - tests.test_a\n  - tests.test_b" in text


def test_quiet_prints_every_test_file_and_the_reason_on_stderr(project: Path):
    result = _run(project, "uv.lock", "--quiet")
    assert _names(result.stdout.splitlines()) == ALL_TESTS
    assert f"# {REASON}" in result.stderr
    assert "  * uv.lock (pattern uv.lock)" in result.stderr
    assert "did not resolve" not in result.stderr


def test_the_mcp_wire_carries_the_verdict(project: Path):
    _, wire = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(project), "files": ["uv.lock"], "mode": "affected"},
    )
    assert wire is not None
    result = wire["result"]
    assert result["run_all"] is True
    assert result["run_all_matches"] == MATCH
    assert result["whole_suite_reason"] == REASON
    assert result["impacted_tests"] == ["tests.test_a", "tests.test_b"]
    assert result["run_all_unmatched_patterns"] == []
    assert result["nothing_resolved"] is False


def test_model_dump_carries_run_all(project: Path):
    rule = RunAllRule(base=project, patterns=("uv.lock",))
    result = find_affected(
        build_graph(project), [project / "uv.lock"], project_root=project, run_all=rule
    )
    assert result.model_dump()["run_all"] is True


def test_without_the_key_nothing_changes(tmp_path: Path):
    payload = _json(_project(tmp_path, config=""), "uv.lock")
    assert payload["run_all"] is False
    assert payload["impacted_tests"] == []
    assert payload["unresolved"] == [str(tmp_path / "uv.lock")]
    assert payload["nothing_resolved"] is True


def test_a_docs_only_change_does_not_select_the_suite(project: Path):
    payload = _json(project, "README.md")
    assert payload["run_all"] is False
    assert payload["impacted_tests"] == []
    assert payload["whole_suite_reason"] is None
    assert payload["nothing_resolved"] is True


def test_an_unmatched_file_beside_a_match_is_still_named(project: Path):
    payload = _json(project, "uv.lock", "README.md")
    assert payload["unresolved"] == [str(project / "README.md")]
    assert payload["run_all"] is True
    assert payload["nothing_resolved"] is False
    assert payload["partly_resolved"] is False
    assert "README.md" in _run(project, "uv.lock", "README.md", "--quiet").stderr


def test_a_changed_module_beside_a_match_is_not_partial(project: Path):
    payload = _json(project, "uv.lock", "pkg/a.py", "README.md")
    assert payload["changed"] == ["pkg.a"]
    assert payload["partly_resolved"] is False
    assert payload["impacted_tests"] == ["tests.test_a", "tests.test_b"]


def test_a_matched_module_stays_changed_and_selects_the_suite(tmp_path: Path):
    _project(tmp_path, "affected: {run_all_when_changed: ['pkg/a.py']}\n")
    payload = _json(tmp_path, "pkg/a.py")
    assert payload["changed"] == ["pkg.a"]
    assert payload["impacted_tests"] == ["tests.test_a", "tests.test_b"]


@pytest.mark.parametrize("name", ["tests/data/rows.json", "tests/data/gone.py"])
def test_a_deleted_file_still_matches(project: Path, name: str):
    (project / name).unlink(missing_ok=True)
    payload = _json(project, name)
    assert payload["run_all_matches"] == [{"file": name, "pattern": "tests/data/**"}]
    assert payload["deleted"] == []
    assert payload["unresolved"] == []
    assert payload["deleted_reason"] is None
    assert payload["impacted_tests"] == ["tests.test_a", "tests.test_b"]


def test_the_suite_overrides_a_depth_cap(tmp_path: Path):
    """test_far is 2 hops from pkg.a, so depth=1 alone leaves it out."""
    _project(tmp_path)
    (tmp_path / "pkg" / "mid.py").write_text("from pkg import a\n")
    (tmp_path / "tests" / "test_far.py").write_text("from pkg import mid\n")
    capped = _json(tmp_path, "pkg/a.py", "--depth", "1")
    assert capped["tests_beyond_depth"] == 1
    payload = _json(tmp_path, "pkg/a.py", "uv.lock", "--depth", "1")
    assert payload["tests_beyond_depth"] == 0
    assert "tests.test_far" in payload["impacted_tests"]
    assert "tests.test_b" in payload["impacted_tests"]


def test_the_suite_is_what_the_test_filter_names(project: Path):
    payload = _json(project, "uv.lock", "--filter", "tests/test_b.py")
    assert payload["impacted_tests"] == ["tests.test_b"]


def test_the_pattern_is_the_reason_when_a_root_conftest_changed_too(project: Path):
    (project / "conftest.py").write_text("")
    (project / "pkg" / "conftest.py").write_text("")
    (project / "tests" / "conftest.py").write_text("")
    alone = _json(project, "tests/conftest.py")
    assert alone["whole_suite_reason"].startswith("tests/conftest.py changed and applies")
    assert _json(project, "tests/conftest.py", "uv.lock")["whole_suite_reason"] == REASON


def test_more_than_one_match_is_counted_in_the_reason(project: Path):
    payload = _json(project, "uv.lock", "tests/data/rows.json", "uv.lock")
    assert [m["file"] for m in payload["run_all_matches"]] == ["tests/data/rows.json", "uv.lock"]
    assert payload["whole_suite_reason"] == (
        "tests/data/rows.json changed and matches `tests/data/**` in "
        "affected.run_all_when_changed (1 more changed file(s) also match), "
        "so every test file archy found is selected"
    )


def test_no_test_file_at_all_is_said_even_under_quiet(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "uv.lock").write_text("")
    (tmp_path / "archy.yaml").write_text("affected: {run_all_when_changed: [uv.lock]}\n")
    caveat = _json(tmp_path, "uv.lock")["empty_caveat"]
    assert caveat.startswith("The whole suite was selected but archy found no test file")
    quiet = _run(tmp_path, "uv.lock", "--quiet")
    assert quiet.stdout == ""
    assert caveat in quiet.stderr
    assert caveat in _run(tmp_path, "uv.lock").stdout


def test_patterns_that_match_no_file_are_named_everywhere(tmp_path: Path):
    """`uv.lok` is a typo and `tests/data` names a directory; neither can match a file."""
    _project(
        tmp_path,
        "affected: {run_all_when_changed: [uv.lok, tests/data, '**/*.toml', 'tests/**/*.json']}\n",
    )
    expected = ["uv.lok", "tests/data", "**/*.toml"]
    payload = _json(tmp_path, "pkg/a.py")
    assert payload["run_all_unmatched_patterns"] == expected
    for output in (
        _run(tmp_path, "pkg/a.py").stdout,
        _run(tmp_path, "pkg/a.py", "--quiet").stderr,
    ):
        assert "pattern(s) matching no file" in output
        assert all(f"  ? {pattern}\n" in output + "\n" for pattern in expected)


@pytest.mark.parametrize("pattern", ["uv.lock", "build/*.cfg", "build/s?tup.cfg", "build/a.txt"])
def test_a_pattern_naming_a_present_file_is_not_called_dead(tmp_path: Path, pattern: str):
    """`build` is skipped when walking, so only a walk that starts inside it finds these."""
    _project(tmp_path, f"affected: {{run_all_when_changed: ['{pattern}']}}\n")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "setup.cfg").write_text("")
    (tmp_path / "build" / "a.txt").write_text("")
    payload = _json(tmp_path, "pkg/a.py")
    assert payload["run_all"] is False
    assert payload["run_all_unmatched_patterns"] == []


def test_a_pattern_that_matched_a_deleted_file_is_not_called_dead(project: Path):
    (project / "uv.lock").unlink()
    assert _json(project, "uv.lock")["run_all_unmatched_patterns"] == []


def test_a_virtualenv_does_not_satisfy_a_pattern(tmp_path: Path):
    _project(tmp_path, "affected: {run_all_when_changed: ['**/*.toml']}\n")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "x.toml").write_text("")
    assert _json(tmp_path, "pkg/a.py")["run_all_unmatched_patterns"] == ["**/*.toml"]


def test_a_symlink_matches_by_its_own_name_and_by_its_target(tmp_path: Path):
    root = tmp_path / "project"
    _project(root)
    (tmp_path / "outside.json").write_text("")
    (root / "tests" / "data" / "link.json").symlink_to(tmp_path / "outside.json")
    (root / "alias.json").symlink_to(root / "tests" / "data" / "rows.json")
    assert _json(root, "tests/data/link.json")["run_all"] is True
    assert _json(root, "alias.json")["run_all_matches"] == [
        {"file": "tests/data/rows.json", "pattern": "tests/data/**"}
    ]


def _monorepo(tmp_path: Path) -> Path:
    """archy.yaml and uv.lock at the git root; the project is `services/api`."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    api = _project(tmp_path / "services" / "api", config="")
    (tmp_path / "uv.lock").write_text("")
    (api / "uv.lock").unlink()
    (tmp_path / "archy.yaml").write_text(
        "affected: {run_all_when_changed: [uv.lock, 'services/api/tests/data/**']}\n"
    )
    return api


@pytest.mark.parametrize("present", [True, False])
def test_the_root_lockfile_reaches_a_project_in_a_subdirectory(tmp_path: Path, present: bool):
    api = _monorepo(tmp_path)
    if not present:
        (tmp_path / "uv.lock").unlink()
    payload = _json(api, "uv.lock")
    assert payload["run_all_matches"] == MATCH
    assert payload["impacted_tests"] == ["tests.test_a", "tests.test_b"]


def test_a_deleted_root_relative_path_matches_from_a_subdirectory(tmp_path: Path):
    api = _monorepo(tmp_path)
    (api / "tests" / "data" / "rows.json").unlink()
    payload = _json(api, "services/api/tests/data/rows.json")
    assert payload["run_all"] is True
    assert payload["unresolved"] == []


def test_an_existing_project_file_is_not_matched_to_its_root_namesake(tmp_path: Path):
    """`README.md` names the project's own file first, as everywhere in `affected`."""
    api = _monorepo(tmp_path)
    (tmp_path / "README.md").write_text("")
    (tmp_path / "archy.yaml").write_text("affected: {run_all_when_changed: [README.md]}\n")
    assert (api / "README.md").exists()
    assert _json(api, "README.md")["run_all"] is False
    (api / "README.md").unlink()
    assert _json(api, "README.md")["run_all"] is True


def test_a_missing_path_outside_the_project_matches_nothing(tmp_path: Path):
    api = _monorepo(tmp_path)
    payload = _json(api, str(tmp_path / "elsewhere" / "uv.lock"))
    assert payload["run_all"] is False
    assert len(payload["unresolved"]) == 1


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("[uv.lock]", "`affected` must be a mapping"),
        ("{run_all: [x]}", "unknown key in `affected`"),
        ("{run_all_when_change: [x]}", "did you mean `run_all_when_changed`?"),
        ("{run_all_when_changed: uv.lock}", "must be a list of non-empty strings"),
        ("{run_all_when_changed: 0}", "must be a list of non-empty strings"),
        ("{run_all_when_changed: ['']}", "must be a list of non-empty strings"),
        ("{run_all_when_changed: [3]}", "must be a list of non-empty strings"),
        ("{run_all_when_changed: ['a\\\\b']}", "is not glob syntax"),
        ("{run_all_when_changed: ['req[0-9].txt']}", "is not glob syntax"),
        ("{run_all_when_changed: ['a].txt']}", "is not glob syntax"),
        ("{run_all_when_changed: ['*.{yml,yaml}']}", "is not glob syntax"),
        ("{run_all_when_changed: ['a}.txt']}", "is not glob syntax"),
        ("{run_all_when_changed: ['!uv.lock']}", "cannot be negated"),
        ("{run_all_when_changed: ['/uv.lock']}", "is absolute"),
        ("{run_all_when_changed: ['tests/data/']}", "write 'tests/data/**'"),
        ("{run_all_when_changed: ['./uv.lock']}", "'.' or '..' segment"),
        ("{run_all_when_changed: ['../uv.lock']}", "'.' or '..' segment"),
        ("{run_all_when_changed: ['a//b']}", "'.' or '..' segment"),
        ("{run_all_when_changed: ['**.json']}", "must be a whole segment"),
    ],
)
def test_a_pattern_that_cannot_fire_or_a_bad_shape_is_refused(
    tmp_path: Path, body: str, expected: str
):
    path = tmp_path / "archy.yaml"
    path.write_text(f"affected: {body}\n")
    with pytest.raises(LayerConfigError) as caught:
        load_config(path)
    assert expected in str(caught.value)


@pytest.mark.parametrize(
    "body", ["", "{}", "{run_all_when_changed: }", "{run_all_when_changed: []}"]
)
def test_an_empty_section_declares_nothing(tmp_path: Path, body: str):
    path = tmp_path / "archy.yaml"
    path.write_text(f"affected: {body}\n")
    assert load_config(path).run_all_when_changed == ()


def test_valid_patterns_load_as_written(tmp_path: Path):
    path = tmp_path / "archy.yaml"
    path.write_text(
        "affected: {run_all_when_changed: [uv.lock, 'tests/data/**', '**/conftest.py', "
        "'req?/*.txt']}\n"
    )
    assert load_config(path).run_all_when_changed == (
        "uv.lock",
        "tests/data/**",
        "**/conftest.py",
        "req?/*.txt",
    )

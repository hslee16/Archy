"""`affected` selects a changed test file and a changed conftest's tests (#1175).

`impacted_tests` is what to run, so the file that was just edited belongs in it,
and so do the tests under an edited fixture. Expected tuples are written out by
hand from the fixture tree below.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy import affected
from archy.affected import find_affected
from archy.cli import main
from archy.graph import build_graph
from archy.mcp import create_server
from tests.mcp_helpers import call_tool

_ALL_UNDER_TESTS = ("tests.test_changed", "tests.test_other", "tests.unit.test_deep")
_ROOT_REASON = (
    "conftest.py changed and applies to every test file archy found, so the whole suite is selected"
)


def _write(root: Path, rel: str, text: str = "") -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _project(root: Path) -> Path:
    """`tests/` with a nested `unit/`, plus one test in `other/`, outside `tests/`.

    `tests.test_changed` imports nothing, so only its own change can select it.
    """
    _write(root, "pkg/__init__.py")
    _write(root, "pkg/m.py", "def f(): return 1\n")
    _write(root, "conftest.py", "import pytest\n")
    _write(root, "tests/__init__.py")
    _write(root, "tests/conftest.py", "import pytest\n")
    _write(root, "tests/test_changed.py", "def test_a(x): assert x\n")
    _write(root, "tests/test_other.py", "from pkg.m import f\n")
    _write(root, "tests/unit/__init__.py")
    _write(root, "tests/unit/conftest.py", "import pytest\n")
    _write(root, "tests/unit/test_deep.py", "def test_d(): pass\n")
    _write(root, "other/__init__.py")
    _write(root, "other/test_outside.py", "def test_o(): pass\n")
    return root


def _affected(root: Path, *files: str, test_filter: str | None = None) -> dict:
    graph = build_graph(root)
    return find_affected(
        graph, [root / f for f in files], project_root=root, test_filter=test_filter
    ).model_dump()


def test_a_changed_test_file_is_a_test_to_run(tmp_path: Path):
    result = _affected(_project(tmp_path), "tests/test_changed.py")

    assert result["changed"] == ("tests.test_changed",)
    assert result["impacted_tests"] == ("tests.test_changed",)
    assert result["impacted_modules"] == ()
    assert result["empty_caveat"] is None
    assert result["whole_suite_reason"] is None


def test_a_changed_package_init_under_tests_is_not_itself_a_test(tmp_path: Path):
    root = _project(tmp_path)

    result = _affected(root, "tests/unit/__init__.py")

    assert result["changed"] == ("tests.unit",)
    # `test_deep` reaches it through the implicit init edge; the init holds no test.
    assert result["impacted_tests"] == ("tests.unit.test_deep",)


def test_a_changed_test_file_the_filter_rejects_is_not_selected(tmp_path: Path):
    result = _affected(_project(tmp_path), "tests/test_changed.py", test_filter="other/**")

    assert result["impacted_tests"] == ()
    assert result["impacted_modules"] == ()


def test_a_changed_conftest_selects_its_directory_and_below(tmp_path: Path):
    root = _project(tmp_path)

    nested = _affected(root, "tests/unit/conftest.py")
    assert nested["impacted_tests"] == ("tests.unit.test_deep",)
    assert nested["whole_suite_reason"] is None
    assert nested["empty_caveat"] is None

    # `other/test_outside.py` is not below `tests/`, so this is not the whole suite.
    middle = _affected(root, "tests/conftest.py")
    assert middle["impacted_tests"] == _ALL_UNDER_TESTS
    assert middle["impacted_modules"] == ()
    assert middle["whole_suite_reason"] is None
    assert middle["empty_caveat"] is None


def test_a_changed_root_conftest_selects_the_suite_and_says_why(tmp_path: Path):
    root = _project(tmp_path)
    graph = build_graph(root)
    assert "conftest" in graph  # outside the test conventions, and still in the graph

    result = _affected(root, "conftest.py")

    assert result["impacted_tests"] == ("other.test_outside", *_ALL_UNDER_TESTS)
    assert result["impacted_modules"] == ()
    assert result["whole_suite_reason"] == _ROOT_REASON
    assert result["empty_caveat"] is None


def test_a_conftest_covering_every_test_names_itself_in_the_reason(tmp_path: Path):
    root = _project(tmp_path)
    (root / "other" / "test_outside.py").unlink()

    result = _affected(root, "tests/conftest.py")

    assert result["impacted_tests"] == _ALL_UNDER_TESTS
    assert result["whole_suite_reason"] == f"tests/{_ROOT_REASON}"


def test_an_impacted_but_unchanged_conftest_gives_no_changed_reason(tmp_path: Path):
    root = _project(tmp_path)
    _write(root, "conftest.py", "from pkg.m import f\n")

    result = _affected(root, "pkg/m.py")

    # The root conftest is impacted and expands to everything, but nothing changed it.
    assert "other.test_outside" in result["impacted_tests"]
    assert result["whole_suite_reason"] is None


def test_a_root_conftest_over_no_tests_claims_no_suite(tmp_path: Path):
    _write(tmp_path, "pkg/__init__.py")
    _write(tmp_path, "conftest.py", "import pytest\n")

    result = _affected(tmp_path, "conftest.py")

    assert result["changed"] == ("conftest",)
    assert result["impacted_tests"] == ()
    assert result["whole_suite_reason"] is None
    assert result["empty_caveat"] is not None


def test_cli_text_and_json_carry_the_selection_and_the_reason(tmp_path: Path):
    root = str(_project(tmp_path))

    text = CliRunner().invoke(main, ["affected", root, "conftest.py"])
    assert text.exit_code == 0, text.output
    assert f"\n# {_ROOT_REASON}\n" in text.output
    assert "Tests to run:\n  - other.test_outside\n" in text.output
    assert "Empty means" not in text.output

    as_json = CliRunner().invoke(main, ["affected", root, "conftest.py", "--json"])
    payload = json.loads(as_json.output)
    assert payload["whole_suite_reason"] == _ROOT_REASON
    assert payload["impacted_tests"] == ["other.test_outside", *_ALL_UNDER_TESTS]


def test_cli_quiet_prints_paths_on_stdout_and_the_reason_on_stderr(tmp_path: Path):
    root = _project(tmp_path).resolve()

    changed = CliRunner().invoke(main, ["affected", str(root), "tests/test_changed.py", "-q"])
    assert changed.stdout == f"{root / 'tests' / 'test_changed.py'}\n"
    assert changed.stderr == ""

    suite = CliRunner().invoke(main, ["affected", str(root), "conftest.py", "-q"])
    assert suite.stdout.splitlines() == [
        str(root / rel)
        for rel in (
            "other/test_outside.py",
            "tests/test_changed.py",
            "tests/test_other.py",
            "tests/unit/test_deep.py",
        )
    ]
    assert suite.stderr == f"# {_ROOT_REASON}\n"


def test_mcp_affected_mode_carries_the_selection_and_the_reason(tmp_path: Path):
    root = _project(tmp_path)

    _, payload = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(root), "files": ["conftest.py"], "mode": "affected"},
    )

    assert payload is not None
    # mcp 1.x wraps a union return in `result`.
    body = payload.get("result", payload)
    assert body["whole_suite_reason"] == _ROOT_REASON
    assert body["impacted_tests"] == ["other.test_outside", *_ALL_UNDER_TESTS]
    assert body["empty_caveat"] is None


_HELPERS_ONLY = "The only tests selected are changed files not named test_*.py or *_test.py"


def _plugin_fixtures_project(root: Path) -> Path:
    """`test_a` gets its fixture through `pytest_plugins`, a string and not an import."""
    _write(root, "pkg/__init__.py")
    _write(root, "tests/__init__.py")
    _write(root, "tests/conftest.py", 'pytest_plugins = ["tests.fixtures"]\n')
    _write(root, "tests/fixtures.py", "import pytest\n")
    _write(root, "tests/test_a.py", "def test_a(x): assert x\n")
    return root


@pytest.mark.parametrize("test_filter", [None, "tests/**"])
def test_a_changed_helper_alone_does_not_suppress_the_caveat(tmp_path: Path, test_filter):
    root = _plugin_fixtures_project(tmp_path)

    result = _affected(root, "tests/fixtures.py", test_filter=test_filter)

    assert result["impacted_tests"] == ("tests.fixtures",)  # the real test is missed
    assert result["empty_caveat"].startswith(_HELPERS_ONLY)
    assert "pytest plugins" in result["empty_caveat"]
    # The selection is not empty, so the empty-result sentence must not follow.
    assert "Empty means" not in result["empty_caveat"]
    assert "changed_not_test_named" not in result


@pytest.mark.parametrize("name", ["tests/test_b.py", "tests/b_test.py"])
def test_a_test_named_file_beside_a_changed_helper_suppresses_the_caveat(tmp_path: Path, name: str):
    root = _plugin_fixtures_project(tmp_path)
    _write(root, name, "def test_b(): pass\n")

    result = _affected(root, "tests/fixtures.py", name)

    assert len(result["impacted_tests"]) == 2
    assert result["empty_caveat"] is None


def test_an_importer_of_a_changed_helper_suppresses_the_caveat(tmp_path: Path):
    root = _plugin_fixtures_project(tmp_path)
    _write(root, "tests/test_a.py", "from tests import fixtures\n")

    result = _affected(root, "tests/fixtures.py")

    assert result["impacted_tests"] == ("tests.fixtures", "tests.test_a")
    assert result["empty_caveat"] is None


def test_the_helper_caveat_reaches_cli_and_mcp(tmp_path: Path):
    root = _plugin_fixtures_project(tmp_path)
    args = ["affected", str(root), "tests/fixtures.py"]

    text = CliRunner().invoke(main, args)
    assert f"\n# {_HELPERS_ONLY}" in text.output
    as_json = json.loads(CliRunner().invoke(main, [*args, "--json"]).output)
    assert as_json["empty_caveat"].startswith(_HELPERS_ONLY)
    _, payload = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(root), "files": ["tests/fixtures.py"], "mode": "affected"},
    )
    assert payload is not None
    body = payload.get("result", payload)
    assert body["empty_caveat"].startswith(_HELPERS_ONLY)
    assert "changed_not_test_named" not in body


def test_no_conftest_changed_means_no_scan_for_the_suite(tmp_path: Path, monkeypatch):
    """The scan resolves every graph node, so it must not run when it cannot answer."""
    root = _project(tmp_path)
    for rel in ("conftest.py", "tests/conftest.py", "tests/unit/conftest.py"):
        (root / rel).unlink()
    calls: list[Path] = []
    real = affected._tests_under

    def counting(graph, directory, is_test):
        calls.append(directory)
        return real(graph, directory, is_test)

    monkeypatch.setattr(affected, "_tests_under", counting)

    result = _affected(root, "pkg/m.py")

    assert result["impacted_tests"] == ("tests.test_other",)
    assert calls == []


def test_unresolved_input_alone_carries_no_caveat(tmp_path: Path):
    """Nothing was looked up, so there is no empty answer to qualify."""
    root = _project(tmp_path)

    result = _affected(root, "notes.md")

    assert result["changed"] == ()
    assert result["nothing_resolved"] is True
    assert result["impacted_tests"] == ()
    assert result["empty_caveat"] is None

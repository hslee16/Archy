"""`archy affected` on a mistyped file: the suggestion and the nothing-analysed headline (#631).

Kept apart from `test_cli_graph.py`, which already covers five commands and is at the
size where one more responsibility trips CodeScene's cohesion rule.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from tests.cli_helpers import _DELETED_NOTE


def _typo_repo(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "registry.py").write_text("x = 1\n")
    assert not (pkg / "registy.py").exists()
    return tmp_path


_TYPO_HEADLINE = (
    "# nothing analysed: none of 1 file(s) resolved to a module, so no tests were selected"
)


def test_affected_text_suggests_the_file_for_a_typo_and_does_not_read_as_no_tests(tmp_path: Path):
    repo = _typo_repo(tmp_path)
    result = CliRunner().invoke(main, ["affected", str(repo), "pkg/registy.py"])
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines()[0] == _TYPO_HEADLINE
    assert "(did you mean " in result.stdout
    assert "pkg/registry.py" in result.stdout
    assert "0 test(s)" not in result.stdout
    assert _DELETED_NOTE not in result.stdout


def test_affected_json_carries_the_hint_and_nothing_resolved(tmp_path: Path):
    repo = _typo_repo(tmp_path)
    result = CliRunner().invoke(main, ["affected", str(repo), "pkg/registy.py", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["nothing_resolved"] is True
    assert payload["deleted"] == []
    [hint] = payload["unresolved_hints"]
    assert hint["ref"].endswith("pkg/registy.py")
    assert [d.endswith("pkg/registry.py") for d in hint["did_you_mean"]] == [True]


def test_affected_quiet_explains_an_empty_list_for_a_typo_on_stderr(tmp_path: Path):
    repo = _typo_repo(tmp_path)
    result = CliRunner().invoke(main, ["affected", str(repo), "pkg/registy.py", "-q"])
    assert result.exit_code == 0
    assert result.stdout == ""
    assert "did you mean" in result.stderr


def _mixed_repo(tmp_path: Path) -> Path:
    """`pkg/m.py` resolves and has one test; `pyproject.toml` resolves to nothing."""
    for rel, text in {
        "pyproject.toml": "",
        "pkg/__init__.py": "",
        "pkg/m.py": "x = 1\n",
        "tests/__init__.py": "",
        "tests/test_m.py": "from pkg.m import x\n",
    }.items():
        path = tmp_path / rel
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
    return tmp_path


def test_affected_quiet_names_an_unresolved_input_when_another_resolved(tmp_path: Path):
    """#1176: a non-empty list must not read as covering the whole diff."""
    repo = _mixed_repo(tmp_path)
    args = ["affected", str(repo), "pyproject.toml", "pkg/m.py", "--quiet"]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [str((repo / "tests" / "test_m.py").resolve())]
    head, ref = result.stderr.splitlines()
    assert head.startswith("# 1 file(s) did not resolve to a module")
    assert ref.endswith("pyproject.toml")


def test_affected_json_says_a_mixed_selection_is_partly_resolved(tmp_path: Path):
    repo = _mixed_repo(tmp_path)
    args = ["affected", str(repo), "pyproject.toml", "pkg/m.py", "--json"]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["partly_resolved"] is True
    assert payload["nothing_resolved"] is False
    assert payload["impacted_tests"] == ["tests.test_m"]

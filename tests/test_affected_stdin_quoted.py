import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main


def test_affected_stdin_decodes_git_quoted_paths(tmp_path: Path):
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "café.py").write_text("value = 1\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("", encoding="utf-8")
    (tests / "test_cafe.py").write_text(
        "from app import café\n\ndef test_val():\n    assert café.value == 1\n",
        encoding="utf-8",
    )

    quoted = '"app/caf\\303\\251.py"\n'
    result = CliRunner().invoke(
        main, ["affected", str(tmp_path), "--stdin", "--json"], input=quoted
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["changed"] == ["app.café"]
    assert payload["impacted_tests"] == ["tests.test_cafe"]
    assert payload["unresolved"] == []

"""A `forbid` rule into an external layer is judged by snapshot and diff (#1311).

`take_snapshot` looked for layer violations on the internal-only graph, where a
package like `sqlalchemy` has no node, so `check` exited 1 on an import the
ratchet passed.
"""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import call_tool

_CONFIG = """\
layers:
  a: {modules: ["app.**"]}
  orm: {modules: ["sqlalchemy.**"]}
forbid:
  - {from: a, to: orm}
"""


def _project(tmp_path: Path) -> Path:
    """A clean tree with its findings-only baseline; the import is added after."""
    root = tmp_path / "proj"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "a.py").write_text("")
    (root / "archy.yaml").write_text(_CONFIG)
    out = root / "base.json"
    result = CliRunner().invoke(main, ["snapshot", str(root), "--findings-only", "--out", str(out)])
    assert result.exit_code == 0, result.output
    return root


def test_check_is_the_oracle_for_the_fixture(tmp_path: Path):
    # The premise: `check` does fail on this import, so `diff` has to as well.
    root = _project(tmp_path)
    (root / "app" / "a.py").write_text("import sqlalchemy\n")

    assert CliRunner().invoke(main, ["check", str(root)]).exit_code == 1


def test_strict_diff_fails_on_a_new_external_forbid_violation(tmp_path: Path):
    root = _project(tmp_path)
    (root / "app" / "a.py").write_text("import sqlalchemy\n")

    result = CliRunner().invoke(
        main, ["diff", str(root), "--baseline", str(root / "base.json"), "--strict"]
    )

    assert result.exit_code == 1, result.output
    assert "new layer violation (a -> orm): app.a -> sqlalchemy" in result.output


def test_snapshot_records_the_external_violation(tmp_path: Path):
    root = _project(tmp_path)
    (root / "app" / "a.py").write_text("import sqlalchemy\n")
    out = root / "now.json"

    CliRunner().invoke(main, ["snapshot", str(root), "--findings-only", "--out", str(out)])

    violations = json.loads(out.read_text())["violations"]
    assert [(v["source"], v["target"]) for v in violations] == [("app.a", "sqlalchemy")]


def test_mcp_diff_strict_fails_on_it_too(tmp_path: Path):
    root = _project(tmp_path)
    (root / "app" / "a.py").write_text("import sqlalchemy\n")

    _content, wire = call_tool(
        create_server(),
        "archy_diff",
        {"path": str(root), "baseline": "base.json", "strict": True},
    )

    assert wire is not None
    strict = wire.get("result", wire)["strict"]
    assert strict["passed"] is False
    assert [f["kind"] for f in strict["findings"]] == ["violation"]
    assert "app.a -> sqlalchemy" in strict["findings"][0]["detail"]

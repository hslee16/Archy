"""A cycle that gains or loses an import-time path is said, not ratcheted (#1919)."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main

DEFERRED = "def f():\n    from pkg import b\n    return b\n"
EAGER = "from pkg import b\n\n" + DEFERRED


def _project(root: Path, a: str) -> Path:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "a.py").write_text(a)
    (root / "pkg" / "b.py").write_text("from pkg import a\n")
    return root


def _run(*args: str) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def _baseline(tmp_path: Path, a: str, *extra: str) -> tuple[Path, Path]:
    root = _project(tmp_path / "repo", a)
    base = tmp_path / "base.json"
    _run("snapshot", str(root), "--out", str(base), *extra)
    return root, base


def _diff(root: Path, base: Path, *args: str) -> str:
    return _run("diff", str(root), "--baseline", str(base), *args)


def test_a_hoisted_import_is_listed_and_strict_still_passes(tmp_path: Path):
    root, base = _baseline(tmp_path, DEFERRED)
    _project(root, EAGER)

    text = _diff(root, base, "--strict")
    cycles = json.loads(_diff(root, base, "--format", "json"))["cycles"]

    assert "  ! cycle can now fail at import time: pkg.a, pkg.b" in text
    assert "strict: PASS" in text
    assert [c["modules"] for c in cycles["became_import_time"]] == [["pkg.a", "pkg.b"]]
    assert cycles["became_deferred"] == cycles["added"] == []


def test_a_deferred_import_is_listed_the_other_way(tmp_path: Path):
    root, base = _baseline(tmp_path, EAGER)
    _project(root, DEFERRED)

    text = _diff(root, base)

    assert "  ! cycle no longer has an import-time path: pkg.a, pkg.b" in text
    assert "can now fail" not in text


def test_a_findings_only_baseline_records_it(tmp_path: Path):
    root, base = _baseline(tmp_path, DEFERRED, "--findings-only")
    _project(root, EAGER)

    assert "can now fail at import time" in _diff(root, base)


def test_a_baseline_without_the_field_lists_nothing(tmp_path: Path):
    root, base = _baseline(tmp_path, EAGER)
    payload = json.loads(base.read_text())
    for cycle in payload["cycles"]:
        del cycle["import_time"]
    base.write_text(json.dumps(payload))
    _project(root, DEFERRED)

    assert "cycle no longer" not in _diff(root, base)


def test_the_github_format_warns(tmp_path: Path):
    root, base = _baseline(tmp_path, DEFERRED)
    _project(root, EAGER)

    assert "::warning " in _diff(root, base, "--format", "github")
    assert "title=archy cycle now import-time" in _diff(root, base, "--format", "github")


def test_simulating_the_hoist_applies_it(tmp_path: Path):
    root = _project(tmp_path, DEFERRED)

    text = _run("simulate", str(root), "--add", "pkg.a:pkg.b")
    payload = json.loads(_run("simulate", str(root), "--add", "pkg.a:pkg.b", "--format", "json"))

    assert "no-op" not in text
    assert "# cycles that could then fail at import time:" in text
    assert payload["applied"]["no_op_adds"] == []
    assert [c["modules"] for c in payload["cycles"]["became_import_time"]] == [["pkg.a", "pkg.b"]]

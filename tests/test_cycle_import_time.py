"""A cycle that gains or loses an import-time path is said, not ratcheted (#1919)."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from archy.cli import main
from tests.git_helpers import git, init_git_repo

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


GUARDED = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from pkg import b\n"


def test_guarding_a_deferred_import_is_not_said_to_fail(tmp_path: Path):
    root, base = _baseline(tmp_path, DEFERRED)
    _project(root, GUARDED)

    assert "can now fail" not in _diff(root, base)


def test_guarding_a_module_level_import_is_said_to_stop_failing(tmp_path: Path):
    root, base = _baseline(tmp_path, EAGER)
    _project(root, GUARDED)

    assert "  ! cycle no longer has an import-time path: pkg.a, pkg.b" in _diff(root, base)
    assert "(no import-time path)" in _run("cycles", str(root))


def test_simulating_over_a_guarded_import_says_it_could_fail(tmp_path: Path):
    root = _project(tmp_path, GUARDED)

    text = _run("simulate", str(root), "--add", "pkg.a:pkg.b")

    assert "# cycles that could then fail at import time:" in text


def test_simulating_the_removal_of_the_eager_edge_heads_the_other_list(tmp_path: Path):
    root = _project(tmp_path, EAGER)
    (root / "pkg" / "b.py").write_text("from pkg import a\nfrom pkg import c\n")
    (root / "pkg" / "c.py").write_text("def f():\n    from pkg import a\n    return a\n")
    (root / "pkg" / "a.py").write_text(EAGER + "\ndef g():\n    from pkg import c\n    return c\n")

    text = _run("simulate", str(root), "--remove", "pkg.a:pkg.b")

    assert "cycles that would have no import-time path" not in text


def test_an_old_baseline_stays_without_the_field_when_rewritten(tmp_path: Path):
    from archy.diff import _cycle_from_dict, _cycle_to_dict

    row = _cycle_to_dict(_cycle_from_dict({"modules": ["a", "b"], "edges": []}))

    assert "import_time" not in row


def test_a_move_keeps_the_identity_of_a_changed_cycle():
    from archy.cycles import Cycle
    from archy.diff_sets import cycle_set_diff

    before = Cycle(modules=("a", "b"), edges=(), import_time=False)
    after = Cycle(modules=("c", "b"), edges=())

    diff = cycle_set_diff((before,), (after,), renamed=lambda m: "c" if m == "a" else m)

    assert diff.became_import_time == (after,)


def test_the_score_comparison_lists_a_hoist(tmp_path: Path):
    init_git_repo(tmp_path)
    root = _project(tmp_path, DEFERRED)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    _project(root, EAGER)

    text = _run("score", str(root), "--compare-to", "HEAD", "--format", "markdown")

    assert "Cycles that can now fail at import" in text


def test_guarded_plus_function_level_import_is_not_import_time(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text(
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from pkg import b\n\n"
        "def use_b():\n"
        "    from pkg import b\n"
        "    return b\n"
    )
    (pkg / "b.py").write_text("from pkg import a\n")

    data = json.loads(_run("cycles", str(pkg), "--format", "json"))

    assert len(data) == 1
    assert data[0]["import_time"] is False
    edge = next(e for e in data[0]["edges"] if e["source"] == "pkg.a")
    assert edge["deferred"] is True


def test_two_guarded_in_function_sites_keep_deferred_true(tmp_path: Path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text(
        "from typing import TYPE_CHECKING\n\n"
        "def first():\n"
        "    if TYPE_CHECKING:\n"
        "        from pkg import b\n"
        "    return b\n\n"
        "def second():\n"
        "    if TYPE_CHECKING:\n"
        "        from pkg import b\n"
        "    return b\n"
    )
    (pkg / "b.py").write_text("from pkg import a\n")

    data = json.loads(_run("cycles", str(pkg), "--format", "json"))

    assert len(data) == 1
    assert data[0]["import_time"] is False
    edge = next(e for e in data[0]["edges"] if e["source"] == "pkg.a")
    assert edge["deferred"] is True

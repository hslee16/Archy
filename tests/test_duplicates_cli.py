"""The `archy duplicates` command: text, JSON, tiers, flags and co-change."""

from __future__ import annotations

import json as _json
from pathlib import Path

from click.testing import CliRunner
from pydantic import BaseModel

from archy.cli import main
from archy.duplicates import (
    DuplicateGroup,
)
from tests.duplicates_helpers import make_pkg
from tests.git_helpers import git, init_git_repo


def _dup_body(name: str) -> str:
    # A body large enough to clear a small --min-nodes floor.
    return (
        f"def {name}(items):\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item > 0:\n"
        "            total = total + item\n"
        "    return total\n"
    )


def _make_project(root: Path) -> None:
    pkg = make_pkg(root)
    (pkg / "a.py").write_text(_dup_body("alpha"))
    (pkg / "b.py").write_text(_dup_body("beta"))  # same shape, different name


def test_cli_duplicates_text_smoke(tmp_path: Path):
    _make_project(tmp_path)
    result = CliRunner().invoke(main, ["duplicates", str(tmp_path), "--min-nodes", "5"])
    assert result.exit_code == 0, result.output
    assert "pkg.a" in result.output and "pkg.b" in result.output
    # alpha/beta have byte-identical bodies -> the exact (Type-1) tier.
    assert "exact duplicate(s)" in result.output


def test_cli_duplicates_json(tmp_path: Path):
    _make_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    # alpha/beta are cross-module (pkg.a, pkg.b) with a branch -> primary tier.
    assert payload["total"] == 1
    assert payload["variant_total"] == 0
    assert payload["exact_total"] == 1  # byte-identical bodies
    assert payload["note"] is None
    group = payload["duplicates"][0]
    assert group["member_count"] == 2
    assert group["category"] == "duplicate"
    assert group["exact"] is True
    assert {m["module"] for m in group["members"]} == {"pkg.a", "pkg.b"}


def test_cli_duplicates_empty_has_note(tmp_path: Path):
    _make_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5000", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    assert payload["total"] == 0
    assert payload["duplicates"] == []
    assert "lower --min-nodes" in payload["note"]


def _make_variant_project(root: Path) -> None:
    # One class with two shape-equal methods (same-class variant), plus a
    # cross-module real duplicate, so the two tiers are both populated.
    pkg = make_pkg(root)
    # Non-trivial (a call) so `same_class` is the firing signal, not `trivial`.
    (pkg / "shapes.py").write_text(
        "class Point:\n"
        "    def scale_x(self, f):\n"
        "        v = round(self.x * f)\n"
        "        self.x = v + 1\n"
        "        return self.x\n"
        "    def scale_y(self, f):\n"
        "        v = round(self.y * f)\n"
        "        self.y = v + 1\n"
        "        return self.y\n"
    )
    real = (
        "def collect(items):\n"
        "    out = []\n"
        "    for it in items:\n"
        "        if it > 0:\n"
        "            out.append(it + 1)\n"
        "    return out\n"
    )
    (pkg / "a.py").write_text(real)
    (pkg / "b.py").write_text(real.replace("collect", "gather"))


def test_cli_duplicates_two_tiers(tmp_path: Path):
    _make_variant_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    # cross-module collect/gather -> primary; Point.scale_x/scale_y -> variant.
    dup_names = {m["qualified_name"] for g in payload["duplicates"] for m in g["members"]}
    var = payload["variants"]
    assert dup_names == {"collect", "gather"}
    assert len(var) == 1
    assert var[0]["variant_reason"] == "same_class"
    assert {m["qualified_name"] for m in var[0]["members"]} == {
        "Point.scale_x",
        "Point.scale_y",
    }


def test_cli_duplicates_rejects_bad_flags(tmp_path: Path):
    _make_project(tmp_path)
    assert (
        CliRunner().invoke(main, ["duplicates", str(tmp_path), "--min-nodes", "0"]).exit_code != 0
    )
    members = CliRunner().invoke(main, ["duplicates", str(tmp_path), "--members", "1"])
    assert members.exit_code != 0
    assert "--members must be >= 2; got 1" in members.output  # the clean error, not a traceback


def test_cli_duplicates_isinstance_check():
    # Guards the public type name the MCP follow-up (PR2) will import.
    assert issubclass(DuplicateGroup, BaseModel)


def test_cli_duplicates_co_change_demotes_independent_copies(tmp_path: Path):
    # pkg.a and pkg.b hold the same duplicated body but are committed in
    # SEPARATE commits (never together) with enough history to clear the
    # evidence guard -> --co-change demotes them as `independent`.
    _make_project(tmp_path)
    init_git_repo(tmp_path)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    for i in range(6):  # 6 separate edits each, never co-changing
        (tmp_path / "pkg" / "a.py").write_text(_dup_body("alpha") + f"# a{i}\n")
        git(tmp_path, "commit", "-q", "-am", f"a{i}")
        (tmp_path / "pkg" / "b.py").write_text(_dup_body("beta") + f"# b{i}\n")
        git(tmp_path, "commit", "-q", "-am", f"b{i}")

    def primary_total(*flags: str) -> dict:
        result = CliRunner().invoke(
            main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json", *flags]
        )
        assert result.exit_code == 0, result.output
        return _json.loads(result.output)

    on = primary_total("--co-change")
    off = primary_total("--no-co-change")
    # --no-co-change keeps the cross-module pair primary; --co-change demotes it.
    assert off["total"] == 1 and off["variant_total"] == 0
    assert on["total"] == 0 and on["variant_total"] == 1
    assert on["variants"][0]["variant_reason"] == "independent"


def test_cli_duplicates_co_change_on_non_git_is_noop(tmp_path: Path):
    # Default --co-change on a non-git tree is best-effort: no crash, no demotion.
    _make_project(tmp_path)
    result = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "5", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    assert _json.loads(result.output)["total"] == 1  # unchanged from git-free behavior

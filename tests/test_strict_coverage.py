"""A `diff --strict` PASS names only what it evaluated (#1186).

`check` says when a config governs nothing; the ratchet printed "no new cycles,
layer or required-reach violations" over the same config, a pass that could not
have failed. The verdict carries `check`'s coverage facts on every surface.
`passed` and exit codes are unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner, Result

from archy.cli import main
from archy.mcp import create_server
from tests.mcp_helpers import call_tool

_TYPO = """\
layers:
  a: {modules: ["app.aa"]}
  b: {modules: ["app.b"]}
forbid:
  - {from: a, to: b}
"""
_GOVERNING = """\
layers:
  a: {modules: ["app.a"]}
  b: {modules: ["app.b"]}
forbid:
  - {from: b, to: a}
"""
_REQUIRED_ONLY = """\
required:
  - {source: app.a, must_reach: app.b, reason: wired}
"""
_NOT_CHECKED = "layer violations not checked: "


def _project(tmp_path: Path, config: str | None, *, a: str = "import app.b\n", b: str = "") -> Path:
    """`app.a -> app.b` unless told otherwise, with its findings-only baseline."""
    root = tmp_path / "proj"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("")
    (root / "app" / "a.py").write_text(a)
    (root / "app" / "b.py").write_text(b)
    if config is not None:
        (root / "archy.yaml").write_text(config)
    out = root / "base.json"
    result = CliRunner().invoke(main, ["snapshot", str(root), "--findings-only", "--out", str(out)])
    assert result.exit_code == 0, result.output
    return root


def _diff(root: Path, *extra: str) -> Result:
    return CliRunner().invoke(
        main, ["diff", str(root), "--baseline", str(root / "base.json"), "--strict", *extra]
    )


def _verdict_text(result: Result) -> str:
    return result.output[result.output.index("# strict: ") :].rstrip("\n")


def _verdict_json(root: Path) -> dict:
    result = _diff(root, "--format", "json")
    return json.loads(result.output)["strict"]


def _mcp_verdict(root: Path) -> dict:
    """The `strict` object on the wire, as an MCP client receives it."""
    _content, wire = call_tool(
        create_server(),
        "archy_diff",
        {"path": str(root), "baseline": "base.json", "strict": True},
    )
    assert wire is not None
    return wire.get("result", wire)["strict"]


def _carried(root: Path, *, violations: int = 0) -> str:
    return f"0 cycle(s) and {violations} violation(s) carried from {root / 'base.json'}"


def test_a_typo_pattern_pass_says_the_layer_half_was_not_checked(tmp_path: Path):
    # app has 3 modules and 1 internal edge (a -> b). `a` matches nothing, so
    # that edge has one unlayered end: 0 of 1 governed.
    root = _project(tmp_path, _TYPO)

    result = _diff(root)

    assert result.exit_code == 0, result.output
    assert _verdict_text(result) == (
        f"# strict: PASS, no new cycles; {_NOT_CHECKED}archy.yaml governs 0 of 1 internal "
        f"edges, so no forbid rule has an edge to judge; {_carried(root)}\n"
        "layer coverage: 0 of 1 internal edges governed; empty layer(s): a"
    )
    verdict = _verdict_json(root)
    assert verdict["passed"] is True
    assert verdict["layers_not_checked"].startswith(_NOT_CHECKED)
    coverage = verdict["coverage"]
    assert (coverage["edges_governed"], coverage["edges_total"]) == (0, 1)
    assert coverage["empty_layers"] == ["a"]
    assert coverage["governs_no_edges"] is True
    assert coverage["governs_nothing"] is False


def test_a_config_whose_roots_match_nothing_says_so(tmp_path: Path):
    config = _TYPO.replace("app.aa", "other.a").replace('"app.b"', '"other.b"')
    root = _project(tmp_path, config)

    text = _verdict_text(_diff(root))

    assert f"{_NOT_CHECKED}no module in the tree falls under any root archy.yaml names" in text
    assert "no module under any root archy.yaml names; empty layer(s): a, b" in text
    assert _verdict_json(root)["coverage"]["governs_nothing"] is True


def test_no_config_gets_one_plain_clause(tmp_path: Path):
    root = _project(tmp_path, None)

    result = _diff(root)

    assert result.exit_code == 0, result.output
    assert _verdict_text(result) == (
        f"# strict: PASS, no new cycles; layer rules not checked (no archy.yaml); {_carried(root)}"
    )
    verdict = _verdict_json(root)
    assert verdict["coverage"] is None
    assert verdict["layers_not_checked"] == "layer rules not checked (no archy.yaml)"


def test_a_governing_config_still_claims_layer_violations(tmp_path: Path):
    root = _project(tmp_path, _GOVERNING)

    assert _verdict_text(_diff(root)) == (
        f"# strict: PASS, no new cycles or layer violations; {_carried(root)}\n"
        "layer coverage: 1 of 1 internal edges governed"
    )
    assert _verdict_json(root)["layers_not_checked"] is None


def test_required_reach_is_named_only_when_a_required_row_ran(tmp_path: Path):
    root = _project(tmp_path, _GOVERNING + _REQUIRED_ONLY)

    assert "no new cycles, layer or required-reach violations; " in _verdict_text(_diff(root))


def test_a_required_only_config_says_no_forbid_rule_ran(tmp_path: Path):
    root = _project(tmp_path, _REQUIRED_ONLY)

    assert _verdict_text(_diff(root)) == (
        "# strict: PASS, no new cycles or required-reach violations; "
        f"{_NOT_CHECKED}archy.yaml declares no forbid rule; {_carried(root)}"
    )


def test_a_failing_verdict_also_says_what_was_not_checked(tmp_path: Path):
    root = _project(tmp_path, _TYPO)
    (root / "app" / "b.py").write_text("import app.a\n")

    result = _diff(root)

    assert result.exit_code == 1, result.output
    text = _verdict_text(result)
    assert "# strict: FAIL, 1 new finding(s)" in text
    # `b -> a` makes both edges: a is unlayered, so still 0 of 2.
    assert f"\n{_NOT_CHECKED}archy.yaml governs 0 of 2 internal edges" in text
    assert "layer coverage: 0 of 2 internal edges governed; empty layer(s): a" in text


_APP_TO_ORM = """\
layers:
  app: {modules: ["app.**"]}
  orm: {modules: ["sqlalchemy.**"]}
forbid:
  - {from: app, to: orm}
"""
_NO_RULE_CHECKABLE = f"{_NOT_CHECKED}no forbid rule has modules in both its layers"


def test_a_forbid_into_a_layer_nothing_imports_yet_is_not_checked(tmp_path: Path):
    # Before the forbidden import exists `orm` matches no node at all.
    root = _project(tmp_path, _APP_TO_ORM, a="import app.b\n")

    assert _verdict_text(_diff(root)) == (
        f"# strict: PASS, no new cycles; {_NO_RULE_CHECKABLE}; {_carried(root)}\n"
        "layer coverage: 1 of 1 internal edges governed; empty layer(s): orm"
    )
    for verdict in (_verdict_json(root), _mcp_verdict(root)):
        assert verdict["layers_not_checked"] == _NO_RULE_CHECKABLE
        assert verdict["forbid_rules_checkable"] == 0


def test_a_forbid_into_an_external_layer_is_checked_once_it_is_imported(tmp_path: Path):
    root = _project(tmp_path, _APP_TO_ORM, a="import app.b\nimport sqlalchemy\n")

    assert _verdict_text(_diff(root)) == (
        f"# strict: PASS, no new cycles or layer violations; {_carried(root, violations=1)}\n"
        "layer coverage: 1 of 1 internal edges governed; "
        "1 internal-to-external edge(s) also governed"
    )
    for verdict in (_verdict_json(root), _mcp_verdict(root)):
        assert verdict["layers_not_checked"] is None
        assert verdict["forbid_rules_checkable"] == 1


@pytest.mark.parametrize("rule", ["{from: a, to: b}", "{from: b, to: a}"])
def test_a_typo_layer_is_not_covered_by_another_layers_edge(tmp_path: Path, rule: str):
    # `a` is mistyped, on either side of the rule; the governed edge b -> c is
    # one no rule names.
    config = _TYPO.replace("forbid:", '  c: {modules: ["app.c"]}\nforbid:')
    root = _project(tmp_path, config.replace("{from: a, to: b}", rule), b="import app.c\n")
    (root / "app" / "c.py").write_text("")

    verdict = _verdict_json(root)

    assert verdict["coverage"]["edges_governed"] == 1
    assert verdict["layers_not_checked"] == _NO_RULE_CHECKABLE


def test_only_external_edges_governed_is_checked(tmp_path: Path):
    root = _project(tmp_path, _APP_TO_ORM, a="import sqlalchemy\n")

    assert _verdict_text(_diff(root)) == (
        f"# strict: PASS, no new cycles or layer violations; {_carried(root, violations=1)}\n"
        "layer coverage: 0 of 0 internal edges governed; "
        "1 internal-to-external edge(s) also governed"
    )
    # Both surfaces must measure the graph that still has the external node.
    assert _mcp_verdict(root)["coverage"]["external_edges_governed"] == 1
    assert _verdict_json(root)["coverage"]["external_edges_governed"] == 1


def test_a_partly_checkable_rule_set_counts_what_it_skipped(tmp_path: Path):
    # b -> a can be evaluated; a -> orm and b -> orm cannot, as nothing imports sqlalchemy
    # (3 rules, so the count of rules skipped is told apart from the count that ran).
    config = """\
layers:
  a: {modules: ["app.a"]}
  b: {modules: ["app.b"]}
  orm: {modules: ["sqlalchemy.**"]}
forbid:
  - {from: b, to: a}
  - {from: a, to: orm}
  - {from: b, to: orm}
"""
    root = _project(tmp_path, config, a="import app.b\n")

    assert _verdict_text(_diff(root)) == (
        f"# strict: PASS, no new cycles or layer violations; {_carried(root)}\n"
        "layer coverage: 1 of 1 internal edges governed; "
        "empty layer(s): orm; "
        "2 of 3 forbid rule(s) not checked (a layer has no module)"
    )


def test_mcp_strict_payload_carries_the_coverage(tmp_path: Path):
    verdict = _mcp_verdict(_project(tmp_path, _TYPO))

    assert verdict["passed"] is True
    assert verdict["layers_not_checked"].startswith(_NOT_CHECKED)
    assert verdict["coverage"]["edges_governed"] == 0
    assert verdict["coverage"]["empty_layers"] == ["a"]
    assert verdict["coverage"]["governs_nothing"] is False
    assert "no new cycles; " in verdict["reason"]


def test_a_refused_verdict_still_carries_the_coverage(tmp_path: Path):
    root = _project(tmp_path, _GOVERNING.replace("from: b, to: a", "from: a, to: b"))
    (root / "archy.yaml").write_text(_TYPO)

    verdict = _verdict_json(root)

    assert verdict["refused"] is not None
    assert verdict["coverage"]["empty_layers"] == ["a"]

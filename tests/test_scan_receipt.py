"""A baseline says what shaped its graph, and `diff` says when this scan differs (#1184).

The motivating case is `noinit/`: a cycle that runs through a directory with no
`__init__.py`. archy v0.53.3 did not see it and current archy does, so a baseline
from the old release compared today shows a cycle nobody added.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.mcp import create_server
from archy.scan_receipt import GRAPH_SEMANTICS, ScanReceipt, receipt_from_raw, receipt_mismatches
from tests.mcp_helpers import call_tool


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """`pkg.sub.x` and `pkg.sub.y` import each other through a directory with no `__init__.py`."""
    (tmp_path / "pkg" / "sub").mkdir(parents=True)
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "sub" / "x.py").write_text("from pkg.sub import y\n")
    (tmp_path / "pkg" / "sub" / "y.py").write_text("from pkg.sub import x\n")
    return tmp_path


def _exclude_type_checking(project: Path) -> None:
    config = "layers: {}\nforbid: []\nexclude_type_checking_imports: true\n"
    (project / "archy.yaml").write_text(config)


def _run(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == code, result.output
    return result.output


def _baseline(project: Path, *flags: str) -> Path:
    out = project / "base.json"
    _run("snapshot", str(project), *flags, "--out", str(out))
    return out


def _edit_scan(path: Path, scan: object) -> None:
    payload = json.loads(path.read_text())
    payload["scan"] = scan
    path.write_text(json.dumps(payload))


def _diff_json(project: Path, base: Path) -> dict:
    return json.loads(_run("diff", str(project), "--baseline", str(base), "--format", "json"))


@pytest.mark.parametrize("flags", [(), ("--findings-only",)])
def test_a_snapshot_records_the_semantics_and_the_option(project: Path, flags: tuple[str, ...]):
    payload = json.loads(_baseline(project, *flags).read_text())

    assert payload["scan"] == {
        "graph_semantics": GRAPH_SEMANTICS,
        "exclude_type_checking_imports": False,
    }


def test_the_option_from_archy_yaml_is_recorded(project: Path):
    (project / "archy.yaml").write_text(
        "layers: {}\nforbid: []\nexclude_type_checking_imports: true\n"
    )

    payload = json.loads(_baseline(project, "--findings-only").read_text())

    assert payload["scan"]["exclude_type_checking_imports"] is True


def test_the_same_scan_has_nothing_to_say(project: Path):
    base = _baseline(project, "--findings-only")

    assert "baseline scan" not in _run("diff", str(project), "--baseline", str(base))
    assert _diff_json(project, base)["scan_mismatch"] == []


def test_a_baseline_from_other_semantics_says_so_in_text_and_json(project: Path):
    base = _baseline(project, "--findings-only")
    _edit_scan(base, {"graph_semantics": 0, "exclude_type_checking_imports": False})

    text = _run("diff", str(project), "--baseline", str(base))
    [note] = _diff_json(project, base)["scan_mismatch"]

    assert "# baseline scan: the baseline was written with graph semantics 0" in text
    assert f"this archy uses {GRAPH_SEMANTICS}" in note


def test_the_phantom_cycle_arrives_with_its_explanation(project: Path):
    """A baseline from before the resolver saw the cycle: it reads as added, and says why."""
    base = _baseline(project, "--findings-only")
    payload = json.loads(base.read_text())
    payload["cycles"] = []
    payload["scan"] = {"graph_semantics": 0, "exclude_type_checking_imports": False}
    base.write_text(json.dumps(payload))

    report = _diff_json(project, base)

    assert len(report["cycles"]["added"]) == 1, "the fixture needs the phantom cycle"
    assert len(report["scan_mismatch"]) == 1


def test_a_different_option_is_named(project: Path):
    base = _baseline(project, "--findings-only")
    (project / "archy.yaml").write_text(
        "layers: {}\nforbid: []\nexclude_type_checking_imports: true\n"
    )

    [note] = _diff_json(project, base)["scan_mismatch"]

    assert "exclude_type_checking_imports false" in note
    assert "scanned with true" in note


def test_the_mcp_payload_carries_it_on_the_wire(project: Path):
    base = _baseline(project, "--findings-only")
    _edit_scan(base, {"graph_semantics": 0, "exclude_type_checking_imports": False})

    _, structured = call_tool(
        create_server(), "archy_diff", {"path": str(project), "baseline": base.name}
    )

    assert structured is not None
    assert len(structured["result"]["scan_mismatch"]) == 1


@pytest.mark.parametrize("scan", [None, "garbled", {"graph_semantics": "x"}, [1]])
def test_a_baseline_with_no_readable_receipt_is_unknown_not_a_mismatch(project: Path, scan: object):
    base = _baseline(project, "--findings-only")
    payload = json.loads(base.read_text())
    payload.pop("scan")
    if scan is not None:
        payload["scan"] = scan
    base.write_text(json.dumps(payload))

    assert _diff_json(project, base)["scan_mismatch"] == []


def test_receipt_from_raw_refuses_what_is_not_a_receipt():
    assert receipt_from_raw({"graph_semantics": 1, "exclude_type_checking_imports": True}) == (
        ScanReceipt(graph_semantics=1, exclude_type_checking_imports=True)
    )
    assert receipt_from_raw({"graph_semantics": 1}) is None


def test_mismatches_are_independent():
    a = ScanReceipt(graph_semantics=1, exclude_type_checking_imports=False)
    both = ScanReceipt(graph_semantics=2, exclude_type_checking_imports=True)

    assert len(receipt_mismatches(a, both)) == 2
    assert len(receipt_mismatches(a, a.model_copy(update={"graph_semantics": 2}))) == 1
    assert receipt_mismatches(None, both) == ()
    assert receipt_mismatches(a, None) == ()

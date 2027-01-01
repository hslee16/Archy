"""Which stored smell data `diff` can compare, and what comparing costs (#1296).

The `project` fixture and the sources are `tests/test_diff_smells.py`'s.
"""

from __future__ import annotations

import gc
import json
import tracemalloc
from pathlib import Path

import pytest

from archy import smell_diff
from archy.diff import read_snapshot
from archy.mcp import create_server
from archy.smell_compare import (
    DETECTOR_VERSION,
    FINDINGS_ONLY_NO_SMELLS,
    NO_SMELL_DATA,
    OTHER_DETECTOR,
    OTHER_THRESHOLDS,
)
from archy.smell_diff import collect_smells
from tests.mcp_helpers import call_tool
from tests.test_diff_smells import _edit, _invoke, project, wide

__all__ = ["project"]

# What another detector might store: neither the records nor the thresholds have
# today's shape.
FOREIGN = {"records": [{"id": "x"}], "thresholds": ["other"]}
OTHER_VERSIONS = [
    pytest.param({"detector": DETECTOR_VERSION + 1, **FOREIGN}, id="newer-other-shape"),
    pytest.param({"detector": str(DETECTOR_VERSION), **FOREIGN}, id="not-a-number"),
    pytest.param({"records": [], "thresholds": {}}, id="no-version-current-shape"),
    pytest.param({}, id="empty"),
]


def _rewrite_smells(baseline: Path, smells: object) -> None:
    payload = json.loads(baseline.read_text())
    payload["smells"] = smells
    baseline.write_text(json.dumps(payload))


@pytest.mark.parametrize("stored", OTHER_VERSIONS)
def test_another_stored_version_is_not_compared_on_every_surface(project: Path, stored: dict):
    _invoke("snapshot", str(project))
    _rewrite_smells(project / ".archy" / "baseline.json", stored)
    _edit(project)

    smells = json.loads(_invoke("diff", str(project), "--format", "json"))["smells"]
    assert (smells["compared"], smells["not_compared"]) == (False, OTHER_DETECTOR)
    assert (smells["gained"], smells["cleared"]) == ([], [])
    assert f"# smells: not compared, {OTHER_DETECTOR}" in _invoke("diff", str(project))

    _, structured = call_tool(create_server(), "archy_diff", {"path": str(project)})
    assert structured is not None
    smells = structured["result"]["smells"]
    # Over MCP the default snapshot is the one `archy_snapshot` writes (#1963).
    over_mcp = OTHER_DETECTOR.replace("`archy snapshot`", "`archy_snapshot`")
    assert (smells["compared"], smells["not_compared"]) == (False, over_mcp)


@pytest.mark.parametrize("stored", [[], "smells", 1])
def test_smells_that_are_not_an_object_are_still_refused(project: Path, stored: object):
    _invoke("snapshot", str(project))
    baseline = project / ".archy" / "baseline.json"
    _rewrite_smells(baseline, stored)
    with pytest.raises(ValueError, match="smell data does not match a snapshot"):
        read_snapshot(baseline)


def _never_collect(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*args, **kwargs):
        raise AssertionError("smells collected for a baseline that cannot be compared")

    monkeypatch.setattr("archy.smell_diff.collect_smells", never)


UNCOMPARABLE = {
    "findings-only": FINDINGS_ONLY_NO_SMELLS,
    "no-smells": NO_SMELL_DATA,
    "other-detector": OTHER_DETECTOR,
    "other-thresholds": OTHER_THRESHOLDS.format(
        diff="Excess Number of Function Arguments: flagged from 5 parameters now, "
        "flagged from 9 parameters in the baseline"
    ),
}


@pytest.mark.parametrize("surface", ["cli", "mcp"])
@pytest.mark.parametrize("kind", UNCOMPARABLE)
def test_a_baseline_that_cannot_be_compared_costs_no_smell_detection(
    project: Path, monkeypatch: pytest.MonkeyPatch, surface: str, kind: str
):
    baseline = project / "base.json"
    flags = ["--findings-only"] if kind == "findings-only" else []
    _invoke("snapshot", str(project), "--out", str(baseline), *flags)
    if kind == "no-smells":
        _rewrite_smells(baseline, None)
    elif kind == "other-detector":
        _rewrite_smells(baseline, {"detector": DETECTOR_VERSION + 1})
    elif kind == "other-thresholds":
        stored = json.loads(baseline.read_text())["smells"]
        stored["thresholds"]["min_arguments"] = 9
        _rewrite_smells(baseline, stored)
    _never_collect(monkeypatch)
    if surface == "cli":
        out = _invoke("diff", str(project), "--baseline", str(baseline), "--format", "json")
        smells = json.loads(out)["smells"]
    else:
        args = {"path": str(project), "baseline": "base.json"}
        _, structured = call_tool(create_server(), "archy_diff", args)
        assert structured is not None
        smells = structured["result"]["smells"]
    why, _, who = smells["not_compared"].partition("\n")
    assert (smells["compared"], why) == (False, UNCOMPARABLE[kind])
    # Only an MCP answer quoting a command on a committed file says whose step it is.
    assert bool(who) == (surface == "mcp" and "`archy snapshot" in why)
    assert not who or "a CLI step for a person" in who


def test_the_cache_does_not_keep_the_sources_alive(tmp_path: Path):
    # 4 MB of comment around one finding. What is retained after measuring it is the
    # record, far under 1 MB; a cache keyed by the text would hold all 4.
    (tmp_path / "m.py").write_text("# filler line for the cache test\n" * 125_000 + wide("f"))
    smell_diff._source_records.cache_clear()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        inventory = collect_smells(tmp_path)
        gc.collect()
        retained = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    assert [r.finding.function for r in inventory.records] == ["f"]
    assert smell_diff._source_records.cache_info().currsize == 1
    assert retained < 1_000_000

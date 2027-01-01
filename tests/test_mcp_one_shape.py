"""`archy_cycles` and score history answer with one object, in one text block (#1959).

A bare list was no content at all on mcp 1.x when empty, and one block per
element otherwise.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from archy.mcp import create_server
from tests.mcp_helpers import call_tool


def _project(root: Path, modules: dict[str, str]) -> Path:
    (root / "pkg").mkdir(parents=True)
    for name, source in {"__init__": "", **modules}.items():
        (root / "pkg" / f"{name}.py").write_text(source, encoding="utf-8")
    return root


def _only_block(tool: str, args: dict) -> dict:
    content, structured = call_tool(create_server(), tool, args)
    assert len(content) == 1
    payload = json.loads(content[0].text)
    assert structured is not None
    assert structured.get("result", structured) == payload
    return payload


_TWO_CYCLES = {
    "a": "import pkg.b\n",
    "b": "import pkg.a\n",
    "c": "import pkg.d\n",
    "d": "import pkg.c\n",
}


@pytest.mark.parametrize(
    ("modules", "cycles"),
    [({"a": ""}, 0), (_TWO_CYCLES, 2), ({"a": "def (:\n"}, 0)],
    ids=["clean", "two cycles", "unparsed file"],
)
def test_cycles_is_one_object_in_one_block(tmp_path: Path, modules: dict[str, str], cycles: int):
    root = _project(tmp_path, modules)

    payload = _only_block("archy_cycles", {"path": str(root)})

    assert len(payload["cycles"]) == cycles
    # `pkg` itself is a module, so one more than the files written.
    assert payload["modules_scanned"] == len(modules) + 1


def test_cycles_with_the_exclusion_on_counts_the_modules_too(tmp_path: Path):
    root = _project(tmp_path, {"a": ""})

    payload = _only_block("archy_cycles", {"path": str(root), "exclude_type_checking": True})

    assert payload["modules_scanned"] == 2


def test_score_history_is_one_object_when_there_is_none(tmp_path: Path):
    root = _project(tmp_path, {"a": ""})

    payload = _only_block("archy_score", {"path": str(root), "view": "history"})

    assert payload == {"rows": [], "total": 0}


def test_score_history_says_how_many_rows_the_window_left_out(tmp_path: Path):
    root = _project(tmp_path, {"a": ""})
    for _ in range(3):
        call_tool(create_server(), "archy_score", {"path": str(root), "record": True})

    payload = _only_block("archy_score", {"path": str(root), "view": "history", "last_n": 2})

    assert len(payload["rows"]) == 2
    assert payload["total"] == 3

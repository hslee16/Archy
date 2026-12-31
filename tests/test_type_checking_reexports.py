"""A name a package binds at runtime and again under `if TYPE_CHECKING:` (#1829)."""

from __future__ import annotations

from pathlib import Path

import pytest

from archy.graph import build_graph
from archy.mcp_payloads import CheckPayload
from archy.mcp_runs import run_check

RUNTIME = "from app.pkg.real import X\n"
GUARDED = "if TYPE_CHECKING:\n    from app.pkg.stub import X\n"


def _project(root: Path, init: str) -> Path:
    files = {
        "app/__init__.py": "",
        "app/main.py": "from app.pkg import X\n",
        "app/pkg/__init__.py": init,
        "app/pkg/real.py": "X = 1\n",
        "app/pkg/stub.py": "X = 1\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def _imported_by_main(root: Path, init: str) -> set[str]:
    graph = build_graph(_project(root, init))
    return {end for end in graph["app.main"] if end.startswith("app.pkg.")}


ORDERS = {
    "the runtime import first": RUNTIME + GUARDED,
    "the guarded import first": GUARDED + RUNTIME,
    "if and else": GUARDED + "else:\n    " + RUNTIME,
}


@pytest.mark.parametrize("init", ORDERS.values(), ids=ORDERS.keys())
def test_a_reexport_is_the_runtime_imports_whichever_is_written_last(tmp_path: Path, init: str):
    assert _imported_by_main(tmp_path, init) == {"app.pkg.real"}


def test_a_name_only_the_guard_binds_is_still_followed(tmp_path: Path):
    """With no runtime import to prefer, the guarded one is all there is to read."""
    assert _imported_by_main(tmp_path, GUARDED) == {"app.pkg.stub"}


def test_a_required_rule_is_not_met_by_the_guarded_reexport(tmp_path: Path):
    project = _project(tmp_path, RUNTIME + GUARDED)
    (project / "archy.yaml").write_text(
        "layers:\n  app: {modules: [app.**]}\n"
        "required:\n  - {source: app.main, must_reach: app.pkg.stub}\n"
    )
    payload = run_check(project, config_path=None)
    assert isinstance(payload, CheckPayload)
    wire = payload.model_dump()
    assert wire["passed"] is False
    assert [v["module"] for v in wire["required_violations"]] == ["app.main"]

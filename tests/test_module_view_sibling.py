"""`conventions --module` reads an init-less sibling import as the graph does (#1930)."""

from pathlib import Path

import pytest

from archy.conventions import compute_module_view
from archy.graph import build_graph


def _write(root: Path, files: dict[str, str]) -> None:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)


@pytest.mark.parametrize("statement", ["from helper import shared", "import helper"])
def test_the_view_names_the_sibling_both_ways(tmp_path: Path, statement: str) -> None:
    _write(
        tmp_path,
        {
            "app/__init__.py": "",
            "tools/helper.py": "def shared(): pass\n",
            "tools/report.py": f"{statement}\n",
        },
    )
    assert list(build_graph(tmp_path).successors("tools.report")) == ["tools.helper"]

    assert compute_module_view(tmp_path, "tools.report").imports_internal == ("tools.helper",)
    assert compute_module_view(tmp_path, "tools.helper").imported_by == ("tools.report",)

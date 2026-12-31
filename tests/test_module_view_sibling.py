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


@pytest.mark.parametrize(
    "files",
    [
        {"pkg/__init__.py": "def (:\n", "pkg/helpers.py": "", "pkg/x.py": "import helpers\n"},
        {
            "app/__init__.py": "",
            "helpers.py": "def (:\n",
            "tools/helpers.py": "",
            "tools/r.py": "import helpers\n",
        },
    ],
    ids=["unparsed-init", "unparsed-top-level-name"],
)
def test_an_unparsed_file_does_not_invent_a_sibling(tmp_path: Path, files: dict[str, str]) -> None:
    _write(tmp_path, files)
    importer = "pkg.x" if "pkg/x.py" in files else "tools.r"
    sibling = f"{importer.partition('.')[0]}.helpers"
    assert sibling not in build_graph(tmp_path).successors(importer)

    assert compute_module_view(tmp_path, importer).imports_internal == ()

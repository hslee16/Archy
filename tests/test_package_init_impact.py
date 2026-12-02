"""#745: importing a submodule also executes its package initializers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.affected import find_affected
from archy.cli import main
from archy.graph import build_graph
from archy.impact import find_impact
from archy.mcp import create_server
from archy.mcp_runs import run_affected, run_impact
from tests.mcp_helpers import call_tool


@pytest.fixture
def package_init_project(tmp_path: Path) -> Path:
    files = {
        "pkg/__init__.py": "from pkg import registry\n",
        "pkg/registry.py": "X = 1\n",
        "pkg/sub/__init__.py": "",
        "pkg/sub/mod.py": "def f(): return 1\n",
        "tests/__init__.py": "",
        "tests/test_mod.py": "from pkg.sub.mod import f\n",
    }
    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    graph = build_graph(tmp_path)
    assert graph.has_edge("tests.test_mod", "pkg.sub.mod")
    assert graph.has_edge("pkg", "pkg.registry")
    assert not graph.has_edge("tests.test_mod", "pkg")
    assert not graph.has_edge("tests.test_mod", "pkg.registry")
    return tmp_path


@pytest.mark.parametrize("changed", ["pkg/__init__.py", "pkg/registry.py"])
def test_affected_package_init_cli_json(package_init_project: Path, changed: str):
    result = CliRunner().invoke(main, ["affected", str(package_init_project), changed, "-j"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["impacted_tests"] == ["tests.test_mod"]
    assert {"pkg.sub", "pkg.sub.mod"} <= set(payload["impacted_modules"])


@pytest.mark.parametrize("changed", ["pkg/__init__.py", "pkg/registry.py"])
def test_affected_package_init_mcp(package_init_project: Path, changed: str):
    dumped = run_affected(
        package_init_project, files=[Path(changed)], depth=5, test_filter=None
    ).model_dump(mode="json")
    assert dumped["impacted_tests"] == ["tests.test_mod"]
    assert {"pkg.sub", "pkg.sub.mod"} <= set(dumped["impacted_modules"])
    _, wire = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(package_init_project), "files": [changed], "mode": "affected"},
    )
    assert wire is not None
    assert wire["result"]["impacted_tests"] == ["tests.test_mod"]


def test_affected_package_init_depth_counts_implicit_hop(package_init_project: Path):
    project = package_init_project
    graph = build_graph(project)
    # registry <- pkg is written; pkg <- pkg.sub.mod is implicit; the test
    # imports pkg.sub.mod. The test is three hops away, not one or two.
    for depth, expected in [(1, ()), (2, ()), (3, ("tests.test_mod",))]:
        result = find_affected(
            graph, [project / "pkg/registry.py"], project_root=project, depth=depth
        )
        assert result.impacted_tests == expected
        assert "pkg" in result.impacted_modules
    cli = CliRunner().invoke(
        main, ["affected", str(project), "pkg/registry.py", "--depth", "1", "-j"]
    )
    assert cli.exit_code == 0, cli.output
    assert json.loads(cli.output)["impacted_tests"] == []


def test_impact_package_init_chains_and_surfaces(package_init_project: Path):
    project = package_init_project
    graph = build_graph(project)
    result = find_impact(graph, [project / "pkg/registry.py"])
    assert result.impacted == ("pkg", "pkg.sub", "pkg.sub.mod", "tests.test_mod")
    chain = next(c for c in result.chains if c.impacted == "tests.test_mod")
    assert chain.via == ("tests.test_mod", "pkg.sub.mod", "pkg", "pkg.registry")
    assert [h.lines for h in chain.hops] == [(1,), (), (1,)]
    assert [h.implicit for h in chain.hops] == [None, "package_init", None]
    # Augmentation must not leak into the cached/plain graph.
    assert not graph.has_edge("pkg.sub.mod", "pkg")

    args = ["impact", str(project), "--file", "pkg/registry.py"]
    cli = CliRunner().invoke(main, [*args, "--format", "json"])
    assert cli.exit_code == 0, cli.output
    payload = json.loads(cli.output)
    assert payload["impacted"] == ["pkg", "pkg.sub", "pkg.sub.mod", "tests.test_mod"]
    cli_chain = next(c for c in payload["chains"] if c["impacted"] == "tests.test_mod")
    assert cli_chain["hops"][1]["implicit"] == "package_init"
    assert cli_chain["hops"][1]["lines"] == []

    text = CliRunner().invoke(main, args)
    assert text.exit_code == 0, text.output
    assert "pkg.sub.mod -> pkg (implicit: package_init)" in text.output
    assert "pkg.sub.mod imports pkg " not in text.output
    assert "pkg imports pkg.registry  (line: 1)" in text.output

    dumped = run_impact(project, files=[Path("pkg/registry.py")]).model_dump(mode="json")
    assert dumped["impacted"] == ["pkg", "pkg.sub", "pkg.sub.mod", "tests.test_mod"]
    mcp_chain = next(c for c in dumped["chains"] if c["impacted"] == "tests.test_mod")
    assert mcp_chain["hops"][1]["implicit"] == "package_init"
    assert mcp_chain["hops"][1]["lines"] == []
    _, wire = call_tool(
        create_server(),
        "archy_impact",
        {"path": str(project), "files": ["pkg/registry.py"], "mode": "blast"},
    )
    assert wire is not None
    assert wire["result"]["impacted"] == ["pkg", "pkg.sub", "pkg.sub.mod", "tests.test_mod"]
    wire_chain = next(c for c in wire["result"]["chains"] if c["impacted"] == "tests.test_mod")
    assert wire_chain["hops"][1]["implicit"] == "package_init"
    assert wire_chain["hops"][1]["lines"] == []

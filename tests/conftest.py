from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from archy.layers import ForbidRule, LayerConfig, LayerSpec
from tests.import_linter_selection import uses_import_linter
from tests.mcp_selection import uses_mcp_sdk

# Paths the sdist omits (pyproject `[tool.hatch.build.targets.sdist]`, #771). A
# test module that names one of them tests the repository, not the package, so
# from an unpacked sdist it is not collected rather than failing on a missing file.
REPO_ONLY_MARKERS = ("bench", ".github", "docs/research", "AGENTS.md", "CLAUDE.md")


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    if (config.rootpath / "bench").is_dir() or collection_path.suffix != ".py":
        return None
    if not collection_path.name.startswith("test_"):
        return None
    text = collection_path.read_text(encoding="utf-8", errors="replace")
    return any(marker in text for marker in REPO_ONLY_MARKERS)


@pytest.hookimpl(tryfirst=True)  # before `-m` deselects
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    markers: dict[Path, list[pytest.MarkDecorator]] = {}
    for item in items:
        if item.path not in markers:
            markers[item.path] = _ci_markers(item.path)
        for marker in markers[item.path]:
            item.add_marker(marker)


def _ci_markers(path: Path) -> list[pytest.MarkDecorator]:
    """The markers a narrowed CI job selects by (#847, #1887)."""
    picks = [
        (uses_mcp_sdk, pytest.mark.mcp_sdk),
        (uses_import_linter, pytest.mark.import_linter),
    ]
    return [marker for picked, marker in picks if picked(path)]


@pytest.fixture
def overlapping_layers_project(tmp_path: Path) -> Path:
    """A config that parses but cannot assign disjoint layer coverage (#790)."""
    from archy.graph import build_graph
    from archy.layers import LayerConfigError, compute_coverage, load_config

    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("import pkg.b\n")
    (pkg / "b.py").write_text("X = 1\n")
    config_path = tmp_path / "archy.yaml"
    config_path.write_text("layers:\n  hi: {modules: [pkg.**]}\n  lo: {modules: [pkg.b]}\n")
    config = load_config(config_path)
    with pytest.raises(LayerConfigError, match="multiple layers"):
        compute_coverage(build_graph(tmp_path), config)
    return tmp_path


@pytest.fixture(scope="session")
def _git_test_global_config(tmp_path_factory: pytest.TempPathFactory) -> Path:
    config = tmp_path_factory.mktemp("git-config") / "global.gitconfig"
    config.write_text(
        "[user]\n"
        "\tname = Archy Tests\n"
        "\temail = tests@example.invalid\n"
        "[commit]\n"
        "\tgpgsign = false\n"
        "[tag]\n"
        "\tgpgsign = false\n"
        # A commit may start maintenance detached; its lock under `.git` appears and
        # vanishes while a test compares or copies the tree (#1449, #2258).
        "[maintenance]\n"
        "\tauto = false\n"
        "[gc]\n"
        "\tauto = 0\n",
        encoding="utf-8",
    )
    return config


@pytest.fixture(autouse=True)
def _isolate_git_config(
    monkeypatch: pytest.MonkeyPatch,
    _git_test_global_config: Path,
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(_git_test_global_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture(autouse=True)
def _stop_mcp_index_managers() -> Iterator[None]:
    """Stop every IndexManager an MCP tool call started, once the test is over (#699).

    ``archy.mcp_runs_core._MANAGERS`` caches one manager per (project root, config): an
    open sqlite connection plus a watchdog observer. Every tool call on a fresh
    ``tmp_path`` project adds one and nothing stops it, so a full run ended with
    about 2,600 open file descriptors, past the 1023 that ``select.select``
    accepts. ``stop()`` releases all of a manager's descriptors. Looked up through
    ``sys.modules`` so a test that never imports the MCP layer pays nothing.
    """
    yield
    runs = sys.modules.get("archy.mcp_runs_core")
    if runs is None:
        return
    with runs._MANAGERS_LOCK:
        managers = list(runs._MANAGERS.values())
        runs._MANAGERS.clear()
    for manager in managers:
        manager.stop()


@pytest.fixture
def acyclic_project(tmp_path: Path) -> Path:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "a.py").write_text("from pkg.b import thing\n")
    (pkg / "b.py").write_text("")
    return tmp_path


@pytest.fixture
def project_with_caller(acyclic_project: Path) -> Path:
    # Shared by direction='in'/'out' tests: pkg.a imports pkg.b (so pkg.a has
    # a downstream dependency), and pkg.c imports pkg.a (so pkg.a has an
    # upstream caller). Anchoring focus on pkg.a then exercises both halves.
    (acyclic_project / "pkg" / "c.py").write_text("from pkg.a import other\n")
    return acyclic_project


@pytest.fixture
def pkg(tmp_path: Path) -> Path:
    """An empty `pkg/` package rooted at tmp_path. Tests fill in the .py files.

    Most test bodies need only the `pkg` Path; tests that build the graph
    pass `tmp_path` to `build_graph`. A few tests that exercise non-empty
    `__init__.py` re-exports overwrite it with `(pkg / "__init__.py").write_text(...)`.
    """
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("")
    return pkg_dir


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A small fake project with a src layout and a few modules."""
    pkg = tmp_path / "src" / "myapp"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "core.py").write_text("import os\nfrom myapp import utils\n")
    (pkg / "utils.py").write_text("from . import core\nimport requests\n")
    (pkg / "cli.py").write_text("from myapp.core import thing\nfrom .. import escapes\n")
    sub = pkg / "sub"
    sub.mkdir()
    (sub / "__init__.py").write_text("")
    (sub / "leaf.py").write_text("from ..utils import helper\nimport json\n")
    return tmp_path


@pytest.fixture
def core_cli_config() -> LayerConfig:
    return LayerConfig(
        layers=(
            LayerSpec(name="core", patterns=("myapp.core.**",)),
            LayerSpec(name="cli", patterns=("myapp.cli.**",)),
        ),
        forbid=(ForbidRule(from_layer="core", to_layer="cli"),),
    )

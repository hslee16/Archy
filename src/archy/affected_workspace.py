"""Which uv workspace members a change reaches, for a per-package CI matrix (#1180).

When the project's `pyproject.toml` declares `[tool.uv.workspace]`, the members
that own a changed module, a module or test it impacts, or a changed file archy
could not read as a module (a deleted file, a member's `pyproject.toml`) are named
by their project name, the one `uv run --package NAME pytest` takes. A change that
selects the whole suite (`affected.run_all_when_changed`) reaches every member.
Without a workspace the result is returned unchanged.

archy:owns        uv_workspace_members, with_workspace_members
archy:mirrored-by with_workspace_members -> archy.cli_graph, archy.mcp_runs_graph
"""

from __future__ import annotations

import os
from pathlib import Path

import networkx as nx
import tomli

from archy.affected import Affected
from archy.source_files import read_source_text


def uv_workspace_members(root: Path) -> dict[str, Path]:
    """Project name to directory for each member of the workspace at `root`, or `{}`.

    Members are the directories matched by `members` and not by `exclude` that hold a
    `pyproject.toml`; the name is its `[project].name`, else the directory name.
    """
    workspace = _workspace_table(root)
    if workspace is None:
        return {}
    excluded = {
        Path(os.path.realpath(d))
        for pattern in workspace.get("exclude", [])
        for d in root.glob(pattern)
    }
    found: dict[str, Path] = {}
    for pattern in workspace.get("members", []):
        for directory in sorted(root.glob(pattern)):
            resolved = Path(os.path.realpath(directory))
            if resolved in excluded or not (directory / "pyproject.toml").is_file():
                continue
            found[_project_name(directory)] = resolved
    return found


def _workspace_table(root: Path) -> dict | None:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return None
    try:
        data = tomli.loads(read_source_text(pyproject))
    except (OSError, ValueError, RecursionError):
        return None
    table = data.get("tool", {}).get("uv", {}).get("workspace")
    return table if isinstance(table, dict) else None


def _project_name(directory: Path) -> str:
    try:
        data = tomli.loads(read_source_text(directory / "pyproject.toml"))
    except (OSError, ValueError, RecursionError):
        return directory.name
    name = data.get("project", {}).get("name")
    return name if isinstance(name, str) and name else directory.name


def _owner(path: Path, members: dict[str, Path]) -> str | None:
    """The member whose directory is the deepest ancestor of `path`."""
    # Not `resolve()`: before 3.13 it raises RuntimeError on a link loop.
    resolved = Path(os.path.realpath(path))
    containing = [(len(d.parts), name) for name, d in members.items() if resolved.is_relative_to(d)]
    return max(containing)[1] if containing else None


def _touched_paths(result: Affected, graph: nx.DiGraph) -> list[Path]:
    names = (*result.changed, *result.impacted_modules, *result.impacted_tests)
    paths = [Path(graph.nodes[n]["path"]) for n in names if graph.nodes[n].get("path")]
    return [*paths, *(Path(p) for p in (*result.unresolved, *result.deleted))]


def with_workspace_members(result: Affected, graph: nx.DiGraph, root: Path) -> Affected:
    """`result` with `workspace_members` filled in; unchanged when `root` has no workspace."""
    members = uv_workspace_members(root)
    if not members:
        return result
    if result.run_all:
        return result.model_copy(update={"workspace_members": tuple(sorted(members))})
    owners = {_owner(p, members) for p in _touched_paths(result, graph)}
    return result.model_copy(
        update={"workspace_members": tuple(sorted(o for o in owners if o is not None))}
    )

"""The path checks the MCP tool functions share. Keep the SDK out: `mcp_runs` imports this.

archy:mirrored-by _inside_project -> archy.mcp_runs_check, archy.mcp_runs_diff,
                  archy.mcp_runs_graph
"""

from __future__ import annotations

from pathlib import Path

from archy.entrypoints import repo_root


def _inside_project(root: Path, value: str, name: str) -> Path:
    """`value`, anchored on `root`, refused when it leaves the project (links followed).

    The project is the repository holding `root`, so a subdirectory of a monorepo can
    still name a config at the top; outside a repository it is `root` itself.

    Only the MCP surface does this: its caller may be allowed to reach nothing
    but the project, where the CLI runs in the user's own shell. Judged before
    anything is opened or probed, so the answer says nothing about the target.
    """
    target = root / value
    if not _leads_inside(root, target):
        raise ValueError(f"{name} must be a path inside `path` or its repository; got {value!r}.")
    if _is_special_file(target):
        raise ValueError(f"{name} is not a regular file: {value!r}.")
    return target


def _leads_inside(root: Path, target: Path) -> bool:
    """Whether `target` resolves into the project; a path that cannot resolve does not."""
    try:
        return target.resolve().is_relative_to(repo_root(root) or root.resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def _is_special_file(path: Path) -> bool:
    """Something that exists and is neither a file nor a directory, such as a pipe."""
    if not path.exists():
        return False
    return not (path.is_file() or path.is_dir())


def _project_dir(path: str) -> Path:
    """Return `path` when it is an existing directory.

    Same rule as the CLI's `click.Path(exists=True, file_okay=False)`. MCP
    tools take a bare string. `open_index` then does
    `db_path.parent.mkdir(parents=True)`, which creates a typo path and
    `.archy/index.db` and the empty tree scores 1.0 (#552).
    """
    # `Path("")` is `.`: the server's own directory, which the caller did not name
    # and `archy_snapshot` would write a baseline into (#1956).
    if not path.strip():
        raise ValueError("path is empty; pass the project's root directory")
    root = Path(path)
    if root.is_dir():
        return root
    if root.is_file():
        raise ValueError(f"Directory '{path}' is a file.")
    raise ValueError(f"Directory '{path}' does not exist.")

"""Cursor adapter.

Paths:
- global MCP config: ``~/.cursor/mcp.json`` (`mcpServers` object)
- local MCP config:  ``<project>/.cursor/mcp.json``
- instructions:      ``~/.cursor/rules/archy.mdc`` / ``<project>/.cursor/rules/archy.mdc``

Cursor has no permission allowlist, so ``seed_permissions`` is ignored.

archy:owns        CursorAdapter
"""

from __future__ import annotations

from pathlib import Path

from archy.install import paths
from archy.install.base import (
    AgentAdapter,
    FileAction,
    Scope,
    instructions_action,
    scoped_dot_dir,
    windows_dirs,
)
from archy.install.merge import hold_json_mcp, render_json_mcp, strip_json_mcp


class CursorAdapter(AgentAdapter):
    id = "cursor"
    name = "Cursor"
    cli_name = "cursor"

    def _root(self, scope: Scope, project_root: Path | None) -> Path:
        return scoped_dot_dir(scope, project_root, ".cursor")

    def config_paths(self, scope: Scope, project_root: Path | None = None) -> list[Path]:
        return [self._root(scope, project_root) / "mcp.json"]

    def detection_paths(self) -> list[Path]:
        return [paths.home() / ".cursor"]

    def mac_app_bundles(self) -> list[Path]:
        return [
            Path("/Applications/Cursor.app"),
            paths.home() / "Applications" / "Cursor.app",
        ]

    def windows_install_dirs(self) -> list[Path]:
        return windows_dirs(("Programs", "cursor", "Cursor.exe"))

    def plan(
        self,
        scope: Scope,
        *,
        project_root: Path | None = None,
        seed_permissions: bool = True,
        for_uninstall: bool = False,
    ) -> list[FileAction]:
        root = self._root(scope, project_root)
        return [
            FileAction(
                path=root / "mcp.json",
                kind="mcp",
                hold=hold_json_mcp,
                render=render_json_mcp,
                unrender=strip_json_mcp,
            ),
            instructions_action(root / "rules" / "archy.mdc", scope, for_uninstall=for_uninstall),
        ]

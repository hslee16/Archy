"""Claude Code adapter.

The richest adapter: besides the MCP stanza it seeds the `permissions.allow`
allowlist the plugin manifest cannot write (the gap surfaced shipping the
plugin in #104), and it skips the MCP write when the archy Claude plugin is
already installed, to avoid the double-registration that produces duplicated
`mcp__archy__*` / `mcp__plugin_archy_archy__*` tools.

Paths:
- global MCP config: ``~/.claude.json`` (`mcpServers` object)
- local MCP config:  ``<project>/.mcp.json`` (Claude Code's project-scope file)
- permissions:       ``~/.claude/settings.json`` / ``<project>/.claude/settings.json``
- instructions:      ``~/.claude/CLAUDE.md`` / ``<project>/CLAUDE.md``

archy:owns        ClaudeAdapter
"""

from __future__ import annotations

import json
from pathlib import Path

from archy.install import paths
from archy.install.base import (
    AgentAdapter,
    FileAction,
    Scope,
    instructions_action,
    local_root,
    windows_dirs,
)
from archy.install.merge import (
    render_claude_permissions,
    render_json_mcp,
    strip_claude_permissions,
    strip_json_mcp,
)


class ClaudeAdapter(AgentAdapter):
    id = "claude"
    name = "Claude Code"
    cli_name = "claude"

    def config_paths(self, scope: Scope, project_root: Path | None = None) -> list[Path]:
        if scope is Scope.LOCAL:
            return [local_root(project_root) / ".mcp.json"]
        return [paths.home() / ".claude.json"]

    def detection_paths(self) -> list[Path]:
        home = paths.home()
        return [home / ".claude.json", home / ".claude"]

    def mac_app_bundles(self) -> list[Path]:
        return [
            Path("/Applications/Claude.app"),
            paths.home() / "Applications" / "Claude.app",
        ]

    def windows_install_dirs(self) -> list[Path]:
        return windows_dirs(("AnthropicClaude",), ("Programs", "Claude"))

    def _permissions_path(self, scope: Scope, project_root: Path | None) -> Path:
        if scope is Scope.LOCAL:
            return local_root(project_root) / ".claude" / "settings.json"
        return paths.home() / ".claude" / "settings.json"

    def _instructions_path(self, scope: Scope, project_root: Path | None) -> Path:
        if scope is Scope.LOCAL:
            return local_root(project_root) / "CLAUDE.md"
        return paths.home() / ".claude" / "CLAUDE.md"

    def _instructions_action(
        self, scope: Scope, project_root: Path | None, for_uninstall: bool
    ) -> FileAction:
        return instructions_action(
            self._instructions_path(scope, project_root), scope, for_uninstall=for_uninstall
        )

    def plugin_installed(self) -> bool:
        """Heuristic: is the archy Claude plugin already linked into ~/.claude?

        Scans the plugins directory shallowly for a manifest named "archy". If
        the plugin is present it already registers the MCP server and ships the
        skill, so we skip the MCP and instruction writes (but still seed
        permissions, which the plugin cannot). Best-effort: any read error means
        "not installed", since a false negative just risks a redundant stanza
        the user can remove, while a false positive would leave them unwired.
        """
        plugins_dir = paths.home() / ".claude" / "plugins"
        if not plugins_dir.exists():
            return False
        try:
            for manifest in plugins_dir.glob("*/.claude-plugin/plugin.json"):
                try:
                    data = json.loads(manifest.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("name") == "archy":
                        return True
                except (OSError, ValueError, RecursionError):
                    continue
        except OSError:
            return False
        return False

    def plan(
        self,
        scope: Scope,
        *,
        project_root: Path | None = None,
        seed_permissions: bool = True,
        for_uninstall: bool = False,
    ) -> list[FileAction]:
        actions: list[FileAction] = []
        # On install we skip the MCP + instruction writes when the archy plugin
        # already registers them (avoids the #104 double-registration). On
        # uninstall we must include them unconditionally: a prior install done
        # while the plugin was absent may have written a manual stanza, and
        # gating removal on the *current* plugin state is exactly what left
        # those files orphaned and broke install/uninstall symmetry (#169). The
        # strip/remove operations are idempotent no-ops when nothing is there.
        if for_uninstall or not self.plugin_installed():
            actions.append(
                FileAction(
                    path=self.config_paths(scope, project_root)[0],
                    kind="mcp",
                    render=render_json_mcp,
                    unrender=strip_json_mcp,
                )
            )
            actions.append(self._instructions_action(scope, project_root, for_uninstall))
        elif scope is Scope.GLOBAL:
            # The plugin ships the skill, so no block is wanted; still clear one a
            # pre-#560 global install left behind.
            actions.append(self._instructions_action(scope, project_root, for_uninstall))
        if seed_permissions:
            actions.append(
                FileAction(
                    path=self._permissions_path(scope, project_root),
                    kind="permissions",
                    render=render_claude_permissions,
                    unrender=strip_claude_permissions,
                )
            )
        return actions

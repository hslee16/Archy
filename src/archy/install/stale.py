"""Report an installed instruction block that no longer matches this archy (#1259).

`archy install` writes a block into an agent's rules file, and upgrading the
package does not rewrite it, so it can go on naming tools the server has dropped.
This only reads; `archy install` is what rewrites or removes a block.

archy:owns        stale_block_notes
"""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

from archy.install.base import (
    TOOL_NAMES,
    AgentAdapter,
    Scope,
    instruction_blocks,
    is_current_block,
    stamped_version,
)
from archy.install.writer import InstallError

_TOOL = re.compile(r"\barchy_[a-z_]+\b")


class _RulesFile(NamedTuple):
    adapter_id: str
    scope: Scope
    path: Path
    # False where `archy install` leaves this file alone, as for a Claude plugin.
    installed: bool


def stale_block_notes(adapters: Iterable[AgentAdapter], project_root: Path) -> list[str]:
    """One line per rules file, project or home, holding a block unlike the current one."""
    notes: dict[Path, str] = {}
    for found in _rules_files(adapters, project_root):
        note = _note(found, project_root)
        if note is not None:
            notes.setdefault(found.path.resolve(), note)
    return list(notes.values())


def _rules_files(adapters: Iterable[AgentAdapter], project_root: Path) -> Iterator[_RulesFile]:
    for adapter in adapters:
        for scope in (Scope.LOCAL, Scope.GLOBAL):
            written = _instruction_paths(adapter, scope, project_root, for_uninstall=False)
            # The uninstall plan also names files an install would not write.
            for path in _instruction_paths(adapter, scope, project_root, for_uninstall=True):
                yield _RulesFile(adapter.id, scope, path, path in written)


def _instruction_paths(
    adapter: AgentAdapter, scope: Scope, project_root: Path, *, for_uninstall: bool
) -> list[Path]:
    try:
        plan = adapter.plan(
            scope, project_root=project_root, seed_permissions=False, for_uninstall=for_uninstall
        )
    except OSError:
        # A note is extra: an unreadable client directory must not fail the command.
        return []
    return [action.path for action in plan if action.kind == "instructions"]


def _note(found: _RulesFile, project_root: Path) -> str | None:
    try:
        blocks = instruction_blocks(found.path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, InstallError):
        return None
    stale = [body for body in blocks if not is_current_block(body)]
    if not stale:
        return None
    version = stamped_version(stale[0])
    by = f" (written by archy {version})" if version else ""
    gone = sorted({name for body in stale for name in _TOOL.findall(body)} - set(TOOL_NAMES))
    tools = f"; it names tools this server does not have: {', '.join(gone)}" if gone else ""
    fix = _fix(found, project_root, len(blocks))
    return f"note: {found.path}: the archy block is out of date{by}{tools}. {fix}."


def _fix(found: _RulesFile, project_root: Path, blocks: int) -> str:
    if not found.installed:
        return "`archy install` does not rewrite this file, so delete the block"
    command = f"archy install --target {found.adapter_id}"
    # A global install writes no block; it removes the one an older archy left (#560).
    if found.scope is Scope.GLOBAL:
        return f"`{command}` removes it"
    command += f" --location local --project-root {shlex.quote(str(project_root.resolve()))}"
    if blocks > 1:
        return f"The file has {blocks} blocks: delete all but one, then run `{command}`"
    return f"`{command}` rewrites it"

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

from archy import __version__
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
    found_at: dict[Path, list[_RulesFile]] = {}
    for found in _rules_files(adapters, project_root):
        found_at.setdefault(found.path.resolve(), []).append(found)
    notes = (_note(found, project_root) for found in found_at.values())
    return list(filter(None, notes))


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


def _note(found: list[_RulesFile], project_root: Path) -> str | None:
    """The note for one file, given every adapter and scope that names it."""
    path = found[0].path
    text = _read(path)
    if text is None:
        return None
    try:
        blocks = instruction_blocks(text)
    except InstallError as exc:
        return f"note: {path}: the archy block could not be checked: {exc}."
    stale = [body for body in blocks if not is_current_block(body)]
    if not stale:
        return None
    stamps = [stamp for body in stale if (stamp := stamped_version(body))]
    newest = max(stamps, key=_release, default=None)
    if newest and _release(newest) > _release(__version__):
        return (
            f"note: {path}: the archy block was written by archy {newest}, newer than this "
            f"{__version__}. Upgrade archy."
        )
    fix = _fix(found, project_root, blocks=len(blocks), has_bom=text.startswith("\ufeff"))
    return f"note: {path}: the archy block is out of date{_detail(stale, newest)}. {fix}."


def _read(path: Path) -> str | None:
    """The file's text, or None where there is nothing readable to check."""
    # A FIFO at a rules path would block the read for ever.
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _detail(stale: list[str], version: str | None) -> str:
    """Who wrote the stale blocks, and the tools they name that are gone."""
    by = f" (written by archy {version})" if version else ""
    gone = sorted({name for body in stale for name in _TOOL.findall(body)} - set(TOOL_NAMES))
    tools = f"; it names tools this server does not have: {', '.join(gone)}" if gone else ""
    return f"{by}{tools}"


def _release(version: str) -> tuple[int, ...]:
    """The leading numbers of a version, so `0.10.0` sorts above `0.9.0`."""
    numbers = re.match(r"\d+(\.\d+)*", version)
    return tuple(int(part) for part in numbers[0].split(".")) if numbers else ()


def _fix(found: list[_RulesFile], project_root: Path, *, blocks: int, has_bom: bool) -> str:
    if has_bom:
        return "archy will not edit a file with a byte order mark, so delete the block"
    # A global install would remove the block, but also set archy up for every project (#560).
    targets = [f.adapter_id for f in found if f.installed and f.scope is Scope.LOCAL]
    if not targets:
        return "Delete the block"
    target = targets[0] if len(targets) == 1 else "TARGET"
    command = (
        f"archy install --target {target} --location local --no-permissions "
        f"--project-root {shlex.quote(str(project_root.resolve()))}"
    )
    choose = f", with TARGET one of {', '.join(targets)}" if len(targets) > 1 else ""
    runs = f"`{command}`{choose}"
    adds = "it also adds that client's MCP config if missing"
    if blocks > 1:
        return f"The file has {blocks} blocks: delete all but one, then run {runs} ({adds})"
    return f"Delete the block, or rewrite it with {runs} ({adds})"

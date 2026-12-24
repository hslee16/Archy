"""Which Claude allow rules archy added, so uninstall removes no others (#1558).

The record sits next to the settings file. Both actions read the other file as
it is on disk, which is its state before this run: the runner prepares every
change before writing any, and uninstall plans the settings edit ahead of the
record's removal.

archy:owns        permission_actions
"""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path

from archy.install.base import SERVER_KEY, FileAction, delete_file, permission_patterns
from archy.install.merge import (
    denied_archy_permission_patterns,
    render_claude_permissions,
    strip_claude_permissions,
)
from archy.install.writer import DryRunWriteSystem

RECORD_NAME = "archy-permissions.json"

# In every version's tool list, so an install from before the record wrote all of
# them (less any the user denied).
_ALWAYS_SEEDED = frozenset(
    f"mcp__{SERVER_KEY}__{SERVER_KEY}_{tool}"
    for tool in ("score", "cycles", "check", "impact", "snapshot", "diff", "graph", "dsm")
)


def permission_actions(settings: Path) -> list[FileAction]:
    """The allowlist edit and its record. The edit comes first, for uninstall."""
    record = settings.with_name(RECORD_NAME)
    return [
        FileAction(
            path=settings,
            kind="permissions",
            render=render_claude_permissions,
            unrender=partial(_strip_recorded, record),
            added=_without_added,
        ),
        FileAction(
            path=record,
            kind="permissions-record",
            render=partial(_render_record, settings),
            unrender=delete_file,
            hold=_hold_unreadable,
        ),
    ]


def _recorded(text: str) -> list[str] | None:
    """The patterns a record lists, or None when it is not a record.

    Only archy's own server prefix counts, so no edit to the record can make
    uninstall remove another rule.
    """
    try:
        added = json.loads(text)["added"]
    except (ValueError, RecursionError, KeyError, TypeError):
        return None
    if not isinstance(added, list):
        return None
    return [p for p in added if isinstance(p, str) and p.startswith(f"mcp__{SERVER_KEY}__")]


def _allowed(settings_text: str | None) -> list[str]:
    """``permissions.allow``, or nothing where the file has no such list."""
    try:
        allow = json.loads(settings_text or "")["permissions"]["allow"]
    except (ValueError, RecursionError, KeyError, TypeError):
        return []
    return [p for p in allow if isinstance(p, str)] if isinstance(allow, list) else []


def _from_before_records(allow: list[str], denied: set[str]) -> list[str]:
    """What an install with no record added: all archy's rules, if it ran at all."""
    seeded = _ALWAYS_SEEDED - denied
    if not seeded or not seeded <= set(allow):
        return []
    return [p for p in permission_patterns() if p in allow]


def _render_record(settings: Path, existing: str | None) -> str:
    """Earlier additions still in place, plus the ones this install makes."""
    text = DryRunWriteSystem().read_text(settings)
    allow = _allowed(text)
    denied = set(denied_archy_permission_patterns(text))
    if existing is None:
        earlier = _from_before_records(allow, denied)
    else:
        earlier = [p for p in _recorded(existing) or [] if p in allow]
    new = [p for p in permission_patterns() if p not in allow and p not in denied]
    return json.dumps({"added": list(dict.fromkeys([*earlier, *new]))}, indent=2) + "\n"


def _strip_recorded(record: Path, existing: str | None) -> str:
    """Remove the recorded rules; all of archy's if there is no record, none if it is bad."""
    text = DryRunWriteSystem().read_text(record)
    owned = None if text is None else frozenset(_recorded(text) or [])
    return strip_claude_permissions(existing, owned)


def _hold_unreadable(existing: str, uninstalling: bool) -> str | None:
    if not uninstalling or _recorded(existing) is not None:
        return None
    return (
        "not a permission record archy can read, so no allow rule was removed; delete "
        f"the mcp__{SERVER_KEY}__ rules you do not want and this file by hand"
    )


def _without_added(existing: str | None, rendered: str) -> str:
    """``rendered`` without the allow rules that ``existing`` lacks."""
    new = frozenset(_allowed(rendered)) - frozenset(_allowed(existing))
    return strip_claude_permissions(rendered, new)

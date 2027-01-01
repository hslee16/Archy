"""Which Claude allow rules archy added, so uninstall removes no others (#1558).

The record sits next to the settings file. Both actions read the other file as
it is on disk, which is its state before this run: the runner prepares every
change before writing any, and uninstall plans the settings edit ahead of the
record's removal.

archy:owns        permission_actions
"""

from __future__ import annotations

import json
import os
from functools import partial
from pathlib import Path

from archy.install.base import (
    SERVER_KEY,
    FileAction,
    delete_file,
    permission_patterns,
    seeded_patterns,
)
from archy.install.merge import (
    denied_archy_permission_patterns,
    render_claude_permissions,
    strip_claude_permissions,
)
from archy.install.writer import DryRunWriteSystem

RECORD_NAME = "archy-permissions.json"

# What every version has seeded, so an install with no record wrote all of them
# (less any the user denied). `snapshot` is not one: install no longer adds it
# (#1961), and a newer install that lost its record must still be recognised.
_ALWAYS_SEEDED = frozenset(
    f"mcp__{SERVER_KEY}__{SERVER_KEY}_{tool}"
    for tool in ("score", "cycles", "check", "impact", "diff", "graph", "dsm")
)


def permission_actions(settings: Path) -> list[FileAction]:
    """The allowlist edit and its record. The edit comes first, for uninstall.

    A record archy cannot use gets no action, so it is never read through,
    written or deleted, and uninstall then removes no allow rule.
    """
    record = settings.with_name(RECORD_NAME)
    usable = _usable(record)
    edit = FileAction(
        path=settings,
        kind="permissions",
        render=partial(_render_settings, record) if usable else render_claude_permissions,
        unrender=partial(_strip_added, record) if usable else _keep,
        added=_without_added,
        warning=None if usable else _unusable_warning(record),
    )
    if not usable:
        return [edit]
    return [
        edit,
        FileAction(
            path=record,
            kind="permissions-record",
            render=partial(_render_record, settings),
            unrender=delete_file,
        ),
    ]


def _usable(record: Path) -> bool:
    """Whether ``record`` is absent, or a plain file holding a record.

    A link is refused whatever it points at: writing or deleting through one
    would change a file elsewhere.
    """
    # `os.path` answers False where `Path` raises before Python 3.14.
    if os.path.islink(record):
        return False
    if not os.path.lexists(record):
        return True
    if not os.path.isfile(record):
        return False
    try:
        return _recorded(record.read_text(encoding="utf-8")) is not None
    except (OSError, UnicodeDecodeError):
        return False


def _unusable_warning(record: Path) -> str:
    return (
        f"{record}: not a permission record archy can use, so it was left as it is; "
        "rules added now are not recorded and uninstall removes none. Delete the file, "
        f"and any mcp__{SERVER_KEY}__ rules you do not want, by hand"
    )


def _recorded(text: str) -> list[str] | None:
    """The patterns a record lists, or None when it is not a record.

    Only archy's own server prefix counts, so no edit to the record can make
    uninstall remove another rule.
    """
    try:
        loaded = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(loaded, dict) or set(loaded) != {"added"}:
        return None
    added = loaded["added"]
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


def _from_before_records(settings_text: str | None) -> list[str]:
    """What an install with no record added: all archy's rules, if it ran at all."""
    allow = _allowed(settings_text)
    seeded = _ALWAYS_SEEDED - set(denied_archy_permission_patterns(settings_text))
    if not seeded or not seeded <= set(allow):
        return []
    return [p for p in permission_patterns() if p in allow]


def _retired(record_text: str | None, settings_text: str | None) -> frozenset[str]:
    """Rules an earlier install added that this one would not: take them out (#1961).

    A rule the user added is in no record, so it stays.
    """
    if record_text is None:
        added = _from_before_records(settings_text)
    else:
        added = _recorded(record_text) or []
    return frozenset(added) - frozenset(seeded_patterns())


def _render_settings(record: Path, existing: str | None) -> str:
    return render_claude_permissions(
        existing, _retired(DryRunWriteSystem().read_text(record), existing)
    )


def _render_record(settings: Path, existing: str | None) -> str:
    """Earlier additions still in place, plus the ones this install makes."""
    text = DryRunWriteSystem().read_text(settings)
    allow = _allowed(text)
    denied = set(denied_archy_permission_patterns(text))
    if existing is None:
        earlier = _from_before_records(text)
    else:
        earlier = [p for p in _recorded(existing) or [] if p in allow]
    retired = _retired(existing, text)
    earlier = [p for p in earlier if p not in retired]
    new = [p for p in seeded_patterns() if p not in allow and p not in denied]
    return json.dumps({"added": list(dict.fromkeys([*earlier, *new]))}, indent=2) + "\n"


def _strip_added(record: Path, existing: str | None) -> str:
    """Remove the rules install added: those recorded, or an older install's."""
    text = DryRunWriteSystem().read_text(record)
    added = _from_before_records(existing) if text is None else _recorded(text) or []
    return strip_claude_permissions(existing, frozenset(added))


def _keep(existing: str | None) -> str:
    return existing or ""


def _without_added(existing: str | None, rendered: str) -> str:
    """``rendered`` without the allow rules that ``existing`` lacks."""
    new = frozenset(_allowed(rendered)) - frozenset(_allowed(existing))
    return strip_claude_permissions(rendered, new)

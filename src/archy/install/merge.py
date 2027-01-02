"""Pure render functions that merge archy's stanza into an existing config.

Every function here takes the *current* file content (``None`` when the file
does not exist) and returns the new content as a string. They never touch the
filesystem, so they are what snapshot tests freeze (layer 2) and contract tests
parse back (layer 4). The cardinal rule from the testing spec: no hand-coded
JSON/TOML strings, always parse-then-reserialize, so a user's unrelated config
survives and a second run is a byte-for-byte no-op (idempotency). TOML is the
exception: reserializing drops every comment, so archy's table is edited as text
and the result parsed to confirm it (#1251).

archy:owns        denied_archy_permission_patterns, hold_continue_yaml, hold_json_mcp,
                  hold_opencode_mcp, hold_toml_mcp, mcp_entry_command, nothing_left,
                  render_claude_permissions, render_continue_yaml, render_copilot_mcp,
                  render_json_mcp, render_opencode_mcp, render_toml_mcp,
                  strip_claude_permissions, strip_json_mcp, strip_opencode_mcp,
                  strip_toml_mcp
archy:mirrored-by denied_archy_permission_patterns -> archy.install.permission_record,
                  archy.install.runner, hold_json_mcp -> archy.install.adapters.claude,
                  archy.install.adapters.copilot, archy.install.adapters.cursor,
                  archy.install.adapters.gemini,
                  render_json_mcp -> archy.install.adapters.claude,
                  archy.install.adapters.cursor, archy.install.adapters.gemini,
                  strip_json_mcp -> archy.install.adapters.claude,
                  archy.install.adapters.copilot, archy.install.adapters.cursor,
                  archy.install.adapters.gemini
"""

from __future__ import annotations

import json
import re
from typing import cast

import tomli
import tomli_w
import yaml

from archy.install.base import (
    MCP_ARGS,
    MCP_COMMAND,
    SERVER_KEY,
    permission_patterns,
    seeded_patterns,
)
from archy.install.writer import InstallError

JsonObj = dict[str, object]

# Each TOML string form, else a `#`. Scanned left to right over a valid document, a
# `#` inside a string is consumed with it, so a captured one starts a comment.
_TOML_STRING_OR_HASH = re.compile(
    r'"""(?:\\.|[^\\])*?"""(?!")'
    r"|'''.*?'''(?!')"
    r'|"(?:\\.|[^"\\\n])*"'
    r"|'[^'\n]*'"
    r"|(#)",
    re.DOTALL,
)

# The header of archy's TOML table, or of one of its sub-tables.
_TOML_ARCHY_HEADER = re.compile(rf"""\s*\[\s*mcp_servers\s*\.\s*(["']?){SERVER_KEY}\1\s*[\].]""")


def _mcp_entry() -> JsonObj:
    """The `{command, args}` stanza, fresh dict each call so callers can mutate."""
    return {"command": MCP_COMMAND, "args": list(MCP_ARGS)}


def _copilot_entry() -> JsonObj:
    """Copilot CLI's stanza: the shared one plus ``type`` and ``tools``."""
    return {"type": "local", **_mcp_entry(), "tools": ["*"]}


def _opencode_entry() -> JsonObj:
    """opencode's stanza, whose ``command`` is the whole argument list."""
    return {"type": "local", "command": [MCP_COMMAND, *MCP_ARGS], "enabled": True}


def _custom_entry_reason(obj: JsonObj, table_key: str, uninstalling: bool) -> str | None:
    """Why the `archy` server under ``table_key`` is the user's to keep (#1558).

    It is when it equals no stanza archy has ever written there. The command and
    arguments have not changed since the first installer, so today's stanzas are
    also every older one. A file reached by two clients can hold either of the
    two `mcpServers` shapes.
    """
    table = obj.get(table_key)
    if not isinstance(table, dict):
        return None
    entry = cast(JsonObj, table).get(SERVER_KEY)
    own = [_opencode_entry()] if table_key == "mcp" else [_mcp_entry(), _copilot_entry()]
    if entry is None or _without_noise(entry) in own:
        return None
    return f"{table_key}.{SERVER_KEY} differs from what archy writes, {_left(uninstalling)}"


def _without_noise(entry: object) -> object:
    """``entry`` less what `claude mcp add` writes that changes nothing."""
    if not isinstance(entry, dict):
        return entry
    noise = (("type", "stdio"), ("env", {}))
    return {k: v for k, v in entry.items() if (k, v) not in noise}


def _left(uninstalling: bool) -> str:
    """What archy did with something of the user's, and what they can do."""
    advice = (
        "left it in place; delete it by hand if you no longer want it"
        if uninstalling
        else "left it as it is; pass --force to replace it"
    )
    return f"so archy {advice}"


def hold_continue_yaml(existing: str, uninstalling: bool) -> str | None:
    """Why Continue's `archy.yaml`, edited since archy wrote it, is left alone.

    archy has only ever written one text there, so any other is the user's.
    """
    if existing.strip() in ("", render_continue_yaml(None).strip()):
        return None
    return f"this file differs from what archy writes, {_left(uninstalling)}"


def hold_json_mcp(existing: str, uninstalling: bool, *, jsonc: bool = False) -> str | None:
    """:func:`_custom_entry_reason` for a `mcpServers` config."""
    obj = _load_json_obj(
        existing, jsonc_key="mcpServers" if jsonc else None, uninstalling=uninstalling
    )
    return _custom_entry_reason(obj, "mcpServers", uninstalling)


def hold_opencode_mcp(existing: str, uninstalling: bool) -> str | None:
    """:func:`_custom_entry_reason` for `opencode.json`."""
    obj = _load_json_obj(existing, jsonc_key="mcp", uninstalling=uninstalling)
    return _custom_entry_reason(obj, "mcp", uninstalling)


def hold_toml_mcp(existing: str, uninstalling: bool) -> str | None:
    """:func:`_custom_entry_reason` for Codex's `config.toml`."""
    return _custom_entry_reason(_load_toml_obj(existing), "mcp_servers", uninstalling)


def _parsed(text: str, suffix: str) -> object:
    """A client file as data, by the format its name gives. Garbage is no data."""
    loaders = {".toml": tomli.loads, ".yaml": yaml.safe_load}
    try:
        return loaders.get(suffix, json.loads)(text)
    except (ValueError, RecursionError, yaml.YAMLError):
        return None


def _as_obj(value: object) -> JsonObj:
    return cast(JsonObj, value) if isinstance(value, dict) else {}


def _archy_entry(document: object) -> object:
    """The `archy` server in any of the shapes the clients keep it in."""
    for table_key in ("mcpServers", "mcp", "mcp_servers"):
        table = _as_obj(document).get(table_key)
        if isinstance(table, list):
            # Continue: a list of named servers, in a file that is archy's alone,
            # so a server the user renamed is still the one.
            named = [s for s in table if _as_obj(s).get("name") == SERVER_KEY]
            return next(iter(named or table), None)
        if SERVER_KEY in _as_obj(table):
            return _as_obj(table)[SERVER_KEY]
    return None


def mcp_entry_command(text: str | None, suffix: str) -> str | None:
    """The program a client file's `archy` server entry runs, or None.

    Read from the file as install leaves it, so it answers for an entry archy
    wrote and for one of the user's that it kept (#1883). opencode keeps the
    program as the first item of a list.
    """
    command = _as_obj(_archy_entry(_parsed(text or "", suffix))).get("command")
    if isinstance(command, list):
        command = command[0] if command else None
    return command if isinstance(command, str) else None


_FIRST_INDENT = re.compile(r"\n([ \t]+)\S")


def _dump_json(obj: JsonObj, like: str | None = None) -> str:
    """``obj`` as JSON, laid out as ``like`` is when that is a file to edit.

    No sort_keys: a round-trip must preserve the user's existing key order
    rather than reshuffle their config. ensure_ascii=False: the default rewrites
    every non-ASCII character as a \\uXXXX escape, so archy install would churn
    lines it does not own (#538).

    A new file gets two spaces and a trailing newline. An existing one keeps its
    indent and whether it ends in a newline, so a checked-in config is not a
    whole-file diff after an install or an uninstall (#1885). A file with no
    indented line (one line, say) has no indent to copy and gets two spaces.
    """
    if like is None or not like.strip():
        return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    end = "\n" if like.endswith("\n") else ""
    indent = _FIRST_INDENT.search(like)
    return json.dumps(obj, indent=indent[1] if indent else 2, ensure_ascii=False) + end


# Consume strings whole so a URL or an escaped quote cannot start a comment.
_JSON_STRING = r'"(?:\\.|[^"\\])*"'
_STRING_OR_COMMENT = re.compile(_JSON_STRING + r"|//[^\r\n]*|/\*.*?\*/", re.DOTALL)
_STRING_OR_TRAILING_COMMA = re.compile(_JSON_STRING + r'|(?<=[0-9"el}\]])\s*,(?=\s*[}\]])')


def _commented_object(text: str) -> bool:
    """Recognise JSONC for a refusal only. Never write the stripped version."""
    stripped = _STRING_OR_COMMENT.sub(lambda m: " " if m[0].startswith("/") else m[0], text)
    if stripped == text:
        return False
    # Only a value can precede a trailing comma. An empty object with a comma is malformed.
    stripped = _STRING_OR_TRAILING_COMMA.sub(
        lambda m: m[0] if m[0].startswith('"') else "", stripped
    )
    try:
        return isinstance(json.loads(stripped), dict)
    except (ValueError, RecursionError):
        return False


def _comment_refusal(key: str, uninstalling: bool) -> InstallError:
    reason = "this file has comments and archy will not rewrite it. "
    if uninstalling:
        instructions = "AGENTS.md" if key == "mcp" else "GEMINI.md"
        return InstallError(
            reason
            + f"To uninstall, remove {key}.{SERVER_KEY} by hand if present. "
            + f"Check {instructions} for an archy instruction block left behind."
        )
    entry = _opencode_entry() if key == "mcp" else _mcp_entry()
    snippet = _dump_json({key: {SERVER_KEY: entry}}).rstrip()
    advice = f"Merge this by hand (paste only the {SERVER_KEY} entry if {key} exists)."
    return InstallError(f"{reason}{advice}\n{snippet}")


def _json_error(
    text: str, exc: Exception, jsonc_key: str | None, uninstalling: bool
) -> InstallError:
    if jsonc_key and _commented_object(text):
        return _comment_refusal(jsonc_key, uninstalling)
    return InstallError(f"JSON decode error: {exc}")


def _load_json_obj(
    existing: str | None, *, jsonc_key: str | None = None, uninstalling: bool = False
) -> JsonObj:
    if not existing or not existing.strip():
        return {}
    try:
        loaded = json.loads(existing)
    except (ValueError, RecursionError) as exc:
        raise _json_error(existing, exc, jsonc_key, uninstalling) from exc
    if not isinstance(loaded, dict):
        raise InstallError("expected a JSON object at the top level")
    return cast(JsonObj, loaded)


def _load_toml_obj(existing: str | None) -> JsonObj:
    """Parse a TOML document to a dict (empty when the file is absent/blank)."""
    if not existing or not existing.strip():
        return {}
    try:
        return cast(JsonObj, tomli.loads(existing))
    except (ValueError, RecursionError) as exc:  # TOMLDecodeError is a ValueError
        raise InstallError(f"TOML decode error: {exc}") from exc


def _ensure_dict(obj: JsonObj, key: str) -> JsonObj:
    """Return ``obj[key]`` as a dict, creating it only when the key is absent.

    Mutates ``obj`` in place, so the caller's reference stays valid. Used to
    walk-or-create the nested config tables every JSON merge below shares. A
    key present with a non-dict value (e.g. ``mcpServers`` set to a string) is a
    malformed config: we raise rather than silently overwrite it, so the user
    keeps their data and gets an actionable error instead of silent loss (#169).
    JSON ``null`` is treated as absent and (re)created.
    """
    sub = obj.get(key)
    if sub is None:
        sub = {}
        obj[key] = sub
    elif not isinstance(sub, dict):
        raise InstallError(
            f"invalid config: {key!r} must be an object/table, "
            f"found {type(sub).__name__}; fix or remove it before installing."
        )
    return cast(JsonObj, sub)


def render_json_mcp(
    existing: str | None, *, servers_key: str = "mcpServers", jsonc: bool = False
) -> str:
    """Merge `<servers_key>.archy = {command, args}` into a JSON config.

    Covers Claude (`~/.claude.json`), Cursor (`mcp.json`), opencode
    (`opencode.json`), and Continue, which all key MCP servers off the same
    object shape (`mcpServers` for most; opencode overrides via ``servers_key``).
    """
    obj = _load_json_obj(existing, jsonc_key=servers_key if jsonc else None)
    _ensure_dict(obj, servers_key)[SERVER_KEY] = _mcp_entry()
    return _dump_json(obj, existing)


def render_copilot_mcp(existing: str | None) -> str:
    """Copilot CLI's `mcpServers.archy` stanza: the shared one plus ``type`` and ``tools``.

    Its docs show every local server as ``{type: "local", command, args, tools: ["*"]}``.
    """
    obj = _load_json_obj(existing)
    _ensure_dict(obj, "mcpServers")[SERVER_KEY] = _copilot_entry()
    return _dump_json(obj, existing)


def render_opencode_mcp(existing: str | None) -> str:
    """opencode's `mcp.archy` stanza uses ``type`` + ``command`` (list) + enabled.

    opencode does not use the `mcpServers` shape; its schema is
    ``mcp.<name> = {type: "local", command: [...], enabled: true}``.
    """
    obj = _load_json_obj(existing, jsonc_key="mcp")
    _ensure_dict(obj, "mcp")[SERVER_KEY] = _opencode_entry()
    return _dump_json(obj, existing)


def render_continue_yaml(existing: str | None) -> str:
    """Continue's native MCP block file (YAML).

    Continue reads each MCP server from its own standalone file under
    ``.continue/mcpServers/``. The documented native format is a YAML block with
    top-level ``name`` / ``version`` / ``schema`` and an ``mcpServers`` array; a
    JSON copy from another tool is only loosely "compatible", so we emit the
    fully specified YAML shape. This is a dedicated archy file we own outright,
    so ``existing`` is ignored and overwriting is inherently idempotent.
    """
    doc = {
        "name": SERVER_KEY,
        "version": "0.0.1",
        "schema": "v1",
        "mcpServers": [
            {
                "name": SERVER_KEY,
                "type": "stdio",
                "command": MCP_COMMAND,
                "args": list(MCP_ARGS),
            }
        ],
    }
    return yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)


def denied_archy_permission_patterns(existing: str | None) -> list[str]:
    """Return archy tool patterns the user already listed in ``permissions.deny``.

    Used by :func:`render_claude_permissions` to keep those tools out of
    ``allow``, and by the installer to surface a note when a tool was skipped
    because of an existing deny (#542).

    Exact per-tool patterns match as before. Claude also accepts a server-wide
    deny (``mcp__archy`` or the wildcard ``mcp__archy__*``); those cover every
    archy tool (#798).
    """
    obj = _load_json_obj(existing)
    permissions = obj.get("permissions")
    if not isinstance(permissions, dict):
        return []
    deny = cast(JsonObj, permissions).get("deny")
    if not isinstance(deny, list):
        return []
    deny_set = {p for p in deny if isinstance(p, str)}
    patterns = permission_patterns()
    server_wide = {f"mcp__{SERVER_KEY}", f"mcp__{SERVER_KEY}__*"}
    if deny_set & server_wide:
        return list(patterns)
    return [p for p in patterns if p in deny_set]


def _ensure_allow_list(obj: JsonObj) -> list[object]:
    """``permissions.allow`` in `obj`, added when missing."""
    perms = _ensure_dict(obj, "permissions")
    allow = perms.get("allow")
    if allow is None:
        allow = []
        perms["allow"] = allow
    elif not isinstance(allow, list):
        # A non-list `allow` is malformed (Claude documents it as an array).
        # Normalizing it to [] would silently drop the user's value and, worse,
        # leave uninstall unable to restore it (the strip path only edits a
        # list), breaking the round-trip. Fail fast instead (#169).
        raise InstallError(
            f"invalid config: permissions.allow must be a list, "
            f"found {type(allow).__name__}; fix or remove it before installing."
        )
    return cast(list[object], allow)


def render_claude_permissions(existing: str | None, retired: frozenset[str] = frozenset()) -> str:
    """Merge archy's tool patterns into Claude's `permissions.allow` array.

    Order-preserving and de-duplicating: existing entries keep their position,
    and only archy patterns not already present are appended. Patterns the user
    already listed in ``permissions.deny`` are left out of ``allow`` so install
    does not override an explicit deny (#542). The plugin manifest cannot seed
    this (Claude Code plugin constraint), which is the gap this closes.
    """
    obj = _load_json_obj(existing)
    allow_list = _ensure_allow_list(obj)
    if retired:
        allow_list[:] = [p for p in allow_list if not isinstance(p, str) or p not in retired]
    have = {p for p in allow_list if isinstance(p, str)}
    denied = set(denied_archy_permission_patterns(existing))
    for pattern in seeded_patterns():
        if pattern in denied:
            continue
        if pattern not in have:
            allow_list.append(pattern)
            have.add(pattern)
    return _dump_json(obj, existing)


def _cut_toml_tables(lines: list[str]) -> tuple[list[str], int | None]:
    """Drop archy's tables from TOML ``lines``, keeping every comment line.

    Blank lines after a table's last setting stay too: they space what follows.

    Returns:
        The kept lines, and the index among them where the first table sat
        (``None`` when there was none).
    """
    kept: list[str] = []
    held: list[str] = []  # blank and comment lines met inside an archy table
    at: int | None = None
    inside = False
    for line in lines:
        text = line.strip()
        if text.startswith("["):
            inside = _TOML_ARCHY_HEADER.match(line) is not None
            if not inside:
                kept += held
                held = []
            elif at is None:
                at = len(kept)
        if not inside:
            kept.append(line)
        elif text[:1] in ("", "#"):
            held.append(line)
        else:
            held = list(filter(str.strip, held))
    return kept + held, at


def _spare_blank_before(lines: list[str], at: int) -> bool:
    """Whether the blank line before ``at`` only set off the table that was there."""
    gap_before = at > 0 and not lines[at - 1].strip()
    text_after = "".join(lines[at : at + 1]).strip()
    return gap_before and not text_after


def _splice_toml(existing: str, entry: str) -> str:
    """``existing`` with archy's tables replaced by ``entry`` (``""`` removes them)."""
    lines = existing.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    kept, at = _cut_toml_tables(lines)
    if at is None:
        at = len(kept)
        if entry and kept:
            entry = "\n" + entry
    elif not entry and _spare_blank_before(kept, at):
        # Appending the table put that line there.
        at -= 1
        del kept[at]
    return "".join([*kept[:at], entry, *kept[at:]])


def _without_empty_servers(data: JsonObj) -> JsonObj:
    return {k: v for k, v in data.items() if (k, v) != ("mcp_servers", {})}


def _comparable(value: object) -> object:
    """``value`` with each float as its text, so that a `nan` equals itself."""
    if isinstance(value, dict):
        return {k: _comparable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_comparable(v) for v in value]
    return repr(value) if isinstance(value, float) else value


def _parses_to(text: str, data: JsonObj) -> bool:
    """Whether ``text`` is TOML for ``data``; an empty `mcp_servers` counts as absent."""
    try:
        parsed = tomli.loads(text)
    except tomli.TOMLDecodeError:
        return False
    return _comparable(_without_empty_servers(parsed)) == _comparable(_without_empty_servers(data))


def _has_comment(toml: str) -> bool:
    """Whether a valid TOML document has a comment; a `#` in a string is not one."""
    return any(match.group(1) for match in _TOML_STRING_OR_HASH.finditer(toml))


def _edit_toml(existing: str, data: JsonObj, entry: str) -> str:
    """New TOML text for ``data``, keeping the comments in ``existing`` (#1251).

    There is no text to edit when `mcp_servers` is an inline table, which no
    `[mcp_servers.archy]` table may extend, or when the archy entry is inline or
    dotted keys. The file is then reserialized if it has no comment to lose, and
    refused if it has one.

    Raises:
        InstallError: only reserializing would work, and ``existing`` has a comment.
    """
    edited = _splice_toml(existing, entry)
    if _parses_to(edited, data):
        return edited
    if _has_comment(existing):
        raise InstallError(
            f"cannot edit mcp_servers.{SERVER_KEY} here without losing this file's comments. "
            "If mcp_servers is written inline (mcp_servers = { ... }), delete that line and "
            "add one [mcp_servers.<name>] table per server at the end of the file. If only "
            f"the {SERVER_KEY} entry is inline or in dotted keys, delete it (a "
            f"[mcp_servers.{SERVER_KEY}] table at the end of the file works instead). "
            "Then re-run"
        )
    return tomli_w.dumps(data)


def render_toml_mcp(existing: str | None) -> str:
    """Merge `[mcp_servers.archy]` into Codex's `config.toml`.

    Codex keys MCP servers under the snake_case `mcp_servers` table. A file that
    already holds the entry is returned as it is.
    """
    data = _load_toml_obj(existing)
    servers = _ensure_dict(data, "mcp_servers")
    if existing is not None and servers.get(SERVER_KEY) == _mcp_entry():
        return existing
    servers[SERVER_KEY] = _mcp_entry()
    entry = tomli_w.dumps({"mcp_servers": {SERVER_KEY: _mcp_entry()}})
    return _edit_toml(existing or "", data, entry)


# --- inverse operations (uninstall) ---------------------------------------
# Each strip_* is the inverse of the matching render_* above: it removes only
# archy's contribution. A config holding none of it is returned unchanged, which
# is what keeps uninstall from writing or listing that file (#1251). They never
# delete the file; deleting archy-owned files (Continue's block, the .mdc/.md rule files) is
# the adapter's job via the dedicated delete action.


def _drop_server(obj: JsonObj, table_key: str) -> bool:
    """Remove ``archy`` from ``obj[table_key]``. Says whether it was there."""
    table = obj.get(table_key)
    if not isinstance(table, dict) or SERVER_KEY not in table:
        return False
    del cast(JsonObj, table)[SERVER_KEY]
    return True


def strip_json_mcp(existing: str | None, *, servers_key: str = "mcpServers") -> str:
    """Inverse of :func:`render_json_mcp`: drop the archy server, keep the rest."""
    obj = _load_json_obj(existing)
    if not _drop_server(obj, servers_key):
        return existing or ""
    return _dump_json(obj, existing)


def strip_opencode_mcp(existing: str | None) -> str:
    """Inverse of :func:`render_opencode_mcp`."""
    return strip_json_mcp(existing, servers_key="mcp")


def strip_toml_mcp(existing: str | None) -> str:
    """Inverse of :func:`render_toml_mcp`."""
    data = _load_toml_obj(existing)
    if not _drop_server(data, "mcp_servers"):
        return existing or ""
    return _edit_toml(existing or "", data, "")


def strip_claude_permissions(existing: str | None, owned: frozenset[str] | None = None) -> str:
    """Inverse of :func:`render_claude_permissions`: drop only archy's patterns.

    ``owned`` limits which patterns are dropped; None drops every archy tool
    pattern.
    """
    obj = _load_json_obj(existing)
    permissions = obj.get("permissions")
    if isinstance(permissions, dict):
        allow = cast(JsonObj, permissions).get("allow")
        if isinstance(allow, list):
            drop = frozenset(permission_patterns()) if owned is None else owned
            kept = [p for p in cast(list[object], allow) if not isinstance(p, str) or p not in drop]
            if len(kept) < len(cast(list[object], allow)):
                cast(JsonObj, permissions)["allow"] = kept
                return _dump_json(_without_empty_allow(obj), existing)
    return existing or ""


def _without_empty_allow(obj: JsonObj) -> JsonObj:
    """``obj`` less a ``permissions.allow`` that holds nothing, and the table with it.

    Install adds both when they are missing, so leaving them behind is leaving
    something of archy's (#1885).
    """
    permissions = cast(JsonObj, obj["permissions"])
    if not permissions["allow"]:
        del permissions["allow"]
    if not permissions:
        del obj["permissions"]
    return obj


# What is left of a config file install made from nothing, once archy's part is out.
_EMPTY_SHELLS: tuple[JsonObj, ...] = ({}, {"mcpServers": {}}, {"mcp": {}})


def nothing_left(text: str, suffix: str) -> bool:
    """Whether a client file uninstall has stripped holds nothing of anyone's.

    Then it is the shell install wrote to hold archy's entry, and uninstall
    deletes it instead of leaving `{"mcpServers": {}}` in a project (#1885). A
    TOML or Markdown file must be blank, not merely empty of tables or blocks.
    """
    if suffix in {".toml", ".md", ".mdc"}:
        return not text.strip()
    return _parsed(text, suffix) in _EMPTY_SHELLS

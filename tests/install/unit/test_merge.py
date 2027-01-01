"""Unit tests for the pure render/merge functions.

Always parse-then-assert (never string-compare hand-written JSON/TOML), and
always assert idempotency: render twice and the second pass is a byte no-op.
"""

from __future__ import annotations

import json

import pytest
import tomli
import yaml

from archy.install.base import permission_patterns, seeded_patterns
from archy.install.merge import (
    denied_archy_permission_patterns,
    render_claude_permissions,
    render_continue_yaml,
    render_json_mcp,
    render_opencode_mcp,
    render_toml_mcp,
    strip_claude_permissions,
    strip_json_mcp,
    strip_opencode_mcp,
    strip_toml_mcp,
)
from archy.install.writer import InstallError


def test_json_mcp_fresh():
    obj = json.loads(render_json_mcp(None))
    assert obj["mcpServers"]["archy"] == {"command": "uvx", "args": ["archy", "mcp"]}


def test_json_mcp_preserves_unrelated_keys_and_servers():
    existing = json.dumps({"numStartups": 7, "mcpServers": {"other": {"command": "foo"}}})
    obj = json.loads(render_json_mcp(existing))
    assert obj["numStartups"] == 7
    assert obj["mcpServers"]["other"] == {"command": "foo"}
    assert obj["mcpServers"]["archy"]["command"] == "uvx"


def test_json_mcp_keeps_non_ascii_lines_byte_identical():
    # #538: the default ensure_ascii escaped the user's own non-ASCII text, so
    # install rewrote lines it does not own and the --print-config diff filled
    # with unrelated hunks.
    existing = json.dumps(
        {
            "mcpServers": {"other": {"command": "x"}},
            "userNote": "café - naïve",
        },
        indent=2,
        ensure_ascii=False,
    )
    user_line = next(line for line in existing.splitlines() if "userNote" in line)
    assert "café" in user_line  # the fixture must not already be escaped

    rendered = render_json_mcp(existing)

    assert user_line in rendered.splitlines()


def test_json_mcp_idempotent():
    first = render_json_mcp(None)
    assert render_json_mcp(first) == first


def test_json_mcp_rejects_non_dict_servers_key():
    # #169: a scalar where a table is expected is malformed config; raise with
    # an actionable message instead of silently overwriting the user's value.
    existing = json.dumps({"mcpServers": "oops-a-string"})
    with pytest.raises(InstallError, match=r"mcpServers.*must be an object"):
        render_json_mcp(existing)


def test_json_mcp_rejects_non_object_top_level():
    # #590: non-dict top level should raise InstallError, not ValueError
    with pytest.raises(InstallError, match="expected a JSON object at the top level"):
        render_json_mcp("[]")
    with pytest.raises(InstallError, match="expected a JSON object at the top level"):
        render_json_mcp("null")


def test_json_mcp_rejects_malformed_json():
    # #590: malformed JSON should raise InstallError with line and column
    with pytest.raises(InstallError, match=r"JSON decode error:.*line 1 column 3"):
        render_json_mcp("{ not json")


def test_toml_mcp_rejects_malformed_toml():
    # #590: malformed TOML should raise InstallError with line and column
    with pytest.raises(InstallError, match=r"TOML decode error:.*line 1, column 3"):
        render_toml_mcp("[[[")


def test_claude_permissions_rejects_non_list_allow():
    # #169: normalizing a scalar `allow` to [] would drop the user's value and
    # leave uninstall unable to restore it; fail fast instead.
    existing = json.dumps({"permissions": {"allow": "not-a-list"}})
    with pytest.raises(InstallError, match=r"permissions\.allow must be a list"):
        render_claude_permissions(existing)


def test_opencode_mcp_shape():
    obj = json.loads(render_opencode_mcp(None))
    entry = obj["mcp"]["archy"]
    assert entry["type"] == "local"
    assert entry["command"] == ["uvx", "archy", "mcp"]
    assert entry["enabled"] is True


def test_opencode_idempotent_and_preserves():
    existing = json.dumps({"mcp": {"keep": {"type": "local"}}, "theme": "dark"})
    once = render_opencode_mcp(existing)
    obj = json.loads(once)
    assert obj["theme"] == "dark"
    assert "keep" in obj["mcp"]
    assert render_opencode_mcp(once) == once


def test_continue_yaml_block_shape():
    doc = yaml.safe_load(render_continue_yaml(None))
    assert doc["name"] == "archy"
    assert doc["schema"] == "v1"
    server = doc["mcpServers"][0]
    assert server["name"] == "archy"
    assert server["type"] == "stdio"
    assert server["command"] == "uvx"
    assert server["args"] == ["archy", "mcp"]
    # Owned file: existing content is irrelevant, output is constant.
    assert render_continue_yaml("anything") == render_continue_yaml(None)


def test_claude_permissions_fresh_has_all_patterns():
    obj = json.loads(render_claude_permissions(None))
    assert obj["permissions"]["allow"] == seeded_patterns()


def test_claude_permissions_merges_without_clobbering():
    existing = json.dumps({"permissions": {"allow": ["Bash(ls:*)"]}, "model": "opus"})
    obj = json.loads(render_claude_permissions(existing))
    allow = obj["permissions"]["allow"]
    assert allow[0] == "Bash(ls:*)"
    assert set(seeded_patterns()).issubset(set(allow))
    assert obj["model"] == "opus"


def test_claude_permissions_idempotent_no_duplicates():
    once = render_claude_permissions(None)
    twice = render_claude_permissions(once)
    assert once == twice
    allow = json.loads(twice)["permissions"]["allow"]
    assert len(allow) == len(set(allow))


def test_toml_mcp_fresh():
    data = tomli.loads(render_toml_mcp(None))
    assert data["mcp_servers"]["archy"] == {"command": "uvx", "args": ["archy", "mcp"]}


def test_toml_mcp_preserves_existing_tables():
    existing = 'model = "o3"\n[mcp_servers.other]\ncommand = "foo"\n'
    data = tomli.loads(render_toml_mcp(existing))
    assert data["model"] == "o3"
    assert data["mcp_servers"]["other"]["command"] == "foo"
    assert data["mcp_servers"]["archy"]["command"] == "uvx"


def test_toml_mcp_idempotent():
    first = render_toml_mcp(None)
    assert render_toml_mcp(first) == first


# --- inverse (strip) functions --------------------------------------------


def test_strip_json_mcp_removes_archy_keeps_others():
    installed = render_json_mcp(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    obj = json.loads(strip_json_mcp(installed))
    assert "archy" not in obj["mcpServers"]
    assert obj["mcpServers"]["other"] == {"command": "x"}


def test_strip_json_mcp_idempotent_and_safe_when_absent():
    clean = json.dumps({"mcpServers": {"other": {}}})
    once = strip_json_mcp(clean)
    assert "archy" not in json.loads(once)["mcpServers"]
    assert strip_json_mcp(once) == once


def test_strip_round_trip_restores_unrelated_config():
    original = {"numStartups": 4, "mcpServers": {"other": {"command": "x"}}}
    after = json.loads(strip_json_mcp(render_json_mcp(json.dumps(original))))
    assert after == original


def test_strip_opencode_removes_archy():
    installed = render_opencode_mcp(json.dumps({"theme": "dark"}))
    obj = json.loads(strip_opencode_mcp(installed))
    assert obj["theme"] == "dark"
    assert "archy" not in obj.get("mcp", {})


def test_strip_toml_removes_archy_keeps_others():
    installed = render_toml_mcp('[mcp_servers.other]\ncommand = "foo"\n')
    data = tomli.loads(strip_toml_mcp(installed))
    assert "archy" not in data["mcp_servers"]
    assert data["mcp_servers"]["other"]["command"] == "foo"


def test_strip_claude_permissions_removes_only_archy_patterns():
    installed = render_claude_permissions(json.dumps({"permissions": {"allow": ["Bash(ls:*)"]}}))
    allow = json.loads(strip_claude_permissions(installed))["permissions"]["allow"]
    assert allow == ["Bash(ls:*)"]
    assert not any(p in allow for p in permission_patterns())


def test_claude_permissions_skips_tools_listed_in_deny():
    # #542: a tool the user put in deny must stay out of allow.
    patterns = permission_patterns()
    assert patterns, "fixture precondition: archy exposes at least one tool"
    denied = patterns[0]
    existing = json.dumps({"permissions": {"deny": [denied], "allow": ["Bash(ls:*)"]}})
    assert denied in json.loads(existing)["permissions"]["deny"]

    obj = json.loads(render_claude_permissions(existing))
    allow = obj["permissions"]["allow"]
    deny = obj["permissions"]["deny"]

    assert denied in deny
    assert denied not in allow
    assert "Bash(ls:*)" in allow
    for pattern in seeded_patterns():
        assert pattern == denied or pattern in allow
    assert denied_archy_permission_patterns(existing) == [denied]


def test_strip_claude_permissions_leaves_deny_untouched():
    patterns = permission_patterns()
    denied = patterns[0]
    existing = json.dumps(
        {"permissions": {"deny": [denied, "Bash(rm:*)"], "allow": ["Bash(ls:*)"]}}
    )
    installed = render_claude_permissions(existing)
    stripped = json.loads(strip_claude_permissions(installed))
    assert stripped["permissions"]["deny"] == [denied, "Bash(rm:*)"]
    assert denied not in stripped["permissions"]["allow"]
    assert not any(p in stripped["permissions"]["allow"] for p in patterns)


def test_denied_patterns_ignore_non_string_deny_entries():
    """`deny` is hand-edited: an object entry must not crash the unhashable set build."""
    pattern = permission_patterns()[0]
    existing = json.dumps({"permissions": {"deny": [{"tool": "x"}, pattern]}})
    assert denied_archy_permission_patterns(existing) == [pattern]


@pytest.mark.parametrize(
    "permissions",
    [
        {"deny": 5},
        {"deny": "mcp__archy"},
        {"deny": {"mcp__archy": True}},
        [],
        "deny",
        5,
    ],
)
def test_denied_patterns_are_empty_for_a_malformed_permissions_block(permissions):
    existing = json.dumps({"permissions": permissions})
    assert denied_archy_permission_patterns(existing) == []


@pytest.mark.parametrize("deny_entry", ["mcp__archy", "mcp__archy__*"])
def test_claude_permissions_skips_all_tools_for_server_wide_deny(deny_entry):
    # #798: Claude's server-wide deny forms cover every archy tool, not just
    # an exact per-tool string match.
    patterns = permission_patterns()
    assert patterns, "fixture precondition: archy exposes at least one tool"
    # The fixture must not also list per-tool entries, or the assertion would
    # pass via the old exact-match path (#798 acceptance).
    assert "mcp__archy__archy_" not in deny_entry
    existing = json.dumps({"permissions": {"deny": [deny_entry], "allow": ["Bash(ls:*)"]}})

    denied = denied_archy_permission_patterns(existing)
    assert denied == patterns

    obj = json.loads(render_claude_permissions(existing))
    allow = obj["permissions"]["allow"]
    deny = obj["permissions"]["deny"]

    assert deny_entry in deny
    assert "Bash(ls:*)" in allow
    assert not any(p in allow for p in patterns)


def test_render_claude_permissions_preserves_unhashable_allow_entries():
    existing = json.dumps(
        {"permissions": {"allow": [{"a": 1}, ["nested"], 42, None, "Bash(ls:*)"]}}
    )
    allow = json.loads(render_claude_permissions(existing))["permissions"]["allow"]
    assert allow[:5] == [{"a": 1}, ["nested"], 42, None, "Bash(ls:*)"]
    for pattern in seeded_patterns():
        assert pattern in allow


def test_strip_claude_permissions_preserves_unhashable_allow_entries():
    existing = json.dumps(
        {"permissions": {"allow": [{"a": 1}, ["nested"], 42, None, "Bash(ls:*)"]}}
    )
    installed = render_claude_permissions(existing)
    allow = json.loads(strip_claude_permissions(installed))["permissions"]["allow"]
    assert allow == [{"a": 1}, ["nested"], 42, None, "Bash(ls:*)"]

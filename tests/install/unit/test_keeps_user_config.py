"""Install and uninstall leave the user's `archy` entry and allow rules alone (#1558)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install.base import permission_patterns, seeded_patterns

CUSTOM = {"command": "/dev/my/venv/bin/archy", "args": ["mcp", "--watch"], "env": {"X": "1"}}
MINE = "mcp__archy__archy_score"
STANZA = {"command": "uvx", "args": ["archy", "mcp"]}


@pytest.fixture
def home(simulate_os) -> Path:
    return simulate_os("linux").home


def _run(*args: str) -> str:
    result = CliRunner().invoke(main, list(args), catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def _put(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def _get(path: Path) -> dict:
    """The file as data; none when uninstall removed a file it had emptied (#1885)."""
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _allow(home: Path) -> list[str]:
    return _get(home / ".claude" / "settings.json").get("permissions", {}).get("allow", [])


def _record(home: Path) -> Path:
    return home / ".claude" / "archy-permissions.json"


def test_a_customised_entry_and_an_earlier_allow_rule_survive_a_round_trip(home):
    _put(home / ".claude.json", {"mcpServers": {"archy": CUSTOM}})
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": [MINE, "Bash(ls)"]}})

    output = _run("install", "--target", "claude", "--yes")

    assert "pass --force to replace it" in output
    assert _get(home / ".claude.json")["mcpServers"]["archy"] == CUSTOM
    assert MINE not in _get(_record(home))["added"]
    assert len(_allow(home)) == len(seeded_patterns()) + 1

    output = _run("uninstall", "--target", "claude", "--yes")

    assert "delete it by hand" in output
    assert _get(home / ".claude.json")["mcpServers"]["archy"] == CUSTOM
    assert _allow(home) == [MINE, "Bash(ls)"]
    assert not _record(home).exists()


# One client per adapter that merges into a shared file, with a customised entry.
SHARED = {
    "claude": (".claude.json", {"mcpServers": {"archy": CUSTOM}}),
    "cursor": (".cursor/mcp.json", {"mcpServers": {"archy": CUSTOM}}),
    "gemini": (".gemini/settings.json", {"mcpServers": {"archy": {**STANZA, "env": {"X": "1"}}}}),
    "copilot": (".copilot/mcp-config.json", {"mcpServers": {"archy": {**STANZA, "tools": []}}}),
    "opencode": (
        ".config/opencode/opencode.json",
        {"mcp": {"archy": {"type": "local", "command": ["archy", "mcp"], "enabled": False}}},
    ),
    "codex": (".codex/config.toml", '[mcp_servers.archy]\ncommand = "mine"\n'),
    "continue": (".continue/mcpServers/archy.yaml", "name: archy\n# mine\n"),
}


@pytest.mark.parametrize("client", SHARED)
def test_every_shared_config_keeps_a_customised_entry(home, client):
    relative, data = SHARED[client]
    _put(home / relative, data)
    before = (home / relative).read_bytes()

    assert "--force" in _run("install", "--target", client, "--yes")
    assert (home / relative).read_bytes() == before
    assert "delete it by hand" in _run("uninstall", "--target", client, "--yes")
    assert (home / relative).read_bytes() == before


@pytest.mark.parametrize("client", SHARED)
def test_force_replaces_a_customised_entry(home, client):
    relative, data = SHARED[client]
    _put(home / relative, data)
    before = (home / relative).read_bytes()

    assert "--force" not in _run("install", "--target", client, "--yes", "--force")
    assert (home / relative).read_bytes() != before
    _run("uninstall", "--target", client, "--yes")
    path = home / relative
    assert not path.exists() or "archy" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "stanza", [STANZA, {"type": "local", **STANZA, "tools": ["*"]}], ids=["shared", "copilot"]
)
def test_a_stanza_archy_wrote_for_either_shape_is_still_its_own(home, stanza):
    _put(home / ".copilot" / "mcp-config.json", {"mcpServers": {"archy": stanza}})

    assert "--force" not in _run("install", "--target", "copilot", "--yes")
    _run("uninstall", "--target", "copilot", "--yes")
    assert not (home / ".copilot" / "mcp-config.json").exists()


def test_reinstalling_leaves_the_record_as_it_was(home):
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": [MINE]}})
    _run("install", "--target", "claude", "--yes")
    first = _record(home).read_bytes()

    output = _run("install", "--target", "claude", "--yes")

    assert output.startswith("Wrote 0 file(s)")
    assert _record(home).read_bytes() == first
    assert _get(_record(home))["added"] == [p for p in seeded_patterns() if p != MINE]


def test_a_rule_added_back_by_a_reinstall_is_recorded(home):
    _run("install", "--target", "claude", "--yes")
    settings = home / ".claude" / "settings.json"
    _put(settings, {"permissions": {"allow": _allow(home)[1:]}})

    _run("install", "--target", "claude", "--yes")

    assert sorted(_get(_record(home))["added"]) == sorted(seeded_patterns())


def test_installing_over_an_older_install_adopts_its_rules(home):
    """No record and every long-standing tool allowed: archy wrote them."""
    newest = permission_patterns()[-1]
    old = [p for p in permission_patterns() if p != newest]
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": old}})

    _run("install", "--target", "claude", "--yes")
    _run("uninstall", "--target", "claude", "--yes")

    assert not (home / ".claude" / "settings.json").exists()


SNAPSHOT = "mcp__archy__archy_snapshot"


def _older_install(home: Path, *, record: bool) -> None:
    """What an install from before #1961 left: every rule, and perhaps its record."""
    allow = permission_patterns()
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": allow}})
    if record:
        _put(_record(home), {"added": allow})


def test_install_does_not_pre_approve_the_snapshot(home):
    _run("install", "--target", "claude", "--yes")

    assert SNAPSHOT not in _allow(home)
    assert SNAPSHOT not in _get(_record(home))["added"]


@pytest.mark.parametrize("record", [True, False], ids=["recorded", "before-records"])
def test_a_reinstall_takes_back_a_snapshot_rule_archy_added(home, record):
    _older_install(home, record=record)

    _run("install", "--target", "claude", "--yes")

    assert _allow(home) == seeded_patterns()
    assert _get(_record(home))["added"] == seeded_patterns()


def test_a_snapshot_rule_the_user_added_stays(home):
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": [SNAPSHOT]}})

    _run("install", "--target", "claude", "--yes")
    _run("install", "--target", "claude", "--yes")

    assert SNAPSHOT in _allow(home)
    assert SNAPSHOT not in _get(_record(home))["added"]
    _run("uninstall", "--target", "claude", "--yes")
    assert _allow(home) == [SNAPSHOT]


def test_a_snapshot_rule_added_after_the_upgrade_stays(home):
    _older_install(home, record=True)
    _run("install", "--target", "claude", "--yes")
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": [*_allow(home), SNAPSHOT]}})

    _run("install", "--target", "claude", "--yes")

    assert SNAPSHOT in _allow(home)


@pytest.mark.parametrize("record", [True, False], ids=["recorded", "before-records"])
def test_uninstall_removes_an_older_installs_snapshot_rule(home, record):
    _older_install(home, record=record)

    _run("uninstall", "--target", "claude", "--yes")

    assert not (home / ".claude" / "settings.json").exists()


@pytest.mark.parametrize("reinstalls", [0, 1], ids=["uninstall", "reinstall-first"])
def test_an_install_that_lost_its_record_is_still_removed(home, reinstalls):
    _run("install", "--target", "claude", "--yes")
    _record(home).unlink()

    for _ in range(reinstalls):
        _run("install", "--target", "claude", "--yes")
    _run("uninstall", "--target", "claude", "--yes")

    assert not (home / ".claude" / "settings.json").exists()


@pytest.mark.parametrize(
    "steps",
    [
        [("install",), ("uninstall",), ("uninstall",)],
        [("install", "--no-permissions"), ("uninstall",)],
        [("uninstall",)],
    ],
    ids=["second-uninstall", "no-permissions-install", "never-installed"],
)
def test_without_a_record_a_hand_written_rule_stays(home, steps):
    settings = home / ".claude" / "settings.json"
    _put(settings, {"permissions": {"allow": [MINE, "Bash(ls)"]}})

    for command, *flags in steps:
        _run(command, "--target", "claude", "--yes", *flags)

    assert _allow(home) == [MINE, "Bash(ls)"]


@pytest.mark.parametrize("denied", [[], ["mcp__archy__archy_dsm"]], ids=["all", "one-denied"])
def test_without_a_record_an_older_installs_rules_are_removed(home, denied):
    allow = [p for p in permission_patterns() if p not in denied]
    settings = home / ".claude" / "settings.json"
    _put(settings, {"permissions": {"allow": [*allow, "Bash(ls)"], "deny": denied}})

    _run("uninstall", "--target", "claude", "--yes")

    assert _allow(home) == ["Bash(ls)"]


# What can sit at the record's path that is not a record.
def _directory(path: Path) -> None:
    path.mkdir()


def _latin(path: Path) -> None:
    path.write_bytes(b"\xff\xfe")


def _text(content: str):
    return lambda path: path.write_text(content, encoding="utf-8")


def _link_to(content: str | None):
    def make(path: Path) -> None:
        victim = path.parent.parent / "victim"
        if content is not None:
            victim.write_text(content, encoding="utf-8")
        path.symlink_to(victim)

    return make


BAD_RECORDS = {
    "syntax": _text("{"),
    "list": _text("[]"),
    "wrong-type": _text('{"added": 1}'),
    "other-keys": _text('{"added": [], "precious": 1}'),
    "empty": _text(""),
    "not-utf8": _latin,
    "directory": _directory,
    "link-to-text": _link_to("PRECIOUS\n"),
    "link-to-record": _link_to('{"added": []}\n'),
    "dangling-link": _link_to(None),
}


def _state(home: Path) -> object:
    path = _record(home)
    victim = home / "victim"
    return (
        path.is_symlink(),
        path.is_dir(),
        path.read_bytes() if path.is_file() else None,
        victim.read_bytes() if victim.exists() else None,
    )


@pytest.mark.parametrize("make", BAD_RECORDS.values(), ids=BAD_RECORDS)
def test_a_bad_record_is_never_touched_and_the_rest_goes_ahead(home, make):
    _run("install", "--target", "claude", "--yes")
    _record(home).unlink()
    make(_record(home))
    (home / ".claude.json").unlink()
    before = _state(home)
    allowed = _allow(home)

    for command in ("install", "uninstall"):
        output = _run(command, "--target", "claude", "--yes")

        assert output.count(f"{_record(home)}: not a permission record") == 1
        assert _state(home) == before
        assert _allow(home) == allowed
        servers = _get(home / ".claude.json").get("mcpServers", {})
        assert ("archy" in servers) == (command == "install")
    assert "not a permission record" in _run("install", "--print-config", "claude", "--force")
    assert _state(home) == before


@pytest.mark.parametrize("extra", [{"type": "stdio"}, {"env": {}}, {"type": "stdio", "env": {}}])
def test_the_entry_claude_mcp_add_writes_is_archys(home, extra):
    _put(home / ".claude.json", {"mcpServers": {"archy": {**STANZA, **extra}}})

    assert "--force" not in _run("install", "--target", "claude", "--yes")
    _run("uninstall", "--target", "claude", "--yes")
    assert not (home / ".claude.json").exists()


def test_a_record_cannot_name_another_servers_rule(home):
    _run("install", "--target", "claude", "--yes")
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": ["Bash(ls)", MINE]}})
    _put(_record(home), {"added": ["Bash(ls)", MINE]})

    _run("uninstall", "--target", "claude", "--yes")

    assert _allow(home) == ["Bash(ls)"]


def test_print_config_shows_what_install_would_do_and_writes_nothing(home):
    _put(home / ".claude.json", {"mcpServers": {"archy": CUSTOM}})
    _put(home / ".claude" / "settings.json", {"permissions": {"allow": [MINE]}})
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}

    output = _run("install", "--print-config", "claude")
    forced = _run("install", "--print-config", "claude", "--force")

    mcp = output.split("# ")[1]
    assert "(no changes)" in mcp
    assert "pass --force to replace it" in output
    assert '+      "command": "uvx",' in forced
    # The rule already there is not one of the lines install adds.
    settings = output.split("settings.json\n")[1].split("# ")[0]
    assert f'"{MINE}"' not in settings
    assert '"mcp__archy__archy_cycles"' in settings
    assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


def test_uninstall_dry_run_lists_the_record_and_the_kept_entry(home):
    _put(home / ".claude.json", {"mcpServers": {"archy": CUSTOM}})
    _run("install", "--target", "claude", "--yes")
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}

    output = _run("uninstall", "--target", "claude", "--dry-run")

    assert f"delete {_record(home)}" in output
    assert "delete it by hand" in output
    assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == before

"""Install and uninstall write, list and count only files they change (#1251).

Uninstall used to reserialize every config that existed, so a user who had never
installed archy lost every comment in Codex's `config.toml` and was told the
file had been cleaned up.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install.merge import render_toml_mcp, strip_toml_mcp
from archy.install.writer import InstallError

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - 3.10 only
    import tomli as tomllib

# One user-owned file per way a config used to be rewritten. Compact JSON would be
# re-indented, TOML would lose its comments, CRLF would become LF.
_COMPACT = b'{"mcpServers":{"other":{"command":"x"}},"mcp":{"other":{}}}'
_CODEX = (
    b"# my codex config: keep this comment\n"
    b'model = "gpt-5"   # fav\n'
    b"\n"
    b"[mcp_servers.other]   # the only server I use\n"
    b'command = "x"\n'
)
_MINE = {
    ".claude.json": _COMPACT,
    ".claude/settings.json": b'{"permissions":{"allow":["Bash(ls)"]}}',
    ".claude/CLAUDE.md": b"my own rules\r\n",
    ".cursor/mcp.json": _COMPACT,
    # No final newline: editing the text would add one.
    ".codex/config.toml": _CODEX.rstrip(),
    ".codex/AGENTS.md": b"my own rules\r\n",
    ".config/opencode/opencode.json": _COMPACT,
    ".copilot/mcp-config.json": _COMPACT,
    ".gemini/settings.json": _COMPACT,
}


def _run(*args: str) -> str:
    result = CliRunner().invoke(main, list(args), catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def _write(home: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_bytes(data)


def _stamps(home: Path) -> dict[str, tuple[bytes, int]]:
    """Bytes and inode: a write replaces the file, so even an identical one shows."""
    return {
        p.relative_to(home).as_posix(): (p.read_bytes(), p.stat().st_ino)
        for p in home.rglob("*")
        if p.is_file()
    }


def test_uninstall_leaves_every_file_without_an_archy_entry_alone(simulate_os):
    home = simulate_os("linux").home
    _write(home, _MINE)
    before = _stamps(home)
    assert set(before) == set(_MINE)

    preview = _run("uninstall", "--target", "all", "--dry-run")
    output = _run("uninstall", "--target", "all", "--yes")

    assert preview == "Nothing to remove; archy is not installed for these targets.\n"
    assert output == "Cleaned up 0 file(s):\n"
    assert _stamps(home) == before


def test_uninstall_lists_only_the_file_that_held_an_entry(simulate_os):
    home = simulate_os("linux").home
    _write(home, _MINE)
    _run("install", "--target", "cursor", "--yes")
    installed = _stamps(home)

    output = _run("uninstall", "--target", "all", "--yes")

    assert output == f"Cleaned up 1 file(s):\n  {home / '.cursor' / 'mcp.json'}\n"
    after = _stamps(home)
    assert {name for name in installed if installed[name] != after[name]} == {".cursor/mcp.json"}


def test_a_second_install_writes_and_counts_nothing(simulate_os):
    home = simulate_os("linux").home
    _write(home, _MINE)
    _run("install", "--target", "all", "--yes")
    installed = _stamps(home)

    output = _run("install", "--target", "all", "--yes")

    assert output.startswith("Wrote 0 file(s):\nRestart "), output
    assert _stamps(home) == installed


def test_codex_comments_survive_install_and_uninstall(simulate_os):
    home = simulate_os("linux").home
    _write(home, {".codex/config.toml": _CODEX})
    config = home / ".codex" / "config.toml"

    _run("install", "--target", "codex", "--yes")
    installed = config.read_text(encoding="utf-8")
    _run("uninstall", "--target", "codex", "--yes")

    assert installed.startswith(_CODEX.decode() + "\n[mcp_servers.archy]\n"), installed
    assert tomllib.loads(installed)["mcp_servers"]["archy"]["command"] == "uvx"
    assert config.read_text(encoding="utf-8") == _CODEX.decode()


@pytest.mark.parametrize(
    "header",
    [
        "[mcp_servers.archy]",
        '[mcp_servers."archy"]',
        "[mcp_servers.'archy']",
        "[ mcp_servers . archy ]  ",
    ],
)
def test_an_archy_table_between_others_is_replaced_where_it_is(header: str):
    """The user's own comments stay, those inside archy's tables included."""
    before = "# top\n[a]\nx = 1\n\n"
    after = '# about b\n[b]  # b\ny = ["[mcp_servers.archy]"]\n'
    table = (
        f'{header}\n# pinned for now\ncommand = "old"\n\n[mcp_servers.archy.env]\nTOKEN = "t"\n\n'
    )
    existing = before + table + after

    replaced = render_toml_mcp(existing)
    removed = strip_toml_mcp(existing)

    entry = '[mcp_servers.archy]\ncommand = "uvx"\nargs = [\n    "archy",\n    "mcp",\n]\n'
    assert replaced == f"{before}{entry}# pinned for now\n\n{after}"
    assert removed == f"{before}# pinned for now\n\n{after}"


def test_a_comment_after_an_archy_table_at_the_end_stays():
    existing = 'a = 1\n\n[mcp_servers.archy]\ncommand = "uvx"\n\n# my note\n'

    assert strip_toml_mcp(existing) == "a = 1\n\n# my note\n"


@pytest.mark.parametrize(
    "existing",
    [
        "",
        "a = 1\n",
        "a = 1\n\n",
        "# only a comment\n",
        "[t]\na = 1\n# trailing\n",
    ],
)
def test_toml_strip_gives_back_what_install_was_given(existing: str):
    assert strip_toml_mcp(render_toml_mcp(existing)) == existing


def test_removing_a_table_between_others_leaves_one_blank_line():
    existing = '[a]\n\n[mcp_servers.archy]\ncommand = "uvx"\n\n[b]\n'

    assert strip_toml_mcp(existing) == "[a]\n\n[b]\n"


def test_archy_tables_split_by_another_are_replaced_at_the_first():
    """The new entry goes where `[mcp_servers.archy]` was, not by its stray sub-table."""
    existing = '[mcp_servers.archy]\ncommand = "old"\n\n[b]\n\n[mcp_servers.archy.env]\nT = "t"\n'

    replaced = render_toml_mcp(existing)

    assert replaced.index("[mcp_servers.archy]") < replaced.index("[b]")
    assert tomllib.loads(replaced)["mcp_servers"]["archy"] == {
        "command": "uvx",
        "args": ["archy", "mcp"],
    }


def test_appending_to_a_file_with_no_final_newline_keeps_its_last_line():
    installed = render_toml_mcp("a = 1  # keep")

    assert installed.startswith("a = 1  # keep\n\n[mcp_servers.archy]\n")


def test_a_matching_entry_is_left_as_the_user_wrote_it():
    existing = "mcp_servers = { archy = { command = 'uvx', args = ['archy', 'mcp'] } } # mine\n"

    assert render_toml_mcp(existing) == existing


def test_print_config_previews_an_entry_it_could_not_strip(simulate_os):
    """Install leaves it alone, so the preview must not refuse it."""
    home = simulate_os("linux").home
    inline = b"mcp_servers = { archy = { command = 'uvx', args = ['archy', 'mcp'] } } # mine\n"
    _write(home, {".codex/config.toml": inline})

    output = _run("install", "--print-config", "codex")

    assert output == f"# {home / '.codex' / 'config.toml'}\n(no changes)\n"


# Entries with no table of their own, so there is no block of text to edit.
_UNEDITABLE = [
    'mcp_servers = { archy = { command = "old" } }\n',
    'mcp_servers.archy.command = "old"\n',
    '[mcp_servers]\narchy = { command = "old" }\n',
]


@pytest.mark.parametrize("edit", [render_toml_mcp, strip_toml_mcp])
@pytest.mark.parametrize("existing", _UNEDITABLE)
def test_an_entry_that_cannot_be_edited_in_place_is_refused_over_comments(existing: str, edit):
    with pytest.raises(InstallError, match="without losing this file's comments"):
        edit(existing + "# mine\n")


@pytest.mark.parametrize("existing", _UNEDITABLE)
def test_an_entry_that_cannot_be_edited_in_place_is_reserialized_without_comments(existing: str):
    assert tomllib.loads(render_toml_mcp(existing))["mcp_servers"]["archy"]["command"] == "uvx"
    assert "archy" not in tomllib.loads(strip_toml_mcp(existing)).get("mcp_servers", {})


def test_a_refused_codex_config_stops_the_whole_uninstall(simulate_os):
    home = simulate_os("linux").home
    _run("install", "--target", "cursor", "--yes")
    _write(home, {".codex/config.toml": (_UNEDITABLE[0] + "# mine\n").encode()})
    before = _stamps(home)

    result = CliRunner().invoke(main, ["uninstall", "--target", "cursor,codex", "--yes"])

    assert result.exit_code == 1
    assert "config.toml: cannot change mcp_servers.archy" in result.output
    assert _stamps(home) == before

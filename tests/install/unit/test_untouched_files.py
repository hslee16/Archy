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
from archy.install.base import Scope, apply_uninstall
from archy.install.merge import render_toml_mcp, strip_toml_mcp
from archy.install.registry import all_adapters, get_adapter
from archy.install.writer import DryRunWriteSystem, InstallError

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
    assert "config.toml: cannot edit mcp_servers.archy" in result.output
    assert _stamps(home) == before


@pytest.mark.parametrize("adapter_id", [a.id for a in all_adapters()])
def test_print_config_reports_no_changes_for_an_installed_crlf_config(adapter_id: str, simulate_os):
    """Install ignores line endings when deciding to write, so the preview must too."""
    home = simulate_os("linux").home
    _run("install", "--target", adapter_id, "--yes")
    written = [p for p in home.rglob("*") if p.is_file()]
    assert written
    for path in written:
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))

    preview = _run("install", "--print-config", adapter_id)
    output = _run("install", "--target", adapter_id, "--yes")

    assert preview == "".join(f"# {p}\n(no changes)\n" for p in _previewed(preview)), preview
    assert set(_previewed(preview)) == {str(p) for p in written}
    assert output.startswith("Wrote 0 file(s):"), output


def _previewed(preview: str) -> list[str]:
    return [line.removeprefix("# ") for line in preview.splitlines() if line.startswith("# ")]


# TOML values holding a `#` that starts no comment, one per way a string is written.
_HASH_IN_STRING = [
    '"a#b"',
    r'"a\"#b"',
    "'a#b'",
    '"""a " # "b"""',
    "'''it's # x'''",
    '"""\nline # one\n"""',
    r'''"""a\""" # b"""''',
    r'"\t # y"',
    "'''\nline # one\n'''",
]
_INLINE_SERVERS = 'mcp_servers = { other = { command = "x" } }\n'


@pytest.mark.parametrize("value", _HASH_IN_STRING)
def test_a_hash_inside_a_string_is_not_a_comment(value: str):
    existing = f"x = {value}\n{_INLINE_SERVERS}"

    installed = tomllib.loads(render_toml_mcp(existing))

    assert installed["x"] == tomllib.loads(existing)["x"]
    assert set(installed["mcp_servers"]) == {"other", "archy"}


@pytest.mark.parametrize(
    "line",
    [
        *(f"x = {value}  # real" for value in _HASH_IN_STRING),
        # A closing run of four quotes: the first one belongs to the string.
        'x = """a""""  # c "',
        "x = '''a''''  # c '",
        "x = 1  # it's",
    ],
)
def test_a_comment_beside_a_string_is_still_found(line: str):
    with pytest.raises(InstallError):
        render_toml_mcp(f"{line}\n{_INLINE_SERVERS}")


@pytest.mark.parametrize(
    ("blocked", "fixed"),
    [
        ("mcp_servers = {}\n", ""),
        (_INLINE_SERVERS, '\n[mcp_servers.other]\ncommand = "x"\n'),
    ],
    ids=["empty", "other-servers"],
)
def test_inline_mcp_servers_is_refused_with_advice_that_works(blocked: str, fixed: str):
    """The tables go at the end: in place of the line they would take `model` with them."""
    with pytest.raises(InstallError) as refusal:
        render_toml_mcp(f'# mine\n{blocked}model = "m"\n')
    assert "mcp_servers = { ... }" in str(refusal.value)
    assert "at the end of the file" in str(refusal.value)

    followed = f'# mine\nmodel = "m"\n{fixed}'
    installed = render_toml_mcp(followed)

    assert installed.startswith(followed)
    assert tomllib.loads(installed)["model"] == "m"
    assert "archy" in tomllib.loads(installed)["mcp_servers"]


def test_another_server_in_dotted_keys_does_not_block_install():
    existing = '# mine\nmcp_servers.other.command = "x"\n'

    assert render_toml_mcp(existing).startswith(existing + "\n[mcp_servers.archy]\n")


def test_a_nan_in_the_config_does_not_block_install_or_uninstall():
    existing = "# mine\nx = nan\ny = [1.5, {z = -nan}]\n"

    assert strip_toml_mcp(render_toml_mcp(existing)) == existing


def test_apply_uninstall_neither_writes_nor_returns_an_unchanged_file(simulate_os):
    home = simulate_os("linux").home
    _write(home, _MINE)
    plan = get_adapter("cursor").plan(Scope.GLOBAL, for_uninstall=True)
    assert any(action.path.exists() for action in plan)
    ws = DryRunWriteSystem()

    assert apply_uninstall(plan, ws) == []
    assert not ws.records and not ws.removed

"""Commented client settings and the scope of an install refusal (#1884)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.install.base import instructions_block

GEMINI = b'{\r\n  // private note\r\n  "url": "https://example.org/\\"/*secret*/"\r\n}\r\n'
ENTRY = {"command": "uvx", "args": ["archy", "mcp"]}


def _settings(home: Path, content: bytes = GEMINI) -> Path:
    path = home / ".gemini" / "settings.json"
    path.parent.mkdir()
    path.write_bytes(content)
    return path


@pytest.mark.parametrize(
    "args",
    [
        ["--target", "gemini", "-y"],
        ["--target", "gemini", "--force", "-y"],
        ["--print-config", "gemini"],
    ],
)
def test_install_gives_only_the_entry_to_paste(simulate_os, args):
    path = _settings(simulate_os("linux").home)
    result = CliRunner().invoke(main, ["install", *args])

    assert result.exit_code == 1
    assert str(path) in result.stderr
    assert "comments" in result.stderr and "will not rewrite" in result.stderr
    assert "paste" in result.stderr
    assert "secret" not in result.output and "private note" not in result.output
    assert json.loads(result.stderr[result.stderr.index("{") :]) == {"mcpServers": {"archy": ENTRY}}
    assert path.read_bytes() == GEMINI


@pytest.mark.parametrize("flags", [[], ["--force"]])
def test_opencode_block_comment_and_trailing_comma(simulate_os, flags):
    path = simulate_os("linux").home / ".config/opencode/opencode.json"
    path.parent.mkdir(parents=True)
    original = b'{"mcp": {}, /* my\n servers */}\n'
    path.write_bytes(original)
    result = CliRunner().invoke(main, ["install", "--target", "opencode", "-y", *flags])

    assert result.exit_code == 1
    assert "comments" in result.stderr
    entry = {"type": "local", "command": ["uvx", "archy", "mcp"], "enabled": True}
    assert json.loads(result.stderr[result.stderr.index("{") :]) == {"mcp": {"archy": entry}}
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "text", [b'{"url": "https://example.org",}', b'{/* note */ "x": }', b"{/* note */,}"]
)
def test_invalid_json_still_names_the_parse_error(simulate_os, text):
    path = _settings(simulate_os("linux").home, text)
    result = CliRunner().invoke(main, ["install", "--target", "gemini", "-y"])
    assert result.exit_code == 1
    assert "JSON decode error" in result.stderr
    assert "paste" not in result.output
    assert path.read_bytes() == text


def test_auto_installs_good_client_between_two_refusals(simulate_os):
    home = simulate_os("linux").home
    bad = home / ".claude.json"
    bad.write_bytes(b"{broken")
    (home / ".cursor").mkdir()
    path = _settings(home)

    result = CliRunner().invoke(main, ["install", "--target", " AUTO ", "-y"])

    assert result.exit_code == 1
    cursor = home / ".cursor/mcp.json"
    assert str(cursor) in result.stdout
    assert json.loads(cursor.read_bytes()) == {"mcpServers": {"archy": ENTRY}}
    assert "Skipped claude" in result.stderr and "JSON decode error" in result.stderr
    assert "Skipped gemini" in result.stderr and "comments" in result.stderr
    assert not (home / ".claude").exists()
    assert bad.read_bytes() == b"{broken"
    assert path.read_bytes() == GEMINI


@pytest.mark.parametrize("dry_run", [False, True])
def test_auto_uninstall_skips_even_the_refused_clients_instructions(simulate_os, dry_run):
    home = simulate_os("linux").home
    cursor = home / ".cursor/mcp.json"
    cursor.parent.mkdir()
    installed = json.dumps({"mcpServers": {"archy": ENTRY}}).encode()
    cursor.write_bytes(installed)
    path = _settings(home, b"// keep\n" + installed)
    rules = path.with_name("GEMINI.md")
    block = instructions_block().encode()
    rules.write_bytes(block)

    result = CliRunner().invoke(main, ["uninstall", "--dry-run" if dry_run else "-y"])

    assert result.exit_code == 1
    assert "Skipped gemini" in result.stderr and "comments" in result.stderr
    assert "remove mcpServers.archy" in result.stderr
    assert "GEMINI.md" in result.stderr and "instruction block" in result.stderr
    assert "paste" not in result.stderr
    assert str(cursor) in result.stdout and str(rules) not in result.stdout
    assert path.read_bytes() == b"// keep\n" + installed
    assert rules.read_bytes() == block
    if dry_run:
        assert cursor.read_bytes() == installed
    else:
        assert json.loads(cursor.read_bytes()) == {"mcpServers": {}}


@pytest.mark.parametrize("target", ["cursor,gemini", "all"])
@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_explicit_targets_still_refuse_together(simulate_os, target, command):
    home = simulate_os("linux").home
    path = _settings(home)
    cursor = home / ".cursor/mcp.json"
    cursor.parent.mkdir()
    installed = json.dumps({"mcpServers": {"archy": ENTRY}}).encode()
    before = b"{}" if command == "install" else installed
    cursor.write_bytes(before)

    result = CliRunner().invoke(main, [command, "--target", target, "-y"])

    assert result.exit_code == 1
    assert "comments" in result.stderr and "Skipped" not in result.stderr
    assert cursor.read_bytes() == before
    assert path.read_bytes() == GEMINI


@pytest.mark.parametrize(
    "args", [["install", "-y"], ["uninstall", "-y"], ["uninstall", "--dry-run"]]
)
def test_auto_with_no_usable_client_skips_the_success_summary(simulate_os, args):
    path = _settings(simulate_os("linux").home)
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 1
    assert "Skipped gemini" in result.stderr
    assert result.stdout == ""
    assert path.read_bytes() == GEMINI


def test_opencode_uninstall_names_the_entry_and_instructions_to_remove(simulate_os):
    home = simulate_os("linux").home
    config = home / "opencode.json"
    original = b'// keep\n{"mcp": {"archy": {"command": ["uvx", "archy", "mcp"]}}}'
    config.write_bytes(original)
    rules = home / "AGENTS.md"
    block = instructions_block().encode()
    rules.write_bytes(block)

    local = ["--location", "local", "--project-root", str(home)]
    result = CliRunner().invoke(main, ["uninstall", "--target", "opencode", *local, "-y"])

    assert result.exit_code == 1
    assert "remove mcp.archy" in result.stderr and "paste" not in result.stderr
    assert "AGENTS.md" in result.stderr and "instruction block" in result.stderr
    assert config.read_bytes() == original
    assert rules.read_bytes() == block


def test_auto_preview_cannot_rule_out_an_install_in_a_skipped_client(simulate_os):
    home = simulate_os("linux").home
    (home / ".cursor").mkdir()
    original = b"// keep\n" + json.dumps({"mcpServers": {"archy": ENTRY}}).encode()
    path = _settings(home, original)

    result = CliRunner().invoke(main, ["uninstall", "--dry-run"])

    assert result.exit_code == 1
    assert "Skipped gemini" in result.stderr
    assert "not installed" not in result.output
    assert path.read_bytes() == original


def test_refused_codex_does_not_hide_the_shared_block_from_opencode(simulate_os):
    home = simulate_os("linux").home
    (home / ".config/opencode").mkdir(parents=True)
    (home / ".codex").mkdir()
    codex = home / ".codex/config.toml"
    inline = b"mcp_servers = { archy = { command = 'uvx', args = ['archy', 'mcp'] } } # mine\n"
    codex.write_bytes(inline)
    rules = home / "AGENTS.md"
    # Keep user text so stripping the block stages an edit, not a deletion.
    rules.write_bytes(b"# Mine\n\n" + instructions_block().encode())

    result = CliRunner().invoke(
        main, ["uninstall", "--location", "local", "--project-root", str(home), "-y"]
    )

    assert result.exit_code == 1
    assert "Skipped codex" in result.stderr and "comments" in result.stderr
    assert "Skipped opencode" not in result.stderr
    assert codex.read_bytes() == inline
    assert str(rules) in result.stdout
    assert rules.read_text(encoding="utf-8") == "# Mine\n"

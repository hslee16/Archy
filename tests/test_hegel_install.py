"""Property tests for the config writers behind `archy install` and `uninstall`.

HOME and the project are temporary directories. The oracle is the user's content
as generated, and a table of the files each client reads, written out here rather
than asked of the adapters. Every test compares the whole sandbox, so a write to
a file outside the table is a failure too.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("hegel")

import hegel.generators as gs
import tomli

from archy.install import paths
from archy.install.base import Scope
from archy.install.registry import get_adapter
from archy.install.runner import run_install, run_uninstall
from tests.hegel_support import hegel_test

BEGIN, END = "<!-- archy:begin -->", "<!-- archy:end -->"

# (client, scope) -> the files it may touch, relative to the sandbox, with their kind.
# `h/` is HOME and `p/` the project. "block" is a global rules file, which an
# install leaves alone unless it holds a block from an older version.
TABLE: dict[tuple[str, Scope], tuple[tuple[str, str], ...]] = {
    ("claude", Scope.LOCAL): (
        ("p/.mcp.json", "mcp"),
        ("p/CLAUDE.md", "rules"),
        ("p/.claude/settings.json", "permissions"),
    ),
    ("claude", Scope.GLOBAL): (
        ("h/.claude.json", "mcp"),
        ("h/.claude/CLAUDE.md", "block"),
        ("h/.claude/settings.json", "permissions"),
    ),
    ("codex", Scope.LOCAL): (("p/.codex/config.toml", "toml"), ("p/AGENTS.md", "rules")),
    ("codex", Scope.GLOBAL): (("h/.codex/config.toml", "toml"), ("h/.codex/AGENTS.md", "block")),
    ("continue", Scope.LOCAL): (
        ("p/.continue/mcpServers/archy.yaml", "owned"),
        ("p/.continue/rules/archy.md", "rules"),
    ),
    ("continue", Scope.GLOBAL): (
        ("h/.continue/mcpServers/archy.yaml", "owned"),
        ("h/.continue/rules/archy.md", "block"),
    ),
    ("copilot", Scope.LOCAL): (
        ("p/.github/mcp.json", "mcp"),
        ("p/.github/copilot-instructions.md", "rules"),
    ),
    ("copilot", Scope.GLOBAL): (
        ("h/.copilot/mcp-config.json", "mcp"),
        ("h/.copilot/copilot-instructions.md", "block"),
    ),
    ("cursor", Scope.LOCAL): (
        ("p/.cursor/mcp.json", "mcp"),
        ("p/.cursor/rules/archy.mdc", "rules"),
    ),
    ("cursor", Scope.GLOBAL): (
        ("h/.cursor/mcp.json", "mcp"),
        ("h/.cursor/rules/archy.mdc", "block"),
    ),
    ("gemini", Scope.LOCAL): (("p/.gemini/settings.json", "mcp"), ("p/GEMINI.md", "rules")),
    ("gemini", Scope.GLOBAL): (
        ("h/.gemini/settings.json", "mcp"),
        ("h/.gemini/GEMINI.md", "block"),
    ),
    ("opencode", Scope.LOCAL): (("p/opencode.json", "opencode"), ("p/AGENTS.md", "rules")),
    ("opencode", Scope.GLOBAL): (
        ("h/.config/opencode/opencode.json", "opencode"),
        ("h/.config/opencode/AGENTS.md", "block"),
    ),
}
CLIENTS = tuple(sorted({client for client, _ in TABLE}))
SERVERS_KEY = {"mcp": "mcpServers", "opencode": "mcp"}

USER_LINES = (
    "# My rules",
    "- always use tabs, é",
    "",
    f"Quoting `{BEGIN}` in backticks is fine.",
    "    indented",
)


@contextmanager
def _sandbox():
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw).resolve()
        (root / "h").mkdir()
        (root / "p").mkdir()
        env = {"HOME": str(root / "h"), "USERPROFILE": str(root / "h")}
        with mock.patch.dict(os.environ, env):
            for name in ("CODEX_HOME", "XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA"):
                os.environ.pop(name, None)
            # Never go on against a real home directory.
            assert paths.home() == root / "h"
            yield root


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _user_values(tc) -> object:
    text = gs.text(max_size=8, exclude_categories=("Cs",))
    return tc.draw(gs.one_of(text, gs.integers(-5, 5), gs.booleans(), gs.lists(text, max_size=2)))


def _user_json(tc, kind: str) -> dict:
    user: dict = {}
    for key in tc.draw(gs.lists(gs.sampled_from(("theme", "é key", "numbers")), unique=True)):
        user[key] = _user_values(tc)
    if kind == "permissions":
        if tc.draw(gs.booleans()):
            deny = tc.draw(
                gs.lists(
                    gs.sampled_from(("Bash(rm:*)", "mcp__archy__archy_score", "mcp__other")),
                    unique=True,
                )
            )
            allow = tc.draw(gs.lists(gs.sampled_from(("Read", "mcp__other__tool")), unique=True))
            user["permissions"] = {"allow": allow, "deny": deny}
    elif tc.draw(gs.booleans()):
        names = tc.draw(gs.lists(gs.sampled_from(("other", "my server")), unique=True))
        user[SERVERS_KEY[kind]] = {n: {"command": n, "args": [_user_values(tc)]} for n in names}
    return user


def _user_toml(tc) -> str:
    chunks = tc.draw(
        gs.lists(
            gs.sampled_from(
                (
                    "# a comment with é\n",
                    'model = "x" # trailing\n',
                    "[profile]\nname = 'a#b'\n",
                    '[mcp_servers.other]\ncommand = "o"\n',
                    "\n",
                )
            ),
            max_size=4,
            unique=True,
        )
    )
    # Top-level keys must come before the first table.
    return "".join(sorted(chunks, key=lambda c: c.startswith("[")))


def _user_rules(tc) -> str:
    lines = tc.draw(gs.lists(gs.sampled_from(USER_LINES), min_size=1, max_size=5))
    if not "".join(lines).strip():
        lines = ["# Mine"]
    return "\n".join(lines) + ("\n" if tc.draw(gs.booleans()) else "")


def _content(tc, kind: str) -> str | None:
    """The user's file before install, or None for no file."""
    if kind == "owned" or tc.draw(gs.integers(0, 3)) == 0:
        return None
    if kind == "toml":
        return _user_toml(tc)
    if kind in ("rules", "block"):
        return _user_rules(tc)
    return json.dumps(_user_json(tc, kind), indent=2, ensure_ascii=False) + "\n"


def _seed(tc, root: Path, chosen: list[tuple[str, str]]) -> dict[str, str | None]:
    before: dict[str, str | None] = {}
    for relative, kind in chosen:
        if relative in before:
            continue
        before[relative] = content = _content(tc, kind)
        if content is not None:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    # A file of the user's that no client owns.
    (root / "p" / "keep.txt").write_text("keep\n")
    return before


def _pruned(value: object) -> object:
    """JSON with the empty containers uninstall leaves behind taken out."""
    if not isinstance(value, dict):
        return value
    kept = {k: _pruned(v) for k, v in value.items()}
    return {k: v for k, v in kept.items() if v not in ({}, [])}


def _assert_restored(kind: str, original: str | None, current: str | None) -> None:
    if kind in ("rules", "block"):
        if original is None:
            assert current is None
        elif kind == "block":
            assert current == original
        else:
            # The documented exception: a file with no final newline gains one.
            assert current == (original if original.endswith("\n") else original + "\n")
    elif kind == "owned":
        assert current is None
    elif kind == "toml":
        if original is None:
            assert current is None or not current.strip()
        else:
            assert current is not None
            assert tomli.loads(current) == tomli.loads(original)
            expected = original if not original or original.endswith("\n") else original + "\n"
            assert current == expected
    else:
        had = {} if original is None else json.loads(original)
        has = {} if current is None else json.loads(current)
        assert _pruned(has) == _pruned(had)
        if original is not None:
            assert current is not None
        # Nothing to prune means the bytes come back too.
        if original is not None and has == had:
            assert current == original


def _assert_installed(kind: str, original: str | None, current: str) -> None:
    if kind in ("rules", "block"):
        assert current.count(BEGIN) >= 1 and f"\n{END}\n" in current
        assert current.startswith(original or BEGIN)
    elif kind == "toml":
        servers = tomli.loads(current)["mcp_servers"]
        assert servers["archy"] == {"command": "uvx", "args": ["archy", "mcp"]}
        assert {k: v for k, v in tomli.loads(current).items() if k != "mcp_servers"} == {
            k: v for k, v in tomli.loads(original or "").items() if k != "mcp_servers"
        }
        for line in (original or "").splitlines():
            assert line in current.splitlines()
    elif kind == "owned":
        assert "archy" in current
    else:
        had = json.loads(original) if original else {}
        has = json.loads(current)
        if kind == "permissions":
            allow = has["permissions"]["allow"]
            deny = had.get("permissions", {}).get("deny", [])
            mine = had.get("permissions", {}).get("allow", [])
            assert allow[: len(mine)] == mine
            added = allow[len(mine) :]
            assert added and all(a.startswith("mcp__archy__") for a in added)
            assert not set(added) & set(deny)
        else:
            assert "archy" in has[SERVERS_KEY[kind]]
            del has[SERVERS_KEY[kind]]["archy"]
        for key, value in had.items():
            if key != "permissions":
                assert _pruned({key: has[key]}) == _pruned({key: value})


def _targets(tc) -> tuple[Scope, list[str]]:
    scope = tc.draw(gs.sampled_from((Scope.LOCAL, Scope.GLOBAL)))
    clients = tc.draw(gs.lists(gs.sampled_from(CLIENTS), min_size=1, max_size=3, unique=True))
    return scope, clients


def test_install_keeps_user_content_repeats_as_a_no_op_and_uninstalls_cleanly() -> None:
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=150)
    def run(tc) -> None:
        scope, clients = _targets(tc)
        chosen = [row for client in clients for row in TABLE[client, scope]]
        with _sandbox() as root:
            before = _seed(tc, root, chosen)
            untouched = _snapshot(root)
            adapters = [get_adapter(c) for c in clients]
            project = root / "p"

            result = run_install(adapters, scope, project_root=project)
            installed = _snapshot(root)

            changed = {
                k
                for k in installed.keys() | untouched.keys()
                if installed.get(k) != untouched.get(k)
            }
            expected = {relative for relative, kind in chosen if kind != "block"}
            assert changed == expected, (changed, expected)
            assert {p.relative_to(root).as_posix() for p in result.all_paths()} == changed
            for relative, kind in chosen:
                if kind != "block":
                    _assert_installed(kind, before[relative], installed[relative].decode())

            again = run_install(adapters, scope, project_root=project)
            assert again.all_paths() == []
            assert _snapshot(root) == installed

            run_uninstall(adapters, scope, project_root=project)
            after = _snapshot(root)
            assert set(after) <= set(before) | set(untouched)
            assert after["p/keep.txt"] == b"keep\n"
            for relative, kind in chosen:
                current = after.get(relative)
                _assert_restored(
                    kind, before[relative], None if current is None else current.decode()
                )
            assert run_uninstall(adapters, scope, project_root=project).all_paths() == []
            assert _snapshot(root) == after

        seen[scope.value] += 1
        seen.update(f"client:{c}" for c in clients)
        seen.update(f"existing:{kind}" for relative, kind in chosen if before[relative] is not None)
        seen.update(f"absent:{kind}" for relative, kind in chosen if before[relative] is None)
        seen["shared_file"] += len({r for r, _ in chosen}) < len(chosen)
        seen["no_final_newline"] += any(
            v is not None and not v.endswith("\n") and v for v in before.values()
        )
        seen["denied"] += any(v and "archy_score" in v for v in before.values())

    run()
    shapes = ["local", "global", "shared_file", "no_final_newline", "denied"]
    shapes += [f"client:{c}" for c in CLIENTS]
    shapes += [
        f"existing:{k}" for k in ("mcp", "opencode", "permissions", "toml", "rules", "block")
    ]
    shapes += [f"absent:{k}" for k in ("mcp", "toml", "rules", "owned")]
    for shape in shapes:
        assert seen[shape], (shape, seen)


def test_a_global_install_retires_an_old_block_and_keeps_the_text_around_it() -> None:
    """An older version wrote the block into client-wide files; install removes it (#560)."""
    seen: Counter[str] = Counter()

    @hegel_test(test_cases=40)
    def run(tc) -> None:
        client = tc.draw(gs.sampled_from(CLIENTS))
        relative = next(r for r, kind in TABLE[client, Scope.GLOBAL] if kind == "block")
        above = tc.draw(gs.sampled_from(("", "# Mine\n", "# Mine\n- one\n")))
        below = tc.draw(gs.sampled_from(("", "after é\n", "## Later\nkept\n")))
        old = f"{BEGIN}\nstale guidance\n{END}\n"
        blocks = tc.draw(gs.integers(1, 2))
        with _sandbox() as root:
            path = root / relative
            path.parent.mkdir(parents=True)
            text = above + ("\n" if above else "") + old * blocks + below
            path.write_text(text, encoding="utf-8")
            run_install([get_adapter(client)], Scope.GLOBAL, project_root=root / "p")
            if above or below:
                assert path.read_text(encoding="utf-8") == above + below
                seen["kept"] += 1
            else:
                assert not path.exists()
                seen["deleted"] += 1
        seen["two_blocks"] += blocks == 2

    run()
    assert seen["kept"] and seen["deleted"] and seen["two_blocks"], seen

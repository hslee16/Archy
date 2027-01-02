"""Every claim in docs/SAFETY.md ("what archy does on your machine") is pinned here.

The page states what archy does and does not do: no network, `git` as the only
subprocess, which commands write nothing, and the exact files each writer
touches. A sentence on that page that no test fails on is a promise nobody
checks, so each section below names the claim it backs.

Method: build a throwaway git project, run the real commands against it with
HOME pointed at a second throwaway directory, and compare file trees before and
after. Writes OUTSIDE the project and HOME (for example under the system temp
dir) are not observed, so the page states its claim as "inside the project and
your home directory".
"""

from __future__ import annotations

import _socket
import ast
import asyncio
import hashlib
import json
import os
import re
import selectors
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main

SRC = Path(__file__).resolve().parent.parent / "src" / "archy"

# Modules whose import means "this code can open a network connection".
NETWORK_MODULES = frozenset(
    {
        "socket",
        "ssl",
        "http",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
        "poplib",
        "imaplib",
        "telnetlib",
        "xmlrpc",
        "websockets",
        "websocket",
    }
)

# The only modules allowed to run a subprocess, and the only program they run.
# The gateway: it applies `git_env()` to every git it starts (#1875).
SUBPROCESS_MODULES = frozenset({"gitcmd.py"})
GIT_SUBCOMMANDS = frozenset(
    {"rev-parse", "log", "archive", "blame", "config", "diff", "ls-files", "ls-tree", "show"}
)
# `git archive` only writes the tree to stdout; `diff --since` extracts it elsewhere.
GIT_ARCHIVE_ARGS = frozenset({"--format=tar", "HEAD"})
# Flags/operands after the subcommand. A write flag such as --output= must not
# survive: docs/SAFETY.md says every subcommand listed above only reads history or lists files.
GIT_REV_PARSE_ARGS = frozenset(
    {
        "HEAD",
        "--abbrev-ref",
        "--show-toplevel",
        "--is-shallow-repository",
        "--git-common-dir",
        "--verify",
        "--quiet",
        # Prints where the index is, so a ref comparison can run on a copy of it (#1803).
        "--git-path",
        "index",
    }
)
GIT_LOG_ARGS = frozenset({"-M", "-z", "--name-status", "--format=", "--format=%H", "-1"})
# `blame` reads line history, `diff` and `ls-files` list paths: none can write.
GIT_BLAME_ARGS = frozenset({"--no-textconv", "-w", "-p", "--", "pkg/a.py"})
GIT_DIFF_ARGS = frozenset(
    {"--name-status", "-z", "-M", "HEAD", "--", "--no-ext-diff", "--no-textconv"}
    | {"--ignore-submodules=dirty"}
)
# Lists the filter and hook keys the repository configures, without reading their
# command values, so each can be switched off.
GIT_CONFIG_ARGS = frozenset(
    {"--show-scope", "--name-only", "-z", "--get-regexp", r"^(filter|hook)\.", "--list"}
)
# Only on the subcommands that convert file contents: empties the lfs filter, so the
# repository's config cannot name a command for it.
GIT_NO_LFS_ARGS = [
    part
    for setting in ("clean=", "smudge=", "process=", "required=false")
    for part in ("-c", f"filter.lfs.{setting}")
]
# On every call, before anything else. These switch off commands the repository's
# config could name; any other global option must fail the audit.
GIT_GLOBAL_ARGS = [
    "--no-pager",
    "-c",
    "core.fsmonitor=false",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "log.showSignature=false",
    "-c",
    "core.splitIndex=false",
]
GIT_LS_FILES_ARGS = frozenset(
    {
        ":(glob,icase)**/.archy",
        ":(glob,icase)**/.archy/**",
        "--cached",
        "--others",
        "--stage",
        "--ignored",
        "--exclude-standard",
        "--directory",
        "-v",
        "-z",
        "--",
        "*.py",
    }
)
# `ls-tree` lists a tree and `show REF:PATH` prints one blob: neither writes.
GIT_LS_TREE_ARGS = frozenset({"-r", "-z", "HEAD"})


def _snapshot(root: Path) -> dict[str, str]:
    """Relative path to content hash for every file under `root`, including `.git`.

    Read-only commands may run the git subcommands listed in docs/SAFETY.md, which
    only read history or list files; none writes under `.git`. Including the tree
    means a write such as `.git/leak` turns a before/after assert red (issue #696).
    """
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file():
            continue
        out[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """A git project at `proj`, an empty HOME at `home`, cwd inside the project."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("COPILOT_HOME", raising=False)
    monkeypatch.delenv("GEMINI_CLI_HOME", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    proj = tmp_path / "proj"
    (proj / "pkg").mkdir(parents=True)
    (proj / "pkg" / "__init__.py").write_text("")
    (proj / "pkg" / "a.py").write_text("from pkg import b\n\n\ndef f():\n    return b.g()\n")
    (proj / "pkg" / "b.py").write_text("def g():\n    return 1\n")
    # `export-ignore` keeps it out of `git archive`, so `diff --since` reads it with `show` (#1231).
    (proj / "pkg" / "legacy.py").write_text("def old():\n    return 0\n")
    (proj / ".gitattributes").write_text("pkg/legacy.py export-ignore\n")
    (proj / "archy.yaml").write_text(
        "layers:\n  low:\n    modules: ['pkg.b']\n  high:\n    modules: ['pkg.a']\n"
        "forbid:\n  - {from: low, to: high}\n"
    )
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    for cmd in (["git", "init", "-q"], ["git", "add", "."], ["git", "commit", "-qm", "x"]):
        subprocess.run(cmd, cwd=proj, check=True, env=env)
    monkeypatch.chdir(proj)
    # `archy diff` needs a baseline to compare against; make it part of the fixture.
    assert CliRunner().invoke(main, ["snapshot", "."]).exit_code == 0
    return proj, home


# Commands the page lists as read-only. Each must exit 0 (a usage error would
# "write nothing" trivially, which proves nothing).
READ_ONLY_COMMANDS: list[list[str]] = [
    ["check", "."],
    ["cycles", "."],
    ["score", "."],
    ["graph", "."],
    ["dsm", "."],
    ["hotspots", "."],
    ["coupling", "."],
    ["duplicates", "."],
    ["conventions", "."],
    ["brief", "."],
    ["what-to-refactor-next", "."],
    ["trend", "."],
    ["diff", "."],
    ["diff", ".", "--since", "HEAD"],
    ["hotspots", ".", "--functions", "pkg/a.py"],
    ["health", ".", "--since", "HEAD"],
    ["render", "."],
    ["impact", ".", "--file", "pkg/b.py"],
    ["affected", ".", "pkg/b.py"],
]


# --- claim: archy makes no network connections ------------------------------------


def _absolute_imports(node: ast.AST) -> list[str]:
    """The dotted names an import statement takes from outside its own package."""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if not isinstance(node, ast.ImportFrom) or node.level != 0:
        return []
    return [node.module] if node.module else []


def _imported_top_level_names(tree: ast.AST) -> set[str]:
    return {name.split(".")[0] for node in ast.walk(tree) for name in _absolute_imports(node)}


def test_source_imports_no_network_module():
    offenders = {}
    scanned = 0
    for path in sorted(SRC.rglob("*.py")):
        scanned += 1
        found = _imported_top_level_names(ast.parse(path.read_text(encoding="utf-8")))
        bad = sorted(found & NETWORK_MODULES)
        if bad:
            offenders[path.relative_to(SRC).as_posix()] = bad
    assert scanned > 40, "the scan did not reach archy's source tree"
    assert offenders == {}


_NETWORK_AUDIT_EVENTS = frozenset(
    {
        # Names from https://docs.python.org/3.11/library/audit_events.html.
        # connect_ex emits socket.connect; bind catches a listener that binds first
        # (a bare listen() emits only socket.__new__ and is not seen).
        "socket.connect",
        "socket.bind",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
        "socket.getnameinfo",
        "socket.sendto",
        "socket.sendmsg",
        "urllib.Request",
        "http.client.connect",
    }
)
_network_audit_installed = False
_network_audit_active = False
_network_attempts: list[str] = []


def _refuse_network_audit(event: str, _args: tuple[object, ...]) -> None:
    if _network_audit_active and event in _NETWORK_AUDIT_EVENTS:
        _network_attempts.append(event)
        raise OSError(f"network blocked by test: {event}")


def test_runtime_attempts_no_connection(sandbox):
    """Audit the command matrix and every MCP tool, including caught refusals.

    Hooks cannot be removed, so install once and enable only around this matrix.
    Socket creation is allowed: asyncio's Unix self-pipe uses socketpair(), which
    emits socket.__new__, but none of the blocked events. No listed event is exempt.
    This observes these in-process paths, not subprocesses or arbitrary native I/O.
    """
    global _network_audit_installed, _network_audit_active
    assert not _network_audit_active, "network audit matrix is already running"
    if not _network_audit_installed:
        sys.addaudithook(_refuse_network_audit)
        _network_audit_installed = True
    attempts = _network_attempts
    attempts.clear()
    try:
        _network_audit_active = True
        proj, _home = sandbox
        ran = 0
        for cmd in READ_ONLY_COMMANDS:
            result = CliRunner().invoke(main, cmd)
            assert result.exit_code == 0, (cmd, result.output, result.exception, attempts)
            ran += 1
        assert ran == len(READ_ONLY_COMMANDS)
        assert _call_every_mcp_tool(proj) >= 14
        assert attempts == []
    finally:
        _network_audit_active = False


@pytest.mark.parametrize(
    ("operation", "event"),
    [
        ("dns", "socket.gethostbyname"),
        ("reverse_dns", "socket.getnameinfo"),
        ("raw_connect", "socket.connect"),
        ("listener", "socket.bind"),
    ],
)
def test_audit_hook_detects_network_attempts(sandbox, monkeypatch, operation, event):
    """Even a command that catches the refusal must leave a failing audit record."""
    command = main.commands["check"]
    original = command.callback
    assert original is not None

    def with_network_attempt(*args, **kwargs):
        try:
            if operation == "dns":
                socket.gethostbyname("localhost")
            elif operation == "reverse_dns":
                socket.getnameinfo(("127.0.0.1", 80), 0)
            elif operation == "raw_connect":
                raw = _socket.socket()  # the C type: no Python-level wrapper to patch
                try:
                    raw.connect(("127.0.0.1", 0))
                finally:
                    raw.close()
            else:
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    listener.listen()
        except OSError:
            pass  # A swallowed refusal must still fail the matrix's final assertion.
        return original(*args, **kwargs)

    monkeypatch.setattr(command, "callback", with_network_attempt)
    with pytest.raises(AssertionError):
        test_runtime_attempts_no_connection(sandbox)
    assert _network_attempts == [event]
    assert not _network_audit_active
    # The installed hook must leave later tests alone, including their audit events.
    sys.audit(event)
    assert _network_attempts == [event]


# --- claim: `archy mcp` serves over stdio and opens no listener -------------------

# Runs the real `archy mcp` command with the interpreter running this test, never the `archy` on
# PATH, which can be a stale install (see tests/test_mcp_protocol.py).
_SERVE_ARGV = [sys.executable, "-c", "from archy.cli import main; main()", "mcp"]


@pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof is needed to list open sockets")
def test_mcp_server_speaks_stdio_and_listens_on_no_port(sandbox):
    proj, _home = sandbox
    proc = subprocess.Popen(
        _SERVE_ARGV,
        cwd=proj,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "safety-test", "version": "0"},
            },
        }
        proc.stdin.write(json.dumps(init) + "\n")
        proc.stdin.flush()
        # An answer on stdout is the stdio transport; another transport never writes here.
        reply = json.loads(_readline_with_timeout(proc.stdout, seconds=20))
        assert reply["id"] == 1 and "serverInfo" in reply["result"]

        listing = subprocess.run(
            ["lsof", "-nP", "-a", "-p", str(proc.pid), "-i"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert "LISTEN" not in listing.stdout, listing.stdout
    finally:
        proc.kill()
        proc.wait(timeout=10)


def _readline_with_timeout(stream, seconds: float) -> str:
    # `selectors` (kqueue/epoll), not `select.select`, which raises once any fd exceeds 1023 and
    # the rest of the suite leaves plenty open.
    with selectors.DefaultSelector() as sel:
        sel.register(stream, selectors.EVENT_READ)
        assert sel.select(seconds), f"no reply on stdout within {seconds}s"
    return stream.readline()


# --- claim: the only subprocess is read-only git ----------------------------------


# Process-spawning names, banned wherever they are reached from the `os`,
# `subprocess` or `asyncio` modules, however those modules are spelled.
_PROCESS_MODULES = frozenset({"os", "subprocess", "asyncio"})
_BANNED_PROCESS_NAME = re.compile(
    r"^(system|popen|Popen|fork|forkpty|posix_spawnp?|spawn\w+|exec(l|le|lp|lpe|v|ve|vp|vpe)"
    r"|create_subprocess_\w+)$"
)


def _process_module_aliases(tree: ast.AST) -> set[str]:
    """Names bound to os / subprocess / asyncio (`import os as o` binds `o`)."""
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update(a.asname or a.name for a in node.names if a.name in _PROCESS_MODULES)
    return aliases


def _banned_attribute(node: ast.AST, aliases: set[str]) -> str | None:
    """`os.system` and the like, on a name a process module was imported as."""
    if not isinstance(node, ast.Attribute) or not isinstance(node.value, ast.Name):
        return None
    if node.value.id not in aliases or not _BANNED_PROCESS_NAME.match(node.attr):
        return None
    return f"{node.value.id}.{node.attr}"


def _banned_imports(node: ast.AST) -> list[str]:
    if not isinstance(node, ast.ImportFrom) or node.level != 0:
        return []
    if node.module not in _PROCESS_MODULES:
        return []
    return [
        f"from {node.module} import {a.name}"
        for a in node.names
        if _BANNED_PROCESS_NAME.match(a.name)
    ]


def _banned_process_uses(tree: ast.AST) -> list[str]:
    """Every spelling of a spawn other than `subprocess.run`, by attribute or import.

    Matches on the NAME, not the receiver spelling: `o.system`, `from os import
    system` and `from asyncio import create_subprocess_exec` are all found.
    `shell=` is banned wherever it appears.
    """
    aliases = _process_module_aliases(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if attribute := _banned_attribute(node, aliases):
            found.append(attribute)
        elif isinstance(node, ast.keyword) and node.arg == "shell":
            found.append("shell=")
        else:
            found.extend(_banned_imports(node))
    return found


def test_only_git_modules_use_subprocess():
    users: set[str] = set()
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if "subprocess" in _imported_top_level_names(tree):
            users.add(path.relative_to(SRC).as_posix())
        assert _banned_process_uses(tree) == [], path
    assert users == SUBPROCESS_MODULES


def _names_subprocess(tree: ast.AST) -> list[str]:
    """Each place the word `subprocess` is used as a name, an attribute, an import or a
    string. Any of them is a way to reach the module, so none is allowed outside the
    gateway: `import subprocess`, `from archy.gitcmd import subprocess`,
    `gitcmd.subprocess.run`, `getattr(x, "subprocess")`, `import_module("subprocess")`."""
    return [found for node in ast.walk(tree) for found in _subprocess_named_by(node)]


# The field of each node kind that holds a name, and what to call a match.
_NAMED_IN = (
    (ast.Name, "id", "name"),
    (ast.Attribute, "attr", "attribute"),
    (ast.Constant, "value", "string"),
)


def _subprocess_named_by(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import | ast.ImportFrom):
        return ["import"] * _imports_of_subprocess(node)
    return [
        label
        for kind, field, label in _NAMED_IN
        if isinstance(node, kind) and getattr(node, field) == "subprocess"
    ]


def _imports_of_subprocess(node: ast.Import | ast.ImportFrom) -> int:
    module = getattr(node, "module", None) or ""
    spellings = [module, *(alias.name for alias in node.names)]
    return sum("subprocess" in spelling.split(".") for spelling in spellings)


@pytest.mark.parametrize(
    "source, expected",
    [
        ("import subprocess\n", ["import"]),
        ("import subprocess as sp\nsp.run(['git'])\n", ["import"]),
        ("from subprocess import run\n", ["import"]),
        ("from subprocess import *\n", ["import"]),
        ("from archy.gitcmd import subprocess\n", ["import"]),
        ("from archy import gitcmd\ngitcmd.subprocess.run(['git'])\n", ["attribute"]),
        ("sp = subprocess\n", ["name"]),
        ("import importlib\nimportlib.import_module('subprocess')\n", ["string"]),
        ("__import__('subprocess')\n", ["string"]),
        ("getattr(gitcmd, 'subprocess')\n", ["string"]),
        # Prose about it, and git's own failure under the gateway's name, reach nothing.
        ('"""Runs no subprocess of its own."""\nfrom archy.gitcmd import GitFailed\n', []),
    ],
)
def test_the_detector_sees_each_way_of_naming_subprocess(source: str, expected: list[str]):
    assert _names_subprocess(ast.parse(source)) == expected


def test_only_the_gateway_names_subprocess():
    """A module that cannot name `subprocess` cannot start git without `git_env()`."""
    by_file = {
        path.relative_to(SRC).as_posix(): _names_subprocess(
            ast.parse(path.read_text(encoding="utf-8"))
        )
        for path in sorted(SRC.rglob("*.py"))
    }
    # The gateway's own uses are found, so an empty rest is not a detector that sees nothing.
    assert "import" in by_file["gitcmd.py"]
    assert "name" in by_file["gitcmd.py"]
    assert {name: found for name, found in by_file.items() if found} == {
        "gitcmd.py": by_file["gitcmd.py"]
    }


@pytest.mark.parametrize(
    "source",
    [
        "import os\nos.system('true')\n",
        "import os as o\no.system('true')\n",
        "from os import system\nsystem('true')\n",
        "import os\nos.spawnvp(os.P_WAIT, 'true', ['true'])\n",
        "import os\nos.posix_spawn('/bin/true', ['true'], {})\n",
        "import os\nos.execvp('true', ['true'])\n",
        "import asyncio\nasyncio.run(asyncio.create_subprocess_exec('true'))\n",
        "from asyncio import create_subprocess_shell\n",
        "import subprocess\nsubprocess.Popen(['true'])\n",
        "import subprocess as sp\nsp.Popen(['true'])\n",
        "import subprocess\nsubprocess.run('true', shell=True)\n",
    ],
)
def test_static_scan_catches_every_spelling_of_a_spawn(source: str):
    assert _banned_process_uses(ast.parse(source)) != []


def test_static_scan_allows_run_and_unrelated_names():
    ok = "import subprocess, platform\nsubprocess.run(['git'])\nplatform.system()\n"
    assert _banned_process_uses(ast.parse(ok)) == []


# `os.system` and friends do not go through `subprocess.run`, so the runtime half
# records them from the audit stream instead of patching one function. Names from
# https://docs.python.org/3.11/library/audit_events.html. Hooks cannot be removed,
# so install once and record only while the matrix runs.
_SPAWN_ARGV_EVENTS = {"subprocess.Popen": 1, "os.posix_spawn": 1}
_FORBIDDEN_SPAWN_EVENTS = frozenset({"os.system", "os.exec", "os.spawn", "os.fork", "os.forkpty"})
_spawn_audit_installed = False
_spawn_audit_active = False
_spawn_records: list[list[str]] = []


def _record_spawn_audit(event: str, args: tuple[object, ...]) -> None:
    if not _spawn_audit_active:
        return
    if event in _SPAWN_ARGV_EVENTS:
        argv = args[_SPAWN_ARGV_EVENTS[event]]
        _spawn_records.append(
            [str(x) for x in argv] if isinstance(argv, (list, tuple)) else [str(argv)]
        )
    elif event in _FORBIDDEN_SPAWN_EVENTS:
        _spawn_records.append([f"<{event}>"])


def _run_matrix_recording_spawns(proj_commands: list[list[str]]) -> list[list[str]]:
    global _spawn_audit_installed, _spawn_audit_active
    assert not _spawn_audit_active, "spawn audit matrix is already running"
    if not _spawn_audit_installed:
        sys.addaudithook(_record_spawn_audit)
        _spawn_audit_installed = True
    _spawn_records.clear()
    try:
        _spawn_audit_active = True
        for cmd in proj_commands:
            result = CliRunner().invoke(main, cmd)
            assert result.exit_code == 0, (cmd, result.output)
    finally:
        _spawn_audit_active = False
    return list(_spawn_records)


def _is_read_only_git_arg(subcommand: str, arg: str) -> bool:
    """Is `arg` one archy may pass to this git subcommand?"""
    if subcommand == "show":
        return (
            arg in {"--no-ext-diff", "--no-textconv", "-s", "--format=%ct"}
            or arg.startswith("HEAD:")
            or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", arg) is not None
        )
    if subcommand == "rev-parse":
        return arg in GIT_REV_PARSE_ARGS or arg.startswith("--since=") or arg.endswith("^{commit}")
    exact = {
        "archive": GIT_ARCHIVE_ARGS,
        "blame": GIT_BLAME_ARGS,
        "config": GIT_CONFIG_ARGS,
        "diff": GIT_DIFF_ARGS,
        "ls-files": GIT_LS_FILES_ARGS,
        "ls-tree": GIT_LS_TREE_ARGS,
    }
    if subcommand in exact:
        return arg in exact[subcommand]
    # What is left is `log`.
    return _is_read_only_log_arg(arg)


def _is_read_only_log_arg(arg: str) -> bool:
    """`log` also takes a date floor and a revision range."""
    if arg.startswith("-"):
        flags = GIT_LOG_ARGS | {"--root", "--no-ext-diff", "--no-textconv"}
        return arg in flags or arg.startswith("--since=")
    return ".." in arg or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", arg) is not None


@pytest.mark.parametrize("arg", ["--output=../x", "--output=a..b", "-o..", "-c"])
def test_a_flag_holding_two_dots_is_not_a_revision_range(arg: str):
    assert not _is_read_only_git_arg("log", arg)
    assert _is_read_only_git_arg("log", "v1..HEAD")


@pytest.mark.parametrize("arg", ["-s", "--format=%ct", "a" * 40, "b" * 64])
def test_show_reads_a_commit_timestamp_without_other_flags(arg: str):
    assert _is_read_only_git_arg("show", arg)


@pytest.mark.parametrize("arg", ["--output=../x", "--format=%x00", "abcdef", "HEAD..HEAD"])
def test_show_still_rejects_other_arguments(arg: str):
    assert not _is_read_only_git_arg("show", arg)


@pytest.mark.parametrize("extra", [["-c", "core.pager=x"], ["--exec-path=/x"]])
def test_an_unexpected_global_option_fails_the_audit(extra: list[str]):
    argv = ["git", "-C", ".", *GIT_GLOBAL_ARGS, *extra, "log"]
    with pytest.raises(AssertionError, match=re.escape(f"{extra[0]!r} in frozenset")):
        _assert_read_only_git([argv])


def _assert_read_only_git(recorded: list[list[str]]) -> None:
    assert recorded, "no subprocess ran, so this test observed nothing"
    start = 3 + len(GIT_GLOBAL_ARGS)
    subcommands = set()
    for argv in recorded:
        assert argv[0] == "git", argv
        assert argv[1] == "-C", argv
        assert argv[3:start] == GIT_GLOBAL_ARGS, argv
        rest = argv[start:]
        # The subcommands that convert contents also carry the emptied lfs filter.
        if rest[: len(GIT_NO_LFS_ARGS)] == GIT_NO_LFS_ARGS:
            rest = rest[len(GIT_NO_LFS_ARGS) :]
        subcommand, args = rest[0], rest[1:]
        assert subcommand in GIT_SUBCOMMANDS, argv
        assert [a for a in args if not _is_read_only_git_arg(subcommand, a)] == [], argv
        subcommands.add(subcommand)
    assert subcommands == GIT_SUBCOMMANDS


_SPAWN_MATRIX = [*READ_ONLY_COMMANDS, ["score", ".", "--record"]]


def test_runtime_subprocesses_are_read_only_git(sandbox):
    _assert_read_only_git(_run_matrix_recording_spawns(_SPAWN_MATRIX))


@pytest.mark.parametrize(
    "spawn",
    [
        lambda: os.system("true"),
        lambda: os.spawnvp(os.P_WAIT, "true", ["true"]),  # ty: ignore[deprecated]
        lambda: asyncio.run(asyncio.create_subprocess_exec("true")),
        lambda: subprocess.check_output(["true"]),
        lambda: subprocess.Popen(["true"]).wait(),
        lambda: subprocess.run(["git", "-C", ".", "push"], check=False),
    ],
    ids=["os.system", "os.spawnvp", "asyncio", "check_output", "Popen", "git-push"],
)
def test_runtime_audit_catches_any_spawn_spelling(sandbox, monkeypatch, spawn):
    """A spawn that bypasses `subprocess.run`, or is not read-only git, must fail the matrix."""
    command = main.commands["check"]
    original = command.callback
    assert original is not None

    def with_spawn(*args, **kwargs):
        spawn()
        return original(*args, **kwargs)

    monkeypatch.setattr(command, "callback", with_spawn)
    recorded = _run_matrix_recording_spawns(_SPAWN_MATRIX)
    # The same matrix passes unmutated (test above), so only the injected spawn can fail it.
    assert any("true" in argv or "push" in argv or argv[0].startswith("<") for argv in recorded)
    with pytest.raises(AssertionError):
        _assert_read_only_git(recorded)


# --- claim: the code archy analyses is parsed, never imported or executed ---------


def test_analysed_code_is_never_executed(sandbox):
    proj, _home = sandbox
    sentinel = proj.parent / "executed.txt"
    (proj / "pkg" / "boom.py").write_text(
        f"open({str(sentinel)!r}, 'w').write('ran')\n"
        "from pkg import b\n\n\ndef h():\n    return b.g()\n"
    )
    (proj / "pkg" / "test_boom.py").write_text(
        f"open({str(sentinel)!r}, 'w').write('ran')\n\n\ndef test_x():\n    assert True\n"
    )
    for cmd in READ_ONLY_COMMANDS:
        assert CliRunner().invoke(main, cmd).exit_code == 0, cmd
    assert _call_every_mcp_tool(proj) >= 14
    # The module really is in the graph, so "not executed" is not "not seen".
    graph = CliRunner().invoke(main, ["graph", ".", "--format", "json"])
    assert "pkg.boom" in graph.output
    assert not sentinel.exists()


# --- claim: these commands write nothing ------------------------------------------


@pytest.mark.parametrize("cmd", READ_ONLY_COMMANDS, ids=lambda c: c[0])
def test_read_only_command_writes_nothing(sandbox, cmd):
    proj, home = sandbox
    before_p, before_h = _snapshot(proj), _snapshot(home)
    result = CliRunner().invoke(main, cmd)
    assert result.exit_code == 0, result.output
    assert _changed(before_p, _snapshot(proj)) == []
    assert _changed(before_h, _snapshot(home)) == []


# --- claim: each writer touches exactly the files the page lists ------------------


def test_snapshot_writes_only_the_baseline(sandbox):
    proj, home = sandbox
    (proj / ".archy" / "baseline.json").unlink()  # the fixture made one; start without it
    before_p, before_h = _snapshot(proj), _snapshot(home)
    assert CliRunner().invoke(main, ["snapshot", "."]).exit_code == 0
    assert _changed(before_p, _snapshot(proj)) == [".archy/baseline.json"]
    assert _changed(before_h, _snapshot(home)) == []


def test_score_record_writes_only_the_history_file(sandbox):
    proj, home = sandbox
    before_p, before_h = _snapshot(proj), _snapshot(home)
    assert CliRunner().invoke(main, ["score", ".", "--record"]).exit_code == 0
    assert _changed(before_p, _snapshot(proj)) == [".archy/history.jsonl"]
    assert _changed(before_h, _snapshot(home)) == []


def test_index_sync_writes_only_the_cache(sandbox):
    proj, home = sandbox
    before_p, before_h = _snapshot(proj), _snapshot(home)
    assert CliRunner().invoke(main, ["index", "sync", "."]).exit_code == 0
    assert _changed(before_p, _snapshot(proj)) == [".archy/index.db"]
    assert _changed(before_h, _snapshot(home)) == []


def test_render_out_writes_only_the_named_file(sandbox):
    proj, home = sandbox
    before_p, before_h = _snapshot(proj), _snapshot(home)
    result = CliRunner().invoke(main, ["render", ".", "--out", "view.html"])
    assert result.exit_code == 0, result.output
    assert _changed(before_p, _snapshot(proj)) == ["view.html"]
    assert _changed(before_h, _snapshot(home)) == []


def _mcp_args(tool, proj: Path) -> dict:
    """Minimal arguments that make each archy MCP tool answer for the fixture project."""
    args: dict = {}
    # By alias, so the same key works on both SDK majors (2.x renamed the attribute).
    if "path" in tool.model_dump(by_alias=True)["inputSchema"].get("properties", {}):
        args["path"] = str(proj)
    if tool.name in {"archy_impact", "archy_affected"}:
        args["files"] = ["pkg/b.py"]
    if tool.name == "archy_module_view":
        args["module"] = "pkg.a"
    if tool.name == "archy_simulate":
        # An empty delta is refused (#684), so propose a real one.
        args["add"] = [{"from": "pkg.b", "to": "pkg.a"}]
    return args


def _call_every_mcp_tool(proj: Path) -> int:
    """Call each MCP tool in-process on `proj`; return how many answered.

    A tool that raises fails the test: swallowing the error is how one tool
    (needing a `module` argument) went uncalled while the page said every tool was.
    `archy_snapshot` goes first so `archy_diff` has a baseline to compare against.
    """
    from archy.mcp import create_server

    server = create_server()
    tools = sorted(asyncio.run(server.list_tools()), key=lambda t: t.name != "archy_snapshot")
    for tool in tools:
        asyncio.run(server.call_tool(tool.name, _mcp_args(tool, proj)))
    time.sleep(0.3)  # let the debounced watcher settle before the caller diffs
    return len(tools)


def test_recording_a_score_appends_to_history_and_writes_nothing_else(sandbox):
    """The one write under a read-only annotation that the page names."""
    from archy.mcp import create_server

    proj, home = sandbox
    server = create_server()
    asyncio.run(server.call_tool("archy_score", {"path": str(proj)}))  # builds the cache
    time.sleep(0.3)
    history = proj / ".archy" / "history.jsonl"
    rows = history.read_text().splitlines() if history.exists() else []
    before_p, before_h = _snapshot(proj), _snapshot(home)

    asyncio.run(server.call_tool("archy_score", {"path": str(proj), "record": True}))
    time.sleep(0.3)

    assert len(history.read_text().splitlines()) == len(rows) + 1
    changed = set(_changed(before_p, _snapshot(proj)))
    assert changed - {".archy/index.db"} == {".archy/history.jsonl"}
    assert _changed(before_h, _snapshot(home)) == []


def test_mcp_tools_write_only_cache_and_baseline(sandbox):
    """Read-only tools may populate the derived cache; only archy_snapshot writes the baseline."""
    from archy.mcp import create_server

    proj, home = sandbox
    (proj / ".archy" / "baseline.json").unlink()  # the fixture made one; start without it
    server = create_server()
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    assert len(tools) >= 14
    # archy_snapshot first, so archy_diff has a baseline and every tool can answer.
    tools = dict(sorted(tools.items(), key=lambda kv: kv[0] != "archy_snapshot"))

    # The page says every tool but archy_snapshot is annotated read-only.
    for name, tool in tools.items():
        assert tool.annotations is not None, name
        read_only = tool.annotations.model_dump(by_alias=True)["readOnlyHint"]
        assert (read_only is False) == (name == "archy_snapshot"), name

    written: set[str] = set()
    for name, tool in tools.items():
        before_p, before_h = _snapshot(proj), _snapshot(home)
        asyncio.run(server.call_tool(name, _mcp_args(tool, proj)))  # must answer, not refuse
        time.sleep(0.3)
        assert _changed(before_h, _snapshot(home)) == [], name
        changed = _changed(before_p, _snapshot(proj))
        allowed = {".archy/index.db", ".archy/.gitignore"} | (
            {".archy/baseline.json"} if name == "archy_snapshot" else set()
        )
        assert set(changed) <= allowed, (name, changed)
        written.update(changed)

    # The writes the page names really happen (a test that never sees them proves nothing).
    assert ".archy/baseline.json" in written
    assert ".archy/index.db" in written
    assert ".archy/.gitignore" in written


GLOBAL_INSTALL_WRITES = [
    ".claude.json",
    ".claude/archy-permissions.json",
    ".claude/settings.json",
    ".codex/config.toml",
    ".config/opencode/opencode.json",
    ".continue/mcpServers/archy.yaml",
    ".copilot/mcp-config.json",
    ".cursor/mcp.json",
    ".gemini/settings.json",
]

LOCAL_INSTALL_WRITES = [
    ".claude/archy-permissions.json",
    ".claude/settings.json",
    ".codex/config.toml",
    ".continue/mcpServers/archy.yaml",
    ".continue/rules/archy.md",
    ".cursor/mcp.json",
    ".cursor/rules/archy.mdc",
    ".gemini/settings.json",
    ".github/copilot-instructions.md",
    ".github/mcp.json",
    ".mcp.json",
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    "opencode.json",
]


def test_install_print_config_writes_nothing(sandbox):
    proj, home = sandbox
    before_p, before_h = _snapshot(proj), _snapshot(home)
    result = CliRunner().invoke(main, ["install", "--print-config", "claude"])
    assert result.exit_code == 0, result.output
    assert _changed(before_p, _snapshot(proj)) == []
    assert _changed(before_h, _snapshot(home)) == []


def test_global_install_writes_exactly_the_listed_files_in_home(sandbox):
    proj, home = sandbox
    before_p = _snapshot(proj)
    result = CliRunner().invoke(main, ["install", "--target", "all", "-y"])
    assert result.exit_code == 0, result.output
    assert _changed({}, _snapshot(home)) == sorted(GLOBAL_INSTALL_WRITES)
    assert _changed(before_p, _snapshot(proj)) == []


def test_local_install_writes_exactly_the_listed_files_in_the_project(sandbox):
    proj, home = sandbox
    before_p = _snapshot(proj)
    result = CliRunner().invoke(main, ["install", "--target", "all", "--location", "local", "-y"])
    assert result.exit_code == 0, result.output
    assert _changed(before_p, _snapshot(proj)) == sorted(LOCAL_INSTALL_WRITES)
    assert _changed({}, _snapshot(home)) == []


def test_uninstall_removes_what_install_added(sandbox):
    proj, home = sandbox
    before_p, before_h = _snapshot(proj), _snapshot(home)
    assert CliRunner().invoke(main, ["install", "--target", "all", "-y"]).exit_code == 0
    assert _snapshot(home) != {}
    result = CliRunner().invoke(main, ["uninstall", "--target", "all", "-y"])
    assert result.exit_code == 0, result.output
    # No other side effects: every path that differs from before the install is one
    # the install list names, in HOME, and the project is untouched (issue #697).
    assert set(_changed(before_h, _snapshot(home))) <= set(GLOBAL_INSTALL_WRITES)
    assert _changed(before_p, _snapshot(proj)) == []
    # Files archy created are gone or no longer mention archy; none is left holding its stanza.
    for rel in GLOBAL_INSTALL_WRITES:
        p = home / rel
        if p.exists():
            assert "archy" not in p.read_text(encoding="utf-8").lower(), rel


# A user's own MCP server, already in the config before archy is installed.
_OTHER_SERVER = {"command": "other-server", "args": ["--stdio"]}


@pytest.mark.parametrize("rel", [".cursor/mcp.json", ".claude.json"])
def test_install_and_uninstall_edit_an_existing_config_in_place(sandbox, rel):
    """docs/SAFETY.md: install edits these files in place and uninstall removes
    archy's entries from them. A file that also holds another server must keep it
    through both, not be replaced or deleted (issue #697)."""
    _proj, home = sandbox
    path = home / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": {"other": _OTHER_SERVER}}), encoding="utf-8")

    assert CliRunner().invoke(main, ["install", "--target", "all", "-y"]).exit_code == 0
    servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers["other"] == _OTHER_SERVER
    assert "archy" in servers

    result = CliRunner().invoke(main, ["uninstall", "--target", "all", "-y"])
    assert result.exit_code == 0, result.output
    assert path.is_file(), f"uninstall deleted {rel}, which held another server"
    servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert servers == {"other": _OTHER_SERVER}

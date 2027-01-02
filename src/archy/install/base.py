"""Adapter base class, install scope, and shared MCP/instruction content.

The installer is a *registry of adapters* (`docs/SPEC_INDEX_AND_INSTALL.md`
Part 4): each adapter knows how to detect its client, where to write that
client's MCP config, and what instruction file the client expects. Adding a
sixth client is a new adapter, not a new binary.

The split that keeps the test pyramid cheap: an adapter's :meth:`plan` returns
:class:`FileAction`s whose ``render`` is a *pure* function from existing file
content to new content. Rendering is what snapshot tests (layer 2) freeze and
contract tests (layer 4) parse back; the filesystem only enters when
:func:`apply_plan` feeds those renders through a :class:`WriteSystem`.

archy:owns        AgentAdapter, FileAction, Scope, apply_plan, apply_uninstall,
                  delete_file, instruction_blocks, instructions_action,
                  instructions_block, is_current_block, local_root,
                  permission_patterns, remove_instructions, render_plan,
                  scoped_dot_dir, seeded_patterns, stamped_version,
                  unrunnable_entry_note, upsert_instructions, windows_dirs,
                  write_rendered
archy:mirrored-by Scope also in archy.simulate_rewrite,
                  delete_file -> archy.install.adapters.continue_,
                  archy.install.permission_record,
                  permission_patterns -> archy.install.merge,
                  archy.install.permission_record,
                  scoped_dot_dir -> archy.install.adapters.continue_,
                  archy.install.adapters.cursor,
                  seeded_patterns -> archy.install.merge,
                  archy.install.permission_record,
                  windows_dirs -> archy.install.adapters.claude,
                  archy.install.adapters.codex, archy.install.adapters.continue_,
                  archy.install.adapters.cursor
"""

from __future__ import annotations

import re
import shutil
from abc import ABC, abstractmethod
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict

from archy import __version__
from archy.install import paths
from archy.install.writer import InstallError, PendingWrites, WriteSystem, check_writable

# The MCP server every adapter wires in. `uvx archy mcp` runs the server over
# stdio without a global install, matching the manual snippet in docs/INSTALL.md and
# the spec's "manual MCP config" block.
MCP_COMMAND = "uvx"
MCP_ARGS: tuple[str, ...] = ("archy", "mcp")


def unrunnable_entry_note() -> str | None:
    """What to tell someone whose machine cannot run the entry install writes.

    The entry is `uvx archy mcp` whatever installed archy, so with `pip` or
    `pipx` and no uv every client is handed a server it cannot start, and each
    shows that in its own way (#1883). Install does not change the entry on its
    own (the default is documented, and a customised entry is kept on a re-run),
    so this names the two ways out.
    """
    if shutil.which(MCP_COMMAND):
        return None
    entry = " ".join((MCP_COMMAND, *MCP_ARGS))
    return (
        f"Warning: `{MCP_COMMAND}` is not on PATH, so the `{entry}` entry cannot start "
        "the server. Install uv (https://docs.astral.sh/uv/), or change the entry to run "
        "an `archy` you have installed (`archy mcp`: the command `archy`, the one "
        "argument `mcp`); a re-run keeps an entry you changed."
    )


# The tools the server exposes. Kept as a flat tuple so the Claude permission
# seed and any future allowlist stay in lockstep with the server. tests/install
# pins this against the server's registered tools so it cannot drift.
TOOL_NAMES: tuple[str, ...] = (
    "archy_score",
    "archy_cycles",
    "archy_check",
    "archy_impact",
    "archy_snapshot",
    "archy_diff",
    "archy_graph",
    "archy_what_to_refactor_next",
    "archy_dsm",
    "archy_simulate",
    "archy_duplicates",
    "archy_conventions",
    "archy_module_view",
    "archy_brief",
    "archy_health",
)

# Server key used both as the MCP stanza key and in the Claude permission
# pattern `mcp__<server_key>__<tool>`.
SERVER_KEY = "archy"

# Agent-facing instructions dropped as each client's rules file (CLAUDE.md
# snippet, .cursor/rules/archy.mdc, ~/.codex/AGENTS.md). Fenced by markers so a
# re-run replaces the block in place rather than appending a duplicate.
INSTRUCTIONS_BEGIN = "<!-- archy:begin -->"
INSTRUCTIONS_END = "<!-- archy:end -->"

INSTRUCTIONS_BODY = """\
## archy (architectural sensor)

archy is wired in as an MCP server. Using it while you work is optional. The
step that gives a verdict is the check after your edits.

After edits, call `archy_diff` with `strict=True` and `since` set to a git ref
(or `baseline` set to a committed baseline file); `strict=True` needs one of
the two. Read `summary.headline` first, then `strict.passed` and
`strict.reason`. A call without `strict` gives no verdict, and with neither
`since` nor `baseline` it compares against the last `archy_snapshot`.

What each lookup answers:

- `archy_impact`: the modules that import a changed file by static imports,
  directly or through others. With `mode='affected'`, the tests a set of
  changed files reaches.
- `archy_check(contracts=True)`: whether the project's import-linter contracts
  are met through intermediaries too, or, where it has none, the `forbid`
  rules in `archy.yaml` (`contracts.derived_from_archy_yaml` says which). Plain
  `archy_check` tests `forbid` rules on DIRECT edges only, so a clean pass
  from it does not answer a reachability question.
- `archy_module_view`: what a module imports from within the project, what in
  the project imports it, and whether it was analysed at all. The two lists
  cover static imports, so while `census_complete` is true an absence there
  is an answer.
- `archy_conventions`: what to name something, which module it goes in, and
  what has to be updated alongside it.

Outputs are structured JSON meant for you to act on, not dashboards for humans.
"""


# Tools the client should go on asking about: a re-run of the snapshot overwrites
# the baseline a later diff is judged against (#1961). A test pins this to the
# tools the server does not annotate as read-only.
ASKS_FIRST: frozenset[str] = frozenset({"archy_snapshot"})


def permission_patterns() -> list[str]:
    """Claude `permissions.allow` names for every archy tool."""
    return [f"mcp__{SERVER_KEY}__{tool}" for tool in TOOL_NAMES]


def seeded_patterns() -> list[str]:
    """The ones install adds to `permissions.allow`."""
    held = {f"mcp__{SERVER_KEY}__{tool}" for tool in ASKS_FIRST}
    return [p for p in permission_patterns() if p not in held]


def instructions_block() -> str:
    """The full marker-fenced instruction block written into a rules file."""
    stamp = f"<!-- archy:version {__version__} -->"
    return f"{INSTRUCTIONS_BEGIN}\n{stamp}\n{INSTRUCTIONS_BODY}{INSTRUCTIONS_END}\n"


_STAMP = re.compile(r"<!-- archy:version (\S+) -->[ \t]*\n")


def is_current_block(body: str) -> bool:
    """Whether a block's text is this archy's, whichever version stamped it."""
    lines = (line.rstrip() for line in _STAMP.sub("", body).split("\n"))
    return "\n".join(lines).strip() == INSTRUCTIONS_BODY.strip()


def stamped_version(body: str) -> str | None:
    """The archy version a block says wrote it, or None for an unstamped block."""
    match = _STAMP.search(body)
    return match[1] if match else None


def instruction_blocks(text: str) -> list[str]:
    """The text between each pair of markers, with `\\n` line endings.

    Raises:
        InstallError: as :func:`_marker_block_range`.
    """
    text = text.replace("\r\n", "\n")
    bodies: list[str] = []
    while (span := _marker_block_range(text)) is not None:
        start, end = span
        inner = text[start + len(INSTRUCTIONS_BEGIN) : end - len(INSTRUCTIONS_END)]
        bodies.append(inner.removeprefix("\n"))
        text = text[end:]
    return bodies


def _drop_leading_newline(text: str) -> str:
    """Drop one leading newline so removing a fenced block doesn't leave a gap."""
    return text[1:] if text.startswith("\n") else text


class _Marker(NamedTuple):
    start: int
    stop: int
    # False when text shares its line on one side: a damaged fence or a quotation,
    # and guessing wrong either way loses lines.
    alone: bool


def _markers(text: str, marker: str) -> list[_Marker]:
    """Each `marker` that may be a fence.

    Alone on its line (whitespace and a BOM aside) it is one, which is how archy
    writes it. With text on both sides it is the user quoting it and is left out
    (#945).
    """
    found: list[_Marker] = []
    for match in re.finditer(re.escape(marker), text):
        line_start = text.rfind("\n", 0, match.start()) + 1
        newline = text.find("\n", match.end())
        before = text[line_start : match.start()].lstrip("\ufeff").strip()
        after = text[match.end() : len(text) if newline == -1 else newline].strip()
        if not before or not after:
            found.append(_Marker(*match.span(), alone=not before and not after))
    return found


def _refuse(text: str, marker: str, at: int, why: str) -> InstallError:
    line = text.count("\n", 0, at) + 1
    return InstallError(f"{marker} at line {line} {why}, then re-run")


def _require_alone(text: str, marker: str, found: _Marker) -> None:
    if not found.alone:
        why = (
            "shares its line with other text; put the marker on a line of its own, "
            "or wrap it in backticks if you are quoting it"
        )
        raise _refuse(text, marker, found.start, why)


def _closing_marker(text: str, ends: list[_Marker], begin: _Marker, limit: int) -> int:
    """Where the block opened at `begin` stops, looking no further than `limit`."""
    close = next((end for end in ends if begin.start < end.start < limit), None)
    if close is None:
        why = (
            f"has no matching {INSTRUCTIONS_END} on a line of its own; delete that marker, "
            "or add the end marker on its own line right after archy's text and before "
            "anything of yours"
        )
        raise _refuse(text, INSTRUCTIONS_BEGIN, begin.start, why)
    _require_alone(text, INSTRUCTIONS_END, close)
    return close.stop


def _marker_block_range(text: str) -> tuple[int, int] | None:
    """Locate the archy-owned marker block.

    An end marker outside any block is left alone however its line looks; see
    :func:`_markers` for which occurrences count.

    Returns:
        (start, end) where end is exclusive.

    Raises:
        InstallError: an opening marker has no closing marker before the next
            opening marker or end of file, so nothing says where archy's text
            stops and the user's begins; or an opening marker, or the one that
            would close a block, shares its line with text.
    """
    begins = _markers(text, INSTRUCTIONS_BEGIN)
    if not begins:
        return None
    for begin in begins:
        _require_alone(text, INSTRUCTIONS_BEGIN, begin)
    ends = _markers(text, INSTRUCTIONS_END)
    limits = [*(begin.start for begin in begins[1:]), len(text)]
    # Every block is checked, not just the one rewritten.
    closes = [
        _closing_marker(text, ends, begin, limit)
        for begin, limit in zip(begins, limits, strict=True)
    ]
    return (begins[0].start, closes[0])


def upsert_instructions(existing: str | None) -> str:
    """Insert or replace the archy instruction block, leaving the rest intact.

    Idempotent: a second call with the first call's output is a no-op. Other
    content in the file (the user's own CLAUDE.md, an existing AGENTS.md) is
    preserved; only the text between the archy markers is rewritten. A block
    :func:`_marker_block_range` refuses raises :class:`InstallError`.
    """
    block = instructions_block()
    if not existing:
        return block
    span = _marker_block_range(existing)
    if span is None:
        sep = "" if existing.endswith("\n") else "\n"
        return f"{existing}{sep}\n{block}"
    start, end = span
    # Same text: left alone, so a release does not rewrite a committed rules file
    # just to move the stamp.
    if is_current_block(instruction_blocks(existing)[0]):
        return existing
    return f"{existing[:start]}{block}{_drop_leading_newline(existing[end:])}"


def remove_instructions(existing: str | None) -> str | None:
    """Inverse of :func:`upsert_instructions`: drop only the archy blocks.

    Returns the file content with every marker-fenced block removed (a bad merge
    can leave two, #1094), preserving everything the user wrote around them.
    Returns ``None`` (signalling "delete the file") when nothing but archy's
    blocks remains, since in that case archy is the only reason the file exists.
    Idempotent and a no-op if no block present, so a user's empty file stays
    (#1106). A block
    :func:`_marker_block_range` refuses raises :class:`InstallError`.
    """
    if existing is None:
        return None
    remainder = existing
    while (span := _marker_block_range(remainder)) is not None:
        remainder = _without_span(remainder, span)
    if remainder == existing:
        return existing
    return None if not remainder.strip() else remainder


def _remove_instructions_for_uninstall(existing: str | None) -> str | None:
    """``remove_instructions`` with the empty-file decision left to the uninstall writer."""
    stripped = remove_instructions(existing)
    return "" if stripped is None and existing is not None else stripped


def _without_span(text: str, span: tuple[int, int]) -> str:
    start, end = span
    before = text[:start]
    # upsert_instructions put one blank line between the user's text and the
    # block; take it back out so a file that ended in a newline round-trips
    # exactly. One that did not gains a newline, which upsert added too (#560).
    if before.endswith("\n\n"):
        before = before[:-1]
    return before + _drop_leading_newline(text[end:])


def delete_file(_existing: str | None) -> None:
    """Unrender for a config file archy owns outright: always removed on uninstall."""
    return None


def instructions_action(path: Path, scope: Scope, *, for_uninstall: bool) -> FileAction:
    """The instruction-block action for ``path``, scoped to where the user opted in.

    A local install writes the block into the project's own rules file, so the
    guidance appears only where archy was chosen. A global install writes
    nothing: a client-wide file is loaded in every project, Python or not, and
    an install that once wrote the block there is cleaned up by ``retire`` (#560).
    Uninstall strips the block and deletes the file only when nothing else is in it,
    for a rules file archy owns as much as for a shared one (#1061). A linked one is
    written through instead.
    """
    return FileAction(
        path=path,
        kind="instructions",
        render=upsert_instructions,
        unrender=_remove_instructions_for_uninstall if for_uninstall else remove_instructions,
        retire=scope is Scope.GLOBAL and not for_uninstall,
    )


def local_root(project_root: Path | None) -> Path:
    """Anchor for local-scope writes: the given project root, or the cwd."""
    return project_root or Path.cwd()


class Scope(str, Enum):
    """Where config is written: every project, or just this one."""

    GLOBAL = "global"
    LOCAL = "local"


def scoped_dot_dir(scope: Scope, project_root: Path | None, name: str) -> Path:
    """`<project>/<name>` for local scope, `~/<name>` for global: the client's config home."""
    if scope is Scope.LOCAL:
        return local_root(project_root) / name
    return paths.home() / name


def windows_dirs(*relative: tuple[str, ...]) -> list[Path]:
    """Each `relative` path under %LOCALAPPDATA%, or none when that is not set (not Windows)."""
    local = paths.local_appdata()
    if local is None:
        return []
    return [local.joinpath(*parts) for parts in relative]


class FileAction(BaseModel):
    """One file archy manages, as paired pure functions over its current text.

    ``render`` (install) takes the file's existing content (``None`` if absent)
    and returns the full new content. ``unrender`` (uninstall) takes the existing
    content and returns either the content with archy's part removed, or ``None``
    to delete the file (used for files archy owns outright). Pairing both
    directions on one object keeps install and uninstall symmetric per file, so a
    new adapter declares both at once. ``kind`` is ``mcp`` / ``instructions`` /
    ``permissions`` for reporting and selective skipping.

    ``retire`` marks an action that runs ``unrender`` at INSTALL time: it strips
    archy's part from a file that already exists and never creates one (#560).
    A file with nothing of archy's in it is left untouched, not rewritten, so a
    user's own text stays byte-identical (a rewrite would normalise CRLF). A file
    that held a block is rewritten: its text is kept, but one that had no trailing
    newline before the block was added ends with one.

    ``hold`` says why a file is to be left exactly as it is, given its text and
    whether this is an uninstall, or returns None to go ahead (#1558). Install's
    ``--force`` drops it. ``added`` gives the text to diff ``render``'s result
    against in a preview, for a file where ``unrender`` cannot tell what install
    adds from what was already there. ``warning`` is a note to report whenever
    the plan is run, about a file this action could not work with.
    """

    model_config = ConfigDict(frozen=True)

    path: Path
    kind: str
    render: Callable[[str | None], str]
    unrender: Callable[[str | None], str | None]
    retire: bool = False
    hold: Callable[[str, bool], str | None] | None = None
    added: Callable[[str | None, str], str] | None = None
    warning: str | None = None

    def held(self, existing: str | None, *, uninstalling: bool) -> str | None:
        """Why this file, now reading ``existing``, is left alone; None when it is not."""
        if self.hold is None or existing is None:
            return None
        return self.hold(existing, uninstalling)


class AgentAdapter(ABC):
    """Detect one agent client and emit its archy config + instructions."""

    id: str
    name: str
    cli_name: str

    # --- detection -------------------------------------------------------
    @abstractmethod
    def config_paths(self, scope: Scope, project_root: Path | None = None) -> list[Path]:
        """MCP-config file(s) this adapter writes at ``scope``.

        ``project_root`` anchors local-scope paths (defaults to the cwd); it is
        ignored for global scope, which is always homedir/AppData anchored.
        """

    def detection_paths(self) -> list[Path]:
        """Files/dirs whose existence signals the client has been set up.

        Defaults to the global-scope config paths' parents; adapters override
        when the meaningful probe is a directory or a different file.
        """
        return [p.parent for p in self.config_paths(Scope.GLOBAL)]

    def mac_app_bundles(self) -> list[Path]:
        """macOS .app fallback probes (used only if CLI + config probes miss)."""
        return []

    def windows_install_dirs(self) -> list[Path]:
        """Windows per-user install-dir fallback probes."""
        return []

    def detect(self) -> bool:
        """Layered probe: CLI on PATH, then config dirs, then OS fallbacks.

        Any hit returns True. This catches "installed but never launched" (CLI
        present, no config yet) and "launched but not on PATH" (Electron apps
        with no CLI), on top of the baseline "has been run" (config exists).
        """
        if self.cli_name and shutil.which(self.cli_name):
            return True
        if any(p.exists() for p in self.detection_paths()):
            return True
        return self._installed_without_config()

    def _installed_without_config(self) -> bool:
        """The OS-specific fallback probes `detect` tries last."""
        if paths.is_macos() and any(p.exists() for p in self.mac_app_bundles()):
            return True
        return bool(paths.is_windows() and any(p.exists() for p in self.windows_install_dirs()))

    # --- planning --------------------------------------------------------
    @abstractmethod
    def plan(
        self,
        scope: Scope,
        *,
        project_root: Path | None = None,
        seed_permissions: bool = True,
        for_uninstall: bool = False,
    ) -> list[FileAction]:
        """The ordered list of file actions for archy at ``scope``.

        ``project_root`` anchors local-scope writes (defaults to cwd).
        ``seed_permissions`` is honored only by adapters whose client supports a
        permission allowlist (Claude today); others ignore it.
        ``for_uninstall`` lets an adapter widen the plan for the reverse pass so
        uninstall stays the exact inverse of install regardless of state that
        changed in between (Claude uses it; others ignore it).
        """


def _check_targets(plan: list[FileAction]) -> None:
    """Refuse a dangling link first. A retire, like uninstall, reads one as absent."""
    for action in plan:
        if not action.retire:
            check_writable(action.path)


def render_plan(plan: list[FileAction], write_system: WriteSystem) -> list[tuple[Path, str | None]]:
    """Render each action against the write system without writing. Returns pairs.

    Content ``None`` means delete the file. An action contributes a pair only when
    it would change something (#1251); a ``retire`` action on an absent file, or
    one holding none of archy's text, yields nothing.

    Each action reads what the ones before it will write: two paths of one plan
    can be one file (#1062).
    """
    _check_targets(plan)
    pending = PendingWrites(write_system)
    rendered: list[tuple[Path, str | None]] = []
    for action in plan:
        pairs = _render_action(action, pending.read_text(action.path))
        write_rendered(pairs, pending)
        rendered.extend(pairs)
    return rendered


def _render_action(action: FileAction, existing: str | None) -> list[tuple[Path, str | None]]:
    """The pair `action` contributes over `existing`, or none when it changes nothing."""
    try:
        content = _installed_content(action, existing)
        return [] if content == existing else [(action.path, content)]
    except InstallError as exc:
        msg = str(exc)
        if str(action.path) not in msg:
            raise InstallError(f"{action.path}: {msg}") from exc
        raise


def _installed_content(action: FileAction, existing: str | None) -> str | None:
    """What install leaves in `action`'s file."""
    if action.held(existing, uninstalling=False) is not None:
        return existing
    if not action.retire:
        return action.render(existing)
    return None if existing is None else action.unrender(existing)


def write_rendered(pairs: list[tuple[Path, str | None]], write_system: WriteSystem) -> list[Path]:
    """Write previously rendered ``(path, content)`` pairs. Returns paths.

    Content ``None`` removes the file.
    """
    written: list[Path] = []
    for path, content in pairs:
        if content is None:
            write_system.remove(path)
        else:
            write_system.write_text(path, content)
        written.append(path)
    return written


def apply_plan(plan: list[FileAction], write_system: WriteSystem) -> list[Path]:
    """Feed each action's pure render through the write system. Returns paths."""
    return write_rendered(render_plan(plan, write_system), write_system)


def _unrender_naming_path(action: FileAction, existing: str) -> str | None:
    """``action.unrender``, with the file named in any refusal."""
    try:
        if action.held(existing, uninstalling=True) is not None:
            return existing
        return action.unrender(existing)
    except InstallError as exc:
        msg = str(exc)
        if str(action.path) not in msg:
            raise InstallError(f"{action.path}: {msg}") from exc
        raise


def apply_uninstall(plan: list[FileAction], write_system: WriteSystem) -> list[Path]:
    """Run each action's ``unrender`` in reverse: strip archy or delete the file.

    A file that does not exist is skipped (uninstall is idempotent), as is one
    ``unrender`` leaves unchanged (#1251). When it returns ``None`` the file is
    removed; otherwise the stripped content is written back. Returns the paths
    actually touched.
    """
    touched: list[Path] = []
    for action in plan:
        existing = write_system.read_text(action.path)
        if existing is None:
            continue
        result = _unrender_naming_path(action, existing)
        if result == existing:
            continue
        if result is None:
            write_system.remove(action.path)
        else:
            write_system.write_text(action.path, result)
        touched.append(action.path)
    return touched

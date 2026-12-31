"""Commands that manage archy itself: `install`, `uninstall` and `index`.

archy:owns        index, index_clear, index_status, index_sync, install, uninstall
archy:gates       exit 1 (param:skipped)
"""

from __future__ import annotations

import difflib
import shlex
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import click
from pydantic import BaseModel, ConfigDict

from archy.cli_app import main, path_argument
from archy.graph_discovery import discover_modules
from archy.graph_models import ScanTooLargeError
from archy.scan_config import graph_kwargs, scan_args
from archy.source_files import exists_or_refuse
from archy.state_paths import guard_state_dir

if TYPE_CHECKING:
    # Type-only: archy.install is imported lazily inside `install` to keep startup cheap.
    from archy.install.base import Scope
    from archy.install.runner import ConfigPreview
    from archy.install.writer import DryRunWriteSystem


@main.group()
def index() -> None:
    """Manage the persistent parse cache at `.archy/index.db`.

    The cache speeds up repeated graph builds by storing each file's parse
    result keyed by content hash; it is a pure optimization and safe to delete.
    """


@index.command("sync")
@path_argument()
def index_sync(path: Path) -> None:
    """Refresh the cache for PATH and report what changed.

    Re-parses only files whose content changed since the last sync, prunes
    entries for deleted files, and leaves the rest untouched.
    """
    from archy.index import default_db_path
    from archy.index import sync as sync_index

    db = default_db_path(path)
    conn = _open_index_or_exit(db, path)
    try:
        scan = scan_args(path)
        limit = scan.pop("max_modules")
        modules = discover_modules(path, **scan)
        # Apply the same scan-size backstop as the graph commands: `index sync`
        # reparses every changed file, so a stray 40k-file vendored dir would
        # wedge here too even though it never builds the graph (#216).
        if limit and len(modules) > limit:
            raise click.ClickException(str(ScanTooLargeError(len(modules), path.resolve(), limit)))
        try:
            _results, stats = sync_index(conn, modules)
        except sqlite3.DatabaseError as exc:
            raise _cache_error(db, path, exc) from exc
    finally:
        conn.close()
    click.echo(
        f"synced {stats.total} module(s): "
        f"{stats.reparsed} reparsed, {stats.unchanged} unchanged, {stats.pruned} pruned."
    )


@index.command("clear")
@path_argument()
def index_clear(path: Path) -> None:
    """Delete the cache database for PATH (the next build cold-rebuilds it)."""
    from archy.index import default_db_path

    db = default_db_path(path)
    # Only the directory: unlinking a linked `index.db` removes the link itself.
    guard_state_dir(db)
    if exists_or_refuse(db):
        db.unlink()
        click.echo(f"removed {db}")
    else:
        click.echo("no cache to remove.")


@index.command("status")
@path_argument()
def index_status(path: Path) -> None:
    """Report the persistent cache's freshness for PATH.

    Diagnostic plumbing demoted off the MCP surface in v0.41 (#267): every
    analysis tool syncs on demand, so an agent rarely needs this mid-task.
    Reports the db location, the cached file
    count, and how far the cache has drifted from the tree: `stale` (cached,
    but the file's stat key changed or its mtime is at or after its last parse
    start, or
    the row is unusable, such as one that is corrupt or written by another archy
    or tree-sitter version, so the next sync does not reuse it as is),
    `missing` (cached, but no longer on disk, so the next sync prunes it) and
    `unindexed` (on disk, not cached yet), plus the cache file's size in bytes.
    The counts compare paths exactly as `archy index sync PATH` does. Nothing is
    parsed, but opening the cache may initialize an empty database or rebuild one
    from an older schema version. `watching` is an MCP-server-only concept and
    does not apply to a one-shot CLI call.
    """
    from archy.index import default_db_path
    from archy.install.registry import all_adapters

    _echo_stale_blocks(all_adapters(), path)
    db = default_db_path(path)
    if not exists_or_refuse(db):
        click.echo(f"no cache at {db} (a build or `archy index sync` will create it).")
        return
    modules = discover_modules(path, **graph_kwargs(path))
    rows = _read_cache_rows(db, path)
    cached = {
        row["path"]: (row["mtime_ns"], row["ctime_ns"], row["ino"], row["size"]) for row in rows
    }
    stale, missing, unindexed = _cache_drift(modules, cached, _unusable_paths(rows))
    click.echo(
        f"cache: {db}\ncached_files: {len(cached)}\n"
        f"stale: {stale}\nmissing: {missing}\nunindexed: {unindexed}\n"
        f"size_bytes: {db.stat().st_size}"
    )


def _read_cache_rows(db: Path, path: Path) -> list[sqlite3.Row]:
    """Every cached file row, with SQLite failures turned into one-line errors."""
    conn = _open_index_or_exit(db, path)
    try:
        return conn.execute(
            "SELECT path, mtime_ns, ctime_ns, ino, size, last_parsed_at_ns, parse_json FROM files"
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        raise _cache_error(db, path, exc) from exc
    finally:
        conn.close()


def _unusable_paths(rows: list[sqlite3.Row]) -> set[str]:
    """Cached paths whose row cannot be reused as is on the next sync."""
    from archy.index import load_cached_parse

    return {
        row["path"]
        for row in rows
        if load_cached_parse(row["parse_json"]) is None
        or row["mtime_ns"] >= row["last_parsed_at_ns"]
    }


def _stat_key(file: Path) -> tuple[int, int, str, int] | None:
    """The stat key the cache stores, or None when the file vanished."""
    try:
        stat = file.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_ctime_ns, str(stat.st_ino), stat.st_size)


def _is_stale(
    key: str, current: tuple[int, int, str, int], cached: dict[str, tuple], unusable: set[str]
) -> bool:
    return key in unusable or cached[key] != current


def _cache_drift(modules, cached: dict[str, tuple], unusable: set[str]) -> tuple[int, int, int]:
    """Count (stale, missing, unindexed) between the cache and the discovered modules."""
    stale = unindexed = 0
    on_disk: set[str] = set()
    for module in modules:
        key = str(module.path)
        current = _stat_key(module.path)
        if current is None:
            continue  # vanished since discovery: a cached row for it counts as missing
        on_disk.add(key)
        if key not in cached:
            unindexed += 1
        elif _is_stale(key, current, cached, unusable):
            stale += 1
    missing = sum(1 for key in cached if key not in on_disk)
    return stale, missing, unindexed


def _open_index_or_exit(db: Path, path: Path) -> sqlite3.Connection:
    """Open the cache, turning SQLite failures into one-line errors."""
    from archy.index import open_index

    try:
        return open_index(db)
    except sqlite3.DatabaseError as exc:
        raise _cache_error(db, path, exc) from exc


def _cache_error(db: Path, path: Path, exc: sqlite3.DatabaseError) -> click.ClickException:
    if db.is_dir():
        return click.ClickException(
            f"cache path {db} is a directory; move it aside before retrying."
        )
    if isinstance(exc, sqlite3.OperationalError):
        # A lock or access failure does not establish corruption; clearing a live
        # database can interfere with the process currently writing it.
        return click.ClickException(f"cannot access cache at {db} ({exc}).")
    # A path that starts with "-" would be read as an option without "--".
    end_of_options = "-- " if str(path).startswith("-") else ""
    return click.ClickException(
        f"corrupt cache at {db} ({exc}); "
        f"run `archy index clear {end_of_options}{shlex.quote(str(path))}` to reset it."
    )


def _agent_target_options(
    *, target_help: str, location_help: str, project_root_help: str, no_permissions_help: str
) -> Callable[[Callable[..., None]], Callable[..., None]]:
    """Declare the shared install/uninstall options with command-specific help."""

    def decorate(command: Callable[..., None]) -> Callable[..., None]:
        options = (
            click.option(
                "--target",
                default="auto",
                show_default=True,
                metavar="auto|all|<id>[,<id>...]",
                help=target_help,
            ),
            click.option(
                "--location",
                type=click.Choice(["global", "local"]),
                default="global",
                show_default=True,
                help=location_help,
            ),
            click.option(
                "--project-root",
                type=click.Path(file_okay=False, path_type=Path),
                default=None,
                help=project_root_help,
            ),
            click.option("--yes", "-y", is_flag=True, help="Skip the confirmation prompt."),
            click.option("--no-permissions", is_flag=True, help=no_permissions_help),
        )
        # Click reverses callback parameters when it creates the command.
        for option in reversed(options):
            command = option(command)
        return command

    return decorate


_SharedOption = str | bool | Path | None


class _TargetArgs(BaseModel):
    """The options `install` and `uninstall` share, grouped into one value."""

    model_config = ConfigDict(frozen=True)

    target: str
    location: str
    project_root: Path | None
    yes: bool
    no_permissions: bool

    @property
    def auto(self) -> bool:
        from archy.install.runner import TARGET_AUTO

        return self.target.strip().lower() == TARGET_AUTO

    @property
    def seed_permissions(self) -> bool:
        return not self.no_permissions


def _scope_of(location: str) -> Scope:
    """Translate the CLI location choice without importing the installer at startup."""
    from archy.install.base import Scope

    return Scope.LOCAL if location == "local" else Scope.GLOBAL


def _require_project_root(args: _TargetArgs) -> None:
    """Refuse a missing local project root before an install or uninstall writes."""
    root = args.project_root
    if args.location != "local" or root is None:
        return
    if not root.exists():
        raise click.BadParameter(
            f"Directory '{root}' does not exist.",
            param_hint="--project-root",
        )


@main.command()
@_agent_target_options(
    target_help="Which agents to configure: auto-detected, all, or a comma list of ids.",
    location_help="Configure for every project (global) or just this one (local).",
    project_root_help="Project root for --location=local writes (defaults to the cwd).",
    no_permissions_help="Do not seed Claude's permission allowlist for the archy tools.",
)
@click.option(
    "--print-config",
    "print_id",
    default=None,
    metavar="<id>",
    help="Print the lines install would write for one agent, then exit.",
)
@click.option(
    "--full",
    is_flag=True,
    help="With --print-config, print each whole file instead of the diff.",
)
@click.option(
    "--force",
    is_flag=True,
    help="Replace an `archy` MCP server entry you have customised.",
)
def install(print_id: str | None, full: bool, force: bool, **shared: _SharedOption) -> None:
    """Wire archy's MCP server into your AI coding agents.

    Detects installed clients (Claude Code, Cursor, Codex CLI, opencode,
    Continue, Copilot CLI, Gemini CLI), writes each one's MCP config and rules
    file, and seeds Claude's permission allowlist. Re-running is idempotent.
    """
    from archy.install.writer import InstallError

    args = _TargetArgs.model_validate(shared)
    if full and print_id is None:
        raise click.UsageError("--full only applies with --print-config.")

    try:
        if print_id is not None:
            _echo_print_config(_PrintRequest(agent=print_id, full=full, force=force), args)
            return
        result = _run_install_confirmed(args, force=force)
    except InstallError as exc:
        raise click.ClickException(str(exc)) from exc

    if result is None:
        return
    _echo_result(result, installing=True)


def _report_skipped(skipped: tuple[str, ...]) -> None:
    for reason in skipped:
        click.echo(f"Skipped {reason}", err=True)
    if skipped:
        raise click.exceptions.Exit(1)


def _echo_install_closing(result) -> None:
    from archy.install.base import MCP_COMMAND, unrunnable_entry_note

    click.echo("Restart your agent client(s) to pick up the archy MCP server.")
    # Only while some client's entry runs it. Pointing the entry at another
    # program is what the warning tells them to do, so it must end the warning;
    # an entry they only pinned or gave an environment still needs it.
    note = unrunnable_entry_note() if result.runs(MCP_COMMAND) else None
    if note:
        click.echo(note, err=True)


def _echo_result(result, *, installing: bool) -> None:
    if result.results:
        verb = "Wrote" if installing else "Cleaned up"
        touched = result.all_paths()
        click.echo(f"{verb} {len(touched)} file(s):")
        for path in touched:
            click.echo(f"  {path}")
        for note in result.all_notes():
            click.echo(note)
        if installing:
            _echo_install_closing(result)
    _report_skipped(result.skipped)


def _echo_stale_blocks(adapters, project_root: Path) -> None:
    """Say which installed instruction blocks are out of date (#1259), on stderr."""
    from archy.install.stale import stale_block_notes

    for note in stale_block_notes(adapters, project_root):
        click.echo(note, err=True)


class _PrintRequest(BaseModel):
    """What `install --print-config` was asked to show."""

    model_config = ConfigDict(frozen=True)

    agent: str
    full: bool
    force: bool


def _echo_print_config(request: _PrintRequest, args: _TargetArgs) -> None:
    """`install --print-config`: show what would be written for one agent."""
    from archy.install.base import local_root
    from archy.install.runner import forced, known_adapter, preview_adapter

    adapter = known_adapter(request.agent)
    if request.force:
        [adapter] = forced([adapter])

    previews = preview_adapter(
        adapter,
        _scope_of(args.location),
        project_root=args.project_root,
        seed_permissions=args.seed_permissions,
    )
    for preview in previews:
        click.echo(f"# {preview.path}")
        click.echo(preview.rendered if request.full else _config_change(preview))
        if preview.note is not None:
            click.echo(preview.note, err=True)
    _echo_stale_blocks([adapter], local_root(args.project_root))


def _run_install_confirmed(args: _TargetArgs, *, force: bool):
    """Run the install, or return None when the user declines the prompt."""
    from archy.install.runner import forced, resolve_targets, run_install

    _require_project_root(args)
    adapters = resolve_targets(args.target)
    if not args.yes and not _confirm_targets(adapters, args.location, "configure"):
        return None
    return run_install(
        forced(adapters) if force else adapters,
        _scope_of(args.location),
        project_root=args.project_root,
        seed_permissions=args.seed_permissions,
        skip_refused=args.auto,
    )


@main.command()
@_agent_target_options(
    target_help="Which agents to clean up: auto-detected, all, or a comma list of ids.",
    location_help="Remove from every project (global) or just this one (local).",
    project_root_help="Project root for --location=local removals (defaults to the cwd).",
    no_permissions_help="Leave Claude's permission allowlist untouched.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Show what would be removed or stripped, then exit without changing anything.",
)
def uninstall(dry_run: bool, **shared: _SharedOption) -> None:
    """Remove archy from your AI coding agents.

    The inverse of `archy install`: strips archy's MCP stanza, permission
    entries, and instruction block from each client's config (leaving the rest
    untouched) and deletes the files archy owns outright. Idempotent.
    """
    from archy.install.writer import InstallError

    args = _TargetArgs.model_validate(shared)
    try:
        result = _uninstall_dry_run(args) if dry_run else _run_uninstall_confirmed(args)
    except InstallError as exc:
        raise click.ClickException(str(exc)) from exc

    if result is None:
        return
    _echo_result(result, installing=False)


def _uninstall_dry_run(args: _TargetArgs) -> None:
    """Echo what `uninstall` would do; always returns None (nothing was removed)."""
    from archy.install.runner import resolve_targets, run_uninstall
    from archy.install.writer import DryRunWriteSystem

    adapters = resolve_targets(args.target)
    ws = DryRunWriteSystem()
    result = run_uninstall(
        adapters,
        _scope_of(args.location),
        project_root=args.project_root,
        seed_permissions=args.seed_permissions,
        skip_refused=args.auto,
        write_system=ws,
    )
    _echo_uninstall_preview(ws, result.all_notes(), skipped=bool(result.skipped))
    _report_skipped(result.skipped)


def _run_uninstall_confirmed(args: _TargetArgs):
    """Run the uninstall, or return None when the user declines the prompt."""
    from archy.install.runner import resolve_targets, run_uninstall

    _require_project_root(args)
    adapters = resolve_targets(args.target)
    if not args.yes and not _confirm_targets(adapters, args.location, "be removed from"):
        return None
    return run_uninstall(
        adapters,
        _scope_of(args.location),
        project_root=args.project_root,
        seed_permissions=args.seed_permissions,
        skip_refused=args.auto,
    )


def _echo_uninstall_preview(ws: DryRunWriteSystem, notes: list[str], *, skipped: bool) -> None:
    """What `uninstall` would delete and strip, once per file (#1041)."""
    for path in dict.fromkeys(ws.removed):
        click.echo(f"delete {path}")
    for path in dict.fromkeys(record.path for record in ws.records):
        click.echo(f"strip  {path}")
    for note in notes:
        click.echo(note)
    if not any((ws.removed, ws.records, notes, skipped)):
        click.echo("Nothing to remove; archy is not installed for these targets.")


def _confirm_targets(adapters, location: str, action: str) -> bool:
    """Preview the affected adapters and prompt before install/uninstall writes.

    Returns False if the user declines (caller should abort). `action` is the
    verb phrase spliced into "archy will {action} ({location}):" -- "configure"
    for install, "be removed from" for uninstall.
    """
    from archy.install.runner import detect_all

    detected = {d.adapter.id for d in detect_all() if d.detected}
    click.echo(f"archy will {action} ({location}):")
    for adapter in adapters:
        mark = "detected" if adapter.id in detected else "not detected"
        click.echo(f"  - {adapter.name} ({adapter.id}, {mark})")
    if not click.confirm("Proceed?", default=True):
        click.echo("Aborted.")
        return False
    return True


def _config_change(preview: ConfigPreview) -> str:
    """The lines archy writes into one file, and a count of what else changes.

    Shared files such as ~/.claude.json hold the user's whole client config,
    other servers' secrets included (#519). Diffing the on-disk file would print
    every line the writer reformats (re-indented JSON, `\\u` escapes, TOML inline
    tables), so archy's lines come from comparing against `without_archy`, the
    user's content in the writer's own format. Only those lines print; every
    other changed line is counted, never shown. A file that does not exist yet
    is archy's own, so it prints whole.
    """
    if preview.existing is None:
        return preview.rendered
    if preview.unchanged:
        return "(no changes)"
    rendered = preview.rendered.split("\n")
    out = ["archy writes these lines (line numbers are in the result):"]
    for start, end in _inserted(preview.without_archy.split("\n"), rendered):
        out.append(f"@@ +{start + 1},{end - start} @@")
        out += [f"+{line}" for line in rendered[start:end]]
    changed = _removed_count(preview.existing.split("\n"), rendered)
    if changed:
        out.append(
            f"# install also changes {changed} other existing line(s) here: formatting, "
            "or an older archy entry it replaces, custom args or env included. "
            "--full prints the whole result."
        )
    return "\n".join(out)


def _matcher(before: list[str], after: list[str]) -> difflib.SequenceMatcher[str]:
    """Match lines ignoring one trailing comma.

    Appending an entry to a JSON object or list adds a comma to the user's
    previous last line; ignoring it keeps that line matched, so it neither
    prints nor pairs off with archy's own closing brace. Lines are split on
    "\\n" alone, so a CRLF file still counts as changed, which it is.
    """
    return difflib.SequenceMatcher(
        None,
        [line.removesuffix(",") for line in before],
        [line.removesuffix(",") for line in after],
        autojunk=False,
    )


def _inserted(before: list[str], after: list[str]) -> list[tuple[int, int]]:
    """Line ranges of `after` that are new relative to `before`."""
    return [
        (j1, j2)
        for tag, _, _, j1, j2 in _matcher(before, after).get_opcodes()
        if tag in ("insert", "replace")
    ]


def _removed_count(before: list[str], after: list[str]) -> int:
    """How many lines of `before` are deleted or rewritten in `after`."""
    return sum(
        i2 - i1
        for tag, i1, i2, _, _ in _matcher(before, after).get_opcodes()
        if tag in ("delete", "replace")
    )

"""Orchestration for `archy install`: detect, select targets, apply plans.

CLI-agnostic on purpose. The Click command in ``archy.cli`` parses flags and
formats output; everything here returns structured results so the same logic is
driven directly by unit tests without going through ``CliRunner``.

archy:owns        AdapterResult, ConfigPreview, Detection, InstallResult, detect_all,
                  forced, known_adapter, plan_for, preview_adapter, preview_config,
                  print_config, resolve_targets, run_install, run_uninstall
archy:mirrored-by ConfigPreview -> archy.cli_install, archy.install,
                  detect_all -> archy.cli_install, archy.install,
                  resolve_targets -> archy.cli_install, archy.install,
                  run_install -> archy.cli_install, archy.install,
                  run_uninstall -> archy.cli_install, archy.install
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.install.base import (
    AgentAdapter,
    FileAction,
    Scope,
    local_root,
    remove_instructions,
    render_plan,
    write_rendered,
)
from archy.install.merge import denied_archy_permission_patterns, mcp_entry_command, nothing_left
from archy.install.registry import all_adapters, get_adapter
from archy.install.writer import (
    DryRunWriteSystem,
    InstallError,
    PendingWrites,
    RealWriteSystem,
    WriteSystem,
    write_target,
)

# Named so callers and tests never depend on the raw "auto"/"all" string literals.
TARGET_AUTO = "auto"
TARGET_ALL = "all"


class Detection(BaseModel):
    """Whether one adapter's client was found on this machine."""

    # arbitrary_types_allowed: `adapter` is an AgentAdapter instance (an ABC),
    # not a pydantic-native type.
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    adapter: AgentAdapter
    detected: bool


class AdapterResult(BaseModel):
    """The files one adapter changed or deleted."""

    model_config = ConfigDict(frozen=True)

    adapter_id: str
    written: tuple[Path, ...] = ()
    notes: tuple[str, ...] = ()
    # The program this client's `archy` server entry runs once install is done,
    # whether archy wrote the entry or kept the user's. None when the client has
    # no entry of its own (Claude with the archy plugin) or on uninstall.
    entry_command: str | None = None


class InstallResult(BaseModel):
    """All files written across the adapters in one install run."""

    model_config = ConfigDict(frozen=True)

    results: tuple[AdapterResult, ...] = ()
    skipped: tuple[str, ...] = ()

    def all_paths(self) -> list[Path]:
        """Each file touched, once, in order.

        Clients can share a file (Codex and OpenCode both use a project's
        `AGENTS.md`), and more than one of them can report it (#1041).
        """
        return list(dict.fromkeys(p for r in self.results for p in r.written))

    def runs(self, command: str) -> bool:
        """Whether any client's `archy` server entry runs `command`."""
        return any(r.entry_command == command for r in self.results)

    def all_notes(self) -> list[str]:
        """Each note once: clients sharing a file each report what was left in it."""
        return list(dict.fromkeys(n for r in self.results for n in r.notes))


def detect_all() -> list[Detection]:
    """Probe every registered adapter. Order matches the registry."""
    return [Detection(adapter=a, detected=a.detect()) for a in all_adapters()]


def resolve_targets(target: str) -> list[AgentAdapter]:
    """Map a ``--target`` value to the adapters to act on.

    - ``auto``  -> only adapters that detect their client on this machine.
    - ``all``   -> every registered adapter, detected or not.
    - ``a,b,c`` -> exactly those adapter ids (detection ignored; explicit intent).

    Raises :class:`InstallError` for an unknown id or an empty ``auto`` result.
    """
    spec = target.strip().lower()
    if spec == TARGET_ALL:
        return list(all_adapters())
    if spec == TARGET_AUTO:
        return _detected_adapters()
    requested = [piece.strip() for piece in spec.split(",") if piece.strip()]
    if not requested:
        raise InstallError("Empty --target. Use auto, all, or a comma list of ids.")
    return [known_adapter(adapter_id) for adapter_id in requested]


def _detected_adapters() -> list[AgentAdapter]:
    """What ``auto`` means here; finding no client at all is an error."""
    detected = [d.adapter for d in detect_all() if d.detected]
    if not detected:
        raise InstallError(
            "No supported agent clients detected. Pass --target=<id> "
            "explicitly or --target=all. Known agents: "
            + ", ".join(a.id for a in all_adapters())
            + "."
        )
    return detected


def known_adapter(adapter_id: str) -> AgentAdapter:
    """`get_adapter`, but an unknown id is the user's input error, not a crash.

    The CLI turns `InstallError` into a clean `Error:` line (#337). `args[0]`
    rather than `str(exc)`, which would wrap the message in quotes.
    """
    try:
        return get_adapter(adapter_id)
    except KeyError as exc:
        raise InstallError(exc.args[0]) from exc


def plan_for(
    adapter: AgentAdapter,
    scope: Scope,
    *,
    project_root: Path | None,
    seed_permissions: bool,
    for_uninstall: bool = False,
) -> list[FileAction]:
    return adapter.plan(
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
        for_uninstall=for_uninstall,
    )


def _forced(plan: list[FileAction]) -> list[FileAction]:
    """``plan`` with nothing held back: what ``--force`` installs."""
    return [action.model_copy(update={"hold": None}) for action in plan]


class _Forced(AgentAdapter):
    """An adapter whose install replaces what it would otherwise leave."""

    def __init__(self, inner: AgentAdapter) -> None:
        self.inner = inner
        self.id, self.name, self.cli_name = inner.id, inner.name, inner.cli_name

    def config_paths(self, scope: Scope, project_root: Path | None = None) -> list[Path]:
        return self.inner.config_paths(scope, project_root)

    def plan(
        self,
        scope: Scope,
        *,
        project_root: Path | None = None,
        seed_permissions: bool = True,
        for_uninstall: bool = False,
    ) -> list[FileAction]:
        return _forced(
            self.inner.plan(
                scope,
                project_root=project_root,
                seed_permissions=seed_permissions,
                for_uninstall=for_uninstall,
            )
        )


def forced(adapters: list[AgentAdapter]) -> list[AgentAdapter]:
    """``adapters`` set to replace a customised `archy` entry on install."""
    return [_Forced(adapter) for adapter in adapters]


def _render_uninstall(
    plan: list[FileAction],
    write_system: WriteSystem,
    errors: list[str],
    notes: list[str],
) -> list[tuple[Path, str | None]]:
    """Prepare uninstall changes without writing, recording refusals for all actions."""
    pending = PendingWrites(write_system)
    rendered: list[tuple[Path, str | None]] = []
    for action in plan:
        try:
            existing = pending.read_text(action.path)
        except InstallError as exc:
            errors.append(str(exc))
            continue
        if existing is None:
            continue
        try:
            reason = action.held(existing, uninstalling=True)
            if reason is not None:
                notes.append(f"{action.path}: {reason}")
                continue
            content = action.unrender(existing)
        except InstallError as exc:
            message = str(exc)
            errors.append(message if str(action.path) in message else f"{action.path}: {message}")
            continue
        if content == existing:
            continue  # nothing of archy's here: neither write nor list it (#1251)
        write_rendered([(action.path, content)], pending)
        rendered.append((action.path, content))
    return rendered


# One adapter's changes and notes, rendered over what earlier adapters will write.
# A refusal goes into the error list instead of being raised.
_Prepare = Callable[
    [list[FileAction], WriteSystem, list[str]],
    tuple[list[tuple[Path, str | None]], tuple[str, ...]],
]


def _prepare_uninstall(
    plan: list[FileAction],
    write_system: WriteSystem,
    errors: list[str],
) -> tuple[list[tuple[Path, str | None]], tuple[str, ...]]:
    notes: list[str] = []
    pairs = _render_uninstall(plan, write_system, errors, notes)
    return pairs, (*notes, *_warnings(plan))


def _prepare_install(
    plan: list[FileAction],
    write_system: WriteSystem,
    errors: list[str],
) -> tuple[list[tuple[Path, str | None]], tuple[str, ...]]:
    try:
        notes = _denied_notes(plan, write_system)
        pairs = render_plan(plan, write_system)
        return pairs, (*notes, *_held_notes(plan, write_system), *_warnings(plan))
    except InstallError as exc:
        errors.append(str(exc))
        return [], ()


def _warnings(plan: list[FileAction]) -> tuple[str, ...]:
    return tuple(action.warning for action in plan if action.warning is not None)


def _held_notes(plan: list[FileAction], write_system: WriteSystem) -> tuple[str, ...]:
    """Say which files install left alone. ``render_plan`` has already parsed them."""
    reasons = (
        (a.path, a.held(write_system.read_text(a.path), uninstalling=False))
        for a in plan
        if a.hold is not None
    )
    return tuple(f"{path}: {reason}" for path, reason in reasons if reason is not None)


def _entry_command(plan: list[FileAction], write_system: WriteSystem) -> str | None:
    """What the client's `archy` server entry runs, read from the file as it will be."""
    commands = (
        mcp_entry_command(write_system.read_text(a.path), a.path.suffix)
        for a in plan
        if a.kind == "mcp"
    )
    return next((command for command in commands if command), None)


def _denied_notes(plan: list[FileAction], write_system: WriteSystem) -> tuple[str, ...]:
    """Say which permissions the user already denies, so install leaves them out."""
    notes: list[str] = []
    for action in plan:
        if action.kind != "permissions":
            continue
        try:
            skipped = denied_archy_permission_patterns(write_system.read_text(action.path))
        except InstallError as exc:
            message = str(exc)
            if str(action.path) not in message:
                raise InstallError(f"{action.path}: {message}") from exc
            raise
        if skipped:
            notes.append("left denied (not added to allow): " + ", ".join(skipped))
    return tuple(notes)


def _outside_project(plan: list[FileAction], scope: Scope, project_root: Path | None) -> list[str]:
    """Why each local-scope target that leaves the project through a link is refused.

    A repository can ship a link at any project path, so local scope never
    writes through one that leaves the project. Global config is the user's own,
    where writing through a dotfile manager's link is wanted (#1009).
    """
    if scope is not Scope.LOCAL:
        return []
    root = Path(os.path.abspath(local_root(project_root)))
    real_root = Path(os.path.realpath(root))
    refusals: list[str] = []
    for action in plan:
        path = Path(os.path.abspath(action.path))
        if not path.is_relative_to(root):
            continue
        resolved = Path(os.path.realpath(path))
        if not resolved.is_relative_to(real_root):
            refusals.append(
                f"{action.path}: resolves to {resolved}, outside the project {real_root}; "
                "a local install changes only files inside the project"
            )
    return list(dict.fromkeys(refusals))


def _run_for_adapters(
    adapters: list[AgentAdapter],
    scope: Scope,
    *,
    project_root: Path | None,
    seed_permissions: bool,
    write_system: WriteSystem | None,
    skip_refused: bool,
    for_uninstall: bool = False,
) -> InstallResult:
    """Plan each adapter and prepare its changes before writing.

    Install (#591) and uninstall (#964) are two-phase: prepare every adapter's
    changes first. Explicit targets stand or fall together. In auto mode a
    refused adapter contributes nothing, even to a later adapter's shared file.
    """
    ws = write_system if write_system is not None else RealWriteSystem()
    pending = PendingWrites(ws)
    prepare: _Prepare = _prepare_uninstall if for_uninstall else _prepare_install
    prepared: list[tuple[str, tuple[str, ...], list[tuple[Path, str | None]], str | None]] = []
    errors: list[str] = []
    plans: list[list[FileAction]] = []
    for adapter in adapters:
        plan = plan_for(
            adapter,
            scope,
            project_root=project_root,
            seed_permissions=seed_permissions,
            for_uninstall=for_uninstall,
        )
        plans.append(plan)
        outside = _outside_project(plan, scope, project_root)
        if outside:
            # Not even read. The adapter contributes nothing, as for any refusal.
            errors.append(f"{adapter.id}: {'; '.join(outside)}")
            continue
        refusals: list[str] = []
        pairs, notes = prepare(plan, pending, refusals)
        if refusals:
            errors.append(f"{adapter.id}: {'; '.join(refusals)}")
            continue
        write_rendered(pairs, pending)
        # After the writes: the entry as this run leaves it, written or kept.
        command = None if for_uninstall else _entry_command(plan, pending)
        prepared.append((adapter.id, notes, pairs, command))

    if errors and not skip_refused:
        raise InstallError("; ".join(errors))

    linked = _linked_files(plans, pending) if for_uninstall else None
    return InstallResult(
        skipped=tuple(errors),
        results=tuple(
            AdapterResult(
                adapter_id=adapter_id,
                written=tuple(write_rendered(_emptied_deleted(pairs, pending, linked), ws)),
                notes=notes,
                entry_command=command,
            )
            for adapter_id, notes, pairs, command in prepared
        ),
    )


_Pairs = list[tuple[Path, str | None]]


def _linked_files(plans: list[list[FileAction]], pending: PendingWrites) -> set[str]:
    """The real files that some client, refused or not, reaches through a link."""
    return {
        pending.key(action.path) for plan in plans for action in plan if action.path.is_symlink()
    }


def _emptied_deleted(pairs: _Pairs, pending: PendingWrites, linked: set[str] | None) -> _Pairs:
    """``pairs`` with the write of a file that ends up holding nothing made a delete.

    Decided once per real file, from what it holds when every client has
    stripped its part (#1885): two clients can reach one file, and a decision
    made as each one renders either deletes a file a later client still writes
    or writes back what an earlier one saw. A file some client reaches through
    a link is never deleted, since that would leave the link dangling, or
    remove the link and leave the file; it is written through, as install does.
    """
    if linked is None:
        return pairs
    return [(path, _unless_emptied(path, content, pending, linked)) for path, content in pairs]


def _unless_emptied(
    path: Path, content: str | None, pending: PendingWrites, linked: set[str]
) -> str | None:
    if content is None or pending.key(path) in linked:
        return content
    # Writes land in order, so the last client to strip the file decides.
    return None if nothing_left(content, path.suffix) else content


def run_install(
    adapters: list[AgentAdapter],
    scope: Scope,
    *,
    project_root: Path | None = None,
    seed_permissions: bool = True,
    write_system: WriteSystem | None = None,
    skip_refused: bool = False,
) -> InstallResult:
    """Apply each adapter's plan through ``write_system`` (real by default)."""
    return _run_for_adapters(
        adapters,
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
        write_system=write_system,
        skip_refused=skip_refused,
    )


def run_uninstall(
    adapters: list[AgentAdapter],
    scope: Scope,
    *,
    project_root: Path | None = None,
    seed_permissions: bool = True,
    write_system: WriteSystem | None = None,
    skip_refused: bool = False,
) -> InstallResult:
    """Reverse each adapter's plan: strip archy from configs, delete owned files.

    ``seed_permissions`` mirrors install so the Claude permission entries that
    install seeded are the ones uninstall removes (pass it through unchanged).
    Reports the paths touched (stripped or deleted) in the same result shape.
    """
    ws = write_system if write_system is not None else RealWriteSystem()
    result = _run_for_adapters(
        adapters,
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
        write_system=ws,
        skip_refused=skip_refused,
        for_uninstall=True,
    )
    if scope is Scope.LOCAL:
        root = Path(os.path.abspath(local_root(project_root)))
        _remove_emptied_dirs(result.all_paths(), root, ws)
    return result


def _remove_emptied_dirs(touched: list[Path], root: Path, write_system: WriteSystem) -> None:
    """Remove the directories uninstall emptied, up to but never including ``root``.

    Install makes `.cursor/rules` or `.continue/mcpServers` to hold a file, and
    in a project an empty one left behind is clutter (#1885). Only a directory
    below the project is tried, and only an empty one goes. A global uninstall
    removes none: a client's own directory under home, or one a variable such
    as `CODEX_HOME` names, is not archy's to take away.
    """
    for path in touched:
        # A file that is still there keeps its directory: only an empty one goes.
        _remove_empty_parents(path, root, write_system)


def _remove_empty_parents(path: Path, root: Path, write_system: WriteSystem) -> None:
    for parent in Path(os.path.abspath(path)).parents:
        if root not in parent.parents or not write_system.remove_empty_dir(parent):
            break


def print_config(
    adapter_id: str,
    scope: Scope,
    *,
    project_root: Path | None = None,
    seed_permissions: bool = True,
) -> list[tuple[Path, str]]:
    """Dry-run a single adapter: return the (path, rendered-content) it would write.

    Renders against the *real* current files (the dry-run system reads disk),
    so the preview reflects the actual merge result, not a fresh snippet.
    """
    previews = preview_config(
        adapter_id, scope, project_root=project_root, seed_permissions=seed_permissions
    )
    return [(p.path, p.rendered) for p in previews]


class ConfigPreview(BaseModel):
    """One file as install would leave it, with what to diff it against.

    ``without_archy`` is ``unrender(rendered)``: the user's content in the
    writer's own formatting, archy's part removed. Diffing it against
    ``rendered`` isolates archy's lines however the writer reformats the rest
    (#519). ``existing`` is the raw on-disk text, line endings kept, or ``None``
    when the file does not exist yet. ``unchanged`` means install would not write
    it: its test ignores line endings, so ``existing`` may still differ (#1251).
    """

    model_config = ConfigDict(frozen=True)

    path: Path
    existing: str | None
    rendered: str
    without_archy: str
    unchanged: bool
    note: str | None = None


def _without_archy(action: FileAction, rendered: str) -> str:
    """``unrender(rendered)``, or for a file archy owns, its non-archy text.

    An owned file's unrender deletes it (``None``). If install keeps user text
    outside a marker block (``upsert_instructions``), that text is the baseline,
    so it never prints; a file with no markers is archy's whole (``""``).
    """
    try:
        stripped = action.unrender(rendered)
    except InstallError:
        # Only an entry install left as the user wrote it cannot be stripped (#1251).
        return rendered
    if stripped is not None:
        return stripped
    kept = remove_instructions(rendered)
    return "" if kept is None or kept == rendered else kept


def _baseline(action: FileAction, existing_text: str | None, rendered: str) -> str:
    """What to diff ``rendered`` against to isolate the lines install adds."""
    if action.added is None:
        return _without_archy(action, rendered)
    return action.added(existing_text, rendered)


def _refuse_if_install_would(action: FileAction, existing_text: str | None) -> None:
    """Run a ``retire`` action's strip so a block install would refuse is refused here too.

    A retire action is a clean-up of an old block, not a file install would leave,
    so it is not previewed; only its refusal (an unclosed marker) is surfaced.
    """
    if existing_text is None:
        return
    try:
        action.unrender(existing_text)
    except InstallError as exc:
        raise InstallError(f"{action.path}: {exc}") from exc


def preview_config(
    adapter_id: str,
    scope: Scope,
    *,
    project_root: Path | None = None,
    seed_permissions: bool = True,
) -> list[ConfigPreview]:
    """Dry-run a single adapter and pair each rendered file with its baselines."""
    return preview_adapter(
        known_adapter(adapter_id),
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
    )


def preview_adapter(
    adapter: AgentAdapter,
    scope: Scope,
    *,
    project_root: Path | None,
    seed_permissions: bool,
) -> list[ConfigPreview]:
    """:func:`preview_config` for an adapter in hand, such as a :func:`forced` one."""
    # Layered as install is, so two paths that are one file preview as one (#1075).
    pending = PendingWrites(DryRunWriteSystem())
    plan = plan_for(
        adapter,
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
    )
    outside = _outside_project(plan, scope, project_root)
    if outside:
        raise InstallError("; ".join(outside))
    previews: list[ConfigPreview] = []
    for action in plan:
        if not action.retire:
            write_target(action.path)
        existing_text = pending.read_text(action.path)
        if action.retire:
            _refuse_if_install_would(action, existing_text)
            continue
        previews.append(_preview_action(action, existing_text, pending))
    return previews


def _preview_action(
    action: FileAction, existing_text: str | None, pending: PendingWrites
) -> ConfigPreview:
    """What install would leave in one file, written to ``pending`` for the next."""
    note = action.warning
    try:
        reason = action.held(existing_text, uninstalling=False)
        if reason is None:
            rendered = action.render(existing_text)
        else:
            rendered, note = existing_text or "", f"{action.path}: {reason}"
    except InstallError as exc:
        msg = str(exc)
        if str(action.path) not in msg:
            raise InstallError(f"{action.path}: {msg}") from exc
        raise
    pending.write_text(action.path, rendered)
    # Bytes, not read_text: universal newlines would hide a CRLF rewrite.
    existing = action.path.read_bytes().decode("utf-8") if action.path.exists() else None
    return ConfigPreview(
        path=action.path,
        existing=existing,
        rendered=rendered,
        without_archy=_baseline(action, existing_text, rendered),
        unchanged=rendered == existing_text,
        note=note,
    )

"""Orchestration for `archy install`: detect, select targets, apply plans.

CLI-agnostic on purpose. The Click command in ``archy.cli`` parses flags and
formats output; everything here returns structured results so the same logic is
driven directly by unit tests without going through ``CliRunner``.

archy:owns        AdapterResult, ConfigPreview, Detection, InstallResult, detect_all,
                  plan_for, preview_config, print_config, resolve_targets, run_install,
                  run_uninstall
archy:mirrored-by ConfigPreview -> archy.cli_install, archy.install,
                  detect_all -> archy.cli_install, archy.install,
                  preview_config -> archy.cli_install, archy.install,
                  resolve_targets -> archy.cli_install, archy.install,
                  run_install -> archy.cli_install, archy.install,
                  run_uninstall -> archy.cli_install, archy.install
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from archy.install.base import (
    AgentAdapter,
    FileAction,
    Scope,
    remove_instructions,
    render_plan,
    write_rendered,
)
from archy.install.merge import denied_archy_permission_patterns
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


class InstallResult(BaseModel):
    """All files written across the adapters in one install run."""

    model_config = ConfigDict(frozen=True)

    results: tuple[AdapterResult, ...] = ()

    def all_paths(self) -> list[Path]:
        """Each file touched, once, in order.

        Clients can share a file (Codex and OpenCode both use a project's
        `AGENTS.md`), and more than one of them can report it (#1041).
        """
        return list(dict.fromkeys(p for r in self.results for p in r.written))

    def all_notes(self) -> list[str]:
        return [n for r in self.results for n in r.notes]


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
    return [_known_adapter(adapter_id) for adapter_id in requested]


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


def _known_adapter(adapter_id: str) -> AgentAdapter:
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


def _render_uninstall(
    plan: list[FileAction],
    write_system: WriteSystem,
    errors: list[str],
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
    [AgentAdapter, list[FileAction], WriteSystem, list[str]],
    tuple[list[tuple[Path, str | None]], tuple[str, ...]],
]


def _prepare_uninstall(
    adapter: AgentAdapter,
    plan: list[FileAction],
    write_system: WriteSystem,
    errors: list[str],
) -> tuple[list[tuple[Path, str | None]], tuple[str, ...]]:
    return _render_uninstall(plan, write_system, errors), ()


def _prepare_install(
    adapter: AgentAdapter,
    plan: list[FileAction],
    write_system: WriteSystem,
    errors: list[str],
) -> tuple[list[tuple[Path, str | None]], tuple[str, ...]]:
    try:
        notes = _denied_notes(plan, write_system)
        return render_plan(plan, write_system), notes
    except InstallError as exc:
        errors.append(f"{adapter.id}: {exc}")
        return [], ()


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


def _run_for_adapters(
    adapters: list[AgentAdapter],
    scope: Scope,
    *,
    project_root: Path | None,
    seed_permissions: bool,
    write_system: WriteSystem | None,
    for_uninstall: bool = False,
) -> InstallResult:
    """Plan each adapter and prepare its changes before writing.

    Install (#591) and uninstall (#964) are two-phase: prepare every adapter's
    changes first, collect every ``InstallError``, and write nothing if any failed.
    """
    ws = write_system if write_system is not None else RealWriteSystem()
    pending = PendingWrites(ws)
    prepare: _Prepare = _prepare_uninstall if for_uninstall else _prepare_install
    prepared: list[tuple[str, tuple[str, ...], list[tuple[Path, str | None]]]] = []
    errors: list[str] = []
    for adapter in adapters:
        plan = plan_for(
            adapter,
            scope,
            project_root=project_root,
            seed_permissions=seed_permissions,
            for_uninstall=for_uninstall,
        )
        pairs, notes = prepare(adapter, plan, pending, errors)
        write_rendered(pairs, pending)
        prepared.append((adapter.id, notes, pairs))

    if errors:
        raise InstallError("; ".join(errors))

    return InstallResult(
        results=tuple(
            AdapterResult(
                adapter_id=adapter_id,
                written=tuple(write_rendered(pairs, ws)),
                notes=notes,
            )
            for adapter_id, notes, pairs in prepared
        )
    )


def run_install(
    adapters: list[AgentAdapter],
    scope: Scope,
    *,
    project_root: Path | None = None,
    seed_permissions: bool = True,
    write_system: WriteSystem | None = None,
) -> InstallResult:
    """Apply each adapter's plan through ``write_system`` (real by default)."""
    return _run_for_adapters(
        adapters,
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
        write_system=write_system,
    )


def run_uninstall(
    adapters: list[AgentAdapter],
    scope: Scope,
    *,
    project_root: Path | None = None,
    seed_permissions: bool = True,
    write_system: WriteSystem | None = None,
) -> InstallResult:
    """Reverse each adapter's plan: strip archy from configs, delete owned files.

    ``seed_permissions`` mirrors install so the Claude permission entries that
    install seeded are the ones uninstall removes (pass it through unchanged).
    Reports the paths touched (stripped or deleted) in the same result shape.
    """
    return _run_for_adapters(
        adapters,
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
        write_system=write_system,
        for_uninstall=True,
    )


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
    adapter = _known_adapter(adapter_id)
    # Layered as install is, so two paths that are one file preview as one (#1075).
    pending = PendingWrites(DryRunWriteSystem())
    plan = plan_for(
        adapter,
        scope,
        project_root=project_root,
        seed_permissions=seed_permissions,
    )
    previews: list[ConfigPreview] = []
    for action in plan:
        if not action.retire:
            write_target(action.path)
        existing_text = pending.read_text(action.path)
        if action.retire:
            _refuse_if_install_would(action, existing_text)
            continue
        try:
            rendered = action.render(existing_text)
        except InstallError as exc:
            msg = str(exc)
            if str(action.path) not in msg:
                raise InstallError(f"{action.path}: {msg}") from exc
            raise
        pending.write_text(action.path, rendered)
        # Bytes, not read_text: universal newlines would hide a CRLF rewrite.
        existing = action.path.read_bytes().decode("utf-8") if action.path.exists() else None
        previews.append(
            ConfigPreview(
                path=action.path,
                existing=existing,
                rendered=rendered,
                without_archy=_without_archy(action, rendered),
                unchanged=rendered == existing_text,
            )
        )
    return previews

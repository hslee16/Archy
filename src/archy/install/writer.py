"""Write systems: the only place the installer touches the filesystem.

Two implementations behind one Protocol, mirroring chezmoi's dry-run
architecture (`docs/SPEC_INSTALL_TESTING.md`, "Dry-run is non-negotiable"):

- :class:`RealWriteSystem` performs atomic writes (temp file + ``os.replace``)
  and is used by layers 3-5 of the test strategy and by the live CLI.
- :class:`DryRunWriteSystem` *reads* the real filesystem (so merge logic is
  exercised against real existing configs) but *discards* writes, recording
  them instead. Layers 1-2 and ``archy install --print-config`` use it.

Keeping every write behind this seam is what lets the slow, OS-specific tests
stay rare: the bulk of the suite drives the pure render functions through the
dry-run system on a single Linux runner.

archy:owns        DryRunWriteSystem, InstallError, PendingWrites, RealWriteSystem,
                  WriteRecord, WriteSystem, check_writable, write_target
archy:mirrored-by DryRunWriteSystem -> archy.cli_install,
                  archy.install.permission_record, archy.install.runner,
                  PendingWrites -> archy.install.base, archy.install.runner,
                  WriteSystem -> archy.install.base, archy.install.runner
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict


class InstallError(Exception):
    """User-facing installer failure. Carries a message safe to print as-is."""


class WriteRecord(BaseModel):
    """A write that a :class:`DryRunWriteSystem` captured instead of performing."""

    model_config = ConfigDict(frozen=True)

    path: Path
    content: str


@runtime_checkable
class WriteSystem(Protocol):
    """Filesystem seam. Reads may hit disk; writes route through the impl."""

    def read_text(self, path: Path) -> str | None:
        """Return the file's text, or ``None`` if it does not exist."""
        ...

    def exists(self, path: Path) -> bool: ...

    def write_text(self, path: Path, content: str) -> None: ...

    def remove(self, path: Path) -> None:
        """Delete the file. A missing file is a no-op (uninstall is idempotent)."""
        ...

    def remove_empty_dir(self, path: Path) -> bool:
        """Remove the directory if it is empty. Says whether it is gone."""
        ...


def write_target(path: Path) -> Path:
    """Return where a write to ``path`` lands: a symlink's target, else ``path``.

    Refuses a dangling link, to the file or to a folder above it, and a target
    that is not a regular file.
    """
    try:
        _refuse_dangling_folder(path)
        target = path.resolve(strict=True) if path.is_symlink() else path
    except (OSError, RuntimeError) as error:
        raise InstallError(f"{path}: cannot resolve write target ({error})") from error
    try:
        mode = target.stat().st_mode
    except FileNotFoundError:
        pass
    except OSError as error:
        raise InstallError(f"{path}: cannot inspect write target {target} ({error})") from error
    else:
        if not stat.S_ISREG(mode):
            kind = "is a directory; " if stat.S_ISDIR(mode) else ""
            raise InstallError(
                f"{path}: target {target} {kind}not a regular file; archy will not edit it"
            )
    return target


def _refuse_dangling_folder(path: Path) -> None:
    """A folder link with nothing behind it cannot be written through. Left to
    the write, it fails with a bare "File exists", or, once another client has
    made the folder under another case, silently drops that client's change (#1077).
    """
    for folder in path.parents:
        if folder.is_symlink() and not folder.exists():
            raise InstallError(
                f"{path}: cannot resolve write target ({folder} is a link to a missing folder)"
            )


def check_writable(path: Path) -> None:
    """Refuse ``path`` when its write target is refused or sits in an unwritable folder."""
    target = write_target(path)
    if target.parent.exists() and not os.access(target.parent, os.W_OK):
        raise InstallError(
            f"{path}: cannot write target {target}: folder {target.parent} is not writable"
        )


def _read_text(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as error:
        raise InstallError(
            f"{path}: not valid UTF-8 ({error.reason} at byte {error.start}); "
            "archy will not edit it"
        ) from error
    except (IsADirectoryError, PermissionError) as error:
        raise _unreadable(path, error) from error
    if text.startswith("\ufeff"):
        raise InstallError(f"{path}: starts with a UTF-8 BOM; archy will not edit it")
    return text


def _unreadable(path: Path, error: OSError) -> InstallError:
    """Why ``path`` could not be opened, telling a directory from a permission."""
    # Not `path.is_dir()`: before Python 3.12 that raises the same error
    # again when the folder above cannot be entered (#1084).
    if isinstance(error, IsADirectoryError) or os.path.isdir(path):
        return InstallError(f"{path}: is a directory; archy will not edit it")
    return InstallError(f"{path}: cannot read ({error})")


def _open_staging(path: Path, target: Path) -> tuple[int | None, tempfile.TemporaryDirectory[str]]:
    """``target``'s current mode, and a private directory next to it to stage in."""
    try:
        mode = None
        if sys.platform != "win32":
            with suppress(FileNotFoundError):
                mode = stat.S_IMODE(target.stat().st_mode)
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = tempfile.TemporaryDirectory(dir=target.parent, prefix=f".{target.name}.")
    except OSError as error:
        raise InstallError(f"{path}: cannot stage write to target {target} ({error})") from error
    return mode, staging


def _stage_file(tmp: Path, content: str, mode: int | None) -> None:
    """Write ``content`` to ``tmp``, carrying the mode of the file it will replace."""
    # An umask can remove owner access from the staging directory too.
    if sys.platform != "win32":
        # Keep setgid, so a new file takes a shared folder's group.
        tmp.parent.chmod(stat.S_IMODE(tmp.parent.stat().st_mode) | 0o700)
    tmp.write_text(content, encoding="utf-8")
    if mode is not None:
        tmp.chmod(mode)


@dataclass
class RealWriteSystem:
    """Atomic, real-filesystem writes. Tracks written and removed paths."""

    written: list[Path] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)

    def read_text(self, path: Path) -> str | None:
        return _read_text(path)

    def exists(self, path: Path) -> bool:
        return path.exists()

    def remove(self, path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            return
        self.removed.append(path)

    def remove_empty_dir(self, path: Path) -> bool:
        # `rmdir` is the test: it refuses a directory with anything in it, a
        # link to one, and one this user may not change.
        try:
            path.rmdir()
        except OSError:
            return False
        return True

    def write_text(self, path: Path, content: str) -> None:
        target = write_target(path)
        # A private directory keeps the temp on the target's filesystem and lets
        # new files inherit the umask without changing process-wide state.
        # Text mode uses the platform's default newline translation, per spec.
        mode, staging = _open_staging(path, target)
        with staging as tmp_dir:
            tmp = Path(tmp_dir) / target.name
            try:
                _stage_file(tmp, content, mode)
            except OSError as error:
                raise InstallError(
                    f"{path}: cannot stage write to target {target} ({error})"
                ) from error
            try:
                os.replace(tmp, target)
            except PermissionError as exc:
                # Windows holds an exclusive handle while an Electron client is
                # running, so the rename onto an open target fails. Surface a
                # clear instruction instead of retrying indefinitely.
                raise InstallError(
                    f"Could not write {path}: the file may be open in a running "
                    "client. Close the client and re-run `archy install`."
                ) from exc
        self.written.append(path)


@dataclass
class DryRunWriteSystem:
    """Reads the real filesystem; captures writes and removals, performs neither."""

    records: list[WriteRecord] = field(default_factory=list)
    removed: list[Path] = field(default_factory=list)

    def read_text(self, path: Path) -> str | None:
        return _read_text(path)

    def exists(self, path: Path) -> bool:
        return path.exists()

    def write_text(self, path: Path, content: str) -> None:
        self.records.append(WriteRecord(path=path, content=content))

    def remove(self, path: Path) -> None:
        self.removed.append(path)

    def remove_empty_dir(self, path: Path) -> bool:
        return False


def _same_file(first: str, second: str) -> bool:
    """Whether two paths are provably one file, which need not exist yet.

    A missing file is the same one when its name is spelled alike and its
    folders are the same folder.
    """
    if first == second:
        return True
    try:
        return os.path.samefile(first, second)
    except OSError:
        folder, name = os.path.split(first)
        other_folder, other_name = os.path.split(second)
        return bool(name) and name == other_name and _same_file(folder, other_folder)


@dataclass
class PendingWrites:
    """`base` as it will read once the changes prepared so far are written.

    Changes are all prepared first and written afterwards. Two can edit one
    file, by a shared path or a link between configs, whether they belong to two
    clients (#1048) or to one client's plan (#1062), so each has to render on top
    of the ones before it. Nothing reaches disk here.
    """

    base: WriteSystem
    changes: dict[str, str] = field(default_factory=dict)

    def read_text(self, path: Path) -> str | None:
        key = self._key(path)
        return self.changes[key] if key in self.changes else self.base.read_text(path)

    def exists(self, path: Path) -> bool:
        return self.read_text(path) is not None

    def write_text(self, path: Path, content: str) -> None:
        self.changes[self._key(path)] = content

    def key(self, path: Path) -> str:
        """The one name of the file ``path`` leads to, whatever link or case spells it."""
        return self._key(path)

    def _key(self, path: Path) -> str:
        """One key per file. `realpath` keeps the case a link was spelled with,
        so on a case-insensitive disk one file can arrive under two spellings.
        Hard links under other names stay apart: a write replaces one of them.
        """
        real = os.path.realpath(path)
        folded = real.casefold()
        for known in self.changes:
            if known.casefold() == folded and _same_file(known, real):
                return known
        return real

    def remove(self, path: Path) -> None:
        # Not hidden from later clients: one that reaches the file through its
        # own link has to find it, and decide to delete, or the link stays behind.
        return

    def remove_empty_dir(self, path: Path) -> bool:
        return False

"""A read-only copy of the project as it stood at a git ref (#905).

`git archive` writes the tree at the ref into a temporary directory, so the
working tree, the index and `.git` are never touched, and there is no worktree
registration to clean up if the run is interrupted: the one thing to remove is the
directory. It is removed when the run returns, raises or is interrupted with Ctrl-C;
a run that is killed (SIGTERM, SIGHUP, SIGKILL) leaves it behind, and a later
checkout using the same temp directory removes it where it can: not on Windows or
where `flock` fails (#1238). An archive leaves out export-ignored
files, gitignored files and submodule contents, all of which the current scan reads, so
`gitcheckout_overlay` adds their Python files back (#1231). The whole repository is extracted, not
just the project folder, so a config or package above the project still resolves.

archy:owns        RefScanError, checkout_at, without_checkout
archy:mirrored-by RefScanError -> archy.diff_since, archy.score_compare
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from archy.gitcheckout_overlay import overlay_unarchived, through_link
from archy.gitcmd import git_command, git_env
from archy.gitlog import require_commit

if sys.platform != "win32":
    import fcntl

_PREFIX = "archy-at-ref-"
# Held with `flock` for as long as the run that made the directory is alive: the
# kernel drops it however the process ends.
_LOCK = ".archy-lock"
# The checkout goes one level down, so no repository folder name can meet the lock's.
_TREE = "tree"


class RefScanError(ValueError):
    """The copy of the project at `ref` could not be scanned.

    `reason` names files relative to the project folder, or to the repository root
    for one above it: the temporary checkout they were read from is gone by the
    time the message is read (#1563).
    """

    def __init__(self, ref: str, reason: str) -> None:
        self.ref, self.reason = ref, reason
        super().__init__(
            f"the project at {ref!r} could not be scanned: {reason}\n"
            "That is the copy at the ref, not the working tree; compare with another ref."
        )


def without_checkout(message: str, folder: Path) -> str:
    """`message` with no path into the temporary checkout that holds `folder`."""
    top = next(
        (p for p in (folder, *folder.parents) if p.parent.parent.name.startswith(_PREFIX)),
        folder,
    )
    # `top.parent` too: a link in the ref may resolve beside the copy, not inside it.
    places = ((folder, "the project"), (top, "the repository"), (top.parent, "the checkout"))
    for place, name in places:
        for spelling in (str(place.resolve()), str(place)):
            message = message.replace(f"{spelling}{os.sep}", "").replace(spelling, name)
    return message


@contextmanager
def checkout_at(root: Path, ref: str) -> Iterator[Path]:
    """The project folder `root` as it was at `ref`, inside a temporary directory.

    Raises ValueError when `root` is not in a git repository, `ref` is not a
    commit, git cannot produce the archive, or it cannot be extracted; the message
    names the cause.
    """
    repo = require_commit(root, ref)
    with _scratch_dir() as scratch:
        # Under the repository's own directory name: a root that is itself a package
        # takes its top-level module name from that directory (#1232).
        top = scratch / _TREE / repo.resolve().name
        top.mkdir(parents=True)
        try:
            _extract(repo, ref, top)
            overlay_unarchived(repo, ref, top)
            _drop_absent_sparse_paths(repo, top)
        except OSError as exc:
            # A link loop in the ref's tree, for one.
            raise RefScanError(ref, without_checkout(str(exc), top)) from exc
        yield top / root.resolve().relative_to(repo.resolve())


@contextmanager
def _scratch_dir() -> Iterator[Path]:
    """A new temporary directory, removed on exit.

    If this run is killed, a later checkout using the same temp directory removes
    it, where locking works (not on Windows).
    """
    _sweep_abandoned(Path(tempfile.gettempdir()))
    scratch = Path(tempfile.mkdtemp(prefix=_PREFIX))
    try:
        with _held_lock(scratch):
            yield scratch
    finally:
        _delete(scratch)


def _delete(scratch: Path) -> None:
    """Remove a checkout directory, its lock last: whatever is left after a kill or a
    failed delete is still marked for a later sweep."""
    tree = scratch / _TREE
    shutil.rmtree(tree, ignore_errors=True)
    if not tree.exists():
        shutil.rmtree(scratch, ignore_errors=True)


def _drop_absent_sparse_paths(repo: Path, extracted: Path) -> None:
    """Remove files this sparse checkout leaves out of the working tree.

    `git archive` exports the full tree at `ref`, but a sparse checkout scans only
    the paths present on disk. A clean sparse tree otherwise looks like it
    resolved every cycle whose member was left out (#1623). A skip-worktree path
    that is still on disk stays, because the current scan can still read it.
    """
    proc = subprocess.run(
        git_command(repo, "ls-files", "-v", "-z"),
        capture_output=True,
        env=git_env(),
    )
    if proc.returncode != 0:
        return
    for entry in proc.stdout.split(b"\0"):
        tag, _, raw = entry.partition(b" ")
        if tag != b"S" or not raw:
            continue
        name = raw.decode("utf-8", "surrogateescape")
        if (repo / name).exists() or through_link(extracted, name):
            continue
        target = extracted / name
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)


@contextmanager
def _held_lock(scratch: Path) -> Iterator[None]:
    """Mark `scratch` as in use. Where locking is unavailable it is left unmarked,
    so no sweep ever removes it."""
    if sys.platform == "win32":
        yield
        return
    pending = scratch / f"{_LOCK}.new"
    with pending.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
        except OSError:
            pass
        else:
            # Renamed only once held, so a sweep never finds it free and in use.
            pending.rename(scratch / _LOCK)
        yield


def _sweep_abandoned(tmp: Path) -> None:
    """Remove this user's checkout directories in `tmp` whose run is gone."""
    if sys.platform == "win32":
        return
    for scratch in tmp.glob(f"{_PREFIX}*"):
        _remove_if_abandoned(scratch)


def _remove_if_abandoned(scratch: Path) -> None:
    if sys.platform == "win32":
        return
    try:
        # The temp directory may be shared; only our own are ours to delete.
        # Not through a link: `_delete` would reach into whatever it points at.
        found = scratch.lstat()
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
            return
        lock = os.open(scratch / _LOCK, os.O_RDWR | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _delete(scratch)
    except OSError:
        pass  # held: its run is still going
    finally:
        os.close(lock)


def _extract(repo: Path, ref: str, into: Path) -> None:
    with tempfile.TemporaryFile() as tarball:
        proc = subprocess.run(
            git_command(repo, "archive", "--format=tar", ref),
            stdout=tarball,
            stderr=subprocess.PIPE,
            errors="surrogateescape",
            env=git_env(),
        )
        if proc.returncode != 0:
            raise ValueError(f"could not read {ref!r} from git: {proc.stderr.strip()}")
        tarball.seek(0)
        try:
            _unpack(tarball, into)
        except tarfile.ReadError as exc:
            # What an empty tree archives to is not a tar `tarfile` can read.
            raise ValueError(
                f"could not extract {ref!r} from git: no readable archive (is its tree empty?)"
            ) from exc
        except (tarfile.TarError, OSError) as exc:
            # The filter refusing a member, such as a link that leaves the tree, or the
            # filesystem refusing one: a name too long, or a file and a directory that
            # differ only in case. Two such FILES raise nothing; one overwrites the other.
            raise ValueError(f"could not extract {ref!r} from git: {_cause(exc, into)}") from exc


def _cause(exc: Exception, into: Path) -> str:
    """Why extraction failed, naming a refused file as the repository does, not the copy."""
    if isinstance(exc, OSError) and exc.filename:
        name = str(exc.filename)
        # The `data` filter resolves paths first, so the copy has two spellings (macOS /var).
        name = without_checkout(name, into)
        return f"{exc.strerror}: {Path(name).as_posix()!r}"
    return without_checkout(str(exc), into)


def _unpack(tarball: IO[bytes], into: Path) -> None:
    with tarfile.open(fileobj=tarball) as archive:
        members = archive.getmembers()
        collision = _find_case_collision(members)
        if collision is not None and _is_case_insensitive(into):
            first, second = collision
            raise tarfile.TarError(f"paths differ only in case: {first!r} and {second!r}")
        # `data` refuses links and paths that leave `into`; older patch releases
        # of 3.10 and 3.11 have no filter argument, so those checks are made here.
        if hasattr(tarfile, "data_filter"):
            archive.extractall(into, members=members, filter="data")
        else:
            _unpack_unfiltered(archive, members, into)


def _unpack_unfiltered(
    archive: tarfile.TarFile, members: list[tarfile.TarInfo], into: Path
) -> None:
    """Extract `members` without letting any of them write outside `into`.

    Files and directories go first, so none is written through a link. Each link is
    then made under real directories only, and all are resolved once all exist,
    since one link can change where another leads.
    """
    links: list[tarfile.TarInfo] = []
    for member in members:
        parts = member.name.split("/")
        if os.path.isabs(member.name) or ".." in parts:
            raise tarfile.TarError(f"{member.name!r} is outside the destination")
        if member.issym():
            if os.path.isabs(member.linkname):
                raise tarfile.TarError(f"{member.name!r} is a link to an absolute path")
            links.append(member)
        elif member.isreg() or member.isdir():
            archive.extract(member, into)
        else:
            raise tarfile.TarError(f"{member.name!r} is a special file")
    for link in links:
        if through_link(into, link.name):
            raise tarfile.TarError(f"{link.name!r} is inside a linked directory")
        archive.extract(link, into)
    inside = into.resolve()
    for link in links:
        if not Path(os.path.realpath(into / link.name)).is_relative_to(inside):
            raise tarfile.TarError(f"{link.name!r} would link outside the destination")


def _find_case_collision(members: list[tarfile.TarInfo]) -> tuple[str, str] | None:
    seen: dict[str, str] = {}
    for member in members:
        if member.type in (tarfile.XGLTYPE, tarfile.XHDTYPE):
            continue
        raw = member.name.rstrip("/")
        if not raw or raw == ".":
            continue
        folded = raw.casefold()
        previous = seen.get(folded)
        if previous is not None and previous != raw:
            return previous, raw
        seen.setdefault(folded, raw)
    return None


def _is_case_insensitive(directory: Path) -> bool:
    probe = directory / ".archy-case-probe"
    upper_probe = directory / ".ARCHY-CASE-PROBE"
    try:
        probe.touch()
        return upper_probe.exists()
    finally:
        probe.unlink(missing_ok=True)

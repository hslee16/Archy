"""A read-only copy of the project as it stood at a git ref (#905).

`git archive` writes the tree at the ref into a temporary directory, so the
working tree, the index and `.git` are never touched, and there is no worktree
registration to clean up if the run is interrupted: the one thing to remove is the
directory, and it is removed on every exit path. An archive leaves out export-ignored
files, gitignored files and submodule contents, all of which the current scan reads, so
`gitcheckout_overlay` adds their Python files back (#1231). The whole repository is extracted, not
just the project folder, so a config or package above the project still resolves.

archy:owns        checkout_at
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from archy.gitcheckout_overlay import overlay_unarchived
from archy.gitlog import require_commit


@contextmanager
def checkout_at(root: Path, ref: str) -> Iterator[Path]:
    """The project folder `root` as it was at `ref`, inside a temporary directory.

    Raises ValueError when `root` is not in a git repository, `ref` is not a
    commit, git cannot produce the archive, or it cannot be extracted; the message
    names the cause.
    """
    repo = require_commit(root, ref)
    scratch = Path(tempfile.mkdtemp(prefix="archy-at-ref-"))
    try:
        # Under the repository's own directory name: a root that is itself a package
        # takes its top-level module name from that directory (#1232).
        top = scratch / repo.resolve().name
        top.mkdir()
        _extract(repo, ref, top)
        overlay_unarchived(repo, ref, top)
        _drop_absent_sparse_paths(repo, top)
        yield top / root.resolve().relative_to(repo.resolve())
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _drop_absent_sparse_paths(repo: Path, extracted: Path) -> None:
    """Remove files this sparse checkout leaves out of the working tree.

    `git archive` exports the full tree at `ref`, but a sparse checkout scans only
    the paths present on disk. A clean sparse tree otherwise looks like it
    resolved every cycle whose member was left out (#1623). A skip-worktree path
    that is still on disk stays, because the current scan can still read it.
    """
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-v", "-z"],
        capture_output=True,
    )
    if proc.returncode != 0:
        return
    for entry in proc.stdout.split(b"\0"):
        tag, _, raw = entry.partition(b" ")
        if tag != b"S" or not raw:
            continue
        name = raw.decode("utf-8", "surrogateescape")
        if (repo / name).exists():
            continue
        target = extracted / name
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)


def _extract(repo: Path, ref: str, into: Path) -> None:
    with tempfile.TemporaryFile() as tarball:
        proc = subprocess.run(
            ["git", "-C", str(repo), "archive", "--format=tar", ref],
            stdout=tarball,
            stderr=subprocess.PIPE,
            errors="surrogateescape",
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
        for copy in (os.path.realpath(into), str(into)):
            name = name.removeprefix(copy + os.sep)
        return f"{exc.strerror}: {Path(name).as_posix()!r}"
    return str(exc)


def _unpack(tarball: IO[bytes], into: Path) -> None:
    with tarfile.open(fileobj=tarball) as archive:
        members = archive.getmembers()
        collision = _find_case_collision(members)
        if collision is not None and _is_case_insensitive(into):
            first, second = collision
            raise tarfile.TarError(f"paths differ only in case: {first!r} and {second!r}")
        # `data` refuses links and paths that leave `into`; older patch releases
        # of 3.10 and 3.11 have no filter argument.
        if hasattr(tarfile, "data_filter"):
            archive.extractall(into, members=members, filter="data")
        else:
            archive.extractall(into, members=members)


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

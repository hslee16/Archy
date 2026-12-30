"""Reading files a scanned repository controls, without blocking or over-reading.

A committed symlink can point at a pipe, a device or a file anywhere on the
machine, so `read_source` opens nothing before it is known to be an ordinary file
of a bounded size. `read_capped` only bounds how much is read, for callers that
vouch for the file type or accept a pipe.

archy:owns        RefusedFileError, read_capped, read_source, read_source_text, refusal
archy:mirrored-by RefusedFileError -> archy.conventions_collect,
                  archy.gitcheckout_overlay, archy.state_paths,
                  read_capped -> archy.layers_config, archy.state_paths,
                  read_source_text -> archy.affected_workspace, archy.entrypoints,
                  archy.health, archy.hotspots, archy.smell_diff,
                  refusal -> archy.contracts, archy.contracts_sources,
                  archy.graph_discovery, archy.layers_config
"""

from __future__ import annotations

import io
import os
import stat
import tokenize
from pathlib import Path

MAX_SOURCE_BYTES = 32 * 1024 * 1024


class RefusedFileError(OSError):
    """A file that exists and is deliberately not read."""


def refusal(path: Path, *, inside: Path | None = None, limit: int = MAX_SOURCE_BYTES) -> str | None:
    """Why `path` must not be read, or None when it may be.

    `inside` is a directory the file, links followed, has to be under. A path
    that cannot be probed is not refused: reading it reports the real error.
    """
    try:
        info = os.stat(path)
        outside = inside is not None and not path.resolve().is_relative_to(inside.resolve())
    except (OSError, RuntimeError):
        return None
    if outside:
        return "it is a symlink to a file outside the scanned directory"
    if not stat.S_ISREG(info.st_mode):
        return "it is not a regular file"
    if info.st_size > limit:
        return _too_large(limit)
    return None


def _too_large(limit: int) -> str:
    return f"it is larger than {limit} bytes"


def read_capped(path: Path, limit: int) -> bytes:
    """The bytes of `path`, refused past `limit`. The caller vouches for the file type."""
    with path.open("rb") as handle:
        return _within(handle.read(limit + 1), limit)


def read_source(path: Path, *, inside: Path | None = None, limit: int = MAX_SOURCE_BYTES) -> bytes:
    """The bytes of a regular file of at most `limit` bytes, else `RefusedFileError`.

    Opened without blocking and checked again on the open descriptor, so a file
    swapped for a pipe after `refusal` still cannot hang the read.
    """
    reason = refusal(path, inside=inside, limit=limit)
    if reason is not None:
        raise RefusedFileError(reason)
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise RefusedFileError("it is not a regular file")
        return _within(handle.read(limit + 1), limit)


def read_source_text(path: Path, *, inside: Path | None = None, python_source: bool = False) -> str:
    """Read UTF-8 with universal newlines, honoring a Python BOM or coding cookie if requested."""
    raw = read_source(path, inside=inside)
    encoding = "utf-8"
    if python_source:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    try:
        text = raw.decode(encoding)
    except LookupError as exc:
        raise ValueError(f"cannot decode source as {encoding}: {exc}") from exc
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _within(data: bytes, limit: int) -> bytes:
    if len(data) > limit:
        raise RefusedFileError(_too_large(limit))
    return data

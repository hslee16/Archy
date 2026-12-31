"""Reading files a scanned repository controls, without blocking or over-reading.

A committed symlink can point at a pipe, a device or a file anywhere on the
machine, so `read_source` opens nothing before it is known to be an ordinary file
of a bounded size. `read_capped` only bounds how much is read, for callers that
vouch for the file type or accept a pipe.

archy:owns        RefusedFileError, exists_or_refuse, parse_expression, parse_python,
                  read_capped, read_source, read_source_text, refusal, require_enterable
archy:mirrored-by RefusedFileError -> archy.conventions_collect,
                  archy.gitcheckout_overlay, archy.state_paths,
                  exists_or_refuse -> archy.cli_install, archy.diff, archy.dsm_io,
                  archy.history, archy.layers_config,
                  read_capped -> archy.layers_config, archy.state_paths,
                  refusal -> archy.contracts, archy.contracts_sources,
                  archy.graph_discovery, archy.layers_config,
                  require_enterable -> archy.contracts, archy.graph_discovery,
                  archy.layers_config
"""

from __future__ import annotations

import ast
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


def require_enterable(directory: Path) -> None:
    """Raise `PermissionError` when `directory` exists but cannot be entered.

    A directory can be listed and still refuse every path under it (mode 0444).
    Until Python 3.14 `Path.exists()` raised for such a path, and that accident
    was the whole refusal; since 3.14 it returns False, so the root scanned as
    empty and scored a vacuous 1.000 (#2229). Only this error is raised: a
    missing path, or a file where a directory was meant, is the caller's to
    report in its own words.
    """
    try:
        # Joined as text: `directory / "."` drops the dot and stats the directory itself.
        os.stat(os.path.join(directory, "."))
    except PermissionError as exc:
        raise PermissionError(exc.errno, exc.strerror, str(directory)) from None
    except OSError:
        return


def exists_or_refuse(path: Path) -> bool:
    """`Path.exists()`, but a path that may not be looked at raises.

    What the method did up to Python 3.13. Since 3.14 it answers False for
    `PermissionError` too, so a history that could not be read was no history,
    and the strict gate passed with nothing to compare (#2229).
    """
    try:
        path.stat()
    except PermissionError:
        raise
    except (OSError, ValueError):
        return False
    return True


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


TOO_DEEP = "too deeply nested or too large to parse"


def parse_python(source: str | bytes) -> ast.Module:
    """`ast.parse`, with every way CPython gives up on a file as a `SyntaxError` (#1871).

    A very long flat expression is not a syntax error to CPython: `1 + 1 + ...`
    with 10,000 terms is a `RecursionError` while the tree is built on 3.11 to
    3.13, and 3,000 nested `lambda:` a `MemoryError` on every version (with
    "Parser stack overflowed" from 3.12 on, and no text before). Each reader of
    Python source already treats a `SyntaxError` as "this file is not read", so
    they are turned into one here and no reader names them itself: three rounds
    of adding the names reader by reader each left some out (#650, #1571, #1751).

    The `MemoryError` is caught round this one call and nowhere wider, so a real
    shortage of memory elsewhere in a scan is not taken for a file's fault. A real
    shortage inside the call cannot be told from the parser's own limit on every
    version, which is why the reason names both: a flat file costs the parser
    several hundred times its size.
    """
    try:
        return ast.parse(source)
    except (RecursionError, MemoryError) as exc:
        raise SyntaxError(TOO_DEEP) from exc


def parse_expression(text: str) -> ast.expr:
    """`parse_python` for one expression."""
    try:
        return ast.parse(text, mode="eval").body
    except (RecursionError, MemoryError) as exc:
        raise SyntaxError(TOO_DEEP) from exc

"""Extraction for a Python whose `tarfile` has no `data` filter.

archy:owns        unpack_unfiltered
"""

from __future__ import annotations

import os
import tarfile
from pathlib import Path

from archy.gitcheckout_overlay import through_link


def unpack_unfiltered(archive: tarfile.TarFile, members: list[tarfile.TarInfo], into: Path) -> None:
    """Extract `members` without letting any of them write outside `into`.

    Files and directories go first, so none is written through a link. Each link is
    then made under real directories only, and all are resolved once all exist,
    since one link can change where another leads.
    """
    links = _unpack_all_but_links(archive, members, into)
    for link in links:
        _make_link(archive, link, into)
    inside = into.resolve()
    for link in links:
        # Not `resolve()`: before 3.13 it raises RuntimeError on a link loop.
        if not Path(os.path.realpath(into / link.name)).is_relative_to(inside):
            raise tarfile.TarError(f"{link.name!r} would link outside the destination")


def _make_link(archive: tarfile.TarFile, link: tarfile.TarInfo, into: Path) -> None:
    """Make `link`, refused when an earlier link already stands in its path."""
    if through_link(into, link.name):
        raise tarfile.TarError(f"{link.name!r} is inside a linked directory")
    archive.extract(link, into)


def _unpack_all_but_links(
    archive: tarfile.TarFile, members: list[tarfile.TarInfo], into: Path
) -> list[tarfile.TarInfo]:
    """Extract the files and directories of `members` and return the links, unmade."""
    links: list[tarfile.TarInfo] = []
    for member in members:
        _refuse_outside_name(member)
        if member.issym():
            links.append(member)
        elif member.isreg() or member.isdir():
            archive.extract(member, into)
        else:
            raise tarfile.TarError(f"{member.name!r} is a special file")
    return links


def _refuse_outside_name(member: tarfile.TarInfo) -> None:
    """Refuse, by text alone, a `..` or absolute member name, or an absolute link target.

    A relative link target is only judged once every link exists, by `unpack_unfiltered`.
    """
    if os.path.isabs(member.name) or ".." in member.name.split("/"):
        raise tarfile.TarError(f"{member.name!r} is outside the destination")
    if member.issym() and os.path.isabs(member.linkname):
        raise tarfile.TarError(f"{member.name!r} is a link to an absolute path")

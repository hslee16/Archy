"""`gitlog._run_git`: the one place git's output is decoded (#1134).

A repo with `core.quotePath=false` prints non-UTF-8 path bytes raw. Decoding them
strictly would raise where every caller promises "no git here" or a ValueError, so
the decode keeps the bytes (`surrogateescape`). A stand-in `git` that prints one
invalid byte stands for such a repo, since not every filesystem can hold the name.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from archy.gitlog import _run_git, parse_name_status_z

posix_only = pytest.mark.skipif(os.name == "nt", reason="the stand-in git is a shell script")


def _fake_git(bin_dir: Path, body: str) -> None:
    exe = bin_dir / "git"
    exe.write_text(f"#!/bin/sh\n{body}\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)


@posix_only
def test_a_non_utf8_byte_in_git_output_is_kept_not_raised(tmp_path: Path, monkeypatch):
    _fake_git(tmp_path, r"printf 'pkg/\377.py\n'")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    out = _run_git(tmp_path, "ls-files").stdout

    assert out == "pkg/\udcff.py\n"
    assert out.encode("utf-8", errors="surrogateescape") == b"pkg/\xff.py\n"  # round-trips


@posix_only
def test_a_failing_git_raises_unless_the_caller_reads_the_exit_code(tmp_path: Path, monkeypatch):
    _fake_git(tmp_path, "exit 3")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")

    with pytest.raises(Exception, match="exit status 3"):
        _run_git(tmp_path, "status")
    assert _run_git(tmp_path, "status", check=False).returncode == 3


def test_parse_name_status_z_keeps_c_quoted_characters_in_paths():
    """#1628: NUL delimiters, not tabs or newlines, bound each record."""
    output = 'R100\0pkg/back\\slash.py\0pkg/q"dir.py\0A\0pkg/tab\tname.py\0A\0pkg/new\nline.py\0'

    entries = parse_name_status_z(output)

    assert [(entry.status, entry.paths) for entry in entries] == [
        ("R100", ("pkg/back\\slash.py", 'pkg/q"dir.py')),
        ("A", ("pkg/tab\tname.py",)),
        ("A", ("pkg/new\nline.py",)),
    ]


def test_parse_name_status_z_groups_entries_under_their_commit():
    first = "a" * 40
    second = "b" * 40
    output = f"{first}\0\nA\0pkg/a.py\0{second}\0\nR100\0pkg/a.py\0pkg/b.py\0"

    entries = parse_name_status_z(output)

    assert [entry.commit for entry in entries] == [first, second]
    assert entries[1].paths == ("pkg/a.py", "pkg/b.py")

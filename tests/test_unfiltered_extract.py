"""Reading a ref on a Python whose `tarfile` has no extraction filter."""

from __future__ import annotations

import io
import os
import tarfile
from pathlib import Path

import pytest

from archy import gitcheckout
from archy.gitcheckout import RefScanError, checkout_at
from tests.git_helpers import git

pytestmark = pytest.mark.skipif("sys.platform == 'win32'", reason="needs symlinks")


@pytest.fixture
def no_data_filter(monkeypatch):
    monkeypatch.delattr(tarfile, "data_filter", raising=False)


def _repo_with_links(tmp_path: Path, links: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / "pkg" / "__init__.py").write_text("")
    for name, target in links.items():
        (repo / name).symlink_to(target)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "one")
    return repo


@pytest.mark.parametrize(
    "links",
    [
        {"pkg/evil.py": "{outside}"},
        {"pkg/evil.py": "../../../../escaped.py"},
        # Inside by its spelling, outside once the first link is followed.
        {"pkg/here": "..", "pkg/out.py": "here/../../escaped.py"},
    ],
    ids=["absolute", "relative", "through-another-link"],
)
def test_a_link_leaving_the_checkout_is_refused(tmp_path: Path, no_data_filter, links):
    outside = tmp_path / "outside.py"
    links = {k: v.format(outside=outside) for k, v in links.items()}
    repo = _repo_with_links(tmp_path, links)

    with pytest.raises(ValueError, match="link"), checkout_at(repo, "HEAD"):
        pass

    assert not outside.exists()


def test_a_link_inside_the_checkout_is_kept_and_not_written_through(tmp_path: Path, no_data_filter):
    repo = _repo_with_links(tmp_path, {"pkg/dangling.py": "missing.py"})

    with checkout_at(repo, "HEAD") as copy:
        assert os.readlink(copy / "pkg" / "dangling.py") == "missing.py"
        assert not (copy / "pkg" / "missing.py").exists()


def _tar(*members: tuple[str, bytes, str]) -> io.BytesIO:
    """A tar of `(name, type, linkname)` members."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name, kind, linkname in members:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, linkname
            archive.addfile(info)
    data.seek(0)
    return data


@pytest.mark.parametrize(
    "members, reason",
    [
        ([("../up.py", tarfile.REGTYPE, "")], "outside the destination"),
        ([("pipe", tarfile.FIFOTYPE, "")], "special file"),
        (
            [("d", tarfile.SYMTYPE, "."), ("d/e", tarfile.SYMTYPE, "..")],
            "inside a linked directory",
        ),
    ],
)
def test_unfiltered_extraction_refuses(tmp_path: Path, no_data_filter, members, reason):
    into = tmp_path / "into"
    into.mkdir()

    with pytest.raises(tarfile.TarError, match=reason):
        gitcheckout._unpack(_tar(*members), into)

    assert [p.name for p in tmp_path.iterdir()] == ["into"]


@pytest.mark.parametrize("name", ["pkg/dangling.py", "linked/new.py"])
def test_the_overlay_writes_through_no_link(tmp_path: Path, name: str):
    outside = tmp_path / "outside"
    outside.mkdir()
    into = tmp_path / "into"
    (into / "pkg").mkdir(parents=True)
    (into / "pkg" / "dangling.py").symlink_to(outside / "made.py")
    (into / "linked").symlink_to(outside)

    from archy.gitcheckout_overlay import _copy_from_disk

    source = tmp_path / "source"
    (source / name).parent.mkdir(parents=True)
    (source / name).write_text("x")
    _copy_from_disk(source, name, into)

    assert list(outside.iterdir()) == []


def test_an_export_ignored_dangling_link_is_not_written_through(tmp_path: Path):
    repo = _repo_with_links(tmp_path, {"pkg/dangling.py": "missing.py"})
    (repo / ".gitattributes").write_text("pkg/dangling.py export-ignore\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "two")

    with checkout_at(repo, "HEAD") as copy:
        assert not (copy / "pkg" / "missing.py").exists()


def test_a_ref_that_cannot_be_extracted_is_not_a_scan_error(tmp_path: Path, no_data_filter):
    repo = _repo_with_links(tmp_path, {"pkg/evil.py": str(tmp_path / "x.py")})

    with pytest.raises(ValueError) as caught, checkout_at(repo, "HEAD"):
        pass

    assert not isinstance(caught.value, RefScanError)
    assert "is a link to an absolute path" in str(caught.value)

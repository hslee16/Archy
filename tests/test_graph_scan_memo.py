"""One discovery reads each directory's links and listing once (#1979)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from archy import graph_scan_memo
from archy.graph import build_graph
from archy.graph_discovery import discover_modules
from archy.graph_scan_memo import listing, resolve, scan_memo


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    for package in ("one", "two"):
        (root / "pkg" / package).mkdir(parents=True)
        (root / "pkg" / package / "__init__.py").write_text("")
        for name in "abc":
            (root / "pkg" / package / f"{name}.py").write_text("")
    (root / "pkg" / "__init__.py").write_text("")
    return root


@pytest.mark.parametrize(
    "spelled",
    [
        "real/m.py",
        "alias/m.py",
        "real/link.py",
        "alias/link.py",
        "alias/../real/m.py",
        "alias/..",
        "dangling",
        "real/absent.py",
    ],
)
def test_resolve_answers_as_path_resolve_does(tmp_path: Path, spelled: str) -> None:
    (tmp_path / "real" / "sub").mkdir(parents=True)
    (tmp_path / "real" / "m.py").write_text("")
    (tmp_path / "alias").symlink_to(tmp_path / "real" / "sub", target_is_directory=True)
    (tmp_path / "real" / "sub" / "m.py").write_text("")
    (tmp_path / "real" / "sub" / "link.py").symlink_to(tmp_path / "real" / "m.py")
    (tmp_path / "real" / "link.py").symlink_to(tmp_path / "real" / "m.py")
    (tmp_path / "dangling").symlink_to(tmp_path / "gone")
    path = tmp_path / spelled

    with scan_memo():
        assert resolve(path) == path.resolve()
        assert resolve(path) == path.resolve()


def test_a_relative_path_is_resolved_against_the_current_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with scan_memo():
        assert resolve(Path("a.py")) == tmp_path.resolve() / "a.py"


def test_nothing_is_remembered_outside_a_memo(tmp_path: Path) -> None:
    for name in ("first", "second"):
        (tmp_path / name).mkdir()
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "first")

    with scan_memo():
        assert resolve(link / "m.py") == (tmp_path / "first").resolve() / "m.py"
    link.unlink()
    link.symlink_to(tmp_path / "second")

    assert resolve(link / "m.py") == (tmp_path / "second").resolve() / "m.py"
    with scan_memo():
        assert resolve(link / "m.py") == (tmp_path / "second").resolve() / "m.py"
    walks: list[int] = []
    for _ in range(2):
        listing("k", lambda: walks.append(1) or [])
    assert len(walks) == 2


def test_a_second_discovery_sees_a_file_added_since_the_first(tmp_path: Path) -> None:
    root = _tree(tmp_path)
    assert "pkg.one.d" not in {m.qualname for m in discover_modules(root)}

    (root / "pkg" / "one" / "d.py").write_text("")

    assert "pkg.one.d" in {m.qualname for m in discover_modules(root)}
    assert "pkg.one.d" in build_graph(root).nodes


def test_one_discovery_walks_the_tree_twice_and_follows_no_plain_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two walks: what cannot be listed, and the one the five pattern searches share."""
    root = _tree(tmp_path).resolve()
    walked: list[str] = []
    followed: list[str] = []
    walk, resolve_path = os.walk, Path.resolve

    def counting_walk(top, *args, **kwargs):
        walked.append(str(top))
        return walk(top, *args, **kwargs)

    def counting_resolve(path: Path, strict: bool = False) -> Path:
        if graph_scan_memo._MEMO.get() is not None:
            caller = sys._getframe(1).f_code.co_name
            # `refusal` is the read guard, which asks the filesystem afresh on purpose.
            if caller != "refusal":
                followed.append(str(path))
        return resolve_path(path, strict=strict)

    monkeypatch.setattr(os, "walk", counting_walk)
    monkeypatch.setattr(Path, "resolve", counting_resolve)
    discover_modules(root)

    assert walked.count(str(root)) == 2
    inside = [p for p in followed if p.startswith(str(root / "pkg"))]
    assert inside == []

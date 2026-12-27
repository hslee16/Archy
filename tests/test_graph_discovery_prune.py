"""Discovery does not walk the directories it always refuses, and finds the same files (#1199).

`_pruned_rglob` is checked against `rglob` plus the per-file `is_ignored_path` filter
on a tree built to hit every rule the pruning has to keep: a user exclusion holding a
package, a hard-skipped name, a soft-skipped name that is and is not a package, a
hidden directory with and without a declared root inside it, a symlinked directory
and a directory called `x.py`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from archy import graph_discovery
from archy.graph_discovery import (
    _pruned_rglob,
    discover_modules,
    is_ignored_path,
)
from archy.graph_models import DEFAULT_IGNORED_DIRS

PATTERNS = ["*.py", "__init__.py", "*.pyi", "*.so"]


def _write(root: Path, rel: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    for rel in (
        "pkg/__init__.py",
        "pkg/a.py",
        "pkg/a.pyi",
        "pkg/ext.so",
        "pkg/sub/__init__.py",
        "pkg/sub/b.py",
        "skipme/__init__.py",  # a user exclusion that holds a package
        "skipme/deep/c.py",
        "node_cache/__pycache__/d.py",  # a hard-skipped name
        "build/out.py",  # soft-skipped, not a package: refused
        "dist/__init__.py",  # soft-skipped but a package: scanned (#518)
        "dist/e.py",
        ".hidden/f.py",  # hidden, nothing declared inside: refused (#743)
        ".agent/work/g.py",  # hidden, but a declared root lies inside it
        ".agent/work/src/__init__.py",
        ".agent/work/src/h.py",
        "x.py/__init__.py",  # a directory whose name matches *.py
        "x.py/i.py",
        "skipme.py/k.py",  # an excluded name that also matches the pattern
        "real/j.py",
    ):
        _write(root, rel)
    os.symlink(root / "real", root / "linked")
    return root


EXCLUDE = frozenset(DEFAULT_IGNORED_DIRS | {"skipme", "skipme.py"})
EXTRA = (".agent/work/src",)


def _kept(root: Path, pattern: str, ignored: frozenset[str], extra: tuple[str, ...]) -> set[Path]:
    return {
        p for p in root.rglob(pattern) if not is_ignored_path(p, ignored, root, extra_roots=extra)
    }


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
@pytest.mark.parametrize("pattern", PATTERNS)
@pytest.mark.parametrize("extra", [(), EXTRA], ids=["no extra roots", "declared root in .agent"])
def test_pruned_walk_keeps_exactly_what_rglob_and_the_filter_keep(tree, pattern, extra):
    pruned = {
        p
        for p in _pruned_rglob(tree, pattern, EXCLUDE, extra)
        if not is_ignored_path(p, EXCLUDE, tree, extra_roots=extra)
    }
    assert pruned == _kept(tree, pattern, EXCLUDE, extra)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_the_fixture_reaches_every_rule_the_pruning_must_keep(tree):
    # Without these the equality above could hold on a tree that tests nothing.
    kept = {p.relative_to(tree).as_posix() for p in _kept(tree, "*.py", EXCLUDE, EXTRA)}
    assert "dist/e.py" in kept, "a soft-skipped name that is a package is scanned"
    assert ".agent/work/src/h.py" in kept, "a hidden directory holding a declared root is kept"
    assert "x.py" in kept, "a directory named like the pattern is yielded"
    assert "build/out.py" not in kept and "skipme/deep/c.py" not in kept
    assert ".hidden/f.py" not in kept and ".agent/work/g.py" not in kept
    assert "linked/j.py" not in kept, "a symlinked directory is not entered, as rglob"


def test_an_excluded_directory_is_never_entered(tree, monkeypatch):
    entered: list[str] = []
    real = os.walk

    def recording(top, *args, **kwargs):
        for folder, subfolders, files in real(top, *args, **kwargs):
            entered.append(Path(folder).relative_to(tree).as_posix())
            yield folder, subfolders, files

    monkeypatch.setattr(graph_discovery.os, "walk", recording)
    _pruned_rglob(tree, "*.py", EXCLUDE, ())
    assert not [e for e in entered if e.split("/")[0] in {"skipme", "build", ".hidden"}]
    assert not [e for e in entered if "__pycache__" in e]
    assert "dist" in entered, "a soft-skipped package is still walked"
    assert "pkg" in entered


def test_discovery_of_the_fixture_is_unchanged(tree):
    modules = discover_modules(tree, ignored_dirs=EXCLUDE, extra_roots=EXTRA)
    names = sorted(m.qualname for m in modules)
    assert "pkg.a" in names and "pkg.sub.b" in names
    # A directory called `skipme.py` is not a module, excluded or not (#1444).
    assert [n for n in names if n.startswith(("skipme", "build"))] == []


def test_a_directory_called_like_a_module_is_not_one(tmp_path):
    """`plain.py/` is not excluded, yet only the file inside it is a module (#1444)."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "plain.py").mkdir()
    (tmp_path / "plain.py" / "inner.py").write_text("")
    (tmp_path / "real.py").write_text("")

    names = sorted(m.qualname for m in discover_modules(tmp_path))

    assert "real" in names, "a real file is still a module"
    assert "plain" not in names

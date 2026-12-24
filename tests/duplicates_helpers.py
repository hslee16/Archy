"""On-disk packages and hand-made clusters shared by the duplicates tests."""

from __future__ import annotations

from pathlib import Path

from archy.complexity import FunctionFeatures
from archy.duplicates import DuplicateGroup, DuplicateMember
from archy.parse_models import FunctionComplexity

COLLECT_BODY = (
    "def {n}(xs):\n    out = []\n    for x in xs:\n        out.append(x)\n    return out\n"
)


def make_pkg(root: Path) -> Path:
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    return pkg


def path_group(*paths: str) -> DuplicateGroup:
    """A cluster whose members live at the given (nonexistent) paths.

    The files need not exist: the path signals are pure-path, and the
    source-reading signals abstain on unreadable files.
    """
    members = tuple(
        DuplicateMember(module=f"m{i}", qualified_name=f"m{i}.f", path=p, line=1)
        for i, p in enumerate(paths)
    )
    return DuplicateGroup(
        shape_hash="h", size=30, member_count=len(members), redundancy=30, members=members
    )


def make_fn(name: str, *, shape: str, size: int, line: int) -> FunctionComplexity:
    return FunctionComplexity(
        name=name.split(".")[-1],
        qualified_name=name,
        line=line,
        cyclomatic=1,
        shape_hash=shape,
        size=size,
    )


def make_feats(*, decorators=(), trivial=False, body="x") -> FunctionFeatures:
    return FunctionFeatures(decorators=decorators, is_trivial=trivial, concrete_hash=body)

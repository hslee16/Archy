"""Fixtures the smell-diff tests share.

`wide(a, b, c, d, e)` has five parameters, so it is exactly one Excess Number of
Function Arguments finding (flagged at 5 or more) and nothing else.
"""

from __future__ import annotations

from pathlib import Path

from archy.smell_compare import SmellDiff, SmellInventory, compare_smells
from archy.smell_diff import collect_smells

ARGS = "Excess Number of Function Arguments"


def wide(name: str, body: str = "return a", *, above: str = "") -> str:
    return f"{above}def {name}(a, b, c, d, e):\n    {body}\n"


def tree(root: Path, files: dict[str, str]) -> SmellInventory:
    root.mkdir(parents=True)
    for rel, source in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(source)
    return collect_smells(root)


def compare(tmp_path: Path, before: dict[str, str], after: dict[str, str]) -> SmellDiff:
    old = tree(tmp_path / "before", before)
    new = tree(tmp_path / "after", after)
    return compare_smells(old, new)


def named(findings) -> list[tuple[str, str, str]]:
    return [(f.path, f.function, f.smell) for f in findings]


def outcome(diff: SmellDiff) -> tuple[list, list]:
    assert diff.compared
    return named(diff.gained), named(diff.cleared)

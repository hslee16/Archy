"""How the archy behind a snapshot read the graph, so a diff can say when two differ (#1184).

Import resolution has changed in several releases (#741, #853, #1150): a baseline
written before such a change and compared after it shows a cycle nobody added.
`GRAPH_SEMANTICS` is bumped when, and only when, a change alters which edges or
cycles an unchanged tree produces, or how those are scored. It is not the package
version, so an ordinary release does not ask anyone to re-baseline. Forgetting to
bump it is the cost of that choice; a change to `graph_resolve.py`, `graph_reexports.py`,
`graph_bindings.py` or `graph_hints.py` that moves a bench or fixture result is
the cue.

A baseline written before this existed has no receipt. That is unknown, not a
mismatch: a note on every old baseline would be noise nobody can act on until
they regenerate it.

archy:owns        ScanReceipt, current_receipt, receipt_from_raw, receipt_mismatches,
                  receipt_to_dict
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

# 1: the resolver as of v0.66.0 (init-less directories, src layouts and implicit
# package-init edges resolve).
# 2: a name a package re-exports lands where CPython takes it from (#1744, #1745).
# 3: under the `src.` rewrite, a subpackage importing itself through its parent stays
# internal (#1277).
# 4: a `.py` file symlink is one module named for its place in the tree (#1575, #1576).
# 5: a call on a parameter or local that shares an imported name is no edge (#1578).
# 6: the modularity axis numbers modules by structure, not name (#1592).
# 7: a `.py` link leading outside the scan, or a file that is not an ordinary one, is
# a module whose source is not read.
# 8: a `.py` link named as a test file or `conftest.py` is a module of its own, even when
# its target is scanned too (#1820).
# 9: more spellings of the `TYPE_CHECKING` guard are read (#1827); a call only a type
# checker follows leaves an edge TYPE_CHECKING-only (#1828); a re-export bound at runtime
# and again under the guard is the runtime one (#1829).
# 10: an import's name is read in NFKC, as Python reads an identifier (#1840).
# 18: the imports after a star in a subscript are read (#1937).
# 19: a dot inside a file's name is read as `%`, so no import reaches it (#1940).
# 20: an import in the body of `if __name__ == "__main__":` is a deferred one (#1941).
# 21: a call-only edge through a deferred import is deferred too (#2276).
# 22: a guarded + deferred import edge has no import-time path (#2247).
# 23: a main guard past the parser's depth cap no longer defers its imports.
GRAPH_SEMANTICS = 23


class ScanReceipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    graph_semantics: int


def current_receipt() -> ScanReceipt:
    return ScanReceipt(graph_semantics=GRAPH_SEMANTICS)


def receipt_to_dict(receipt: ScanReceipt) -> dict[str, object]:
    return receipt.model_dump(mode="json")


def receipt_from_raw(raw: object) -> ScanReceipt | None:
    """The receipt in a snapshot file, or None when it has none or it is unreadable.

    An unreadable receipt reads as unknown rather than failing the whole baseline:
    it is a note, and the findings it sits beside are still good.
    """
    if not isinstance(raw, dict):
        return None
    try:
        return ScanReceipt.model_validate(raw)
    except ValueError:
        return None


def receipt_mismatches(
    baseline: ScanReceipt | None, current: ScanReceipt | None
) -> tuple[str, ...]:
    """The note for a baseline built under other graph semantics; none if the same or unknown."""
    if baseline is None or current is None:
        return ()
    if baseline.graph_semantics == current.graph_semantics:
        return ()
    return (
        f"the baseline was written with graph semantics {baseline.graph_semantics} and this "
        f"archy uses {current.graph_semantics}: how archy reads or scores the graph changed "
        "in between, so a difference below may not be a change in your code",
    )

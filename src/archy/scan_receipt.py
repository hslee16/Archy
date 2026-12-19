"""What shaped the graph a snapshot was taken from, so a diff can say when two differ (#1184).

Import resolution has changed in several releases (#741, #853, #1150): a baseline
written before such a change and compared after it shows a cycle nobody added.
`GRAPH_SEMANTICS` is bumped when, and only when, a change alters which edges or
cycles an unchanged tree produces. It is not the package version, so an ordinary
release does not ask anyone to re-baseline. Forgetting to bump it is the cost of
that choice; a change to `graph_resolve*.py` or `graph_hints.py` that moves a
bench or fixture result is the cue.

A baseline written before this existed has no receipt. That is unknown, not a
mismatch: a note on every old baseline would be noise nobody can act on until
they regenerate it.

archy:owns        ScanReceipt, current_receipt, receipt_from_raw, receipt_mismatches,
                  receipt_to_dict
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from archy.layers_models import LayerConfig

# 1: the resolver as of v0.67 (init-less directories, src layouts and implicit
# package-init edges resolve).
GRAPH_SEMANTICS = 1


class ScanReceipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    graph_semantics: int
    exclude_type_checking_imports: bool


def current_receipt(config: LayerConfig | None) -> ScanReceipt:
    """The receipt for a scan under `config` (None: no archy.yaml, so the default, off)."""
    return ScanReceipt(
        graph_semantics=GRAPH_SEMANTICS,
        exclude_type_checking_imports=bool(config and config.exclude_type_checking_imports),
    )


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
    """Sentences for each way `baseline` was built differently from `current`; none if unknown."""
    if baseline is None or current is None:
        return ()
    notes: list[str] = []
    if baseline.graph_semantics != current.graph_semantics:
        notes.append(
            f"the baseline was written with graph semantics {baseline.graph_semantics} and this "
            f"archy uses {current.graph_semantics}: import resolution changed in between, so a "
            "finding below may not be a change in your code"
        )
    if baseline.exclude_type_checking_imports != current.exclude_type_checking_imports:
        notes.append(
            "the baseline was written with exclude_type_checking_imports "
            f"{str(baseline.exclude_type_checking_imports).lower()} and the tree is scanned with "
            f"{str(current.exclude_type_checking_imports).lower()}, so imports under "
            "`if TYPE_CHECKING:` count differently"
        )
    return tuple(notes)

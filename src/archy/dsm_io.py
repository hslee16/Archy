"""Serialize a DSM to JSON, and read and write DSM snapshots.

archy:owns        dsm_from_dict, read_dsm, render_json, write_dsm
archy:mirrored-by read_dsm -> archy.cli_graph, archy.dsm, archy.mcp_runs_graph,
                  render_json -> archy.cli_graph, archy.dsm
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from pydantic import ValidationError

from archy.dsm_models import DSM, DSMCell, DSMGroup, GroupBy, Weight


def render_json(dsm: DSM) -> dict[str, object]:
    """JSON-serializable dict. Stable key order for diff-friendly output."""
    return {
        "n": len(dsm.ordering),
        "group_by": dsm.group_by,
        "weight": dsm.weight,
        "ordering": list(dsm.ordering),
        "groups": [{"label": g.label, "members": list(g.members)} for g in dsm.groups],
        "cells": [{"row": c.row, "col": c.col, "weight": c.weight} for c in dsm.cells],
        "unparsed_files": list(dsm.unparsed_files),
    }


def dsm_from_dict(payload: dict[str, object]) -> DSM:
    ordering = cast(list[str], payload["ordering"])
    raw_groups = cast(list[dict[str, object]], payload["groups"])
    raw_cells = cast(list[dict[str, object]], payload["cells"])
    return DSM(
        ordering=tuple(ordering),
        unparsed_files=tuple(cast(list[str], payload.get("unparsed_files", []))),
        groups=tuple(
            DSMGroup(
                label=cast(str, g["label"]),
                members=tuple(cast(list[str], g["members"])),
            )
            for g in raw_groups
        ),
        cells=tuple(
            DSMCell(
                row=cast(int, c["row"]),
                col=cast(int, c["col"]),
                weight=cast(float, c["weight"]),
            )
            for c in raw_cells
        ),
        group_by=cast(GroupBy, payload["group_by"]),
        weight=cast(Weight, payload["weight"]),
    )


def write_dsm(dsm: DSM, path: Path) -> None:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(render_json(dsm), indent=2, sort_keys=True))


def read_dsm(path: Path) -> DSM | None:
    """Load a DSM snapshot, or None when `path` does not exist.

    A file that is not a DSM snapshot raises ValueError. The message names
    the path and the reason, and tells the caller to write one with
    `archy dsm --format json`.
    """
    import json

    if not path.exists():
        return None
    if path.is_dir():
        raise ValueError(
            f"{path} is a directory, not a DSM snapshot (write one with `archy dsm --format json`)"
        )
    try:
        return dsm_from_dict(json.loads(path.read_text()))
    except (ValueError, RecursionError, KeyError, TypeError, ValidationError) as exc:
        if isinstance(exc, KeyError):
            missing = exc.args[0] if exc.args else exc
            reason = f"missing {missing!r}"
        else:
            reason = str(exc)
        raise ValueError(
            f"{path} is not a DSM snapshot (write one with `archy dsm --format json`): {reason}"
        ) from exc

"""Serialize a DSM to JSON, and read and write DSM snapshots.

archy:owns        dsm_from_dict, read_dsm, render_json, write_dsm
archy:mirrored-by read_dsm -> archy.cli_graph, archy.dsm, archy.mcp_runs_graph,
                  render_json -> archy.cli_graph, archy.dsm
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import cast

from pydantic import ValidationError

from archy.dsm_models import DSM, DSMCell, DSMGroup, GroupBy, Weight
from archy.source_files import exists_or_refuse
from archy.state_paths import UnsafeStatePathError, read_saved, reject_forging_strings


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
        "unreadable_dirs": list(dsm.unreadable_dirs),
    }


def _read_cell(raw: object, index: int, size: int) -> DSMCell:
    if not isinstance(raw, dict):
        raise ValueError(f"cell {index}: expected an object")

    cell = cast(dict[str, object], raw)

    def position(axis: str) -> int:
        value = cell.get(axis)
        if type(value) is not int or not 0 <= value < size:
            raise ValueError(f"cell {index}: invalid {axis} index {value!r}")
        return value

    row, col = position("row"), position("col")
    weight = cell.get("weight")
    if isinstance(weight, bool) or not isinstance(weight, (int, float)):
        raise ValueError(f"cell {index}: weight must be a finite number")
    try:
        finite = math.isfinite(weight)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"cell {index}: weight must be a finite number")
    return DSMCell(row=row, col=col, weight=weight)


def dsm_from_dict(payload: dict[str, object]) -> DSM:
    ordering = payload["ordering"]
    if not isinstance(ordering, list) or not all(isinstance(name, str) for name in ordering):
        raise ValueError("ordering must be a list of module names")
    raw_groups = cast(list[dict[str, object]], payload["groups"])
    raw_cells = payload["cells"]
    if not isinstance(raw_cells, list):
        raise ValueError("cells must be a list")
    return DSM(
        ordering=tuple(cast(list[str], ordering)),
        unparsed_files=tuple(cast(list[str], payload.get("unparsed_files", []))),
        groups=tuple(
            DSMGroup(
                label=cast(str, g["label"]),
                members=tuple(cast(list[str], g["members"])),
            )
            for g in raw_groups
        ),
        cells=tuple(_read_cell(c, i, len(ordering)) for i, c in enumerate(raw_cells)),
        group_by=cast(GroupBy, payload["group_by"]),
        weight=cast(Weight, payload["weight"]),
    )


_HOW_TO_WRITE_ONE = (
    "write one with `archy dsm --format json`, or save what `archy_dsm` returns "
    'with response_format="full"'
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

    if not exists_or_refuse(path):
        return None
    if path.is_dir():
        raise ValueError(f"{path} is a directory, not a DSM snapshot ({_HOW_TO_WRITE_ONE})")
    saved = read_saved(path)
    try:
        loaded = json.loads(saved)
        # An MCP client may save the `structuredContent` wrapper, `{"result": ...}`.
        return dsm_from_dict(reject_forging_strings(path, loaded.get("result", loaded)))
    except UnsafeStatePathError:
        raise  # already says why
    except (
        ValueError,
        RecursionError,
        KeyError,
        TypeError,
        AttributeError,
        ValidationError,
    ) as exc:
        raise _not_a_snapshot(path, exc) from exc


def _not_a_snapshot(path: Path, exc: Exception) -> ValueError:
    if isinstance(exc, KeyError):
        missing = exc.args[0] if exc.args else exc
        reason = f"missing {missing!r}"
    else:
        reason = str(exc)
    return ValueError(f"{path} is not a DSM snapshot ({_HOW_TO_WRITE_ONE}): {reason}")

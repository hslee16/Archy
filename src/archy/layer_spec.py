"""One layer as `archy.yaml` names it, and what its patterns can be.

A leaf, so the matcher and the pattern checks need not load the whole config model.

archy:owns        LayerSpec, is_floating_pattern
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class LayerSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    patterns: tuple[str, ...]
    # `external: true`: `patterns` is filled from the scanned graph (`layers_open`).
    external: bool = False
    # Names its patterns do not take: third-party packages only a `**.` pattern
    # matched, which the open layer keeps (`layers_open`).
    not_names: frozenset[str] = frozenset()


_FLOATING_PREFIX = "**."


def is_floating_pattern(pattern: str) -> bool:
    """True for a pattern that starts with `**.`: it has no fixed root package."""
    return pattern.startswith(_FLOATING_PREFIX)

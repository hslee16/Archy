"""One layer as `archy.yaml` names it, and what its patterns can be.

A leaf, so the matcher and the pattern checks need not load the whole config model.

archy:owns        LayerSpec, is_floating_pattern
archy:mirrored-by LayerSpec -> archy.layers, archy.layers_config, archy.layers_match,
                  archy.layers_models, bench.greenfield_eval,
                  is_floating_pattern -> archy.contracts, archy.layers,
                  archy.layers_check, archy.layers_match, archy.layers_patterns
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class LayerSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    patterns: tuple[str, ...]


_FLOATING_PREFIX = "**."


def is_floating_pattern(pattern: str) -> bool:
    """True for a pattern that starts with `**.`: it has no fixed root package."""
    return pattern.startswith(_FLOATING_PREFIX)

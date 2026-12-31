"""Dotted-name glob matching: which layer a module belongs to.

archy:owns        match_layer
archy:mirrored-by _compile_pattern -> archy.layers, bench.q1b_layers_check,
                  match_layer -> archy.diff, archy.layers, archy.layers_check,
                  archy.simulate_move, archy.strict_coverage
"""

from __future__ import annotations

import re

from archy.glob_match import GlobBuilder, GlobMatcher
from archy.graph_models import LayerConfigError
from archy.layer_spec import _FLOATING_PREFIX, LayerSpec, is_floating_pattern


def match_layer(qualname: str, layers: tuple[LayerSpec, ...]) -> str | None:
    """Return the layer name covering `qualname`, or None if unlayered.

    Layers are expected to be disjoint. That is checked here at runtime (the
    walk collects all matches and raises if a module matches more than one),
    not at load_config, which validates pattern *syntax* but not cross-layer
    overlap. Disjointness can only be decided against a concrete module set.
    """
    matches = [layer.name for layer in layers if _qualname_matches_any(qualname, layer.patterns)]
    if len(matches) > 1:
        raise LayerConfigError(
            f"module {qualname!r} matches multiple layers ({', '.join(matches)}); "
            "make pattern coverage disjoint"
        )
    return matches[0] if matches else None


def _qualname_matches_any(qualname: str, patterns: tuple[str, ...]) -> bool:
    return any(_compile_pattern(p).fullmatch(qualname) for p in patterns)


_PATTERN_CACHE: dict[str, GlobMatcher] = {}


def _compile_pattern(pattern: str) -> GlobMatcher:
    cached = _PATTERN_CACHE.get(pattern)
    if cached is None:
        cached = _PATTERN_CACHE[pattern] = _translate_pattern(pattern)
    return cached


# A glob is read left to right as `**`, `*`, or one literal character.
_TOKEN = re.compile(r"\*\*|\*|[^*]")


def _append_token(glob: GlobBuilder, token: str) -> None:
    """Add the states for one glob token to `glob`."""
    if token == "*":
        glob.repeat(".")
    elif token != "**":
        glob.literal(token)
    elif glob.ends_with_dot:
        # Trailing `**` after a `.`: collapse the literal dot so the bare
        # parent matches too.
        glob.optional_tail()
    else:
        glob.repeat("\n")


def _translate_pattern(pattern: str) -> GlobMatcher:
    # Each pattern is a dotted-name glob:
    #   `**` matches zero or more dotted segments
    #   `*`  matches a single segment (no dots)
    #   bare `pkg.foo` matches that exact qualname
    # `pkg.**` is canonical for "the package and all descendants"; the trailing
    # `**` covers the package itself too.
    glob = GlobBuilder()
    if is_floating_pattern(pattern):
        # Leading `**.` is zero or more WHOLE segments: `**.services.**` matches
        # `services` and `app.services.x` but not `myservices.x`.
        glob.optional_prefix(".")
        pattern = pattern[len(_FLOATING_PREFIX) :]
    for token in _TOKEN.findall(pattern):
        _append_token(glob, token)
    return glob.matcher()

"""What each bounded argument accepts, declared once for the CLI and the MCP tools (#1974).

The tool schemas, the CLI choices and both surfaces' refusals read these, so a
bound cannot differ between them. Below both surfaces: neither imports the other.

archy:owns        ArgBound, require_one_of
archy:mirrored-by ArgBound -> archy.cli_app, archy.mcp_params,
                  require_one_of -> archy.mcp_runs_check, archy.mcp_runs_core,
                  archy.mcp_runs_graph
"""

from __future__ import annotations

from typing import NamedTuple

RESPONSE_FORMATS = ("summary", "full")
VIEWS = ("current", "history")
IMPACT_MODES = ("blast", "affected")
LENSES = ("fused", "behavioral", "structural")
DIRECTIONS = ("in", "out", "both")
GROUPINGS = ("community", "layer", "topological")
WEIGHTS = ("imports", "calls")


class ArgBound(NamedTuple):
    """The numbers an argument accepts, from `low` up to `high` when it has one."""

    low: int
    high: int | None = None
    low_open: bool = False

    def holds(self, value: float) -> bool:
        above = value > self.low if self.low_open else value >= self.low
        return above and (self.high is None or value <= self.high)

    def describe(self) -> str:
        """The bound as a refusal says it: `>= 1`, `in [0, 1]`, `in (0, 1]`."""
        if self.high is None:
            return f">= {self.low}"
        return f"in {'(' if self.low_open else '['}{self.low}, {self.high}]"

    def require(self, name: str, value: float) -> None:
        """Raise `ValueError` naming the argument, as the caller spelled it."""
        if not self.holds(value):
            raise ValueError(f"{name} must be {self.describe()}; got {value}")


TOP_N = ArgBound(1)
MIN_FAMILY = ArgBound(2)
MIN_SIZE = ArgBound(1)
MIN_NODES = ArgBound(1)
MEMBERS = ArgBound(2)
MIN_SUPPORT = ArgBound(1)
MIN_CONFIDENCE = ArgBound(0, 1, low_open=True)
MIN_RISK = ArgBound(0, 1)
STRICT_TOLERANCE = ArgBound(0, 1)
LAST_N = ArgBound(1)
AFFECTED_DEPTH = ArgBound(1)
FOCUS_DEPTH = ArgBound(0)
MAX_NODES = ArgBound(1)


def require_one_of(name: str, value: str, values: tuple[str, ...]) -> None:
    """Raise `ValueError` listing every accepted value."""
    if value in values:
        return
    *head, last = (repr(v) for v in values)
    listed = f"{head[0]} or {last}" if len(head) == 1 else f"{', '.join(head)}, or {last}"
    raise ValueError(f"{name} must be {listed}; got {value!r}")

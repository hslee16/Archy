"""The values `archy health` reports: a finding, a skipped file and the thresholds.

Apart from the detectors, so that reading or comparing stored findings
(`archy.smell_compare`) does not import the file scanning.

archy:owns        Finding, SkippedFile
archy:mirrored-by Finding -> archy.cli_render_compare, archy.cli_render_github,
                  archy.health, archy.smell_compare, archy.smell_diff,
                  SkippedFile -> archy.health, archy.smell_compare, archy.smell_diff
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, computed_field

# Released as names of this module, so they stay importable from it.
from archy.smell_thresholds import DEFAULT_MAX_MEAN_CYCLOMATIC as DEFAULT_MAX_MEAN_CYCLOMATIC
from archy.smell_thresholds import DEFAULT_MIN_ARGUMENTS as DEFAULT_MIN_ARGUMENTS
from archy.smell_thresholds import DEFAULT_MIN_BOOL_OPS as DEFAULT_MIN_BOOL_OPS
from archy.smell_thresholds import DEFAULT_MIN_BUMPS as DEFAULT_MIN_BUMPS
from archy.smell_thresholds import DEFAULT_MIN_CODE_LINES as DEFAULT_MIN_CODE_LINES
from archy.smell_thresholds import DEFAULT_MIN_CYCLOMATIC as DEFAULT_MIN_CYCLOMATIC
from archy.smell_thresholds import DEFAULT_MIN_NESTING as DEFAULT_MIN_NESTING
from archy.smell_thresholds import SMELL_ARGUMENTS as SMELL_ARGUMENTS
from archy.smell_thresholds import SMELL_BUMPY as SMELL_BUMPY
from archy.smell_thresholds import SMELL_COMPLEX_METHOD as SMELL_COMPLEX_METHOD
from archy.smell_thresholds import SMELL_CONDITIONAL as SMELL_CONDITIONAL
from archy.smell_thresholds import SMELL_FIELD as SMELL_FIELD
from archy.smell_thresholds import SMELL_LARGE as SMELL_LARGE
from archy.smell_thresholds import SMELL_NESTING as SMELL_NESTING
from archy.smell_thresholds import SMELL_OVERALL as SMELL_OVERALL
from archy.smell_thresholds import SMELLS as SMELLS
from archy.smell_thresholds import Thresholds as Thresholds
from archy.smell_thresholds import flagged_from as flagged_from

# The `function` of a finding about a whole file, which sits at line 1.
MODULE_SCOPE = "<module>"

COMPLEX_METHOD_NOTE = (
    "Complex Method is reported as `Complex Method (CodeScene count)`, a separate "
    "figure from the cyclomatic axis of `archy score`: it counts the constructs "
    "CodeScene counts (pooled Jaccard 0.978 against `cs review` on 25 projects, "
    "#1160), so it can disagree with `archy complexity`."
)


class Finding(BaseModel):
    """One function, or one file (`function` is `<module>`), over one threshold."""

    model_config = ConfigDict(frozen=True)

    path: str
    function: str
    line: int
    smell: str
    value: int | float  # a float only for a per-file mean
    threshold: int
    unit: str

    @computed_field  # a plain property would be dropped by `model_dump()`
    @property
    def reason(self) -> str:
        limit = flagged_from(self.smell, self.threshold)
        return f"{self.smell} ({self.value} {self.unit}, {limit})"


class SkippedFile(BaseModel):
    """A file that could not be measured, and why. Never counted as clean."""

    model_config = ConfigDict(frozen=True)

    path: str
    reason: str

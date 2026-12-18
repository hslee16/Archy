"""The values `archy health` reports: a finding, a skipped file and the thresholds.

Apart from the detectors, so that reading or comparing stored findings
(`archy.smell_compare`) does not import the file scanning.

archy:owns        Finding, SkippedFile
archy:mirrored-by Finding -> archy.cli_render_compare, archy.health,
                  archy.smell_compare, archy.smell_diff, SkippedFile -> archy.health,
                  archy.smell_compare, archy.smell_diff
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, computed_field

# Released as names of this module, so they stay importable from it.
from archy.smell_thresholds import DEFAULT_MIN_ARGUMENTS as DEFAULT_MIN_ARGUMENTS
from archy.smell_thresholds import DEFAULT_MIN_BOOL_OPS as DEFAULT_MIN_BOOL_OPS
from archy.smell_thresholds import DEFAULT_MIN_CODE_LINES as DEFAULT_MIN_CODE_LINES
from archy.smell_thresholds import DEFAULT_MIN_NESTING as DEFAULT_MIN_NESTING
from archy.smell_thresholds import SMELL_ARGUMENTS as SMELL_ARGUMENTS
from archy.smell_thresholds import SMELL_CONDITIONAL as SMELL_CONDITIONAL
from archy.smell_thresholds import SMELL_FIELD as SMELL_FIELD
from archy.smell_thresholds import SMELL_LARGE as SMELL_LARGE
from archy.smell_thresholds import SMELL_NESTING as SMELL_NESTING
from archy.smell_thresholds import SMELLS as SMELLS
from archy.smell_thresholds import Thresholds as Thresholds

COMPLEX_METHOD_NOTE = (
    "Complex Method is not reported: it did not reproduce CodeScene's count "
    "(Jaccard 0.673 against the 0.80 bar, #870), because the two tools count "
    "different constructs (#886). Cyclomatic complexity is an `archy score` axis."
)


class Finding(BaseModel):
    """One function over one threshold."""

    model_config = ConfigDict(frozen=True)

    path: str
    function: str
    line: int
    smell: str
    value: int
    threshold: int
    unit: str

    @computed_field  # a plain property would be dropped by `model_dump()`
    @property
    def reason(self) -> str:
        return f"{self.smell} ({self.value} {self.unit}, flagged at {self.threshold} or more)"


class SkippedFile(BaseModel):
    """A file that could not be measured, and why. Never counted as clean."""

    model_config = ConfigDict(frozen=True)

    path: str
    reason: str

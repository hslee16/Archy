"""The values `archy health` reports: a finding, a skipped file and the thresholds.

Apart from the detectors, so that reading or comparing stored findings
(`archy.smell_compare`) does not import the file scanning.

archy:owns        Finding, SkippedFile, Thresholds
archy:mirrored-by Finding -> archy.cli_render_compare, archy.health,
                  archy.smell_compare, archy.smell_diff, SkippedFile -> archy.health,
                  archy.smell_compare, archy.smell_diff, Thresholds -> archy.health,
                  archy.smell_compare, archy.smell_diff
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, computed_field

# Thresholds as `cs rules-config list-thresholds --language python` reports them
# for Python (read in #870; `docs/research/CODESCENE_HEALTH_MODEL.md`). The
# values here are the smallest value flagged, so "more than 4 arguments" is 5.
DEFAULT_MIN_ARGUMENTS = 5  # cs: Excess Number of Function Arguments, more than 4
DEFAULT_MIN_CODE_LINES = 71  # cs: Large Method, more than 70 lines of code
DEFAULT_MIN_NESTING = 4  # cs: Deep, Nested Complexity, depth of 4 or more
DEFAULT_MIN_BOOL_OPS = 2  # cs: Complex Conditional, 2 or more boolean operators

COMPLEX_METHOD_NOTE = (
    "Complex Method is not reported: it did not reproduce CodeScene's count "
    "(Jaccard 0.673 against the 0.80 bar, #870), because the two tools count "
    "different constructs (#886). Cyclomatic complexity is an `archy score` axis."
)


class Thresholds(BaseModel):
    """The smallest value each detector flags; the defaults are `cs`'s Python thresholds."""

    model_config = ConfigDict(frozen=True)

    min_arguments: int = DEFAULT_MIN_ARGUMENTS
    min_code_lines: int = DEFAULT_MIN_CODE_LINES
    min_nesting: int = DEFAULT_MIN_NESTING
    min_bool_ops: int = DEFAULT_MIN_BOOL_OPS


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

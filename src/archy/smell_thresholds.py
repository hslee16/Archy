"""The smell thresholds, and the `health:` block's view of them (#873).

Held in the policy layer, below `archy.health_models`, because `archy.yaml` sets them:
the config reader has to name the smells and build a `Thresholds`, and policy may not
import analysis. `archy.health_models` re-exports every name here.

archy:owns        Thresholds
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

# Thresholds as `cs rules-config list-thresholds --language python` reports them
# for Python (read in #870; `docs/research/CODESCENE_HEALTH_MODEL.md`). The
# values here are the smallest value flagged, so "more than 4 arguments" is 5.
DEFAULT_MIN_ARGUMENTS = 5  # cs: Excess Number of Function Arguments, more than 4
DEFAULT_MIN_CODE_LINES = 70  # cs: Large Method, at least 70 lines of code
DEFAULT_MIN_NESTING = 4  # cs: Deep, Nested Complexity, depth of 4 or more
DEFAULT_MIN_BOOL_OPS = 2  # cs: Complex Conditional, 2 or more boolean operators

SMELL_ARGUMENTS = "Excess Number of Function Arguments"
SMELL_LARGE = "Large Method"
SMELL_NESTING = "Deep, Nested Complexity"
SMELL_CONDITIONAL = "Complex Conditional"
SMELLS = (SMELL_ARGUMENTS, SMELL_LARGE, SMELL_NESTING, SMELL_CONDITIONAL)

# Which `Thresholds` field limits each smell, and what its value counts.
SMELL_FIELD = {
    SMELL_ARGUMENTS: ("min_arguments", "parameters"),
    SMELL_LARGE: ("min_code_lines", "code lines"),
    SMELL_NESTING: ("min_nesting", "levels of nesting"),
    SMELL_CONDITIONAL: ("min_bool_ops", "boolean operators"),
}


class Thresholds(BaseModel):
    """The smallest value each detector flags; the defaults are `cs`'s Python thresholds.

    `disabled` names the smells switched off by the `health:` block of `archy.yaml`
    (#873). It is part of the measurement: a baseline taken with a smell off cannot
    be compared with a scan that has it on.
    """

    model_config = ConfigDict(frozen=True)

    min_arguments: int = DEFAULT_MIN_ARGUMENTS
    min_code_lines: int = DEFAULT_MIN_CODE_LINES
    min_nesting: int = DEFAULT_MIN_NESTING
    min_bool_ops: int = DEFAULT_MIN_BOOL_OPS
    disabled: tuple[str, ...] = ()

    def limit(self, smell: str) -> int:
        """The smallest value of `smell` that is flagged."""
        return getattr(self, SMELL_FIELD[smell][0])

    def describe(self, smell: str) -> str:
        """`smell`'s setting in words: switched off, or flagged from N units."""
        if smell in self.disabled:
            return "switched off"
        return f"flagged from {self.limit(smell)} {SMELL_FIELD[smell][1]}"

    def differences(self, baseline: Thresholds) -> tuple[str, ...]:
        """One line per smell set differently here and in `baseline`.

        A smell switched off on both sides is the same measurement whatever its dormant
        limit says, so it is not listed.
        """
        return tuple(
            f"{smell}: {self.describe(smell)} now, {baseline.describe(smell)} in the baseline"
            for smell in SMELLS
            if (smell in self.disabled) != (smell in baseline.disabled)
            or (smell not in self.disabled and self.limit(smell) != baseline.limit(smell))
        )

    def loosened(self) -> tuple[str, ...]:
        """One line per smell this setting flags less than the defaults do.

        A smell that is switched off, or flagged from a higher value. A lowered
        threshold flags more and is not a loosening.
        """
        base = Thresholds()
        return tuple(
            f"{smell}: {self.describe(smell)} (default: {base.describe(smell)})"
            for smell in SMELLS
            if smell in self.disabled or self.limit(smell) > base.limit(smell)
        )

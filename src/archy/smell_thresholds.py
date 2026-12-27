"""The smell thresholds, and the `health:` block's view of them (#873).

Held in the policy layer, below `archy.health_models`, because `archy.yaml` sets them:
the config reader has to name the smells and build a `Thresholds`, and policy may not
import analysis. `archy.health_models` re-exports every name here.

archy:owns        HealthRules, PathLimits, Thresholds, as_rules, flagged_from
archy:mirrored-by HealthRules -> archy.health, archy.layers_config,
                  archy.layers_models, archy.smell_compare, archy.smell_diff,
                  PathLimits -> archy.layers_config, archy.smell_compare,
                  Thresholds -> archy.health, archy.health_models, archy.layers_config,
                  archy.smell_compare, archy.smell_diff,
                  as_rules -> archy.smell_compare, archy.smell_diff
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
DEFAULT_MIN_CYCLOMATIC = 9  # cs: Complex Method, cyclomatic complexity of 9 or more (#1160)
DEFAULT_MIN_BUMPS = 2  # cs: Bumpy Road Ahead, 2 or more bumps (#1338)
DEFAULT_MAX_MEAN_CYCLOMATIC = 4  # cs: Overall Code Complexity, a mean above 4 (#1339)

SMELL_ARGUMENTS = "Excess Number of Function Arguments"
SMELL_LARGE = "Large Method"
SMELL_NESTING = "Deep, Nested Complexity"
SMELL_CONDITIONAL = "Complex Conditional"
SMELL_COMPLEX_METHOD = "Complex Method (CodeScene count)"
SMELL_BUMPY = "Bumpy Road Ahead"
SMELL_OVERALL = "Overall Code Complexity"
SMELLS = (
    SMELL_ARGUMENTS,
    SMELL_LARGE,
    SMELL_NESTING,
    SMELL_CONDITIONAL,
    SMELL_COMPLEX_METHOD,
    SMELL_BUMPY,
    SMELL_OVERALL,
)

# Which `Thresholds` field limits each smell, and what its value counts.
SMELL_FIELD = {
    SMELL_ARGUMENTS: ("min_arguments", "parameters"),
    SMELL_LARGE: ("min_code_lines", "code lines"),
    SMELL_NESTING: ("min_nesting", "levels of nesting"),
    SMELL_CONDITIONAL: ("min_bool_ops", "boolean operators"),
    SMELL_COMPLEX_METHOD: ("min_cyclomatic", "cyclomatic complexity"),
    SMELL_BUMPY: ("min_bumps", "bumps"),
    SMELL_OVERALL: ("max_mean_cyclomatic", "mean cyclomatic complexity per function"),
}


def flagged_from(smell: str, limit: int) -> str:
    """Which values of `smell` are flagged, given its `limit`, in words."""
    if smell == SMELL_OVERALL:  # the one limit that is itself not flagged
        return f"flagged above {limit}"
    return f"flagged at {limit} or more"


class Thresholds(BaseModel):
    """Each detector's limit; the defaults are `cs`'s Python thresholds.

    A `min_` limit is the smallest value flagged; `max_mean_cyclomatic` is the largest
    mean that is not.

    `disabled` names the smells switched off by the `health:` block of `archy.yaml`
    (#873). It is part of the measurement: a baseline taken with a smell off cannot
    be compared with a scan that has it on.
    """

    model_config = ConfigDict(frozen=True)

    min_arguments: int = DEFAULT_MIN_ARGUMENTS
    min_code_lines: int = DEFAULT_MIN_CODE_LINES
    min_nesting: int = DEFAULT_MIN_NESTING
    min_bool_ops: int = DEFAULT_MIN_BOOL_OPS
    min_cyclomatic: int = DEFAULT_MIN_CYCLOMATIC
    min_bumps: int = DEFAULT_MIN_BUMPS
    max_mean_cyclomatic: int = DEFAULT_MAX_MEAN_CYCLOMATIC
    disabled: tuple[str, ...] = ()

    def limit(self, smell: str) -> int:
        """The limit set for `smell`; see `flagged_from` for what it means."""
        return getattr(self, SMELL_FIELD[smell][0])

    def describe(self, smell: str) -> str:
        """`smell`'s setting in words: switched off, or flagged from N units."""
        if smell in self.disabled:
            return "switched off"
        word = "above" if smell == SMELL_OVERALL else "from"
        return f"flagged {word} {self.limit(smell)} {SMELL_FIELD[smell][1]}"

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


class PathLimits(BaseModel):
    """The limits one `health.paths` section sets for the files its glob matches.

    `thresholds` is the full resolved set: the project-wide limits with the section's own
    entries applied on top, so a file's limits never need a second lookup.
    """

    model_config = ConfigDict(frozen=True)

    glob: str
    thresholds: Thresholds


class HealthRules(BaseModel):
    """The whole `health:` block: project-wide limits and the path sections over them.

    The first section whose glob matches a file sets that file's limits; a file no section
    matches uses `default`. Order is the order in `archy.yaml`.
    """

    model_config = ConfigDict(frozen=True)

    default: Thresholds = Thresholds()
    sections: tuple[PathLimits, ...] = ()

    def loosened(self) -> tuple[str, ...]:
        """Every loosening against the defaults, project-wide first, then each section."""
        return (
            *self.default.loosened(),
            *(f"{s.glob}: {line}" for s in self.sections for line in s.thresholds.loosened()),
        )

    def differences(self, baseline: HealthRules) -> tuple[str, ...]:
        """One line per setting that differs here and in `baseline`, named by its section."""
        lines = list(self.default.differences(baseline.default))
        lines.extend(_section_differences(self.sections, baseline.sections))
        if not lines and [s.glob for s in self.sections] != [s.glob for s in baseline.sections]:
            lines.append("the order of the path sections changed")
        return tuple(lines)


def _section_differences(
    current: tuple[PathLimits, ...], baseline: tuple[PathLimits, ...]
) -> list[str]:
    """What differs section by section: added and changed ones first, then removed ones."""
    before = {s.glob: s.thresholds for s in baseline}
    now = {s.glob: s.thresholds for s in current}
    lines: list[str] = []
    for glob, limits in now.items():
        if glob not in before:
            lines.append(f"{glob}: a section now, none in the baseline")
        else:
            lines.extend(f"{glob}: {x}" for x in limits.differences(before[glob]))
    lines.extend(
        f"{glob}: no section now, one in the baseline" for glob in before if glob not in now
    )
    return lines


def as_rules(limits: Thresholds | HealthRules | None) -> HealthRules:
    """`limits` as the whole block: bare thresholds are the project-wide set, None the defaults."""
    if isinstance(limits, HealthRules):
        return limits
    return HealthRules(default=limits or Thresholds())

"""The sentence that says why a clean result does not prove the `forbid` rules.

It was written once per surface, four times in all, and the copies drifted:
`archy brief` said "this check" though brief runs no check, and pointed at
`archy check --contracts` (#1876). `check` and `brief` build it here, on the
command line and over MCP, and so does the variant for a transitive pass that
was asked for and produced no verdict.

archy:owns        Handoff, UnverifiedForbid, no_verdict, still_unverified
archy:mirrored-by Handoff -> archy.cli_render_check, archy.mcp_runs_brief,
                  archy.mcp_runs_check, no_verdict -> archy.cli_check,
                  archy.mcp_runs_brief, archy.mcp_runs_check
"""

from __future__ import annotations

from typing import Literal, NamedTuple

from archy.layers_check import contracts_unverified
from archy.layers_models import LayerConfig, LayerCoverage, Violation

# What the command did with the direct edges, which is why its clean result is thin.
_TOO_LITTLE = {
    "check": "this check governs too little of the graph to verify them",
    "brief": (
        "this brief runs no direct-edge check and the layers govern too little "
        "of the graph to verify them"
    ),
}


def no_verdict(flag: str, error: str | None) -> str:
    """That `flag` was passed and answered nothing, with what stopped it."""
    detail = error.removesuffix(".") if error is not None else error
    return f"{flag} produced no transitive verdict ({detail})."


def still_unverified(declared: str, flag: str, error: str | None) -> str:
    """The whole reason when `flag` was passed and the rules stay unverified."""
    return f"{declared} and still unverified: {no_verdict(flag, error)}"


class UnverifiedForbid(NamedTuple):
    """Why the `forbid` rules are unverified, and what would settle them.

    In two halves because text prints them as two lines and a payload carries
    them as one sentence.
    """

    what: str
    remedy: str
    declared: str
    flag: str

    @property
    def sentence(self) -> str:
        return f"{self.what}; {self.remedy}"

    def without_verdict(self, error: str | None) -> str:
        """The reason when the flag was already passed and produced no verdict.

        Naming the flag as the remedy to a caller who just used it sends them
        round a loop they have been through, so this says what stopped it.
        """
        return still_unverified(self.declared, self.flag, error)


class Handoff(NamedTuple):
    """How one surface speaks of the transitive pass.

    `flag` is how it asks for one: `archy brief --contracts` on the command
    line, `archy_brief(contracts=True)` for an MCP client.
    """

    subject: Literal["check", "brief"]
    flag: str

    def unverified(
        self, config: LayerConfig, coverage: LayerCoverage, violations: list[Violation]
    ) -> UnverifiedForbid | None:
        """The reason, or None when `contracts_unverified` has nothing to say."""
        if not contracts_unverified(config, coverage, violations):
            return None
        declared = config.forbid_declared()
        return UnverifiedForbid(
            what=_what(self.subject, declared, coverage),
            remedy=(
                f"{self.flag} evaluates them transitively via import-linter, which "
                "sees paths a direct-edge check cannot."
            ),
            declared=declared,
            flag=self.flag,
        )


def _governs_too_little(coverage: LayerCoverage) -> bool:
    return bool(
        coverage.governs_nothing or coverage.governs_no_edges or coverage.exact_pattern_hints
    )


def _unread_edges_phrase(count: int) -> str:
    noun = "edge" if count == 1 else "edges"
    verb = "is" if count == 1 else "are"
    return f"{count} internal {noun} {verb} read by no rule"


def _unlayered_modules_phrase(count: int) -> str:
    noun = "module" if count == 1 else "modules"
    return f"{count} {noun} match no layer"


def _coverage_gap(coverage: LayerCoverage) -> str:
    ungoverned = coverage.edges_total - coverage.edges_governed
    if ungoverned:
        return _unread_edges_phrase(ungoverned)
    return _unlayered_modules_phrase(len(coverage.unlayered_modules))


def _what(subject: Literal["check", "brief"], declared: str, coverage: LayerCoverage) -> str:
    """Name the coverage gap instead of calling every unlayered module too little."""
    if _governs_too_little(coverage):
        return f"{declared}, but {_TOO_LITTLE[subject]}"
    return f"{declared}, but {_coverage_gap(coverage)}"

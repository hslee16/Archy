"""Matching a glob against a name in time linear in the name, whatever the glob.

A regex with several unbounded repeats backtracks exponentially on a name that
does not match, and the globs come from a scanned repository's config. The same
pattern is run here as a set of states advanced one character at a time.

A matcher is a list of states. Each state can take one character (a given one,
or any except a given one), repeat on any character except a given one, and be
left without reading anything.

archy:owns        GlobBuilder, GlobMatcher, State
archy:mirrored-by GlobBuilder -> archy.layers_match, archy.run_all,
                  GlobMatcher -> archy.health, archy.layers_match, archy.run_all
"""

from __future__ import annotations

from typing import NamedTuple


class State(NamedTuple):
    """One position in a glob. `skip` lists the states reachable without reading."""

    take: str | None = None
    take_not: str | None = None
    loop_not: str | None = None
    skip: tuple[int, ...] = ()


class GlobBuilder:
    """Appends the pieces of a glob; `matcher` closes it."""

    def __init__(self) -> None:
        self._states: list[State] = []
        self._literal_dot = False

    def literal(self, text: str) -> None:
        for char in text:
            self._states.append(State(take=char))
        self._literal_dot = text.endswith(".")

    def one(self, excluded: str) -> None:
        """One character other than `excluded`."""
        self._add(State(take_not=excluded))

    def repeat(self, excluded: str) -> None:
        """Any run of characters without `excluded`, the empty one included."""
        self._add(State(loop_not=excluded, skip=(len(self._states) + 1,)))

    def optional_prefix(self, separator: str) -> None:
        """Nothing, or any run of characters ending in `separator`."""
        start = len(self._states)
        self._add(State(skip=(start + 1, start + 2)))
        self._add(State(take=separator, loop_not="\n"))

    def optional_tail(self) -> None:
        """Turn a trailing literal "." into: nothing, or "." and any run of characters."""
        self._states.pop()
        start = len(self._states)
        self._add(State(take=".", skip=(start + 2,)))
        self._add(State(loop_not="\n", skip=(start + 2,)))

    @property
    def ends_with_dot(self) -> bool:
        return self._literal_dot

    def matcher(self) -> GlobMatcher:
        return GlobMatcher(tuple(self._states))

    def _add(self, state: State) -> None:
        self._states.append(state)
        self._literal_dot = False


class GlobMatcher:
    """`fullmatch` over a built glob, visiting each state at most once per character."""

    def __init__(self, states: tuple[State, ...]) -> None:
        self._states = states
        # Plain leading characters are compared at once, which rejects most names.
        prefix: list[str] = []
        for state in states:
            varies = state.loop_not is not None or state.skip
            if state.take is None or varies:
                break
            prefix.append(state.take)
        self._prefix = "".join(prefix)

    def fullmatch(self, name: str) -> bool:
        if not name.startswith(self._prefix):
            return False
        current = self._closure([len(self._prefix)])
        for char in name[len(self._prefix) :]:
            current = self._closure(self._step(current, char))
            if not current:
                return False
        return len(self._states) in current

    def _step(self, current: set[int], char: str) -> list[int]:
        reached: list[int] = []
        for index in current:
            if index == len(self._states):
                continue
            take, take_not, loop_not, _ = self._states[index]
            other_than_excluded = take_not is not None and take_not != char
            if take == char or other_than_excluded:
                reached.append(index + 1)
            if loop_not is not None and loop_not != char:
                reached.append(index)
        return reached

    def _closure(self, start: list[int]) -> set[int]:
        seen: set[int] = set()
        pending = start
        while pending:
            index = pending.pop()
            if index in seen:
                continue
            seen.add(index)
            if index < len(self._states):
                pending.extend(self._states[index].skip)
        return seen

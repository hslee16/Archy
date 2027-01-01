"""The `diff --strict` ratchet rule (#521), on hand-built cycles.

Each case states the baseline and current cycles by hand, so the expected
verdict is worked out here rather than produced by the code under test.
"""

from __future__ import annotations

import itertools

import pytest

from archy.cycles import Cycle, CycleEdge
from archy.layers import ForbidRule, Violation
from archy.ratchet import RulesFingerprint, evaluate_strict, weakened_rules


def _cycle(*edges: tuple[str, str]) -> Cycle:
    members = sorted({m for edge in edges for m in edge})
    return Cycle(
        modules=tuple(members),
        edges=tuple(CycleEdge(source=s, target=t, lines=(3,)) for s, t in edges),
    )


def _ring(size: int) -> tuple[list[str], Cycle]:
    members = [f"m{i:02d}" for i in range(size)]
    return members, _cycle(*zip(members, members[1:] + members[:1], strict=True))


_ABC = _cycle(("a", "b"), ("b", "c"), ("c", "a"))
_SELF_LOOP = _cycle(("a", "a"))
_DE = _cycle(("d", "e"), ("e", "d"))
_MODULES = ("a", "b", "c", "d", "e", "x", "y")


def _verdict(baseline, current, *, violations=((), ()), modules=_MODULES):
    return evaluate_strict(
        baseline_label="archy-baseline.json",
        baseline_modules=modules,
        baseline_cycles=baseline,
        baseline_violations=violations[0],
        current_cycles=current,
        current_violations=violations[1],
        module_paths={m: f"pkg/{m}.py" for m in (*_MODULES, "new", "renamed")},
        ungoverned=(),
        regenerate="archy snapshot . --findings-only --out archy-baseline.json",
    )


def test_an_unchanged_cycle_is_carried():
    verdict = _verdict([_ABC], [_ABC])

    assert verdict.passed is True
    assert verdict.carried_cycles == 1


def test_splitting_a_baseline_cycle_passes():
    """The acceptance case: a 3-cycle becomes a 2-cycle plus an acyclic node.

    Under the old frozenset key this read as "resolved + added", so a gate on
    `cycles.added` would have blocked exactly the paydown it should reward.
    """
    verdict = _verdict([_ABC], [_cycle(("a", "b"), ("b", "a"))])

    assert verdict.passed is True
    assert verdict.findings == ()


def test_a_fresh_cycle_among_existing_acyclic_modules_fails():
    verdict = _verdict([_ABC], [_ABC, _cycle(("x", "y"), ("y", "x"))])

    assert verdict.passed is False
    [finding] = verdict.findings
    assert finding.modules == ("x", "y")
    assert "pulls x, y into a cycle" in finding.detail
    assert verdict.carried_cycles == 1


def test_a_fresh_cycle_among_new_files_fails():
    """No member is known to the baseline: ignoring unknown modules leaves the
    empty set, which is a subset of everything and must not read as carried."""
    verdict = _verdict([_ABC], [_cycle(("new", "renamed"), ("renamed", "new"))])

    [finding] = verdict.findings
    assert "among modules the baseline never saw" in finding.detail


def test_a_new_file_joining_a_baseline_cycle_passes():
    verdict = _verdict([_ABC], [_cycle(("a", "b"), ("b", "new"), ("new", "c"), ("c", "a"))])

    assert verdict.passed is True


def test_renaming_a_member_of_a_baseline_cycle_passes():
    verdict = _verdict([_ABC], [_cycle(("a", "renamed"), ("renamed", "c"), ("c", "a"))])

    assert verdict.passed is True


def test_new_modules_in_a_carried_cycle_are_named_on_the_pass_line():
    """`_ABC` has 3 modules; the current cycle has 4, and `new` is the one the
    baseline never saw. It passes, and "no new cycles" alone would read as unchanged."""
    verdict = _verdict([_ABC], [_cycle(("a", "b"), ("b", "new"), ("new", "c"), ("c", "a"))])

    assert verdict.passed is True
    [grown] = verdict.grown_cycles
    assert grown.modules == ("a", "b", "c", "new")
    assert grown.new_modules == ("new",)
    assert grown.baseline_size == 3
    assert verdict.reason.startswith(
        "a carried cycle holds 1 module(s) not in the baseline: new "
        "(4 modules; the baseline's had 3); no other new "
    )
    assert verdict.model_dump()["grown_cycles"] == (
        {
            "modules": ("a", "b", "c", "new"),
            "new_modules": ("new",),
            "baseline_size": 3,
            "modules_omitted": 0,
            "new_modules_omitted": 0,
        },
    )


def test_the_size_reported_is_that_of_the_cycle_it_is_carried_under():
    """Two baseline cycles of 3 and 2 members; the current one sits under the second."""
    verdict = _verdict([_ABC, _DE], [_ABC, _cycle(("d", "new"), ("new", "d"))])

    [grown] = verdict.grown_cycles
    assert grown.baseline_size == 2
    assert grown.new_modules == ("new",)
    assert verdict.carried_cycles == 2


@pytest.mark.parametrize(
    "current",
    [_ABC, _cycle(("a", "b"), ("b", "a"))],
    ids=["unchanged", "shrunk"],
)
def test_a_carried_cycle_with_nothing_new_is_not_reported_as_grown(current: Cycle):
    verdict = _verdict([_ABC], [current])

    assert verdict.grown_cycles == ()
    assert verdict.reason.startswith("no new ")


@pytest.mark.parametrize(("new", "listed"), [(10, True), (11, False)])
def test_new_modules_are_named_up_to_ten(new: int, listed: bool):
    names = [f"n{i:02d}" for i in range(new)]
    ring = ["a", *names]
    grown = _cycle(*zip(ring, ring[1:] + ring[:1], strict=True))

    reason = _verdict([_ABC], [grown]).reason

    assert ("n00, n01" in reason) is listed
    assert (f": {new} modules (" in reason) is not listed


@pytest.mark.parametrize(("pairs", "unsaid"), [(3, 0), (5, 2)])
def test_the_pass_line_names_three_grown_cycles_and_counts_the_rest(pairs: int, unsaid: int):
    old = [_cycle((f"o{i}", f"p{i}"), (f"p{i}", f"o{i}")) for i in range(pairs)]
    now = [_cycle((f"o{i}", f"q{i}"), (f"q{i}", f"o{i}")) for i in range(pairs)]
    known = tuple(m for c in old for m in c.modules)

    verdict = _verdict(old, now, modules=known)

    assert len(verdict.grown_cycles) == pairs
    assert verdict.reason.count("a carried cycle holds") == 3
    assert ("more such cycle(s)" in verdict.reason) is bool(unsaid)
    assert (f"+{unsaid} more" in verdict.reason) is bool(unsaid)


def test_a_failing_verdict_still_names_the_grown_cycle():
    grown = _cycle(("d", "new"), ("new", "d"))
    verdict = _verdict([_DE], [grown, _cycle(("x", "y"), ("y", "x"))])

    assert verdict.passed is False
    assert (
        "\n  also: a carried cycle holds 1 module(s) not in the baseline: new "
        "(2 modules; the baseline's had 2)" in verdict.reason
    )


def test_a_new_edge_between_members_of_one_cycle_passes():
    """The decided case (#521's open design point). `a -> c` is a new import,
    but both ends already sit in one baseline cycle, so the tangle did not grow.
    The fixture's current cycle really does carry an edge the baseline lacks."""
    current = _cycle(("a", "b"), ("b", "c"), ("c", "a"), ("a", "c"))
    assert ("a", "c") in {(e.source, e.target) for e in current.edges}
    assert ("a", "c") not in {(e.source, e.target) for e in _ABC.edges}

    assert _verdict([_ABC], [current]).passed is True


def test_an_existing_module_pulled_into_a_cycle_fails():
    """`x` existed and was acyclic; a new file joining would pass, `x` must not."""
    grown = _cycle(("a", "b"), ("b", "c"), ("c", "x"), ("x", "a"))

    [finding] = _verdict([_ABC], [grown]).findings

    assert "pulls x into a cycle" in finding.detail
    # Only the edges the baseline lacks close it; `a -> b` and `b -> c` do not.
    assert [(e.source, e.target) for e in finding.edges] == [("c", "x"), ("x", "a")]


def test_a_new_edge_inside_the_old_tangle_is_not_named_as_closing():
    """`a -> c` is new but both ends sat in the baseline cycle, so it did not
    close anything; only the edges through `x` did. Seen on django, where the
    finding named an unrelated new import beside the real cause."""
    grown = _cycle(("a", "b"), ("b", "c"), ("c", "a"), ("a", "c"), ("c", "x"), ("x", "a"))

    [finding] = _verdict([_ABC], [grown]).findings

    assert [(e.source, e.target) for e in finding.edges] == [("c", "x"), ("x", "a")]


def test_a_large_cycle_is_summarized_by_size_in_the_detail():
    """A grown legacy tangle has hundreds of members; the detail gives the
    count and the cause, and `modules` keeps the full list."""
    members, big = _ring(12)

    [finding] = _verdict([], [big], modules=tuple(members)).findings

    assert "12 modules" in finding.detail
    assert "m05" not in finding.detail.split("Closing")[0]
    assert len(finding.modules) == 12


def test_merging_two_baseline_cycles_fails():
    merged = _cycle(("a", "b"), ("b", "c"), ("c", "a"), ("c", "d"), ("d", "e"), ("e", "a"))

    [finding] = _verdict([_ABC, _DE], [merged]).findings

    assert "merges cycles the baseline kept separate" in finding.detail
    assert "c -> d at pkg/c.py:3" in finding.detail


def test_a_new_layer_violation_fails_and_a_carried_one_passes():
    rule = ForbidRule(from_layer="core", to_layer="cli")
    old = Violation(rule=rule, source="a", target="b", lines=(4,))
    new = Violation(rule=rule, source="x", target="y", lines=(7, 9))

    verdict = _verdict([], [], violations=((old,), (old, new)))

    [finding] = verdict.findings
    assert finding.kind == "violation"
    assert finding.edges[0].locations == ("pkg/x.py:7", "pkg/x.py:9")
    assert "new layer violation (core -> cli): x -> y at pkg/x.py:7, pkg/x.py:9" in (finding.detail)
    assert verdict.carried_violations == 1


def test_a_baseline_without_a_module_list_refuses_the_verdict():
    """Without the list a new file cannot be told from an existing module, so
    neither outcome can be trusted; a refused verdict fails."""
    verdict = _verdict([_ABC], [_ABC], modules=())

    assert verdict.passed is False
    assert verdict.refused is not None
    assert "records no module list" in verdict.reason


def test_passed_and_reason_survive_model_dump():
    """MCP sends `model_dump()`; a plain property would vanish from the wire."""
    dumped = _verdict([_ABC], [_DE]).model_dump()

    assert dumped["passed"] is False
    assert "new import cycle" in dumped["reason"]
    assert "0 cycle(s) and 0 violation(s) carried" in dumped["reason"]


def test_a_new_self_import_in_a_formerly_cyclic_module_fails():
    """`a` sat in the baseline `a <-> b` cycle; that cycle was broken and `a`
    now imports itself. Its only member is in a baseline cycle, so the subset
    test alone would carry it, but the self-edge is new."""
    baseline = _cycle(("a", "b"), ("b", "a"))

    verdict = _verdict([baseline], [_SELF_LOOP])

    assert verdict.passed is False
    assert verdict.findings[0].modules == ("a",)
    # No edge "closes" a cycle inside one baseline tangle, so the finding falls
    # back to naming every edge of the cycle: the self-import itself.
    assert [(e.source, e.target) for e in verdict.findings[0].edges] == [("a", "a")]


def test_a_self_import_the_baseline_had_is_carried():
    assert _verdict([_SELF_LOOP], [_SELF_LOOP]).passed is True


def test_a_baseline_violation_the_rules_no_longer_cover_refuses():
    """Patterns gone dead (a bare `pkg.core` for `pkg.core.**`, or a package
    renamed under the config): the violation would silently drop out and new
    ones go unseen. With the rules still covering it, the same input passes."""
    rule = ForbidRule(from_layer="core", to_layer="cli")
    old = Violation(rule=rule, source="a", target="b", lines=(4,))

    def run(ungoverned: tuple[Violation, ...]):
        return evaluate_strict(
            baseline_label="b.json",
            baseline_modules=_MODULES,
            baseline_cycles=[],
            baseline_violations=[old],
            current_cycles=[],
            current_violations=[],
            module_paths={},
            ungoverned=ungoverned,
            regenerate="archy snapshot app --findings-only --out b.json",
        )

    assert run(()).passed is True
    dead = run((old,))
    assert dead.passed is False
    assert "no longer cover 1 baseline violation(s)" in dead.reason
    assert "a -> b, core -> cli" in dead.reason
    assert "archy snapshot app --findings-only --out b.json" in dead.reason


def test_an_edge_between_two_formerly_acyclic_modules_is_named_as_closing():
    """`c` and `d` were both in no cycle, so `c -> d` is part of what closed
    this one; "neither end had a cycle" must not read as "the same cycle"."""
    grown = _cycle(("a", "b"), ("b", "a"), ("a", "c"), ("c", "d"), ("d", "a"))

    [finding] = _verdict([_cycle(("a", "b"), ("b", "a"))], [grown]).findings

    assert [(e.source, e.target) for e in finding.edges] == [("a", "c"), ("c", "d"), ("d", "a")]


@pytest.mark.parametrize(("size", "listed"), [(10, True), (11, False)])
def test_members_and_edges_are_listed_up_to_ten(size: int, listed: bool):
    members, ring = _ring(size)

    [finding] = _verdict([], [ring], modules=tuple(members)).findings
    head, edges = finding.detail.split("Closing edge(s): ")

    assert head.endswith(f": {', '.join(members) if listed else '11 modules'}. ")
    assert edges.count(" -> ") == 10
    assert ("more" in edges) is not listed
    assert edges.endswith("; +1 more") is not listed


@pytest.mark.parametrize(("pulled", "listed"), [(10, True), (11, False)])
def test_pulled_modules_are_named_up_to_ten(pulled: int, listed: bool):
    """Baseline `a <-> b`; the path `a -> m00 -> ... -> a` pulls the rest in."""
    outside = [f"m{i:02d}" for i in range(pulled)]
    path = ["a", *outside, "a"]
    grown = _cycle(("a", "b"), ("b", "a"), *itertools.pairwise(path))

    [finding] = _verdict(
        [_cycle(("a", "b"), ("b", "a"))], [grown], modules=("a", "b", *outside)
    ).findings

    named = ", ".join(outside) if listed else "11 acyclic modules"
    assert f"(it pulls {named} into a cycle)" in finding.detail


def _layer(pattern: str) -> dict:
    return {"layers": (("ui", (pattern,)),)}


def _required(source: str, within: str | None = None) -> dict:
    return {"required": ((source, "app.registry", within),)}


_NARROWED = ("layer ui pattern {} narrowed since B",)
_ENTRY_GONE = ("required @entrypoints must reach app.registry removed since B",)


@pytest.mark.parametrize(
    ("before", "after", "notes"),
    [
        # `*` is one segment of any name, so a concrete segment is narrower.
        (_layer("app.*"), _layer("app.x"), ("app.*",)),
        (_layer("app.x"), _layer("app.*"), ()),
        # `**` is zero or more segments.
        (_layer("app"), _layer("app.**"), ()),
        (_layer("app.x.**"), _layer("app.**"), ()),
        (_layer("app.x.y"), _layer("app.**"), ()),
        (_layer("app.x"), _layer("app.**"), ()),
        # Zero segments in the middle, where no trailing `**` can absorb it.
        (_layer("app.x"), _layer("app.**.x"), ()),
        (_layer("app.**"), _layer("app.*"), ("app.**",)),
        # One side runs out of segments first while the other still needs some.
        (_layer("app.x"), _layer("app.x.y"), ("app.x",)),
        (_layer("app.x.y"), _layer("app.x"), ("app.x.y",)),
    ],
)
def test_which_layer_pattern_changes_are_a_narrowing(before, after, notes):
    expected = tuple(_NARROWED[0].format(pattern) for pattern in notes)

    assert weakened_rules(RulesFingerprint(**before), RulesFingerprint(**after), since="B") == (
        expected
    )


@pytest.mark.parametrize(
    ("before", "after", "notes"),
    [
        # No `within` means every entrypoint; writing one covers fewer.
        (_required("@entrypoints"), _required("@entrypoints", "app.cli.**"), _ENTRY_GONE),
        (_required("@entrypoints", "app.cli.**"), _required("@entrypoints"), ()),
        # A glob source widened still obliges the original module.
        (_required("app.cmd.x"), _required("app.cmd.**"), ()),
        # `@entrypoints` and a glob do not stand in for each other.
        (_required("@entrypoints"), _required("app.**"), _ENTRY_GONE),
        (
            _required("app.cmd.x"),
            _required("@entrypoints"),
            ("required app.cmd.x must reach app.registry removed since B",),
        ),
    ],
)
def test_which_required_changes_are_a_weakening(before, after, notes):
    assert weakened_rules(RulesFingerprint(**before), RulesFingerprint(**after), since="B") == notes


def test_weakening_notes_are_sorted():
    """Forbid notes are gathered before exclude notes, so sorting reorders these."""
    before = RulesFingerprint(forbid=(("ui", "core"),))
    after = RulesFingerprint(exclude=("gen",))

    assert weakened_rules(before, after, since="B") == (
        "exclude gen added since B",
        "forbid ui -> core removed since B",
    )

# Pre-registration: a score that an unneeded import does not improve (#2092)

The owner approved the candidates, the 5% bar, the narrower G0 and the
disqualification of A on 2026-12-28; the other gates were tightened after review. No candidate has been implemented or run on
the bench.

## What is already known

None of this is evidence for any gate.

Posted on #2092, 2026-12-28: `overall` rose by more than 0.0005 on 1,932 of
9,974 added imports (19.4%), over all 29 bench projects (28 complete, and 44 of
up to 400 edits on home-assistant). Equality also rose in 86% of those,
modularity in 68%, depth in 35%, acyclicity in none. Only one axis rose in 258
(equality), 113 (depth) and 75 (modularity).

Seen while reviewing the first draft, on the #1909 fixture alone:

| `overall` | today | A | C | E |
|---|---|---|---|---|
| base | 0.5479 | 0.7841 | 0.7841 | 0.7378 |
| + 3 import-free modules | 0.5052 | 0.7841 | 0.7841 | 0.7378 |
| + 3 unused leaf imports | 0.6752 | 0.7322 | 0.7913 | 0.7463 |

The first draft's G0 required `overall` not to rise on the third row, which C and
E fail through modularity, an axis no candidate changes. **G0 was changed, after
seeing this table, to judge the equality axis only**, and `overall` is left to G1.

## Candidates

- **A.** Equality is `1 - Gini(out-degree)` over internal modules that import
  something, self-imports removed. **Disqualified by G5 before any bench run:**
  with one importing module it is 1.0, so a single god module scores perfectly.
- **C.** Equality is `1 - Gini` over the cyclomatic complexity of every function
  `walk_functions` returns in internal modules, and 1.0 below 20 functions. This
  is the swap `docs/SCORING.md` already plans. It needs a new scan, because graph
  nodes keep only per-module aggregates.
- **E.** Equality leaves the geometric mean and stays as a diagnostic.

Not a candidate: a top-share measure (#1909 option B), which rises on the defect
by construction. Modularity and depth are not changed.

## Gates

A candidate ships only if it passes all that apply to it. A rise is more than
0.0005 unless a gate says otherwise.

| Gate | Passes when |
|---|---|
| G0 fixtures | On the #1909 fixture, neither three import-free modules nor three unused leaf imports move the equality axis the wrong way (down, and up). Not applicable to E. The fixture has no functions, so it does not exercise C |
| G1 gaming | Pooled over all bench projects, `overall` rises on at most 5% of added imports |
| G1b trivial functions | Adding 10 complexity-1 functions to one existing module (the first by name that has a function): the median change in `overall` across projects is no more than 0.001 above today's |
| G2 harmless additions | Adding one empty module lowers `overall` by more than 0.001 on no project. Rises (acyclicity dilutes) are reported, not gated |
| G3 real improvements | Of import removals that reduce the number of modules in cycles, the share raising `overall` by more than 1e-9 is no more than 5 points below today's |
| G4 independence | Pearson `r` of the new axis with each other axis over the 29 pinned projects is below 0.7 in magnitude, on unrounded values. Not applicable to E |
| G5 concentration | With modules and edge count fixed, moving all imports into one module does not score higher on the axis (the disqualification of A). For C: with 20 functions and total complexity fixed, concentrating it in one function scores lower. Not applicable to E |
| G6 discriminant | The new axis spans at least 0.2 between its lowest and highest bench project. Not applicable to E |

#1909 also asks for actionability. It is not measurable here: the lever C offers
is "split the most complex functions", and the docs must say that.

C and E have the same equality term as far as an added import goes (none), so G1
does not rank them. **If C passes, C ships. E ships only if C fails.**

## How it is measured

The script is committed before the run and checkpoints per project. All 29
projects finish. Per project, over sorted internal module names with
`random.Random(1)`:

- G1: 200 random absent imports and up to 200 reversals of existing ones.
- G3: up to 200 of the removals described above.

All scores use `call_weighted=False`.

## What G1 does and does not claim

The 1% mark recorded on #2092 decided whether a documented caveat was enough. It
is not this fix's pass mark: 188 of the 9,974 edits (1.9%) raised only depth or
only modularity, which C and E do not touch, so 1% is likely out of reach. A
candidate that passes at 5% still lets some unneeded imports raise the score, and
the docs must say so.

## If nothing passes

No score change. `docs/SCORING.md` states the measured rate, and `diff` and
`simulate` stop calling a rise an improvement when the only change is added
imports (widening what #1909 already decided for equality). That gets its own
ticket.

## Cost of shipping

`overall` shifts for every project, so it is a score-shape change: bump
`GRAPH_SEMANTICS`, note the discontinuity in `docs/SCORING.md`, regenerate the
bench results and correlation table.

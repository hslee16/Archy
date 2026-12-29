# Pre-registration: a score that an unneeded import does not improve (#2092)

Draft. The candidates and thresholds below need the owner's approval, and no
candidate has been implemented or run.

## What is already known

Measured 2026-12-28 and posted on #2092, so it is not evidence for any gate:
`overall` rose by more than 0.0005 on 1,932 of 9,974 added imports (19.4%) over
28 bench projects. Equality also rose in 86% of those, modularity in 68%, depth
in 35%, acyclicity in none. Only one axis rose in 258 (equality), 113 (depth) and
75 (modularity).

## Candidates

- **A.** Equality is `1 - Gini(out-degree)` over modules that import something.
- **C.** Equality is `1 - Gini` over per-function cyclomatic complexity, the swap
  `docs/SCORING.md` already plans. An added import cannot move it.
- **E.** Equality leaves the geometric mean and stays as a diagnostic.

Not a candidate: a top-share measure (#1909 option B). A leaf that gains an
import lowers the top modules' share, so it rises on the defect by construction.

Modularity and depth are not changed. An import inside a community raises
Newman's Q by definition, and the depth study (#2083) has just shipped nothing.

## Gates

A candidate ships only if it passes all of them. Edits are one added import on
the bench graphs, sampled as on #2092 but with seed 1.

| Gate | Passes when |
|---|---|
| G0 fixtures | On the #1909 fixture: three import-free modules do not lower `overall`; three unused leaf imports do not raise it; one more import on the top importer does not raise it |
| G1 gaming | `overall` rises on at most 5% of added imports |
| G2 harmless additions | Adding one import-free module lowers `overall` by more than 0.001 on no bench project |
| G3 real improvements | Of single-import removals that shrink a cycle, the share that raises `overall` is no more than 5 points below today's |
| G4 independence | The new axis has `\|r\| < 0.7` with every other axis across the bench (not applicable to E) |

If more than one passes, the lowest G1 rate wins; a tie within 1 point goes to
the one that changes bench `overall` values least (mean absolute difference).

## What G1 does and does not claim

The 1% mark recorded on #2092 decided whether a documented caveat was enough. It
is not this fix's pass mark: 188 of the 9,974 edits (1.9%) raised only depth or
only modularity, which no candidate here touches, so 1% is likely out of reach.
5% would remove about three quarters of the rises seen today. A candidate that
passes still lets some unneeded imports raise the score, and the docs must say
so.

## If nothing passes

No score change. `docs/SCORING.md` states the measured rate, and `diff` and
`simulate` stop calling a rise an improvement when the only change is added
imports. That wording change gets its own ticket.

## Cost of shipping

`overall` shifts for every project, so it is a score-shape change: bump
`GRAPH_SEMANTICS`, note the discontinuity in `docs/SCORING.md`, regenerate the
bench results and correlation table.

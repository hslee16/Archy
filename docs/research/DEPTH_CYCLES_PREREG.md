# Pre-registration: a depth measure that a cycle cannot shorten (#2083)

Written and committed on 2026-12-28, before any candidate below was scored. The
gates do not change after results are seen. Results go in
`DEPTH_CYCLES_RESULT.md`, failures included.

## What had already been seen

Not everything here is blind. Before writing, the following had been measured on
`64dba540` over the bench corpus and is recorded in #2083: `max_depth`, a real
chain found by random search (a lower bound), the size-weighted longest path
(candidate A's raw value), and the largest cycle. No candidate's depth score,
overall score, correlation, rank order, run time or behaviour under added edges
had been computed. Candidate B had not been computed at all. G3 in particular was
written knowing that candidate A's value is several times the found chain on some
projects.

## The question

`depth` is the longest path of the SCC condensation, so a cycle counts as one
step. Is there a measure that a cycle cannot shorten, that is worth scoring?

## Candidates

- **A, size-weighted.** Each component weighs its number of modules; the value is
  the heaviest path through the condensation, minus 1. Score `1 / (1 + d / 8)`.
- **A2, size-weighted, midpoint recalibrated.** As A, with 8 replaced by the one
  number that makes the corpus median depth score equal today's median. It is
  computed from the data by that rule, never chosen.
- **B, realisable.** As A, but a path crosses a component by a shortest route from
  the module it enters at to the module it leaves from. Every value is the length
  of a real chain, so it never overstates. Score `1 / (1 + d / 8)`.
- **C, report only.** The score stays; the output says how many modules sit in
  cycles on the named chain (A's value beside `max_depth`).

A bounded longest-simple-path search is not a candidate: the problem is NP-hard,
so the answer would depend on the search budget. It is used only as a check.

## Corpus

Every project in `bench/projects.yaml` at its pinned SHA, `src_dir` only, internal
modules only, plus archy at `64dba540`. numpy is scanned with its `tempita`
directory excluded (#2085). A project that cannot be scanned is reported as not
measured.

## Gates

A candidate replaces the axis only if it passes all of them.

| Gate | Requirement |
|---|---|
| G1 deterministic | Same value on every project across 3 runs that differ in hash seed and node insertion order. |
| G2 never rewarded for an import | On every project, 1,000 seeded random single imports are added between existing modules, one at a time. The depth score rises in none. |
| G3 explainable | For every project, the reported value is either the length of one chain archy can list, or splits into two named parts (links between components, modules inside components) that sum to it. And it is at most 3 times the longest chain the random search finds. |
| G4 cost | On a generated graph of 10,000 modules and 50,000 imports with one 5,000-module cycle, the measure takes at most 2 seconds. |
| G5 rank stability | Spearman correlation of `overall` across the corpus, candidate against today, at least 0.90 (the bar of the 2026-05 redesign study). |
| G6 independence | Pearson `abs(r)` between the candidate depth score and each other axis below 0.70 (the OECD bar the same study used). |
| G7 still discriminates | No more than 10% of projects score below 0.05 on depth. |

## Decision rule, fixed now

- One or more of A, A2, B pass every gate: adopt the one with the highest G5.
- None passes: the score does not change. C ships if it passes G1, G3 and G4.
- C fails too: nothing ships, and the caveat in `SCORING.md` is all that is said.

A null is an expected outcome. No midpoint, threshold or corpus change after the
run rescues a candidate.

## Note on direction

Briand, Morasca and Basili's axioms for a "length" measure require that it not
increase when an edge is added inside a connected component. G2 asks the
opposite, because a score that agents optimise must not improve when an import is
added (#1057). That is a choice about gaming, not a claim about length.

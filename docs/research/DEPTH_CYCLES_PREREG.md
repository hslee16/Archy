# Pre-registration: a depth measure that a cycle cannot shorten (#2083)

Written and committed on 2026-12-28, before any candidate below was scored. The
gates do not change after results are seen. Results go in
`DEPTH_CYCLES_RESULT.md`, failures included.

## What had already been seen

Not everything here is blind. Before writing, these had been measured on
`64dba540` over the bench corpus and recorded in #2083: `max_depth`, a real chain
found by random search, the size-weighted longest path (candidate A's raw value),
and the largest cycle. No candidate's depth score, overall score, correlation,
rank order, run time or behaviour under added edges had been computed, and
candidate B's value had not been computed at all.

A review of the first draft, before any run, showed that the seen numbers already
decide two gates for A and A2:

- **G3:** A's value is more than 3 times the found chain on home-assistant,
  pytorch, ansible and scikit-learn.
- **G7:** a score below 0.05 means a depth over 152, which holds for more than
  10% of the corpus.

So **A and A2 are already known to fail.** They stay listed, and the gates stay
as written; the run reports their other gates for the record. The first draft
defined C as reporting A's value, which G3 also rejects. C is redefined below to
report B's chain. That change was made after seeing the numbers above, so C's
definition is not blind.

## The question

`depth` is the longest path of the SCC condensation, so a cycle counts as one
step. Is there a measure that a cycle cannot shorten, that is worth scoring?

## Candidates

- **A, size-weighted.** Each component weighs its number of modules; the value is
  the heaviest path through the condensation, minus 1. Score `1 / (1 + d / 8)`.
- **A2, size-weighted, midpoint recalibrated.** As A, with 8 replaced by the one
  number that makes the corpus median depth score equal today's median.
  Computed by that rule, once, and then fixed.
- **B, realisable.** The maximum, over every condensation path and every import
  crossing between its consecutive components, of the links between components
  plus the shortest distance inside each component from the module entered at to
  the module left from. In the first component the start is any of its modules,
  and in the last the end is any of its modules. A path visits a component once
  and a shortest route repeats no module, so every value is the length of a real
  chain. Score `1 / (1 + d / 8)`.
- **C, report only.** The score stays. Where it differs from `max_depth`, the
  output also gives B's value and lists that chain.

A longest-simple-path search is not a candidate: the problem is NP-hard, so the
answer would depend on the search budget.

## Corpus

Every project in `bench/projects.yaml`, `src_dir` only, internal modules only, at
its pinned SHA, except that the `archy` entry is read at `64dba540`. numpy is
scanned with its `tempita` directory excluded (#2085). Medians, G5 and G6 all use
this one set. A project that cannot be scanned is reported as not measured.

The "found chain" is the column of that name in #2083, frozen: it is not searched
again.

## Gates

A candidate replaces the axis only if it passes all of them.

| Gate | Requirement |
|---|---|
| G0 does the job | On fixtures: closing a chain into a cycle does not lower the value; lengthening a chain raises it, both outside a cycle and through one. |
| G1 deterministic | Same value on every project across 3 runs that differ in hash seed and node insertion order. |
| G2 never rewarded for an import | On every project, single imports not already present are added to the original graph, one at a time, seed 0: 1,000 between random modules, 200 inside the largest component, and every back import along the heaviest chain (up to 200). The depth score rises in none. |
| G3 explainable | The value is the length of one chain archy can list, or comes with the list of components on it and their sizes. It is at most 3 times the found chain on every project. |
| G4 cost | A committed generator (10,000 modules, 50,000 imports, seed 0, one 5,000-module cycle, the rest acyclic, imports chosen uniformly). The measure's median of 3 runs is at most 2 seconds on the machine that runs the study, which the result names. |
| G5 rank stability | Spearman correlation of `overall` across the corpus, candidate against today, at least 0.90. |
| G6 independence | Pearson `abs(r)` between the candidate depth score and each other axis below 0.70. |
| G7 still discriminates | No more than 10% of projects score below 0.05 on depth. |
| G8 legible | On two fixtures, one that adds a longer chain and one that adds a cycle, what the candidate reports says which of the two changed. |

G5 and G6 take the bar of the 2026-05 redesign study.

## Decision rule, fixed now

- One or more of A, A2, B pass every gate: adopt the one with the highest G5.
  That favours the smallest change from today, on purpose.
- None passes: the score does not change. C ships if it passes G0 (on the value
  it reports), G1, G3, G4 and G8.
- C fails too: nothing ships, and the caveat in `SCORING.md` is all that is said.

A null is an expected outcome. No midpoint, threshold or corpus change after the
run rescues a candidate.

## Note on direction

Briand, Morasca and Basili's axioms for a "length" measure require that it not
increase when an edge is added inside a connected component. G2 asks that an
added import never improve the score, because agents optimise it (#1057). That
is a choice about gaming, not a claim about length.

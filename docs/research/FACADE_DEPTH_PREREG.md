# Re-export facades and the depth and modularity axes: pre-registration (#1164)

**Status: PRE-REGISTERED, NOT YET RUN.** Written before any harness exists and
before any number for this question is known. Nothing here is changed to fit a
result; an edit after the run is an amendment and says so.

## Why this file exists first

[#916](https://github.com/hslee16/archy/issues/916) asked whether the score
drop seen on archy's own splits (#898, #910, #914: overall 0.635 to 0.614,
depth -0.133, modularity -0.044, no cycles or violations added) is a defect of
the metric or a real cost. The owner decided to measure it (#1164) before
touching the score, and #886 stands: the score definition does not change on one
observation. The order is the one `ORPHAN_MODULES_PRECISION.md` used: thresholds,
then arithmetic, then harness, then run, then decide. A result that misses the
threshold means the documented behaviour stands.

## What is already known (so the run is not mistaken for the first look)

Measured 2026-12-19 on `src` (125 internal modules): the longest import chain is
19 modules, 3 are facade-like (`archy.__main__`, `archy.cli`, `archy.mcp_runs`),
and contracting every facade gives 16. Two of the three are entry points, not
products of a split. So on archy, a facade can account for at most 3 of 19 levels
(see the comment on #916). This is one project. It sets a prior, not a verdict.

## Question

When a module is split and a re-export facade keeps the old import path, how much
do `depth` and `modularity` move, and is that movement caused by the facade or by
the split itself?

## Design

**Corpus.** The 27 projects of the standing bench (`bench/results.md`), at the
commits recorded there. A project whose graph cannot be built, or which has fewer
than 3 eligible modules (below), is dropped and listed, never scored as a zero.

**Unit.** One project. Per project the harness picks the single largest eligible
module: at least 8 top-level definitions and at least 300 code lines, not a
package `__init__`, not a test file. Ties break by qualified name. The cut is
mechanical and semantic-free: the module's definitions, in source order, split
into two halves by definition count. A split whose halves import each other in a
cycle is refused, the next candidate is tried, and the refusal is recorded. The
cut does not try to be a good design; it isolates the effect of the structure
change from design quality, and that limit is part of the result.

**Arms, per project, on the graph (not on rewritten source).**

- Baseline: the project graph as built.
- A, facade: the old module keeps only re-exports; both halves are new modules
  and every importer of the old module still imports the old module.
- B, no facade: the old module is removed; each importer is repointed to the
  half that owns the names it imports.

Both arms are produced by editing the built graph, so the only difference between
them is the one hop. Source rewriting would add parser confounds. **Validity
check before any bench number counts:** replay the arm A graph edit on archy's
own splits (#898, #910, #914, #922) at their parent commits and require the edited
graph to reproduce the real post-split graph's depth and modularity to within
0.005. If it does not, the harness is wrong and the run stops.

**Metrics.** Per project and arm, the change from baseline in the depth axis and
the modularity axis, in score units, plus overall. The two are reported
separately; nothing is pooled.

**Tolerance.** 0.02, the repository's existing tolerance for a score regression
(`score --strict`). A move at or under it is not a move.

## Verdict rule (fixed now)

Let N be the projects scored. The run is **inconclusive** if N < 20, and says so.

The facade is a **metric defect** only if all hold:

1. In a majority of the N projects, arm A moves depth by more than 0.02 downward.
2. In a majority of the N projects, arm B moves depth by 0.02 or less.
3. The median over projects of (A minus B) in depth is below -0.02.

Modularity is judged the same way as a second, independent finding, not as
support for the first.

If depth does not meet all three, the verdict is: **the drop is a real cost of the
extra hop**, #916 stays closed with the documented behaviour, and the null goes in
`docs/WHAT_DIDNT_WORK.md`. If both arms move depth by more than 0.02 in a majority,
the split itself costs depth and the facade is not what is responsible.

A defect verdict does not change the score by itself. It opens a design ticket, and
any change must clear the anti-theater test and the OECD axis gate (#886) first.

## Hazards named in advance

- **A depth that is exactly the same for every project** is an artifact until
  shown otherwise. Depth is the longest chain, so a split of a module off the
  longest path cannot move it; report, per project, whether the split module lies
  on a longest path. Projects off the path are reported, and the rule above is
  also computed on the on-path subset as a secondary reading, not as a rescue.
- **Selection:** the largest module is usually on the hot path, which favours
  seeing an effect. The secondary reading with the second-largest module guards
  against reading one choice as the whole.
- **One split per project** is far from archy's three simultaneous splits. A
  second cell applies three splits per project and is reported separately.
- **Checkpoint per unit**, one ledger row per project, append-only; a project that
  errors is retried, never scored clean; nothing here spends agent time, but the
  ledger rule in `AGENTS.md` still applies.

## What a result does not show

It does not show that a facade is good design, or that the CodeScene health gain
on the same splits is real. It measures one thing: how much archy's own axes move
because of the re-export hop.

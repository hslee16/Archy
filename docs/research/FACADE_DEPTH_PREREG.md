# Re-export facades and the depth and modularity axes: pre-registration (#1164)

**Status: PRE-REGISTERED, and since run: see
[`FACADE_DEPTH_RESULT.md`](FACADE_DEPTH_RESULT.md).** Written before any harness
existed and before any number for this question was known. Nothing here is changed to fit a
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

## Amendment 1, 2026-12-30: before the run

Written after the harness (`bench/facade_depth.py`, `bench/facade_split.py`) was
built and before it was run on the corpus. It fixes what the text above left open
and says what has been seen. No threshold and no part of the verdict rule changes.

**The corpus is 29 projects, not 27.** `bench/projects.yaml` has gained two since
the text above was written. All 29 are run, at the commits the manifest pins, with
archy itself read at `1e40555b` and not from the working tree.

**The validity check has run and passed.** Each of archy's four splits was replayed
on the graph at the parent commit, with each definition assigned to the module it
really went to, and set beside the real graph after. The limit is 0.005.

| Split | Depth, edited | Depth, real | Modularity, edited | Modularity, real |
|---|---|---|---|---|
| `cli` (#898) | 0.4706 | 0.4706 | 0.5911 | 0.5928 |
| `conventions` (#910) | 0.4444 | 0.4444 | 0.6160 | 0.6160 |
| `cli_render` (#914) | 0.4211 | 0.4211 | 0.6273 | 0.6268 |
| `layers` (#922) | 0.4000 | 0.4000 | 0.6334 | 0.6334 |

Depth is reproduced exactly on all four, and modularity to within 0.0017.

**What has been seen of the corpus.** Two projects were run once each to check the
plumbing, before this amendment was written: `requests` (primary module
`requests.models`: depth moved 0.000 in both arms) and `flask` (`flask.app`: depth
-0.0727 in arm A, 0.000 in arm B). The harness was restructured afterwards for
readability and both projects' output was byte-identical before and after. Nothing
below was chosen in view of those two results. The other 27 are unseen.

**Operational details, fixed here.**

- **A definition** is a top-level function, class, or assignment to a plain name.
  An assignment to a dunder name such as `__all__` is not one.
- **Code lines** are the lines that are neither blank nor only a comment.
- **Largest** means most code lines. A module that cannot be read or parsed is not
  eligible. A **test file** is one under a `test`, `tests` or `testing` directory,
  or named `test_*.py`, `*_test.py` or `conftest.py`.
- **The cut.** With an odd number of definitions the first half takes the extra
  one. The parts are named `<module>_part1` and `<module>_part2`.
- **An import the module made** goes to each part that has a definition naming
  what it binds, or containing the import or a call through it. An import that no
  definition uses stays on the facade in arm A and goes to the first part in arm B.
- **A part that names a definition of the other part** imports it. If each names
  the other the split is refused, as the text above says.
- **An importer in arm B** is pointed at the part that owns each name it takes.
  When the names it takes are not known (`import m`), it is pointed at both parts.
  When it takes a name the module only imported from somewhere else, it is pointed
  at that somewhere else, which is what removing the facade's hop means.
- **"Arm B moves by 0.02 or less"** is read on the absolute value: a rise of more
  than 0.02 is a move too. "Arm A moves downward by more than 0.02" is a fall.
- **The second-largest reading** uses the next eligible module whose split is not
  refused. **The three-split cell** applies the first three such modules in turn,
  each arm on the graph its previous split left, and is not measured for a project
  with fewer than three.
- **Complexity** does not change in either arm: the functions are the same, and
  their counts stay with the module in arm A and go to the first part in arm B.
- **Scores** are computed on the internal graph, with third-party and standard
  library modules removed, as the standing bench does.

**The ledger** is `bench/cache/facade_depth/ledger.jsonl`: one row per project,
written whole in one append. Only a row with status `ok` counts as done; an error,
a stall or a crash is recorded and run again.

# Pre-registration: a Low Cohesion detector from a module's reference graph (#923)

Written and committed before the detector was run on any module but `layers.py`.
The bars below do not change after results are seen. Results go in
`LOW_COHESION_RESULT.md`, failures included.

## The question

Six modules in this repository were split by hand into several modules each. If
the connected components of a module's own reference graph do not resemble the
groups those splits used, a detector that reports "split this file along these
lines" is not worth building. If they do, the second question is whether it stays
quiet on modules nobody thinks need splitting.

## What has already been seen

The exploratory run on 2026-12-19 (recorded on #923) tried the hub cut-off `K` at
4, 3 and 2 on the pre-split `layers.py` and saw that only 3 gave groups like the
real ones. `K = 3` and the size floor below were therefore chosen on `layers.py`.
**`layers.py` is the development sample: it is reported and counts toward no bar.**

Before fixing the bars, the control arm was piloted on all six modules with
`bench/low_cohesion.py truth`, which computes the ground truth and the baseline
and does not run the detector, and the detector was run on `layers.py` alone
(`bench/low_cohesion.py dev`):

| Module | Definitions | Mapped | Modules after the split | Baseline ARI |
|---|---|---|---|---|
| `layers.py` (development) | 61 | 61 | 4 | 0.2995 |
| `cli.py` | 65 | 65 | 7 | 0.2893 |
| `conventions.py` | 94 | 94 | 6 | 0.3222 |
| `cli_render.py` | 88 | 87 | 6 | 0.3300 |
| `mcp_runs.py` | 55 | 52 | 4 | 0.2988 |
| `mcp_runs_check.py` | 23 | 22 | 5 | 0.2708 |

On `layers.py` the detector scores ARI 0.5462 at `K = 3` (pair precision 0.7778,
pair recall 0.5791), 0.4549 at `K = 2` and 0.0498 at `K = 4`.

CodeScene's verdicts were also recorded before the run, in
`bench/low_cohesion_labels.json`: it reports Low Cohesion on four of the six
pre-split modules (`layers.py`, `cli_render.py`, `mcp_runs.py`,
`mcp_runs_check.py`), not on the pre-split `cli.py` or `conventions.py`, and on
none of the 173 Python files under `src/archy` at 04a3d6a1.

## The detector

Fixed here and implemented in `bench/low_cohesion.py`.

- **Definitions:** a module's top-level functions, classes, and assignments to a
  plain name (dunder names such as `__all__` excluded).
- **Edge:** two definitions are joined when the statement of one contains an
  `ast.Name` whose id is the other, decorators and annotations included.
- **Hubs:** a definition named by **3 or more** other definitions is set aside.
- **Components:** the connected components of what is left.
- **Flag:** a module is flagged when **2 or more** components have **4 or more**
  definitions each.

## The ground truth

For each split, the pre-split file is read at the parent of the split commit. A
definition's true group is the one `src/archy` file, among those the split commit
added or modified, that defines the same top-level name at the split commit. A
name found in no such file or in several is dropped and counted.

| Module | Split commit | Role |
|---|---|---|
| `layers.py` | 64946cc0 (#922) | development |
| `cli.py` | 9abc0a8b (#898) | test |
| `conventions.py` | c8ae7a50 (#910) | test |
| `cli_render.py` | b7887be6 (#914) | test |
| `mcp_runs.py` | 68e9e434 (#925) | test |
| `mcp_runs_check.py` | 4fd8b95e (#1335) | test |

## Bar 1: the components resemble the real split

The measure is the adjusted Rand index (ARI) between the detector's grouping and
the true groups, over the mapped definitions. Each hub is a group of its own, so
setting definitions aside costs agreement. ARI is 0 for a grouping
no better than chance, including "everything in one group" and "every definition
alone", and 1 for an exact match.

The baseline cuts the definitions, in source order, into as many near-equal runs
as the split made modules. It is told the true number of modules, which the
detector is not.

**Required: on at least 4 of the 5 test modules, ARI of 0.45 or more, and above
that module's baseline.**

Fewer than 4 fails the bar. Pair precision, pair recall, the component sizes and
the results at `K = 2` and `K = 4` are reported; a pass at another `K` does not
rescue a fail at `K = 3`.

## Bar 2: the flag agrees with CodeScene

- **Positives:** the three test modules CodeScene reports Low Cohesion on
  (`cli_render.py`, `mcp_runs.py`, `mcp_runs_check.py`, pre-split).
  **Required: all 3 flagged.**
- **Negatives:** the Python files under `src/archy` at 04a3d6a1 with 8 or more definitions
  (the fewest a flag needs). CodeScene reports Low Cohesion on none.
  **Required: at most 5% flagged.**

The pre-split `cli.py` and `conventions.py` are reported and count toward
neither side: people split them and CodeScene did not flag them, so no answer is
plainly right.

## What each outcome means

- **Both bars pass:** the detector is worth a ticket to build as an advisory
  finding in `archy health`, with the grouping as its output. The score does not
  change.
- **Bar 1 fails:** the components do not predict where a person cuts. Nothing is
  built, and #923 is closed with the result.
- **Bar 1 passes and Bar 2 fails:** the grouping is useful once someone has
  decided to split a file, and the flag is not. Nothing flags; whether to offer
  the grouping on request is a separate decision for the owner.

## Not claimed

That a split along these components makes a module better, or that an agent or a
person acts on the finding. Six modules from one repository, split by one
maintainer within four weeks, are a small and related sample: a pass here licenses
building the advisory, not a claim about other codebases.

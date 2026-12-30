# Low Cohesion detector: result (#923)

Judged by [`LOW_COHESION_PREREG.md`](LOW_COHESION_PREREG.md), which was merged
(#2116) before the detector was run on any module but `layers.py`. Produced by
`uv run python bench/low_cohesion.py run`; the full output is
`bench/low_cohesion_results.json`, and a second run reproduces it byte for byte.

**Decision, by the fixed rule: both bars fail. The detector is not built and #923
is closed.**

## Bar 1: the components resemble the real split

Required: on at least 4 of the 5 test modules, an adjusted Rand index (ARI) of
0.45 or more and above the source-order baseline. **Measured: 1 of 5.**

| Module | Baseline ARI | Detector ARI | Pair precision | Pair recall | Result |
|---|---|---|---|---|---|
| `layers.py` (development, not counted) | 0.2995 | 0.5462 | 0.7778 | 0.5791 | |
| `cli.py` | 0.2893 | 0.3687 | 0.8495 | 0.2715 | **fail** (below 0.45) |
| `conventions.py` | 0.3222 | 0.0212 | 0.2161 | 0.6475 | **fail** (below the baseline) |
| `cli_render.py` | 0.3300 | 0.4856 | 0.8694 | 0.3968 | pass |
| `mcp_runs.py` | 0.2988 | 0.1682 | 0.4658 | 0.2259 | **fail** (below the baseline) |
| `mcp_runs_check.py` | 0.2708 | 0.2469 | 0.5714 | 0.3030 | **fail** (below the baseline) |

On three of the five, cutting the file into equal runs in source order agrees with
the real split better than the detector does.

How it fails differs by module:

- **`conventions.py`: one blob.** 74 of 94 definitions form a single component
  that spans all six modules of the real split. 13 hubs were set aside and it
  was not enough.
- **`cli.py` and `cli_render.py`: right but in pieces.** What the detector
  groups mostly did end up together (precision 0.85 and 0.87), but 17 and 19
  definitions are left alone and the rest sit in seven and nine components (six
  of each with four or more definitions), so most of the real grouping is not
  found (recall 0.27 and 0.40).
- **`mcp_runs.py` and `mcp_runs_check.py`: mixed components.** The largest
  component of `mcp_runs.py` sends 7 definitions to `mcp_runs_graph`, 5 to
  `mcp_runs_check` and 1 to `mcp_runs_core`.

Other cut-offs, reported as the pre-registration requires and rescuing nothing:

| Module | `K = 2` | `K = 3` | `K = 4` |
|---|---|---|---|
| `cli.py` | 0.2084 | 0.3687 | 0.4364 |
| `conventions.py` | 0.3437 | 0.0212 | 0.0229 |
| `cli_render.py` | 0.3364 | 0.4856 | 0.3432 |
| `mcp_runs.py` | 0.1734 | 0.1682 | 0.0528 |
| `mcp_runs_check.py` | 0.2222 | 0.2469 | 0.2469 |

No `K` reaches 0.45 on more than one module. The best `K` is 4 for `cli.py`, 2
for `conventions.py` and 3 for `cli_render.py`, which is what the exploratory
run on `layers.py` suggested: the cut-off is the whole heuristic, and the right
one differs from file to file.

## Bar 2: the flag agrees with CodeScene

- **Positives. Required: all 3 flagged. Measured: 3 of 3.** `cli_render.py`
  (components of 18, 11, 11, 7, 7 and 4), `mcp_runs.py` (13, 12, 7, 5, 4) and
  `mcp_runs_check.py` (6, 6, 5).
- **Negatives. Required: at most 5% flagged. Measured: 27 of 107, 25.2%.**
  107 of the 173 Python files under `src/archy` at 04a3d6a1 have 8 or more
  definitions. CodeScene reports Low Cohesion on none of them, and the detector
  flags 27.

Fifteen of the 27 are modules that the six split commits created, as they stand
at 04a3d6a1, among them `mcp_runs_check.py`, `mcp_runs_diff.py`,
`layers_check.py` and `cli_render_git.py`: the detector asks for files to be
split again that were split along lines a person chose.

Reported and counted on neither side: the pre-split `cli.py` is flagged (8, 7,
7, 5, 4, 4) and the pre-split `conventions.py` is not (one component of 74).
CodeScene flagged neither.

## What this does and does not show

- Connected components of a module's reference graph, with one fixed cut-off for
  shared definitions, do not predict where this repository's maintainer cut six
  modules, and they flag a quarter of the files nobody thinks need cutting.
- It does not show that no cohesion measure can work. CodeScene's own check (it
  names LCOM4 in its finding) separated the same files correctly by its own
  labels, which is how the labels were made. A different graph, a per-file
  cut-off or a different component rule is a new idea that needs its own
  pre-registration, and `layers.py` plus these five modules are now all seen:
  they cannot be the test sample again.
- Six modules from one repository, split by one maintainer within four weeks,
  are a small and related sample.
- The labels for Bar 2 are CodeScene's verdicts, so Bar 2 measures agreement
  with CodeScene, not whether a flagged file should be split.

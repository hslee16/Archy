# Pre-registration: can archy reproduce Bumpy Road and Overall Code Complexity? (#1338, #1339)

Committed 2026-12-22, **before either rule was run over the bench corpus**. The
thresholds below are fixed. A result that misses one is written up as a miss, the
detector is not shipped, and neither rule is changed after seeing corpus results.

Method: #1461. Predecessor: [`HEALTH_REPRODUCIBILITY_PREREG.md`](HEALTH_REPRODUCIBILITY_PREREG.md).
Reference tool: `cs version 1.0.58 (b2580d71)`.

## What is and is not claimed

A pass licenses only "archy flags the same functions (or files) as `cs`". It says
nothing about defects, effort or agent runs, and it is no case for a score axis;
`archy score` is not touched.

## Rules, fixed by synthetic probes only

The probes were about 160 small files given to `cs review` (2026-12-22). Both rules
reproduce `cs` on all of the probe files. That is calibration, not a result: the
rules were fitted to those files.

**Bumpy Road Ahead** (`archy.health_bumps.bumpy_road_bumps`), per function, flagged
at 2 bumps or more. The functions are the ones `archy health` measures.

- A nesting construct is an `if` chain, a `for`/`while` loop, an `except` clause, or
  a ternary that is assigned or called for effect. `try`, `with`, `match`, nested
  `def` and `class` are looked through, and an `except` body sits beside its clause.
- An `if` chain has one branch per arm (`if`, each `elif`, `else`); a loop has one
  (its `else` included).
- A branch holding constructs that themselves hold constructs counts their bumps.
  Otherwise it counts one if it reaches depth 2: a first branch does so by holding
  a construct or by sitting inside one, an `elif` or `else` only by holding one.

**Overall Code Complexity**, per file: at least **7** measured functions, and the
mean of `archy.health_cc.cs_cyclomatic` over them **above 4** (exactly 4 is not
flagged; 6 functions are never flagged, whatever their mean).

## Data

- Projects: every entry of `bench/projects.yaml` at its pinned SHA. `archy`,
  `click` and `requests` are left out as the #870 pilot.
- Files: tracked `*.py`, excluding any path with a `tests`, `test`, `docs`,
  `examples`, `migrations` or `vendor` segment.
- A file `cs` gives no score, or that archy cannot read or parse, is dropped from
  both sides and counted as dropped, never as clean.
- A project whose `cs review` fails or exceeds 45 minutes is listed as not measured.
- Harness: `bench/health_parity.py`, one ledger row per project.

## Matching and measure

- Bumpy Road: the unit is (file, function name, start line), with the #870 resolver
  (3-line window, then containment). A `cs` finding that resolves to no function
  still counts against agreement.
- Overall Code Complexity: the unit is the file.
- Jaccard index of the two flag sets, pooled over all projects, each project's own
  index reported beside it.

## Pass bar

Each detector is judged alone: **pooled Jaccard of at least 0.80**. At 0.80 or
above it ships in `archy health` (CLI text, CLI JSON, MCP). Below, it does not ship.

If the projects split by median file count differ by more than 0.15 in Jaccard,
both halves are reported and the detector must pass in each.

An index of exactly 1.000, or a detector with no flags on either side in most
projects, is checked as a harness artifact before it is believed.

## Not pre-registered

The same run also reports the five shipped smells before and after the #1243 fix
and the positional-only argument rule. Those passed their bar in #870 and #1160;
the numbers are a description, not a new test.

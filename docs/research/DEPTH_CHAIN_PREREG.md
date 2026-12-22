# Pre-registration: longest chain and the cut that shortens it (#1721)

Written and committed before the feature was built or run on any corpus. The
bars below do not change after results are seen. Results go in
[`DEPTH_CHAIN_RESULT.md`](DEPTH_CHAIN_RESULT.md), failures included.

## What is reported

Over the graph `score` reads, with each import cycle collapsed to one step:
`depth` (links in a longest chain), one such chain, how many chains tie,
whether that chain starts in a test and how many of the tied chains do, and a
smallest set of imports without which no chain of `depth` links is left, with
the depth that results.

A "link" the cut may name is an import between two different steps. Imports
inside a cycle are not tried, and the output says so when a longest chain goes
through a cycle. Among smallest sets, the one with the fewest imports written in
test modules is taken. A set of more than 10 imports is not listed, only counted.

## Corpus

Every project in `bench/projects.yaml` at its pinned SHA (the `archy` entry at
`ecb91328`), internal modules only (the `score` default). Each is scanned twice:
its `src_dir`, and its repository root, which is where tests come in. A scan
that cannot be run is reported as not measured, never as passed.

## Bar 1: the stated amount

**Required: 100% of reported cuts.** For every listed cut, deleting exactly the
listed imports from the graph and recomputing depth gives the stated
`depth_after`, and that is lower than `depth`.

The recomputation is `bench/depth_chain_oracle.py`, which has its own cycle
collapse and longest-path code and imports nothing from the module under test.
It reads the serialized payload. The same script also checks, each required at
100%:

- `depth` equals its own longest path, and the shown chain is a real chain of
  that many links.
- The tie count and the count of tied chains starting in a test equal its own.
- Where the output says no single link shortens the depth, deleting any one
  inter-step import leaves the depth unchanged.

## Bar 2: blind hand judgment of the cuts

**Sample.** Every distinct listed cut over the corpus; if more than 40, a
sample of 40 drawn with `random.Random(1721)`. The judge is not the author of
the feature and sees neither these thresholds nor any expected result.

**Question per cut.** Could every import listed be removed by an ordinary
refactor of this codebase (move a definition, pass a value in, drop a re-export
or an unused import) that keeps behaviour and leaves the design no worse?
`yes` or `no`. Unsure counts as `no`. Precision is the share of `yes`.

**What each result allows.**

| Precision | Output |
|---|---|
| 0.70 or more | wording that advises a remedy is allowed |
| 0.40 up to 0.70 | the cut is shown as bare fact only |
| below 0.40 | no cut is shown |

Until the judgment is in, the output is bare fact with no remedy verb. A result
below 0.40 removes the cut from the output; the chain and counts stay.

## Not claimed

That any of this changes what an agent does, or that a lower depth is a better
design.

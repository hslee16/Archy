# SlopCodeBench's definitions of slop, against what archy measures (#1013)

**Conclusion: nothing new to build.** Each of SlopCodeBench's measures is either
already reported by archy in a form an agent can act on, belongs to a linter, or
is a single number with no next step. No follow-up ticket is filed.

The question was what to take from the benchmark's definitions. Running the
benchmark was out of scope, and
[#480](https://github.com/hslee16/archy/issues/480) had already decided against
adopting it.

## How this was read

Source only, through the GitHub API on 2026-12-30. Nothing was cloned, installed
or run, and no number was computed on any tree.

| Short name | Repository | Commit | Licence |
|---|---|---|---|
| SCB | `SprocketLab/slop-code-bench` | `590b23a8` (`main`) | MIT |
| CHK | `gabeorlanski/scb-check` | `adf82d88` (tag `v0.1.3`) | Apache-2.0 |
| SCB, paper era | `SprocketLab/slop-code-bench` | `21dd1f58` (2026-03-24) | MIT |

**The definitions are no longer in SlopCodeBench.** At `590b23a8` it holds no
rules, no clone detector and no scoring code. It runs
`uvx scb-check==0.1.3 check --report --include-all <snapshot>`
(`src/slop_code/metrics/checkpoint/driver.py` L28, L77-84) and reads the scores
from the report. The in-repo version was removed in `8e3a8b69`. Everything below
is the pinned checker, CHK, unless it says otherwise. CHK 0.1.3 reads Python only.

## The definitions

**Erosion** is the share of complexity mass held by complex functions:

    erosion = sum(CC * sqrt(SLOC), functions with CC > 10) / sum(CC * sqrt(SLOC), all functions)

(`reporting/score.py` L93-105, `models.py` L16, L111-121.) One number per tree.

- **CC** is CHK's own count, not radon's: 1 plus one for each `if`, `elif`,
  `for`, `while`, `except`, `assert`, comprehension, boolean operator, ternary
  and comprehension `if` (`analysis/symbols.py` L26-42, L106-111). A nested
  function's branches are counted in the outer function as well. `match` adds
  nothing.
- **SLOC** is the lines that carry a token other than a comment, less docstring
  lines (`analysis/loc.py` L32-50).

**Verbosity** is the share of SLOC lines flagged by any of three sources, as a
union of line numbers, so a line flagged twice counts once (`score.py` L77-83,
L119-127):

1. **Clones.** An exact hash of a normalised syntax subtree
   (`analysis/clones.py`). Candidates are functions and `if`, `for`, `while`,
   `with`, `try` and `match` blocks of 3 or more SLOC lines, pooled across all
   files. Identifiers are renamed in order of first use and literals fold by
   type, so this finds exact and renamed copies and nothing looser.
2. **ast-grep rules.** 197 rules in 8 files
   (`src/scb_check/resources/slop_rules/`): conditionals 46, loops and
   comprehensions 35, dict patterns 29, defensive code 26, miscellaneous 23,
   boolean and comparison 16, type conversions 16, type annotations 6. Examples:
   `for-range-len`, `bool-comparison`, `chained-dict-get`,
   `defensive-try-soup-function` (three or more `try` blocks in one body). Every
   line of the matched node is flagged.
3. **Trivial wrappers.** A function whose only statement is a `return`, or an
   alias of a function (`analysis/trivial_wrappers.py`). The paper-era code did
   not have this source.

SlopCodeBench passes `--include-all`, which turns off the ignore comments and
the per-rule minimum counts (`pipeline.py` L136-138), so every raw hit counts.

**The paper's "137 rules" is out of date.** `configs/slop_rules.yaml` at
`21dd1f58` has exactly 137 rule ids, which matches the paper's month. The pinned
checker has 197. The paper-era clone detector also worked one file at a time;
pooling across files came later.

**Change between two revisions.** CHK scores one tree and has no diff mode.
SlopCodeBench reports the relative change in whole-tree verbosity between
checkpoints, and nothing for erosion (`checkpoint/delta.py` L14-17, L39-51).
Neither separates slop a change added from slop that was already there.

## Against archy

| SlopCodeBench measure | archy today | Same definition? | Recommendation |
|---|---|---|---|
| Per-function CC | Two counts: `archy.complexity` (feeds `score`, `hotspots`, `what-to-refactor-next`) and the CodeScene count in `health_cc.py` (feeds `health` and the smells in `diff`) | No. See the table below | **Skip.** A third count adds a third number for one idea |
| Erosion (share of complexity mass over a threshold) | Nothing. The only concentration measure is a Gini over module out-degree | n/a | **Skip.** See "Why not erosion" |
| Functions over a CC threshold | `archy health` lists each one by name (Complex Method, CC of 9 or more) | Close: 9 or more against more than 10, on different counts | **Covered** |
| New complex functions between two revisions | `archy diff` lists smells gained and cleared; `--strict-smells` gates on a gained one | SlopCodeBench has no per-change measure | **Covered**, and already narrower than the benchmark's |
| Clones | `archy duplicates`: whole function bodies of 30 or more syntax nodes, every identifier folded to one token, with a variant tier for benign copies and an opt-in near-miss tier | No. See the table below | **Covered** for functions. Block-level clones: **skip** |
| Clone ratio (cloned lines over all lines) | Nothing. `duplicates` ranks groups and reports no share | n/a | **Skip.** A share names no group; the list does |
| Change in clones between two revisions | Nothing | n/a | **Skip.** The nearest finding was measured and failed (Study 10 in [`WHAT_DIDNT_WORK.md`](../WHAT_DIDNT_WORK.md): precision 0.160 against a 0.40 kill line) |
| 197 ast-grep rules | Nothing. archy has no pattern rules; `health`'s seven smells are counts over a function or a file | n/a | **Leave to ruff and ast-grep** |
| Trivial wrappers | `duplicates` demotes trivial bodies to its variant tier; nothing lists wrappers | n/a | **Leave to a linter** |

### Where the two CC counts and the two clone detectors disagree

| | scb-check 0.1.3 | `archy.complexity` | `archy health` (CodeScene's count) |
|---|---|---|---|
| "Complex" means | CC above 10 | no per-function line; the score axis reaches zero at a mean of 9 | CC of 9 or more |
| A nested function's branches | counted in the outer function too | not counted in the outer | counted in the outer |
| `assert` | 1 | 0 | 0 |
| `match` cases | 0 | 1 for each refutable case | 0 |
| Ternary | 1 | 1 | 0 |
| `else` of an `if`, `raise` | 0 | 0 | 1 each |
| Weighted by size | by `sqrt(SLOC)` | no | no |

| | scb-check 0.1.3 clones | `archy duplicates` |
|---|---|---|
| Unit | a function, or an `if`/`for`/`while`/`with`/`try`/`match` block | a whole function body |
| Smallest counted | 3 SLOC lines | 30 syntax nodes |
| Identifiers | renamed consistently, so two copies must rename the same way | all folded to one token, so an inconsistent rename still matches |
| Looser than a renamed copy | no | opt-in near-miss tier |
| Benign copies (overloads, tests, vendored code) | counted | demoted to a variant tier, never hidden |
| Reports | flagged lines, and their share of all lines | ranked groups |

So a SlopCodeBench erosion or clone figure and an archy figure for the same tree
are not comparable, and archy's documents should not quote one as the other.

## Why not erosion

- **It gives an agent nothing to do.** "Erosion rose 0.03" names no function.
  `archy health` already names each function over its limit, and `archy diff`
  names the ones a change added.
- **The paper's own numbers do not support it as a signal.** From the full-text
  read recorded on #1013 (v2 of arXiv 2603.24755, Table 6; not re-read for this
  document): erosion correlates -0.018 with the next checkpoint's pass rate and
  0.167 with cost, and plain line count does better on both (-0.212 and 0.502).
- **It is not architecture.** It is a concentration of per-function complexity
  and uses no import information, so it does not belong among the score's axes.
- **The only interventions the paper tested were two prompts**, which lowered
  starting erosion, lowered the strict pass rate, raised cost and left the slope
  unchanged. That is the same shape as the six delivery interventions measured
  here (Study 8), none of which was positive.

## Why not the rest

- **Verbosity rules.** The same read found verbosity growth to be 96%
  duplication and 0.3% rule hits, so the rules contribute almost nothing to the
  trend the benchmark reports. They are expression-level idioms, several of which
  ruff already has by description. The rules were not mapped to ruff one by one.
- **Block-level clones at 3 lines.** archy's 30-node floor and variant tier exist
  because short, benign copies drown the list. Lowering the unit to a 3-line `if`
  block goes the other way, and Study 10 found that even function-level findings
  scoped to a diff were wrong five times in six.
- **A clone share and its change.** A share is the list with the names removed.

## Not verified

- The paper was not re-read; its figures are quoted from the earlier full-text
  read. Which checker version produced the published numbers is not established.
- The published 0.1.3 package was not opened; the git tag was read and assumed to
  match it.
- Nothing was run, so how far the definitions differ on real code is not known,
  only that they differ.
- How ast-grep reports the line span of a composite rule, and the edge cases of
  trivial-wrapper detection, were not tested.

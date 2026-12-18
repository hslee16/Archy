# Pre-registration: can archy reproduce CodeScene's Complex Method? (#1160)

Committed 2026-12-18, **before any run over the bench corpus**. Thresholds below
are fixed. A result that misses one is written up as a miss; none is
reinterpreted afterwards.

Background: [`CODESCENE_HEALTH_MODEL.md`](CODESCENE_HEALTH_MODEL.md),
[`HEALTH_REPRODUCIBILITY_PREREG.md`](HEALTH_REPRODUCIBILITY_PREREG.md) (the first
round, where Complex Method missed at pooled Jaccard 0.673), and #886 (what the
two tools count differently). Ticket: #1160, under the epic #1461. The decision
it feeds: whether `archy health` reports Complex Method, with a separate, clearly
named CodeScene-compatible count (decided on #886, 2026-12-02). `archy.complexity`
and every `archy score` baseline stay as they are.

## Question

Does a cyclomatic count with the construct rules below flag the same functions
that `cs review` reports as Complex Method, on real projects, closely enough to
report it as "the same finding"?

## What is and is not claimed

A hit licenses only "archy reports the same flagged functions as `cs`". It does
not license "healthier code", fewer defects or better agent runs, and it is not a
case for changing the score's complexity axis. The reference is a vendor tool whose
own validity this repository has not checked. A count that is almost right makes a
false claim about a gate the user cannot see, so a near miss is a null.

## The rule, fixed now

`cc = 1 +` the number of each of the following inside the function, with the
branches of any nested function or lambda counted into the enclosing function:

| construct | counts |
|---|---|
| `if` and `elif` | 1 each |
| `else:` of an `if`, including the `else:` that ends an `elif` chain | 1 |
| `for`, `while`, `except` clause | 1 each |
| `raise` | 1 |
| each `and` / `or` operand after the first, in any expression | 1 each |
| each `for` clause of a comprehension or generator expression (its `if` filters count 0) | 1 each |

Not counted: `else:` of `for`, `while` or `try`; conditional expressions; `match`
and `case`; `assert`; `with`; `try`/`finally`; `break`, `continue`, `return`;
`not`; chained comparisons; `def` and `lambda` themselves. A function is flagged at
`cc >= 9`, the threshold `cs rules-config list-thresholds --language python`
reports.

Functions measured: top-level functions and methods of top-level classes, as in
the first round, since `cs` did not flag a function nested inside another function
for argument count and nothing says it does here.

Where the rule came from: synthetic probes on 2026-12-18 (the comprehension row was settled by a second probe the same day, before this document was committed), `cs review` on a function
holding 12 repeats of one construct (cc is then 13 per single count, 25 per double),
recorded in the epic #1461. It was then compared once with `cs` output on library
code, which is **not** a result (see Disclosure).

## Oracle

`cs review --output-format json`, one call per file. A function is **flagged by
`cs`** when it appears in the `Complex Method` list **or** in the `Brain Method`
list: `cs` reports a function that is a Brain Method only under that name, so
comparing against the Complex Method list alone would count every Brain Method as
an archy-only flag. Where a function is in the Complex Method list, its `cc = N`
detail is the oracle's value; a Brain Method has none.

Files `cs review` returns no score for are **dropped, never counted as clean**.
The `cs` version string is recorded in the result.

## Data

- Projects: every entry in `bench/projects.yaml` at its pinned SHA, via
  `bench/_common.clone_or_update`, run through `bench/health_repro.py`.
- Files: tracked `*.py`, excluding any path with a `tests`, `test`, `docs`,
  `examples`, `migrations` or `vendor` segment. The unit is the function.
- Matching: same file and name; if not unique, the nearest start line within 3
  lines, which also covers a decorated function that starts on the decorator line
  in one tool and the `def` line in the other.
- Pilot: `archy`, `click` and `requests`, to catch harness bugs only. They are
  excluded from the result and may not change the rule or any threshold below.
- Cost guard: a project is skipped, and listed as skipped with the reason, if
  `cs review` over its files exceeds 30 minutes. A skipped project is not scored
  as agreeing.

## Measures

1. **Flag-set agreement:** Jaccard index of flagged functions, pooled over all
   projects, with each project's own index beside it.
2. **Value agreement:** among functions flagged by both sides where `cs` gives a
   `cc` value, the share whose archy value equals it, and the distribution of the
   differences.
3. **Boundary errors:** functions where the two sides disagree on being at or above
   9 and the value differs by 1 (a one-construct miscount), reported separately,
   because they are the disagreements a user would see as a wrong finding.

## Thresholds, fixed now

The count **ships** (as a separately named count in `archy health`, on all three
surfaces in one change) only if **all** of these hold:

- pooled Jaccard of the flagged sets is at least **0.90**;
- value agreement among shared flags is at least **0.90**;
- no project's own Jaccard is below **0.80**.

Otherwise Complex Method stays omitted and the report keeps saying so, whatever the
margin. In particular a pooled Jaccard between 0.80 and 0.90 is **not** a ship: it is
better than 0.673 and still a count that disagrees with `cs` on more than one
function in ten, which is a false claim about a gate.

The bar is higher than the first round's 0.80 on purpose. The goal set on #1461 is to
match as closely as possible, and a flag that disagrees at the boundary is a finding
the user can see is wrong.

## Disclosure of what was seen before this was written

Before this document, on 2026-12-18, the rule was checked once, exploratorily, on
about 560 functions of library code: click, networkx algorithms, pydantic internals,
pyyaml, one pygments lexer, and archy's own `src/`. It gave Jaccard 0.936 against the
union of the Complex Method and Brain Method lists, with identical values for 92.9% of
shared flags; 33 archy-only flags and 27 off-by-one values were left unexplained.
Those numbers were seen before the thresholds above were set, so they cannot count as
the pre-registered test, and the thresholds were chosen knowing them. To limit the
leak:

- the corpus run is over the 26-project bench, a different and much larger sample;
- `pydantic` and `pygments`, which are in the bench and were partly seen, are reported
  **with and without**, and the ship decision uses the number **without** them if the two
  sides differ on any threshold;
- `archy` and `click` are the pilot, so they are not in the result.

## What would change the plan

- The rule fails any threshold: do not tune the rule on the corpus and rerun. Write
  down which construct the residuals point at, probe it with `cs` on synthetic files,
  and register a **new** version of this document with its own thresholds before any
  second run.
- Large and small projects differ by more than 0.15 in Jaccard: report both and do
  not pool.
- The residuals are dominated by one construct no probe explains: say so, and leave
  Complex Method omitted.

## Threats, stated up front

- `cs` changes between releases. The version is recorded, and the rule is tied to it.
- The oracle's `cc` value is printed only for functions `cs` flags, so value agreement
  is measured on flagged functions only, which are the high-complexity tail. It says
  nothing about how the two counts compare on small functions.
- Agreement with `cs` is not agreement with anything else. A high result is evidence
  the count is not buggy, not evidence it measures quality.
- archy's own cyclomatic comes from tree-sitter and the harness's detectors from
  Python's `ast`. A shipped count built on tree-sitter could differ; the shipped code
  must be run through the same harness before the claim is made.

## Probe record (2026-12-18, `cs review`, a function with 12 repeats of the construct)

| construct, 12 times | cc reported |
|---|---|
| `if` | 13 |
| `if` / `else` | 25 |
| `if` / `elif` | 25 |
| `if` / `elif` / `else` | 37 |
| `for`, `for` / `else`, `while` / `else` | 13 |
| `try` / `except`, with and without `else` | 13 |
| `try` / `finally`, `with`, ternary, `assert`, nested `def` alone | below 9 |
| nested `def` holding one `if` | 13 |
| `[i for i in x]`, `[i for i in x if i]`, `[i for i in x if i if z]`, a generator, a dict comprehension | 13 |
| `[i for x in a for i in x]`, `[i for x in a if x for i in x if i]`, a comprehension nested in a comprehension | 25 |
| `if` / `elif` / `elif` | 37 |
| `if a and b and c` | 37 |
| `y = a and b` | 13 |
| `for` containing `if` and `break` | 25 |
| `if not x`, `if 0 < x < 5`, `if x: return` | 13 |

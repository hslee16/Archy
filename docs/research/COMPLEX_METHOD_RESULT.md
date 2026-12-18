# Result: the CodeScene-compatible Complex Method count (#1160)

Pre-registration: [COMPLEX_METHOD_PREREG.md](COMPLEX_METHOD_PREREG.md), committed
(#1463) before this run. Run on 2026-12-18 with `bench/health_repro.py` against
`cs review`, 25 projects (the three pilots archy, click and requests excluded),
every row `status=ok`, no stalls, errors or dropped projects.

## Against the thresholds, as written

| Threshold (all must hold) | Required | Measured, all 25 | Measured, without pydantic and pygments |
|---|---|---|---|
| Pooled Jaccard | >= 0.90 | 0.978 (13757 shared of 14014 archy, 13813 cs) | 0.978 (13441 of 13688, 13497) |
| Value agreement among shared flags | >= 0.90 | 0.946 (12676 of 13396) | 0.946 (12381 of 13084) |
| Lowest project Jaccard | >= 0.80 | 0.936 (anyio) | 0.936 (anyio) |

All three hold, with and without the two partly seen projects, so the number
without them does not differ from the number with them on any threshold.
Per-project Jaccard ran from 0.936 to 1.000; the ledger is
`bench/cache/complex_method_ledger.jsonl` (gitignored).

**The pre-registered rule ships**, as a separately named count. `archy.complexity`
and `archy score` are untouched.

## What this does and does not show

- It shows the rule picks the same functions as `cs` at cc >= 9 on 25 open-source
  Python projects, and gives the same value for 94.6% of shared flags.
- Disagreements in value are mostly archy 1 higher (133) or 1 lower (422); a long
  tail of large differences (up to 255) exists on a handful of functions and is
  not explained here.
- The oracle is one `cs` version. A later `cs` may change; the harness is the
  recheck.
- It is a replication of a flag, not evidence the flag is useful to a reader or
  an agent. The usefulness question stays open (docs/WHAT_DIDNT_WORK.md).

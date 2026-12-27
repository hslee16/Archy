# Result: Bumpy Road and Overall Code Complexity reproduce `cs review` (#1338, #1339)

Run 2026-12-22 against [`BUMPY_ROAD_PREREG.md`](BUMPY_ROAD_PREREG.md), committed
before either rule ran over the corpus. `cs version 1.0.58 (b2580d71)`. Harness:
`bench/health_parity.py`. Neither rule was changed after the run, and the
shipped detectors give the same counts when the run is measured again.

26 projects, all measured; 17,391 files compared and 4,667 dropped: 4,347 that
`cs` gave no score, and 320 in home-assistant that use syntax newer than the
harness's Python 3.13 (dropped from both sides).

| Detector | archy | cs | both | pooled Jaccard | bar 0.80 |
|---|---:|---:|---:|---:|---|
| Bumpy Road Ahead | 9,337 | 10,406 | 9,192 | **0.871** | met |
| Overall Code Complexity | 1,652 | 1,619 | 1,619 | **0.980** | met |

Both ship. Per project, Bumpy Road runs from 0.786 (mkdocs, 23 against 27) to
0.960 (starlette); Overall Code Complexity is 0.909 or more everywhere except
anyio (0.500, on 4 against 2). Split at the median project size the pooled
indices differ by 0.006 for Bumpy Road and 0.011 for Overall Code Complexity, so
they are pooled.

**What still differs.** `cs` reports 1,214 Bumpy Road functions archy does not,
about 12% of its flags, so the probed rule is not all of `cs`'s. archy reports
145 that `cs` does not. Every file `cs` flags for Overall Code Complexity archy
flags too, plus 33 more.

## The shipped smells, before and after (not pre-registered)

Same `cs` run, `main` at 3e1c20e6 against the #1243 and positional-only fixes.

| Smell | before | after |
|---|---:|---:|
| Excess Number of Function Arguments | 0.957 | 0.982 |
| Large Method | 0.988 | 0.996 |
| Deep, Nested Complexity | 0.926 | 0.973 |
| Complex Conditional | 0.983 | 0.988 |
| Complex Method (CodeScene count) | 0.972 | 0.980 |

File-level Spearman between archy's finding count and the `cs` score went from
-0.923 (five smells, old detectors) to -0.936 (seven smells, new ones).

## Not claimed

Agreement with `cs` is not evidence that any of these smells predicts defects,
effort or agent success.

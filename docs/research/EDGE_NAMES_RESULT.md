# Result: imported names on import edges (#1720)

Run 2026-12-22 against the bars in
[`EDGE_NAMES_PREREG.md`](EDGE_NAMES_PREREG.md), which were committed first and
were not changed.

| Bar | Outcome |
|---|---|
| 1. Exact match with an `ast` oracle | met on all 28 projects measured; `numpy` not measured |
| 2. Summary payload, 0 growth | met (0 bytes on 28 projects) |
| 2. Full dump, at most 15% | **failed** (over on 18 of 28), so the pre-registered fallback applies: the full dump omits `names` |
| 2. Focused view, at most 15% | **failed** (over on 16 of 28, worst 32.1%) |

The focused view was changed after that failure; see
[the change made after the result](#after-the-result-names-became-opt-in). The
table above and the failed bar stand as measured.

## Bar 1: the oracle

```bash
uv run --python 3.14 python bench/edge_names_oracle.py --repos DIR
```

119,642 `(source, target)` pairs, 108,782 of them with names, 0 mismatches, 0
unparsed files. `numpy` at its pin does not scan, on `main` either:
`numpy._build_utils.tempita` names two files (`QualnameCollisionError`). It is
not counted as passed.

The first runs did not match. Every cause was in the oracle, and no archy code
changed between them:

| Run | Mismatches | Cause, and what removed it |
|---|---|---|
| first, five projects only | 219 | the oracle made an edge for `from __future__`; archy makes none |
| first over the whole corpus, Python 3.13 | 2,495 | the three rows below |
| | 53 (pytorch), 2,164 (mypy) | the oracle read the imports of `.pyi` leaves; archy reads none |
| | 278 (home-assistant) | 318 files use syntax `ast` cannot read before 3.14, so their re-exports were unknown to the oracle; run it on 3.14 |

The oracle was also restructured afterwards for code health, and the 0 above is
from the restructured version. To check that it can go red, one deliberate defect
in archy (naming a submodule import) gave 9 mismatches on `flask`. A second one
(spelling a re-export alias as the consumer wrote it) gave 0 on `flask` and
`pydantic`: they do not exercise it, and only the unit tests do.

The oracle takes the module set from archy's graph, so discovery is not checked.
It shares the written rules with the implementation, so it shows that the two
apply them alike, not that the rules are the right ones.

## Bar 2: payload size

```bash
uv run python bench/edge_names_budget.py sizes --repos DIR --out after.json
```

Growth over `main`, with `names` in both views (as first built), and the focused
view as first committed:

| Project | full | full, externals | focused | focused, first commit |
|---|---|---|---|---|
| starlette | +14.1% | +14.3% | +14.6% | +14.6% |
| httpx | +17.7% | +13.4% | +18.0% | +18.0% |
| click | +20.3% | +13.2% | +21.1% | +21.1% |
| rich | +12.5% | +14.3% | +13.4% | +13.4% |
| flask | +15.1% | +14.3% | +15.7% | +15.7% |
| requests | +20.9% | +19.2% | +22.1% | +22.1% |
| pytest | +14.2% | +13.3% | +14.7% | +14.7% |
| pydantic | +15.8% | +18.1% | +14.9% | +14.9% |
| fastapi | +16.5% | +19.2% | +19.6% | +19.6% |
| django | +11.5% | +11.4% | +12.5% | +12.5% |
| sqlalchemy | +17.3% | +17.0% | +17.9% | +17.9% |
| scrapy | +13.1% | +15.4% | +13.1% | +13.1% |
| scikit-learn | +17.3% | +14.7% | +18.4% | +18.4% |
| pytorch | +13.9% | +13.1% | +14.6% | +14.6% |
| aiohttp | +27.8% | +20.9% | +28.2% | +28.2% |
| anyio | +21.0% | +19.0% | +22.1% | +22.1% |
| msgspec | +9.1% | +10.3% | +8.7% | +8.7% |
| datasette | +18.4% | +14.6% | +20.9% | +20.9% |
| mkdocs | +7.9% | +9.0% | +8.3% | +8.3% |
| home-assistant | +16.8% | +17.0% | +16.0% | +16.0% |
| mypy | +15.6% | +15.2% | +32.1% | +32.1% |
| ansible | +10.4% | +10.1% | +11.5% | +11.5% |
| dagster | +16.4% | +16.7% | +17.1% | +17.1% |
| boto3 | +12.6% | +14.9% | +12.1% | +12.1% |
| botocore | +19.1% | +15.4% | +21.1% | +21.1% |
| pygments | +18.6% | +17.3% | +17.2% | +17.2% |
| setuptools | +7.6% | +10.0% | +9.5% | +9.5% |
| archy | +22.1% | +19.0% | +24.0% | +24.0% |

In that first commit the full dump grew 0 bytes, and the focused view still
carried `names`, as the issue asks, over its budget. That is a failed bar, not a
passed one with a note.

CLI output was not budgeted.

## Compatibility

- No edge or cycle changes, so `GRAPH_SEMANTICS` is not bumped.
- `ParseResult` is unchanged, so the index cache keeps its schema version; a
  cached build gives the same names as a cold one (tested).
- Snapshots do not record `names`, so a baseline written before them reads as
  unchanged and a committed one does not churn. A finding `diff` reports as
  resolved comes from the baseline, so its `names` is null.

## After the result: names became opt-in

The owner chose this after seeing the failed focused-view bar above. It was not
pre-registered, and it does not turn that bar into a pass.

`archy_graph` takes `include_names` (default false). With it off, the focused
view leaves the `names` key out, like the full dump; with it on, a `focus` call
carries it. It did nothing without `focus` (since #1811 the full dump carries
the names when asked, and the summary refuses the argument). `check`, `cycles`, `diff` and the
CLI carry names as before.

Re-measured over the same 28 projects and the same five focus modules each,
against the same `main` sizes (bytes summed over the five calls):

| Project | `main` | default | default growth | with `include_names` (information only) |
|---|---|---|---|---|
| starlette | 129,944 | 129,944 | +0.0% | +14.6% |
| httpx | 95,364 | 95,364 | +0.0% | +18.0% |
| click | 68,266 | 68,266 | +0.0% | +21.1% |
| rich | 394,152 | 394,152 | +0.0% | +13.4% |
| flask | 99,175 | 99,175 | +0.0% | +15.7% |
| requests | 79,660 | 79,660 | +0.0% | +22.1% |
| pytest | 337,585 | 337,585 | +0.0% | +14.7% |
| pydantic | 323,352 | 323,352 | +0.0% | +14.9% |
| fastapi | 88,721 | 88,721 | +0.0% | +19.6% |
| django | 2,406,862 | 2,406,862 | +0.0% | +12.5% |
| sqlalchemy | 2,619,243 | 2,619,243 | +0.0% | +17.9% |
| scrapy | 818,698 | 818,698 | +0.0% | +13.1% |
| scikit-learn | 3,728,994 | 3,728,994 | +0.0% | +18.4% |
| pytorch | 13,665,025 | 13,665,025 | +0.0% | +14.6% |
| aiohttp | 279,206 | 279,206 | +0.0% | +28.2% |
| anyio | 149,403 | 149,403 | +0.0% | +22.1% |
| msgspec | 24,830 | 24,830 | +0.0% | +8.7% |
| datasette | 206,053 | 206,053 | +0.0% | +20.9% |
| mkdocs | 189,105 | 189,105 | +0.0% | +8.3% |
| home-assistant | 55,602,212 | 55,602,212 | +0.0% | +16.0% |
| mypy | 967,152 | 967,152 | +0.0% | +32.1% |
| ansible | 1,545,129 | 1,545,129 | +0.0% | +11.5% |
| dagster | 6,231,295 | 6,231,295 | +0.0% | +17.1% |
| boto3 | 31,602 | 31,602 | +0.0% | +12.1% |
| botocore | 197,609 | 197,609 | +0.0% | +21.1% |
| pygments | 638,951 | 638,951 | +0.0% | +17.2% |
| setuptools | 270,212 | 270,212 | +0.0% | +9.5% |
| archy | 213,038 | 213,038 | +0.0% | +24.0% |

The default focused view grows +0.0% at most. With `include_names=true` the
worst project grows +32.1% and all projects together
+16.0%, which a caller now pays only when it asks. The tool's
longer description and new parameter are not part of these payload sizes.

# Benchmark results

Output of `uv run --with networkx --with pyyaml python bench/run.py`.
SHAs pinned in `bench/projects.yaml`. Captured 2026-12-28.

## Score table

| name | sha | modules | edges | overall | modularity | acyclicity | depth | equality | complexity |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| pygments | `74fdf56` | 342 | 834 | 0.663 | 0.565 | 1.000 | 0.500 | 0.676 | 0.668 |
| boto3 | `447ab8f` | 39 | 71 | 0.653 | 0.689 | 0.897 | 0.533 | 0.417 | 0.861 |
| mkdocs | `2862536` | 61 | 178 | 0.639 | 0.519 | 0.787 | 0.615 | 0.468 | 0.903 |
| home-assistant | `ff87c54` | 9647 | 55605 | 0.626 | 0.571 | 0.909 | 0.364 | 0.634 | 0.803 |
| numpy | `7dfe67e` | 548 | 1396 | 0.611 | 0.605 | 0.810 | 0.500 | 0.404 | 0.859 |
| starlette | `de970d7` | 34 | 119 | 0.610 | 0.460 | 0.588 | 0.667 | 0.581 | 0.808 |
| anyio | `1dbc3b6` | 43 | 163 | 0.607 | 0.494 | 0.651 | 0.615 | 0.480 | 0.864 |
| scrapy | `fada8be` | 174 | 880 | 0.600 | 0.527 | 0.609 | 0.533 | 0.558 | 0.813 |
| setuptools | `84ed591` | 317 | 603 | 0.587 | 0.767 | 0.927 | 0.348 | 0.369 | 0.762 |
| botocore | `dbfa9d0` | 76 | 257 | 0.580 | 0.563 | 0.934 | 0.348 | 0.438 | 0.823 |
| pytest | `070e35b` | 77 | 398 | 0.575 | 0.496 | 0.753 | 0.471 | 0.473 | 0.757 |
| archy | `v0.22.0` | 19 | 43 | 0.564 | 0.512 | 1.000 | 0.667 | 0.273 | 0.615 |
| fastapi | `c61384e` | 48 | 114 | 0.551 | 0.522 | 0.771 | 0.615 | 0.300 | 0.684 |
| datasette | `dfd5b95` | 72 | 238 | 0.546 | 0.530 | 0.806 | 0.471 | 0.429 | 0.566 |
| requests | `d64b9ad` | 19 | 73 | 0.544 | 0.425 | 0.579 | 0.571 | 0.469 | 0.722 |
| rich | `46cebbb` | 100 | 421 | 0.544 | 0.522 | 0.450 | 0.667 | 0.431 | 0.705 |
| pydantic | `8dbb2a1` | 104 | 497 | 0.539 | 0.623 | 0.385 | 0.615 | 0.460 | 0.671 |
| sqlalchemy | `ddf3b65` | 255 | 2554 | 0.534 | 0.570 | 0.408 | 0.400 | 0.569 | 0.819 |
| django | `189c2d2` | 907 | 3353 | 0.520 | 0.642 | 0.749 | 0.267 | 0.400 | 0.744 |
| scikit-learn | `8fac97f` | 653 | 3900 | 0.519 | 0.526 | 0.839 | 0.222 | 0.474 | 0.810 |
| flask | `36e4a82` | 24 | 94 | 0.517 | 0.484 | 0.208 | 0.800 | 0.569 | 0.802 |
| dagster | `c8a8460` | 805 | 6299 | 0.515 | 0.576 | 0.400 | 0.471 | 0.415 | 0.802 |
| httpx | `b5addb6` | 23 | 87 | 0.515 | 0.482 | 0.261 | 0.667 | 0.550 | 0.782 |
| click | `8a1b1a3` | 17 | 61 | 0.506 | 0.457 | 0.235 | 0.727 | 0.595 | 0.710 |
| aiohttp | `7b0b013` | 52 | 311 | 0.495 | 0.541 | 0.173 | 0.727 | 0.559 | 0.782 |
| ansible | `b475463` | 581 | 2146 | 0.495 | 0.616 | 0.769 | 0.286 | 0.383 | 0.572 |
| pytorch | `4ece0fc` | 2353 | 13833 | 0.475 | 0.672 | 0.430 | 0.286 | 0.424 | 0.690 |
| msgspec | `54a7c2f` | 10 | 17 | 0.443 | 0.426 | 0.200 | 0.889 | 0.512 | 0.439 |
| mypy | `74ecdd8` | 897 | 1106 | 0.396 | 0.571 | 0.960 | 0.286 | 0.101 | 0.616 |

## Pairwise Pearson correlations

| pair | r |
| --- | ---: |
| modularity ↔ acyclicity | +0.380 |
| modularity ↔ depth | -0.616 |
| modularity ↔ equality | -0.312 |
| modularity ↔ complexity | +0.138 |
| acyclicity ↔ depth | -0.587 |
| acyclicity ↔ equality | -0.414 |
| acyclicity ↔ complexity | +0.065 |
| depth ↔ equality | +0.327 |
| depth ↔ complexity | -0.111 |
| equality ↔ complexity | +0.284 |

## Call-graph diagnostics

`coverage` = call_edges / import_edges: the fraction of import edges that carry at least one resolved call. Static call resolution is partial (dynamic dispatch, decorators, and re-exports are not followed), so the call-graph diagnostics below are computed on this fraction, not the whole import graph.

| project | sha | modules | edges | call_edges | coverage | total_calls | calls/edge |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| pygments | `74fdf56` | 342 | 834 | 331 | 39.7% | 5926 | 17.90 |
| boto3 | `447ab8f` | 39 | 71 | 57 | 80.3% | 142 | 2.49 |
| mkdocs | `2862536` | 61 | 178 | 119 | 66.9% | 1425 | 11.97 |
| home-assistant | `ff87c54` | 9647 | 55605 | 16187 | 29.1% | 37084 | 2.29 |
| numpy | `7dfe67e` | 548 | 1396 | 1023 | 73.3% | 52455 | 51.28 |
| starlette | `de970d7` | 34 | 119 | 61 | 51.3% | 118 | 1.93 |
| anyio | `1dbc3b6` | 43 | 163 | 83 | 50.9% | 347 | 4.18 |
| scrapy | `fada8be` | 174 | 880 | 357 | 40.6% | 752 | 2.11 |
| setuptools | `84ed591` | 317 | 603 | 404 | 67.0% | 1517 | 3.75 |
| botocore | `dbfa9d0` | 76 | 257 | 207 | 80.5% | 714 | 3.45 |
| pytest | `070e35b` | 77 | 398 | 206 | 51.8% | 594 | 2.88 |
| archy | `v0.22.0` | 19 | 43 | 39 | 90.7% | 99 | 2.54 |
| fastapi | `c61384e` | 48 | 114 | 52 | 45.6% | 292 | 5.62 |
| datasette | `dfd5b95` | 72 | 238 | 156 | 65.5% | 1003 | 6.43 |
| requests | `d64b9ad` | 19 | 73 | 42 | 57.5% | 182 | 4.33 |
| rich | `46cebbb` | 100 | 421 | 327 | 77.7% | 903 | 2.76 |
| pydantic | `8dbb2a1` | 104 | 497 | 263 | 52.9% | 954 | 3.63 |
| sqlalchemy | `ddf3b65` | 255 | 2554 | 1079 | 42.2% | 7948 | 7.37 |
| django | `189c2d2` | 907 | 3353 | 1944 | 58.0% | 6002 | 3.09 |
| scikit-learn | `8fac97f` | 653 | 3900 | 3123 | 80.1% | 26270 | 8.41 |
| flask | `36e4a82` | 24 | 94 | 36 | 38.3% | 90 | 2.50 |
| dagster | `c8a8460` | 805 | 6299 | 2882 | 45.8% | 10590 | 3.67 |
| httpx | `b5addb6` | 23 | 87 | 36 | 41.4% | 155 | 4.31 |
| click | `8a1b1a3` | 17 | 61 | 39 | 63.9% | 172 | 4.41 |
| aiohttp | `7b0b013` | 52 | 311 | 110 | 35.4% | 388 | 3.53 |
| ansible | `b475463` | 581 | 2146 | 1395 | 65.0% | 4437 | 3.18 |
| pytorch | `4ece0fc` | 2353 | 13833 | 8836 | 63.9% | 74263 | 8.40 |
| msgspec | `54a7c2f` | 10 | 17 | 9 | 52.9% | 24 | 2.67 |
| mypy | `74ecdd8` | 897 | 1106 | 716 | 64.7% | 6907 | 9.65 |

## Call-density orthogonality to existing axes

Pearson correlation of `calls_per_edge` against each axis + propagation cost.
Values below `|r| = 0.7` are below the OECD redundancy threshold.

| signal | r vs calls/edge |
| --- | ---: |
| modularity | +0.155 |
| acyclicity | +0.226 |
| depth | -0.118 |
| equality | -0.075 |
| complexity | +0.186 |
| propagation_cost | -0.264 |

## Cyclomatic complexity diagnostics

| project | sha | functions | cc_mean | cc_max |
| --- | --- | ---: | ---: | ---: |
| pygments | `74fdf56` | 936 | 3.66 | 98 |
| boto3 | `447ab8f` | 375 | 2.11 | 12 |
| mkdocs | `2862536` | 1,277 | 1.77 | 29 |
| home-assistant | `ff87c54` | 57,950 | 2.57 | 95 |
| numpy | `7dfe67e` | 11,290 | 2.13 | 181 |
| starlette | `de970d7` | 498 | 2.54 | 17 |
| anyio | `1dbc3b6` | 1,098 | 2.09 | 20 |
| scrapy | `fada8be` | 1,741 | 2.50 | 21 |
| setuptools | `84ed591` | 3,811 | 2.91 | 340 |
| botocore | `dbfa9d0` | 2,297 | 2.42 | 25 |
| pytest | `070e35b` | 2,029 | 2.94 | 37 |
| archy | `v0.22.0` | 206 | 4.08 | 18 |
| fastapi | `c61384e` | 337 | 3.53 | 41 |
| datasette | `dfd5b95` | 991 | 4.47 | 90 |
| requests | `d64b9ad` | 268 | 3.23 | 21 |
| rich | `46cebbb` | 912 | 3.36 | 49 |
| pydantic | `8dbb2a1` | 1,861 | 3.63 | 77 |
| sqlalchemy | `ddf3b65` | 11,518 | 2.45 | 73 |
| django | `189c2d2` | 9,604 | 3.04 | 94 |
| scikit-learn | `8fac97f` | 11,135 | 2.52 | 73 |
| flask | `36e4a82` | 388 | 2.59 | 23 |
| dagster | `c8a8460` | 10,461 | 2.58 | 96 |
| httpx | `b5addb6` | 446 | 2.75 | 46 |
| click | `8a1b1a3` | 553 | 3.32 | 47 |
| aiohttp | `7b0b013` | 1,507 | 2.74 | 83 |
| ansible | `b475463` | 4,924 | 4.42 | 127 |
| pytorch | `4ece0fc` | 47,713 | 3.48 | 214 |
| msgspec | `54a7c2f` | 61 | 5.49 | 86 |
| mypy | `74ecdd8` | 6,509 | 4.07 | 85 |

## CC orthogonality to existing axes

Pearson correlation of `cc_mean` against each axis + the two prior diagnostics.
Values below `|r| = 0.7` are below the OECD redundancy threshold.

| signal | r vs cc_mean |
| --- | ---: |
| modularity | -0.138 |
| acyclicity | -0.065 |
| depth | +0.111 |
| equality | -0.284 |
| propagation_cost | +0.077 |
| calls_per_edge | -0.186 |

## Call-weighted modularity diagnostic (v0.21)

Per-project unweighted vs call-weighted raw Newman Q. The gap (weighted - unweighted) is the load-bearing signal; see `docs/research/CALL_WEIGHTED_Q_EMPIRICS.md`.

| project | sha | unweighted Q | weighted Q | gap |
| --- | --- | ---: | ---: | ---: |
| pygments | `74fdf56` | +0.348 | +0.130 | -0.218 |
| boto3 | `447ab8f` | +0.533 | +0.560 | +0.027 |
| mkdocs | `2862536` | +0.279 | +0.518 | +0.239 |
| home-assistant | `ff87c54` | +0.356 | +0.446 | +0.090 |
| numpy | `7dfe67e` | +0.408 | +0.325 | -0.084 |
| starlette | `de970d7` | +0.190 | +0.218 | +0.028 |
| anyio | `1dbc3b6` | +0.240 | +0.441 | +0.200 |
| scrapy | `fada8be` | +0.290 | +0.363 | +0.073 |
| setuptools | `84ed591` | +0.651 | +0.740 | +0.089 |
| botocore | `dbfa9d0` | +0.345 | +0.304 | -0.040 |
| pytest | `070e35b` | +0.243 | +0.370 | +0.126 |
| archy | `v0.22.0` | +0.268 | +0.209 | -0.059 |
| fastapi | `c61384e` | +0.283 | +0.414 | +0.130 |
| datasette | `dfd5b95` | +0.295 | +0.330 | +0.036 |
| requests | `d64b9ad` | +0.137 | +0.151 | +0.014 |
| rich | `46cebbb` | +0.283 | +0.410 | +0.127 |
| pydantic | `8dbb2a1` | +0.434 | +0.498 | +0.064 |
| sqlalchemy | `ddf3b65` | +0.356 | +0.542 | +0.187 |
| django | `189c2d2` | +0.463 | +0.547 | +0.084 |
| scikit-learn | `8fac97f` | +0.288 | +0.456 | +0.168 |
| flask | `36e4a82` | +0.226 | +0.237 | +0.011 |
| dagster | `c8a8460` | +0.364 | +0.395 | +0.032 |
| httpx | `b5addb6` | +0.223 | +0.312 | +0.089 |
| click | `8a1b1a3` | +0.185 | +0.265 | +0.080 |
| aiohttp | `7b0b013` | +0.311 | +0.379 | +0.067 |
| ansible | `b475463` | +0.424 | +0.431 | +0.007 |
| pytorch | `4ece0fc` | +0.508 | +0.697 | +0.189 |
| msgspec | `54a7c2f` | +0.138 | +0.193 | +0.055 |
| mypy | `74ecdd8` | +0.356 | +0.416 | +0.060 |

Pearson correlation of normalized weighted Q against the existing axes.
Lower absolute values indicate stronger orthogonality.

| signal | r vs weighted Q (normalized) |
| --- | ---: |
| modularity | +0.777 |
| acyclicity | +0.132 |
| depth | -0.542 |
| equality | -0.287 |
| complexity | +0.270 |

## Axis-independence gate

**PASS**: all 10 axis pairs are below the OECD redundancy threshold `|r| = 0.7`.

Moderate coupling (`0.5 <= |r| <= 0.7`), acceptable but watched:
- `modularity ↔ depth`: `-0.616`
- `acyclicity ↔ depth`: `-0.587`


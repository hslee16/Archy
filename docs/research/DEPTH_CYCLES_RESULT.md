# Depth through cycles: result (#2083)

Judged by [`DEPTH_CYCLES_PREREG.md`](DEPTH_CYCLES_PREREG.md), produced by
`uv run python bench/depth_cycles.py run`.

**Decision, by the fixed rule: nothing ships: the score does not change and C does not ship.**

Corpus: 29 of 29 projects measured. Machine: Apple M3 Pro, macOS-27.2.1-arm64-arm-64bit, Python 3.12.13.
A2's recalibrated midpoint: 26.00.

## Gates

| Gate | A | A2 | B | C |
|---|---|---|---|---|
| G0 | pass | pass | **FAIL** | **FAIL** |
| G1 | pass | pass | pass | pass |
| G2 | pass | pass | **FAIL** | not required |
| G3 | **FAIL** | **FAIL** | pass | pass |
| G4 | pass | pass | pass | pass |
| G5 | **FAIL** | **FAIL** | pass | not required |
| G6 | pass | pass | pass | not required |
| G7 | **FAIL** | pass | pass | not required |
| G8 | pass | pass | pass | pass |

## G0, fixtures (value before, value after)

| Fixture | A | B |
|---|---|---|
| closing a chain into a cycle | 3 to 3, pass | 3 to 3, pass |
| a longer chain outside a cycle | 3 to 4, pass | 3 to 4, pass |
| a longer tail after a cycle | 4 to 5, pass | 4 to 5, pass |
| a longer route inside a cycle | 4 to 5, pass | 4 to 5, pass |
| a longer route round a cycle that has a shortcut | 4 to 5, pass | 3 to 3, **FAIL** |

## G2, imports that raised the depth score

- A: 0 of 33960 imports, on 0 projects (none).
- A2: 0 of 33960 imports, on 0 projects (none).
- B: 3031 of 36048 imports, on 27 projects (aiohttp, ansible, anyio, boto3, botocore, click, dagster, datasette, django, fastapi, flask, home-assistant, httpx, mkdocs, msgspec, mypy, numpy, pydantic, pytest, pytorch, requests, rich, scikit-learn, scrapy, setuptools, sqlalchemy, starlette).
- For comparison, today's axis (not a candidate): 2969 of 33960 imports, on 25 projects. Its back imports are those along A's heaviest path.

## G3, value over found chain (limit 3)

- A and A2: over the limit: ansible 3.3, home-assistant 5.9, numpy 13.8, pytorch 4.7, scikit-learn 3.1. Worst: numpy 13.75.
- B and C: over the limit: none. Worst: numpy 2.00.

## G4, seconds on the generated graph (limit 2)

- A: median 0.07 (0.08, 0.07, 0.07); value 5017, 10000 modules, 50000 imports, largest cycle 5000.
- B: median 0.22 (0.22, 0.22, 0.22); value 28, 10000 modules, 50000 imports, largest cycle 5000.

## G5 to G7

| | Spearman of `overall` | r with modularity | acyclicity | equality | complexity | projects below 0.05 |
|---|---:|---:|---:|---:|---:|---|
| A | 0.680 | -0.35 | +0.08 | +0.19 | -0.19 | 5: dagster, django, home-assistant, pytorch, sqlalchemy |
| A2 | 0.764 | -0.39 | +0.06 | +0.15 | -0.14 | 2: home-assistant, pytorch |
| B | 0.972 | -0.56 | -0.44 | +0.39 | -0.16 | 0: none |

## Per project

| project | modules | `max_depth` | found | A | B | largest cycle | `overall` today | A | A2 | B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| msgspec | 10 | 1 | 6 | 8 | 4 | 8 | 0.443 | 0.394 | 0.429 | 0.418 |
| flask | 24 | 2 | 19 | 20 | 6 | 19 | 0.517 | 0.421 | 0.482 | 0.483 |
| click | 17 | 3 | 11 | 14 | 7 | 11 | 0.506 | 0.440 | 0.494 | 0.475 |
| requests | 19 | 6 | 12 | 13 | 7 | 8 | 0.544 | 0.502 | 0.561 | 0.536 |
| pygments | 342 | 8 | 8 | 8 | 8 | 1 | 0.663 | 0.663 | 0.721 | 0.663 |
| starlette | 34 | 4 | 12 | 17 | 8 | 14 | 0.610 | 0.527 | 0.599 | 0.576 |
| aiohttp | 52 | 3 | 34 | 45 | 9 | 43 | 0.495 | 0.362 | 0.432 | 0.454 |
| boto3 | 39 | 7 | 9 | 10 | 9 | 4 | 0.653 | 0.629 | 0.693 | 0.637 |
| httpx | 23 | 4 | 15 | 19 | 9 | 11 | 0.515 | 0.437 | 0.500 | 0.480 |
| rich | 100 | 4 | 31 | 57 | 9 | 53 | 0.544 | 0.388 | 0.468 | 0.507 |
| archy | 172 | 10 | 10 | 10 | 10 | 1 | 0.611 | 0.611 | 0.673 | 0.611 |
| fastapi | 48 | 5 | 13 | 14 | 10 | 7 | 0.551 | 0.496 | 0.557 | 0.516 |
| mkdocs | 61 | 5 | 16 | 17 | 10 | 13 | 0.639 | 0.560 | 0.636 | 0.598 |
| datasette | 72 | 9 | 13 | 21 | 11 | 11 | 0.546 | 0.491 | 0.564 | 0.534 |
| anyio | 43 | 5 | 15 | 19 | 12 | 15 | 0.607 | 0.524 | 0.599 | 0.556 |
| pytest | 77 | 9 | 21 | 26 | 12 | 18 | 0.575 | 0.501 | 0.582 | 0.557 |
| pydantic | 104 | 5 | 45 | 67 | 14 | 46 | 0.539 | 0.380 | 0.460 | 0.485 |
| numpy | 548 | 8 | - | 110 | 16 | 99 | 0.611 | 0.410 | 0.504 | 0.563 |
| scrapy | 174 | 7 | 31 | 71 | 16 | 64 | 0.600 | 0.430 | 0.523 | 0.546 |
| botocore | 76 | 15 | 18 | 18 | 17 | 3 | 0.580 | 0.566 | 0.645 | 0.571 |
| dagster | 805 | 9 | 178 | 490 | 17 | 476 | 0.515 | 0.262 | 0.329 | 0.476 |
| setuptools | 317 | 15 | 21 | 32 | 17 | 18 | 0.587 | 0.525 | 0.617 | 0.577 |
| sqlalchemy | 255 | 12 | 75 | 155 | 19 | 127 | 0.534 | 0.351 | 0.435 | 0.503 |
| pytorch | 2353 | 20 | 282 | 1329 | 25 | 1307 | 0.475 | 0.219 | 0.277 | 0.460 |
| home-assistant | 9647 | 14 | 91 | 533 | 26 | 508 | 0.626 | 0.330 | 0.415 | 0.574 |
| mypy | 897 | 20 | 30 | 51 | 28 | 17 | 0.396 | 0.341 | 0.409 | 0.377 |
| django | 907 | 22 | 69 | 199 | 34 | 163 | 0.520 | 0.354 | 0.440 | 0.486 |
| ansible | 581 | 20 | 44 | 144 | 35 | 105 | 0.495 | 0.353 | 0.437 | 0.454 |
| scikit-learn | 653 | 28 | 34 | 104 | 39 | 38 | 0.519 | 0.414 | 0.508 | 0.492 |

`max_depth` differing from the column recorded in #2083: none.

## Deviations, and places the pre-registration left open

Where a reading could favour a candidate, the less favourable one was taken.

1. **G0's fixtures were not listed.** By the author's account the fixtures
   above were written before any corpus value was computed (one commit holds
   both, so git cannot show it), and by someone who knew B's definition. The fourth,
   a cycle with a shortcut, was chosen because it is the case where B's shortest
   route can hide a longer chain. **C's outcome rests on this one fixture** (see
   below).
2. **G3 on numpy.** #2083 has no found chain for numpy, because it could not be
   scanned then. The ratio uses numpy's `max_depth`, the smallest value that
   column could have held (it is the larger of the search and `max_depth`). This
   only affects A and A2, which fail on four other projects too.
3. **"Every back import along the heaviest chain" (G2).** A's heaviest path for A;
   for B, that and B's own chain together.
4. **G4** times each candidate returning its chain, not only the number. The
   generator places the 5,000-module ring at a random point in the order the
   other modules follow.
5. **archy** was cloned from GitHub at `64dba540`, under the cache name
   `archy-pinned`.
6. **A's "heaviest chain" lists each cycle's modules in name order**, so 2,384 of
   the 4,580 back imports sampled along it lie inside one cycle, where they can
   raise neither A nor today's score. That weakens this part of G2 for A without
   changing its verdict.

## Reading the result

- **A and A2** fail as expected on G3, and A on G7. New here: they also reorder
  the corpus (G5), so they would have failed without the gates already known.
- **B** passes every gate but G0 and G2. It failed G2 on about as many imports as
  today's axis does overall (3,031 of 36,048 against 2,969 of 33,960), but not in
  the same places, and the two totals use different sets of back imports:

  | Imports added | B rises | Today's axis rises |
  |---|---|---|
  | Random | 861 of 25,430 | 1,248 of 25,430 |
  | Inside the largest cycle | 148 of 3,950 | 0 of 3,950 |
  | Back imports | 2,022 of 6,668 | 1,721 of 4,580 |

  So B can be gamed inside a cycle, which today's score cannot: a new import
  there shortens the route through. G2 also asks for more than today's score
  gives. Neither is a reason to move the gate.
- **C** fails only G0, and only on the fourth fixture. Without that fixture it
  would pass G0, G1, G3, G4 and G8 and the rule would ship it. A reader who thinks
  "lengthening a chain" means the chain the measure reports, and not any real
  chain, would read the gate that way. This study does not.
- **Today's axis** rose on 2,969 of 33,960 added imports, on 25 projects. #1057
  is not a corner case: it is a regular property of the current depth score.

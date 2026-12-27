# Pre-registration: `simulate --move` against real moves (#1550)

Written and committed 2026-12-23, before any feature code. The bar below does not
change after results are seen.

## Claim under test

`archy simulate --move SRC:NEW` predicts what `archy diff` reports after the move
is really performed and the tree is rescanned.

## Field

Pinned commits from `bench/projects.yaml`, scanned at their `src_dir`: starlette,
httpx, click, rich, flask, requests, pytest, pydantic, aiohttp, anyio, datasette,
mkdocs, scrapy. A project that cannot be cloned or scanned is reported by name.

## How a real move is performed

The oracle moves files in a throwaway copy of the scanned tree with its own
rewriter, built on the standard library `ast` module. It shares no rewrite code
with `archy.simulate`. It moves the file or directory, rewrites each import
statement and dotted attribute use that named an old module, and adds an empty
`__init__.py` for a package the destination needs. A rewritten file that does not
parse is a harness failure, not a sample. The tree is then rescanned with
`build_graph`.

## Samples

Chosen by name order alone, before anything is simulated. Candidates are
non-package internal modules with at least one internal edge and an identifier
name. From each sorted candidate list, up to 8 are taken at even stride.

| Kind | Move |
|---|---|
| rename | `p.m` to `p.m_moved` |
| cross | `p.m` to `q.m`, where `q` is the next package in name order (cyclic) without an `m` |
| newpkg | `p.m` to `p.moved_pkg.m` |
| chain | two cross moves in one call (up to 3 pairs per project) |
| package | a non-root package (up to 4 per project) renamed, and moved into another package |
| split | the rename samples, with the new file written by `bench/split_module.py` (#912); a refusal is counted by reason, not sampled |

A kind a project cannot supply is left out and counted.

Each sample runs under a generated `archy.yaml` that makes every package a layer
and forbids every ordered pair, so the layer-violation field is exercised.

## Clean and unclean

The mover decides, not simulate. A sample is **unclean** when performing it
needed any of:

- editing a relative import, or a relative import in a moved file changing meaning
- editing an import statement inside a package `__init__.py`
- editing a string passed to `import_module` or `__import__`
- editing a dotted attribute use whose import statement did not itself name the
  moved module
- for `split`, `split_module` dropping or changing an import of the moved file

Every other sample is **clean**.

## Match

A sample matches when all of these are equal between the simulation and the real
rescan: the internal node set, the internal edge set, new and resolved cycles
(modules and edges), added and resolved layer and SDP violations (SDP with both
instability values, 6 places), the score delta, cycle-closing edges, and
propagation cost before and after.

## Bars

1. **100% of clean samples match.** One miss fails the bar.
2. **No silent miss.** Every unclean sample has `coverage` other than `complete`
   and names at least one unresolved site.
3. **Not vacuous.** At least 100 clean samples, from at least 5 projects, and at
   least 50 clean samples whose moved module had an importer.

## Reported, not barred

- The share of samples that are unclean, by reason and kind.
- How many unclean samples match anyway.
- Clean samples that simulate marked `partial` (a false alarm).

A defect in the mover may be fixed only when it shows in the written files (a file
that does not parse, or a stale import of the old name), and the fix is listed in
the results.

## Not claimed

That the moved project runs or passes its tests. That strings which create no
graph edge (`mock.patch` targets, logging config) are found. That agents do better
work with the feature.

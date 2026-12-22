# Result: longest chain and the cut that shortens it (#1721)

Bars: [`DEPTH_CHAIN_PREREG.md`](DEPTH_CHAIN_PREREG.md), committed before the
feature was built and not edited since. Measured 2026-12-22 with
`bench/depth_chain_oracle.py`.

## Bar 1: the stated amount. Met on the scans measured

48 scans, 0 with a disagreement. All 48 had a listed cut (30 distinct); for
each, deleting the listed imports gave the stated `depth_after`, lower than
`depth`. Depth, tie count, test-rooted count, the shown chain and the "no single
link" statement (7 scans) matched the oracle's own reading too.

**10 scans were not measured**, none of them passed: `numpy` (both) and the
repository roots of `flask`, `pytest`, `pydantic`, `mypy`, `ansible`, `dagster`
and `pytorch` are refused by the scan because two files would share a module
name, and the `home-assistant` root is over the 10,000-module limit. So no
project's `numpy` figure exists, and the root scans lean to projects with one
test tree.

On archy at `ecb91328` the whole-repository scan reports 12 links, 2,180 tied
chains, every one starting in a test, and a smallest set of 3 imports.

## Bar 2: blind judgment. Not done

The 30 distinct cuts were written to an unlabelled sample for a judge who did
not build the feature. Until it is judged the output is bare fact with no remedy
verb, and the pre-registered rule still applies: **below 0.40 the cut is removed
from the output.**

## What this does not show

That the listed imports are sensible to remove, that any agent uses the
information, or that a lower depth is a better design. Where many smallest sets
exist only one is shown: the one with the fewest test-written imports, and among
those the set nearest the end of the chains.

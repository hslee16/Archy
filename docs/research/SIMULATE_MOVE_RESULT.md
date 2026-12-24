# `simulate --move` against real moves: result (#1550)

Run 2026-12-23 against the bars in
[`SIMULATE_MOVE_PREREG.md`](SIMULATE_MOVE_PREREG.md), committed before the
feature was written. All three bars pass.

```bash
uv run python bench/simulate_oracle.py --moves CORPUS_DIR
```

13 projects, 430 samples: 142 clean, 288 unclean (67%).

| Bar | Required | Measured |
|---|---|---|
| 1. Clean samples that match | 100% | 142/142 |
| 2. Unclean samples simulate did not name | 0 | 0 |
| 3. Clean samples, projects, with an importer | at least 100, 5, 50 | 142, 9, 70 |

| Kind | Clean matched | Unclean matched |
|---|--:|--:|
| rename | 39/39 | 65/65 |
| cross | 29/29 | 56/56 |
| newpkg | 31/31 | 73/73 |
| chain | 6/6 | 26/26 |
| package | 17/17 | 34/36 |
| split (`split_module` writes the file) | 20/20 | 25/32 |

- No clean sample was marked `partial`.
- Unclean reasons (a sample can have several): relative import 245, package
  `__init__` import 61, `split_module` dropped or changed an import 7, attribute
  path 2.
- 279 of 288 unclean samples matched anyway, because simulate renames those
  statements too and names them. What is unproven for them is that a person
  rewrites them the same way.
- The two unclean `package` misses are both moves of `_pytest._code`: one edge
  from `_pytest.python`, reached through an attribute path, is missing from the
  simulation. Simulate names it as not carried over.
- Not sampled: 19 cross moves and 5 package moves with no other package to take
  them, 2 projects with no subpackage, and the rename samples `split_module`
  refused, mostly for a top-level `if` or `try`.
- No mover defect was fixed between runs. The mover and simulate's rewrite were
  each restructured for CodeScene after a first, partial run; the numbers above
  are from the final code.

## Rerun after review fixes

The same day, after review found moves reported `complete` that were not, or
targets accepted that should be refused, the oracle was run again on the fixed
code with the same bar and samples. All the numbers above are unchanged.
Simulate now also names `__all__` listing the moved module (7 samples), and
reports a missing edge as not carried in 10 samples rather than 9. A later fix, run again the same way, names a new
directory given no `__init__.py` (1 sample, already unclean); no number changed.

Errored samples (a move refused or a `ValueError`): 0. The pre-registered bars
would not count such a sample, so this number is the one to check beside them.

A second review found that a move to a top-level name was rewritten to an import
from the empty name, so simulate could report a cycle resolved that was only
renamed. The mover here had the same gap. Both are fixed; no sample has a
top-level target (with a package as the scan root, one lands outside it), so the
rerun gave the same numbers and the oracle has no evidence about top-level
targets. Tests cover them with hand-worked edges.

## Not shown

That a moved project runs. Strings that make no graph edge (`mock.patch`
targets, logging config) are not found by either side. The corpus has no
`src/`-package or namespace-package layout, so those import spellings have no
real-move evidence.

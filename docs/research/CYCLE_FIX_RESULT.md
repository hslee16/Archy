# Does `archy cycles` report a circular import before its fix, and stop after? Result (#1262)

Judged by [`CYCLE_FIX_PREREG.md`](CYCLE_FIX_PREREG.md) (merged in #2126), whose
bars, labels and trace predate every scan of a sampled commit. Produced by
`uv run python bench/cycle_fix.py run` and then `report`; the report is
[`bench/cycle_fix_report.json`](../../bench/cycle_fix_report.json).

**Both readings fail their bars.** archy reported no cycle through the removed
import on **5 of 44** real fixes (11.4%; the bar allowed two misses), and after
the fix it still reported the import as able to fail on **8 of 26** creditable
fixes (30.8%; the bar was 20%). Neither bar is reinterpreted here. The causes
are read commit by commit below, because the pre-registration says that is what
a failure leads to.

## What was run

- archy 0.73.0 at `dae95217` on `origin/main`, clean, from a checkout of its own.
  Every one of the 162 rows was written by that one commit and has status "ok";
  no row was retried. This is the first complete run.
- 162 sampled commits of 12 repositories: 46 labelled a real fix of a circular
  import (20 of them labelled in doubt), 23 focused commits of other kinds, 24
  wide commits, and 69 controls. Four scans a commit: parent and commit, each
  with and without type-checking imports.
- Machine: Apple M3 Pro, 18 GB, Python 3.12.
- [#2132](https://github.com/hslee16/archy/issues/2132) (an import under
  `if TYPE_CHECKING:` plus the same import inside a function is reported as able
  to fail) was **not fixed** at the commit of the run.

## Detection

| | Real fixes | Labelled without doubt |
|---|---|---|
| sampled | 46 | 26 |
| unmeasured | 2 | 2 |
| measured | 44 | 24 |
| detected | 39 (88.6%) | 21 (87.5%) |
| **missed** | **5 (11.4%)** | **3 (12.5%)** |

The larger share, 12.5%, is the one read against the 5% bar. Reading: **archy
does not report the import a real fix removes**, on one fix in eight of those
labelled without doubt.

The two unmeasured commits are the two the pre-registration named: mypy
`7c820a52` (archy's parser reports errors in `types.py`, the file the import
was deleted from) and scrapy `a593af5f` (the parent holds two copies of the
package, and archy refuses 202 module names that map to more than one file).

### The five misses

Each was read against archy's import graph of the parent (`archy graph`, every
import included), by looking for a path from the imported module back to the
importing one.

| Commit | Doubt | Cause |
|---|---|---|
| ansible `49e17b8f` | no | **package `__init__`.** `parsing.vault` imports `constants`, which imports `parsing.splitter`. Importing `ansible.parsing.splitter` runs `ansible/parsing/__init__.py`, which imports `parsing.vault`. archy has no edge from `constants` to `ansible.parsing`. Named as a likely miss before the run. |
| django `9c687928` | no | **package `__init__`.** `utils.choices` imports `db.models.enums`. Importing it runs `django/db/models/__init__.py`, which imports `fields`, which imports `utils.choices`. archy has no edge from `utils.choices` to `django.db.models`. Named as a likely miss before the run. |
| home-assistant `2e8bc56b` | yes | **package `__init__`, behind a re-export.** `zha/__init__.py` imports `zha.repairs`; four imports on, `silabs_multiprotocol_addon` has `from homeassistant.components.zha import DOMAIN` inside a function. archy follows `DOMAIN` to `zha.const`, where it is defined, and draws no edge to `zha`. archy does report a cycle of 11 modules around `zha.repairs`; the `zha` package is not in it. The closing import is inside a function, so this circle would not have failed at import time. |
| django `0b8fafc7` | no | **Python 2 implicit relative import; the label is wrong.** `db/models/sql/__init__.py` has `from subqueries import *`. archy draws no edge for it, so nothing in its graph imports `django.db.models.sql.subqueries`; its graph does have a path from `contenttypes.generic` to the `sql` package, so this is the only step missing. By the pre-registration's rule the commit belongs in `python2_implicit`, not `cycle_fix`. The label stays as it is in the numbers. Python 3 has no such import; not a defect of archy. |
| mypy `a794ae3e` | yes | **No circle found by any reading; the label is wrong on this evidence.** The message says the move breaks an import cycle. The reader could not close one, the trace found none, and archy's graph has no path from `mypy.checker` back to `mypy.plugins.enums` by any import, deferred ones included. The label was given in doubt on the message alone, and stays as it is in the numbers. |

Three of the five are one cause, and it is a property of archy's graph:
importing `pkg.sub` runs `pkg/__init__.py`, and archy draws no edge to `pkg`.
It reproduces on a five-file tree where Python raises "most likely due to a
circular import" and `archy cycles` prints "No cycles found". Filed as
[#2135](https://github.com/hslee16/archy/issues/2135). The pre-registration
pointed at [#1263](https://github.com/hslee16/archy/issues/1263) for this
cause; #1263 proposes a label on a cycle edge that lands on a package, and on
these three commits there is no such edge to label, so it would not have
changed any of them.

Two of the five labels are wrong by the reading above, one of them given
without doubt. The pre-registration keeps a label as it is in the numbers and
has it called wrong here, so the shares above are not recomputed.

### Is detection specific to the fixes?

Yes, by the pre-registered comparison. Of the 33 controls drawn for the real
fixes that delete an import of a project module, 14 were detected (42.4%),
against 88.6% of the real fixes: 46 points apart, where 10 were required.
An ordinary deleted import of a project module was still an edge of a reported
cycle two times in five, which is how much of these repositories sits in a
cycle. pytorch's largest cycle had 1,151 to 1,240 modules on the kept commits
alone.

None of the 23 focused commits labelled another kind (9 preventive, 6 not a
cycle fix, 4 outside the scan, 2 not static, 2 Python 2 implicit) was detected.
That zero is partly by construction: those labels say the deleted import is not
on a circle of the parent, by the same trace.

The looser count for the paper's figure: on 40 of the 44 measured real fixes, a
file that lost an import starts some edge of a cycle reported on the parent.
The paper's Pylint figure is 14 of 30. Another tool, another corpus; it decides
nothing.

## Credit

A real fix is creditable when archy had reported the removed import as able to
fail at import time on the parent. 26 of the 39 detected fixes were; on the
other 13 archy had already set the import aside (on 12 it did not say the
import could fail, and 1 was in a cycle only through type-checking imports), so the fix is neither credited nor blamed.

| What became of the import | Real fixes (26) | Without doubt (15) |
|---|---|---|
| gone from every cycle | 8 (30.8%) | 4 (26.7%) |
| gone only without type-checking imports | 2 | 1 |
| still in a cycle, now labelled deferred | 8 (30.8%) | 6 (40.0%) |
| **kept: still reported as able to fail** | **8 (30.8%)** | **4 (26.7%)** |

26 is over the floor of 20, so the reading is not inconclusive. Kept share
30.8% against a bar of 20%: **after a real fix, archy still reports the import
it removed as able to fail, on three fixes in ten.** The gone share is 8 of 26;
the paper's Pylint figure for "cleared" is 4 of 30 packages.

The labelled share is 30.8%, over its 10% line: the deferred label of
[#1191](https://github.com/hslee16/archy/issues/1191) is doing work on real
fixes. As many fixes end labelled as end gone.

The controls' kept share is 8 of 11 (72.7%), published beside the real fixes'
as the pre-registration says. Eleven commits carry no comparison.

### The eight kept commits

Each was read against its diff and given one of the four kinds the
pre-registration named. None is of another kind, so none gets a ticket.

| Commit | Doubt | Kind | What the diff does |
|---|---|---|---|
| django `f6363bc6` | no | reorder | `from django.contrib.sessions.models import Session` moves to the bottom of `backends/db.py`. It still runs when the module is imported. |
| mypy `2e9c9b4e` | no | `from x import y` to `import x` | `from mypy.type_visitor import TypeTranslator` becomes `import mypy.type_visitor`, which Python tolerates in a circle and archy does not tell apart. |
| pytorch `48011be5` | no | function import with a `TYPE_CHECKING` copy | The import of `torch._inductor.dependencies` moves into two functions and the commit adds a copy under `if TYPE_CHECKING:`. This is [#2132](https://github.com/hslee16/archy/issues/2132), a defect of archy. |
| pytorch `4090cf24` | no | edited line | Two `from . import ...` statements at the bottom of `lowering.py` are joined into one. The fix was moving a registration call into `mkldnn_lowerings`; both imports are still there. |
| dagster `c92f467c` | yes | edited line | The line in `handle.py` imports a renamed function from the same module. |
| django `b355e98a` | yes | edited line | `import_by_path` is dropped from a line that still imports `module_has_submodule` from the same module. The cycles of the parent and of the commit are identical, edges included: the fourth artifact check, and this is its explanation. |
| home-assistant `12632052` | yes | edited line | `typing as zha_typing` is dropped from `from . import const, registries, typing`; `registries` stays. |
| pytorch `694592ac` | yes | reorder, and an edited line | The import of `torch.utils._config_module` moves from line 104 to line 5 and gains a name. It still runs when the module is imported. |

Four of the eight are the sample's rule 3 counting an edited import line as a
deleted one: the import was never removed, and archy is right to keep reporting
it. Two are reorders (one of them also edited) and one a rewrite that archy cannot tell from the
original, both known limits and not defects. One is #2132.

So one kept commit of eight is a defect of archy. The pre-registered share
does not separate these, and it is not recomputed here to pass: the bar was set
on this sample rule with these kinds listed in advance, and it failed. What the
table does license is narrower: on this sample, no kept commit shows a defect
of `archy cycles` other than #2132.

## Per repository (real fixes)

| Repository | Sampled | Measured | Detected | Creditable | Kept | Missed |
|---|---|---|---|---|---|---|
| pytorch | 14 | 14 | 14 | 9 | 3 | 0 |
| dagster | 6 | 6 | 6 | 4 | 1 | 0 |
| django | 6 | 6 | 4 | 3 | 2 | 2 |
| home-assistant | 6 | 6 | 5 | 3 | 1 | 1 |
| mypy | 5 | 4 | 3 | 2 | 1 | 1 |
| ansible | 4 | 4 | 3 | 2 | 0 | 1 |
| scrapy | 2 | 1 | 1 | 1 | 0 | 0 |
| mkdocs | 1 | 1 | 1 | 0 | 0 | 0 |
| pydantic | 1 | 1 | 1 | 1 | 0 | 0 |
| sqlalchemy | 1 | 1 | 1 | 1 | 0 | 0 |

## Wide commits and controls (decide nothing)

| Group | Sampled | Measured | Detected | Creditable | Kept |
|---|---|---|---|---|---|
| wide fix commits | 24 | 22 | 14 (63.6%) | 12 | 2 (16.7%) |
| all controls | 69 | 67 | 20 (29.9%) | 15 | 11 (73.3%) |
| controls of the real fixes | 46 | 44 | 15 (34.1%) | 11 | 8 (72.7%) |
| of those, compared | 33 | 33 | 14 (42.4%) | 11 | 8 (72.7%) |
| controls of other kinds | 23 | 23 | 5 (21.7%) | 4 | 3 (75.0%) |

Unmeasured besides the two real fixes: ansible `1c05ed79` and home-assistant
`1768daf9` (wide), mypy `127eb5a2` and scrapy `f59f1c8b` (controls). Of the six
unmeasured commits in all, three have a file archy's parser reports errors in
and three are refusals over module names that map to more than one file.

## Artifacts, checked

- The report's own three checks list nothing: no repository with three or more
  real fixes has one outcome for all of them (pytorch's 14 are 5 parent
  labelled, 3 labelled, 3 kept, 3 gone), no repository has every real fix
  unmeasured, and the detected share is neither 0 nor 1.
- Identical cycles on parent and commit where a matched edge was "deleted":
  checked by hand on the eight kept commits. Five have the same edges on
  both sides (same modules, same direction, same deferred mark): django
  `b355e98a`, whose lines are the same too, and django `f6363bc6`, mypy
  `2e9c9b4e`, pytorch `48011be5` and pytorch `4090cf24`, where only the line
  numbers moved. Each is explained by its kind in the table above: the import
  is still in the module. The other three (dagster `c92f467c`, home-assistant
  `12632052`, pytorch `694592ac`) change an edge.

## What this licenses

- `archy cycles` reported a cycle through the removed import on 39 of 44 real
  circular-import fixes, against 14 of 33 comparable ordinary commits.
- It does not report a circle that closes only through a package `__init__`.
  That is three of the five misses and is filed as #2135.
- After a fix, the removed import was gone from every cycle or labelled
  deferred on 16 of 26 creditable fixes. Of the eight kept, one is a known
  defect (#2132) and the other seven still have the import in the module.

It does not license a rate over circular imports in general (the sample is
commits that say so in four phrases, in 12 repositories, three of which give
most of it), a claim that the labels are right (two readers disagreed on 20 of
70), or anything about cycles nobody fixed.

## What follows

- [#2135](https://github.com/hslee16/archy/issues/2135): the `__init__` gap,
  with the three commits. A decision on the shape is the owner's.
- [#2132](https://github.com/hslee16/archy/issues/2132) now has a real commit
  behind it (pytorch `48011be5`).
- [#1263](https://github.com/hslee16/archy/issues/1263) is to be re-read
  against the two tables above before it is worked: its label applies to an
  edge that exists, and the misses here are edges that do not.
- [#1192](https://github.com/hslee16/archy/issues/1192) (does a nominated cut
  name the edge maintainers removed) can use this sample's 26 creditable fixes;
  the kept commits where the import is still in the module should be set aside
  there, since no edge was removed.

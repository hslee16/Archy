# How often does `archy affected` leave a test out? Result (#1177)

Judged by [`AFFECTED_RECALL_PREREG.md`](AFFECTED_RECALL_PREREG.md) (merged in
#2121), whose rule predates every scan of a sampled commit. Produced by
`uv run python bench/affected_recall.py run <project>` for each of the ten
projects and then `report`, on 2026-12-30, with archy 0.73.0 at `14a50fc0` (a
clean checkout of a commit on `origin/main`, the same for all 500 rows). The
report's full output is
[`bench/affected_recall_report.json`](../../bench/affected_recall_report.json).

**Verdict, by the fixed rule: neither claim of safety may be made, and the
"graph defects" row applies.** On the commits where `affected` gave a selection
and the dataset has a truth set, the selection held every test file that
executes a modified function on **405 of 407 (99.5%)**, which reads "agrees with
the reference". The narrow reading does not: of the **13** narrow selections
(under half the suite) that have a truth set, **2 left tests out**; 31 selections
were narrow in all. Both come from one cause in one project, one commit lies
inside the other's range, and three distinct test files were left out in all.

Beside that verdict, as the rule requires wherever it is stated: **`affected`
refused all 50 pylint commits** (exit 2), so on one of the ten projects as
cloned an agent gets no list at all.

## What was run

The 500 commits of the NameRTS replication package (pinned at `f1acdae0`), each
checked out in a clean worktree and asked
`archy affected <checkout> --since <true_parent> --quiet`, with no `archy.yaml`
added. Two arms: the default (unbounded) and `--depth 5`.

| | Commits |
|---|---|
| Sampled | 500 |
| Selection (exit 0) | 450 |
| Refusal (exit 2) | 50, all of pylint |
| Crash | 0 |
| Unanswered | 0 |
| Selection and a truth set | 407 |

The run is not inconclusive by any of the three conditions: all 500 commits were
answered, 407 commits with a truth set got a selection (the floor is 300), and
one archy measured every row. The harness's reading check passed before each run
and before the report (EkstaP's row of the paper's Table 2, and the three canary
counts).

The run was interrupted and resumed several times. At first several projects ran
side by side, each by one process with its own ledger; later they ran one after
another at low priority, to spare the machine. The pre-registration's "one
process runs a project at a time" held throughout in the sense that no project
ever had two processes. No figure here depends on timing: a call that outlasts
its limit is a failure, failures are tried again, and no commit was left
unanswered. Every restart continued from the per-commit ledgers on the same
archy commit, and no ledger was emptied. The harness is the one merged with the
pre-registration, unchanged: it ran from that clean checkout.

## The main reading

| | Safe | Of | Rate |
|---|---|---|---|
| Selections with a truth set | 405 | 407 | 99.5% |
| All selections | 448 | 450 | 99.6% |
| Single commits, with a truth set | 214 | 215 | 99.5% |
| Ranges of commits, with a truth set | 191 | 192 | 99.5% |

99% or more: **agrees with the reference**.

That rate says little by itself, which the pre-registration expected: **419 of
the 450 selections were the whole suite**, safe by construction. For 20 of them
archy gives its own reason (a changed `conftest.py` that applies to every test
file); the other 399 come from the import graph reaching every test file.

## The narrow reading

No selection was "near the whole suite": each of the 450 held either every test
file or under 40% of them.

| Share of the suite selected | Selections | With a truth set | Safe among those |
|---|---|---|---|
| under 10% | 26 | 8 | 6 |
| 10% to under 20% | 1 | 1 | 1 |
| 20% to under 30% | 2 | 2 | 2 |
| 30% to under 40% | 2 | 2 | 2 |
| 40% to under 100% | 0 | 0 | 0 |
| all of it | 419 | 394 | 394 |

Thirteen narrow selections have a truth set, under the floor of 30, and two of
them are unsafe, so the narrow reading is **left tests out: 2 of 13**. By
project: scikit-learn 7, matplotlib 2, sphinx 2, seaborn 1, xarray 1. Sixteen
selections were empty; all sixteen have an empty truth set.

| Commit | Selected | Of | Truth set | EkstaP selected | Safe |
|---|---|---|---|---|---|
| matplotlib `6ede069136` | 3 | 102 | 4 | 102 | **no** |
| matplotlib `9c184c100f` | 4 | 102 | 4 | 102 | **no** |
| seaborn `20db4d4e14` | 1 | 34 | 1 | 1 | yes |
| scikit-learn `00763ab111` | 84 | 243 | 2 | 243 | yes |
| scikit-learn `0ca4ac2a26` | 59 | 244 | 8 | 244 | yes |
| scikit-learn `29b379a762` | 66 | 244 | 6 | 244 | yes |
| scikit-learn `4daff41cdd` | 20 | 243 | 1 | 243 | yes |
| scikit-learn `bde701db13` | 20 | 243 | 6 | 243 | yes |
| scikit-learn `c92330fee2` | 2 | 243 | 1 | 2 | yes |
| scikit-learn `e4b0849366` | 84 | 244 | 47 | 244 | yes |
| sphinx `046151a2d5` | 22 | 139 | 22 | 139 | yes |
| sphinx `83442bee4b` | 2 | 138 | 2 | 138 | yes |
| xarray `5e4e18f154` | 2 | 68 | 2 | 2 | yes |

On ten of the thirteen, EkstaP selected the whole suite. So where `affected`
narrowed and the reference did not, it was right on eight commits and wrong on
two.

## Per project

The default arm. No project has a near-whole selection. pylint has no selection, so its row is zeros.

| Project | Selections | Safe | With a truth set | Safe among those | Whole suite | Narrow with a truth set (safe) | Skipped | EkstaP skipped |
|---|---|---|---|---|---|---|---|---|
| dask | 50 | 50 | 47 | 47 | 50 | 0 (0) | 0.0% | 0.0% |
| loguru | 50 | 50 | 40 | 40 | 46 | 0 (0) | 8.0% | 10.0% |
| matplotlib | 50 | 48 | 44 | 42 | 48 | 2 (0) | 3.9% | 0.0% |
| pvlib | 50 | 50 | 43 | 43 | 45 | 0 (0) | 10.1% | 9.9% |
| pylint | 0 | 0 | 0 | 0 | 0 | 0 (0) | none | none |
| seaborn | 50 | 50 | 47 | 47 | 47 | 1 (1) | 5.9% | 26.6% |
| scikit-learn | 50 | 50 | 42 | 42 | 38 | 7 (7) | 21.2% | 15.8% |
| sphinx | 50 | 50 | 47 | 47 | 48 | 2 (2) | 3.6% | 2.0% |
| sympy | 50 | 50 | 49 | 49 | 49 | 0 (0) | 2.0% | 0.0% |
| xarray | 50 | 50 | 48 | 48 | 48 | 1 (1) | 3.9% | 3.9% |

The `--depth 5` arm:

| Project | Safe among those with a truth set | Whole suite | Near whole with a truth set (safe) | Narrow with a truth set (safe) | Skipped |
|---|---|---|---|---|---|
| dask | 47 of 47 | 50 | 0 (0) | 0 (0) | 0.0% |
| loguru | 40 of 40 | 46 | 0 (0) | 0 (0) | 8.0% |
| matplotlib | 42 of 44 | 47 | 1 (1) | 2 (0) | 4.3% |
| pvlib | 43 of 43 | 45 | 0 (0) | 0 (0) | 10.1% |
| pylint | 0 of 0 | 0 | 0 (0) | 0 (0) | none |
| seaborn | 47 of 47 | 42 | 5 (5) | 1 (1) | 9.1% |
| scikit-learn | 42 of 42 | 32 | 1 (1) | 12 (12) | 29.4% |
| sphinx | 46 of 47 | 47 | 1 (0) | 2 (2) | 4.6% |
| sympy | 49 of 49 | 49 | 0 (0) | 0 (0) | 2.0% |
| xarray | 48 of 48 | 48 | 0 (0) | 1 (1) | 3.9% |

Safe over all selections, with or without a truth set, is 50 of 50 in every
project and arm except matplotlib (48 in both arms) and sphinx under `--depth 5`
(49), and pylint, which has none. The same figures are in the report's JSON under `arms.<arm>.per_project`.

## The two unsafe selections: one cause

Both commits change `lib/matplotlib/backends/backend_pdf.py` (one also changes
`_backend_tk.py`). Both leave out the same three files:
`lib/matplotlib/tests/test_axes.py`, `test_bbox_tight.py` and `test_image.py`.
They are not two changes. `6ede069136` is a commit titled "fixup", and
`9c184c100f` is the merge of the pull request it belongs to, whose range of three
commits holds `6ede069136`. The second unit's range contains the first commit,
and both change the same file.

**Cause: run-time loading that no static reading sees.** None of the three test
files imports `backend_pdf`. They save figures as PDF, and matplotlib loads the
backend from a table of strings: `backend_bases.py` holds
`'pdf': 'matplotlib.backends.backend_pdf'` and calls
`importlib.import_module(backend_class)` on the value. archy resolves an
`import_module` call whose argument is a string literal and not one whose
argument is a variable, so the graph has no edge from `backend_bases` to
`backend_pdf`, and the tests that reach the backend through it are not selected.
Within the package, `backend_pdf` is imported statically by `backend_pgf`,
`test_backend_pdf.py` and `test_pickle.py`, and `backend_pgf` by
`test_backend_pgf.py`. Those three test files are what archy selected (and
`test_backend_tk.py` on the merge, for `_backend_tk.py`).

The pre-registration says every file `affected` leaves out "is one a static
import closure found", because EkstaP selected it. Here EkstaP selected all 102
test files on both commits, and that cannot come from a static path to
`backend_pdf`, since there is none from these tests; the pre-registration
expected EkstaP to observe some `importlib` calls. Why it selected the whole
suite was not looked into.

One distinct cause, three distinct files, two commits. It is the case
[#1911](https://github.com/hslee16/archy/issues/1911) already describes from a
constructed example: a module loaded through a computed import is changed, too
few tests are selected, and no surface carries a caveat, because the opaque-site
report lists only sites inside the selected set. These two commits are now on
that ticket as its instance from a real project. No new ticket is needed for
the cause.

On both commits archy also warned that `lib/matplotlib/axis.py` did not parse
cleanly, so edges out of it may be missing. `axis.py` imports neither
`backend_pdf` nor `backend_pgf`, so no missing edge of that file could have
selected the three tests, and the warning is not the cause.

## Refusals

All 50 pylint commits, one reason, archy's own first line:

> Error: 5 module names map to more than one file, and archy keeps one node per
> name, so one file would silently replace the other:

The harness kept four of the five names, the same on every commit: `good`,
`package`, `package.subpackage` and `package.subpackage.module`, from pylint's
example and fixture trees (`doc/data/messages/*/*/good.py`,
`tests/regrtest_data/...`). Those are files nothing imports, named by archy from
their place in the tree. The `--depth 5` arm refused the same 50. The
refusal is the designed behaviour since #531, and its cost on a flat checkout is
[#1932](https://github.com/hslee16/archy/issues/1932), which now carries this
instance. The pre-registration rules out writing a configuration to turn the
refusals into selections; a configured rerun of pylint would be a separate
pre-registration.

## What EkstaP's narrow commits got

The reference narrowed on 17 commits with a truth set. `affected` was safe on all
17 and selected the whole suite on 14 of them:

| Commit | EkstaP selected | `affected` selected | Of |
|---|---|---|---|
| pvlib `665a076ca7` | 4 | 54 | 54 |
| seaborn `20db4d4e14` | 1 | 1 | 34 |
| seaborn, 11 commits (`2a469a2f5f`, `2c115ed762`, `385e54676c`, `4888797c7a`, `92c22bc699`, `9af5cfe3cf`, `aa3da42a00`, `b3e6b8d621`, `c8459c28da`, `e71d95b661`, `eb0b5cc1c3`) | 1 to 3 | all | 34 or 35 |
| scikit-learn `46f5423c57` | 2 | 244 | 244 |
| scikit-learn `aa680bc461` | 18 | 244 | 244 |
| scikit-learn `c92330fee2` | 2 | 2 | 243 |
| xarray `5e4e18f154` | 2 | 2 | 68 |

## The canaries

The three files the paper names as missed by BabelRTS were selected on every
commit whose truth set holds them: loguru `tests/test_defaults.py` 16 of 16,
xarray `test_duck_array_wrapping.py` 18 of 18, sphinx `test_templating.py` 40 of
40. The main safe rate is therefore not one file.

## The `--depth 5` arm (decides nothing)

Safe on 404 of 407. It adds one unsafe commit to the two above: sphinx
`f578eedb10`, where 16 test files lie beyond five imports and the unbounded arm
selects all of them. That is the depth limit, which is why the default is no
longer 5 (#1197). Distinct files left out in this arm: 19.

## Reduction (decides nothing)

Share of the dataset's test files skipped, on the 450 commits with a selection:

| | Mean over the nine projects with a selection | Pooled |
|---|---|---|
| `affected` (unbounded) | 6.5% | 5.9% |
| `affected --depth 5` | 7.9% | 7.5% |
| EkstaP, same commits | 7.6% | 4.3% |

Both leave pylint out, which is why EkstaP's mean is 7.6% here and 7.42% in the
paper, and its pooled rate 4.3% here and 4.41% in the pre-registration. Per project the two differ most on seaborn (5.9% skipped against EkstaP's 26.6%)
and scikit-learn (21.2% against 15.8%). An unsafe selector has no claim on its
skip rate, and this one was unsafe twice.

## Hazards, checked

- **A 100% rate on every project.** Not the case: matplotlib is at 42 of 44.
  Eight projects are at 100% of their selections with a truth set, and seven of
  those have at most two narrow selections with a truth set, so their rate is
  almost entirely the whole-suite rate.
- **A rate near 0% on a project.** None. matplotlib, the one with its package
  under `lib/`, selected the whole suite on 48 of 50 commits with matching paths.
- **Repeats.** The two unsafe commits are one cause; the effective count of
  independent misses is one.
- **Artifact-shaped numbers.** "No near-whole selection at all" was checked
  against the ledgers: the largest selection short of the whole suite is 84 of
  243 files.

## What this licenses

- It does not license "safe on this sample". The rule is explicit that 2 unsafe
  of 13 narrow selections withholds both claims, whatever the main rate.
- It does not show `affected` narrows well. Thirteen narrow selections with a
  truth set, seven of them from one project, is under the floor the
  pre-registration set for any claim of agreement.
- It does show one concrete way the list is incomplete on a real project, and
  that it is silent about it.

## What follows, from the "graph defects" row

- Each distinct cause gets a ticket: the one cause is #1911, already open, now
  with this evidence. What #1911 asks for is the caveat: that the output name a
  computed import outside the selected set. Closing it ends the silence and not
  the miss; the three tests would still not be selected.
- The documentation of `affected --quiet` must not call the list complete.
  [`docs/CLI.md`](../CLI.md) now says, beside the description of the selection,
  that a module loaded by a computed `importlib.import_module` call is not
  followed, with the counts from this study. That sentence stays after #1911;
  only its "nothing in the output says so yet" goes.
- The limits in the pre-registration's "What a result does not show" all stand:
  ten libraries, truth as "executes a modified function", no unit that changes
  only tests or only non-Python files.

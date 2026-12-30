# Pre-registration: how often does `archy affected` leave out a test that runs the changed code?

Ticket: [#1177](https://github.com/hslee16/archy/issues/1177), part of the epic
[#1174](https://github.com/hslee16/archy/issues/1174). Written 2026-12-30.

## Why this file exists first

`affected` prints a list of test files meant to be piped into pytest. That is only
useful if the list holds every test the change could break. Nobody has measured
whether it does on real commits. This file fixes the sample, the definition of
"safe", the arms and the thresholds before `affected` is run on any commit of the
sample, so the numbers cannot shape the bar they are read against.

## What is already known

- **The reference.** "Names Are All You Need" (arXiv 2605.25356, ISSTA 2026)
  measures three selectors on 500 commits of 10 Python projects. EkstaP, a
  file-level import-closure selector, is safe on 500 of 500 commits and skips
  7.42% of test files. `affected` is the same technique, so the prior for it is
  "safe on every commit", not the 76.6% of the regex-based BabelRTS.
- **What the reference's 100% is made of.** Recomputed from the dataset: EkstaP
  selects every test file the commit has on 462 of the 500 commits, and on 432 of
  the 449 that have a truth set. A selection of everything cannot leave a test
  out. Only 17 commits with a truth set get a narrower selection from EkstaP (12
  in seaborn, 3 in scikit-learn, 1 in pvlib, 1 in xarray), and those 17 carry all
  of the evidence that its narrowing is safe. The same may be true of `affected`,
  which is why this study reads the narrow selections separately (see the verdict
  rule).
- **The depth cap.** #1197 showed a default cap of 5 hops dropping 87 of 1,355
  test files on django, and the default has been unbounded since. The cap's cost
  on this sample is unknown.
- **Nothing from the sample.** `affected` has not been run on any of the 500
  commits. The harness's plumbing was checked on commits of the same projects
  that are outside the sample (see "Plumbing check" below).

## Question

On real commits, how often does the selection `archy affected` prints leave out a
test file that executes a function the commit modified?

## Sample and truth

The NameRTS replication package, `github.com/ZJU-CTAG/NameRTS` at commit
`f1acdae0f2b2d1ed6e3e2956d510db49bb7c276f` (Apache-2.0; also Zenodo
10.5281/zenodo.21279428). It is cloned by the harness and not copied into this
repository.

- **Commits.** The 500 commits that `results/rq1/ekstap/*.json` holds a result
  for, 50 in each of dask, loguru, matplotlib, pvlib, pylint, scikit-learn,
  seaborn, sphinx, sympy and xarray. The ground-truth files list 1,092 commits;
  only these 500 are the paper's sample.
- **Truth.** `ground truth/gt_*.json`, field `tests_to_run`: the test files that
  execute a modified function. 51 of the 500 commits have an empty truth set.
- **Parent.** Each commit is diffed against its `true_parent` field. On 221 of
  the 500 commits that is not the commit's `direct_parent`: the dataset stepped
  over the commits it left out (test-only and non-Python ones). Counting the
  commits between `true_parent` and the commit, 236 of the 500 diffs hold more
  than one (2 to 38); the other 15 are merges, of which the sample has 34. The
  unit is therefore "the change since `true_parent`", which is what the truth
  set describes, and such a range can hold an edited test file or `conftest.py`.
  The harness records how many commits each diff holds, and the safe rate is
  reported separately for single commits and for ranges.

**Reading check, already run.** The harness recomputes EkstaP's row of the paper's
Table 2 from these files and stops if it differs: 500 commits, 51 with an empty
truth set, 500 safe, and a mean over the ten projects of 7.42% of test files
skipped. It matches. (Pooled over all commits the same data gives 4.41%; the
paper's figure is the mean of the per-project rates, and this study reports both.)
The same check recomputes the 462 and 432 whole-suite counts quoted above.

## Design

**Unit.** One sampled commit and the change since its `true_parent` (a range of
commits on 236 of the 500, see "Parent" above). The project is checked out at the
commit in a clean worktree and archy is asked what an agent would ask:

    archy affected <checkout> --since <true_parent> --quiet

The test files it prints, made relative to the checkout, are the selection. No
`archy.yaml` is added, so each project runs on archy's defaults.

**Arms.**

- `unbounded`: the command above, which is the shipped default.
- `depth5`: the same with `--depth 5`, the default before #1197.

**Safe.** A commit is safe in an arm when the selection holds every file of its
truth set. A commit with an empty truth set is safe whatever is selected.

**Four outcomes per commit, read on each arm alone.** The commit's outcome is
the `unbounded` arm's; the `depth5` arm is judged on the commits it gave a
selection for, so a refusal or a crash there does not cost the verdict arm a
commit.

- **Selection:** `affected` exits 0. Only these commits are judged safe or
  unsafe.
- **Refusal:** `affected` exits 2 and says why it will not answer (for example,
  two files that map to one module name). A refusal selects nothing and says so,
  so it is neither safe nor unsafe. It is counted, listed with archy's own reason
  (its first line that starts `Error:`, or else its last line), and reported per
  project. Exit 2 also covers archy's
  refusals about git and about the size of a scan, so each reason is read before
  it is called a property of the project.
- **Crash:** `affected` exits with any other code of its own. That is archy's
  defect on a real project, not the harness's, so it is an answer: it is counted,
  listed with the same line, and gets a ticket. Like a refusal it is neither safe
  nor unsafe. A crash is asked once more on the spot: it is recorded as a crash
  only if the exit code and the line repeat. One that does not repeat is
  something passing in the environment, and the commit is a failure.
- **Failure:** the harness's fault: a call that outlasts 30 minutes, a child
  ended by a signal, a command line archy did not accept, a checkout that cannot
  be made, a parent commit the clone does not hold. A failure in either arm is
  recorded as an error and the commit is tried again on the next run. A commit
  that still has no answer when the report is made is listed as unanswered and
  left out of every rate, never scored as safe or unsafe.

The `--json` form is asked once per commit for archy's own account of the
selection (its whole-suite reason). If it exits non-zero, outlasts its time or
prints something else where `--quiet` answered, the selection is still judged and
the account is missing.

No configuration is written to turn a refusal into a selection. Doing that would
mean choosing what to exclude per project, which is a choice this file cannot fix
in advance without seeing the projects. If refusals are common, a configured
rerun is a separate pre-registration.

**Archy.** The version on `main` when the run starts. archy runs from its
checkout, so the harness refuses to run unless that checkout is clean and at a
commit on `origin/main`, and it stops, recording nothing for the commit in
flight, if the checkout changes during the run. Every row of an answered commit
records the version and the commit. Rows measured with more than one archy are
not read together: the report says inconclusive.

**Which run is the result.** The archy of the first row recorded is binding: the
whole sample is finished on that commit, and the harness stops at a row another
archy measured instead of measuring past it. Starting again from empty ledgers on
another archy is allowed only with the reason and the earlier figures given in
the result. One process runs a project at a time. If a harness bug is found after
any number from the sample has been seen,
the fix is applied to every project, and the result gives the figures from before
and after it. If archy itself is fixed in response to a miss, the published
result is still the run on the archy from before the fix; a rerun on the fixed
archy is reported beside it and labelled as that.

## Verdict rule (fixed now)

The verdict is read on the `unbounded` arm, over the commits with a selection
that have a truth set (449 if every commit gets a selection), because a commit
with nothing to select cannot be got wrong. The safe rate on all commits with a
selection is reported beside it.

The run is **inconclusive**, and says so, if any of these holds:

- fewer than 95% of the 500 commits were answered (a selection, a refusal or a
  crash), so failures of the harness could hide the result; or
- fewer than 300 commits with a truth set got a selection, so refusals left too
  little to judge; or
- the rows were measured with more than one archy.

Refusals and crashes do not lower the safe rate. Their count is a finding of its
own, stated beside the verdict wherever the verdict is stated: it is how often an
agent that runs `affected` on a project as cloned gets no list at all.

| Safe rate, commits with a truth set | Reading | What follows |
|---|---|---|
| 99% or more | **agrees with the reference** | The selection can be described as safe on this sample, if the narrow reading below agrees. Each unsafe commit is still classified, and a cause that is archy's gets a ticket. |
| 95% to under 99% | **graph defects** | Each distinct cause gets a ticket. Until they are fixed, the documentation of `affected --quiet` must not call the list complete. |
| under 95% | **not safe as a selector** | The same, and the README and `docs/CLI.md` must say that the list can leave tests out, with this number. |

**The narrow reading.** A selection of every test file is safe by construction,
so the rate above could be 100% without `affected` ever having narrowed
correctly. Each `unbounded` selection is therefore put in one of three classes
by how many of the dataset's test files it holds, against the number the commit
has:

- **whole suite:** all of them;
- **narrow:** under half of them;
- **near the whole suite:** the rest.

The cut at half is fixed here and not tuned: EkstaP's selections are either the
whole suite or at most 9% of it, so any cut between 9% and 99% sorts the
reference's 500 selections the same way. It exists because a project can have a
test file that imports nothing from the package; a selector that leaves only that
file out on every commit would otherwise count as narrowing on all of them, and
be safe on all of them, from one fact. The near-whole class is reported with its
own counts and is not part of the narrow reading.

The same two bars are read on the narrow selections that have a truth set:

- With 30 or more, the narrow reading is the bar their safe rate falls under,
  from the table above. Thirty safe of thirty bounds the miss rate only under
  about 10% (the rule of three), and the result says so beside "agrees".
- With fewer than 30, none of them unsafe, it is **uninformative**, and the
  result says so with the count.
- With fewer than 30 and any of them unsafe, it reads **left tests out**, with
  the count. The floor gates only a claim of agreement, never the report of a
  miss.

What the result may then say (the report's `claim`):

- **"Safe on this sample by both readings"** only if both readings say "agrees
  with the reference". The sentence carries the number of selections that left a
  test out, which the bars allow to be more than none.
- **"Safe on this sample; its narrowing is untested"** only if the main reading
  agrees, the narrow reading is uninformative, and no selection with a truth
  set, in any class, left a test out.
- Otherwise **neither claim may be made**. That is not the "not safe as a
  selector" row; which row applies is the next rule.

Which row of the table applies (the report's `consequence`): the lower of the two
readings' rows. An uninformative narrow reading names no row, so the main
reading's applies; "left tests out" is the "graph defects" row at least. Where a
consequence carries a number, it is the main safe rate, and when the narrow
reading is the lower of the two, the narrow rate and its count beside it.

So that "narrow" and "near the whole suite" are seen and not only named, the
report gives the selections by tenths of the suite they hold, each with its
safety.

The narrow count is reported per project, so thirty that all come from one
project are seen to. EkstaP's own narrow commits with a truth set (17 if every
commit gets a selection) are listed by name in the result, with how many test
files `affected` selected on each and whether it was safe.

The bars are set against the reference's 100%, not against 76.6%. EkstaP's
selection is safe on every commit, so on this sample **every file `affected`
leaves out is one a static import closure found**. A miss is therefore an archy
defect or a difference in what the two tools read (EkstaP observes some
`importlib` calls at run time). The harness lists every file left out with its
commits; the distinct causes are then classified by hand, each as one of:

- the depth limit (possible only in the `depth5` arm);
- the import graph: an edge EkstaP has and archy does not;
- source roots or module naming;
- test classification: archy reached the file and did not count it as a test;
- a dependency named only in a string: a `mock.patch("pkg.mod.name")` target or a
  `pytest_plugins` entry;
- run-time loading that no static reading sees.

**The `depth5` arm decides nothing.** The default is already unbounded. Its safe
rate is reported so the cost of passing `--depth 5` is a measured number.

**Reduction decides nothing either.** The share of test files skipped is reported
per arm, as the mean over projects (the paper's 7.42% for EkstaP) and pooled
(4.41%). A selector that is safe and skips more than EkstaP would be worth a
second look, and one that is unsafe has no claim on its skip rate at all.

## What is reported

- Commits with a selection, refused (with each reason), crashed (with archy's
  last line) and unanswered; and the archy the rows were measured with.
- Per arm and per project: commits with a selection, safe, with a truth set, safe
  among those; whole-suite selections, and near-whole and narrow ones with a
  truth set and safe among those; the share of test files skipped, and EkstaP's
  share on the same commits, so the two are like for like when a project has no
  selections.
- The `unbounded` safe rate for single commits and for ranges, and by tenths of
  the suite selected.
- Every file left out, as `project:file`, with the commits it was left out of, so
  one cause repeated over commits of one project reads as one cause. The sample
  has such repeats: the three canary files below are in the truth set of 16, 18
  and 40 of their project's 50 commits. **The count of distinct
  files left out is reported beside every pooled percentage**, and the count of
  distinct causes once they are classified.
- How many selections were the whole suite, and archy's own stated reason where
  it gives one (a changed `conftest.py`, for example). No `archy.yaml` is added,
  so no `run_all_when_changed` rule exists to fire; a whole-suite selection here
  comes from the import graph, or from archy's own rule for a change that
  reaches every test, which it names in `whole_suite_reason`.
- Three of the files BabelRTS missed, the ones the paper names, as canaries:
  loguru `tests/test_defaults.py`, xarray `test_duck_array_wrapping.py`, sphinx
  `test_templating.py`. For each: the commits whose truth set holds it, and on
  how many of those `affected` selected it. The sphinx file is in the truth set
  of 40 of sphinx's 50 commits, so this one file can move the main safe rate by
  8.9 points. If it does, the result says the rate is one file.

The result is published as `docs/research/AFFECTED_RECALL_RESULT.md` with the
report's JSON beside the harness, as a study in `docs/WHAT_DIDNT_WORK.md`
whatever the reading, and as a comment on #1177.

## Hazards named in advance

- **A safe rate of exactly 100% on every project** is an artifact until shown
  otherwise. The likeliest cause is whole-suite selections on most commits, as
  with the reference, which is why the narrow reading exists; the second
  likeliest is paths that do not match and are compared as sets of nothing,
  which the reading check and the tests of the harness guard.
- **A safe rate near 0% on one project** is as likely a path or layout mismatch in
  the harness (matplotlib keeps its package under `lib/`) as a finding. It is
  investigated before it is reported.
- **The test-file universe.** The dataset gives a commit's test files as a count.
  The skip rate counts as selected only the files the dataset names for the
  project anywhere, in a truth set or in EkstaP's selection, so a helper module
  under `tests/` that `affected` lists does not flatter it. This is a limit on the
  reduction numbers and not on the safe rate.
- **The effective sample is smaller than 500.** Neighbouring commits share causes.
- **Checkpointing.** One ledger row per commit, appended in a single write; only
  an "ok" row is done; an error is recorded and retried, and a run that leaves
  one exits 1; an interrupt loses only the commit in flight. The run and the
  report both stop unless the dataset is at the pinned commit, unedited, and
  gives the paper's row and the three canary counts. No agent time is spent.

## What a result does not show

- The dataset has no unit whose change is only a test file or only non-Python
  files, so it cannot show whether `affected` handles those alone (#1175). Edited
  test files and `conftest.py` can occur inside the 236 ranges, mixed with source
  changes, and the truth set does not say which of its tests they account for.
- Truth is "executes a modified function". A test that would fail for another
  reason, such as a changed data file, is not in it.
- Ten projects, all libraries, all with conventional pytest layouts except
  matplotlib. A monorepo or a `src/`-less application is not represented.
- It measures the list `--quiet` prints. It says nothing about `--since` picking
  the right changed files in a dirty working tree, which is not how it is run
  here.

## Plumbing check

Run before this file was written, on commits that are **not** in the sample, to
see that the harness works. No sampled commit was diffed against its parent. The
ticket proposed a pilot on 20 of the sampled commits; this replaces it, because a
pilot on the sample would have shown the numbers before the bars were fixed.

- **Out-of-sample dataset commits** (loguru, pvlib, matplotlib): the commits the
  dataset lists outside the 500 all have an empty truth set and change no Python
  file. `affected` exited 0 with an empty selection on each. Nothing to compare.
- **The newest commit of four projects, against the commit 30 before it.** This
  checks only that the paths `affected` prints are the paths the dataset uses.
  Of the dataset's test files for the project, the selection named 49 of 49 on
  loguru, 102 of 102 on matplotlib (whose package is under `lib/`) and 612 of 613
  on sympy. It also listed files the dataset does not count as tests (helper
  modules under `tests/`, `bin/test_*.py`), which is why the skip rate counts
  only the dataset's.
- **pylint refused.** On its newest commit `affected` exits 2: five module names
  map to more than one file (`doc/data/messages/.../good.py` and others). That is
  where the refusal outcome above comes from. Whether it also refuses on the 50
  sampled pylint commits is not known and was not looked at.
- **Time.** One commit, three calls: 3 seconds on loguru, 33 on matplotlib, 91 on
  sympy.
- Every sampled commit and its parent is present in the clones; four that no
  branch reaches any more were fetched by hash.

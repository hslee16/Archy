# Pre-registration: does `archy cycles` report a circular import before its fix, and stop after?

Ticket: [#1262](https://github.com/hslee16/archy/issues/1262), part of the epic
[#1190](https://github.com/hslee16/archy/issues/1190). Written 2026-12-30.

## Why this file exists first

`archy cycles` is a gate: a new cycle fails `--strict` and the ratchet. Two things
about it have never been measured on real fixes. Whether the cycle behind a real
circular-import fix is one archy reported, and whether archy stops reporting it as
an import-time cycle once the fix is in. This file fixes the sample, the rule for
"reported" and the bars before `archy cycles` is run on any commit of the sample.

The harness is [`bench/cycle_fix.py`](../../bench/cycle_fix.py), the sample is
[`bench/cycle_fix_sample.json`](../../bench/cycle_fix_sample.json) and the hand
labels are [`bench/cycle_fix_labels.json`](../../bench/cycle_fix_labels.json), all
merged with this file. No agent time is spent on the scans.

## What is known already

- **The paper.** "Python Import as an Execution Boundary" (Chen and Li, arXiv
  2609.14791) reviewed 1,429 confirmed import bugs: 945 are circular imports, fixed
  by changing the import target (464), by moving an edge or code (394), by
  deferring the import (76) or by reordering (6). Pylint R0401 reported the
  pre-fix cycle in 14 of 30 packages and its warning cleared after the fix in 4 of
  30. Those two figures are reference points here, not bars. Its corpus
  (`github.com/awen-li/ImportMine`) returned 404 on 2026-12-05 and again on
  2026-12-30, so the sample below is drawn from the bench repositories instead.
- **Seen before this file was written.** Three django commits were scanned as a
  plumbing check, chosen because they were not fix commits (`ca5746b868`,
  `526b1b414d`, `8c2d3dca63`). One deleted an import that was an edge of a
  reported cycle of 163 modules; two did not. That is what showed an ordinary
  deleted import can be "reported" by chance, and it is why the design has control
  commits. None of the three is in the sample.
- **A pilot of one bar**, on ten fix commits outside the sample. See "The pilot".
  It is the only time `archy cycles` was run on a fix commit before this file.
- **Nothing from the sample.** `archy cycles` has not been run on any of the 164
  sampled commits or their parents.

## Sample

The 28 repositories of `bench/projects.yaml` other than archy itself, each at its
pinned commit and scanned at its `src_dir`, as every bench here does.

A **fix commit** is a first-parent commit with exactly one parent, reachable from
the pin, that:

1. has a message matching, case ignored,
   `circular import|import cycle|cyclic import|circular dependenc`;
2. changes a file under `src_dir`; and
3. deletes at least one import line from a `.py` file under `src_dir`: a removed
   line matching `^\s*(from\s+\S+\s+import\b|import\s+\S)`.

The newest 20 of a repository are kept. That gives **94 fix commits in 12
repositories** (pytorch 20, home-assistant 20, mypy 16, dagster 12, django 8,
ansible 7, sqlalchemy 3, pydantic 2, scrapy 2, numpy 2, datasette 1, mkdocs 1). The
other 16 repositories have none.

**Focused and wide.** A commit that deletes many import lines would touch an edge
of some cycle by chance. A fix commit deleting **five or fewer** import lines is
**focused**: 70 of the 94. Every claim below is made on the focused commits. The
24 wide ones are scanned and their outcome counts are published, with no claim.

The ticket asked for a pilot count and a stop under 20 usable commits. The count
is 94 (70 focused, 40 of them labelled as real cycle fixes, below), taken from
commit messages and diffs alone.

The diff is read with git's settings pinned (`diff.algorithm=myers`,
`diff.renames=true`, `diff.noprefix=false`), so the sample file can be rebuilt
byte for byte from the pinned clones.

### What the sample rule misses, by construction

- A fix that deletes no import line (it moves code, or edits one name inside a
  parenthesised import) is not sampled.
- A fix whose message does not use one of the four phrases is not sampled.
- A message can name a cycle without the commit fixing one in `src_dir` (mypy's
  messages are often about cycles in the code mypy checks). Those commits are in
  the sample and are set apart by the hand labels below.
- The sample holds only cycles somebody fixed. Nothing here says how many reported
  cycles are harmless.

## Hand labels, fixed before any scan

A message that names a cycle is not proof the commit fixes one. Each of the 70
focused fix commits was read (message and diff only, by a reader that did not run
archy) and given one label:

- `cycle_fix`: it fixes, or sets out to prevent, a circular import among modules
  under `src_dir` that is closed by import statements.
- `python2_implicit`: the circle exists only under Python 2's implicit relative
  imports.
- `outside_scan`: the circle runs through code outside `src_dir`.
- `not_static`: the circle is closed by something that is not an import statement
  (`importlib`, `__import__`, a string name).
- `not_a_cycle_fix`: anything else, such as a message about cycles in the code a
  tool analyses, or a feature commit that mentions one in passing.

In doubt between `cycle_fix` and another label, the commit is a `cycle_fix`, so
that a doubtful commit archy does not report counts against archy. The labels and
a sentence of reasoning for each are in `bench/cycle_fix_labels.json`: **40
`cycle_fix`**, 26 `not_a_cycle_fix`, 2 `python2_implicit`, 1 `outside_scan`, 1
`not_static`. Seven of the 40 are there by the doubt rule.

**Every reading below is on the 40 `cycle_fix` commits, the "real fixes".** The
other 30 focused commits, the 24 wide ones and the controls are scanned and their
counts are published by group, with no claim. The labels are not changed after a
scan. A label that the scans show to be wrong is said to be wrong in the result
and stays as it is in the numbers.

## What is run

For each sampled commit, on its parent and on the commit itself, in a detached
worktree: `archy cycles <src_dir> --format json --include-type-checking`, and the
same with `--exclude-type-checking`. Four scans a commit. archy is a clean
checkout of one commit on `origin/main`; the harness refuses anything else and
stops if a row was written by another archy.

## Outcomes

One per commit, the first that applies:

1. **unmeasured**: any of the four scans did not give cycles to read. It refused,
   crashed, passed its 30-minute limit, found no module to scan, or could not
   parse a file the commit deletes an import from (archy drops the edges of such
   a file, so "no edge" would mean nothing); or `src_dir` is not in the commit.
   Dropped from every share, and counted in the report.
2. **undetected**: no deleted import line is an edge of a cycle reported on the
   parent. An edge matches when its file is the file the line was deleted from
   and the line's number in the parent is one of the edge's `lines`. On a real fix
   this is a **miss**.
3. Otherwise the commit is **detected**. Two outcomes say archy had already set
   the cycle aside before the fix, so the fix cannot be credited or blamed for
   what archy says after it:
   - **parent labelled**: on the parent, for every matched edge, the cycle that
     holds its two modules is marked `import_time: false`, or the edge is marked
     `deferred`.
   - **parent type checking only**: on the parent scanned with
     `--exclude-type-checking`, no cycle holds both modules of any matched edge.
4. The remaining detected commits are **creditable**, and the modules at the two
   ends of each matched edge are followed into the commit:
   - **gone**: no cycle reported on the commit holds both modules of any matched
     edge.
   - **gone without type checking**: not gone, but gone under
     `--exclude-type-checking`.
   - **labelled**: for every matched edge whose two modules are still in one
     cycle, that cycle is marked `import_time: false`, or the edge is still there
     and marked `deferred`.
   - **still**: anything else. Both modules of a matched edge are in a cycle that
     archy reports, after the fix, as able to fail at import time.

For each `still` commit the report also says whether an import between the same
two modules, in the same direction, is itself still an edge of a cycle ("edge
kept"), or whether the import is gone and other imports keep the two modules
together, and the number of modules in the cycle that holds them.

A looser count is published beside these for comparison with the paper's Pylint
figure: the measured commits where a file that lost an import starts any edge of
a cycle reported on the parent.

## Readings and bars

Both are read on the real fixes only, and only once every one of the 164 sampled
commits has a row; the harness withholds them until then.

**Detection.** `miss share = undetected real fixes / measured real fixes`. Fewer
than 20 measured real fixes: inconclusive, and the ticket is closed for lack of
commits.

| miss share | Reading | Consequence |
|---|---|---|
| at most 5% | archy reports the cycle behind a real fix | none; the figure goes in the docs |
| over 5% | archy does not report the import a real fix removes | each miss is read against the scans and given a cause; one ticket for each distinct cause that is a defect of archy, each with its commit |

Every miss is listed in the result with its commit and what was found, in either
case. With 40 real fixes the bar is two misses at most.

**Credit.** Of the creditable real fixes: `kept share`, the share that are `still`
with "edge kept". Fewer than 20 creditable: inconclusive.

| kept share | Reading | Consequence |
|---|---|---|
| at most 20% | after a real fix, archy no longer reports the import the fix removed as an edge of a cycle that can fail at import time | none |
| over 20% | after a real fix, archy still reports an import between the same two modules as such an edge | each such commit is read and given the kind of fix it was (a new import target, a second import left in place, a move that archy should have called deferred); one ticket for each kind that is a defect of archy, and the `__init__` ticket [#1263](https://github.com/hslee16/archy/issues/1263) is re-read against that table before it is worked |

`still share` and `gone share` are published beside it with no bar, for the
reason "The pilot" gives. The sizes of the cycles that hold the `still` commits
are published with them.

| labelled share | Reading |
|---|---|
| at least 10% | the deferred label of [#1191](https://github.com/hslee16/archy/issues/1191) is doing work on real fixes |
| under 10% | the label rarely applies to real fixes |

The paper's 14 of 30 and 4 of 30 are printed beside the detected share and the
gone share. They are another tool on another corpus and decide nothing.

## The pilot

The first draft of this file put the credit bar on the `still` share at 20%. A
review pointed out that in a repository whose code sits in one large cycle, the
two modules of a removed import stay in that cycle whatever the fix was, so the
bar might be out of reach before the run. It was piloted on fix commits that are
not in the sample: the next five focused fix commits past the 20-a-repository cap
in pytorch and in home-assistant, the only two repositories that reach the cap.
They have no label. Run on 2026-12-30 with the harness of this file.

| Outcome | pytorch | home-assistant |
|---|---|---|
| undetected | 1 | 0 |
| unmeasured (a file did not parse) | 0 | 1 |
| parent labelled | 1 | 0 |
| parent type checking only | 0 | 1 |
| gone | 1 | 0 |
| still, edge kept | 0 | 2 |
| still, import gone | 2 | 1 |

Six commits were creditable and five of them were `still`. On these commits pytorch's
largest cycle had 839 to 969 modules and home-assistant's had 12 to 85. A `still`
share bar of 20% would have been failed by the size of the cycles, and would have
said nothing about archy. So the `still` share carries no bar. The bar is on the
commits where the import itself is still reported as an edge: two of the six
here, which a real run can land on either side of. Ten unlabelled commits from two
repositories set no expectation beyond that.

These ten commits are not in the sample and are not counted in the result.

## Controls

For every focused fix commit, one control: the nearest older first-parent commit
of the same repository (an ancestor of the fix's parent) that meets rules 2 and 3
and the focused limit, whose message does **not** match, and that is not already
the control of a newer fix. Taking it from just before its fix keeps the two at
about the same state of the code, so the size of the repository's cycles is about
the same for both. Every focused fix commit has one: **70 controls**, each naming
its fix in the sample file (the focused commits are in 11 of the 12 repositories;
datasette's one fix commit is wide).

They are scanned and given outcomes the same way. Their detected share says how
often an ordinary deleted import was an edge of a reported cycle. It carries no
claim and moves no bar. It bounds what "detected" can mean: the report computes
whether the real fixes' detected share is at least 10 points above the controls',
and if it is not, the result must say that detection here reflects how much of
the code sits in a cycle, and not anything specific to the fixes. The controls'
`still` share is published beside the real fixes' for the same reason.

## What would be an artifact

Checked before any number is believed. The report computes the first three and
lists what it finds; the fourth is checked by hand on every `still` commit with
"edge kept".

- An outcome that is the same for every real fix of a repository with three or
  more.
- A repository where every real fix is unmeasured.
- A detected share of exactly 0 or 1 over the real fixes.
- A parent and a commit with identical cycles where the commit deleted a matched
  edge.

## What this cannot show

- A rate over all circular-import bugs: the sample is commits that say so in four
  phrases and delete an import line, in 12 repositories, three of which give 56 of
  the 94.
- That a reported cycle is the one that crashed. Several repositories have one
  cycle of more than 100 modules, and an edge inside it is "reported" whatever the
  commit was about. The controls measure how much of the detected share that is.
- That the labels are right. One reader made them, from messages and diffs.
- Anything about cycles nobody fixed.

## Which run is the result

The first complete run from one archy commit on `origin/main`, every sampled commit
with an "ok" row. A commit that errors in the harness is run again until it has
one; a refusal, a crash or a timeout of archy is a result, not an error, and is
not run again. The report's JSON is committed with the result as
`bench/cycle_fix_report.json`.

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
- **A pilot of the credit bar**, on ten fix commits outside the sample. See "The
  pilot". It is the only time `archy cycles` was run on a fix commit before this
  file.
- **Nothing from the sample.** `archy cycles` has not been run on any of the 162
  sampled commits or their parents. Two reviews of earlier drafts of this file
  changed the outcomes, the labels and the bars; neither had a scan of the sample
  to go on.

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

The newest 20 of a repository are kept. Of those, a commit that lands the change
of a newer one again (the same subject line deleting the same import lines, as a
reland after a revert does) is dropped, and no older commit takes its place:
one pytorch commit. That gives **93 fix commits in 12 repositories**
(home-assistant 20, pytorch 19, mypy 16, dagster 12, django 8, ansible 7,
sqlalchemy 3, pydantic 2, scrapy 2, numpy 2, datasette 1, mkdocs 1). The other 16
repositories have none.

**Focused and wide.** A commit that deletes many import lines would touch an edge
of some cycle by chance. A fix commit deleting **five or fewer** import lines is
**focused**: 69 of the 93. Every claim below is made on the focused commits. The
24 wide ones are scanned and their outcome counts are published, with no claim.

The ticket asked for a pilot count and a stop under 20 usable commits. The count
is 93 (69 focused, 40 of them labelled as real cycle fixes, below), taken from
commit messages and diffs alone.

The diff is read with its settings given on the command line (`--no-ext-diff
--no-textconv -M --diff-algorithm=myers --src-prefix=a/ --dst-prefix=b/ -U0`, and
`core.quotepath=false`), so a reader's git configuration cannot change which lines
count as deleted and the sample file can be rebuilt byte for byte from the pinned
clones.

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

A message that names a cycle is not proof the commit fixes one. Each focused fix
commit was read (message, diff and the parent's files, with `git` only, by a
reader that ran no import-graph tool and had not seen this file or any scan) and
given one label, by this rule:

- `cycle_fix`: in the parent there is a circular import among modules under
  `src_dir`, closed by import statements, and at least one of the commit's deleted
  import lines is itself one of the imports on that circle. What the commit does
  with the import (removes it, moves it into a function or under `if
  TYPE_CHECKING:`, changes what it imports) does not matter.
- `fix_elsewhere`: the commit fixes such a circle, but none of its deleted import
  lines is on it.
- `preventive`: no circle exists in the parent; the commit avoids one that would
  arise, including one the same commit would otherwise create.
- `python2_implicit`: the circle exists only under Python 2's implicit relative
  imports.
- `outside_scan`: the circle runs through code outside `src_dir`, or the deleted
  import names a third-party or standard-library module.
- `not_static`: the circle is closed by something that is not an import statement
  (`importlib`, `__import__`, a string name, a plugin registry).
- `not_a_cycle_fix`: anything else, such as a message about cycles in the code a
  tool analyses, or a feature commit that mentions one in passing.

**Doubt.** A reader who cannot decide between `cycle_fix` and another label
chooses `cycle_fix` and marks the label `doubt`. The labels, the doubt mark and a
sentence of reasoning for each are in `bench/cycle_fix_labels.json`: **40
`cycle_fix`** (14 in doubt), 12 `preventive`, 8 `not_a_cycle_fix`, 5
`outside_scan`, 2 `not_static`, 2 `python2_implicit`, no `fix_elsewhere`. By
repository the 40 are pytorch 13, django 5, home-assistant 5, mypy 5, ansible 4,
dagster 3, scrapy 2, mkdocs 1, pydantic 1, sqlalchemy 1.

**Which way doubt pushes each bar.** On detection it can push either way. A
doubtful commit that archy does not report is a miss that may not be one, which
counts against archy. A doubtful commit that archy does report adds a hit to the
denominator and can hide a miss among the others, which counts for archy; twelve
of the 14 are refactors of pytorch that mention a circular import in passing and
whose deleted line the reader traced onto a circle, so this is the likelier
direction. The detection bar is therefore read on the 26 commits labelled without
doubt as well (below). On credit, a doubtful commit whose import archy goes on
reporting counts as kept, against archy.

**How far to trust the labels.** These are the second set. The first was made
under a looser rule (`cycle_fix` also took a commit that "sets out to prevent" a
circle) by another reader. The two agree on 50 of the 70 commits then in the
sample: of the first set's 40 `cycle_fix`, 34 are `cycle_fix` here, 5 are
`preventive` and 1 is `outside_scan`; 7 commits the first set called
`not_a_cycle_fix` are `cycle_fix` here, all 7 in doubt. The second reader did not
see the first set. The second set is used as it stands; nothing was reconciled.
A bar that one or two commits can move is being read on labels two readers
disagree about, which is why a failed bar leads to reading each commit and not to
a claim about archy.

**Every reading below is on the 40 `cycle_fix` commits, the "real fixes".** The
other 29 focused commits, the 24 wide ones and the controls are scanned and their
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

Everything is read at the level of one import: the edge from the importing
module to the imported one. Several repositories here have one cycle of hundreds
of modules, and two modules stay in such a cycle whatever a fix does, so "are the
two modules still in a cycle" would measure the size of the cycle.

**A reported edge** of a commit is a deleted import line that is an edge of a
cycle reported on the parent, scanned with type-checking imports. An edge
matches when its file is the file the line was deleted from and the line's
number in the parent is one of the edge's `lines` (archy gives the first line of
a statement that spans several). One deleted line can be several edges (`from pkg
import a, c`), and a commit can have several deleted lines.

archy says an edge **can fail at import time** when the cycle it is in is marked
`import_time` and the edge is not marked `deferred`.

**What archy had said of a reported edge on the parent**, read from the parent
scanned without type-checking imports:

- *type checking only*: the edge is not an edge of any cycle there;
- *labelled*: it is, and archy does not say it can fail;
- otherwise archy reported it as able to fail, and the edge is **creditable**.

**What became of a creditable edge**, the first that applies. An edge is "the
same" on the commit when it runs between the same two modules in the same
direction, from any line of the importing module, also when the commit renames
that module's file:

- **gone**: it is not an edge of any cycle on the commit;
- **gone without type checking**: it is, but not when the commit is scanned
  without type-checking imports;
- **labelled**: it is, in both scans, and archy no longer says it can fail;
- **kept**: archy still reports it as able to fail.

**The outcome of a commit**, the first that applies:

1. **unmeasured**: any of the four scans did not give cycles to read. It refused,
   crashed, passed its 30-minute limit, found no module to scan, or could not
   parse a file the commit deletes an import from (archy drops the edges of such
   a file, so "no edge" would mean nothing); or `src_dir` is not in the commit.
   Dropped from every share, and counted in the report.
2. **undetected**: it has no reported edge. On a real fix this is a **miss**.
3. Otherwise the commit is **detected**. If it has a creditable edge, its outcome
   is the most changed of what became of its creditable edges, in the order
   above: one deleted import that archy stops reporting is enough for "gone",
   and a commit is **kept** only when every creditable edge is.
4. A detected commit with no creditable edge is **parent type checking only** if
   any of its reported edges was, and else **parent labelled**. archy had already
   set the import aside, so the fix is neither credited nor blamed.

The report lists every commit with its group, whether its label was given in
doubt, its outcome and each reported edge: what archy had said of it, what became of it, and the size of the cycle its
two modules are in on the commit.

A looser count is published beside these for comparison with the paper's Pylint
figure: the measured commits where a file that lost an import starts any edge of
a cycle reported on the parent.

## Readings and bars

Both are read on the real fixes only, and only once every one of the 162 sampled
commits has a row; the harness withholds them until then.

**Detection.** `miss share = undetected real fixes / measured real fixes`. Fewer
than 20 measured real fixes: inconclusive, and the ticket is closed for lack of
commits.

| miss share | Reading | Consequence |
|---|---|---|
| at most 5% | archy reports the cycle behind a real fix | none; the figure goes in the docs |
| over 5% | archy does not report the import a real fix removes | each miss is read against the scans and given a cause; one ticket for each distinct cause that is a defect of archy, each with its commit |

The same share is computed on the real fixes labelled without doubt, with no
floor of its own, and **the larger of the two shares is the one read against the
bar**, so a miss cannot hide behind doubtful commits that archy reports.

Every miss is listed in the result with its commit and what was found, in either
case. The bar is a share, and how many misses it allows depends on how many
commits are measured. Three of the 40 delete an import from a file that Python 3
cannot parse (two of ansible, one of mypy; found by parsing the parent's file,
without archy) and will be unmeasured, so at most 37 are measured: one miss is
under the bar (1 of 37 is 2.7%) and two are over it (5.4%). Of the 26 without
doubt at most 23 are measured, where one miss is 4.3% and two are 8.7%. One miss
passes and two fail, on either count. That is a strict bar on labels of the
quality described above, and it is kept: what a failure leads to is reading the
misses, which is the useful output in any case.

**Credit.** A real fix is creditable when it has a creditable edge. `kept share
= kept real fixes / creditable real fixes`. Fewer than 20 creditable:
inconclusive; the table of commits is published, nothing is claimed, and
[#1263](https://github.com/hslee16/archy/issues/1263) is worked on its own
evidence. That ending is a real possibility and is said now. In the pilot below six of
the nine measured commits were creditable. Of the 40 real fixes at most 37 are
measured, and by the labelling reader's notes at least seven of pytorch's 13
delete an import that was already inside a function, which archy had already set
aside. The count of creditable real fixes is expected near the floor of 20.

| kept share | Reading | Consequence |
|---|---|---|
| at most 20% | after a real fix, archy stops reporting the import the fix removed as one that can fail at import time | none |
| over 20% | after a real fix, archy still reports every import it removed as able to fail | each kept commit is read and given the kind of fix it was; the `__init__` ticket [#1263](https://github.com/hslee16/archy/issues/1263) is re-read against that table before it is worked |

Two kinds of kept commit are known in advance and are not defects of archy: the
import moved to another line of the module and still runs when the module is
imported (a reorder), and `from x import y` rewritten as `import x.y`, which
Python tolerates in a circle and archy does not tell apart. A kept commit of any
other kind gets a ticket.

`gone share` and `labelled share` have the same denominator, the creditable real
fixes, and are read only when the credit reading is not inconclusive.

| labelled share | Reading |
|---|---|
| at least 10% | the deferred label of [#1191](https://github.com/hslee16/archy/issues/1191) is doing work on real fixes |
| under 10% | the label rarely applies to real fixes |

The paper's 14 of 30 and 4 of 30 are printed beside the detected share and the
gone share. They are another tool on another corpus and decide nothing.

## The pilot

The first draft of this file read "are the two modules still in a cycle" and put
a 20% bar on it. A review pointed out that in a repository whose code sits in one
large cycle, the two modules of a removed import stay in that cycle whatever the
fix was. It was piloted on fix commits that are not in the sample: the next five
focused fix commits past the 20-a-repository cap in pytorch and in
home-assistant, the only two repositories that reach the cap. Five of the six
creditable commits read "still in a cycle", in cycles of 12 to 969 modules. That
is why the outcomes above are read on the import itself.

The pilot was then run again, on the same ten commits, with the harness of this
file as it now stands (2026-12-30). They have no label.

| Outcome | pytorch | home-assistant |
|---|---|---|
| unmeasured (a file did not parse) | 0 | 1 |
| undetected | 1 | 0 |
| parent labelled | 1 | 0 |
| parent type checking only | 0 | 1 |
| gone | 3 | 1 |
| gone without type checking | 0 | 1 |
| labelled | 0 | 1 |
| kept | 0 | 0 |

Six of the nine measured commits were creditable, and none of the six was kept.
On five of the six the two modules are still together in a cycle on the commit
(of 13 to 904 modules) while the import itself is gone or labelled, which is the
case the edge-level reading exists for. On these commits pytorch's largest cycle
had 839 to 969 modules and home-assistant's had 12 to 85.

What the pilot does and does not settle about the credit bar: it shows the kept
share is not pushed over 20% by the size of the cycles. It also shows no kept
commit at all, so on this evidence the bar may be an easy one to pass. It can
still be failed, by the two kinds of fix named under "Credit" and by any defect
that leaves a removed import reported, and it is left at 20%. Ten unlabelled
commits from two repositories set no expectation beyond that.

These ten commits are not in the sample and are not counted in the result.

## Controls

For every focused fix commit, one control: the nearest older first-parent commit
of the same repository (an ancestor of the fix's parent) that meets rules 2 and 3
and the focused limit, whose message does **not** match, and that is not already
the control of a newer fix. Taking it from just before its fix keeps the two at
about the same state of the code, so the size of the repository's cycles is about
the same for both. Every focused fix commit has one: **69 controls**, each naming
its fix in the sample file (the focused commits are in 11 of the 12 repositories;
datasette's one fix commit is wide).

They are scanned and given outcomes the same way. Their detected share says how
often an ordinary deleted import was an edge of a reported cycle. It carries no
claim and moves no bar. It bounds what "detected" can mean: the report computes
whether the real fixes' detected share is at least 10 points above that of the
40 controls drawn for those same fixes (the other 29 controls sit beside commits
of other kinds and are published apart), and if it is not, the result must say
that detection here reflects how much of the code sits in a cycle, and not
anything specific to the fixes. The controls' kept share is published beside the
real fixes' for the same reason.

## What would be an artifact

Checked before any number is believed. The report computes the first three and
lists what it finds; the fourth is checked by hand on every kept commit.

- An outcome that is the same for every real fix of a repository with three or
  more.
- A repository where every real fix is unmeasured.
- A detected share of exactly 0 or 1 over the real fixes.
- A parent and a commit with identical cycles where the commit deleted a matched
  edge.

## What this cannot show

- A rate over all circular-import bugs: the sample is commits that say so in four
  phrases and delete an import line, in 12 repositories, three of which give 55 of
  the 93.
- That a reported cycle is the one that crashed. Several repositories have one
  cycle of more than 100 modules, and an edge inside it is "reported" whatever the
  commit was about. The controls measure how much of the detected share that is.
- That the labels are right. Two readers disagreed on 20 of 70, and the rule's
  `cycle_fix` is a fact about the parent's imports that a reader traced by hand,
  a few imports deep.
- Anything about cycles nobody fixed.

## Which run is the result

The first complete run from one archy commit on `origin/main`, every sampled commit
with an "ok" row. A commit that errors in the harness is run again until it has
one; a refusal, a crash or a timeout of archy is a result, not an error, and is
not run again. The report's JSON is committed with the result as
`bench/cycle_fix_report.json`.

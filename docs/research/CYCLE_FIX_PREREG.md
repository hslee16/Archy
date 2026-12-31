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
of a newer one again (the same subject line deleting import lines at the same
line numbers of the same files, as a reland after a revert does) is dropped, and no older commit takes its place:
one pytorch commit. That gives **93 fix commits in 12 repositories**
(home-assistant 20, pytorch 19, mypy 16, dagster 12, django 8, ansible 7,
sqlalchemy 3, pydantic 2, scrapy 2, numpy 2, datasette 1, mkdocs 1). The other 16
repositories have none.

**Focused and wide.** A commit that deletes many import lines would touch an edge
of some cycle by chance. A fix commit deleting **five or fewer** import lines is
**focused**: 69 of the 93. Every claim below is made on the focused commits. The
24 wide ones are scanned and their outcome counts are published, with no claim.

The ticket asked for a pilot count and a stop under 20 usable commits. The count
is 93 (69 focused, 46 of them labelled as real cycle fixes, below), taken from
commit messages, diffs and the parents' files, with no scan.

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

## Labels, fixed before any scan

A message that names a cycle is not proof the commit fixes one. Each focused fix
commit has one label, by this rule:

- `cycle_fix`: in the parent, at least one of the commit's deleted import lines
  is on a circular import among modules under `src_dir`. What the commit does
  with the import (removes it, moves it into a function or under `if
  TYPE_CHECKING:`, changes what it imports) does not matter, and neither does
  whether that circle is the one the message is about.
- `fix_elsewhere`: the commit fixes such a circle, but none of its deleted import
  lines is on one.
- `preventive`: no deleted line is on a circle in the parent; the commit avoids a
  circle that would arise, including one the same commit would otherwise create.
- `python2_implicit`: the circle exists only under Python 2's implicit relative
  imports.
- `outside_scan`: the circle runs through code outside `src_dir`, or the deleted
  import names a third-party or standard-library module.
- `not_static`: the circle is closed by something that is not an import statement
  (`importlib`, `__import__`, a string name, a plugin registry).
- `not_a_cycle_fix`: anything else, such as a message about cycles in the code a
  tool analyses, or a feature commit that mentions one in passing.

**What counts as a circle.** An earlier draft of this rule left these open, and
the labels disagreed exactly where it mattered. A deleted line is on a circle
when a chain of steps leads from the module it imports back to the module it was
deleted from. A step is:

- an import statement, wherever it stands: at the top of a module, inside a
  function or a class, or under `if TYPE_CHECKING:`. archy sets some of these
  aside, and that is what the outcomes below measure, not what the label decides;
- the running of a package's `__init__` that importing one of its submodules
  causes, from the importing module to the package. A module does not step this
  way to its own package or to one above it, which is already being imported
  when the module runs. Without that exception nearly every module of a package
  would be on a circle through the package.

The chain may be of any length. A call to `importlib` or `__import__` is no step.

**How the labels were made.** By a reader, then held against a trace.

1. A reader read each commit (message, diff and the parent's files, with `git`
   only, having run no import-graph tool and seen neither this file nor any scan)
   and gave it a label, a sentence of reasoning, and a `doubt` mark where they
   could not decide between `cycle_fix` and another label; a doubtful commit is
   `cycle_fix`.
2. [`bench/cycle_fix_trace.py`](../../bench/cycle_fix_trace.py) then applied
   "what counts as a circle" to the parent of every focused commit, fix or
   control. It reads the parent's files with Python's own `ast` and never runs
   archy, so it is independent of what the study measures. Its output is
   `bench/cycle_fix_trace.json`. A parent that Python 3 cannot parse (Python 2
   sources) it cannot trace, and says so.

Of the 69 labelled commits the trace finds a deleted line on a circle in 40,
finds none in 20, and cannot say for 9. Held against the reader:

- **Six commits the reader had labelled otherwise are on a circle** (three
  `preventive`, two `not_a_cycle_fix`, one `outside_scan`). In each the reader
  was right about the message, which is about something else or says the commit
  prevents a circle, and missed a chain of three to six imports, mostly through
  an import inside a function. Under the rule they are `cycle_fix`. They are
  relabelled, **in doubt**, with the chain in their reasoning.
- One `cycle_fix` has no circle by the trace (mypy `a794ae3e`). The reader had
  already marked it in doubt, and it stays.
- Of the reader's 40 `cycle_fix` labels the trace can check 35 and confirms 34.
  One of the 34 (django `9c687928`) is closed only through a package's
  `__init__`.
- Nine commits are in parents the trace cannot parse (five `cycle_fix`, two
  `preventive`, two `python2_implicit`). The reader's label stands for them.

The labels are in `bench/cycle_fix_labels.json`: **46 `cycle_fix`** (20 in
doubt), 9 `preventive`, 6 `not_a_cycle_fix`, 4 `outside_scan`, 2 `not_static`, 2
`python2_implicit`, no `fix_elsewhere`. By repository the 46 are pytorch 14,
dagster 6, django 6, home-assistant 6, mypy 5, ansible 4, scrapy 2, mkdocs 1,
pydantic 1, sqlalchemy 1. A test holds the committed labels to the committed
trace: a commit the trace finds on a circle is `cycle_fix`, and a `cycle_fix`
for which the trace finds none is in doubt.

**Doubt.** 20 of the 46: the reader's 14 and the six relabelled commits. The
reader's 14 are pytorch 7, dagster 2, django 2, home-assistant 2 and mypy 1. In
13 of them the reader's note says a circle exists and a deleted line is on it,
and the doubt is about whether the commit is a fix at all (five are one series
of pytorch refactors); the trace finds the circle in all 13. The marks are kept
as the reader made them. One of them (home-assistant `12632052`) is over a
circle closed by a `TYPE_CHECKING` import, which the rule counts, while two
commits of the same shape carry no mark.

**Which way doubt pushes each bar.** On detection it can push either way. A
doubtful commit that archy does not report is a miss that may not be one, which
counts against archy. A doubtful commit that archy does report adds a hit to the
denominator and can hide a miss among the others, which counts for archy. The
trace finds a circle of import statements for 19 of the 20 doubtful commits, so
archy is likely to report most of them, and the second direction is the likelier
one. The detection bar is therefore read on the 26 commits labelled without
doubt as well (below). On credit, a doubtful commit whose import archy goes on
reporting counts as kept, against archy.

**How far to trust the labels.** The reader's labels are a second set. The first
was made under a looser rule (`cycle_fix` also took a commit that "sets out to
prevent" a circle) by another reader. The two agree on 50 of the 70 commits then
in the sample, and the second reader did not see the first set. Two readers who
disagree on 20 of 70 is why the rule was then written so that a script can check
it. What is left to judgement is the nine commits the trace cannot read, the two
labels that no trace decides (`not_static`, `python2_implicit`), and whether the
package step above is the right rule. A bar that one or two commits can move is
still being read on labels of that quality, which is why a failed bar leads to
reading each commit and not to a claim about archy.

One label carries `same_change_as`: it names the older commit that lands the same
change and was dropped from the sample for it. Nothing reads the field.

**Every reading below is on the 46 `cycle_fix` commits, the "real fixes".** The
other 23 focused commits, the 24 wide ones and the controls are scanned and their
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
direction, from any line of the importing module. That holds when the commit
moves the module's file and its dotted name stays (`a.py` to `a/__init__.py`); a
move that changes the name reads as gone. The reading is of the pair of modules
and not of the line, because archy gives one edge for a pair with every line that
imports it: if the deleted line was inside a function and another line imports
the same module at the top, the commit is creditable and then kept.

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
doubt, its outcome, each reported edge (what archy had said of it, what became of
it, and the size of the cycle its two modules are in on the commit) and, for an
unmeasured commit, which scan failed and what archy said. It names the archy
commit that wrote the rows.

A looser count is published beside these for comparison with the paper's Pylint
figure: the measured commits where a file that lost an import starts any edge of
a cycle reported on the parent.

## Readings and bars

Both are read on the real fixes only, and only once every one of the 162 sampled
commits has a row. Until then the harness prints the counts and withholds the two
readings and the comparison with the controls.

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
commits are measured. One of the 46 (mypy `7c820a52`) deletes an import from a
file that archy's parser reports errors in (found by parsing that one file, with
no scan), and will be unmeasured. A second (scrapy `a593af5f`) has a parent with
two copies of the package, under `scrapy/trunk` and `scrapy/branches`, a layout
archy refuses on a toy tree; it is expected to be unmeasured too, and that is a
prediction. Both are labelled without doubt. So at most 45 are measured, and at
most 25 without doubt. On 45, two misses are under the bar (4.4%) and three are
over it (6.7%). On 25, one miss is under it (4%) and two are over it (8%). The
larger share is the one read, so **the bar passes with at most two misses, of
which at most one is on a commit labelled without doubt**. That is a strict bar
on labels of the quality described above, and it is kept: what a failure leads to
is reading the misses, which is the useful output in any case.

**Two misses are likely, and are named now.** django `9c687928` and ansible
`49e17b8f` are on circles that close only through a package's `__init__` (by the
trace for the first, by the reader's note for the second, whose parent the trace
cannot parse). On a toy tree `archy cycles` does not report a circle closed that
way; that is the subject of
[#1263](https://github.com/hslee16/archy/issues/1263). Both are labelled without
doubt. If archy misses both, the share without doubt is 2 of 25 and the reading
is "does not report", with that cause. The labels are not changed to avoid it,
and the result may not present it as a surprise.

**Credit.** A real fix is creditable when it has a creditable edge. `kept share
= kept real fixes / creditable real fixes`. Fewer than 20 creditable:
inconclusive; the table of commits is published, nothing is claimed, and
[#1263](https://github.com/hslee16/archy/issues/1263) is worked on its own
evidence. That ending is a real possibility and is said now. In the pilot below
six of the nine measured commits were creditable. Of the 46 real fixes at most
45 are measured, and by the reader's notes at least seven of pytorch's 14 delete
an import that was already inside a function, which archy had already set aside.
The count of creditable real fixes may fall under the floor of 20.

| kept share | Reading | Consequence |
|---|---|---|
| at most 20% | after a real fix, archy stops reporting the import the fix removed as one that can fail at import time | none |
| over 20% | after a real fix, archy still reports every import it removed as able to fail | each kept commit is read and given the kind of fix it was; the `__init__` ticket [#1263](https://github.com/hslee16/archy/issues/1263) is re-read against that table before it is worked |

Four kinds of kept commit are known in advance:

- the import moved to another line of the module and still runs when the module
  is imported (a reorder). Not a defect of archy;
- `from x import y` rewritten as `import x.y`, which Python tolerates in a circle
  and archy does not tell apart. Not a defect of archy;
- an import line that was only edited (other names from the same module): rule 3
  of the sample counts it as deleted, and the import is still there.
  home-assistant `59ade9cf` has one. Not a defect of archy;
- the import moved into a function while a copy stays under `if TYPE_CHECKING:`.
  archy reports that pair as an edge that can fail, with or without
  type-checking imports. This is a defect, found on a toy tree while this file
  was reviewed and filed as
  [#2132](https://github.com/hslee16/archy/issues/2132); pytorch `48011be5` has
  this shape. The study measures archy as it is at the commit of the run, so
  whether #2132 is fixed by then is stated in the result.

A kept commit of any other kind gets a ticket.

`gone share` and `labelled share` have the same denominator, the creditable real
fixes, and are read only when the credit reading is not inconclusive. `gone`
here is the first outcome only; a commit that is gone only without type-checking
imports is counted apart and is in neither share.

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

For every focused fix commit, one control: the nearest first-parent commit of the
same repository at or before the fix's parent that meets rules 2 and 3 and the
focused limit, whose message does **not** match, and that is not already the
control of a newer fix. The parent itself can be the control; for five real
fixes it is. Taking it from just before its fix keeps the two at about the same
state of the code, so the size of the repository's cycles is about the same for
both. Every focused fix commit has one: **69 controls**, each naming its fix in
the sample file (the focused commits are in 11 of the 12 repositories;
datasette's one fix commit is wide).

They are scanned and given outcomes the same way. Their detected share says how
often an ordinary deleted import was an edge of a reported cycle. It carries no
claim and moves no bar. It bounds what "detected" can mean: the report computes
whether the real fixes' detected share is at least 10 points above that of the
controls drawn for those same fixes, and if it is not, the result must say that
detection here reflects how much of the code sits in a cycle, and not anything
specific to the fixes.

**Only a control that could be detected is compared.** A real fix deletes an
import of a module under `src_dir`, by its label. A control need only delete an
import line, and one that deletes only imports of other libraries can never be
an edge of a cycle; counting it would hold the controls' share down and make
the comparison pass for no reason. The trace says, for every control, how many
of its deleted lines import a module of the project. Of the 46 controls drawn
for the real fixes, **33 delete at least one and are compared**; 9 delete none
and 4 are in parents the trace cannot parse. By the trace, 14 of the 33 have a
deleted line on a circle, so the controls' share is expected well under the
fixes' and the comparison can still fail if archy reports cycles the trace does
not. All 46, the 33, and the 23 controls drawn for commits of other kinds are
each published. The controls' kept share is published beside the real fixes' for
the same reason.

## What would be an artifact

Checked before any number is believed. The report computes the first three and
lists what it finds; the fourth is checked by hand on every kept commit.

- An outcome that is the same for every real fix of a repository with three or
  more.
- A repository where every real fix is unmeasured.
- A detected share of exactly 0 or 1 over the real fixes. With at most 45
  measured, a pass with no miss is exactly 1, so this flag is expected on a clean
  result. It is cleared when the comparison with the controls holds and, for the
  first ten real fixes in the order of the sample file, the lines of the reported
  edge are checked by hand against the commit's diff.
- A parent and a commit with identical cycles where the commit deleted a matched
  edge.

## What this cannot show

- A rate over all circular-import bugs: the sample is commits that say so in four
  phrases and delete an import line, in 12 repositories, three of which give 55 of
  the 93.
- That a reported cycle is the one that crashed. Several repositories have one
  cycle of more than 100 modules, and an edge inside it is "reported" whatever the
  commit was about. The controls measure how much of the detected share that is.
- That the labels are right. Two readers disagreed on 20 of 70. The rule's
  `cycle_fix` is now a fact about the parent's imports that a script traced, by a
  rule about package `__init__` files that is one choice among several, and for
  nine commits it is still what one reader traced by hand.
- That a real fix was meant as one. Six of the 46 are commits about something
  else whose deleted import happens to be on a circle.
- Anything about cycles nobody fixed.

## Which run is the result

The first complete run from one archy commit on `origin/main`, every sampled commit
with an "ok" row. A commit that errors in the harness is run again until it has
one; a refusal, a crash or a timeout of archy is a result, not an error, and is
not run again. The report's JSON is committed with the result as
`bench/cycle_fix_report.json`.

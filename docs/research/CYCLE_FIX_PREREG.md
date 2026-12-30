# Pre-registration: does `archy cycles` report a circular import before its fix, and stop after?

Ticket: [#1262](https://github.com/hslee16/archy/issues/1262), part of the epic
[#1190](https://github.com/hslee16/archy/issues/1190). Written 2026-12-30.

## Why this file exists first

`archy cycles` is a gate: a new cycle fails `--strict` and the ratchet. Two things
about it have never been measured on real fixes. Whether the cycle behind a real
circular-import fix is one archy reported, and whether archy stops reporting it as
an import-time cycle once the fix is in. This file fixes the sample, the rule for
"reported" and the bars before `archy cycles` is run on any commit of the sample.

The harness is [`bench/cycle_fix.py`](../../bench/cycle_fix.py) and the sample is
[`bench/cycle_fix_sample.json`](../../bench/cycle_fix_sample.json), both merged with
this file. No agent time is spent.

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
  plumbing check, chosen because they were not fix commits. One deleted an import
  that was an edge of a reported cycle of 163 modules; two did not. That is what
  showed an ordinary deleted import can be "reported" by chance, and it is why the
  design has control commits. All three are now among django's seven controls, so
  three of the 70 control outcomes were seen before the bars were set. The control
  commits carry no claim (see "Controls").
- **Nothing from the fix commits.** `archy cycles` has not been run on any of the
  94 fix commits or their parents.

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
is 94 (70 focused), taken from commit messages and diffs alone.

### What the sample rule misses, by construction

- A fix that deletes no import line (it moves code, or edits one name inside a
  parenthesised import) is not sampled.
- A fix whose message does not use one of the four phrases is not sampled.
- A message can name a cycle without the commit fixing one in `src_dir` (mypy's
  messages are often about cycles in the code mypy checks). Those commits are in
  the sample and are dealt with by the hand classification below.
- The sample holds only cycles somebody fixed. Nothing here says how many reported
  cycles are harmless.

## What is run

For each sampled commit, on its parent and on the commit itself, in a detached
worktree: `archy cycles <src_dir> --format json`, and the same with
`--exclude-type-checking`. Four scans a commit. archy is a clean checkout of one
commit on `origin/main`; the harness refuses anything else and stops if a row was
written by another archy.

## Outcomes

One per commit, the first that applies:

1. **unmeasured**: any of the four scans refused or crashed, or `src_dir` is not in
   the commit. Dropped from every share, and counted in the report.
2. **undetected**: no deleted import line is an edge of a cycle reported on the
   parent. An edge matches when its file is the file the line was deleted from
   and the line's number in the parent is one of the edge's `lines`.
3. Otherwise the commit is **detected**, and the modules at the two ends of each
   matched edge are followed into the commit:
   - **gone**: no cycle reported on the commit holds both modules of any matched
     edge.
   - **gone without type checking**: not gone, but gone under
     `--exclude-type-checking`.
   - **labelled**: for every matched edge whose two modules are still in one
     cycle, that cycle is marked `import_time: false`, or the edge is still there
     and marked `deferred`.
   - **still**: anything else. The cycle is reported after the fix as one that can
     fail at import time.

A looser count is published beside these for comparison with the paper's Pylint
figure: the commits where a file that lost an import starts any edge of a cycle
reported on the parent.

## Hand classification of undetected commits

Every undetected focused commit is read (message and diff) and given one cause:

- `not_a_cycle_fix`: the commit does not fix a circular import among the scanned
  modules.
- `outside_scan`: the cycle runs through code outside `src_dir`.
- `not_static`: the cycle is closed by something that is not an import statement
  (`importlib`, `__import__`, a string name).
- `archy_miss`: a circular import among scanned modules, closed by import
  statements, that archy did not report through the deleted line.

The table of commits and causes is published in the result. The detection reading
is withheld until every one has a cause. When in doubt between `archy_miss` and
another cause, the commit is an `archy_miss`.

## Readings and bars

Both are read on focused commits only.

**Minimum sample.** Fewer than 20 measured focused commits: no reading, and the
ticket is closed for lack of commits. Fewer than 20 detected: no credit reading.

**Detection.** `miss share = archy_miss / (detected + archy_miss)`.

| miss share | Reading | Consequence |
|---|---|---|
| at most 5% | archy reports the cycle behind a real fix | none; the figure goes in the docs |
| over 5% | archy misses real circular imports | one ticket for each distinct cause, each with its commit |

Every `archy_miss` gets a ticket in either case.

**Credit.** Of the detected commits: `still share` and `labelled share`.

| still share | Reading | Consequence |
|---|---|---|
| at most 20% | a real fix is credited: its cycle is gone, or marked as unable to fail at import time | none |
| over 20% | archy keeps reporting a fixed cycle as an import-time one | the `still` commits are classified by the kind of fix, and the `__init__` ticket [#1263](https://github.com/hslee16/archy/issues/1263) is re-read against that table before it is worked |

| labelled share | Reading |
|---|---|
| at least 10% | the deferred label of [#1191](https://github.com/hslee16/archy/issues/1191) is doing work on real fixes |
| under 10% | the label rarely applies to real fixes |

The paper's 14 of 30 and 4 of 30 are printed beside the detected share and the
gone share. They are another tool on another corpus and decide nothing.

## Controls

For every focused fix commit, one commit of the same repository is taken that
meets rules 2 and 3 and the focused limit but whose message does **not** match:
newest first. Every repository has enough, so there are **70 controls** for the 70
focused fix commits, repository by repository (the focused commits are in 11 of
the 12 repositories; datasette's one fix commit is wide).

They are scanned and given outcomes the same way. Their detected share says how
often an ordinary deleted import was an edge of a reported cycle. It carries no
claim and moves no bar. It bounds what "detected" can mean: if the fix commits'
detected share is less than 10 points above the controls', the result must say
that detection here reflects how much of the code sits in a cycle, and not
anything specific to the fixes.

## What would be an artifact

Checked before any number is believed:

- An outcome that is the same for every commit of a repository.
- A parent and a commit with identical cycles where the commit deleted a matched
  edge.
- A repository where every scan is unmeasured.
- A detected share of exactly 0 or 1 overall.

## What this cannot show

- A rate over all circular-import bugs: the sample is commits that say so in four
  phrases and delete an import line, in 12 repositories, three of which give 56 of
  the 94.
- That a reported cycle is the one that crashed. Several repositories have one
  cycle of more than 100 modules, and an edge inside it is "reported" whatever the
  commit was about. The controls measure how much of the detected share that is.
- Anything about cycles nobody fixed.

## Which run is the result

The first complete run from one archy commit on `origin/main`, every sampled commit
with an "ok" row. A commit that errors is run again until it has one; a refusal or
a crash of archy is a result, not an error. The report's JSON is committed with
the result as `bench/cycle_fix_report.json`.

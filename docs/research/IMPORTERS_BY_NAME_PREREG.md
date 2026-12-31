# Pre-registration: does a list of a name's importers say what breaks when the name moves? (#1722)

**Status: pre-registered, and since run: see
[`IMPORTERS_BY_NAME_RESULT.md`](IMPORTERS_BY_NAME_RESULT.md).** Nothing below is changed to
fit the result.

## Why this file exists first

[#1722](https://github.com/hslee16/archy/issues/1722) proposes a new fact for an
agent that is about to move a function or class: every place that reaches the
name, so that the places to update are known before the move and not found one
type error at a time afterwards. The ticket sets the check that must pass before
anything is built: perform real moves, run the type checker and the tests, and
at least 95% of the broken places must have been listed; and kill the idea if it
does not beat plain `grep` on the same moves.

This file fixes how that check is run and read, before it is run. The lister
that is scored here is a prototype under `bench/`. Nothing is added to archy by
this study, whatever it finds.

## What is measured

**A name** is a function, a class or a plainly assigned name at the top level
of one of archy's own modules (`src/archy/`).

**Taking a name away.** The name's definition is renamed in place
(`def render_header(` becomes `def render_header__moved(`), and nothing else is
changed. To every other piece of code this is what a move looks like: the
module no longer has the name. It is cheaper than a real move, which would also
need a new module that imports whatever the definition uses, and it breaks the
same places, including the uses inside the module that a move would have to
give an import.

**What broke**, found in a checkout of archy that is used for nothing else:

- every line the type checker (`ty check`) reports, the checkout being clean
  for the checker before the name is taken away;
- for every failure or error of the whole test suite whose own exception says
  that the name itself is missing (an `ImportError`, `AttributeError` or
  `NameError` whose line reads `cannot import name 'X'`, `has no attribute 'X'`,
  `does not have the attribute 'X'` or `name 'X' is not defined`), the last
  frame of its traceback that is a file of the checkout.

A test that fails for another reason is collateral: it used something that
could not be imported, or it ran `archy` as a command and saw it exit 1, or it
compared a value that quotes another process's `cannot import name 'X'` and
failed with an `AssertionError`. The last kind was found in a pilot run, where
the phrase anywhere in the failure's text counted: one name got five places
"only the tests saw", none of them a use of the name. Its
own lines are not places a mover has to edit, so it gives no broken place. The
count of such failures is kept for every name.

**The unit is a statement.** A broken line, a listed place and a `grep` hit are
each turned into the first line of the narrowest statement that holds them (a
decorated definition starts at its first decorator), so that a patch target on
the third line of a call and the traceback that names the call's first line are
the same place.

**Two listers are scored on the same broken places:**

- **The prototype** ([`bench/importers_lister.py`](../../bench/importers_lister.py))
  reads the text of every tracked Python file and gives, for a module and a
  name: `from` imports of the name from that module (relative ones resolved);
  uses of the name as an attribute of the module, however the module was bound
  (`import pkg.mod`, `import pkg.mod as m`, `from pkg import mod`,
  `importlib.import_module("pkg.mod")`); uses of the name inside the module
  itself; strings that are the name's dotted path (`"pkg.mod.name"`, a patch
  target); and calls given the module and the name as a string
  (`setattr(mod, "name", ...)`). Each place is marked **certain** (imports,
  attributes, uses in the module), **likely** (the strings above, and the bare
  name as a string in the module itself, as in `__all__`) or **possible** (the
  bare name as a string in a file that imports the module). **The bars are read
  on the certain and the likely places.** The possible ones are counted apart.
- **`grep`**: every statement with a line that has the name as a word, in the
  same files. This is what an agent has today.

Neither lister is given the definition itself, and it is not a broken place:
the harness drops the definition's statement from what the checker and the
tests report.

## The sample

The pool is every such name of `src/archy/` at one commit that some other
tracked Python file has as a word: a name nobody else mentions breaks nothing
and says nothing about either lister. Names given more than once at the top of
their module, and dunder names, are left out. From the pool, 35 names are drawn
with a fixed seed: the first 30 are the study's and the last 5 are the pilot's.
The draw, with the commit it was made at, is
[`bench/importers_by_name_sample.json`](../../bench/importers_by_name_sample.json).

The pool is not limited to names the prototype can find, or to names that break
something: that would choose the sample by the answer.

## Readings and bars

Both are read on the places pooled over the 30 names, and only once every name
has a row; the harness gives nothing but the count of rows until then.

**Recall.** `broken places the prototype lists as certain or likely / broken places`,
taken twice: over every broken place, and over the broken places outside the
module that defines the name. **The bar is read on the smaller of the two.** A
use inside the defining module is found by matching the name, as `grep` finds
it, and a move repairs all of them with one import; in the pilot 13 of the 29
listed places were of that kind, and 43 of the 119 the prototype lists for the
study names are. They must not carry a list that misses importers. Both shares
are published. The comparisons are made on the counts, not on rounded shares.

| Recall | Reading | Consequence |
|---|---|---|
| 95% or more | the list says what breaks | the next reading decides |
| under 95% | it misses places a mover has to edit | #1722 is not built as specified. Every missed place is read and given its kind; if one kind accounts for the misses and can be listed, the ticket is rewritten around it and this check is run again on new names, and otherwise the ticket is closed |

**Against `grep`.** The prototype **beats `grep`** when both of these hold:

1. its recall is no more than 2 points under `grep`'s recall, both taken over
   every broken place (the smaller of the two shares above is the recall bar's
   alone);
2. it lists at most half as many places as `grep` does.

| Against `grep` | Reading | Consequence |
|---|---|---|
| beats | the list is worth having beside `grep` | with recall at the bar, #1722 may be built, wired to CLI text, CLI JSON and MCP together |
| does not | `grep` already does this | #1722 is closed, with this result |

**The second condition is already decided, and this is said before the run.**
The listers read the files as they are, so their counts for the 30 study names
are known without taking any name away: the prototype lists 119 places
(119 certain, none likely, 21 more as possible) and `grep` lists 1,204, which
is 10%. Two names (`mcp` and `_write`) give 762 of `grep`'s places; without
them it is 117 against 442, 26%. So "at most half" cannot fail, and of this
reading only the first condition is open. **What the run can decide is recall.
It is a test that can kill #1722 and cannot by itself approve it.**

Both bars must pass for the feature to be built. Recall alone is not enough,
because a list as long as `grep`'s would pass it; brevity alone is not enough,
because a short list that misses places sends an agent away sure of something
false.

**Beyond the type checker.** A mover who has `ty` can rename the definition and
read the checker's errors, which is how most of the broken places here are found
in the first place. What a list adds for that mover is the places the checker
does not report: a patch target given as a string, a `getattr` by name. So a
third figure is read on the broken places that only the tests saw:
`those the prototype lists as certain or likely / those places`.

| Places only the tests saw | Reading | Consequence |
|---|---|---|
| fewer than 10 | not shown | the result says the list has not been shown to add anything to the type checker. The two bars above then decide nothing by themselves: whether to build is the owner's decision, made on that sentence |
| 10 or more, 95% or more listed | the list adds to the checker | with both bars above passed, #1722 may be built |
| 10 or more, under 95% listed | it misses what the checker misses | #1722 is not built as specified; the missed places are read as under Recall |

The pilot below is why this reading exists: in it the tests saw no place the
checker had not.

This reading cannot come out in the prototype's favour either, and that too is
said before the run. The kinds the checker cannot see are strings, and the
prototype lists no string place for any of the 30 study names (none likely). If
the tests find 10 such places, the prototype will have listed few of them. So
the reading will be "not shown" or "misses", and with "not shown" the decision
to build goes to the owner, on a result that says the list is shorter than
`grep`'s, and has not been shown to tell a mover with a type checker anything
the checker does not.

A place the prototype lists that did not break is not counted against it
beyond the second condition. Some of them are real references that neither the
checker nor a test reaches, so "listed and not broken" is an upper bound on its
false places and is reported as that.

## What is run

For each name, in a checkout of archy at the sample's commit that is used for
nothing else, with its own environment:

1. the checkout is refused if any tracked file differs or any file is there
   that git neither tracks nor ignores;
2. both listers are run on the files as they are;
3. the definition is renamed;
4. `ty check` and the whole test suite are run, the suite with
   `--continue-on-collection-errors`: without it pytest runs no test at all once
   one test file fails to import, and a name imported at the top of a module
   would hide every other use from the tests;
5. the checkout is put back, and `__pycache__` under `src/` is removed.

Before the first name the checker and the suite are run on the checkout as it
is, and the run is refused unless both are clean. One ledger row is written for
each name; a name that errors in the harness is run again (a stalled suite is
killed after an hour, with everything under it, and a type checker that exits
with anything but "no errors" or "errors" is an error of the harness and never
"nothing broke"). Every row carries the checkout's commit and a hash of the
harness and the prototype; a run stops if either changes, and the report gives
no reading for rows that do not all carry the same pair.

**A name the harness cannot measure.** A name that still has an error row after
three runs of the run stage (a type checker that crashes on the renamed file, a
suite that hangs for the hour) is given up: it is named in the result with its
last error, and is in no number. The report stage refuses to give up a name
the ledger does not show three errors for. With more than three such names
nothing is read: the report says `withheld` and gives no line.

**A test run that did not run to its end is an error, not a row.** pytest's
exit code is read. 0 and 1 with a whole report are a run. Any other code (a
suite killed by the system, an interrupt inside a test, an internal error), or
a run with no report where the code promises one, is an error of the harness:
the name gets an error row and is tried again, so a part of a run is never
read as the whole.

**A name whose rename stops the suite from starting.** pytest exits 4 and
writes no report when `tests/conftest.py` cannot be imported. Such a name is
named in the result (`tests_aborted`) and is in no number: what the tests
would have said of it is not known, and its type-checker places alone would be
a different measure from the other names'. Three of the 30 study names are
known to be of this kind before the run, found by importing `tests.conftest`
after each rename in a copy of the sample's commit:
`layers_models:ENTRYPOINTS_SOURCE`, `smell_thresholds:HealthRules` and
`smell_thresholds:SMELL_BUMPY`. None of the pilot's five is, so the pilot did
not show it. The readings are therefore over at most 27 names, and they leave
out three of the most widely imported ones; which way that moves recall is
not known. With more than three such names nothing is read. This cap is apart
from the cap on names given up, so at most 6 of the 30 can be out, and the
floor on broken places and names still has to be met by the rest.

## The pilot

Run on the five pilot names, which are not in the study, at the sample's commit,
before the bars above were fixed. It was run three times, because the first two
runs each found a fault in the harness. The rows of those runs were thrown away,
and the table is the third run's.

1. **Frames of a failed collection were not read.** When a renamed name is
   imported at the top of a module, the tests that import that module fail while
   they are collected, and pytest prints those frames in a form of its own
   (`path:line: in <module>`) whatever `--tb` says. The harness read only
   Python's own form, so it placed none of the 219 failures that named the
   missing name for one pilot name, 74 of 74 for a second and 2 of 3 for a
   third. `_deepest` now reads both forms.
2. **pytest ran no test after a collection error, and a quoted error counted
   as a use.** Found in review and in the run that followed. Without
   `--continue-on-collection-errors` one test file that fails to import ends
   the session, so no other use was ever reached. With it, one name got five
   places "only the tests saw" that were no use of the name: tests that run
   `archy` in another process and compare a value quoting that process's
   `cannot import name`. A failure is now about the name only when its own
   exception says so.

| Name | Broken places | Only the tests saw | Listed (certain or likely) | `grep` | Tests failed | Of those, about the name |
|---|---|---|---|---|---|---|
| `graph_namespace:NamespaceGap` | 7 | 0 | 7 | 17 | 293 | 229 |
| `cli_git:hotspots` | 0 | 0 | 0 | 115 | 55 | 0 |
| `mcp_runs_check:archy_check` | 1 | 0 | 1 | 75 | 94 | 82 |
| `install.base:FileAction` | 21 | 0 | 21 | 59 | 28 | 3 |
| `conventions_families:_base_families` | 0 | 0 | 0 | 2 | 0 | 0 |

Pooled: the prototype listed 29 of 29 broken places and 29 places in all;
`grep` listed 29 of 29 and 268 in all, so the prototype's list was 11% of
`grep`'s. No failure was left unplaced. The broken places are the same 29 the
second run found: running every test file changed how many tests failed and not
what broke. Five names took 100 minutes at the lowest priority on a machine
busy with other work, one whole suite run a name, so the 30 study names are
about ten hours on that machine and about three on an idle one.

What the pilot changed and what it settled:

- **The bars are kept as drafted**: 95% recall, within 2 points of `grep`, at
  most half of `grep`'s places. `grep`'s recall was 100% in the pilot, so the
  first condition against `grep` asks for 98% there. The half was 19% on the
  three names where something broke, and for the study names it is already
  known (see "Against `grep`" above): that condition cannot fail.
- **A floor.** Fewer than 50 broken places over the 30 names, or fewer than 10
  names where something broke: inconclusive, the table is published and nothing
  is claimed. The pilot's rate (29 places and 3 names of 5) would give about
  170 places and 18 names.
- **The tests added nothing to the checker in the pilot.** Every broken place
  was one the type checker reported. Part of that is a limit of the method: a
  name imported at the top of a module stops the tests at their first import, so
  a patch target further on is never reached while the import is broken. The
  third reading above was added for this, with a floor of its own.
- **A name that fails tests with no place to show.** Renaming the function
  `hotspots` fails 55 tests and neither the checker nor a failure names it: the
  CLI takes the command's name from the function's. The report now names such a
  name (`failed_with_no_place`). It counts as a name where nothing broke, which
  favours neither lister in recall and favours the prototype in the count
  against `grep`; the second reading is given without those names for that
  reason.

## What would be an artifact

Checked before any number is believed:

- **Recall of exactly 1.0.** The broken places would then all be of kinds the
  prototype was written for. Read the kinds: if every broken place is a `from`
  import, the sample has not tested the strings, and the result says so.
- **No place that only the tests saw.** The strings (patch targets) are the
  part the type checker cannot see. If the 30 names give none, the test half of
  the truth was never exercised and the recall is a recall on imports.
- **A name whose test run left no report** (the suite could not start, for
  example because `conftest.py` imports the name). What the tests would have
  said is not known, so the name is named and is in no number.
- **Failures about the name with no frame in the checkout** (`unplaced`). Each
  is a broken place that could not be located; they are counted for each name,
  and more than a handful means the recall is over an incomplete truth.
- **Names whose tests failed with no place to show.** They are named. More than
  a fifth of the names means the truth here misses a kind of use, and the result
  says which.
- **Names where nothing broke.** They add nothing to recall and add to `grep`'s
  count, which favours the prototype in the second reading. Their count is
  given, and the second reading is also given without them.
- **A listed place that did not break, read by hand for 20 of them**, to see
  whether "did not break" means "not a reference" or "a reference nothing
  exercises".

## What the prototype is known to get wrong

Found by reading it and by a review, before the run. None was repaired first:
the prototype is the thing under test, and the run counts what these cost.

Uses it does not list:

- the name inside a string annotation (`"list[name]"`);
- the name reached through the package (`import pkg`, then `pkg.mod.name`);
- the module bound by an assignment (`m = pkg.mod`, then `m.name`);
- a star import (`from pkg.mod import *`);
- a patch target built by an f-string;
- `sys.modules["pkg.mod"].name` and `__import__("pkg.mod")`.

Places it marks certain that are not uses of the name: a parameter or a local of
the same name inside the defining module, and an alias of the module that a
later assignment has replaced.

## What the comparison is against

- **`grep` here is the bare word.** An agent would search for
  `import name` or `mod.name` and read fewer lines than these counts. The
  1,204 is what a search with no thought returns, and a list a tenth as long is
  no surprise.
- **`grep`'s unit is uneven.** A name such as `mcp` or `_write` is a common
  word and gives hundreds of statements; the pooled count is mostly those two.
- **The tests' half of the truth is thin.** In the pilot the failures that
  named the missing name gave about one place a name, each already reported by
  the checker. Recall here is, in practice, recall against `ty`.

## What this cannot show

- **A place can be the wrong line when an error is re-raised.** After
  `raise RuntimeError(...) from exc` on a `NameError`, the failure is about the
  name and the last frame is the `raise`, not the use. A hand-built message
  that puts `NameError: ...` at the start of a line is counted the same way.
  Either gives a broken place neither lister lists, so it counts against both
  on recall. No such `raise` was found in `src/archy` or in the tests.
- **A use the code swallows is not seen.** An error caught by the CLI runner,
  turned into a tool error, or raised in another process and compared as text
  gives no place. That undercounts the places only the tests saw.

- Anything about a codebase other than archy. These are archy's own modules and
  archy's own tests, which patch by string more than most. The feature would be
  claimed, if at all, as checked on archy.
- That an agent given the list makes a move with fewer failures. No agent is in
  this study.
- Places outside Python files: documentation, `pyproject.toml` entry points,
  workflow files. Neither lister is run on them and neither the checker nor
  the tests report them.
- References through a re-export. When `b` imports the name from `a` and `c`
  imports it from `b`, only `b` breaks at first; `c` is correct once `b` is
  repaired, and is no broken place here.
- Uses the tests reach only after an import that is itself broken. A test file
  that cannot be imported runs none of its tests, so the tests' half of the
  truth is thin for a name that many modules import at the top: the files that
  still import are the only ones that can reach a patch target.
- That renaming a definition breaks exactly what moving it would. A move also
  needs the new module to import what the definition uses, which is the
  mover's work and not an importer's.

## Which run is the result

The first complete run of the 30 study names at the sample's commit, every name
with an "ok" row written by one harness, or given up under the rule above. The pilot's rows are the pilot's only: they are
not pooled with the study's. The report's JSON is committed with the result as
`bench/importers_by_name_report.json`.

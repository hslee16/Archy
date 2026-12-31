# Pre-registration: does `archy check` agree with human labels on documented dependency rules?

Ticket: [#1265](https://github.com/hslee16/archy/issues/1265), part of the epic
[#1266](https://github.com/hslee16/archy/issues/1266). Written 2026-12-30.

## Why this file exists first

`archy check` says whether a project keeps its layer rules. Nothing outside this
repository has ever said whether its answer is right. This file fixes the rules,
the way each one is turned into an `archy.yaml`, and the bars, before `archy
check` is run on any of the labelled rules.

The harness is [`bench/check_labels.py`](../../bench/check_labels.py), the rule
list is [`bench/check_labels_rules.json`](../../bench/check_labels_rules.json) and
the translator's brief is
[`bench/check_labels_translator.md`](../../bench/check_labels_translator.md), all
merged with this file. No agent time is spent on the checks; one agent session
makes the translations.

## What is known already

- **The paper.** Ghimire and Damian, "Does the Agent's Map Match the Territory?"
  (arXiv 2611.29916) took 184 checkable dependency rules from the agent context
  files of 115 projects and had humans review two samples: 51 rules its own
  import checker flagged as broken when written, and 40 it passed. 18 of the 51
  were not confirmed (15 `FALSE_MAPPING`, 2 `FALSE_RESOLUTION`, 1 `UNCLEAR`),
  and 5 of the 40 it passed hid a break.
- **How the labels were made** (the package's `manual_review/README.md`). Two
  LLM labellers proposed a label for every item, the first author checked the
  evidence in the repository and set the final label, and an external reviewer
  then verified it with that label in view. The notes beside each row of a sheet
  are the two LLM labellers' reasons. So "human label" here means a label one
  person set and a second confirmed, on rules a checker had already sorted.
- **The package.** `github.com/bachan48/github-context-mining` at
  `04b8605826f667b687e7019bc4d5324340313c15`. The harness clones it and refuses
  any other commit or an edited copy. Nothing of it is copied here except the
  rule sentences, their repositories and their commits.
- **The count** (step 0 of the ticket, posted there on 2026-12-30): 29 reviewed
  rules belong to Python projects, in 20 repositories.
- **What the author of this file has seen.** The two review sheets, with their
  labels, for all 29 rules; the codebook; the rule sentences; and the package's
  own structured form of each rule. No code of any of the 20 repositories, and
  no `archy check` output for any of them. So the author does not translate the
  rules: see "Translation".
- **A pilot**, on six rules of three other repositories that nobody reviewed.
  See "The pilot". It is the only time `archy check` was run on a rule of the
  package before this file.

## The rules and their labels

| Label | Rules | What it says about the code |
|---|---|---|
| `CONFIRMED_BROKEN` (sheet R3) | 15 | broken at the commit the rule was written |
| `MISSED_VIOLATION` (sheet R4) | 2 | broken at the snapshot; the paper's checker missed it |
| `HOLDS` (sheet R4) | 7 | holds at the snapshot |
| `FALSE_MAPPING` (sheet R3) | 5 | the imports the paper's checker flagged are not breaks; nobody checked whether anything else is |

So **24 rules carry a label about the code**: 17 broken and 7 held. They are the
"judged" rules, and every reading is on them. The 5 `FALSE_MAPPING` rules are
translated and checked like the others and listed with archy's verdict, with no
agreement claimed either way.

Each rule is read at the commit its label was made at: the commit the rule was
written at for sheet R3, the snapshot commit for sheet R4. Both are in the
package and in the rule list.

**The rule list says nothing that stands for a label.** The sheet a rule is on
predicts its label for 22 of the 24 judged rules, so the list has no sheet, a
rule's id is a hash of its repository, file, sentence and part, and the list is
in the order of those ids. A test holds the committed list to that. One trace of
the sheet is left: a rule of sheet R3 is read at the commit that wrote it and a
rule of sheet R4 at a later snapshot. For most repositories only the history
could show which is which, the clones hold one commit each, and the brief
forbids `git` in them. Two repositories (PgQueuer and sqlfluff, 5 rules between
them) have rules at two commits, so their two trees could be told apart by a
version file or a changelog without `git`. The brief forbids comparing two
checkouts of one repository, and the transcript is searched for it (below).

One sentence (hopsworks-api) states three rules and the package reviewed it as
three rows. Those rows carry `part`, the path the row is about. It is the only
structured field of the package that the translator sees. A sentence the package
split over several rows of which only one was reviewed has no `part`, and its
label is about that row's subject only; a disagreement on it has a cause of its
own below.

**The 24 are not 24 independent units.** Five are rules of one repository at
one commit (pwndbg) and three are the parts of the one hopsworks sentence: 8 of
the 17 rules labelled broken come from two commits, and one way of writing a
layer can move both figures by 5 of 24. Both figures are therefore also given by
repository.

The package's codebook binds what counts as a break, and so binds the
translation and the reading of a disagreement. None of these breaks a rule:
tests, examples, demo folders, scripts (maintenance scripts included) and
vendored code; an import used only for types (`TYPE_CHECKING`); and dynamic
loading (`import_module`, a plugin loaded at run time, a subprocess).

## Translation

The label of a rule depends on what the sentence was taken to mean, so whoever
writes the `archy.yaml` could steer the result. The translation is therefore made
by a reader that has not seen the labels, under a brief that is fixed here:
[`bench/check_labels_translator.md`](../../bench/check_labels_translator.md).

- **Who.** One fresh agent session. It is given the rule list (no labels, no
  sheet, no structured fields but `part`), the repositories at their commits,
  archy's `docs/CONFIGURATION.md` and the brief. It may not open the package, the
  paper, this file, the harness or its tests, or run `archy check` or `archy
  contracts` on anything, or `git` in a repository, or search a repository for
  imports that would break a rule.
- **What it returns.** For each rule either an `archy.yaml`, the directory to
  scan and a canary, or "inexpressible" with one of three shapes:
  `external_submodule` (a rule about one part of a third-party library, which
  archy cannot name because it knows only the library's top-level name),
  `imported_name` (a rule about which name is imported), or `other`. A sentence
  of which only a part can be written is inexpressible: a rule that checks half
  of a sentence would hold while the other half is broken.
- **What a configuration may hold.** `layers:`, `forbid:` and `exclude:`. The
  harness refuses a translation with any other key, because a key such as
  `min_layers_present:` can fail a check with no violation, which would read as
  a rule that holds. It adds `max_modules: 0` to every configuration itself, so
  that the size of a project is not a verdict.
- **Canary.** A translated rule that cannot fire reads exactly like a rule the
  project keeps. For each one the harness adds a file with one deliberately
  violating import, requires `archy check` to report a violation **in that
  file**, and removes the file and any directory it made for it. A rule whose
  canary is not reported is **dead**. The canary shows that one pair of the
  rule's layers is live; a rule with several can still have one misspelled, so
  the row also keeps the layers that matched no module and the count of files
  that did not parse, and the report names a verdict made with either.
- **One retry, on a draft.** Before anything is committed, the translator's
  answers are a draft file outside the repository's tracked files. `run --draft
  FILE` checks it and `canary --draft FILE` prints, for each rule, only `fired`,
  `dead`, or `unmeasured` with archy's refusal line. That is all the translator
  and the operator see before the translations are frozen: a draft's rows go to
  a ledger of their own (`drafts.jsonl`) and keep that line and nothing `archy
  check` found in a project. The translator may revise a dead or unmeasured rule
  once, and the draft is run once more. The draft ledger keeps every draft of
  every rule, and the report lists each rule whose draft changed with what was
  told of each draft in order (`revised`), so a rule revised after its canary
  fired, or revised twice, is visible in the result and is named there as a
  departure from this file. A draft is the same draft whatever its `notes` say.
  A draft row is tied to no archy, so the second draft run is not stopped by a
  change of archy since the first.
- **Frozen before the run.** The last draft is committed as
  `bench/check_labels_translations.json` in its own pull request, after this
  file is merged. It is committed once and not changed afterwards, and the
  report says where that was not kept (`frozen`): each rule whose committed
  translation is not its last draft, and each rule the result's ledger holds
  under more than one translation. The result is
  measured from that committed file only, by an archy that is a clean commit on
  `origin/main`, into a ledger that no draft writes to; so no row of the result
  can exist before the translations are merged, and the `report` stage has
  nothing to read until then. Every row carries a hash of the translation it was
  made from, a row of another translation is not read, and the report lists the
  hashes with the package's commit and archy's. A translation that the result
  shows to be unfaithful to its sentence is said to be so, and stays in the
  numbers.

The translator cannot exclude test files that sit beside the code (`test_*.py`
in a package directory), because `exclude:` takes directory names, and cannot
exempt imports under `if TYPE_CHECKING:`. A break that is only of such a kind is
a known source of disagreement and is classified as one below.

## What is run

For each rule, in a clone of its repository at its commit:
`archy check <scan> --config <translated archy.yaml> --format json`, once on the
project as it is and then once with the canary file added. The configuration is
kept outside the clone, and a clone with anything left in it (a file its own
`.gitignore` hides included) is refused. archy is a clean checkout of one commit
on `origin/main`; the harness refuses anything else and stops if a row was
written by another archy. A report whose rows come from more than one archy
gives counts only. A draft may be run from any checkout, since it is not the
result.

**archy's verdict on a rule**, the first that applies:

1. **inexpressible**: the translator gave no `archy.yaml`.
2. **unmeasured**: `archy check` gave no verdict on the project, or none with the
   canary in place. It refused (exit 2), crashed (also an exit 1 that prints no
   verdict), passed its 30-minute limit, or failed with no layer violation.
   Listed with archy's reason. A repository or commit that can no longer be
   fetched is unmeasured too, once the run has been repeated on another day and
   is then told to give up on it.
3. **dead**: no violation was reported in the canary file.
4. **broken**: `archy check` lists at least one violation.
5. **holds**: it lists none.

A rule with verdict broken or holds is **covered**.

## Readings and bars

Both are read only once every one of the 29 rules has a row; the harness
withholds them until then. For the reviewed rules the `report` stage refuses to
run unless the committed list is the one the package gives and every rule on it
has a label, so the shares below are out of 24 and nothing else.

**Coverage.** `covered judged rules / 24`. The five `FALSE_MAPPING` rules are
outside it because the figure below is read only on rules with a label to
compare; they are translated and listed all the same.

| Coverage | Reading | Consequence |
|---|---|---|
| 75% or more (18 of 24) | archy can check documented Python dependency rules of this kind | none |
| under 75% | it cannot check enough of them | the uncovered rules are given by cause. Every shape of inexpressible rule that occurs twice or more gets a ticket saying what would have to be expressible, with its rules, and the documentation of `check` says which kinds of documented rule it cannot state, with this count. Dead and unmeasured rules are not the rule language's fault and are listed apart, each with its reason |

**Agreement.** `covered judged rules whose verdict is the label's / covered
judged rules`. **Read only when coverage is 75% or more and at least 4 of the 7
rules labelled held are covered.** Under 75% there is no agreement figure: it
would be about the rules archy happened to be able to state. With fewer than 4
held rules covered there is none either, because the covered rules would then be
nearly all labelled broken and an answer of "broken" for every rule could pass
the bar: 17 broken and 1 held covered is 18 of 24, and "broken" every time
scores 17 of 18, 94%. With 4 held rules covered that answer scores at most 17 of
21, 81%. In that case the result says agreement was not read and why, the table
of rules is published, and nothing is quoted.

| Agreement | Reading | Consequence |
|---|---|---|
| 90% or more | `archy check` agrees with the labels on the rules it can check | the figure may be quoted in the documentation, never alone: with the coverage figure, the count, and the split (so many of the rules labelled broken, so many of the rules labelled held) |
| under 90% | it does not | nothing is quoted; the consequence below applies |

With 18 or 19 covered the bar allows one disagreement, with 20 to 24 it allows
two. Answering "broken" for every rule would score 71% at full coverage and at
most 81% wherever the figure is read, so the reading is not given by the mix of
labels. The report prints what that answer would score on the covered rules
(`always_broken`) beside the figure.

**Every disagreement is read by hand, whatever the reading**, against the code at
the commit and the notes in the sheet, and given one cause, the first of these
that applies:

1. **translation wrong**: the `archy.yaml` does not say what the sentence says.
2. **part of the sentence**: the label is about one subject of a sentence that
   states several, and archy's verdict is about another.
3. **what counts**: the only break is one the codebook does not count and archy
   does: an import under `if TYPE_CHECKING:`, in a test file beside the code, in
   a demo or maintenance script outside the excluded directories, or a dynamic
   load that archy follows (a literal `importlib.import_module("pkg.x")`). If
   this cause occurs at all, one ticket asks whether `check` should be able to
   leave such imports out.
4. **use without an import**: archy calls the rule broken only by violations with
   no line (see the pilot), and the label says it holds. The code is read: if
   the dotted use is real, the result says that the label and archy answer
   different questions; if it is not, the cause is archy wrong.
5. **label wrong**: the code shows the label is wrong. The import is named in
   the result.
6. **archy wrong**: the code does or does not break the sentence, and `archy
   check` says otherwise on a faithful translation. One ticket for each, with the
   import.

The one who assigns causes has seen the labels. Each cause is therefore given
with the import or the line of the configuration it rests on, so that a reader
can check it.

For a rule labelled broken that archy also calls broken, the result says whether
archy's violations include an import the sheet gives as an example. Agreement on
the verdict by way of a different import is still agreement, and is marked.

**A `FALSE_MAPPING` rule that archy calls broken is listed by name**, with
whether archy's violations are the imports the reviewers ruled out. If they are,
that is a false alarm by the reviewers' reading, and the result says so beside
the agreement figure. It is in no share, because nobody checked the rest of the
code of those rules.

**No false-alarm rate and no miss rate is quoted.** There are 7 held rules and 17
broken ones before any is lost to coverage. A held rule that archy calls broken,
and a broken rule that archy calls held, are each listed by name.

**What would end the idea.** The ticket's purpose is an outside figure for
`check`. If coverage is under 75% there is no such figure from this package and
the result says so; the table of rules and the causes of the uncovered ones are
then the whole output.

## The pilot

Run before this file was fixed, on rules that are not in the study: the six
Python rules of three repositories that have a row in the package's rule table and
no reviewed rule (`OpenCyphal/pydsdl`, `mindspore-lab/mindnlp`, `mlrun/mlrun`).
They have no label, so the pilot says nothing about agreement. It was run to find
out whether the procedure works, with the harness not yet committed and archy's
source at `0600ffe1` of `origin/main`.

| Rule | Translation | Canary | archy's verdict |
|---|---|---|---|
| pydsdl: the larger test suites "are never imported" | translated | fired | holds |
| mindnlp: never import `mindspore` in `mindtorch_v2` | translated | fired | holds |
| mindnlp: never import `torch` in `mindtorch_v2` | translated | fired | holds |
| mlrun: `mlrun.common` must not import higher-level `mlrun.*` modules | translated | fired | broken, 2 violations |
| mlrun: do not import `kfp` directly in `mlrun/` | translated | fired | holds |
| mlrun: do not import `server/py` in `mlrun/` | translated | fired | holds |

Six of six were translated and every canary fired on the first attempt, so the
retry was not used. The six were run again, with the same result, after the
canary was changed to count only a violation in its own file. What the pilot
changed:

- **A violation with no line.** Both violations of the mlrun rule are reported
  with an empty list of lines. Neither file has an import statement that names
  the forbidden module: `mlrun/common/model_monitoring/helpers.py` has `import
  mlrun.common` and then calls `mlrun.platforms.iguazio.parse_path(...)`, and
  archy reads that dotted use as a dependency. The project's own import-linter
  contract, which the sentence cites, passes on the same code, because it reads
  import statements only. The code does reach the forbidden module at run time,
  so this is not a false edge, and whether a reviewer who read the code would
  have counted it is not known. The report therefore names every rule that is
  **broken only by use** (every violation without a line), and a disagreement on
  such a rule has a cause of its own in the list above. (archy gives a violation
  no line only when it comes from a use and not from an import statement.)
- **The brief.** The translator reported twelve places where the brief left a
  choice open, and a review of this file found more (a rule of which only half
  can be written, a rule worded softly, a sentence that exempts type-only
  imports, which shape to give when two fit). They were closed in the brief
  before the study's translation. From the translator's twelve:
  a rule about "everything but X" (list the other parts); test modules that are
  files and not directories; patterns that match part of a name (not written);
  a term the sentence leaves to another file, as "higher-level" is left to
  `pyproject.toml` here (read that file); `exclude:` names read under the scan
  directory, and left out when they would remove library code from a layer;
  where the canary goes when the source layer is a list; and that a third-party
  module in a canary need not be installed.
- **What the pilot did not exercise.** No pilot rule was inexpressible, none
  was dead or unmeasured, and none had a `part`. Those paths are covered by the
  harness's tests only.

The bars were not set from the pilot, which has no labels. They were set from the
counts: 24 judged rules, of which the coverage bar needs 18, and the agreement
figure is read only past that bar and with 4 of the 7 held rules covered.

## What would be an artifact

Checked before any number is believed:

- Every covered rule agreeing. The canary rules out the dead-rule cause; the
  remaining one is a translator that saw labels, so the session's transcript is
  searched for any read of the package, of this file, of the harness or its
  tests, of an `archy check` result, or of the draft ledger, and for any
  comparison of the two checkouts of PgQueuer or of sqlfluff.
- A rule in the report's `revised` list whose first draft fired or was
  inexpressible, or with more than two drafts: the procedure allows none of
  these, and the result says so.
- Any rule in the report's `frozen` lists: a committed translation that is not
  the last draft, or one that changed after it was measured. Each is named in
  the result with what changed.
- A verdict the report marks as suspect: made by a scan in which a layer of the
  rule matched no module, or a file did not parse. Each is read against the tree
  before it is counted.
- Every held rule read as held and every broken rule as broken by rules whose
  violations are all in excluded directories or all outside them: the
  `exclude:` list is read against the tree for each rule.
- A figure that rests on one repository. Both figures are given by repository,
  and the result says what each would be without pwndbg and without hopsworks.
- A repository whose rules are all unmeasured.
- A canary that fired for a reason other than the rule: only a violation in the
  canary file counts, the project is checked before the file is added, and the
  harness refuses a clone with anything left in it.

## What this cannot show

- A rate for `check` in general. These are 24 rules, of 20 projects that wrote
  such rules into an agent context file, labelled by the reviewers of one paper.
- Agreement with labels made independently of any tool. Every rule labelled
  broken on sheet R3 was first flagged by the paper's import checker and then
  confirmed, and the held rules are ones it passed. Where that checker and the
  reviewers parted (the `FALSE_MAPPING` rows) the rule is outside the figure. So
  the figure is mostly agreement with another import checker on the cases where
  a person agreed with it; the rules that test archy on its own are the 7 held
  and the 2 missed ones.
- That a translated rule means what the project meant. It means what one reader
  took one sentence to mean.
- Anything about TypeScript, Go or the other languages of the package.
- Anything about rules archy cannot state, beyond their count and shape.

## Which run is the result

The first complete run from one archy commit on `origin/main`, every rule with an
"ok" row, on the frozen translations. Draft runs write to another ledger and are
no part of it, so the result's ledger holds no row of a reviewed rule when the
translations are merged. A rule that errors in the harness (a clone
that fails, for example) is run again until it has a row; a refusal, a crash or a
timeout of archy is a verdict, not an error, and is not run again. A repository
or commit that still cannot be fetched when the run is repeated on another day
is then recorded as unmeasured (`run --give-up-on-fetch`), and the result names
it. The report's
JSON is committed with the result as `bench/check_labels_report.json`.

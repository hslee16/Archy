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
  import checker flagged as broken when written, and 40 it passed. Its checker
  was wrong on 18 of the 51, and 5 of the 40 it passed hid a break.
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

One sentence (hopsworks-api) states three rules and the package reviewed it as
three rows. Those rows carry `part`, the path the row is about. It is the only
structured field of the package that the translator sees.

Two rules of the package's codebook bind what counts as a break, and so bind the
translation and the reading of a disagreement: tests, examples, scripts and
vendored code do not break a rule, and neither does an import under `if
TYPE_CHECKING:`.

## Translation

The label of a rule depends on what the sentence was taken to mean, so whoever
writes the `archy.yaml` could steer the result. The translation is therefore made
by a reader that has not seen the labels, under a brief that is fixed here:
[`bench/check_labels_translator.md`](../../bench/check_labels_translator.md).

- **Who.** One fresh agent session. It is given the rule list (no labels, no
  structured fields but `part`), the repositories at their commits, archy's
  `docs/CONFIGURATION.md` and the brief. It may not open the package, the paper,
  this file's results, or run `archy check` or `archy contracts` on anything, or
  search a repository for imports that would break a rule.
- **What it returns.** For each rule either an `archy.yaml`, the directory to
  scan and a canary, or "inexpressible" with one of three shapes:
  `external_submodule` (a rule about one part of a third-party library, which
  archy cannot name because it knows only the library's top-level name),
  `imported_name` (a rule about which name is imported), or `other`.
- **Canary.** A translated rule that cannot fire reads exactly like a rule the
  project keeps. For each one the harness adds a file with one deliberately
  violating import, requires `archy check` to report a violation it did not
  report before, and removes the file. A rule whose canary is not reported is
  **dead**.
- **One retry.** The translator is told, for each rule, only `fired`, `dead`, or
  `unmeasured` with archy's refusal line. It may revise a dead or unmeasured
  rule once. It is told nothing about what `archy check` found in the project's
  own code. The harness prints the project's violations only in the report
  stage, which is run after the translations are frozen.
- **Frozen before the run.** The translations are committed as
  `bench/check_labels_translations.json` in their own pull request, after this
  file is merged and before the `report` stage is run on the reviewed rules.
  They are not changed afterwards. A translation that the result shows to be
  unfaithful to its sentence is said to be so, and stays in the numbers.

The translator cannot exclude test files that sit beside the code (`test_*.py`
in a package directory), because `exclude:` takes directory names. A break that
is only in such a file is a known source of disagreement and is classified as
one below.

## What is run

For each rule, in a clone of its repository at its commit:
`archy check <scan> --config <translated archy.yaml> --format json`, once on the
project as it is and once with the canary file added. The configuration is kept
outside the clone. archy is a clean checkout of one commit on `origin/main`; the
harness refuses anything else and stops if a row was written by another archy.

**archy's verdict on a rule**, the first that applies:

1. **inexpressible**: the translator gave no `archy.yaml`.
2. **unmeasured**: `archy check` on the project gave no verdict. It refused
   (exit 2), crashed or passed its 30-minute limit. Listed with archy's reason.
3. **dead**: the canary was not reported.
4. **broken**: `archy check` lists at least one violation.
5. **holds**: it lists none.

A rule with verdict broken or holds is **covered**.

## Readings and bars

Both are read only once every one of the 29 rules has a row; the harness
withholds them until then.

**Coverage.** `covered judged rules / 24`.

| Coverage | Reading | Consequence |
|---|---|---|
| 75% or more (18 of 24) | `check`'s rule language covers documented Python dependency rules | none |
| under 75% | it falls short of them | every shape of inexpressible rule that occurs twice or more gets a ticket saying what would have to be expressible, with its rules; the documentation of `check` says which kinds of documented rule it cannot state, with this count |

**Agreement.** `covered judged rules whose verdict is the label's / covered
judged rules`. With fewer than 15 covered: inconclusive, the table of rules is
published and nothing is claimed.

| Agreement | Reading | Consequence |
|---|---|---|
| 90% or more | `archy check` agrees with the human labels on the rules it can state | the figure may be quoted in the documentation, with the coverage figure and the count beside it, never alone |
| under 90% | it does not | nothing is quoted; the consequence below applies |

**Every disagreement is read by hand, whatever the reading**, against the code at
the commit and the reviewers' notes in the sheet, and given one cause:

- **archy wrong**: the code does or does not break the sentence, and `archy
  check` says otherwise on a faithful translation. One ticket for each, with the
  import.
- **label wrong**: the code shows the reviewers' label is wrong. The import is
  named in the result.
- **translation wrong**: the `archy.yaml` does not say what the sentence says.
- **what counts**: the only break is one the codebook does not count and archy
  does (an import under `if TYPE_CHECKING:`, or in a test file beside the code).
  If this cause occurs at all, one ticket asks whether `check` should be able to
  leave such imports out.
- **use without an import**: archy calls the rule broken only by violations with
  no line (see the pilot), and the reviewers called it held. The code is read:
  if the dotted use is real, the cause stands and the result says that the label
  and archy answer different questions; if it is not, the cause is archy wrong.

For a rule labelled broken that archy also calls broken, the result says whether
archy's violations include an import the sheet gives as an example. Agreement on
the verdict by way of a different import is still agreement, and is marked.

**No false-alarm rate and no miss rate is quoted.** There are 7 held rules and 17
broken ones before any is lost to coverage. A held rule that archy calls broken,
and a broken rule that archy calls held, are each listed by name.

**What would end the idea.** The ticket's purpose is an outside figure for
`check`. If coverage is under 75% or fewer than 15 rules are covered, there is no
such figure from this package and the result says so; the table of rules and the
list of shapes are then the whole output.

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
retry was not used. What the pilot changed:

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
  such a rule has a cause of its own in the list above.
- **The brief.** The translator reported twelve places where the brief left a
  choice open. Seven were closed in the brief before the study's translation:
  a rule about "everything but X" (list the other parts); test modules that are
  files and not directories; patterns that match part of a name (not written);
  a term the sentence leaves to another file, as "higher-level" is left to
  `pyproject.toml` here (read that file); `exclude:` names read under the scan
  directory, and left out when they would remove library code from a layer;
  where the canary goes when the source layer is a list; and that a third-party
  module in a canary need not be installed. The rest needed no change.
- **What the pilot did not exercise.** No pilot rule was inexpressible, none
  was dead or unmeasured, and none had a `part`. Those paths are covered by the
  harness's tests only.

The bars were not set from the pilot, which has no labels. They were set from the
counts: 24 judged rules, of which the coverage bar needs 18 and the agreement
reading needs 15 covered.

## What would be an artifact

Checked before any number is believed:

- Every covered rule agreeing. The canary rules out the dead-rule cause; the
  remaining one is a translator that saw labels, so the session's transcript is
  searched for any read of the package or of an `archy check` result.
- Every held rule read as held and every broken rule as broken by rules whose
  violations are all in excluded directories or all outside them: the
  `exclude:` list is read against the tree for each rule.
- A repository whose rules are all unmeasured.
- A verdict of broken whose violations all come from the canary's own
  directory: the canary file is removed before the project is checked, and the
  harness refuses a clone with anything left in it.

## What this cannot show

- A rate for `check` in general. These are 24 rules, of 20 projects that wrote
  such rules into an agent context file, labelled by the reviewers of one paper.
- That a translated rule means what the project meant. It means what one reader
  took one sentence to mean.
- Anything about TypeScript, Go or the other languages of the package.
- Anything about rules archy cannot state, beyond their count and shape.

## Which run is the result

The first complete run from one archy commit on `origin/main`, every rule with an
"ok" row, on the frozen translations. A rule that errors in the harness (a clone
that fails, for example) is run again until it has a row; a refusal, a crash or a
timeout of archy is a verdict, not an error, and is not run again. The report's
JSON is committed with the result as `bench/check_labels_report.json`.

# Does `archy check` agree with a paper's labels on dependency rules? Result (#1265)

Judged by [`CHECK_LABELS_PREREG.md`](CHECK_LABELS_PREREG.md) (merged in #2131),
on translations frozen in #2137 before any row of the result existed. Produced
by `uv run python bench/check_labels.py run` and then `report`; the report is
[`bench/check_labels_report.json`](../../bench/check_labels_report.json).

**Both bars pass.** archy could check **19 of the 24** judged rules (79.2%; the
bar was 75%), and on those its verdict was the paper's label on **19 of 19**:
13 of the 13 labelled broken and 6 of the 6 labelled held. Answering "broken"
for every rule would score 13 of 19 (68.4%).

Few pre-registered bars have passed in this repository, and "every covered
rule agrees" is the first shape the pre-registration tells a reader to
distrust. The checks it lists were run and are below. None found an artifact
inside the 19. Several things make the figure smaller than it sounds, and they
are stated with it:

- **On 18 of the 19, archy's verdict is also the verdict of the paper's own
  import checker.** Twelve of the 13 rules labelled broken were flagged by that
  checker and then confirmed, and the six held rules come from the sheet of
  rules on which, in the codebook's words, "the checker found no breaking
  import at the snapshot". So the figure is mostly one import checker agreeing
  with another where the labelling agreed with both.
- **The one rule that separates the two is weak evidence.** It is viu, one of
  the two rules the paper's checker had missed (the other, couchers, could not
  be written). The checker missed it because the paper's structured rule
  pointed at `viu/` when the package is `viu_media/`: a wrong path, and nothing
  an import checker cannot see.
- **The labels are not hand labels made apart from any tool.** Two LLM
  labellers (Claude Opus 5.5, by the package's `manual_review/README.md`)
  proposed a label and a reason for every item, the paper's first author
  reviewed each and set the final label, and a second reviewer verified those.
  The sheets hold no note by a person: where this document quotes a reason, it
  is a labeller's.
- **The six held rules are easy.** A hand search of each source directory (5 to
  288 files, excluded directories included) found no candidate import at all.
  None has a near miss that would separate archy from `grep`.
- **There are 18 distinct rules, not 19.** pwndbg states one rule twice in one
  file; both got the same translation and the same 8 violations.
- **Just outside the figure, archy raises two false alarms.** On two PgQueuer
  rules that the labelling set aside as `FALSE_MAPPING`, archy's only
  violations are the imports it had ruled out. They are in no share,
  as pre-registered, and are listed below.

## What was run

- archy 0.73.0 at `4c65bacf` on `origin/main`, clean, from a checkout of its own.
  29 rows, all "ok", one archy, the package at `04b86058`. First complete run.
- 29 reviewed rules of 20 repositories: 15 labelled broken when written
  (`CONFIRMED_BROKEN`), 7 held (`HOLDS`), 2 the paper's checker missed
  (`MISSED_VIOLATION`), and 5 `FALSE_MAPPING`, which are translated and listed
  but outside both shares. 24 are judged.
- Each translated rule was checked on the project as it is and again with a
  canary file that breaks it. All 22 canaries fired.

## Coverage

| | Rules |
|---|---|
| judged | 24 |
| covered (verdict broken or held) | 19 (79.2%) |
| not expressible | 5 |
| dead or unmeasured | 0 |

Reading: **archy can check documented Python dependency rules of this kind.**

The seven rules the translator could not write (five judged, two
`FALSE_MAPPING`), by shape:

| Shape | Rules | What the sentence needs |
|---|---|---|
| a submodule of an external package | 3 (DeepSpeed, boilerplates, fastkml) | `torch.distributed`, `rich.console` or `xml.etree` forbidden with the rest of the package allowed. archy names an external package as one module. Filed as [#2140](https://github.com/hslee16/archy/issues/2140) |
| other | 3 (checkmk, openstreetmap-ng, neat-python) | two are packages with no `__init__.py`, which need a `roots:` key the translator's brief did not allow, so this is a limit of the brief as much as of archy; one sentence is not about imports ("no compiled extensions") |
| an imported name | 1 (couchers) | which name is imported and under what alias |

The coverage bar passed, so the pre-registered consequence for an uncovered
shape did not fire; #2140 is filed on the count alone.

## Agreement

Read because coverage is over 75% and 6 of the 7 held rules are covered (4
were required).

| | Covered | archy agrees |
|---|---|---|
| labelled broken (`CONFIRMED_BROKEN` 12, `MISSED_VIOLATION` 1) | 13 | 13 |
| labelled held | 6 | 6 |
| **all** | **19** | **19 (100%)** |
| "broken" every time | 19 | 13 (68.4%) |

Reading: **`archy check` agrees with the labels on the rules it can check.**
By the pre-registration the figure may be quoted only with the coverage
figure, the count and the split: 19 of 24 covered, 19 of 19 agreeing, 13 broken
and 6 held.

No held rule was called broken and no broken rule was called held, so there is
no disagreement to give a cause.

Beside the figure, as the pre-registration asks: on two `FALSE_MAPPING` rules,
which are in no share, archy reports exactly the imports the labelling had
ruled out (`R-8ce4c7a0` and `R-458ab236`, below). And 18 of the 19 verdicts are
also the paper's own checker's.

### By repository

| Repository | Judged | Covered | Agreed |
|---|---|---|---|
| pwndbg/pwndbg | 5 | 5 | 5 |
| logicalclocks/hopsworks-api | 3 | 3 | 3 |
| sqlfluff/sqlfluff | 2 | 2 | 2 |
| nine others with one covered rule each | 9 | 9 | 9 |
| five with one rule that could not be written | 5 | 0 | 0 |

| Without | Coverage | Agreement |
|---|---|---|
| pwndbg | 14 of 19 (73.7%) | 14 of 14 |
| hopsworks | 16 of 21 (76.2%) | 16 of 16 |
| sqlfluff | 17 of 22 (77.3%) | 17 of 17 |
| PgQueuer | 18 of 23 (78.3%) | 18 of 18 |
| pwndbg's repeated rule counted once | 18 of 23 (78.3%) | 18 of 18 |

**Coverage rests on pwndbg**: without its five rules it is 73.7%, under the
bar. Agreement does not rest on any one repository.

## The rules

| Rule | Repository | Sentence | Label | archy | Agrees |
|---|---|---|---|---|---|
| `R-0c0ad0c1` | ChristianLempa/boilerplates | - NEVER import `Console` from `rich.console` except in display manager classes or `cli/__main__.py` | confirmed broken | inexpressible: external submodule | not covered |
| `R-0d0caa19` | Checkmk/checkmk | - GUI cannot import cmk/base internals (enforced by component isolation) | holds | inexpressible: other | not covered |
| `R-0e74b40c` | zenml-io/zenml | - [ ] **Import checking:** No direct SQL imports from outside `zen_stores` (`src/zenml/zen_stores/schemas/A... | false mapping | broken (119) | outside |
| `R-10c49b07` | couchers-org/couchers | - Always import `from couchers.sql import couchers_select as select` instead of something else | missed violation | inexpressible: imported name | not covered |
| `R-129ed7d0` | marin-community/marin | Dependency direction: {`iris`, `haliax`} → {`levanter`, `zephyr`} → `marin`. Each layer may only import fro... | holds | holds | yes |
| `R-15e39d03` | tekrop/overfast-api | Four strict DDD layers; dependencies only flow inward. | confirmed broken | broken (15) | yes |
| `R-23d7d272` | ansible/ansible | - `lib/ansible/module_utils/` cannot import from outside itself | holds | holds | yes |
| `R-25be2c3c` | pwndbg/pwndbg | A command should never use gdb/lldb directly and only use aglib. | confirmed broken | broken (19) | yes |
| `R-2e14a851` | openstreetmap-ng/openstreetmap-ng | - Layering: controller → service → query. Controllers validate and orchestrate; services mutate; queries ar... | confirmed broken | inexpressible: other | not covered |
| `R-30aa0b3d` | pwndbg/pwndbg | pwndbg/commands/     -> User-facing commands (NOT an API, don't import!) | confirmed broken | broken (17) | yes |
| `R-320d0d8e` | janbjorge/PgQueuer | 1. **Domain** (`pgqueuer/domain/`) must NOT import from adapters or core | holds | holds | yes |
| `R-38419dce` | logicalclocks/hopsworks-api | - `hopsworks_common` must not runtime-import `hopsworks`, `hsfs`, or `hsml`; `hsfs` and `hsml` must not run... | confirmed broken | broken (5) | yes |
| `R-458ab236` | janbjorge/PgQueuer | 3. **Core** (`pgqueuer/core/`) must NOT import from adapters (exceptions listed in `pyproject.toml` for mig... | false mapping | broken (2) | outside |
| `R-46f5cd4b` | deepspeedai/DeepSpeed | - `check-torchdist` hook: NEVER directly import torch's distributed module. Use `import deepspeed.comm as d... | confirmed broken | inexpressible: external submodule | not covered |
| `R-68d6276d` | pwndbg/pwndbg | 1. **`pwndbg/lib/` only imports `pwndbg/lib/`** - No debugger dependencies allowed | confirmed broken | broken (8) | yes |
| `R-75133b3c` | sqlfluff/sqlfluff | - Never import dialect modules directly | confirmed broken | broken (11) | yes |
| `R-7f74e3ad` | cleder/fastkml | - **Constraint**: Do NOT import `lxml` or `xml.etree` directly. | false mapping | inexpressible: external submodule | outside |
| `R-8ce4c7a0` | janbjorge/PgQueuer | 2. **Ports** (`pgqueuer/ports/`) must NOT import from adapters or core | false mapping | broken (1) | outside |
| `R-8de0458a` | pwndbg/pwndbg | 2. **`pwndbg/dbg_mod/` never imports `aglib`** - Dependency goes the other way | confirmed broken | broken (28) | yes |
| `R-92cac6ca` | briangu/klongpy | 2. Don't reference torch outside of `klongpy/backends/torch_backend.py`. | holds | holds | yes |
| `R-992aa8d3` | logicalclocks/hopsworks-api | - `hopsworks_common` must not runtime-import `hopsworks`, `hsfs`, or `hsml`; `hsfs` and `hsml` must not run... | confirmed broken | broken (6) | yes |
| `R-99c4d074` | sqlfluff/sqlfluff | - `core` layer cannot import `api`, `cli`, `dialects`, `rules`, or `utils` | holds | holds | yes |
| `R-9e76d099` | SigmaNight/basiliskLLM | Business logic layer. Receive a view via constructor injection. Avoid `import wx` where possible - delegate... | confirmed broken | broken (6) | yes |
| `R-a3162721` | dioptas/dioptas | - Models should never import from `widgets` or `controller` packages | holds | holds | yes |
| `R-ad5be39b` | recidiviz/pulse-data | - Never import from `recidiviz/tests/` in production code (code outside of | confirmed broken | broken (13) | yes |
| `R-ad891512` | codereclaimers/neat-python | - Pure Python only - no compiled extensions, no C dependencies, no NumPy/SciPy in core. | false mapping | inexpressible: other | outside |
| `R-add0feef` | pwndbg/pwndbg | (lib can ONLY import from lib) | confirmed broken | broken (8) | yes |
| `R-c3c4297b` | logicalclocks/hopsworks-api | - `hopsworks_common` must not runtime-import `hopsworks`, `hsfs`, or `hsml`; `hsfs` and `hsml` must not run... | confirmed broken | broken (36) | yes |
| `R-c7c285e1` | viu-media/viu | *   ❌ **DON'T** make direct `httpx` calls outside of a `provider` or `media_api` library. | missed violation | broken (13) | yes |

"Outside": a `FALSE_MAPPING` rule, in no share. The number after "broken" is
the count of violations. Sentences are cut at about 110 characters, and a long
dash in one is written as a hyphen.

## The 13 rules both call broken

Every violation line was sorted, at the rule's commit, into: an import that
runs, an import under `if TYPE_CHECKING:`, or a dotted use with no import line.
Each was opened by hand except on `R-8de0458a` (pwndbg), where 8 of the 28 were
opened and all 28 were sorted by a script.

- On all 13, archy's violations include an import that runs, in production
  code. None is broken only by type-checking imports, test files, scripts or
  dotted uses (the report's `broken_by_use_only` is empty).
- On 12 of the 13, archy's violations include an import the review sheet gives
  as an example or, for viu, in a labeller's reason. The exception is
  `R-30aa0b3d` (pwndbg): the sheet's examples are in `profiling/`, outside
  every layer. One labeller called the rule `FALSE_MAPPING` for that ("Examples
  are profiling benchmark scripts; real breaks exist (aglib/nearpc.py)"), the
  other called it broken, and the final label is broken. archy's violations
  are in the file that reason names
  (`aglib/nearpc.py:15 import pwndbg.commands.comments`) and others.
- Two more of the 13 split the labellers the same way, and each was settled as
  broken. On `R-15e39d03` (overfast) one labeller said `FALSE_MAPPING`: "all
  flagged imports are the logger", which the project's own context file tells
  code to import. Nine of archy's 15 violations are that logger import
  (`app.infrastructure.logger`, the sheet's only examples). The verdict stands
  on the other six, which the sheet does not show, for example
  `app/domain/services/hero_service.py:8`, an import of `app.api.helpers`. The
  third split is `R-c3c4297b`, next.
- On `R-c3c4297b` (hopsworks) the sheet's three examples are imports under
  `TYPE_CHECKING`, which the codebook does not count and archy does (14 of its
  36 violations); one labeller said `FALSE_MAPPING` for that. The verdict does not rest on them: 22 violations run, for
  example `hopsworks_common/core/type_systems.py:31 from hsfs.client.exceptions
  import FeatureStoreException`. The same holds for the other two hopsworks
  rules (1 of 5 and 1 of 6 violations are type-checking only).
- On `R-ad5be39b` (recidiviz) 12 of 13 violations are under `recidiviz/tools/`,
  which the codebook's "scripts" could leave out though the sheet cites them.
  One is outside `tools/` (`big_query/big_query_client.py:130`), and it is a
  weak one to rest on: the import sits under `if environment.in_test():`, with
  a comment that it is inline "as an extra precaution against importing test
  code in production envs". The sheet cites it as a break, so the verdicts
  agree; a reader who leaves out both scripts and that guard has no violation
  left.
- `R-c7c285e1` (viu) is the one covered rule the paper's checker missed and its
  labelling caught. archy reports 13 imports of `httpx`, among them the two a
  labeller's reason gives with line numbers
  (`cli/utils/image.py:10`, `cli/service/notification/service.py:5`).

## The 6 rules both call held

For each, every `.py` file of the source side was walked by hand for imports of
the forbidden side, excluded directories included, relative imports resolved.
None was found in any of the six. No layer of any of them matched no module,
no file failed to parse, and no `exclude:` entry removes source code of the
rule. The source sides, in `.py` files at the rule's commit: marin (four
libraries, 26 to 288), ansible `module_utils` (163), sqlfluff `core` (84),
dioptas `model` (29), PgQueuer `domain` (5), klongpy (the whole package, 35,
for `torch`).

## `FALSE_MAPPING` rules archy calls broken

Three of the five were translated, and archy calls all three broken. They are
in no share.

| Rule | archy's violations | Are they the imports the labelling ruled out? |
|---|---|---|
| `R-8ce4c7a0` PgQueuer, "Ports must NOT import from adapters or core" | 1: `pgqueuer/ports/driver.py:13 from pgqueuer.core.tm import TaskManager` | **Yes: a false alarm by the label's reading.** The project's `pyproject.toml` excepts exactly this import in its import-linter contract. The context file does not state the exception, and the translation follows the sentence |
| `R-458ab236` PgQueuer, core must not import adapters, with listed exceptions | 2, both from `pgqueuer/core/applications.py:17 from pgqueuer.adapters.inmemory import InMemoryDriver, InMemoryQueries` | **Yes: a false alarm.** The exception allows `core.applications -> adapters.inmemory`. archy follows the two names through `inmemory/__init__.py` to the modules that define them (`inmemory.driver`, `inmemory.queries`), which the translation's exact-module exception does not cover. import-linter reads the import as written and passes it |
| `R-0e74b40c` zenml, "No direct SQL imports from outside `zen_stores`" | 119 | No. The labelling ruled out `sqlalchemy` and `sqlmodel` imports in `zenml.models`; archy reports imports of `zenml.zen_stores.schemas` and `sql_zen_store` from outside `zen_stores`, 94 of them imports that run. Nobody labelled the rule under that reading |

The second is a behaviour of archy worth knowing apart from this study: an
import is attributed to the module that defines the name, not to the module the
statement names, so a rule or an exception written against the package does
not match. It is the same resolution that hides a package `__init__` from
`cycles`, and is noted on [#2135](https://github.com/hslee16/archy/issues/2135).

## Artifacts, checked

- **Every covered rule agreeing.** The canary fired on all 22 translated rules.
  The translator's two transcripts (the first draft and the retry) were
  searched: 78 tool calls, none reads a path outside its own directory, none
  names the package, the pre-registration, the harness or its tests, a ledger
  or an `archy check` result, none uses git or the network. See the departures
  for what it did do.
- **`revised`.** One rule, `R-c7c285e1`: its first draft was refused by archy
  (unmeasured), its second fired. No rule whose first draft fired or was
  inexpressible was revised, and none has more than two drafts.
- **`frozen`.** Both lists are empty: every committed translation is its last
  draft, and none was measured under two.
- **Suspect verdicts.** Three, all hopsworks, for one cause: one file of the
  scan did not parse (`hsfs/core/kafka_engine.py`, a slice inside a return
  annotation that CPython accepts and tree-sitter does not; filed as
  [#2139](https://github.com/hslee16/archy/issues/2139)). A dropped file can
  only hide a violation, and all three are broken on imports in other files, so
  the three verdicts stand.
- **`exclude:` lists against the tree.** Read for each rule. For no rule are
  all violations inside excluded directories, and for no held rule does an
  excluded directory hold a violating import (the hand search above included
  them).
- **One repository.** Coverage depends on pwndbg; agreement on none. See above.
- **A repository whose rules are all unmeasured.** None; nothing is unmeasured.
- **A canary that fired for another reason.** Only a violation in the canary
  file counts and the project is checked before the file is added. One canary
  is weaker than the rest, see departure 3.

## Departures from the pre-registration

1. **The translator listed two checkouts of one project side by side.** Its
   transcript shows three commands that listed files of both PgQueuer checkouts
   and two that listed both sqlfluff checkouts (directory listings and a search
   for packages without `__init__.py`; no diff and no file compare). Its own
   report named one of them. This is the comparison the pre-registration names
   as the way a translator could learn a label, so it is not a small departure.
   It touches three covered, judged rules (`R-320d0d8e`, `R-99c4d074`,
   `R-75133b3c`), two of them among the six held. Without both projects:
   coverage 16 of 21 (76.2%), agreement 16 of 16, and 4 held rules covered,
   which is exactly the number the agreement figure needs to be read at all.
   What stands against a leak: the two checkouts hold different rules, not one
   rule before and after, and on both held rules the hand search found no
   candidate import, so no translation of the sentence could have made archy
   call them broken.
2. **The retry prompt suggested `exclude:`.** Of what the harness found, the
   translator was told only archy's refusal line for `R-c7c285e1` (one module
   name maps to two files). The prompt, which was the operator's, also suggested
   `exclude:` as a way out, and the brief says to add nothing else to it. The
   translator excluded `queue`, which removes 7 files of the rule's source layer
   from the scan. The verdict "broken" does not rest on it: the 13 violations
   are in other directories, and an exclusion can only hide one. **Whether the
   rule was covered at all may rest on it.** Without the hint the second draft
   could have been refused like the first, the rule would be unmeasured, and
   coverage would be 18 of 24: 75.0%, exactly the bar. viu is also the only
   rule on which archy differs from the paper's checker. The operator who wrote
   the prompt had read the labels, viu's among them.
3. **`R-458ab236` names the canary's own module in a layer**, so its canary
   does not show that the 14 real module names of that config resolve. A
   reviewer of this result checked the names against the tree. The rule is `FALSE_MAPPING`
   and in no share.
4. **`R-ad5be39b` leaves `scripts` out of `exclude:` with no note**, where the
   brief asks for one or the other. Neither `scripts` directory of that
   repository is in a layer of the rule.
5. **The draft ledger was carried into the clean checkout by a link**, because
   it lives in a gitignored state directory of the checkout the drafts ran in.
   Without it the `frozen` and `revised` lists could not have been computed.

None of these was corrected in the committed translations, which are the last
draft as it was.

## What this licenses

- On 24 dependency rules that 17 projects wrote into their agent context files
  and a paper labelled, `archy check` could state 19, and its verdict was the
  label on all 19 (13 broken, 6 held). On 18 of those the paper's own import
  checker had given the same verdict.
- On one of the two rules that checker had missed, archy reports the imports
  the labelling found. The checker's miss was a wrong path in the paper's
  structured rule. The other rule could not be written.

It does not license a rate for `check` in general, a false-alarm rate or a
miss rate (none is quoted, as pre-registered), or agreement with labels made
independently of any tool. It says nothing about rules with exceptions kept in
a lint configuration, where archy raised a false alarm on both rules that had
one, or about languages other than Python.

## What follows

- [#2140](https://github.com/hslee16/archy/issues/2140): a rule about one
  submodule of an external package cannot be written (3 of 29 rules).
- [#2139](https://github.com/hslee16/archy/issues/2139): the file tree-sitter
  does not parse.
- [#2135](https://github.com/hslee16/archy/issues/2135): the import attributed
  to the defining module, now seen in `check` as well as in `cycles`.
- Whether the figure goes into the documentation of `check`, with its three
  companions, is the owner's decision.

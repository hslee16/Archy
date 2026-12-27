# Unimported-module finding: precision pre-registration (#599)

**Status: PRE-REGISTERED, NOT YET RUN.** Written before the harness exists and
before any number is known. Nothing in this file has been changed to fit a
result. If it is edited after the run, the edit is an amendment and says so.

## Why this file exists before the feature

[#599](https://github.com/hslee16/archy/issues/599) asks whether a project-wide
list of modules nothing imports is worth building. `archy_module_view` answers
"is this module imported" one module at a time; nothing lists them. The list
would be a finding an agent reads unasked, so a false line costs trust, and the
order here is the one `MIRROR_SURFACE_PRECISION.md` used: thresholds, then
reachability arithmetic, then harness, then run, then decide. **A rule that
misses the threshold does not ship**, and the null goes in
[`../WHAT_DIDNT_WORK.md`](../WHAT_DIDNT_WORK.md).

## Why this is not the rejected dead-function finding

`docs/ROADMAP.md` rejected dead functions because vulture's false positives
ran from 10 to 2,017 on django. The claim here is narrower and is **a
hypothesis the run can refute**, not an assumption:

- the unit is a module, so there is no name-based matching of attributes
  across files, which is where most vulture false positives come from;
- the evidence is archy's own import graph, which already resolves relative
  imports, `from pkg import submodule` and re-export chains (#741, #742);
- the rule refuses on the cases the ticket names (entry points, tests,
  `__init__`, config or registry references) instead of guessing.

What it does not escape: a module reached only by string (`importlib`,
`INSTALLED_APPS`, an entry-point group, a pytest plugin, a plugin directory
scan) has fan-in 0 and is live. How often that happens is exactly what is
being measured.

## Definitions, fixed now

- **Module.** An internal module of the scanned `src_dir` as archy's graph
  names it. Edges come from `archy.graph.build_graph` with the project's own
  `exclude:` honoured and default scan limits.
- **Fan-in.** The number of distinct internal modules with an import edge into
  it, from any import form archy resolves. A module's own package `__init__`
  importing it counts: that is a re-export, so the module is reached.
- **Candidate rule R (the gate).** A module is a **finding** when all hold:
  1. fan-in is 0;
  2. it is not an `__init__` module and not a `__main__` module;
  3. it is not an entry point (`derive_entrypoints`: main guard, `__main__.py`,
     console script target);
  4. no path segment is `test`, `tests`, `testing` or `conftest`, and its name
     does not start with `test_`;
  5. it is **not named by a registry or config**: its full dotted name, or its
     repo-relative path, does not occur in any tracked file other than itself
     (any extension, including `pyproject.toml`, `setup.cfg`, `*.ini`,
     `*.yaml`, `*.json`, `*.toml`, `*.cfg`, `*.txt`, docs and Python string
     literals). Matching the dotted name is deliberate: matching the last
     segment alone would clear every module called `utils`.
- **Baseline R0 (reported, not a gate).** Rule R without condition 5. It shows
  how many findings the registry exclusion removes and at what cost.
- **Unit of analysis:** the finding (one module).

## The oracle

The label is a human decision, so it is graded by a decision procedure written
here, before any finding is seen, using evidence the rule does not use. A
module is **live** (the finding is a false positive) if ANY of these holds, and
**dead** otherwise:

1. its last segment appears as a quoted string, an `importlib.import_module`,
   `__import__`, `pkgutil.iter_modules`, `walk_packages` or `entry_points`
   argument, or a setting value, anywhere in the repo;
2. its parent package discovers children dynamically (`pkgutil.iter_modules`,
   `walk_packages`, `os.listdir` of its own directory followed by an import,
   `import_module` with a computed name);
3. it follows a framework convention that loads it by name: Django `settings`,
   `urls`, `admin`, `apps`, `models`, `wsgi`, `asgi`, `management.commands.*`,
   `migrations.*`; a pytest plugin or `conftest`; a Sphinx or mkdocs extension;
   a `setup.py` or `noxfile` style file run by a tool;
4. it is a script run directly by documentation, CI config or a Makefile (named
   there by path even if rule R's dotted-name match missed the spelling);
5. it is imported by a module that `exclude:` or the scan limits removed from
   the graph (so the edge exists but archy did not see it).

Everything else is **dead**: a module nothing in the repository reaches by any
of these routes. A module that is dead only because the project is a library
and the module is public API for downstream users is **live** (rule 1 covers
`__all__`, docs, and the package's declared surface); this is the dominant
expected failure and is counted as a false positive, because a reader of the
list cannot tell the difference either.

**Bias, stated in advance.** I am labelling the findings of a detector I
wrote. The procedure is fixed in writing to limit that, and the evidence packet
for each finding (importers, textual references, parent-package dynamic-import
check) is generated by a script rather than recalled, but the judgement on an
ambiguous packet is mine. Every false-positive and every ambiguous label is
published with its packet so a reader can re-grade it. Ambiguous cases score as
**live**, which biases against the feature, the safe direction.

## Corpus and sampling, fixed now

- Every project in `bench/projects.yaml` (28 plus archy itself) at its pinned
  SHA, minus any that cannot be cloned or whose scan is refused at the default
  `max_modules` ceiling. Each exclusion is listed with its reason; a project is
  never dropped for having too few or too many findings.
- Per project, if rule R yields more than 15 findings, the labelled set is a
  random sample of 15 with seed 599; otherwise all of them. Sampling is within
  project so one large repo cannot supply the whole denominator.
- **Precision is the pooled share of labelled findings that are dead.** The
  macro mean over projects is reported next to it, with the per-project table.

## Reachability arithmetic, done BEFORE the run

Pooled precision needs enough labelled findings to separate 0.80 from 0.70.
At n = 100 labelled findings, a point estimate of 0.85 has a 95% Wilson
interval of about 0.77 to 0.91; at n = 200, about 0.80 to 0.89. Findings in one
project are not independent (a project that vendors its plugins produces many
alike), which is why the sample is capped per project and the per-project table
is reported. So the run needs **at least 10 projects with at least 5 findings
each and at least 100 labelled findings in total**; fewer than that is
**underpowered and yields no verdict**, which is not a pass and does not ship.

If most projects fire 0 findings under rule R, that is a result about firing
rate, not an underpowered run to be rescued by adding projects after the fact.

## Pre-registered thresholds

- **Primary (continues / closes): pooled precision >= 0.80** on rule R. Below
  0.80 the ticket closes with a null, as dead functions did. This is the
  threshold #599 fixed.
- **Also required to build: the lower 95% Wilson bound is >= 0.70.** A point
  estimate of 0.81 on 100 findings does not license a feature that prints
  unasked.
- **Minimum power:** as above. Underpowered means no verdict.
- **Artifact checks, reported and treated as a failure of the run until
  explained:** a firing rate of exactly 0 on every project, or of more than 25%
  of a project's modules on any project (the oracle then has to be audited
  before anything is believed).
- **Reported, not gates:** R0 precision and its findings count; firing rate per
  project; the share of false positives by oracle rule (1 to 5), so a reader can
  see which kind of liveness dominates; the false-positive list in full.

**Do not reinterpret these afterwards.** In particular, "precision was 0.71
but the misses were all public API" is a reinterpretation, not a result. If
rule R passes, the surfaces to build are the three in AGENTS.md ("Adding a gate
or a payload field"): CLI text, CLI JSON and the MCP payload.

## What a null means, and what it does not

A null closes the project-wide list. It does not retract `archy_module_view`'s
per-module fan-in, which answers a question the user asks about one named
module and carries its own dynamic-import warning.

---

# Amendment 1 (2026-12-02, before any label exists)

**Everything above this line is unchanged from the commit that pre-registered
it.** This amendment is made after the scan began and before a single finding
was labelled, and it changes only which projects are in the corpus.

`home-assistant` did not finish scanning. After 60 minutes of CPU on one core
(about 2 hours of wall time) with no row written, the process was killed. The
corpus rule said a project is dropped only for a failed clone or a refused scan,
so a timeout was not anticipated. The decision to skip it was made from
elapsed time alone: no home-assistant finding, firing count or precision was
seen, and none could be, because the scan never returned.

- **Rule:** a project whose scan has not finished after 60 minutes of CPU is
  recorded as `skipped`, with that reason, and listed in the report next to the
  clone failures and refusals. It is never retried with a changed method, and
  never counted as zero findings.
- **Applies to:** `home-assistant` now, and to any later project that reaches
  the same limit, decided in the same way (by elapsed time, not by what it
  would have found).
- **Unchanged:** the rule R definition, the oracle, the sample size and seed,
  every threshold, and the power requirement. A smaller corpus makes the
  power requirement harder to meet, not easier.

# Amendment 2 (2026-12-02, before any label exists)

The pre-registered artifact check fired, and this is the audit it requires.

After the scan, `mypy` fired on 687 of its 897 modules (77%, above the 25%
ceiling). 686 of those 687 are files under `mypy/typeshed/`, a vendored copy of
typeshed's stub files. They are type data shipped inside the package, not
modules anyone imports by name, so a fan-in of 0 says nothing about them. No
other project exceeded the ceiling (the next highest is `ansible` at 23%, then
`rich` at 21%). Only counts were looked at, and no finding has been labelled.

- **Change:** rule R condition 4 also excludes a module with a path segment
  named `typeshed`. Rule R0 inherits it. This is the narrowest rule that
  removes the audited artifact. Other vendored trees (`setuptools._vendor`,
  `pytorch/third_party` and similar) are deliberately not excluded: they did
  not trip the check, and widening the rule to every vendored-looking directory
  after seeing results is the kind of tuning this file forbids. The labelling
  procedure covers them: a vendored module reached by path manipulation is live
  by oracle rule 1 or 2 and counts as a false positive.
- **Effect on the run:** `mypy` is rescanned (1 finding under rule R instead of
  687). The scanner now keeps the latest recorded row per project, so a rescan
  replaces a row and does not duplicate it.
- **Unchanged:** every threshold, the oracle, the sample size and seed.


---

# Result (amendment, 2026-12-02)

**Everything above this line is unchanged from the commits that pre-registered it,
plus the two amendments dated before any label existed.** This section is appended.

## Headline

| | |
|---|---|
| projects scanned | 27 of 29 (`numpy` refused: `QualnameCollisionError`; `home-assistant` skipped, Amendment 1) |
| projects with at least 5 rule R findings | 11 (power requirement: 10) |
| labelled findings | 130 (power requirement: 100) |
| dead | **30** |
| pooled precision | **0.231** (threshold 0.80), 95% Wilson interval 0.167 to 0.310 |
| artifact checks | one fired (`mypy`, Amendment 2) and was resolved before labelling; no other project exceeded 25% |
| **verdict** | **CLOSES. The project-wide unimported-module list does not ship.** |

## By project

Rule R fired on no module in 12 of the 27 scanned projects. Where it fired, the
labelled share dead ranged from 0 to 1, which is the finding: the rule is not
imprecise at random, it is imprecise in a way that depends on how the project loads
its code.

| project | labelled | dead | what the rule found |
|---|---|---|---|
| dagster | 15 | 15 | alembic migration scripts under `_core/storage/alembic/versions` (see audit) |
| pytorch | 15 | 6 | generated `_sfdp_pattern_N` files and internal helpers |
| ansible | 15 | 6 | plugin doc fragments and internal helpers |
| rich | 15 | 0 | `_unicode_data/unicodeNN-N-N`, loaded by `import_module` in the package init |
| django | 15 | 0 | locale format files, settings and framework-conventional names |
| setuptools | 15 | 1 | vendored libraries |
| scrapy, sqlalchemy, pytest, pygments | 9, 6, 5, 2 | 0 | registries, plugin names and documented shims |
| scikit-learn, anyio | 9, 1 | 1, 1 | small samples |
| pydantic, mkdocs, mypy | 5, 2, 1 | 0, 0, 0 | small samples |

False positives by oracle route: **route 1 (last segment named as a string or in docs)
72, route 2 (parent package imports children dynamically) 26, route 5 (imported from
outside the scanned tree) 2.**

## Two harness defects found by auditing the number, both biased toward the feature

1. **The route 2 check never fired.** The first labelling gave 0.400 (52 dead of 130).
   Auditing the 15 `rich` findings that scored dead showed that `rich/_unicode_data/__init__.py`
   loads them with `import_module`. The cause was a path comparison: the graph reports
   resolved paths (`/private/tmp/...`), the checkout is `/tmp/...`, so no directory ever
   matched, and `parent_dynamic` was empty on all 1,250 recorded findings. It is now
   compared by repo-relative path and has a test (the hand-worked fixture is a package
   init that calls `import_module` beside a module, a file elsewhere, a non-Python file
   and a plain sibling). The labels were regenerated; the sample did not change, because
   rule R does not use that field. The defect pushed precision up (toward the feature),
   so fixing it moved the number from 0.400 to 0.231.
2. **0.231 is still an upper bound.** After the fix I looked for any reference to each of
   the remaining 15 non-dagster "dead" leaf names in any tracked file. Ten of the 15 appear in other files, and the clearest cases are:
   `action_common_attributes` is named in 77 ansible files, the torch `_sfdp_pattern_N`
   files are named in `fuse_attention.py`, and `anyio._backends._trio` is loaded by a
   computed name outside its own directory. The procedure cannot see loading by a
   computed name from elsewhere, and it misses framework conventions that the written
   list does not name (alembic's `versions` directory, which is why all 15 dagster
   findings scored dead). Every such miss makes a live module look dead, so true
   precision is at most 0.231. **No label was edited by hand after the fact**; the
   procedure's output stands and the limit is stated.

## What the null means, and what it does not

It closes the project-wide list: even the generous reading is far under 0.80 and the
interval's top (0.310) is under it too. It does not retract `archy_module_view`'s
per-module fan-in, which answers a question about one named module and carries its own
dynamic-import warning, and it does not say anything about dead functions (already
rejected in `docs/ROADMAP.md`).

Not measured, stated so it is not mistaken for a result: rule R0's precision (the
baseline without the registry exclusion) was counted but not labelled; `numpy` and
`home-assistant` are absent; the labeller was the author of the detector (ambiguous
evidence scored live, which biases against the feature, the safe direction).

Data: `bench/orphan_modules_data/` (`projects.jsonl` the scan ledger, `sample.json` the
sample with its evidence fields, `labels.jsonl` the labels with the evidence behind each).
Code: `bench/orphan_modules_precision.py` (scan, sample, report) and
`bench/orphan_modules_label.py` (the oracle procedure).

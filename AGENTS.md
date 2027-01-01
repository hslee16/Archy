# Working on archy

Notes for a coding agent working *on* this repository. For using archy as a
tool, see [`skills/archy/SKILL.md`](skills/archy/SKILL.md) and the README.

## Hard rules

These are not situational. Follow them every time, whatever the task.

1. **Never push to `main`.** Branch and open a PR.
2. **Use `gh api` REST for GitHub.** `gh pr edit` and `--json` flags go through
   GraphQL, which can fail while still exiting 0.
3. **Run `uv run ruff check` with no path argument.** A per-file run passes
   while CI fails.
4. **Never hand-edit a derived header block.** Regenerate it with
   `uv run archy conventions . --emit-headers --write`.
5. **When CI fails, open the failing step's log, never the tally.**
6. **The CLI does not import MCP, and MCP does not import the CLI.** Put what
   both need in a module below them. The one allowed link is `src/archy/cli.py`
   launching the server for `archy mcp`. `archy check .` enforces this.

All six are equally binding, and their order carries no priority. The first
two come first because they go wrong quietly: a push to `main` skips review
without any error, and a GraphQL call can exit 0 having changed nothing.

The hard rules above apply to every task. The rules below apply whenever the
work is of the kind their section names. They were learned by getting it wrong,
and where one cites the failure it came from, use that to judge edge cases.
Where a rule below does not say which failure it came from, follow it as
written.

## Keep the roadmap current

[`docs/ROADMAP.md`](docs/ROADMAP.md) is the plan. Check it before choosing work.
When you file an epic, or ship, drop or reprioritise something it lists, update
the file in a PR, and after the merge refresh its copy in
[#1705](https://github.com/hslee16/archy/issues/1705).

**Leave `good first issue` tickets alone.** Outside contributors pick these up;
several have landed. Filing new ones is welcome, taking them is not.

## Before you push: run what CI runs

```bash
uv run ruff check          # NO path argument
uv run ruff format --check
uv run ty check
uv run pytest
uv run archy check .       # archy's own layer rules
uv run archy cycles . --strict
uv run archy contracts .      # transitive forbid rules, derived from archy.yaml
uv run archy conventions . --emit-headers --check   # derived headers still true
```

**`ruff check` with no path.** Running `ruff check some/file.py` is not the same
command and will pass while CI fails: a fixture directory with deliberately
unused imports broke the build twice in one session because it was only ever
linted per-file.

**`archy conventions . --emit-headers --check` is a gate too.** The headers in
archy's own modules are derived, so adding a public symbol or changing a mirror
set makes them stale, and CI fails. Regenerate with `uv run archy conventions .
--emit-headers --write`; never hand-edit a block, because the next regeneration
discards the edit and the point of the block is that it is not hand-authored.

**`archy check` and `archy cycles` matter as much as `ruff check`, `ruff
format`, `ty` and `pytest`.** archy gates itself, so a new fixture tree or bench
sample can introduce a real cycle or layer violation in a directory that is not
archy's code. Add such trees to `exclude:` in `archy.yaml`
with the reason, rather than weakening a rule.

**A new module goes in a layer in `archy.yaml` in the same change.** The layers
list archy's modules by name, so a new file is in none of them and no `forbid`
rule reads its imports. `archy check .` only remarks on that and exits 0: twenty
modules, two CLI renderers among them, sat outside every rule that way (#1874).
`tests/test_own_layers.py` fails until the module is placed.

**Some failures only appear in CI's environment.** The bench caches under
`bench/cache/` are gitignored, so a test that depends on one passes locally and
fails on the runner. Before pushing a test that touches one, move the cache to
a fresh directory, re-run the test, and restore it even when the test fails:

```bash
aside=$(mktemp -d /tmp/bench-cache-aside.XXXXXX)
mv bench/cache "$aside/cache"
uv run pytest path/to/test.py
mv "$aside/cache" bench/cache
rmdir "$aside"
```

Create a fresh directory each time: if the aside path already exists, `mv`
nests the cache inside it and moving it back restores the wrong layout. Replace
the test path with the test that touches the cache.

**Assert the invariant, not the message.** A test that checks *which*
precondition failed is asserting a fact about your laptop. Where the message
text is itself the contract, as with tool refusals, pin it; otherwise a test
must not depend on which precondition failed first.

**Open the failing check, never the tally.** A summary line saying "1 failed"
tells you nothing; `main` has been broken by merging on a green-looking count.
Fetch the job's failing *step*, then its log.

## Adding a gate or a payload field

![One change fans out to three surfaces: the CLI text output, the CLI JSON output and the MCP payload. Reaching only some of them is the defect that three consecutive review rounds of #371 each found again.](docs/assets/diagrams/three-surfaces.png)

**Wire it to every surface in one change.** Three at the time of writing:

- **CLI text:** the `_<cmd>_to_text` helper in `src/archy/cli_render_*.py`.
  The command wiring stays in the `src/archy/cli_*.py` command modules, which
  `src/archy/cli.py` imports to register on `main` (`mcp` alone is defined in
  `cli.py`).
- **CLI JSON:** the `_<cmd>_to_dict` payload, in the same `cli_render_*.py` files.
- **MCP payload:** the tool's return model in `src/archy/mcp_payloads.py`. The
  tool's function sits beside its work in the `src/archy/mcp_runs_*.py`
  modules, and the `_TOOLS` table in `src/archy/mcp.py` names, describes and
  registers it.

Confirm that is still current by picking an existing gate and grepping for
every site that renders it. A fourth surface would show up as a site that none
of those three patterns match. A presence check shipped to the CLI alone
left the MCP surface, the one agents actually call, reporting `passed=true` for
the exact case the check existed to catch. Three consecutive review rounds each
found one more surface it had been omitted from.

**Test the serialized form, not the attribute.** FastMCP sends `model_dump()`,
which silently drops plain `@property`. A test asserting
`payload.coverage.layers_present == 0` passed while the wire format carried
nothing at all. Use `@computed_field` for derived values that consumers need,
and assert on `model_dump()`.

**A verdict without a reason is not actionable.** `passed=false` with an empty
`violations` list is indistinguishable from a bug in archy. Whatever fails the
gate must also say why, in every format.

**A name that matched nothing is a refusal, not an empty result.** `archy_dsm`
with a mistyped `focus` returned `back_edge_count=0`, which a clean project also
reports, and `simulate` printed `overall +0.000` for an edge it never applied
(#625, #627). Raise, or put the unresolved state in the verdict itself
(`coverage`, `nothing_resolved`), and name the near misses with
`graph.suggest_modules`. It suggests and never accepts: resolving a bare `cli`
to one of `archy.cli` and every `tests.*cli*` module would be a guess. Search for
an existing ticket by the symptom ("empty", "exits 0"), not only the mechanism:
#556 already described the dsm case and a mechanism-worded search missed it.

**When you change a tool's error path, test mcp 2.x in its own environment.**
mcp 2.x used to drop a tool's `ValueError` text (#636, fixed). Expected
refusals (`ValueError` / `LookupError`, plus `LayerConfigError` and
`ScanTooLargeError`, which subclass bare `Exception` and are named in the tuple,
#793) are re-raised as `ToolError` at the tool boundary so the reason reaches
agents on both majors. Pin the exact message on the direct `mcp_runs.run_*` call
and through `_call_tool`. Use a separate environment so `uv run` cannot resync
it to the locked versions:

```bash
uv venv .venv-mcp2
uv pip install --python .venv-mcp2/bin/python -e ".[contracts]" "mcp>=2,<3" pytest pytest-snapshot
.venv-mcp2/bin/python -c "import importlib.metadata as m; print(m.version('mcp'))"
.venv-mcp2/bin/python -m pytest -m mcp_sdk -q
```

Confirm the installed `mcp` is 2.x before running the tests. The job runs that
marker, which `tests/conftest.py` puts on every test file that touches the MCP
surface (`tests/mcp_selection.py`), so nobody has to list a new file; the
hand-written list it replaced let #843's MCP test fail on 2.x unseen.

**The `import-linter range top` legs run `pytest -m import_linter`** (#1887), set
the same way by `tests/import_linter_selection.py` on every test file that says
"contracts". Keep code that imports import-linter or grimp in a `contracts*`
module, or a test could reach it without being selected; a test pins that.

**Bump `GRAPH_SEMANTICS` (`src/archy/scan_receipt.py`) when a change alters which
edges or cycles an unchanged tree produces, or how those are scored.** Baselines
record it, and `diff` tells the reader when the two differ so a change in archy is
not read as a regression (#1184, #1592). It is not the package version, and a change that only adds output does not
bump it.

## Tests that cannot fail

A green suite is not evidence a test works. Sixteen tests in this repository
asserted something true regardless of whether the code was correct, and two of
them were hiding a live bug: `edit_risk`'s exponent and the DSM back-edge
predicate could both be changed with all 1,218 tests passing (#438).

The three shapes, each of which shipped here:

- **Agreement between two things that share an implementation.** A test
  asserting `conventions --module` matches the graph became tautological the
  moment both were refactored onto one resolver (#437): break it and both break
  identically. Assert the ANSWER, not the agreement. Where cross-surface parity
  really is the property, derive the two sides independently, the way
  `test_greenfield_eval.py` shells out to the CLI on one side.
- **An expected value the code under test produced.** `project == mean(per_module)`
  was an algebraic identity of the implementation, true for every possible
  definition of reach (#439). Hand-work the number and put the arithmetic in the
  docstring.
- **A fixture that never reaches the branch.** A clamp tested on a graph whose
  value is never negative; a ranking checked where every fixture value is `0.0`,
  so it is sorted in both directions; a two-node graph where `edit_risk` is
  structurally zero. **Assert the fixture exercises the thing before asserting
  the outcome**, or the test quietly stops testing when the fixture drifts.

### Mutation tools

**Verify a test by mutating the code it covers and checking it goes red.**
Nothing else settles it. Reading is not enough, and this is not a counsel of
perfection: five consecutive review rounds each found a test the previous round
had just declared sound, including tests written specifically to close this
class of gap. `bench/mutate.py` does it in bulk:
`uv run python bench/mutate.py --since origin/main` limits it to the lines a
branch changed, and `uv run python bench/mutate.py --files src/archy/x.py`
covers named files; by hand is fine for one test. `bench/mutmut_run.py` does it
with mutmut in a throwaway copy, in minutes where `mutate.py` takes hours, and
it mutates kinds `mutate.py` has no operator for (a swapped method, a dropped or
`None` argument, `or True`, `continue` to `break`): run
`uv run python bench/mutmut_run.py --since origin/main` or
`uv run python bench/mutmut_run.py --files src/archy/x.py`. It needs Python
3.12+ (it makes its own environment) and a list of tests that fail only inside
mutmut's copy, `bench/mutmut_deselect.txt`: when a run stops at "failed to
collect stats", add the test there with the reason. On macOS some mutants end as
a real `SIGSEGV` (exit code -11) in mutmut's forked worker, about a quarter of
those in `cycles.py`, `coupling.py` and `score_compare.py` and most in the
functions that run `git` (#1423); they are reported as not measured, the run
exits 1, and they are not a clean result: use `mutate.py` for those functions.
Neither `mutate.py` nor `mutmut_run.py` is a CI gate (#1388).

### Traps when mutating

Three traps worth knowing before you mutate anything:

- **An inert mutation proves nothing in either direction.** Reversing a
  topological sort on a 3-cycle changes nothing, because one SCC orders its
  members alphabetically, and a test that "survives" it has not been shown to be
  blind.
- **Clear `__pycache__`.** A reordering mutation keeps the file's byte length, so
  a stale `.pyc` can survive the restore and make a clean tree report the
  mutated behaviour.
- **A mutation that did not apply is inert too.** A helper whose replacement
  string fails to match leaves the tree unmutated and the suite "survives"; make
  the helper exit non-zero when the match is missing, and read its "applied"
  line. That happened once in #633. In the same PR one test could never fail,
  though its mutation applied, because it named `os.path` as an external node
  when external nodes are top-level names (`os`, `requests`).

Remaining known cases are filed as #440, #441 and #442.

### Refactor checks

**A refactor's own check is `bench/equivalence.py`.** Run it before pushing any
refactor that is meant to change no output: `uv run python bench/equivalence.py --base
origin/main`. It runs a catalogue of commands and `run_*` calls
(`bench/equivalence_scenarios.json`) on a clean `git worktree` of the base ref and on
the working tree, with the hash seed pinned and only the checkout paths normalised,
and diffs stdout (a call's `model_dump_json`), stderr and exit code. It refuses a run
where every scenario errors, because two identical usage texts match vacuously, and it
lists the scenarios that did not reach a result. A match proves identical output on
those inputs and nothing about branches no scenario reaches, so add the scenario that
reaches the branch you touched before trusting it. After changing the harness or the
catalogue, run it with `--canary`: it must report one deliberate behaviour change.

## Review findings

Reviews here regularly find real bugs, not just style. When a round finds
something substantive, run another round after fixing. `min_layers_present`
(#123, PR #371) needed four rounds, and rounds two, three and four each found a
distinct real defect: the gate missing from the MCP surface, the JSON output not
saying why it failed, and `model_dump()` dropping the reason entirely.

**Pre-existing findings get filed, not folded in.** Widening a PR to fix code it
did not touch makes the diff harder to review and buries the actual change.
Precedent, all split out of unrelated PRs and all still readable as standalone
tickets: #317 (duplicated empty-package setup in the CLI tests), #318 (the
repeated Click bound-check validations), #335 (two duplicated text-renderer
blocks in `cli.py`). **Check for an existing ticket first** - it is easy to
file a duplicate of something a contributor is already working on.

## Measurement and benches

Read [`docs/WHAT_DIDNT_WORK.md`](docs/WHAT_DIDNT_WORK.md) before proposing any
study. Most pre-registered claims measured here have come back null, and the
write-up explains what each result does and does not license. The delivery line alone
now stands at **six interventions, none positive**, two of which were measured
as costing MORE than their control. A seventh idea for pushing a fact at the
model needs a reason it differs from those six.

**Build and validate the measurement before spending agent time.** Live agent
runs are the only expensive part of any bench here. Every harness bug found
during a paid run is a run wasted, and the arm-B pilot found five plumbing bugs
that would each have cost the whole batch had they not been caught by a
one-task smoke run first.

**Anything that spends agent time must checkpoint per unit and resume.** A run
is hours long, and the failure modes are ordinary: a stalled subprocess, a usage
limit, a laptop sleeping, a crash in the scorer, someone pressing Ctrl-C. Copy
the shape from `bench/_supervise.py` and `bench/q1b_run.py` rather than inventing
one, because each rule in it was paid for:

- **One ledger row per completed unit, appended with its newline in a single
  write.** Two writes leave a window where a crash merges the next row into the
  torn one and loses both.
- **Only `status="ok"` counts as done.** Rows recorded as `error` or `stalled`
  are retried on the next run, which is the safe direction.
- **Retry stalls, never results.** A non-zero exit from the agent is a real
  outcome; re-rolling it selects for runs that happened to succeed and biases
  the sample.
- **A crash in one unit must not end the loop.** Record it and continue, or one
  bad task costs a batch that has already run for hours.
- **A usage limit is not a result.** It is a fact about the account, so wait and
  retry the same unit; recording it as an outcome would put your subscription
  into the measurement.
- **Interrupts exit cleanly and say how to resume.** Everything already written
  survives; only the in-flight unit is lost.

`tests/test_q1b_run.py` pins all of this. A bench without it will eventually eat
an afternoon and produce nothing.

**Pre-register the thresholds, including the ones that kill your idea.** Write
them into the repository before running. `p_B <= 10%` and the four decay nulls
were committed in advance, which is the only reason reading them afterwards was
honest. **Do not reinterpret a threshold to keep a signal alive.**

**Pilot the control arm before you fix a threshold against it.** #369 set its
win condition at +25 pp from a control rate inferred from a paper. The measured
control rate was 88%, which caps the largest possible effect at +12, so the win
was arithmetically unreachable before the run started and the treatment scoring
a perfect 100% still could not reach it. Five control runs would have shown that
for about an hour of agent time. "Validate the measurement before spending agent
time" covers the design parameters, not just the harness.

**Audit results for artifact-shaped numbers before believing them.** A metric
that is exactly `0.0000` for every repository, or an implausibly high count, is
an artifact until proven otherwise. The decay study carried six such artifacts,
and **every one of them biased toward the answer the study wanted**: it would
have reported 57% where the truth was 11%.

**Unmeasurable runs are dropped, never scored clean.** Counting a run that could
not be analysed as a pass biases the rate by exactly the runs that broke.

**Isolate `/tmp` per run, and setting `TMPDIR` is not enough.** Agents build
reproduction fixtures at hardcoded ABSOLUTE paths (`/tmp/repro`, `/tmp/repro2`),
so they write outside whatever `TMPDIR` says. Those fixtures persist, and a
later cell finds the work already done and says so in its own reasoning: *"the
`top/` directory is a leftover from a previous evaluation session"*. Audited
across 181 archived transcripts, **42 (23%) show cross-run artifact discovery**,
rising to 43% on the most-used card, and that is a floor because it counts only
the cells that remarked on it.

This breaks repeats' independence, so `n` was never the `n` claimed, and it
biases *later* cells rather than distributing evenly. Worse, it preferentially
hands over the expensive part: building the reproduction. Quarantine `/tmp`
before each agent starts, and state whether a result is pre- or post-isolation
rather than pooling the two.

**A treatment must be verified present from the SUBJECT's record, not the
harness's intent.** One arm was void because the harness deleted its own
treatment before the agent started, while an inline guard grepped a POOLED
transcript archive and so reported the treatment present in control cells too.
Both bugs pointed the same way: toward believing the run happened. Confirm from
the model's own session (the headers arm showed 15/19/23 `archy:owns` hits in
its own transcripts; the control showed 0/0/0).

## Config and rules

**A rule set that cannot fire looks exactly like a clean codebase.** Two shipped
bench configs had patterns matching one empty `__init__.py` instead of a
338-module package, so every rule in them was dead and `check` exited 0. Layer
patterns are `pkg.**`; a bare `pkg` matches only an exact dotted name, not its submodules.

Whenever you author rules for a codebase, **canary them**: add one deliberately
violating import, confirm exit 1, revert. `bench/q1b_layers_check.py --canary`
does this for the bench configs.

## Git and GitHub

- Hard rules 1 and 2 above apply here: branch and open a PR, and use `gh api`
  REST.
- Merging a stacked PR with `--delete-branch` auto-closes its child, and a
  closed PR's base cannot be retargeted.

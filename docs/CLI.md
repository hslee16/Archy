# Command reference

What each `archy` command does, its flags and its edge cases. Layer rules and contracts are in [`docs/CONFIGURATION.md`](CONFIGURATION.md), CI setup and [exit codes](CI.md#exit-codes) in [`docs/CI.md`](CI.md) and the MCP server in [`docs/MCP.md`](MCP.md).

All examples use the installed `archy` command. Without an install, prefix them with `uvx` (e.g. `uvx archy graph .`); from a checkout of archy, with `uv run`.

## Untrusted repositories

Some inputs a repository controls are refused or skipped, custom contract types need
`ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES=1`, and `--since` never fetches into a partial clone: see
[SAFETY.md](SAFETY.md#repositories-you-do-not-trust).

## All commands

| Mode | Command |
|---|---|
| Inspection | `archy graph`, `archy cycles` |
| CI governance | `archy check` (reads `archy.yaml`; `--contracts` nests the transitive import-linter verdict in the same output, reported, never gated) |
| Transitive contracts | `archy contracts` (reads `.importlinter`, `setup.cfg`, `pyproject.toml` or `importlinter.toml` (canonical) or falls back to `archy.yaml`; requires `archy[contracts]`) |
| One-shot score | `archy score` |
| Trended score | `archy score --record` + `archy trend` |
| Refactor priority | `archy hotspots` (CC x git churn; `--functions FILE` ranks the functions inside one file by complexity x commits behind their lines, via `git blame`), `archy what-to-refactor-next` (`--lens fused\|behavioral\|structural`, default fused hotspots + edit-risk) |
| Per-function smells | `archy health` (excess parameters, large methods, deep nesting, complex conditionals, complex methods by CodeScene's count, Bumpy Road, and files whose mean complexity is high (Overall Code Complexity), each with the measured value and threshold; `--file`, `--since REF`, `--include-tests`, `--churn` for findings per commit; `# archy: disable=<smell>` above a function lists its finding under `suppressed` instead of dropping it; advisory, not a score axis) |
| Duplicate detection | `archy duplicates` (two-tier: likely duplicates vs demoted variants - same-class/boilerplate/test/vendored; opt-in `--near-miss` adds a lower-confidence Type-3 tier; advisory, not a score axis) |
| Pre-edit simulation | `archy simulate . --add SRC:DST --remove SRC:DST --move SRC:NEW` (what a proposed import change, or a module or package move or rename, does to cycles and the score, before you write it, and why an axis did not move where the graph establishes it; text and JSON). `--move` takes a module name or path and the new module name, rewrites every import of it first, and lists what it cannot rewrite faithfully (relative imports, imports in a package `__init__.py`, `import_module` strings, `pyproject.toml` script and entry point targets, a new directory it gives no `__init__.py`, a use that no import statement shows, such as `pkg.b.X` after `import pkg` or `pkg.Y` after `import pkg.b`, and a file whose source it could not read for such uses) as unresolved, with `coverage` `partial`; strings that make no edge, such as `mock.patch` targets, are not found. A cycle or violation that a move only renames is the same one, listed as neither resolved nor new. A module that a layer pattern names by its old name (`shop.util`, `shop.util.*`; not a place above it such as `shop.core.**`, nor a floating `**.util`) keeps that layer, and the pattern is listed as a site to edit |
| House style | `archy conventions` (naming families by home module, kind families by transitive base, `NAME = Ctor(...)` registries, mirrored surfaces, a gate inventory kept separate from user-error exits, model census, and the members a project's own `__all__` or docs leave out - derived from the source, so an agent stops guessing conventions; advisory, exits 0 on a successful report, and `--module NAME` switches to a complete, unranked lookup on one module - what it imports, what imports it, and whether it was set aside - which answers a negative the ranked report cannot; `--emit-headers` derives a per-module block (what it owns, what mirrors it, whether a finding here gates) from that same report and prints it, `--write` puts it in the module docstring (exiting 1 and naming any module whose docstring cannot hold it), and `--check` exits 1 when one is stale and 2 when the path holds no module to check) |
| Change coupling | `archy coupling` (module pairs that co-change in git history but share no import/call edge - hidden dependencies; source-only, advisory) |
| CI impact lookup | `archy affected` (`git diff` -> impacted modules + tests) |
| Human-facing export | `archy render --view dsm\|trend` (one self-contained HTML file: no JS, no CDN, offline, byte-stable) |
| Pre-task briefing | `archy brief` (one screen composing conventions, layer coverage and the gate inventory for an agent to read BEFORE it starts, plus optional `--contracts`; advisory on content, exits 2 for an oversized scan) |
| MCP server | `archy mcp` (cached: warm graph builds in seconds even on 10k+ module repos) |
| Parse cache | `archy index sync` / `archy index clear` (persistent `.archy/index.db`; transparent under the MCP server) |
| Agent install | `archy install` / `archy uninstall` (auto-detect Claude Code, Cursor, Codex, opencode, Continue, Copilot CLI, Gemini CLI; wire in or cleanly remove the MCP server) |

## Inspect the graph

```bash
archy graph path/to/project --internal-only
archy graph path/to/project --format json > graph.json
archy graph path/to/project --format dot | dot -Tsvg > graph.svg
```

A reader that closes early, such as `archy graph ... | head -1`, makes archy exit 141 (as if by SIGPIPE) with nothing on stderr. That is deliberately not exit 1: `check`, `cycles --strict` and `diff --strict` use 1 for a finding, so a truncated pipeline must not read as a failed gate. `archy mcp` keeps its stdio transport and is unaffected.

## Find import cycles

![Three modules ranked by dependency depth, where pkg.a imports pkg.b and pkg.b imports pkg.c, and a back-edge from pkg.c to pkg.a closes a cycle.](assets/diagrams/import-cycle.png)

Ranking the modules is what makes a cycle visible: every ordinary import points down a rank, so the one edge pointing back up is the entire finding.

Tarjan SCCs of size >= 2, plus self-loops (a module importing itself). Use `--strict` in CI to fail on any cycle.

```bash
archy cycles path/to/project
archy cycles path/to/project --format json
archy cycles path/to/project --strict
archy cycles path/to/project --strict --exclude-type-checking
```

The usual way to break an import cycle is to move the back-import under `if TYPE_CHECKING:`, where it never runs. By default archy still counts that edge, and a cycle that has such edges says so (`type_checking_edges` in JSON). `--exclude-type-checking` (or `exclude_type_checking_imports: true` in `archy.yaml`; the flag overrides it either way, `--include-type-checking` turns it back off) leaves them out. It is opt-in so exit codes do not change. With it on, the output reports how many edges it excluded, and `--format json` becomes `{"cycles": [...], "excluded_type_checking_edges": N, "modules_scanned": M, ...}` so an exclusion that empties the list still shows. An import counts as guarded when its branch never runs: the body of `if TYPE_CHECKING:` in any of its spellings (`typing.TYPE_CHECKING`, `typing_extensions.TYPE_CHECKING`, `import typing as t` then `t.TYPE_CHECKING`, `from typing import TYPE_CHECKING as TC`, in parentheses, or joined by `and`; a renamed flag counts when the module imports it outside any function or class, and no import anywhere in the file binds that name to something else), an `elif TYPE_CHECKING:`, the `else:` of `if not TYPE_CHECKING:`, and a `def` inside any of those. The `else:` of `if TYPE_CHECKING:`, a test archy cannot prove false, and an edge that an import that runs also supports stay in. So does an edge that a call supports, when the call runs and a runtime import binds the name it starts from; a call under the guard, or through a name only the guard imports, does not make the edge a runtime one. `archy check` layer rules have their own key, [`forbid_exclude_type_checking_imports`](CONFIGURATION.md#layer-rules-archy-check), and the score's acyclicity axis is unchanged.

`cycles` lists import-time cycles first. A cycle whose every path crosses an import inside a function, a PEP 810 `lazy import` or `if TYPE_CHECKING:`, is labelled `(deferred: no import-time path)` with each such edge marked `[deferred]`; JSON and `archy_cycles` carry `import_time`, `deferred_edges` and a per-edge `deferred`. It is a label and an ordering only: a deferred cycle is still coupling, and the default cycle count, `check`, the score and the ratchet do not change. With no function-level or lazy edge the label is `(no import-time path)`. One limit: a module reached only through a runtime `import` of its package and an attribute read, while the direct import of it is under `TYPE_CHECKING`, is not seen as an import-time edge.

## Compute a quality score

Composite of modularity, acyclicity, depth, equality, and complexity (geometric mean of five axes). See [`docs/SCORING.md`](SCORING.md) for formulas and how to interpret the breakdown. These five axes were chosen after surveying ~15 alternatives from the package-metrics literature (Martin's `I`/`A`/`D`, Lakos's NCCD, MacCormack propagation cost, Structure101 fat/tangle, reflexion models, cognitive complexity, hotspots, logical coupling, dead/duplicate-code detection); Martin's `I` and the Stable Dependencies Principle check are also shipped as a per-module diagnostic and an `archy check` rule. See [`docs/research/RESEARCH_METRICS.md`](research/RESEARCH_METRICS.md) for the full validation, what was shipped, and what was deferred and why.

```bash
archy score path/to/project
archy score path/to/project --format json
```

Below the axes, `score` shows what sets `depth`: one longest import chain (each cycle counts as one step), how many chains tie, and how many of those start in a test. JSON and `archy_score` carry it as `depth_chain` (null at depth 0), and `diff` adds it when the depth axis moved. It states facts and does not say the depth should be lowered or which import to remove.

## Track score over time

Persist per-commit scores to `.archy/history.jsonl` and chart the trend.

```bash
archy score path/to/project --record
archy trend path/to/project
archy trend path/to/project --last 30 --format json
```

## Regression gate

Fail if the current score drops more than `--strict-tolerance` (default 0.02) below the most recent recorded run of the same scope (`--internal-only` or `--all`).

Known matching rows take precedence over legacy rows, regardless of order. If no match exists, the newest legacy row is used with a `scope unknown` reason. History containing only the other scope fails with recording advice, or passes and seeds the scope with `--record`; empty history passes without a comparison. New rows store `internal_only`; old rows read as `null`. Trend text, JSON, MCP history and HTML label each row's scope, and a window holding both scopes omits sparklines and charts.

```bash
archy score path/to/project --strict
archy score path/to/project --strict --record           # check, and record if it passed
archy score path/to/project --strict --strict-tolerance 0.0
```

### Regression-gate semantics

`--strict` reads the most recent same-scope row from `.archy/history.jsonl` (with the legacy fallback described above). Drops beyond the tolerance fail with exit code 1. The default tolerance (0.02) matches the threshold sentrux's `gate` uses. This gives archy parity with sentrux's regression-gate use case while keeping the long-term JSONL history for `archy trend`.

With `--strict --record`, a run that fails the gate records nothing, so the same command on the same tree fails again; to accept the lower score as the new baseline, run `archy score --record` without `--strict`, with the same `--internal-only` or `--all` as the gate (a row of the other scope does not move its baseline). What the gate bounds is the step since the last recorded row, not the distance from a fixed point: a series of drops each inside the tolerance passes. Record on the default branch only, so that a branch is compared with what was merged and not with its own earlier runs.

## Compare with a git ref

```bash
base=$(git merge-base origin/main HEAD)   # where this branch left main, not main's tip
archy score path/to/project --compare-to "$base"
archy score path/to/project --compare-to "$base" --format markdown   # for a pull request or job summary
```

Lists what was added and resolved since the ref (cycles, layer, stable-dependencies and required-reach violations, function smells), matched the way `diff --since` matches them (an old cycle now inside a larger one is listed as such, not as resolved), then the score change per axis. A resolved cycle or layer violation whose module is no longer scanned is marked `(no longer scanned: ...)`; JSON lists those modules in `comparison.cycles.removed_modules` and `comparison.violations.removed_modules`. An overall change within 0.0005 is `no change`; a drop beyond the default strict tolerance is named `regression`. A drop equal to it is a `slight drop`. It is a report: the exit code does not depend on what it finds, so it cannot be combined with `--strict`, `--strict-tolerance`, `--record` or `--all`. Both sides are scored by the archy you run. A ref that is not an ancestor of HEAD is compared as asked, with a note, and a file that either side could not read puts a caution beside the verdict (`verdict_caveat` in JSON and MCP).

When the internal graph only gains imports, a higher overall score gets the verdict `rose`. Even an unused import can raise the [score](SCORING.md#aggregation). The comparison notes explain the rise. The numbers and gate thresholds stay the same.

A base that cannot be compared (no Python module in the project folder at the ref, or a tree there that cannot be scanned) says `not compared` and why, and shows the current score only. A ref that is not a commit, such as one a shallow CI clone does not have, is an error. `--format json` carries the same under `comparison`, as does MCP `archy_score(compare_to=...)`.

## Blast radius

List internal modules that transitively depend on a given file. Useful before refactoring or removing a module.

```bash
archy impact path/to/project --file app/libs/db.py
archy impact path/to/project --file app/libs/db.py --file app/services/auth.py --format json
```

Both `impact` and `affected` follow implicit package-initialization edges, so
changes to `__init__.py` or its dependencies reach tests importing submodules.
Each implicit edge counts as one hop against `affected --depth`, when you pass it. Impact chains
label these hops `implicit: package_init` instead of citing a source line.

## Affected tests (CI gating)

`archy affected` is the CI-shaped cousin of `archy impact`: given changed files, it returns the impacted modules pre-classified into tests and other downstream code. It follows the full reverse closure. The closure is of imports archy can read: a module loaded by a computed `importlib.import_module(name)` call is not followed, so the list can leave out a test that reaches the changed code only that way, and nothing in the output says so yet ([#1911](https://github.com/hslee16/archy/issues/1911)). In a study of 500 commits of ten projects, 2 of the 13 selections under half the suite that could be judged left tests out this way (one cause, one project, three test files), and all 50 commits of one project were refused for module names that map to more than one file ([result](research/AFFECTED_RECALL_RESULT.md)). `-d N` / `--depth N` is an opt-in bound, and the output then says how many tests and modules lie beyond it (a `#` line in text and on stderr with `--quiet`; `tests_beyond_depth` and `modules_beyond_depth` in `--json` and MCP). Up to v0.62.0 the default was `--depth 5`. Pipes naturally from `git diff`:

```bash
git diff --name-only HEAD | archy affected . --stdin
archy affected . --since origin/main   # the changed files come from git, no pipe
archy affected . src/foo.py --filter "tests/integration/**" --json

# Run pytest on the selection (bash or zsh).
(
  set -o pipefail
  tests=$(mktemp) || exit $?
  trap 'rm -f "$tests"' EXIT
  git diff --name-only HEAD | archy affected . --stdin --quiet --print0 >| "$tests" || exit $?
  if [ -s "$tests" ]; then
    {
      # stdin is already open, so remove the file before pytest starts.
      rm -f "$tests" || exit $?
      xargs -0 pytest
    } < "$tests"
  fi
)
```

`--since REF` reads the changed set from git itself: everything that differs between REF and the working tree (commits since REF, uncommitted edits and untracked files). A file git deleted, or the old name of one it renamed, is reported as `deleted` and never guessed to be a typo. A non-Python file counts too, so `affected.run_all_when_changed` can match `pyproject.toml`. It cannot be combined with FILES or `--stdin`, a REF that is not a commit is refused with the reason, and the MCP `archy_impact` takes the same `since` with `mode='affected'`.

A symlinked `.py` file is selected by the rules in [CONFIGURATION.md](CONFIGURATION.md#symlinked-py-files), which also lists what `affected` cannot see through a link.

A file outside every package is named beside the package it sits next to (`packages/alpha/tests/test_core.py` is `tests.test_core`). When two such files would get one name, as in a flat-layout workspace, each is named by its path from the scan root instead (`packages.alpha.tests.test_core`), along with the rest of that member's `tests/` tree; `tests.helpers` written anywhere in that member means its own. Such names can therefore change when a second member joins the scan.

In a uv workspace (`[tool.uv.workspace]` in the root `pyproject.toml`), `affected` also names the members the change reaches, by project name, as `workspace_members` in `--json` and MCP and a `Workspace members reached:` block in text (a `#` line on stderr with `--quiet`): `archy affected . --since origin/main --json | jq -r '.workspace_members[]'` feeds a per-package matrix of `uv run --package NAME pytest`. A member counts when it owns a changed, impacted or test module, or a changed `pyproject.toml` or deleted file; a change that selects the whole suite reaches every member. The list is empty outside a workspace.

`--quiet --print0` ends each output path with a NUL byte, so `xargs -0` keeps a path containing spaces together. Avoid piping quiet output directly to `xargs pytest` or `xargs -0 pytest`. With no selected paths, GNU `xargs` can invoke `pytest` with no arguments, which runs the whole suite. The temporary file preserves the NUL bytes and lets the block check for an empty selection before invoking `xargs`. On an empty selection the block runs no test and exits 0, which is not a passing test run. `--quiet` may write nothing to stderr there (a changed module that no test imports), so run without `--quiet` to see why. With no changed files at all, `archy affected` exits 2 and so does the block.

Relative changed paths are tried under `PATH` first. If missing there and `PATH`
is inside a git work tree, archy retries at the git root and uses the file if it
exists there and lies inside `PATH`. This accepts git-root-relative paths such as `services/api/pkg/a.py`
with `archy affected services/api --stdin`. Then the current directory is tried the same way, so a path tab-completed from a parent of `PATH` (`archy affected proj proj/pkg/m.py`) works. A file typed as an argument that exists relative to the current directory but outside `PATH` is refused with that reason (exit 2), not called deleted, unless an `affected.run_all_when_changed` pattern in `archy.yaml` matches it (a root lockfile, say); paths piped on stdin are exempt. Without git or outside a work tree,
paths stay relative to `PATH`. Alternatively, run `git diff --relative --name-only
HEAD` from `PATH` to produce project-relative paths. `archy impact` and MCP
`archy_impact` resolve their changed files the same way.

The tests to run include a changed test file itself, and a changed `conftest.py` selects the test files in its directory and below. A `conftest.py` archy does not scan (for example a root one in a `src/` layout) is reported as unresolved and selects nothing. When a changed `conftest.py` applies to every test file, the output says so (`whole_suite_reason` in `--json` and MCP, a `#` line on stderr with `--quiet`). A selection holding only changed files not named `test_*.py` or `*_test.py` (a helper under `tests/`) carries the same `empty_caveat` as an empty one.

Both `impact` and `affected` report `opaque_sites_outside` separately from `opaque_sites`: unreadable runtime import sites outside the static selection may hide dependents of the changed modules. The list is capped, with `opaque_sites_outside_omitted` reporting the rest. Written prefix matches are ranked first, not resolved as edges or used to select extra tests. `opaque_sites_caveat` qualifies the static selection as a lower bound when this matters. The warning is included in text, JSON and MCP; quiet affected sends it to stderr.

**Files that select the whole suite.** A lockfile, `pyproject.toml`, a shared data file or a settings file read by string can break any test and has no import edge. List them in `archy.yaml`:

```yaml
affected:
  run_all_when_changed:
    - pyproject.toml
    - uv.lock
    - "tests/data/**"
```

There is no default list: without this key such a file stays in `unresolved` and selects nothing. When a changed file matches (deleted files included), every test file archy found is selected, `--depth` notwithstanding, and `--filter` still decides what a test file is. The text output and `--quiet` (on stderr) name each file and pattern; `--json` and MCP carry `run_all`, `run_all_matches` and `whole_suite_reason`. A matched file is not also listed as unresolved or deleted. Patterns are relative to the directory holding `archy.yaml` (for a project below it, a path missing under the project is also read from the git work-tree root, so a root lockfile still matches; a relative path that exists under the project means that file), match whole files, and use `*` (within one directory), `**` (any number of directories, as a whole segment) and `?`; a directory is written `dir/**`. Syntax that could never match (`[`, `{`, `!`, a leading or trailing `/`, `..`) is refused. A pattern that matches no file on disk and no changed file is reported (`run_all_unmatched_patterns`), since a misspelled one otherwise looks like a change that needed no run. A match is always the whole suite, never only the tests beside the file. An older archy refuses the `affected` key as unknown.

Test classification defaults to pytest conventions (`test_*.py`, `*_test.py`, anything under a `tests/` directory); override with `--filter <glob>`. A filter that matches no file in the graph is a refusal (exit 2) rather than an empty selection, and it ends with a `did you mean` when a directory is close. A `tests/` with no `__init__.py` beside a `src/` layout is scanned (test files outside a package are named from the scan root, as in a flat layout), so `affected` selects them; other `.py` files outside every package (`docs/conf.py`, `noxfile.py`, `examples/`) are still not in the graph, and a filter that names only those is refused. Internal modules only; vendored or third-party code is not traced.

A file that matches no module is listed as unresolved, with a `did you mean` when a current module is close. That includes a mistyped `.py` path, which is no longer reported as deleted; a path with no near miss still is. When no file resolved, the headline reads `# nothing analysed: none of N file(s) resolved to a module, so no tests were selected` instead of `0 test(s)`. `--quiet` names every unresolved file on stderr, including when other files resolved and tests were selected. `--json` and MCP carry `unresolved_hints`, `nothing_resolved`, and `partly_resolved` (some files resolved and others are in `unresolved`, so the selection is partial; deleted files do not count here and are listed in `deleted`).

## Design Structure Matrix (`archy dsm`)

The DSM puts modules on both axes in a chosen ordering, and cell `(row=source, col=target)` is non-empty when source imports target. Reading positionally exposes properties any single scalar would hide: block-diagonal cohesion under community grouping, below-diagonal back-edges under topological ordering, off-block layer leakage under layer grouping. Visualization-only ([`docs/research/DSM_EMPIRICS.md`](research/DSM_EMPIRICS.md) for why no scalar joins the score).

```bash
archy dsm path/to/project --group community     # block-diagonal orientation
archy dsm path/to/project --group topological   # back-edges sit below the diagonal
archy dsm path/to/project --group layer --weight calls   # cross-layer call traffic
archy dsm path/to/project --focus pkg.module --focus-depth 1   # focal neighborhood
archy dsm path/to/project --format json > .archy/dsm-before.json
# ... edit code ...
archy dsm path/to/project --group topological --diff .archy/dsm-before.json
# prints the added edges that close a cycle
```

In the diff, `new_back_edges` lists an added edge when its two modules share a
strongly connected component after the edit and would not without the edges the
edit added, whatever the ordering. Self-loops are left out. The cell lists index an ordering the JSON does not carry, so each has a named twin in the same order: `added_edges`, `removed_edges`, `weight_changed_edges` and `cycle_closing_edges` (`source`, `target`, `weight`). Use the same filters
for both snapshots; a `--focus` neighbourhood can still move with the edit and
show old edges as added. `back_edge_count` stays a layout measure.

`archy dsm` refuses ASCII rendering for projects larger than `--max-nodes` (default 80) with an actionable error pointing at `--focus`, `--package`, or `--format json`.

## Static HTML export (`archy render`)

Every other archy surface targets the agent. `archy render` targets the human reviewing what the agent did: a single self-contained HTML file to attach to a PR, drop in docs, or open offline. No JavaScript, no CDN, no vendored bundle, no server, and byte-stable for a fixed input, so two exports diff cleanly.

```bash
archy render path/to/project --view dsm --out dsm.html     # the matrix, flagged cells in red
archy render path/to/project --view dsm --group topological --out cycles.html
archy render path/to/project --view trend --out trend.html # five axes over .archy/history.jsonl
archy render path/to/project --view dsm                    # HTML to stdout
```

What red means follows the ordering you asked for, because only one ordering encodes it: under `--group=topological` red is a back-edge (a cycle seed), and under `--group=community` or `--group=layer`, where block order is not a dependency order, red is an edge crossing a block boundary. The DSM view refuses matrices larger than `--max-nodes` (default 300) rather than writing an unreadable file.

There is no `graph` view. A node-link diagram is the one view that needs a vendored layout engine, and it is also the lowest-signal of the three; it stays deferred behind a usage signal (see [`docs/SPEC_VISUALIZATION.md`](SPEC_VISUALIZATION.md)).

## Snapshot and diff (agent feedback loop)

Capture a baseline at the start of an editing session, then diff after edits to see exactly which cycles or layer rules changed. See [`docs/AGENT_LOOP.md`](AGENT_LOOP.md) for the full playbook (also available via the MCP server's `loop` prompt).

```bash
archy snapshot path/to/project   # writes .archy/baseline.json
# ... edit code ...
archy diff path/to/project       # risk-weighted summary + score deltas + added/resolved cycles & violations
archy diff path/to/project --since HEAD   # no snapshot: compare with the project as git has it at HEAD (or any ref)
```

A resolved cycle or layer violation whose module is no longer scanned (deleted, renamed, moved or newly excluded) is marked `[no longer scanned: ...]`, and JSON lists those modules in `removed_modules`: deleting a module clears its cycles and layer violations too, and the diff does not judge which happened. `score --compare-to` marks the same rows `(no longer scanned: ...)`; `simulate` never does, because a planned move deletes nothing. A baseline file written before module lists were recorded marks nothing.

`--since REF` reads the baseline from git into a temporary directory, so there is nothing to forget to snapshot and your working tree and index are not touched. A ref that is not a commit, or a path outside git, is refused. Where the ref had no Python module under PATH, `baseline_empty` is true, `score_delta` is null and `--strict` refuses, since there is nothing to ratchet against. The ref's code is judged by the `archy.yaml` you have now, so a rule you have just added or tightened does not report imports the ref already had; a rule you removed or narrowed still fails `--strict`, and so does an `exclude:` entry you added, also in a project's first `archy.yaml`. With `--strict` the ref is the ratchet's baseline, so `archy diff --since origin/main --strict` fails on a cycle or layer violation the branch adds, with no committed baseline file; it cannot be combined with `--baseline`. The MCP `archy_diff` takes the same `since` and `strict`.

When the internal graph only gains imports, `diff` and `simulate` show score rises as deltas and explain why in the summary. Resolved findings still count as improvements. Older full snapshots lack edge identities, so use `--since` or take a fresh snapshot before editing to get this distinction.

A `--strict` PASS does not claim layer violations when none could have been found. With no `archy.yaml`, no `forbid` rule, no governed internal edge (a mistyped layer pattern, say), or no `forbid` rule with modules in both its layers, it says layer violations were not checked and why, without changing the exit code. The verdict (`strict` in `--format json` and the MCP payload) carries `layers_not_checked`, `forbid_rules_checkable` out of `forbid_rules` (the claim needs only one, so compare them), and under `coverage` the facts `archy check` reports (`edges_governed`, `empty_layers` with `empty_layer_hints` naming the module a mistyped pattern probably meant, `governs_nothing`). When a layer names a package exactly and its submodules are left unlayered, the verdict also says so and suggests the `pkg.**` pattern.

`diff` also lists a cycle that was already there, had no loop of import-time edges and now has one (`cycles.became_import_time`, say when a function-level import was hoisted), or the reverse (`cycles.became_deferred`); an import inside a function or under `if TYPE_CHECKING:` does not run at import time, and a second such loop in a cycle that already had one is not listed; neither fails `--strict`, and a baseline written before archy recorded this lists neither. `simulate --add` over an import made only inside a function is applied, not called a no-op.

`diff` also lists the function smells (the five `archy health` detects, test files included; with `--since`, only files git tracks or would add) that were `gained` and `cleared` since the baseline, in the text output, in `--format json` under `smells`, and in the MCP payload. By default it is a report only: it changes neither `--strict`'s `passed` nor the exit code (`--format github` shows each as a warning annotation). `--strict --strict-smells` (MCP `strict_smells`, Action input `strict-smells`) also fails on a gained smell, with each one listed in `strict.findings`; if the baseline cannot compare smells the verdict says so in `strict.smells_unchecked` and the other gates decide. Gained and cleared findings are never netted, and a pair marked possibly moved still counts. A function is recognised by a fingerprint of its body and its parameter names: moving it is not a new finding when the qualified name is also the same, and neither is renaming it unless the body is trivial (no branch, call, block or nested def, such as `pass`, `...` or `return None`). One edited in place keeps its findings by file and function name. A function moved or renamed AND edited (body or parameters) in the same change shows as one cleared and one gained (when the smell, function name and parameter names match across two files, both are marked `(possibly moved)` and listed under `possibly_moved`, and neither is dropped), and two functions with the same non-trivial body and parameter names cannot be told apart, so deleting one and adding the other reads as a rename. A finding that grows (a longer Large Method) is not new. It is listed as worsened, with both values (`worsened` in the JSON `smells` block), and fails nothing. Where several edited functions in one file share a name, none is listed, since which grew is unknown. A finding hidden by `# archy: disable=` is listed under `newly_suppressed`, not as cleared; the summary headline then says `smells newly suppressed N` and the text smells line counts them. A suppression that was already there is carried across a move plus an edit by the function name and parameter names, so that change is not listed; a rename plus an edit has neither, so it is (#1316). Adding an `exclude:` entry to `archy.yaml` (or otherwise taking a file out of the scan) shows its smells as `cleared` against a stored snapshot, though the code did not change. With `--since`, the ref's side also carries the Python files `git archive` leaves out (`export-ignore` paths), so they do not show as `gained`; ignored files and submodule contents are left out of both sides (#1231). A snapshot written before smells were recorded or by a different smell detector, or a `--findings-only` file written without `--with-smells`, cannot be compared: `compared` is false and `not_compared` says why (re-run `archy snapshot`, or use `--since`).

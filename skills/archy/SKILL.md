---
name: archy
description: Track architectural health of a Python codebase via the archy CLI and MCP server. Computes a five-axis quality score (modularity, acyclicity, depth, equality, complexity), detects import cycles via Tarjan SCCs, enforces YAML layer rules directly and transitively (via import-linter), ranks refactor priority via `cyclomatic_complexity * git_churn` hotspots, surfaces high-risk modules before edits, surfaces duplicate-function clusters and git change-coupling as advisory signals, maps `git diff` to impacted test files for CI selection, and runs a snapshot/diff feedback loop so AI-assisted edits do not silently regress structure. Use when working in a Python project that contains `archy.yaml`, when the user mentions architectural drift, import cycles, layer violations, module coupling, blast radius, refactor risk, refactor priority, hotspots, duplicate code, change coupling, affected tests, "what depends on this", "which tests should I run", "where should I refactor first", or before any multi-file Python refactor.
license: MIT
compatibility: Requires Python 3.10+ and `pip install archy` (or `archy[contracts]` for transitive import-linter checks). The MCP server runs over stdio.
metadata:
  author: hslee16
  repository: https://github.com/hslee16/archy
  homepage: https://pypi.org/project/archy/
---

# archy

Archy turns the structural health of a Python codebase into numbers and rule violations an agent can act on between edits. This skill explains when to reach for it and how to drive its MCP tools as a tight feedback loop.

**What it is actually for.** A file tree shows you the layers. It does not show you dependency *direction*, transitive reach, or cycles, and those are where the mistakes land: measured across 25 agent-built backends, every unaided failure produced the four layer directories correctly and then imported upward, entities reaching into data access. Reading the config catches the local, visible cases; the multi-hop ones need the graph. Reach for `archy_check` and `archy_cycles` on direction, and `archy_impact` before an edit crosses modules.

Archy keeps a persistent parse cache (`.archy/index.db`), kept warm by a background file watcher in `archy mcp`, so its tools stay fast to call: warm graph builds take a few seconds even on 10k+ module repos because only files whose content changed are re-parsed. Using archy around edits is optional. Before you commit, at the end of a task, and after a cross-package import change, run `archy_diff` with `strict=True` and a `baseline` or `since` reference. Run `archy_check` to verify configured layer rules and `archy_cycles` to list cycles. The MCP versions of `archy_check` and `archy_cycles` take no `strict` argument. Discovery stays with `rg`, and navigation with archy once a module is named. Freshness is automatic (every tool re-syncs changed files on demand, so a result is never stale); the CLI `archy index status` reports the cache state if you ever want to confirm it out of band.

## Prerequisites

Prefer the `archy_*` MCP tools below. The user wires the server up once in their MCP client config:

```json
{
  "mcpServers": {
    "archy": { "command": "archy", "args": ["mcp"] }
  }
}
```

If the `archy_*` tools are not visible (a directory install such as `npx skills add hslee16/archy` installs this skill without wiring the server), run the CLI instead of stopping: `archy <command>` if it is on PATH, otherwise `uvx archy <command>` (uv is not required; do not install it just for this). If neither runs, ask the user to `pip install archy`. Every command in the table below takes the project path as its first argument and `--format json` (or `--json`) where the table says so; read the JSON the same way you would read the MCP payload. Where they differ: `check` JSON names a layer pair `from`/`to` as well as `from_layer`/`to_layer`, keys `coverage.layer_sizes` by layer name (MCP sends pairs in config order), rounds the ratios to four places, and has `contracts` only with `--contracts` (MCP sends null), where each contract's `contract_type` is named `type`. It also words `transitive_unverified_reason` for the CLI. `archy graph` includes external edges, while `archy_graph` defaults to `internal_only=true`.

### CLI equivalents

| MCP tool | CLI form | Note |
|---|---|---|
| `archy_snapshot` | `archy snapshot .` | `--out FILE`; this one has no format option |
| `archy_diff` | `archy diff . --format json` | `--baseline FILE`, `--strict`, `--strict-smells`, `--since REF` |
| `archy_impact` | `archy impact . --file F --format json` | `mode="affected"`: `archy affected . F --json` |
| `archy_simulate` | `archy simulate . --add SRC:DST --format json` | `--remove SRC:DST`; a move or rename: `--move SRC:NEW` |
| `archy_graph` | `archy graph . --format json` | no `focus`; for a neighborhood use `archy dsm . --focus M --format json` |
| `archy_what_to_refactor_next` | `archy what-to-refactor-next . --format json` | `--lens fused` (default), `--lens behavioral`, `--lens structural`; `--top`, `--since`, `--min-risk` |
| `archy_check` | `archy check . --format json` | `contracts=True`: add `--contracts` |
| `archy_cycles` | `archy cycles . --format json` | `--min-size N`, `--strict` |
| `archy_score` | `archy score . --format json` | `view="history"`: `archy trend . --format json`; `compare_to`: `--compare-to REF` |
| `archy_dsm` | `archy dsm . --format json` | `--group`, `--focus`, `--package`, `--diff FILE` |
| `archy_duplicates` | `archy duplicates . --format json` | `--near-miss` |
| `archy_conventions` | `archy conventions . --format json` | |
| `archy_module_view` | `archy conventions . --module X --format json` | |
| `archy_brief` | `archy brief . --format json` | `--contracts` |
| `archy_health` | `archy health . --format json` | `--file F` (repeatable), `--since REF`, `--churn`, `--include-tests`, `--top N` |

## When to activate

Activate this skill when any of the following is true:

- The repository root contains `archy.yaml` (definitive signal: the project has opted in)
- The user mentions: import cycle, architectural drift, layer violation, module coupling, blast radius, refactor risk, refactor priority, dependency graph, hotspots, duplicate functions or duplicate code, change coupling or co-change, affected tests, "what depends on X", "which tests should I run for this PR", "is this safe to remove", or "where should I refactor first"
- An edit is about to touch more than one Python module
- An edit adds, removes, or changes an `import` statement
- The user asks for a structural review of a Python project
- The user asks about per-function cyclomatic complexity, per-module CC aggregates, or per-file refactor priority

Do *not* activate this skill for: single-file scripts, non-Python projects, code-style or lint questions (use ruff/mypy), or test failures (use the test runner).

Do not open with `archy_graph` on a vague question either ("where is auth handled?", "what does the user mean by X?"). Grep to find the module, then bring archy in to find what it connects to.

### Where archy sits in a task

Discovery, navigation, verification. **Discovery** is `rg` / `find`: you do not yet know the vocabulary, module or symbol, and config, SQL, YAML and docs are not in archy's import graph. **Navigation** starts once a module is named, and is archy's job: direction, transitive reach, cycles, blast radius and chains, which a file tree and a text search cannot show. **Verification** is `archy_diff` / `archy_check` after the edit, alongside the tests.

### What an empty result means

"Is this safe to remove" is the trigger where a zero is most dangerous. An empty `impacted` (or an empty `imported_by`, or no `impacted_tests`) means no *statically resolvable* import or call edge reaches the module. It sees `importlib.import_module` / `__import__` only when the module name is a plain absolute string literal naming a module in the project, and not entry points and plugin registries, Django `INSTALLED_APPS`, pytest plugins, config-driven dispatch, module `__getattr__` hooks or string-keyed factories. Run `rg` for the module's name as a string before deleting anything; the payload's `empty_caveat` field repeats this whenever it applies. `opaque_sites` lists runtime imports made by the changed and impacted modules that archy could not read; `opaque_sites_outside` lists loaders elsewhere that might import them, so an empty inside list is not clearance. Treat `opaque_sites_caveat` as a warning that the selection is only a static lower bound; the outside list ranks written prefix matches first, but it does not resolve those imports or select extra tests.

`archy_health` is the same shape of trap: an empty `findings` means no function or file crossed one of the seven smells it checks (parameters, method length, nesting, conditionals, complex method, bumpy road, overall file complexity), not that the code is simple. A `health:` block in `archy.yaml` can also raise a threshold or switch a smell off, so read `loosened` before trusting an empty `findings`. A `since` with no changed Python file also returns an empty report whose `notes` say so; report that as nothing to check, not as clean.

## The loop

Use this five-step cadence for any editing session that crosses module boundaries.

### 1. Snapshot at session start

Capture the baseline once per session, before any edits:

```
archy_snapshot(path=".")
```

This writes `.archy/baseline.json` (score, cycles, layer violations). The file is overwritten on each call, so a re-snapshot mid-session discards prior context. Do not re-snapshot unless the user explicitly restarts.

Read the `invariant_brief` in the result before your first edit: the declared layers and the forbidden edges between them, whether the graph is currently acyclic, the baseline score per axis, and the load-bearing modules (highest `edit_risk`, treat as high blast radius). Knowing the constraints up front lets you avoid proposing a cross-layer or cycle-introducing edit in the first place, instead of finding out from the step-5 diff.

### 2. Look up impact before editing

Before modifying a module, understand what it touches.

For pure blast radius (who depends on me, transitively):

```
archy_impact(path=".", files=["src/app/db.py"])
```

`impacted` lists the transitive dependents; `chains` tells you *why* each is reachable, the shortest import path back to a changed module with source lines for written imports or `implicit="package_init"` for package initialization. Blast and affected modes follow these implicit edges; each counts as one hop against affected mode's `depth` when you pass one. Cite that edge when you make the edit (e.g. "preserve `billing.invoice -> auth.session -> auth.tokens`") instead of guessing which dependents matter. Chains are ranked closest-first and capped (`max_chains`, `chains_omitted` reports the remainder). `impacted` is capped too (`max_impacted`, default 100, negative for all; `impacted_omitted` counts the rest).

For a richer bidirectional neighborhood with import line numbers and module instability scores, pass `focus` to the graph tool (this replaces the old `archy_graph_focus`):

```
archy_graph(path=".", focus=["src/app/db.py"], depth=2, direction="both")
```

`direction` accepts `"in"` (who depends on me), `"out"` (my dependencies), or `"both"`. `depth` caps hop distance. Pass either file paths or qualnames. With `focus` set the neighborhood is already bounded, so `response_format`/`max_nodes`/`top_n` do not apply.

When the target module is unknown ("where is the gravity in this codebase"), start with the overview (the default `response_format="summary"`, which replaces the old `archy_graph_summary`):

```
archy_graph(path=".")
```

Returns top modules by fan-in, fan-out, and PageRank, plus top external dependencies. Cheap. Read this before pulling the full dump with `response_format="full"`.

Before a non-trivial edit, check whether the target is a high-risk module (the structural lens of the refactor tool, replacing the old `archy_high_risk_modules`):

```
archy_what_to_refactor_next(path=".", lens="structural", top_n=10, min_risk=0)
```

Ranks internal modules by `edit_risk = geomean(propagation_cost, normalized_fan_in, instability)`. A high score means central *and* fragile; treat such edits with extra care or scope them down. Pass `min_risk=0` to surface every module (no floor). The behavioral lens (`lens="behavioral"`, below) answers "where is the refactoring leverage" using git churn rather than structural risk.

For CI-shaped test selection (a variant of `archy_impact` that pre-classifies impacted modules into tests vs. other downstream code), pass `mode="affected"` (this replaces the old `archy_affected`):

```
archy_impact(path=".", files=["src/app/db.py"], mode="affected")
```

To let git name the changed files, pass `since` instead of `files` (CLI: `archy affected . --since origin/main`): `archy_impact(path=".", mode="affected", since="origin/main")`. It takes everything that differs between that ref and the working tree, untracked files included, and reports a file git deleted or renamed away as `deleted`, not as a typo. `since` cannot be combined with `files`.

In a uv workspace (`[tool.uv.workspace]` in the root `pyproject.toml`), affected mode also returns `workspace_members`: the project names of the members that own a changed, impacted or test module, or a changed `pyproject.toml` or deleted file under them, so CI can run `uv run --package NAME pytest` for each. A change that selects the whole suite reaches every member. It is empty outside a workspace.

Use this instead of the default `mode="blast"` when the question is "given this diff, which tests should I run?" rather than "what's the full blast radius?". Returns `impacted_tests` and `impacted_modules` as separate lists. A changed test file is in `impacted_tests`, and a changed `conftest.py` selects the test files in its directory and below (one archy does not scan, for example a root one in a `src/` layout, comes back in `unresolved` and selects nothing, so run the suite yourself); `whole_suite_reason` is set when the selection is every test file. A project can list files that select the whole suite under `affected: {run_all_when_changed: [...]}` in `archy.yaml` (globs relative to that file; there is no default list, so add it only if the user asks). On a match `run_all` is true, `impacted_tests` is every test file, and `run_all_matches` names the file and pattern: run them all. `run_all_unmatched_patterns` lists patterns that match no file; tell the user, they are likely misspelled. `partly_resolved: true` means some files resolved and others are in `unresolved`, so the selection is partial. `empty_caveat` stays set when the only tests are changed files not named `test_*.py` or `*_test.py`. Test detection defaults to pytest conventions (`test_*.py`, `*_test.py`, anything under a `tests/` directory); override with `test_filter=<recursive glob>`. A filter that matches no file in the graph is an error, not an empty `impacted_tests`, ending with a `did you mean` when a directory is close. The selection is the full reverse closure. Pass `depth=N` only to bound it on purpose: `tests_beyond_depth` and `modules_beyond_depth` then count what was left out, and when `tests_beyond_depth` is not 0 the selection is not every test the change can reach. The CLI form `git diff --name-only HEAD | archy affected . --stdin -q | xargs pytest` is the canonical CI / pre-commit shape.

Changed paths (CLI arguments/`--stdin` and MCP `files`) are relative to the
project `path` first. A missing relative path is retried at the git work-tree
root, if available, then the server's working directory, and used if it exists there and lies inside `path`. A named file that exists in the working directory but outside `path` is refused, unless an `affected.run_all_when_changed` pattern matches it. Thus git-root-relative paths
also work when `path` is a subdirectory such as `services/api`. Absolute paths
are unchanged; without git or outside a work tree, resolution stays relative to
`path`. To generate project-relative paths instead, run
`git diff --relative --name-only HEAD` from the project directory.

For positional context (where blocks are dense, where back-edges sit, where layer leakage shows up), reach for the Design Structure Matrix:

```
archy_dsm(path=".", group_by="community")
# or: archy_dsm(path=".", focus="src.app.auth", focus_depth=1)
# or: archy_dsm(path=".", package="src.app")
```

Returns a compact summary by default (block structure, counts, back-edges, cross-block coupling); pass `response_format="full"` for the full positional matrix (ordered row/col list plus a sparse cell list, grouped into block-diagonal blocks; refused over `DEFAULT_MAX_DSM_CELLS` cells). `group_by="community"` orients in an unfamiliar codebase via Newman-community blocks; `"layer"` makes cross-layer dependencies visible as off-block entries; `"topological"` puts back-edges below the diagonal so they localize to specific module pairs. `weight="calls"` exposes `call_count` instead of binary edge presence. Pass `focus=<qualname>` to keep just the focus + its N-hop neighborhood, or `package=<prefix>` to scope to a single subpackage. The DSM is *visualization-only*, never a score input; agents read it positionally, not as a number ([`docs/research/DSM_EMPIRICS.md`](https://github.com/hslee16/Archy/blob/main/docs/research/DSM_EMPIRICS.md) for why).

For refactor priority across the whole codebase, the behavioral lens ranks files by `cc_sum * git_commit_count` (Tornhill / CodeScene's "Code Red"; replaces the old `archy_hotspots`):

```
archy_what_to_refactor_next(path=".", lens="behavioral", top_n=20, since=None)
```

The hotspot label requires at least 5% of the project's maximum CC x churn score. The behavioral MCP view returns only those qualifying rows. The standalone `archy hotspots` CLI command returns all positive scores. In the fused ranking, lower scores keep their rank but lose the hotspot lens and its rationale; a row below both labeling floors has empty `lenses` and a neutral rationale.

The top of the list is where refactoring effort pays back the most. `since` is passed straight to `git log --since`; use it for "what should I refactor right now" recency-weighted views. Off git, the behavioral lens cannot run (its `note` points at `lens="structural"` as the git-free alternative).

To get both refactor-priority lenses fused in one call instead of running the behavioral and structural lenses separately and merging by hand, use the default `lens="fused"`:

```
archy_what_to_refactor_next(path=".", top_n=10, since=None, min_risk=0.15)
```

Sums the behavioral lens (CC x churn hotspots) and the structural lens (edit-risk: central+fragile) into a `priority`, so a module flagged by *both* generally outranks a comparable single-lens one (a dominant single-lens signal, like a giant hotspot at the import-graph leaves, can still rank first). Each entry lists which `lenses` fired and a one-line `rationale`. Without git, the fused ranking is structural-only (`git_available=false`). With `lens="structural"`, `git_available`, `cc_sum`, `churn`, and `hotspot_score` are `null`: git history was not consulted. An empty `priorities` plus a `note` is a real answer: nothing is both complex+churned and nothing is central+fragile above `min_risk`, so there is nothing for these two lenses to prioritize.

### 3. Edit the code

Make the change.

### 4. Check rules after every import-touching edit

If the edit added, removed, or changed any `import` statement:

```
archy_check(path=".")
```

Returns direct layer-rule violations from `archy.yaml` plus Stable Dependencies Principle violations (when `sdp.enabled: true`). For transitive enforcement (A → B → C still counts as A reaching C), pass `contracts=True`:

```
archy_check(path=".", contracts=True)
```

This nests the import-linter contract results under the `contracts` field (requires `pip install archy[contracts]`; degrades to `available=false` with an advisory if the extra is absent). A failed contract means the new import violates the declared architecture; revert or restructure rather than weakening the rule. A contract derived from an `archy.yaml` `forbid` rule carries that rule's `reason`; quote it when the contract is broken. A contract that did not fail is not automatically protection: check `contracts.verified`, which is false when any contract could not have failed because its patterns matched no module, and when the config defines no contract at all (`contracts.unverified_reason` then names the config).

### 5. Diff against the baseline

After the edit:

```
archy_diff(path=".")
```

Returns per-axis score deltas plus the cycles and violations `added` / `resolved` since the snapshot (`cycles.grown` lists old cycles now inside a larger one: worse, not resolved; `removed_modules` names the modules of resolved items that are no longer scanned, because deleting a module clears its cycles and layer violations as well as fixing them does), `smells` (function smells `gained` / `cleared`), and a risk-weighted `summary`. `cycles.became_import_time` and `became_deferred` list old cycles that gained or lost a path of import-time edges (report only). Read `summary.top_regressions` first: each item carries a `prompt` that frames the delta as a judgment question with its cause ("Acyclicity dropped because `models -> services -> models` now form an import cycle. Intended, or should an edge be inverted?"), so you act on the decision rather than re-reading raw numbers.

Decision rule:

- `score_delta.overall < 0` OR `cycles.added` non-empty OR `violations.added` non-empty OR `sdp_violations.added` non-empty → regression. Surface the named modules to the user, propose a fix or revert, and re-diff after the correction. Do not commit until the diff is clean unless the user explicitly accepts the regression.
- `score_delta.overall >= 0` AND no additions on any of those fields → safe to proceed.
- `score_delta` null (the baseline records no score, or `baseline_empty` because the ref had no Python module there) → there is no score verdict; judge by the added findings alone.

`smells.gained` is a report, not a verdict: it changes neither `strict` nor any exit code, unless you pass `strict_smells=True` with `strict=True` (CLI `--strict --strict-smells`); then each gained smell is a `strict.findings` entry of kind `smell`, and a baseline that cannot compare smells is named in `strict.smells_unchecked` rather than read as clean. If the snapshot was taken under different `health:` thresholds, `smells` gives no verdict, names each smell set differently, and says to re-take the snapshot. Each entry names the function, the smell, the measured value and the threshold. `smells.worsened` lists a finding that was already there and grew, with `before` and `after`; it never fails. A moved or renamed function is not listed, with these limits: a move needs the same body, parameter names and qualified name; a rename needs the same body and parameter names and a non-trivial body (so `pass` or `...` stubs under a new name are listed); a function moved or renamed and edited at once shows as cleared plus gained (`smells.possibly_moved` lists a gained and a cleared finding with the same smell, name and parameter names in different files, and the text marks both `(possibly moved)`; nothing is dropped, so treat it as a hint, not an identity); two functions with the same body and parameter names cannot be told apart. A new `exclude:` entry shows smells as `cleared`, and with `since` the ref's side carries `export-ignore` files, so they are not `gained` (#1231). When `smells.compared` is false, `not_compared` says why and the empty lists mean nothing. A committed `--findings-only` baseline compares smells only if it was written with `archy snapshot --findings-only --with-smells`; without that flag it is reported as not compared, never as "no smells". Do not hide a finding with `# archy: disable=` to empty the list; it then shows under `newly_suppressed`, and `summary.headline` says `smells newly suppressed N`. A suppression that was already there is carried across a move plus an edit by the function name and parameter names, so that change is not listed; a rename plus an edit has neither, so it is (#1316).

`stale_baseline` (set only for a committed findings-only `baseline`) means the file still records findings that no longer exist; its `command` is `archy snapshot PATH --shrink-only --out FILE`, which drops them so a fix cannot return as "carried". It changes no verdict.

`scan_mismatch` is set when the baseline was written under a different graph-semantics number than this scan. Read an added cycle or a score delta with that in mind: archy changed how it resolves or scores, not necessarily your code. A note only; it changes no verdict.

With `since`, `since_change.files` is how many Python files differ from the ref; `0` means nothing was compared (the edit was not saved, or the ref is wrong; `since_change.note` says when only `archy.yaml` differs), not that the change is clean.

Loop back to step 4 after each correction.

When `score_delta.acyclicity` drops or `cycles.added` is non-empty, follow with a DSM diff to localize the offending edge. Save the full DSM JSON before editing (`archy_dsm(path=".", group_by="topological", response_format="full")` and write the result to a file yourself, either the text block or `structuredContent` -- a diff baseline needs the full matrix, not the summary), then diff against it after:

```
archy_dsm(path=".", group_by="topological", baseline_path=".archy/dsm-before.json")
```

Returns a `DSMDiff` whose `new_back_edges` lists the added edges that close a cycle: the two modules share a strongly connected component after the edit and would not without the edges it added, whatever the ordering. Self-loops are left out. Read the named twins `added_edges`, `removed_edges`, `weight_changed_edges` and `cycle_closing_edges`, not the positional cells. Use the same filters for both snapshots; a `focus` neighbourhood can still move with the edit and show old edges as added. These edges are candidates for removal or inversion, not a minimal repair set.

## Tool reference

An argument set away from its default that the selected mode does not read is refused, and the error names the setting that reads it. `archy_health` refuses `files=[]`; leave `files` out to read every file. `baseline` and `baseline_path` are one argument, as are `depth` and `focus_depth`, and `archy_dsm` takes `focus` as a string or a one-item list. Every tool that skips a file it cannot parse lists it in `unparsed_files`.

| Tool | Signature (defaults shown) | Use when |
|---|---|---|
| `archy_snapshot` | `(path)` | Once at session start. Writes `.archy/baseline.json`. |
| `archy_diff` | `(path, baseline=None, strict=False, since=None, strict_smells=False, baseline_path=None)` | At verification points (before a commit, end of a task, after an import change). Compares current state to the snapshot, or with `since` (a git ref, `HEAD` for the uncommitted work) to the project as git has it at that ref: no `archy_snapshot` call, working tree and index untouched; a path outside git, or a repository with no commit yet, returns `error`; a ref that is not a commit is refused (`isError`), as is `baseline` beside it. `strict=True` needs `baseline` (a committed file) or `since` (the ref is the baseline) and adds a `strict` verdict: `passed=false` on a cycle, layer violation or required-reach violation that baseline does not carry. A non-null `strict.layers_not_checked` means the verdict says nothing about layer violations (null means at least one rule could fire; `strict.forbid_rules_checkable` of `strict.forbid_rules` says how many, `strict.coverage` what the layers reach). `smells` lists function smells `gained` and `cleared` (never netted, never part of `passed`); `compared=false` with `not_compared` when the baseline records none. |
| `archy_impact` | `(path, files: list[str] \| None = None, mode="blast", max_chains=20, depth=None, test_filter=None, co_change=False, since: str \| None = None, focus_depth=None, max_impacted=100)` | `mode="blast"` (default): sizing a refactor or removal by transitive reverse-dependents (with `chains`). `mode="affected"` (replaces `archy_affected`): CI-shaped impact, returns modules pre-classified into `impacted_tests` and `impacted_modules`, unbounded unless `depth` is passed (then `tests_beyond_depth` / `modules_beyond_depth` count what was left out). `run_all: true` means a changed file matched `affected.run_all_when_changed` and every test file is selected. `since` (affected mode only, instead of `files`; CLI `archy affected . --since REF`) takes the changed files from git and reports a file git deleted or renamed away as `deleted`. Use `affected` for "which tests should I run for this diff?"; a `test_filter` that matches no file in the graph is an error. `co_change=True` (blast mode, opt-in) adds `co_changed`: modules that co-change with the edit in git history but have no import/call edge (the behavioral blind spot the structural blast radius misses); source-only, best-effort. A file that matches no module comes back in `unresolved` (with `unresolved_hints`); `nothing_resolved: true` means no blast radius was computed, not that the edit is safe; in `affected` mode, `partly_resolved: true` means the test selection is partial. |
| `archy_simulate` | `(path, add: list[{from,to}]=None, remove=None, move=None)` | Predict an import-edge change, or a module or package move or rename (`move`, `to` being the new module name), *before writing it*: would-be cycles, layer violations, score + blast-radius delta. With `move`, do not list its importers in `add`/`remove`; `applied.moves[].unresolved` names what you must rewrite by hand. Reshape a plan that introduces a cycle before editing. `unmoved_axes` says why an axis stayed at 0.000 (e.g. another chain of the same length remains), so do not drop one step of a multi-step change for that alone. An endpoint that matches no module is skipped and named in `applied.skipped` with a `did you mean` in `applied.unresolved_hints`; read `applied.coverage`: `none` means nothing was simulated and the zero deltas are NOT a prediction that the edit is free. |
| `archy_graph` | `(path, response_format="summary", focus=None, depth=2, direction="both", internal_only=True, max_nodes=500, top_n=20, include_names=False, focus_depth=None)` | No `focus`: `response_format="summary"` (default) = top-N overview by fan-in / fan-out / PageRank (replaces `archy_graph_summary`); `response_format="full"` = full dump, refused over `max_nodes`. With `focus=[...]` (replaces `archy_graph_focus`): bounded local neighborhood with edges + line numbers (`include_names=True` adds the names each link takes from its target, null when unknown; also with `response_format="full"`, refused with the summary when no `focus` is given); `depth`/`direction` apply and `response_format`/`max_nodes`/`top_n` do not. |
| `archy_what_to_refactor_next` | `(path, lens="fused", top_n=10, since=None, min_risk=0.15, function_file=None)` | "What should I refactor first?" `lens="fused"` (default) sums hotspots (CC x churn) and edit-risk (central+fragile) into a `priority`. `lens="behavioral"` (replaces `archy_hotspots`): CC x churn only, needs git. `lens="structural"` (replaces `archy_high_risk_modules`): edit-risk only, git-free; pass `min_risk=0` for no floor. Each entry names the firing `lenses` + a `rationale`. |
| `archy_check` | `(path, config_path=None, contracts=False, contracts_config_path=None)` | After import changes. Direct-edge layer + SDP rules from `archy.yaml`. `contracts=True` also runs transitive import-linter contracts (replaces `archy_contracts`), nested under `contracts` (with no discovered import-linter config (in order: `setup.cfg` with `[importlinter]`, `.importlinter`, `pyproject.toml` with `[tool.importlinter]`, then `importlinter.toml`) or `contracts_config_path`, they are derived from the config this check used); requires `archy[contracts]` (else `available=false` advisory), and is skipped when no `archy.yaml` is found. `sdp_mode` carries the configured `"error"` (default) or `"warn"`; in `"warn"` mode SDP violations are listed but do not fail the check. Always returns `coverage`: modules and edges the layer rules actually reach, plus per-layer sizes, so a clean `passed=true` can be told apart from a config that governs almost nothing. `transitive_checked` says whether this run actually evaluated the `forbid` rules transitively; it is false when contracts were never requested, when they produced no verdict, when any contract could not have failed, and when the config defines no contract, since none of these evaluated the rules. `transitive_unverified_reason` then says which, naming `archy_check(contracts=True)` if it was never requested, the actual failure if it produced no verdict, how many contracts matched nothing if that is what happened, and the config that defines none if it is empty. So a clean pass is never silent about having seen direct edges only. `min_layers_present:` in archy.yaml additionally fails the check when declared layers are absent from the tree. `required_violations` reports unsatisfied `required:` rules (module X must transitively reach Y, counting the implicit package-`__init__` import); fix by adding the missing import, not by deleting the rule. Within `contracts`, read `verified`, not `all_kept`: a contract whose module expressions match nothing in the graph is `kept` because it could not have failed, `unverifiable` counts those, and each one carries `matched_nothing` and `unmatched_expressions` naming the patterns that matched no module. `unscanned_dirs` lists directories inside a root package that the contracts engine does not read (they hold `.py` files but no `__init__.py`), so a pass says nothing about the modules in them; it is a note and does not change `verified`, and adding the `__init__.py` brings them under the contract. A violation with `type_checking_only: true` comes only from imports under `if TYPE_CHECKING:`; `forbid_exclude_type_checking_imports: true` in `archy.yaml` leaves those out and counts them in `type_checking_violations_excluded`. |
| `archy_cycles` | `(path, min_size=2, internal_only=True, exclude_type_checking=None, response_format="summary")` | Standalone cycle listing (Tarjan SCCs + self-loops). A row lists at most 25 modules and 20 edges and counts the rest (`modules_omitted`, `edges_omitted`), here and in `archy_snapshot`, `archy_diff` (its `strict` and `summary` lists too) and `archy_simulate`; `response_format="full"` lists all of any cycle the current tree holds. Each cycle's `type_checking_edges` counts edges that exist only under `if TYPE_CHECKING:`; `exclude_type_checking=true` leaves them out. Always returns `{cycles, modules_scanned, excluded_type_checking_edges, ...}`. |
| `archy_score` | `(path, view="current", internal_only=True, record=False, strict=False, strict_tolerance=0.02, last_n=10, compare_to=None)` | Composite five-axis quality score (modularity, acyclicity, depth, equality, complexity). Exposes a call-weighted Newman Q diagnostic alongside the unweighted modularity axis. `record=True` appends to `.archy/history.jsonl` (replaces `archy_record_baseline` for the start-of-session entry); `strict=True` fails on regression beyond tolerance. `view="history"` returns the recent score history (up to `last_n` rows, oldest-first) instead of the current score (replaces `archy_trend`). `compare_to=REF` adds `comparison`: findings added and resolved since a git ref, then the score change; it never gates, and `comparison.compared=false` means the empty lists say nothing (read `not_compared`). `comparison.cycles.removed_modules` and `comparison.violations.removed_modules` name the modules of resolved findings that are no longer scanned (deleted, renamed or excluded). |
| `archy_dsm` | `(path, response_format="summary", group_by="community", weight="imports", focus=None, focus_depth=1, package=None, baseline_path=None, baseline=None, depth=None)` | Design Structure Matrix view of the import graph. `response_format="summary"` (default) = compact block structure + counts + back-edges (communities of one module are only counted, in `singleton_groups`; groups past the 50 largest in `groups_omitted`); `response_format="full"` = full matrix (refused over `DEFAULT_MAX_DSM_CELLS` cells). `group_by` is `community` / `layer` / `topological`. Narrow large projects with `focus` + `focus_depth` or `package`. When `baseline_path` is provided, returns a `DSMDiff` (regardless of `response_format`) whose `new_back_edges` lists the added edges that close a cycle, whatever the ordering. Visualization-only; not part of any score. A `focus` or `package` that matches nothing is an error, ending with a `did you mean` that names the closest modules when any are close. |
| `archy_duplicates` | `(path, response_format="summary", min_nodes=30, top_n=20, members=2, co_change=True, near_miss=False)` | Two-tier duplicate-function clusters (identical normalized body shape): `duplicates` (likely-real, investigate) + `variants` (demoted likely-intentional clusters - same-class / boilerplate / test / vendored / `independent`, each with a `variant_reason`). `co_change=True` (default, needs git) demotes `independent` clusters (copies in actively-maintained files that never co-change = deliberately parallel), the principled lever that lifts primary precision above the ~50% syntactic ceiling (§12f). `near_miss=True` (opt-in, slower) adds a lower-confidence `near_miss` tier: Type-3 (gapped) clones the exact shape-hash misses (a copy with statements inserted/removed), found by token-multiset overlap, each with a `similarity` (§12h). Within `duplicates`, `exact=true` marks byte-identical (Type-1) clusters, the highest-confidence "definitely refactor these" subset. Advisory surfacer, not a score axis; refactorability is a semantic call you make. `response_format="summary"` (default) = ranking fields + one sample member per cluster; `"full"` = full member lists. With `near_miss`, `near_truncated=true` means that pass stopped at its budget: clusters may be missing, partial or split, so `near_total` is not a count. |
| `archy_conventions` | `(path, min_family=2, include_tests=False, top_n=12)` | Every section holds at most `top_n` rows and `totals` counts each before the cut; lists inside a row are cut too, each with an `*_omitted` count, and a large enough `top_n` lists them all. The project's derived house style: `naming` (class-suffix families grouped by **home module**, each with `concentration`), `surfaces` (per-output-surface helper sets and cross-module mirrored names - update these together), `gates` (**finding-failure** exits only, each with its literal exit `code` and lever `flag:--strict` / `config:<attr>` / `param:<name>` / `hardcoded`, so "gate or warn?" is answered from the code), `errors` (user-error exits, counted separately), `models` (base-class, frozen, tuple-vs-list census), `bases` (kind families by *transitive* project-defined base, with suffix agreement, so a family reached through an intermediate class is reported under the base that names it), `registries` (`NAME = Ctor(...)` families and the keywords passed), `export_gaps` and `doc_gaps` (members an `__all__` or the project's own docs leave out while listing their siblings). Read it BEFORE naming a new class or wiring a new field. Also reports `unparsed_modules` when some modules could not be parsed (census still advisory). Advisory on content; refuses oversized scans and invalid input. `include_tests` censuses test modules too (default false). |
| `archy_module_view` | `(path, module, include_tests=False)` | **The lookup form, for a NEGATIVE.** `archy_conventions` ranks and truncates, so a module's absence from it proves nothing; every list here is COMPLETE for the one `module` named **when `census_complete` is true**, so absence IS the answer only then. When some modules could not be parsed, `census_complete` is false and `unparsed_modules` names each skip (an unparsed target returns a view instead of raising). Use for "does `risk` import `hotspots`", "does anything still reach `layers`", "is this module dead". Returns `imports_internal` (relative imports resolved), `imported_by` (test importers counted even when tests are otherwise set aside), `classes`, `functions`, `exports` (null when there is no `__all__` and no explicit re-export, which differs from an empty one), `exports_complete` (false when `__all__` is built dynamically, so the names are only those read statically, or when the module could not be parsed; absence from `exports` is then not an answer), `suffix_families`, `gates`, `census_complete`, `unparsed_modules`, and `status` (censused, unparsed with reason, or set aside and why - so an empty result is never read as "nothing to report"). Raises only on a truly unknown module name. Advisory; mutates nothing. |
| `archy_brief` | `(path, top_n=8, contracts=False, include_tests=False)` | **One call before starting on an unfamiliar repository.** Composes `archy_conventions` (bounded to `top_n` rows per ranked section; `conventions.totals` says how many were dropped, and lists inside a row carry an `*_omitted` count; a larger `top_n` lists more, except a registry's `literal_names`, which the brief holds at 6 and `archy_conventions` lists in full), the layer `coverage` of `archy.yaml` (null when there is no usable config; `coverage_error` carries the error when one was found and parsed but its layer coverage failed validation, such as overlapping layer patterns, otherwise null; a config that does not parse is an error, as before), and with `contracts=True` the transitive import-linter verdict. Does NOT run the direct-edge check, so `transitive_checked=false` plus a `transitive_unverified_reason` means the `forbid` rules are unverified, not that they hold. Ranked and truncated, so for a negative use `archy_module_view`. Same field names as `archy brief --format json`. Advisory; mutates nothing. |
| `archy_health` | `(path, files=None, include_tests=False, since=None, churn=False, top_n=None)` | **Which functions are over a smell threshold, and why.** Excess parameters (5 or more), large methods (70 or more code lines), deep nesting (4 or more levels) and complex conditionals (2 or more boolean operators in one condition), complex methods (9 or more by CodeScene's count); every finding carries the smell, the measured `value` and the `threshold`. These are the defaults; an `archy.yaml` `health:` block can raise or lower a smell's threshold or switch it off (project-wide, or for files matching a `paths:` glob), and a raised threshold or switched-off smell is listed in `loosened` with the default it replaces. `files` limits it to project-relative files or directories (one that matches nothing is refused with the nearest names); `since` limits it to the Python files that differ from a git ref. A diagnostic, never a score axis: it does not change `archy_score`. Complex Method is reported as `Complex Method (CodeScene count)` (9 or more), which is CodeScene's count and can differ from the `archy_score` complexity axis. Same field names as `archy health --format json`. Advisory; mutates nothing. |

Path arguments of these MCP tools must be inside `path` or its repository. A contracts config with custom `contract_types` is refused unless the server's environment sets `ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES=1`; report that to the user rather than working around it.

The MCP server also exposes a `loop` **prompt** containing the canonical playbook in archy's own words. Fetch it via `prompts/get name="loop"` for the always-current version.

**Error model (recovery contract).** A failure is one of two kinds. A **usage error** (bad argument value like `response_format="xml"` or `last_n=0`, a malformed `archy.yaml`, or a project over the scan ceiling) comes back as `isError: true` (a raised error); fix the call or the environment. A **recoverable condition** comes back as a normal `isError: false` result you branch on: either a payload with an `error` field and no success data (no baseline → `DiffErrorPayload`, output too large → `*TooLargePayload`, no `archy.yaml` → `CheckErrorPayload`), or an advisory field on a still-valid result (`available=false`, `note`, `git_available`). So `archy_check` on a project with no config returns an in-band `CheckErrorPayload`, not an error: tell the user the rules are not active here (see "Reporting what a check covered") and move on.

## Decision rules

**Which check tool to run after an import edit:**

- Project has `archy.yaml` and no import-linter config → `archy_check`
- Project has import-linter contracts (`setup.cfg`, `.importlinter`, `pyproject.toml` or `importlinter.toml`, in that order) (or `archy[contracts]` installed and the user wants transitive enforcement) → `archy_check(contracts=True)`
- Failed direct-edge check (`archy_check`) → fix or revert before continuing
- Passed direct-edge check but a nested `contracts` result fails → an indirect path violates the rules; do not weaken the rule, restructure the path

**Reporting what a check covered.** A verdict is only as wide as the rules. Pass the scope on with it:

- **No `archy.yaml`** → do not create one unprompted. Tell the user archy's declared-intent checks (layers, `forbid`, `required`) are inactive here, and offer to draft a config for them to confirm. `archy_check` then returns only an `error`, with no `coverage`; `archy_brief` returns `coverage: null`.
- **A pass from `archy_check`** (including any nested `contracts` result) → never a bare "passed". From `coverage`, say how much is layered and how much of that a rule names: `module_ratio` is the share of modules in some layer and `edge_ratio` the share of internal edges with both ends layered, whether or not any rule mentions those layers; `modules_in_ruled_layer` counts the modules in a layer a `forbid` rule names. For example "passed; 21% of modules are layered, and 4 of them are in a layer a forbid rule names". Add any `empty_layers` with their `empty_layer_hints` (the module a mistyped pattern probably meant), and `modules_outside_declared_roots` when it is not zero (those are not counted in the ratios). None of these numbers reflects `required` rules, `min_layers_present`, SDP or edges to external packages (`external_edges_governed`).
- **`governs_nothing` or `governs_no_edges` is true** → no direct import in the tree can be subject to a `forbid` rule, so say the pass is no evidence about `forbid`. `required`, `min_layers_present`, SDP and transitive contracts are separate checks and may still mean something.
- **`transitive_checked` is false** → say `forbid` was not checked transitively, and quote `transitive_unverified_reason` when there is one. A check with no rule at all reports that no rule is declared, even with full layer coverage.
- **`archy_brief`** runs no direct-edge check, so never report a pass from it. A null `coverage` with `coverage_error` set means a config exists but its layers are invalid: report that error, not a missing file.
- **The user asks for a draft** → propose candidate layers as a proposal, since layers read off today's code describe it and do not say what the user intends. Canary every rule and revert: for a `forbid` rule add one deliberately violating import and confirm the check fails; for a `required` rule remove the import path it demands. Never widen a pattern only to raise coverage.

**Which graph tool to reach for:**

- "What breaks if I remove this?" → `archy_impact` (full blast radius, unbounded)
- "If I add/remove this import, or move this module, what breaks, before I write it?" → `archy_simulate` (would-be cycles / violations / score delta, no file written)
- "Which tests should I run for this diff / PR?" → `archy_impact(mode="affected")` (tests vs. modules separated)
- "What does this module depend on?" → `archy_graph(focus=[...], direction="out")`
- "Who uses this and what edges?" → `archy_graph(focus=[...], direction="both")` (carries import line numbers)
- "Where should I start reading this codebase?" → `archy_graph` (default summary)
- "I really need the whole graph" → `archy_graph(response_format="full")` (bump `max_nodes` only after the default summary shows the project fits)
- "Is this module dangerous to edit?" → `archy_what_to_refactor_next(lens="structural")` (structural; no git required)
- "Where should I focus refactoring effort?" → `archy_what_to_refactor_next(lens="behavioral")` (CC x git churn; needs a git repo)

**Which DSM grouping?**

- "What are the natural top-level blocks of this codebase?" → `group_by="community"` (Newman block-diagonal cohesion)
- "Which dependencies cross declared layers?" → `group_by="layer"` (off-block entries name the violations; pair with `weight="calls"` to weight by call traffic)
- "Which edges close which cycle?" → `group_by="topological"` (back-edges appear below the diagonal within an SCC block, named by source and target)
- "Is this module's neighborhood healthy?" → any grouping with `focus=<qualname>` to keep the matrix focused on the relevant rows and columns
- "Show me only this subpackage" → any grouping with `package=<prefix>`

**Reading the score breakdown.** `archy_score` returns five axes plus a call-weighted Q diagnostic. The diagnostic appears alongside the unweighted `modularity` line: the *gap* between unweighted and call-weighted raw Q is the load-bearing signal (it detects mismatch between the import-graph community structure and the call-graph community structure). The headline `overall` is the geometric mean of the five axes only; the call-weighted Q diagnostic is for context, not score. See [`docs/research/CALL_WEIGHTED_Q_EMPIRICS.md`](https://github.com/hslee16/Archy/blob/main/docs/research/CALL_WEIGHTED_Q_EMPIRICS.md) for what the gap means in practice.

**Score vs. snapshot/diff:**

- Active editing session → snapshot + diff (no history pollution)
- CI gate or pre-commit hook → `archy_score(strict=True, record=True)` against `.archy/history.jsonl` (a failing run is not recorded, so it fails again): newest same-scope baseline, or newest legacy row with a scope-unknown reason; only opposite-scope history fails with recording advice, unless the run records. History rows carry `internal_only` (`null` for legacy rows); compare trends within a scope.
- Long-term trend question → `archy_score(view="history")`

**SDP (Stable Dependencies Principle) violations:**

- `mode: warn` in `archy.yaml` → report but do not block
- `mode: error` (default) → treat as a hard violation; same response as a layer-rule failure

## Common patterns

### Refactor pre-flight

```
archy_snapshot(path=".")
archy_graph(path=".", focus=["src/app/auth.py"], depth=2, direction="both")
archy_impact(path=".", files=["src/app/auth.py"])
# Read both. Decide on scope. Edit.
archy_check(path=".", contracts=True)  # contracts nested if archy[contracts] available
archy_diff(path=".")
```

### Adding a new module

```
archy_graph(path=".", top_n=15)
# Edit: create the module and import it from one or two callers.
archy_check(path=".")  # confirms the new edges don't cross layers
archy_diff(path=".")   # confirms score did not regress
```

### Investigating a reported cycle

```
archy_cycles(path=".")
# Identify the SCC.
archy_dsm(path=".", group_by="topological")
# The default summary lists `back_edges` directly: the (source, target)
# pairs that point against the topological order = the edges closing the
# cycle. (Use response_format="full" to read the matrix positionally.)
archy_graph(path=".", focus=[<one back-edge source from the DSM>], depth=2, direction="both")
# Read import line numbers from the edges; choose the edge to break.
```

### Orienting in an unfamiliar codebase

```
archy_graph(path=".", top_n=20)
# Top fan-in / fan-out / PageRank modules. Names the hubs.
archy_dsm(path=".", group_by="community")
# The default summary names the Newman-community blocks and their sizes
# plus cross-block coupling = the top-level decomposition. Drop to
# response_format="full" to read row density inside a block (the central
# module of that block); off-block entries name the cross-cluster bridges.
```

### Finding what to refactor next

```
archy_what_to_refactor_next(path=".", top_n=10)
# One fused list: both-lens modules (a CC x churn hotspot AND central+fragile)
# rank first. Read each entry's `lenses` and `rationale`. An empty list with a
# `note` means there is genuinely nothing to prioritize - take it at face value.
archy_graph(path=".", focus=[<top entry>], depth=1, direction="both")
# Decide whether the right move is "extract some functions" (CC-driven)
# or "split the module" (structure-driven), then snapshot and edit.
```

To inspect a single lens directly: `archy_what_to_refactor_next(lens="behavioral")` for behavioral leverage (CC x churn; needs git, supports `since="3 months ago"` for recency-weighted views) or `archy_what_to_refactor_next(lens="structural")` for structural danger (edit-risk; no git required).

### Assessing edit risk before touching a module

```
archy_what_to_refactor_next(path=".", lens="structural", top_n=10, min_risk=0)
# If the module you plan to edit is in this list, scope the edit down or
# pause for review. `edit_risk` is the geometric mean of propagation
# cost, normalized fan-in, and Martin's instability; high means the
# module is both central and fragile.
```

## References

- Repository: https://github.com/hslee16/Archy
- Agent loop playbook: https://github.com/hslee16/Archy/blob/main/docs/AGENT_LOOP.md
- Score formulas (five axes + call-weighted Q diagnostic): https://github.com/hslee16/Archy/blob/main/docs/SCORING.md
- Axis review (why 5 axes, why no 6th from calls_per_edge): https://github.com/hslee16/Archy/blob/main/docs/research/AXIS_REVIEW.md
- Call-weighted Q empirical study: https://github.com/hslee16/Archy/blob/main/docs/research/CALL_WEIGHTED_Q_EMPIRICS.md
- DSM empirical study (why DSM ships as visualization, not a scalar): https://github.com/hslee16/Archy/blob/main/docs/research/DSM_EMPIRICS.md
- Layer rules and `archy.yaml` syntax: https://github.com/hslee16/Archy/blob/main/docs/CONFIGURATION.md
- Benchmarks across 27 projects: https://github.com/hslee16/Archy/blob/main/bench/results.md

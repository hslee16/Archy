# Learnings

Running notes from building archy. Updated as we go.

## v0.0.1 - import graph

### Tree-sitter Python API (0.25+; QueryCursor arrived in 0.25, archy's declared floor)

The modern API is genuinely cleaner than the 0.21 era.

```python
import tree_sitter_python as tsp
from tree_sitter import Language, Parser, Query, QueryCursor

PY = Language(tsp.language())
parser = Parser(PY)
tree = parser.parse(source_bytes)

query = Query(PY, "(import_statement) @i")
cursor = QueryCursor(query)
captures = cursor.captures(tree.root_node)  # dict[name, list[Node]]
```

Three things that tripped me up:

1. **Field-typed captures were noisier than capturing whole statements and walking fields.** I started by capturing `(import_statement name: (dotted_name) @abs_module)` plus several variants for aliased/from/relative imports. The grouping back into "one statement" got ambiguous fast - there was no way to tell which `@abs_module` belonged to which statement when one statement imported multiple names. Switching to "capture the whole `import_statement` / `import_from_statement` node, then use `node.children_by_field_name('name')` and `node.child_by_field_name('module_name')`" was simpler and survives every form.

2. **`from X import a, b` is genuinely ambiguous statically.** `a` could be a name in `X`'s namespace or a submodule. Without semantic analysis (which would mean executing `X/__init__.py`), you have to guess. The pragmatic rule: when `X` is internal, prefer submodule edges where they exist; otherwise attribute the edge to `X` itself. Sentrux's plugin config doesn't actually disambiguate this either - it just records `module_name` and lets the resolver figure it out.

3. **Error recovery is the headline feature.** Tree-sitter produces a partial tree on syntax errors with `ERROR` and `MISSING` nodes. The query still runs; clean imports still come through. Surfaced via `tree.root_node.has_error` and propagated as `ParseResult.has_errors` and the graph's `parse_errors` list. This was the whole reason to pick tree-sitter over `ast` and it works exactly as advertised.

### Package discovery: `src/` layout matters

A directory is a "package root" when it contains `__init__.py` AND its parent does not. That single rule covers both flat layouts and the `src/<pkg>/__init__.py` convention sentrux's Python plugin documents - `src` itself isn't a package, so `src/myapp` becomes the root and module qualnames look right (`myapp.core`, not `src.myapp.core`).

### Relative imports: dot count semantics

`from . import x` means "stay in current package." `from .. import x` means "go up one." So the walk-up count is `leading_dots - 1`. Off-by-one footgun; got it wrong on the first pass and the test for relative imports caught it.

### What "external" means in this graph

We collapse external imports to their top-level package: `import requests.adapters` becomes an edge to `requests`. This matches sentrux's behavior and keeps the external surface area tractable. Trade-off: we lose granularity inside third-party packages, but we don't care about their internal structure for our metrics.

### Sentrux's quality-signal design

Their `docs/quality-signal-design.md` is excellent. The five root-cause metrics aren't arbitrary - they're presented as the five independent structural properties of a directed graph (modularity, acyclicity, depth, equality, redundancy). The argument for **geometric mean** as the aggregator is the strongest part: it's the unique aggregation function satisfying Pareto optimality + symmetry + independence, which means single-axis cosmetic optimization is bounded by the score's other axes. (Empirical caveat refined by `docs/research/SCORE_SHAPE_REDESIGN_EMPIRICS.md` in 2026-05: on the 28-project benchmark, 2 of 10 axis pairs sit at moderate Pearson correlation, both involving `depth`. All ten pairs remain below the OECD `|r| > 0.7` redundancy threshold. The previously stronger framing - "the only way to game the score is to actually improve every dimension" - overstates what the data supports: under every aggregator tested, `depth` correlates only weakly with `overall` (`|r| ≤ 0.187`), which limits *cross-project* depth-side gaming. That low correlation reflects low cross-project variance in depth scores, not low leverage: the 2026-06 adversarial review measured depth as the second most locally influential axis (`d(overall)/d(axis)` = 0.225 at the corpus baseline; see [`SCORING.md`](SCORING.md) and [#176]), so a weak depth score does pull `overall` down sharply. All five axes carry non-trivial leverage and the geometric mean's non-compensatory property bites on each.)

We will likely not match their full metric set in v1 - redundancy in particular requires AST-level dead-code and duplicate-function detection that's a lot more work than the import graph. Modularity (Newman's Q), acyclicity (Tarjan SCC count), and depth (longest-path DAG) are all derivable from the graph we already build. Those three plus a fan-out concentration metric (Gini of out-degrees, since we don't yet have per-function CC) get us most of the way without leaving graph-theory land.

### Performance note

The real-world test was the governingdocs backend: 665 internal modules, 356 internal edges, runs in well under a second cold. Tree-sitter parses are fast; the bottleneck is filesystem traversal. No optimization needed yet.

## v0.2.0 - score: comparison with sentrux

archy's score follows sentrux's [`quality-signal-design.md`](https://github.com/sentrux/sentrux/blob/main/docs/quality-signal-design.md) closely - same model, same aggregation, four of the five sub-metrics implemented identically. Sentrux is pure Rust; archy is Python on top of `networkx`. Sub-metric formulas match where they should:

| Sub-metric | sentrux | archy v0.2.0 | Notes |
|---|---|---|---|
| Modularity | Newman's Q over greedy partition; `(Q + 0.5) / 1.5` mapped onto `[0, 1]` | identical (clamped to `[0, 1]` after the linear map) | We adopted sentrux's normalization explicitly so cross-tool numbers stay comparable. |
| Acyclicity | `1 / (1 + cycle_count)` from Tarjan SCC of size > 1 | **diverged in v0.7.x**: `1 - tangle_ratio` where `tangle_ratio = nodes_in_cycles / total_nodes`. Same SCC source via `archy.cycles.find_cycles`. | The new form is archy's own node-share ratio and reads as fraction-of-modules-in-cycles rather than a count. It is not Structure101's "Tangle", which is a share of edges (the minimum feedback set over all dependencies). See `docs/SCORING.md` §Acyclicity and `docs/research/RESEARCH_METRICS.md` §6. Cross-tool numbers no longer line up here. |
| Depth | `1 / (1 + max_depth / 8)` over longest path | identical, computed on `nx.condensation(graph)` so cycles collapse to single nodes first | Sentrux uses iterative DFS from entry points; networkx's `dag_longest_path_length` is equivalent for a DAG. |
| Equality | `1 - Gini(out-degree)` with `G = Σ (2i - n - 1) x_i / (n * Σ x_i)` | identical | Both projects report `1 - Gini` so a higher number is better. |
| Redundancy | `1 - (dead + duplicate) / total_functions` | **not implemented** | FUTURE.md keeps it deferred: dynamic dispatch, decorators, and `if __name__ == "__main__":` gates make purely-static dead-code detection too noisy. |
| Aggregation | geometric mean of 5 | geometric mean of 4 | Same rationale (Pareto + symmetry + independence). |
| Display scale | integer 0-10000 | float `[0, 1]` to three decimals | Cosmetic. |

What we get from being faithful: a v0.2.0 archy score on a given codebase is directly comparable to whatever sentrux would produce on its four-metric subset. What we lose: redundancy. When this was written archy had four axes to sentrux's five, and aggregation was expected to "widen back to five" if `archy redundancy` shipped. v0.20 instead took the fifth slot with `complexity` (the score is now `(mod * acy * dep * eq * cpx) ** 0.2`), so a future `archy redundancy` would be a sixth axis rather than restoring parity with sentrux's four-metric subset.

The deeper agreement is methodological - sentrux's argument for geometric mean (the only aggregator that's Pareto-optimal, symmetric, and independent) is the load-bearing claim. That's why score gaming works only by improving every axis. (Refined in 2026-05 by `docs/research/SCORE_SHAPE_REDESIGN_EMPIRICS.md`: the 28-project empirics found that `depth` correlates only weakly with `overall` under every tested aggregator (`|r| ≤ 0.187`), which limits cross-project depth-side gaming. That reflects low cross-project variance in depth scores, not low leverage: the 2026-06 adversarial review measured depth as the second most locally influential axis ([#176]), so the non-compensatory property bites on all five axes.)

## v0.3.0 - history persistence: comparison with sentrux

archy and sentrux solve overlapping but different problems with persistence:

| | sentrux | archy v0.3.0 |
|---|---|---|
| File | `.sentrux/baseline.json` | `.archy/history.jsonl` |
| Format | Single pretty-JSON record | JSONL, one row per recorded run |
| Retention | One point only (overwritten on each `gate --save`) | All recorded runs |
| Verbs | `gate --save` writes; `gate` (no flag) compares current vs saved | `score --record` appends; `trend` reads back; `score --strict` compares current vs last same-scope row |
| Scope | Within-session regression gating for AI agent loops | Long-term drift visualization + per-commit regression gating |

Sentrux is optimized for the cybernetic feedback loop its README pitches: agent saves a baseline, makes changes, runs `gate`, sees pass/fail, self-corrects. A single rolling file is sufficient and JSONL would be wasteful.

archy keeps both capabilities. JSONL is a strict superset - we get long-term history *and* per-commit regression gating from the same file. `archy score --strict` reads the most recent same-scope row and compares against it (the same logic as sentrux's `gate`); `archy trend` reads the full history (which sentrux can't, because it overwrites). The default tolerance (0.02) matches sentrux's threshold so cross-tool intuition transfers.

The trade-off: a JSONL history grows unboundedly. For most projects (one record per commit, ~250 bytes/row) that's a few hundred KB per year of churn. We considered rotating but defaulted to letting it accumulate; users who want bounded history can post-process with `tail -n 1000 history.jsonl > history.jsonl` or similar.

## v0.3.x follow-ups - chain follower + self-loop reporting

Two small refinements to features shipped earlier.

**Multi-hop re-export chains.** v0.2 only resolved one hop: if `pkg/__init__.py` did `from .sub import Foo` and `pkg.sub/__init__.py` did `from .impl import Foo`, consumers of `pkg.Foo` landed at `pkg.sub` rather than the `pkg.sub.impl` source. The fix is a fixed-point pass over the re-export map after the per-package build:

```
for (pkg, name) -> target in maps:
    visited = {pkg}
    while target has a deeper re-export for `name` and target not in visited:
        visited.add(target); target = deeper_target
    # capped at max_depth=8 to short-circuit pathological loops
```

The visited-set + max-depth guard handle the malicious "evil twin" case where two `__init__.py` files re-export each other under the same name, which would otherwise loop forever. `max_depth=8` is enough for real codebases (FastAPI's deepest re-export chain we have seen is 3) and short enough that cycle-induced misbehaviour is bounded.

**Self-loop reporting.** `find_cycles` previously required `min_size >= 2`, which meant a module that imports itself - rare but possible, particularly through `__init__.py` re-exports - was silently dropped. The new semantics: self-loops are *always* reported regardless of `min_size`; the gate only suppresses incidental DAG-singleton SCCs (which never represent a cycle anyway). This was a behaviour-change for `find_cycles(g, min_size=1)` - it no longer reports isolated nodes - but that mode was uninteresting in practice (it was effectively "list all SCCs," not "list cycles"), so the change makes the function's name match what it does.

## v0.4.0 - MCP server: comparison with sentrux

archy and sentrux both ship an MCP server so AI agents can call the analyzer directly. The surfaces overlap but trade off scope vs. statefulness.

| | sentrux | archy |
|---|---|---|
| Tools | 9 (`scan`, `health`, `session_start`, `session_end`, `rescan`, `check_rules`, `evolution`, `dsm`, `test_gaps`) | 19 (`archy_score`, `archy_cycles`, `archy_check`, `archy_contracts`, `archy_trend`, `archy_impact`, `archy_affected`, `archy_snapshot`, `archy_diff`, `archy_record_baseline`, `archy_graph_focus`, `archy_graph_summary`, `archy_graph`, `archy_high_risk_modules`, `archy_hotspots`, `archy_what_to_refactor_next`, `archy_dsm`, `archy_status`, `archy_simulate`) |
| Session model | Stateful: `session_start` saves an in-process baseline; `session_end` compares against it. | File-based: `archy_snapshot` writes `.archy/baseline.json`, `archy_diff` compares current state against it. The long-lived score history (`.archy/history.jsonl`) is separate and feeds `archy_trend` / `archy_score --strict`. |
| Data behind tools | Snapshot-and-diff against an in-memory baseline. | The CLI's existing JSON shapes - same data agents would read by piping CLI output. |
| Dependencies | Pure Rust, no Python runtime. | Python `mcp` SDK over stdio. |
| Distribution | Single binary. | `uv run archy mcp` (or `pipx run archy mcp` once on PyPI). |

Why the different surface: archy's CLI primitives are already orthogonal (`graph` is the building block; `cycles`, `check`, `score`, `trend`, `impact`, `snapshot`, `diff` are projections). Wrapping each as an MCP tool gives the agent the same composable primitives. `archy_snapshot` + `archy_diff` provide the file-based equivalent of sentrux's stateful session pair, and `archy_impact` adds a forward-looking blast-radius query with no sentrux equivalent. The remaining sentrux tools (`evolution`, `dsm`, `test_gaps`, `rescan`) are either FUTURE.md items (`evolution` ≈ trend deltas, `dsm` ≈ a richer graph projection) or out-of-scope (`test_gaps` requires a coverage source archy doesn't ingest). The 19-tool count includes four graph-navigation tools (`archy_graph_focus`, `archy_graph_summary`, `archy_graph`, `archy_high_risk_modules`) added in v0.10-v0.14 to address the Navigation Paradox finding (large context windows do not eliminate the need for structural navigation), plus `archy_hotspots` (v0.19) for the churn-aware refactor-priority view, `archy_affected` (v0.25, Phase 1 of [`SPEC_INDEX_AND_INSTALL.md`](SPEC_INDEX_AND_INSTALL.md)) for CI-shaped impact lookup, `archy_status` (v0.27, Phase 2) reporting the persistent index's freshness, `archy_simulate` (v0.29) for counterfactual pre-edit consequence checking, and `archy_what_to_refactor_next` (v0.30) fusing the hotspots and edit-risk lenses into one ranked refactor-priority list; these have no sentrux equivalent.

Why stateless: the `.archy/history.jsonl` file is already the source of truth for trend and gating, so making the MCP surface stateless avoids two ways to compare scores. An agent that wants the sentrux session feel calls `archy_record_baseline(path)` at session start and `archy_score(path, strict=True)` at session end - same pattern, different storage shape.

## v0.13.x and beyond - external empirical validation

When archy's agent-feedback-loop framing was first written, it was a positioning bet on a thesis: AI coding agents need a structural-graph feedback loop, not just larger context windows. As of mid-2026 a small external literature bears on that bet; read in full (December 2026), it supports less than these entries first claimed, and each now says what its paper measured. Three pieces matter most for archy's design rationale:

- **The Navigation Paradox** (Feb 2026, [arxiv:2602.20048](https://arxiv.org/html/2602.20048v1), preprint, one author) builds an MCP-based graph navigation tool (CodeCompass) shaped much like archy's `archy_graph` tools. What it measured: one repository, one model, 30 tasks and 258 trials. On the task group with hidden dependencies the graph condition covered 99.4% of the files that had to be read, against 76.2% without the tool; that figure was reached after the author added a checklist at the end of the prompt, which took tool use on that group from 85.7% to all 31 trials. Pooled over the three groups the agent ignored the tool more often than not, and all of that non-use was on the two groups without hidden dependencies (adoption 6 of 27 and 0 of 30, against 31 of 31 on the hidden-dependency group): "Despite an explicit system prompt instruction to call get_architectural_context before editing any file, 58.0% of Condition C trials made zero MCP calls", and the paper calls the tool-ignore rate "the most practically significant finding in this study". The measure is which files were read, not whether the change was correct, and with one model nothing was varied that bears on context-window size. So it is evidence that a graph lookup finds files a search misses, and that an instruction to use the tool is often not enough to get it used, which resembles archy's own record: over 132 transcripts `archy` was called in 84, with a median of zero calls before the first edit ([`WHAT_DIDNT_WORK.md`](WHAT_DIDNT_WORK.md)). An earlier version of this entry called the paper "direct external validation" of the MCP graph tools; it is not.
- **LocAgent** (ACL 2025, [aclanthology:2025.acl-long.426](https://aclanthology.org/2025.acl-long.426/)) ablates its graph: removing traversal lowers function-level Acc@10 from 71.5 to 66.1, and a contain-only graph is only marginally better than no traversal (66.4). It does not ablate invoke and import edges separately, and its keyword search matters more (53.3 without it). The ablation was run on one fine-tuned model. An earlier version of this entry said invoke edges contribute the most; the paper does not rank edge types (#175).
- **Coding-agent failure-mode literature** (Columbia DAPLab, Anthropic, Stack Overflow synthesis, 2026) names the recurring patterns - scope drift, context exhaustion, cross-file reasoning failure, deprecated-pattern propagation - that an architectural feedback loop is supposed to catch. Mapping these to archy's surface yields a concrete priority ordering: cycle/violation gating (shipping), propagation-cost-weighted blast radius (roadmap), per-module risk composite (roadmap).

Detailed citations, a failure-mode-to-archy-capability mapping, and the implied roadmap priority order live in [`RESEARCH_METRICS.md §14c`](research/RESEARCH_METRICS.md). The roadmap entries themselves are in [`FUTURE.md`](FUTURE.md).

## v0.16.0 - call edges as a second edge type (diagnostic)

LocAgent (ACL 2025) was read at the time as showing that invoke edges contribute more to code-localization accuracy than imports, and that reading was the justification given for adding a second edge type. The paper does not rank edge types (#175, #1897); call edges stand on their own use here, not on that citation. v0.16.0 ships call edges as a *diagnostic*, mirroring the [`MacCormack v0.13.3 propagation-cost rollout`](research/RESEARCH_METRICS.md): ship the signal, validate orthogonality on the 27-project benchmark, promote to a score axis at a deliberate version boundary once the design choice (weighted-Newman-Q vs a new sixth axis, the fifth slot having gone to `complexity` in v0.20) is settled.

Three things that shaped the implementation:

1. **Static call resolution in Python is mostly alias-table lookup, not call-graph construction.** The tree-sitter `(call) @call` query gives the callee expression; the leftmost identifier of that expression is what you look up. The per-file alias table built from import statements (`from X import Y as Z` binds `Z` → resolved-target-of-`X.Y`; `import X.Y as Z` binds `Z` → `X.Y`; `import X.Y` binds only `X` per Python's actual import semantics) covers the common cases. Going further - chasing assignments, tracking class attribute resolution, pyan-style heuristics - adds false-positive rate faster than coverage. Matches LocAgent's static-extraction approach.
2. **The depth-differential edges are the interesting ones.** `import pkg; pkg.sub.foo()` adds an import edge to `pkg` (top-level package binding only) and a *call* edge to `pkg.sub` when the submodule is internal. Those call-only edges are the empirical evidence that calls carry signal imports miss - the FUTURE.md framing "two modules can be independent by imports but tightly coupled by calls" holds because attribute access through a single import binding produces statically resolvable call edges deeper than the import target.
3. **Orthogonality was the load-bearing question.** Pre-bench, the worry was that call counts would correlate ≈1.0 with edge counts and thus with modularity / equality. The 27-project bench showed `|r| ≤ 0.229` against every existing axis plus propagation cost - far below the OECD redundancy threshold and the most orthogonal new signal archy has added since v0.2.0. The skew toward extreme values (numpy 52.68 calls/edge, starlette 1.93) does most of the orthogonality lift: scientific-Python and plugin-registry shapes carry very different call densities at similar import-graph shapes, and that's exactly what a new signal should be doing.

The score number didn't change in v0.16 (call diagnostics aren't folded in), but absolute edge counts moved on some projects (e.g., numpy 1192 → 1342, +13%) because call-only edges to deeper submodules are now created. That flows into modularity / equality at the second decimal place. Pre-existing trend histories remain comparable within the existing 0.02 tolerance, but the cleanest practice is `archy score --record` once on each project after the upgrade.

## v0.17.0 - per-function cyclomatic complexity (diagnostic)

McCabe CC ships as a diagnostic in v0.17. The walker in `src/archy/complexity.py` counts branch nodes (if/elif/for/while/except/case/conditional_expression/boolean_operator/comprehension-clauses) over the same tree-sitter parse the import-graph build already uses, so the AST cost is amortized. Per-function rows roll up to per-module aggregates (`function_count`, `cc_sum`, `cc_max`, `cc_mean`) on internal graph nodes and to project-wide aggregates on `archy score`'s `inputs`. Same diagnostic-first precedent as v0.16 calls and v0.13.3 propagation cost: no score-axis change in this release.

Three things shaped the implementation:

1. **The tree-sitter walk is cheap, but only if it shares the parse.** First cut had `complexity.compute_function_complexity(source)` parsing each file independently. Refactor: expose `walk_functions(root_node, source)` and call it from `parser.parse_source` after the import / call extractions, so one `Parser.parse()` per file feeds all three walks. The integration test in `tests/test_graph_build.py` covers the wiring; the unit tests in `tests/test_complexity.py` still call the bytes-in convenience entry point.
2. **Nested defs and class bodies need separate counters.** A naive descendant walk inflates outer-function CC with branches inside `def inner(): ...` or class-scope `if`. Skip both during the branch-counting BFS (each inner def gets its own FunctionComplexity row), and recurse into class bodies for method discovery only - branches at class top-level (`if SETTING: x = 1` patterns at module / class scope) belong to no function. The test `test_class_body_top_level_branches_do_not_count_for_any_function` pins this.
3. **The empirical headline is orthogonality, not absolute numbers.** On the 27-project bench, `cc_mean` lands at max `|r| = 0.197` against the four score axes plus propagation cost plus calls-per-edge - more orthogonal than v0.16's call density (max 0.229) and substantially more so than any existing axis pair (median `|r| ~ 0.32`, max `0.61`, on the current bench). That promotion landed in v0.20.0 as a 5th score axis (`complexity = 1 - clamp((cc_mean - 1) / 5, 0, 1)`, widened to `/8` in v0.23.0 after the original calibration zeroed the geomean on real-world repos with `cc_mean in [6, 9)`), additive rather than a replacement. The Gini-of-CC redesign of the equality axis stays on the roadmap; promoting cc_mean as a new axis was the smaller blast radius and the design left room for the equality redesign to land later without undoing this work. Detailed empirics in [`RESEARCH_METRICS.md` §17](research/RESEARCH_METRICS.md).

Cognitive complexity (Sonar / Campbell 2017) didn't ride along despite the original "free with CC" framing - the Sonar definition needs nesting-depth bookkeeping that doesn't fit the single-pass BFS. Type-hint coverage same status. Both are open follow-ups using the same `function_definition` AST surface; the call-graph PR established the precedent that diagnostic-first means one signal at a time so the bench can isolate its contribution.

## v0.18.0 - hotspots = CC x per-file churn (diagnostic)

`archy hotspots` ships in v0.18 as a per-file refactor-priority ranking: `cc_sum * git-commit-count` per internal module, with zero-CC and zero-churn rows filtered out so the list flags only files that score on both axes. Tornhill's "Code Red" formulation in `docs/research/RESEARCH_METRICS.md` §8, made cheap by v0.17's CC pass (the `cc_sum` aggregate is already attached to every internal graph node) and a single `git log --name-status -M --format=` invocation (rename-aware: `R`-status lines fold pre-rename churn onto the current path). Diagnostic only - not folded into `archy score`; the metric is a per-file ranking, not a project-level signal, so it's never going to be a score axis.

Three things shaped the implementation:

1. **`cc_sum` over `cc_max` for the CC half.** Radon's classic hotspots formulation uses per-file CC totals, not the worst single function. A file with twenty CC-7 functions is a bigger refactoring target than one with a single CC-15 function, even though `cc_max` would rank the second one higher. The `setuptools` extreme in `RESEARCH_METRICS.md` §17 (one function at CC=340, mean of 2.91) is the cautionary case: ranking on `cc_max` would surface that single dispatcher every time and bury the actual breadth-of-complexity signal.
2. **Zero-component filtering, not just sort-then-truncate.** Bare `__init__.py` files have `cc_sum=0` and would silently land at the bottom of the ranking with score=0. Stable files with `churn=0` (since the chosen `--since` window) would too. Both are noise rather than signal, and dropping them at the source makes the top-K interpretable: every row scored on both axes.
3. **One `git log` pass, no per-file commands.** The naive shape (`git log -- <file>` per file) is N+1 and slow on big repos. `git log --name-status -M --format=` streams one process and one parse for every `.py` file at once, with rename detection (`R`-status lines) folding a moved file's pre-rename commits onto its current path. Implementation note that mattered: paths must be `Path(...).resolve()`d on both sides to match the graph node's `path` attribute, which is the absolute filesystem path produced by `parse_file`.

The `--since` window default was settled empirically against the 27-project bench in `bench/hotspots_results.md`. Headline: median Jaccard(full, 12mo) = 0.60 (the window genuinely matters), median Jaccard(12mo, 6mo) = 0.74 (the meaningful boundary is "full vs ~12 months", not "12 vs 6"), median `stale_full_frac` = 0.25 (full history carries about 25% recency contamination on the median project). The kicker: low-activity codebases (`mkdocs` collapses to 1 hotspot at 12 months, `httpx` to 10) make a 12-month default unworkable - the metric would vanish on stable codebases. Default stays full history; `--since` is documented as the "what should I refactor right now" lens, and the docstring carries the recency-contamination caveat so readers understand what they're reading.

The open follow-up - an MCP-tool surface so an agent can read the ranking without spawning a CLI - landed in v0.19.0 (`archy_hotspots`).

## v0.19.0 - archy_hotspots MCP tool

`archy_hotspots` ships as the MCP-side surface for the v0.18 ranking. Signature mirrors the CLI: `archy_hotspots(path, top=20, since=None)` returns `{since, total, shown, hotspots: [{module, path, cc_sum, churn, score}], note}`. The agent loop now has two coordinated answers to the "should I be careful here?" family of questions: `archy_high_risk_modules` for the structural / git-free view ("is this edit dangerous?" via propagation cost x fan-in x instability), and `archy_hotspots` for the churn-aware view ("where is the refactoring leverage?" via cc_sum x commit count). Both surface top-N rankings with each row broken into its components so the agent can see why a module ranks high.

One design decision was load-bearing here, and it took a pushback to get right:

**Graceful diagnostic on non-git projects, not a hard failure.** First instinct was to mirror the CLI's `ClickException` ("path is not inside a git repository"). The pushback: there is a wider audience than that error message implies. The MCP tool runs in an agent loop, and an agent that hits a hard error on a perfectly valid Python project (vendored snapshot, freshly-unpacked tarball, sparse checkout, anything that hasn't been `git init`'d locally yet) has no good way to recover except to crash and report. Returning `{hotspots: [], note: "..."}` with a pointer at `archy_high_risk_modules` as the git-free alternative lets the agent pivot in a single tool call. The bar to enable hotspots is much lower than it sounds - a local `git init` is sufficient, no remote required - but the tool doesn't need to know that; it just needs to say "this metric needs git history; if you don't have it, here's the structural cousin." Same pattern as `archy_contracts` returning a `not_available` payload when `archy[contracts]` isn't installed.

The synthesize-`churn=1`-for-everything alternative was rejected: it makes the metric degrade to "rank by cc_sum", which is already trivially available via `cc_sum` on every internal node of `archy_graph_summary`. Adding a second pathway to the same information would just create confusion about which tool to call.

## v0.35.0 - MCP surface modernization (2025-2026 spec)

An audit of the `archy mcp` surface against current MCP best practice (a verified deep-research pass over the Anthropic engineering guidance and the modelcontextprotocol.io spec, tracker [#230](https://github.com/hslee16/archy/issues/230)) drove four non-breaking refinements over the existing 19 tools. The disciplining principle: improve the *surface* (annotations, response shape, error contract), do **not** add or remove tools (the 19-to-13 consolidation is breaking and was deferred to a version boundary, [#227](https://github.com/hslee16/archy/issues/227)). Four decisions were load-bearing:

- **Annotations enable client auto-approval ([#225]).** All tools now declare `readOnlyHint:true` + `destructiveHint:false` + `idempotentHint:true` + `openWorldHint:false` plus a human-friendly `title`. Under the spec's cautious defaults an un-annotated tool is assumed destructive/open-world, so a client cannot auto-approve it; declaring read-only lets a trusted client skip the confirmation prompt on every read. Wire gotcha: FastMCP's `title=` kwarg lands on `Tool.title` (top-level), not `annotations.title`.

- **Verify-first on structured output ([#228]).** The 2025-06-18 `outputSchema` + `structuredContent` contract turned out to ship *for free* via FastMCP (every tool already declared a schema and returned conforming structured content). So the ticket was not new code but making the property explicit and regression-proof: docs of the wire shape plus a conformance test validating each tool's `structuredContent` against its `outputSchema` (including the in-band error variants, which are `anyOf` members). Bare-sequence and union returns wrap under a top-level `result` key because `structuredContent` must be a JSON object.

- **Concise-by-default response shaping ([#226]).** The token-heavy `archy_dsm` / `archy_graph` gained a `response_format="summary"|"full"` enum defaulting to summary, so a routine call does not dump the whole matrix/graph into context (the DSM summary runs ~89% smaller). The full mode is capped with a `*TooLargePayload` union-refusal, reusing the existing `GraphTooLargePayload` pattern rather than inventing a `truncated: bool` flag - a typed refusal forces the agent to handle it instead of silently treating a truncated result as complete. `archy_graph`'s summary returns the same shape as `archy_graph_summary`, which deliberately sets up that tool's removal in the #227 consolidation as a mechanical change.

- **One error model, in-band for recoverable conditions ([#229]).** Error reporting had drifted into three patterns (raises, in-band `*ErrorPayload` union members, advisory fields). Standardized onto three tiers: protocol errors (FastMCP), `isError:true` for usage errors (bad argument value, malformed config, scan-too-large), and in-band results (`isError:false`) for *recoverable* conditions the agent branches on. The key choice was in-band over `isError:true` for "no usable result" cases - it keeps the structured-output conformance clean and treats "no baseline yet, snapshot first" as data, not a failure. This generalizes the exact v0.19 decision above (the `note` graceful-diagnostic, "same pattern as `archy_contracts` returning a not-available payload"): `archy_check` with no `archy.yaml` now returns an in-band `CheckErrorPayload` instead of raising, matching `archy_diff` / `archy_dsm`. A *malformed* config still raises, because a broken config is a usage error the agent cannot recover from by retrying.

## v0.36.0 - MCP tool consolidation (#227, June 2026)

The breaking final item of the #230 modernization tracker. The surface had grown to 19 tools with several overlapping clusters; tool definitions sit in the agent's context before any work, and large, similarly-named sets degrade tool-selection accuracy. v0.36 shrank it to 13 by clean removal (no aliases), folding each removed tool into a survivor via a mode/lens/param switch. Design notes:

- **Clean removal over aliases.** Keeping the old names as deprecated shims would have left `tools/list` at ~19 entries, which is exactly the cost #227 set out to cut: aliases defer the token saving rather than achieving it. The discoverability gap (an agent that knew the old name gets an unknown-tool error) is handled where agents actually look, in the *surviving* tools' descriptions ("replaces `archy_X`"), not in source comments they never read. Source comments at the deletion sites serve human maintainers only.

- **The folds reuse existing helpers; the CLI is untouched.** MCP and CLI are independent presentation layers over the same lib functions, so the consolidation is MCP-only: `archy impact`, `archy affected`, `archy hotspots`, etc. stay as separate CLI commands. `archy_impact(mode="affected")` routes to `mcp_runs.run_affected`; `archy_graph(focus=...)` routes to `mcp_runs.run_graph_focus`; the refactor lenses filter `compute_refactor_priorities` output (the lib fn is unchanged). v0.35 had already pre-shaped the graph fold by making `archy_graph(response_format="summary")` return the exact `archy_graph_summary` shape, so that removal was mechanical.

- **Lens semantics carry one documented behavior change.** `archy_what_to_refactor_next(lens="structural")` applies the `min_risk` floor that the old `archy_high_risk_modules` never had, so a very clean project can return fewer rows; callers pass `min_risk=0` to restore the old "top-N unconditionally" behavior. `lens="behavioral"` re-sorts by `hotspot_score` to match the old `archy_hotspots` ranking exactly (the fused `priority` would otherwise let a both-lens module outrank a bigger pure hotspot).

- **BC-breaking, so it landed at a version boundary.** Removing/renaming tools breaks clients pinned to the old surface, so the plugin pin lower bound moved `archy>=0.31,<1.0` -> `archy>=0.36,<1.0` (old archy versions can no longer satisfy a plugin that expects the consolidated names), with the tool-count and tool-name updates propagated across the installer's `TOOL_NAMES`, both SKILL.md mirrors, README, and the spec/agent-loop docs in lockstep.

## Competitive landscape (May 2026 survey)

Sentrux was the inspiration and is treated as a peer throughout this document, but it is not the only adjacent tool. A May 2026 web survey grouped the field into seven buckets. Recording it here so the design rationale doesn't drift toward "us vs. sentrux" when the actual landscape is wider.

**1. Real-time architectural sensors for AI agents.** Closest in *positioning*.
- [sentrux](https://github.com/sentrux/sentrux) - 52 languages, Rust + tree-sitter, single `quality_signal` (0-10000), live treemap. Breadth-first by design. Archy's depth-first counterpart on the Python side.
- [`camilooscargbaptista/architect`](https://github.com/camilooscargbaptista/architect) - 2026 Claude Code plugin, language-generic, 0-100 score, 9 MCP tools, anti-pattern detection. Closest in *shape* (AI-agent-facing, MCP, single score) but generic across languages and less rigorous than archy or sentrux.

**2. Python architectural-contract tools.** The enforcement slice archy already integrates with.
- [import-linter](https://github.com/seddonym/import-linter) - de-facto contract enforcer, five contract types (Layers, Forbidden, Independence, Protected, AcyclicSiblings). Archy wraps it via `archy contracts` (v0.8.x). `.importlinter` is the canonical contracts config; archy.yaml's `forbid:` fallback is a zero-config onramp only (cannot express `ignore_imports`, so any project that needs to whitelist a legitimate transitive edge must use `.importlinter`).
- [grimp](https://github.com/python-grimp/grimp) - the import-graph library powering import-linter.
- [tach](https://github.com/tach-org/tach) (gauge.sh) - Rust-implemented Python-target enforcer; `tach sync` / `tach check`, layered architecture, VS Code + pre-commit. The most active mainstream competitor for *enforcement*. No score, no trend, no MCP.
- [layer-linter](https://pypi.org/project/layer-linter/) - deprecated, folded into import-linter.

**3. Architecture-as-tests (pytest-style).** Different DX, same target.
- [PyTestArch](https://pypi.org/project/PyTestArch/), [pytest-archon](https://github.com/jwbargsten/pytest-archon), [ArchUnitPython](https://github.com/LukasNiessen/ArchUnitPython), [pytest-imports](https://github.com/nwilbert/pytest-imports) - all ArchUnit-inspired; rules expressed as unit tests. No trended score, no MCP.

**4. Visualization / cycle detection (older generation).**
- [pydeps](https://github.com/thebjorn/pydeps) - Graphviz visualization, cycle highlighting. No enforcement.
- [pycycle](https://github.com/bndr/pycycle) - cycles only.
- snakefood - Python-2 era, unmaintained.
- [modulegraph](https://pypi.org/project/modulegraph/), [importlab](https://github.com/google/importlab) - bytecode/AST graph libraries.

**5. Complexity / health trends (adjacent, not import-graph).**
- [wily](https://pypi.org/project/wily/) - trends *complexity* across git history; closest to archy's "trended score" idea but at the function/cyclomatic level, not architectural.
- radon, lizard, [cohesion](https://github.com/mschwager/cohesion) - point-in-time complexity / LCOM metrics.
- [deptry](https://github.com/fpgmaas/deptry) - package-level unused/missing deps; orthogonal.

**6. Semantic code lookup for AI agents (the *librarian* role).** Adjacent, not competing.
- [colbymchenry/codegraph](https://github.com/colbymchenry/codegraph) - tree-sitter symbol graph (19+ languages) into SQLite + FTS5, MCP tools for `search` / `callers` / `callees` / `context` / `impact`, native FS-event watcher, framework-route detection across 13 web frameworks, one-shot `npx` installer with auto-detection across Claude Code / Cursor / Codex / opencode. Benchmark headline: 92% fewer tool calls / 71% faster on six real codebases vs raw grep/Read exploration. Plays a *different* role from archy: it answers "where is X and what calls it?" (librarian) where archy answers "is this getting worse?" (judge). Surveyed May 2026 while scoping v0.25's install + affected + cache work. We ported three things explicitly: (1) the *persistent SQLite index + debounced FS watcher* pattern (Phase 2 of [`SPEC_INDEX_AND_INSTALL.md`](SPEC_INDEX_AND_INSTALL.md)), (2) the `affected` CLI shape for mapping `git diff` to impacted tests, (3) the installer registry that auto-detects agents and writes MCP config + rules-file + permission allowlist (plus a Claude Code plugin manifest as the lowest-friction surface for Claude users). We *did not* port tree-sitter symbol indexing, FTS5 symbol search, framework-route detection, or any `context`-style tool that returns code; those belong to the librarian role and would dilute archy's judge positioning. Distribution mirror: codegraph ships via `npx`, archy ships via `uvx` (Python-native equivalent), no Node toolchain pulled into the install path.
- [tirth8205/code-review-graph](https://github.com/tirth8205/code-review-graph) (CRG) - the largest tool in this bucket by traction (~18k GitHub stars by mid-2026 vs archy's handful; v2.3.5, Python package, MIT). Same plumbing as archy at the surface (tree-sitter -> SQLite graph, incremental re-parse, `watchdog` watcher + multi-repo daemon, MCP + CLI, agent-install auto-detection, blast-radius), but a *librarian*, not a judge: its job is to return the minimal token-efficient context an agent needs to read. 30 MCP tools, 5 workflow prompts, 30+ languages, optional vector embeddings + FTS5 hybrid search, D3 visualization, GraphML/Neo4j/Obsidian/SVG export, hub/bridge/surprise/knowledge-gap analysis. Published reproducible benchmarks are all *retrieval* metrics: 38x-528x token reduction, 100% impact recall, 0.71 avg F1 across 6 repos with pinned SHAs (`eval/scorer.py` computes token-efficiency / MRR / precision-recall-F1 - it scores CRG's own retrieval, never the codebase). Code-verified June 2026 (cloned v2.3.5, read source) for what it does *not* have, which is precisely archy's wedge: **no composite architectural-health score, no trended history, no regression gate** (CLI subcommands are `install/init/build/update/watch/status/visualize/wiki/repos/eval/mcp` - no `score`/`check`/`contracts`/`trend`/`--strict`); **no layer-rule or import-linter contract enforcement** (the `contract`/`layer` source hits are Solidity parsing and CDK class suffixes); **no counterfactual `simulate`**; "modularity" appears only as the Leiden community-detection objective, not a scored axis. Two capabilities sit on CRG's side of the line that archy deliberately lacks: (1) a per-change *review-risk* score (`changes.py::compute_risk_score`, 0-1 from flow criticality + test-coverage gap + cross-community coupling + caller count, surfaced via `detect_changes_tool`) - the nearest cousin to archy's `edit_risk`/`high_risk_modules`, but ephemeral per-call and aimed at "what should a reviewer read now," never recorded or gated; (2) **source-mutating refactor** (`refactor_tool`/`apply_refactor_tool`: rename previews, dead-code detection, preview-then-apply edits to disk) - archy is strictly read-only/advisory and writes no source. The takeaway is the same as codegraph but with a starker traction gap: CRG owns the librarian/review-assistant role at scale; archy's defensible answer is *not* to chase its breadth (languages, retrieval, visualization, refactor-apply - all off-mission per Non-goals) but to be the governance/verification layer CRG verifiably is not (score + gate + contracts + simulate). It is a clean compose target for the judge-as-reranker seam below: CRG retrieves and even edits, archy says whether the structure regressed.

**7. Commercial / enterprise.** Different buyer, similar idea.
- [CodeScene](https://codescene.com/product/code-health) - `CodeHealth` score, behavior-aware (combines git history with code). Strongest commercial story for "single trended health metric."
- [Structure101](https://structure101.com/) (acquired by Sonar) - tangles + excessive complexity as TD measures.
- Sonargraph, NDepend (.NET), Lattix - DSM-based architectural analysis, enterprise pricing.

### What this implies for archy's design

As surveyed in May 2026, the only tools sharing **all** of {Python-native, import-graph, layer rules, trended score, MCP server} were archy and the generic Claude Code `architect` plugin. That sentence missed pyscn, which has four of the five (counting a Go binary that analyses only Python as Python-native) and lacks only the trended score: see the December update below. Cross-referenced against the most-cited competitors:

| Capability | archy | sentrux | tach | import-linter | pytest-archon | CodeScene |
|---|---|---|---|---|---|---|
| Python-deep (transitive contracts) | ✅ | ❌ | partial | ✅ | partial | ❌ |
| Multi-language | ❌ | ✅ (52) | ❌ | ❌ | ❌ | ✅ |
| Single trended score | ✅ | ✅ | ❌ | ❌ | ❌ | ✅ |
| MCP server for agents | ✅ | ✅ | ❌ | ❌ | ❌ | ✅ (licensed, see update) |
| Tree-sitter (in-flight edits) | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| YAML rules (no code) | ✅ | partial | ✅ | ✅ (INI/TOML) | ❌ | n/a |
| OSS | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |

Archy's defensible positioning is **Python depth**: transitive contracts via import-linter, SDP-violation rule, NCCD/propagation cost, `if TYPE_CHECKING:` awareness (cycles only, opt-in, #520), type-hint coverage, decorator/descriptor-aware call resolution - the things a 52-language tool structurally cannot fold in without privileging Python. Sentrux's defensible positioning is **language breadth**. That division is settled; the two tools are not on a collision course and the roadmap does not need to defend against multi-language pressure.

The realistic threats on archy's wedge come from inside its own bucket:
- **tach** adding a trended score + MCP server (technically small additions on its existing Rust foundation).
- **sentrux** adding deeper Python semantics, which would erode the depth wedge for users with Python-only repos.

The defense in both cases is to keep moving on Python-canonical metrics (Martin's SDP, MacCormack's propagation cost, the import-linter contract algebra, call edges) that are differentiated by their Python-specific resolution, not by their existence.

### December 2026 update (checked 2026-12-23)

The survey above is kept as written in May, except for the CodeScene MCP cell in the table. Neither threat it named has happened.

- **[sentrux](https://github.com/sentrux/sentrux):** no commit since 2026-03-19 (v0.5.7).
- **[tach](https://github.com/tach-org/tach/releases):** maintenance releases since v0.35.0 (2026-05-12), with no features.
- **Quiet:** [pytest-archon](https://github.com/jwbargsten/pytest-archon) has had no commit since September 2025, and the recent [deptry](https://github.com/fpgmaas/deptry) commits sampled were CI and dependency work. [wily](https://github.com/tonybaloney/wily) has low activity (2.0 alphas in April). [`architect`](https://github.com/camilooscargbaptista/architect/releases) was quiet from April until v10.0.0 (2026-12-09), which added Claude plugin packaging. [pydeps](https://github.com/thebjorn/pydeps/commits) is maintained, with fixes in September and October.

What the May survey does not have:

- **[Zügel](https://github.com/hello2morrow/zugel)** (hello2morrow, commercial): rules, cycles, a ratchet and cut suggestions for Python, Java and C#, served to agents over MCP. These are vendor claims. It is a separate product from Sonargraph that uses [part of Sonargraph's rule language](https://blog.hello2morrow.com/2026/07/sonargraph-mcp-2/). It is sold [on its own](https://www.hello2morrow.com/products/zugel/pricing) or [bundled with Sonargraph](https://blog.hello2morrow.com/2026/12/sonargraph-ai-team-license/). In our judgement it is the closest thing to archy by feature set.
- **[Sonar's MCP server](https://github.com/SonarSource/sonarqube-mcp-server/releases)** gained an opt-in architecture toolset in 1.31.0 to 1.34.0 (November to December 2026). It added instructions telling agents to read the architecture before editing in 1.33.0 and [removed them in 1.34.0](https://github.com/SonarSource/sonarqube-mcp-server/compare/1.33.0.5260...1.34.0.5518).
- **[CodeScene's MCP server](https://github.com/codescene-oss/codehealth-mcp)** dates from October 2025, so the May table was already wrong about it. It works against a CodeScene licence or token.
- **[Enola](https://github.com/enola-labs/enola):** snapshots with a build receipt, and a PR action that resolves the base commit with no stored baseline (project claims).
- **[fallow](https://github.com/fallow-rs/fallow):** an `audit` command that needs no baseline file, with exit codes 0, 1 and 2. TypeScript and JavaScript only.
- **[import-linter](https://github.com/import-linter/import-linter)** moved to its own organisation and has [six contract types](https://github.com/import-linter/import-linter/tree/main/docs/contract_types), adding `private_modules`.
- **[uncycle](https://github.com/haampie/uncycle)** (new in September 2026): lists the imports to delete to break cycles, with a baseline mode.

**Test selection,** a bucket the May survey did not have, sits next to `archy affected`:

- **[pytest-impacted](https://github.com/promptromp/pytest-impacted):** a pytest plugin selecting tests from a static import graph, including `conftest.py`, dependency-file and mock-patch-string changes. In our judgement it is the closest thing to `archy affected`.
- **[snob](https://github.com/alexpasmantier/snob):** a Rust test selector for Python with a run-all-on-change list, labelled alpha by its author.

**Added 2026-12-31: five tools the survey and the update above had missed.** Each README, repository description and the GitHub API were read on that day. Star counts and versions date quickly and are given only to show scale.

- **[pyscn](https://github.com/ludo-technologies/pyscn)** (MIT, written in Go, analyses Python only; about 1,100 stars, v1.35.0). The closest tool to archy's shape that these notes had not named. Its README says "One command scores your whole codebase (0-100 with an A-F grade)", lists "circular imports, layer rule violations (clean / layered / hexagonal / MVC presets)", gates with `pyscn check --select deps .`, and says "the bundled `pyscn-mcp` server exposes the same analyses as MCP tools". That is four of the five properties in the "only tools sharing all of" sentence above. The fifth, a recorded and trended score, it leaves to the user: its health-score page says "To track health over time, persist `summary.health_score` from the JSON output per commit and compare in CI", its `docs/ARCHITECTURE.md` lists "Code quality trends" as an unchecked roadmap item, and "trend", "history" and "baseline" do not occur in the README. It also covers clone detection and complexity, which the import-graph tools here do not. Its closed issues are worth reading when working on archy's resolver, because they are cases any Python import-graph tool has to decide: [#827](https://github.com/ludo-technologies/pyscn/issues/827) (imports under `if __name__ == "__main__":` counted as load-time cycles), [#828](https://github.com/ludo-technologies/pyscn/issues/828) (a bare stdlib import resolving to a same-named project module) and [#829](https://github.com/ludo-technologies/pyscn/issues/829) (cycles through a package `__init__` missed).
- **[deply](https://github.com/vashkatsi/deply)** (BSD-3-Clause, Python; about 170 stars, v1.3.3). Its repository description is "Keep your python architecture clean." Layer rules in a `deply.yaml`, with `disallow_external_imports`, a violation baseline and inline `# deply:ignore` comments. Its README mentions no score and no MCP server. Same bucket as import-linter and tach.
- **[fensu](https://github.com/sqlstack-io/fensu)** (Apache-2.0, Rust; 7 stars, v0.33.4). Its repository description is "A structural linter that enforces layers, module roles, and function shape in Python", though its README says it covers "Python, Rust, TypeScript, JavaScript, and Svelte"; its init command "installs agent guidance". New and small.
- **[repowise](https://github.com/repowise-dev/repowise)** (AGPL-3.0, Python; about 8,700 stars, v0.66.0). An index for coding agents with "ten MCP tools" that also reports a per-file health score. Same bucket as code-review-graph (a librarian), with more judging features than that bucket had in May. Its comparison figures are its own.
- **[ImpactGate](https://github.com/officefloor/ImpactGate)** (Apache-2.0, Python; about 70 stars, v0.4.2). "A merge gate that flags changes piling complexity onto code that is already complex". Adjacent to `archy health` and `archy diff`, not to the import graph.

One figure in the May text has moved: code-review-graph is at about 33,000 stars and v2.4.0.1, against the "~18k" and v2.3.5 recorded above.

**The threats as they stand now:** a commercial tool that already combines rules, a ratchet and MCP for Python (Zügel), a large vendor adding architecture tools to an MCP server agents may already run (Sonar), and focused single-purpose tools covering one archy command each (pytest-impacted, uncycle).

## Judge vs librarian: still a boundary, now also a synergy seam (May 2026)

Revisited the bucket-6 "judge not librarian" stance against the recent agent research (Navigation Paradox, LocAgent, Constraint Decay, the exemplar-surfacing deep-dive in [`research/RESEARCH_METRICS.md` §14c.5](research/RESEARCH_METRICS.md)). The stance holds, but it sharpens.

**The boundary is not "no navigation," it is "no code-return and no semantic/symbol search."** archy already ships a lot of navigation - `archy_impact` (blast radius), `archy_graph_focus` (bounded neighborhood with edge metadata + import line numbers), `archy_affected`, `archy_high_risk_modules`, `archy_hotspots`. None of these are librarian features: they navigate *the judgment* (which modules are structurally implicated/fragile), not *the code* (they never return source, and never do FTS5/symbol/embedding search). The Navigation Paradox (§14c.1) and LocAgent (§14c.2) papers are the nearest external evidence, and it is narrower than this note first said: the first shows a graph lookup reaching files a text search misses on one repository, the second shows graph traversal adding about five points of localization accuracy on one fine-tuned model while its keyword search matters more, and neither tests context-window size.

**Why the boundary still holds** (no FTS5/symbol search, no code-returning `context` tool, no embeddings retrieval, no framework-route detection):
1. It is commodity and well-owned - Cursor, Cody, and [codegraph](https://github.com/colbymchenry/codegraph) do retrieval, and do it well (codegraph: 92% fewer tool calls). A worse second copy dilutes the depth wedge.
2. Naive retrieval actively *hurts* - the exemplar deep-dive surfaced the ICL result that uncontrolled similar-code retrieval degrades generation up to 15%. archy adding retrieval would inherit that liability.
3. Depth is the defensible wedge - Python-canonical judgment is what a 52-language librarian structurally cannot fold in.

**The synergy seam (new): judge-as-reranker, downstream of a librarian.** The highest-value move is not archy *becoming* a librarian but archy sitting *after* one: the librarian retrieves candidates (similarity), archy ranks/filters/annotates them (structural quality). The ICL literature is explicit that example *quality* dominates outcomes while *similarity* is the retriever's job, so the two compose cleanly. `archy_exemplars` ([#138](https://github.com/hslee16/archy/issues/138)) is the first deliberate instance: "given a peer group, which member is the structurally cleanest to copy?" `archy_affected` / `archy_impact` are earlier shapes of the same idea. The win is interop, not absorption: keep verdicts trivially consumable by a librarian (stable module IDs, `file:line` anchors, which `archy_graph_focus` already emits), so "Cody finds the candidates, archy says which one is structurally safe" rather than "archy replaces Cody."

Refined stance in one line: **archy stays a judge, keeps navigating its own graph to make verdicts addressable, refuses code-return and semantic search, and gets *more* synergistic by acting as a re-ranking/annotation layer a librarian feeds into.** Caveat: "synergy" invites scope creep, so any new surface must still pass the audience test ("what does this give an agent it doesn't already have?") and the no-retrieval line.

## Community partitioner: greedy stays, louvain rejected (June 2026, #190)

Prompted by Graphify (which uses Leiden community detection), evaluated swapping archy's two greedy-modularity call sites (`score.py:compute_modularity`, `dsm.py:_group_by_community`) to NetworkX's native `louvain_communities`. Built `bench/community_partitioner.py` to measure greedy vs seeded louvain across the 11-repo corpus plus synthetic graphs. The data (`bench/community_partitioner_results.md`) rejected the swap for both paths:

1. **Marginal real-corpus Q gain.** Louvain's Q advantage over greedy is large only on the regular synthetic graphs greedy handles poorly (+0.13 to +0.22); on real codebases it is marginal and sometimes negative (mean +0.008, range -0.010..+0.050). Community counts barely differ on real repos (e.g. fastapi 267/267).
2. **No DSM cohesion win (the advisory path's actual product).** Block coverage -- the fraction of import edges staying inside a community, the interpretable "are the blocks cohesive?" measure the DSM grouping is for -- is *lower* under louvain on all 11 real repos (mean -0.053). Because community counts are comparable, that is not a granularity artifact: at similar block counts louvain's blocks are simply less cohesive, since it spreads edges across more boundary crossings. The swap's entire rationale (cleaner blocks) is unsupported.
3. **Louvain is not insertion-order deterministic.** Across three deterministic node reorderings under a fixed `seed=0`, louvain is repeat-stable (run to run) but order-stable on only 2/14 graphs: its partition *membership* changes with parse order. Greedy is order-stable on all 14, measured directly here, not just cited from the [2026-06 adversarial review](https://github.com/hslee16/archy/issues/180). For the score this is disqualifying (a parse-order-dependent score breaks cross-environment reproducibility and sentrux comparability). For the advisory DSM path it means the blocks an agent reads differ run to run on the same code -- a visual-consistency cost. (It is *not* a `diff_dsm` regression: `diff_dsm` is name-keyed and reorder-robust, so its added/removed/weight-changed output is invariant to grouping. Greedy's own layout is membership-stable; only equal-size block *labels* can reorder, a minor pre-existing tiebreak detail.)
4. **Score-path switch breaks continuity.** Re-deriving the modularity axis from louvain would move it by up to +0.14 per project, breaking `.archy/history.jsonl` trend continuity and sentrux number-matching for no real-corpus quality win.

Leiden's well-connectedness guarantee (the reason it would beat *louvain*) could change the advisory-path calculus, but it needs the `leidenalg` + `python-igraph` C dependency, which is off archy's pure-Python path; deferred, not adopted. Net: the experiment did its job and produced a negative result. Greedy stays. The follow-up score-shape question (should `overall` reflect single structural regressions at scale, independent of partitioner) is tracked separately in [#192](https://github.com/hslee16/archy/issues/192).

## v0.37.0 - duplicate-function detection (a surfacer, not an oracle)

Shipped `archy duplicates` (CLI) + `archy_duplicates` (MCP, 14th tool): cluster functions with identical normalized AST-shape (tree-sitter, identifiers/literals folded, blake2b over the node-type stream), two-tier output (primary vs demoted same-class/boilerplate variants), with an `exact` flag for byte-identical (Type-1) clusters. Advisory only, never a score axis. The engineering was straightforward; the *research discipline* is the learning.

1. **~50% refactorability precision is the expected ceiling, not a bug.** A 94-source adversarially-verified literature review established that up to 71% of real clones are benign (Kapser & Godfrey), no production tool (SourcererCC 91%, NiCad ~99%, Deckard 93%) solves benign-vs-refactorable (they measure Type-1/2/3 *similarity*, a different question), and the boundary is genuinely semantic (a real dup and an intentional one both differ by one token; even human labelers disagree ~15%). So the tool is deliberately reframed as a same-shape *surfacer* whose semantic call is left to the reader/agent - archy's judge-not-librarian role - rather than chasing a precision number pure syntax cannot reach.

2. **Empirical honesty caught an optimistic number.** An initial 3-repo exact-tier spot-check read ~69%; a broader 12-repo, 60-cluster, domain-stratified re-validation corrected it to ~63% (95% CI [51%, 74%]) with large domain variance (ORM/SDK 80%, scientific/ML 33%). The scientific/ML crash is ~99% test-code and vendored duplication (numpy's entire exact tier is parallel test suites); source-only precision is ~74%. Small favorable samples flatter; the corpus-wide gate is what tells the truth. See [`RESEARCH_METRICS.md` §12b-§12d](research/RESEARCH_METRICS.md).

3. **Two research levers, distinctly tracked.** Precision beyond syntax needs change-history co-change (>94% in the literature, the principled demoter of intentionally-independent copies; [#131](https://github.com/hslee16/archy/issues/131)) plus cheap path-scoping of test/vendored code ([#247](https://github.com/hslee16/archy/issues/247)). Recall is capped because exact-shape-hashing is Type-1/2-only and misses Type-3 near-miss clones entirely (the plurality of real duplication); the fix is a token-overlap / MinHash primitive ([#246](https://github.com/hslee16/archy/issues/246)). The de-normalize insight (identifier normalization is a precision-reducer) is what motivated the `exact` tier and measurably helped.

4. **Additive MCP tool, no plugin-pin bump.** Growing the surface 13 -> 14 is backward-compatible, so `archy>=0.36,<1.0` stands (contrast v0.36's BC-breaking consolidation). Adding a tool still touches the known coupling points: `install.base.TOOL_NAMES`, the `test_mcp` expected-tools set, the Claude permission-seed snapshots, and both `SKILL.md` mirrors.

## v0.38.0 - v0.40.0 - resolving the two duplicate-detection levers

v0.37 point 3 named two research levers, precision beyond syntax (change-history co-change) and recall beyond Type-1/2 (a Type-3 primitive). The next three releases shipped both, and building the precision lever first produced a piece of infrastructure worth more than the duplicate feature it served.

1. **The precision lever is a general diagnostic, not a duplicate-only helper (v0.38, #131).** Change coupling shipped first as its own CLI command `archy coupling`, ranking module *pairs* that co-change in git history but share no import/call edge (Tornhill / CodeScene logical coupling, reusing the `archy hotspots` git machinery via a shared `src/archy/gitlog.py`). Because it stands alone it also became an `archy_impact(co_change=true)` overlay (the behavioral blind spot the structural blast radius misses) *before* the duplicate consumer existed. Building the shared abstraction ahead of its first internal caller is the inversion of the usual "extract once you have two call sites" rule, and it paid off: one git-history engine now feeds hotspots, coupling, the impact overlay, and duplicate demotion. Path-scoping (`#247`) landed the same release as the cheap half of the precision lever, demoting clusters wholly inside test suites or vendoring dirs. Empirics: `RESEARCH_METRICS.md` §7a.

2. **Co-change demotion lifted primary-tier precision past the syntactic ceiling (v0.39, #242).** `demote_independent` consumes the v0.38 coupling engine to demote copies that live in actively-maintained files yet never co-change (deliberately parallel implementations, the exact benign class pure syntax cannot see). This is the principled precision layer the literature put at >94%, and it moved the primary tier off the ~50% syntactic ceiling that v0.37 documented as the expected wall. It is a *default-on* demotion (`co_change=true`) because the git read is cheap and the false-positive reduction is large; projects without git degrade gracefully to the syntactic tiers. The recall-by-clone-type experiment (§12g) that motivated the next release shipped alongside, quantifying the Type-3 blind spot at ~0% before the fix.

3. **Type-3 recall needed a second, deliberately weaker primitive (v0.40, #246).** Exact shape-hashing is all-or-nothing: one inserted statement changes the node-type stream and the clone vanishes. `compute_near_duplicates` closes this with token-multiset (bag-of-tokens) overlap, an intentionally *lower-confidence* `near_miss` tier gated behind an opt-in `near_miss=true` flag rather than folded into the primary list. The discipline from v0.37 held: a recall primitive with weaker precision earns a separate, clearly-labeled tier and an explicit opt-in, never a silent widening of the "investigate these" set. Empirics: §12h (~60-100% Type-3 recall on the django injection, 14/15 genuine on the spot-check).

The throughline across the arc: precision and recall are separately-tracked axes with separate primitives (co-change vs token-overlap), each shipped behind honest tiering, and the precision primitive was built as a standalone diagnostic first so its value did not depend on the duplicate feature landing.

## v0.42.0+ - two ways a clean pass can mean nothing

Two features shipped from the same discovery, made while pointing another
project's tool at archy: `archy check` reported "No layer violations" on a
codebase where its rules governed 21% of modules and 14% of import edges, and a
real violation (`archy.diff -> archy.layers`) sat on `main` underneath that
clean pass.

1. **Coverage (#362).** A config's reach was not observable from its verdict.
   Three numbers get reported now, because the loosest one flatters the config:
   modules matched, modules in a layer some rule actually names, and **import
   edges with both endpoints layered**, which is the honest one. A config can
   put 90% of modules in layers while ruling almost none of the edges between
   them. Coverage is scoped to the root packages the patterns name, since
   counting the `bench/` scripts beside the package reported 7% for a config
   that never claimed them: a fact about the scan path, not the config.

   Later in #362 the reach was promoted from a footnote into the verdict
   itself. When a config governs zero edges (`governs_no_edges`) or matches no
   module at all (`governs_nothing`), "No layer violations" is followed by a
   clause naming that fact, and a bare-qualname pattern whose descendants fell
   outside it gets an `ExactPatternHint` ("Did you mean `myapp.domain.**`?").
   The substring "No layer violations" is kept and the exit code is untouched,
   so the qualification is a clause, not a new gate.

2. **Presence (#123).** Forbidding edges *between* layers says nothing about
   whether the layers exist. A codebase that collapsed four layers into one
   module satisfies every `forbid` rule by having no cross-layer edges at all.
   `min_layers_present` is that floor, taken from the Constraint Decay paper's
   verifier, which pairs a dependency-direction rule with "at least 3 of 4
   canonical layers present as distinct directories".

   **Then it was measured, and it never fires.** Across the 50 generated
   backends in #369, *every* run produced all four layer directories; the
   presence check caught nothing while the direction check caught every
   failure. The paper's degenerate single-module solution did not occur once on
   a 2026 model. Keep the floor for the case it is named for, but it is a
   backstop and this repo should stop presenting it as half of the verifier.
   The generalizable form: **a check built from a paper's failure mode is worth
   a canary against a current model before it is treated as load-bearing**, or
   you ship a gate for a failure that has stopped happening.

Three technical gotchas from building them, each of which shipped a silently
wrong result first:

- **An empty scope must report 0%, not 100%.** `0 of 0 modules (100%)` is the
  exact failure the coverage line exists to prevent, reproduced inside the
  coverage line.
- **`model_dump()` drops plain `@property`.** FastMCP serializes tool returns
  that way, so derived values that consumers need must be `@computed_field`. A
  test asserting on the attribute passed while the wire format carried nothing.
- **A gate must reach every surface.** CLI text, CLI JSON, and the MCP payload
  are three consumers, and the presence gate was wired to one at a time across
  three review rounds. The MCP surface is the one agents call.

## Graphify review: one idea worth taking, and four lookups that answered a zero (October 2026, #624-#627, #631)

Graphify (Graphify-Labs/graphify; Apache-2.0, created April 2026, tree-sitter over about 40 languages, a queryable knowledge graph installed as a skill plus a pre-search hook, with a paid cloud product) had come up once, for its Leiden clustering (#190, above). A full read of its README, `ARCHITECTURE.md`, `BENCHMARKS.md` and the source of `analyze.py`, `serve.py` and `affected.py` was done to see what else was worth replicating.

**What its numbers do and do not show.** Its benchmarks are self-run on its own harness. The one code result is n=6 questions on ERPNext (82.0% key-fact coverage against 70.8% for a grep-and-read baseline), and its `INFERRED`-edge precision claim is a manual audit of 12 edges. The "80% fewer tokens" line belongs to the cloud product's marketing, not to any benchmark in the repository. None of it is evidence for adopting a feature.

**Mapped against archy:**

| Graphify feature | Verdict |
|---|---|
| `affected`, `graph_diff`, `find_import_cycles`, watcher and cache, HTML render, hub ranking | Already shipped here under other names. |
| About 40 languages | Out. Python only is settled (`FUTURE.md`, anti-goals). |
| `suggest_questions`, `GRAPH_REPORT.md`, a hook that nudges the agent toward the graph | Out. This is the delivery line: six interventions, none positive, two cost more than control (`WHAT_DIDNT_WORK.md`). A seventh needs a reason it differs; their n=6 result is not one. |
| Surprising-connection scoring | Weak here. It earns its keep on graphs that mix file types; archy's imports already have declared layers that catch what matters. |
| Leiden communities | Closed by #190. Their own README says it falls back to Louvain without the optional extra. |
| Rationale nodes (`# WHY:` comments and ADRs linked to code) | Speculative; one more fact pushed at the model. |
| PR conflict risk from shared communities | Needs a usage signal first (under 20 real users). |
| **Refusing an unresolvable or ambiguous name and listing the candidates** | **Taken.** |

**The audit.** archy's resolution is exact (a qualname or a path), so there is no true ambiguity; the gap was what happens to a name that matches nothing. One surface did it right (`conventions --module` and `archy_module_view`: exit 1, `did you mean`). The other four answered a zero:

- `archy_dsm` with a mistyped `focus` or `package` returned an empty summary with `back_edge_count=0`, which is what a clean project reports.
- `impact --file` printed `0 module(s) depend on 0 changed module(s)` and exited 0.
- `simulate` printed `overall +0.000` for an edge it never applied, with the unresolved endpoint named above it.
- `archy_graph(focus=...)` returned an empty subgraph with the name in `unresolved` and no candidates.

All four were fixed under #625 to #627 (PRs #628, #630, #632, #633), with #624 the shared helper. `affected`, found afterwards to share the renderer and the gap, is #631.

**What the work taught:**

- **An empty result is a false clean.** The fix is never to resolve more (a bare `cli` would match `archy.cli` and every `tests.*cli*` module). It is to refuse, name the nearest candidates, and say in the verdict that nothing was looked up.
- **Search for the symptom, not the mechanism.** #556 (`dsm --focus` typo prints an empty matrix) already described the worst case, and the duplicate search before filing #625 used the words "ambiguous", "did you mean" and "not found", so it missed it. #628 fixes it (CLI and MCP) and tests it, but #556 stays open: a contributor claimed it and has a pull request in review (#574), which the maintainer has to close or rebase.
- **Similarity ratios are tuned to a kind of string.** Applied to whole paths, the shared `src/archy/` prefix lifted every sibling over the 0.8 floor (`clx.py` matched `dsm.py` at 0.81). The fix compares the module name the path would have, and `suggest_modules` keeps only misspellings within 0.1 of the closest, so a clear winner is not diluted by siblings that share its prefix (`tests.test_dsmm` offered `test_mcp`, `test_diff` and `test_risk` before that).
- **mcp 2.x used to drop a tool's `ValueError` text (#636, fixed).** The tool call used to surface `UnexpectedToolError("Error executing tool archy_dsm")` (a `ToolError` subclass) without the message. Expected refusals (`ValueError` / `LookupError`, plus `LayerConfigError` and `ScanTooLargeError`, which subclass bare `Exception`; #793) are now re-raised as `ToolError` at the tool boundary so the reason reaches agents on both majors, so a malformed `archy.yaml` and an oversized scan reach the agent with their reason. Tests pin the exact message on the direct `mcp_runs.run_*` call and through `_call_tool`.
- **A mutation can be inert twice over.** A mutation helper whose replacement string did not match left the tree unmutated, and the suite "survived". One test also used a stdlib name for an external node, but external nodes are top-level names (`os`, `requests`), so it could never fail. Check that the mutation applied, and assert the fixture reaches the branch.

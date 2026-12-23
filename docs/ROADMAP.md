# Roadmap

> **Status, 2026-12-21: this roadmap is open again.** It closed on 2026-07-27 and archy itself
> resumed on 2026-09-02. Reopening it retracts nothing: the premise was measured and came back rare
> (most recently [#369](https://github.com/hslee16/archy/issues/369), capped at 12% by how seldom the mistake happens), and the local-model
> question ([#408](https://github.com/hslee16/archy/issues/408)) closed as six interventions, none positive. Read
> [`WHAT_DIDNT_WORK.md`](WHAT_DIDNT_WORK.md) before proposing anything that rests on either.
> The direction is in [`BACKGROUND.md`](BACKGROUND.md#status): deeper into the loop archy already
> serves, not wider.

Short, opinionated summary of where archy is going. It names themes and links their tickets; the open issues hold the detail and are the source of truth for status. Shipped work is in [`SHIPPED.md`](SHIPPED.md), and [`FUTURE.md`](FUTURE.md) is the historical long list, with citations.

## Audience principle (load-bearing)

archy's outputs are consumed by **LLM coding agents**, not by humans browsing dashboards. This frames every decision below:

- Useful output shapes: structured JSON (MCP tools, `--format json`), terminal ASCII (for agent "show your work" context), and the snapshot/diff loop.
- Not useful output shapes: rendered HTML dashboards, interactive web visualizations, anything that requires a browser to consume.

When deciding whether to ship a feature, the load-bearing question is "what does this give an agent that it doesn't have today?", not "would this look nice as a chart?".

**One deliberate exception, added 2026-07-24: `archy render`** ([#284](https://github.com/hslee16/archy/issues/284), [`SPEC_VISUALIZATION.md`](SPEC_VISUALIZATION.md)). It serves a second user the principle above does not cover: the **human governor** reviewing what an agent did. It is an export of signals archy already computes, never a new signal, and it does not sit in the agent loop (no MCP tool, deferred per spec §6.3). The principle is unchanged for everything the *agent* consumes. What stays rejected is below; the boundary is "a human-facing export of existing signal" versus "an HTML mode on agent-facing commands".

## Now

- **Verdicts that are right, or say what they did not check.** Fix the reproduced defects ([#1200](https://github.com/hslee16/archy/issues/1200)), and close the remaining cases where a run that could not evaluate reads as a clean pass ([#1185](https://github.com/hslee16/archy/issues/1185): [#1260](https://github.com/hslee16/archy/issues/1260), [#1264](https://github.com/hslee16/archy/issues/1264)).
- **Findings a reader can act on.** Make `archy health` and the PR comment separate new findings from inherited ones, rank them, and give a next step for each ([#1460](https://github.com/hslee16/archy/issues/1460)).

## Next

- **Facts for design decisions** ([#1718](https://github.com/hslee16/archy/issues/1718)): importers by name. Names on import edges and the longest chain have shipped; the suggested cut that would shorten it failed its precision bar and is not shown ([result](research/DEPTH_CHAIN_RESULT.md)). The agent proposes the design; no pattern is inferred from the graph ([research](research/ARCHITECTURE_GUIDANCE.md)).
- **Testing a design before writing it** ([#1719](https://github.com/hslee16/archy/issues/1719)): `simulate` new modules and moved definitions. It now says why an axis did not move.
- **Cycles:** mark a cycle that passes through a package `__init__` ([#1263](https://github.com/hslee16/archy/issues/1263), under [#1190](https://github.com/hslee16/archy/issues/1190)).
- **Keeping up with the ecosystem** ([#1193](https://github.com/hslee16/archy/issues/1193)): admit newer import-linter releases ([#1194](https://github.com/hslee16/archy/issues/1194)), write MCP tool descriptions for deferred tool loading ([#1195](https://github.com/hslee16/archy/issues/1195)), refresh the landscape notes ([#1196](https://github.com/hslee16/archy/issues/1196)).
- **The installed instruction block:** drop the pre-edit directive ([#1258](https://github.com/hslee16/archy/issues/1258)) and version the block ([#1259](https://github.com/hslee16/archy/issues/1259)).
- **Health parity:** match CodeScene's definitions more closely ([#1461](https://github.com/hslee16/archy/issues/1461)), and report low cohesion ([#923](https://github.com/hslee16/archy/issues/923)).

## Research

Open questions, not promises. Each needs its thresholds committed before it runs, and a null is a normal outcome.

- How often does `affected` miss a test? ([#1177](https://github.com/hslee16/archy/issues/1177))
- Does a nominated cycle cut name the edge maintainers removed ([#1192](https://github.com/hslee16/archy/issues/1192)), and how often does `cycles` report a circular-import bug before its fix ([#1262](https://github.com/hslee16/archy/issues/1262))?
- Does `check` agree with human-labelled dependency rules? ([#1265](https://github.com/hslee16/archy/issues/1265))
- Are direct coding-harness integrations better than MCP alone? ([#601](https://github.com/hslee16/archy/issues/601))
- Can embeddings find duplicates ([#993](https://github.com/hslee16/archy/issues/993)) or the code to edit ([#994](https://github.com/hslee16/archy/issues/994)) well enough to ship?

## Deferred (needs more thought)

- ~~**Score-shape redesign for axis independence.**~~ Studied in 2026-05 ([`SCORE_SHAPE_REDESIGN_EMPIRICS.md`](research/SCORE_SHAPE_REDESIGN_EMPIRICS.md)) and concluded against any axis change. Seven acyclicity variants and three depth variants were evaluated against the 28-project bench; the only combinations that reach `0/10` moderate pairs require a depth-axis redesign (`depth_with_scc_penalty`) that fails the OECD actionability gate (conflates "new long chain" with "new SCC" into one number), and every such combination shakes the project leaderboard substantially (Spearman ρ vs v0.23 in `[0.53, 0.64]`). A separately tractable aggregator change (Mariani-Ciommi penalized geometric mean) remains open as a soft recommendation but is not blocking; the moderate pairs all involve `depth`, which under every tested aggregator correlates only weakly with `overall` (`|r| ≤ 0.187`), making the OECD breach operationally cosmetic.
- **Equality based on per-function CC.** Currently a proxy via Gini over module out-degrees. The eventual signal is `gini(per_function_cyclomatic_complexity)`; requires the cyclomatic-complexity metric (shipped in v0.17, promoted to a score axis as `complexity` in v0.20), but the substitution itself has not been validated yet.
- **Positive exemplar surfacing (`archy_exemplars`)** ([#138](https://github.com/hslee16/archy/issues/138)). The inverse of `archy_high_risk_modules`: rank the *cleanest* peer module as a copy-me template, because the Constraint Decay HN thread's most-repeated practical finding is that showing an agent a good example beats describing the rule in prose. Design resolved corpus-free and project-relative ([`RESEARCH_METRICS.md` §14c.5](research/RESEARCH_METRICS.md)): archy is the **structural-quality ranker, not the retriever** (similar-code retrieval is the IDE/RAG layer's job and is net-negative when quality is uncontrolled; example *quality* is what dominates ICL outcomes), and "pattern" means a peer group that already exists in the repo, scored by within-group structural health, so it never goes stale. Scoped as an **epic, not a Next item**: gated on the per-module score breakdown (#129), still needs a clean-but-trivial guard and a bench validation that "structurally cleanest peer" tracks "useful exemplar." [Constraint Decay HN; [`FUTURE.md`](FUTURE.md); RESEARCH_METRICS.md §14c.4-5]
- **Rule-rot / constraint-staleness detection** ([#139](https://github.com/hslee16/archy/issues/139)). The mirror image of constraint decay: agents obey constraints but cannot tell when a constraint itself is stale, so they satisfy it with inelegant indirection rather than revising it. archy can see the symptom (a `forbid` rule with many `ignore_imports` exceptions; indirection edges that exist only to route around a layer boundary). Scoped as an **epic, not a Next item**: separating "the rule is stale" from "the code is wrong" needs a dead-code-style FP study (the v0.15.0 false-positive lesson is the cautionary precedent) before anything ships. Advisory only if it ever ships. **Evidence added 2026-07-26 (#364):** the PREVALENCE premise under this epic was measured and came back null. Across 11 repos and 107 samples of projects that declare import-linter contracts, 89% of rules still govern modules that exist, coverage rises rather than erodes in 10 of 11 repos, and no violation resolved at all so rule relaxation was untestable (`bench/contract_decay_results.md`). That does NOT test this ticket's specific symptom detector (`ignore_imports` accumulation, routing indirection), which remains unmeasured, but it removes the assumption that stale rules are common enough to build on. [Constraint Decay HN; [`FUTURE.md`](FUTURE.md); RESEARCH_METRICS.md §14c.4]

- **Closed as not planned on 2026-07-26, and not revived by reopening this list:** per-module score breakdown ([#129](https://github.com/hslee16/archy/issues/129)) and opt-in agent hooks ([#132](https://github.com/hslee16/archy/issues/132), spec in [`SPEC_INSTALL_HOOKS.md`](SPEC_INSTALL_HOOKS.md)). The two entries above marked [#138](https://github.com/hslee16/archy/issues/138) and [#139](https://github.com/hslee16/archy/issues/139) were closed the same day.

- **Ideas surveyed from Graphify and not filed** (October 2026, [`LEARNINGS.md`](LEARNINGS.md)). Confidence tags (`EXTRACTED` / `INFERRED`) on call-graph edges, which are alias-resolved guesses where import edges are explicit; rationale nodes (`# WHY:` comments and ADRs linked to code); PR-conflict risk from overlapping `affected` sets across open PRs. None has evidence that an agent would act on it, and the first two are one more fact pushed at the model (the delivery line is six interventions, none positive). Each needs a reason it differs before it is proposed, and the third needs a usage signal first. Its multi-language parsing and its `suggest_questions` / hook-guard delivery are rejected, not deferred.

## Rejected (explicitly will not ship)

- **Type-hint coverage in any form (axis or diagnostic).** Empirical study in 2026-05 ([`TYPE_HINT_COVERAGE_EMPIRICS.md`](research/TYPE_HINT_COVERAGE_EMPIRICS.md)) concluded against both axis promotion (independence is the weakest archy has measured, max `|r| = 0.551`; discriminant validity is contested) and diagnostic shipment (mypy / pyright own the typing niche, the signal is not structural, and the "single sensor for everything" framing would dilute archy's graph-shape focus). The bench script and raw numbers stay in `bench/` for future reconsiderations.
- **`calls_per_edge` as a 6th score axis.** Empirical study in 2026-05 ([`AXIS_REVIEW.md`](research/AXIS_REVIEW.md)) concluded against axis promotion on directionality / actionability / discriminant-validity grounds even though independence passes. The call data is genuinely useful and shipped as: a diagnostic on `archy score`, the v0.21 call-weighted Newman Q parallel diagnostic, and the LocAgent-style `archy_graph_*` MCP navigation tools.
- **HTML output formats on agent-facing commands.** Per the audience principle: agents consume structured JSON and terminal ASCII, not browser-rendered HTML. No `--format html` joins `archy dsm`, `archy trend`, `archy score`, or any MCP tool. **Narrowed 2026-07-24**: human-facing export moved to its own command, `archy render` (`--view dsm|trend`), which is where the retired "static HTML trend report" and "self-contained HTML for CI artifacts" ideas actually landed. The rejection that survives is HTML as a *mode of the agent surface*, plus the interactive/hosted dashboard in any form.
- **Dead-function detection.** Empirical 23-project vulture run in 2026-05 confirmed default-confidence false-positive rates from 10 (msgspec) to 2,017 (django); 15-finding spot-checks on FastAPI / pytest / Django were 15/15 false positives, dominated by Pydantic validators, pytest fixtures, decorator-registered route handlers, and Django's `global_settings.py` string-lookup pattern. Static dead-code detection on real Python is too noisy to fold into a quality signal. Revisit only if archy can ingest a runtime-coverage source.
- **Multi-language analysis.** Out of scope; that division of labor with [sentrux](https://github.com/sentrux/sentrux) is settled (it has had no commit since March 2026; the scope decision stands). archy goes deep on Python instead of broad across languages.
- **Code generation or auto-fix.** archy is a sensor, not a fixer. Surfacing the problem is the value.
- **DSL or plugin system for layer rules.** YAML stays YAML. If you need more expressive contracts, use `archy contracts` (which wraps import-linter) instead.
- **Docstring coverage, test coverage, license scanning, `__all__` consistency, public-API churn, or similar "complete-codebase-health" diagnostics.** Same argument that killed type-hint coverage: better tools own these niches and adding them would dilute archy's graph-shape focus. archy is a graph-shape sensor; it is not the single source of truth for "is this codebase healthy."

## How this list changes

When a "Now" item ships, it moves to [`SHIPPED.md`](SHIPPED.md). When a "Next" item gets prioritized, it moves to "Now." Items move into "Deferred" or "Rejected" only when there is empirical evidence (a benchmark sweep, an FP-rate study, a concrete user pain point) or an explicit value-prop argument (the audience principle, the structural-niche focus), not on speculation. Every shape change to this list lands as a PR so the history is in git. [#1705](https://github.com/hslee16/archy/issues/1705) is a copy of this file for readers on GitHub; refresh it after the PR merges.

See [`FUTURE.md`](FUTURE.md) for the long-form list with citations, [`docs/research/RESEARCH_METRICS.md`](research/RESEARCH_METRICS.md) for the literature survey that informs prioritization, [`docs/research/AXIS_REVIEW.md`](research/AXIS_REVIEW.md) for the OECD framework used on every axis-promotion decision, and [`docs/LEARNINGS.md`](LEARNINGS.md) for design rationale on shipped decisions.

# Background: status, evidence and scope

Why archy exists, what was measured about that reason, what it is not, and where it is going. To start using it, go to the [README](../README.md).

## Status

> [!IMPORTANT]
> **Status, 2026-09-10: active, and pointed at the loop rather than the surface area.**
>
> **What archy does.** One graph, two front ends. It parses a Python project's
> imports and calls once, keeps the parse cached, and answers the questions a
> file tree cannot: what does this change reach, which tests does that affect,
> where are the cycles, and does the graph still agree with the layers you
> declared. It runs as a CLI in CI and as an MCP server inside an agent session,
> off the same graph either way, and it *fails* when the declared architecture
> and the real one disagree.
>
> **Where it is going: deeper into that loop, not wider.** The local-model
> question that reopened this project on 2026-09-02 is **closed, as six
> interventions, none positive**, two of them measured as costing MORE than
> their control. The write-up is Study 8 in
> [`docs/WHAT_DIDNT_WORK.md`](WHAT_DIDNT_WORK.md), and it is the fifth
> pre-registered null published here. The feature that line produced,
> `conventions --emit-headers`, is kept, because it is derived rather than
> hand-authored, cheap, and `--check` stops it rotting. Only the claim attached
> to it is retired.
>
> **What those six nulls did establish is where the failure lives: delivery and
> retrieval, not capability.** Across 132 agent transcripts on a pinned tree,
> `read` fired in 132 of 132 runs with a median of 9.5 calls before the first
> edit; archy fired in 84 of 132, with a median of **zero** calls before it.
> Every archy surface is pull. The model reaches for it after it has already
> decided, or not at all. Two payloads pushed through the one channel archy
> owns, the file itself, both came out more expensive than their control, which
> is evidence about the channel and not the content.
>
> So the working design rule is: **put the answer in the default output of a
> command that is already being run**, rather than adding a surface that has to
> be discovered first. The live threads follow from it. One is the vacuity
> family: a check that could not have failed must not report like one that was
> evaluated and held, which is now explicit on the contracts result and is being
> finished across the remaining surfaces. The other is two structural refactors
> of archy's own code: the module its own tools rate as central and fragile,
> and the two files that have grown large enough to hide things. New tools and
> new output formats stay gated behind a usage signal.
>
> **The discipline does not relax because the project is active.** Thresholds
> are pre-registered before a run, and any result, including another null, gets
> published in [`docs/WHAT_DIDNT_WORK.md`](WHAT_DIDNT_WORK.md) like the
> five before it. Nothing archy ships today claims a local-model benefit;
> `archy brief` (v0.46) shipped explicitly on judgment ahead of that
> measurement rather than on one, and the measurement did not later rescue it.
>
> **What is not changing.** The original use case is still supported and still
> works: layer governance in CI, blast radius and affected-tests for a frontier
> agent, the MCP server. Nothing is being removed or renamed. Bugs still get
> fixed, pull requests still get reviewed, and the `good first issue` tickets
> are still deliberately left open.

## I measured the premise, and it was wrong

I built archy after watching coding agents produce changes that passed review and rotted the import graph underneath. Then I measured whether that happens, and **it barely does.**

| measurement | subject | rate |
|---|---|---|
| 25 live agent runs on the riskiest SWE-bench tasks | cycles or declared-layer violations | **0%** (95% upper bound 12%) |
| 1,072 human commits, 11 repos | cycles introduced | **0.5%** per commit |
| 151 commit pairs in projects that declare an architecture | contract violations | **0.66%** per commit |
| 107 samples of those same projects over time | rules going stale, coverage eroding | **null on all four pre-registered signals** |
| 25 agents each building a backend to a specified architecture | wrong dependency direction | **12%**, and a checker in the loop took it to 0% |

So: the problem is real (I have watched a developer's own architecture rule get broken in the wild), and it is **rare, for agents and humans alike**. "Agents will rot your import graph" is a claim I made and have retracted. Nobody has measured what one occurrence costs, so I cannot argue "rare but expensive" either.

**The last row is the one that says what archy is for.** All 25 unaided agents produced the four layer directories correctly. Every failure was an import going the wrong way: entities reaching down into data access. They got the *layout* right and the *direction* wrong, and a directional rule caught all three cases at no cost to the API's behaviour.

That is the shape of the whole thing. **Layout is visible in a file tree. Direction, transitive reach and cycles are visible nowhere**, at any zoom level, in any single file. And a separate study found that once one of these lands it is *never repaired*: zero violations were resolved across the sampled corpus, and 2 of 14 repositories sat on broken contracts indefinitely. Rare and permanent, not rare and self-healing.

**What that means for what gets built.** Feature work premised on "agents will wreck your architecture" went off the table when that premise was retracted, and nothing since has put it back. What survives is narrower and has a number behind it: directional rules, transitive contracts and cycle detection, checked every session. That is a real job and archy does it. What the studies argue against is *more* of it: five of them produced no evidence that another feature is the missing piece, and the honest reading of headroom-limited results is that the next one will not be either.

So the roadmap that was closed in July stays closed, and being active again did not reopen it. Work here goes into the loop that survived rather than into the list that did not: making what archy already computes arrive where an agent will actually read it, and saying honestly what each answer does and does not cover. Bugs get fixed and contributions are welcome, as before.

The full write-up, including the six measurement artifacts that nearly turned a failed study into a success story, is in [`docs/WHAT_DIDNT_WORK.md`](WHAT_DIDNT_WORK.md). If you only read one thing about archy, read that.

## The failure it catches

![A simplified layer contract: four stacked layers, cli over policy over graph over parser, with dependencies allowed only downward and one forbidden upward edge from the graph layer into cli marked as the violation.](assets/diagrams/layer-contract.png)

The picture is simplified to four layers to show the idea; archy's own `archy.yaml` declares seven (`metrics`, `parser`, `graph`, `policy`, `analysis`, `cli`, `install`), and the edge it marks as forbidden is forbidden there too. Nothing in that picture is derived. Which layer a module belongs to, and which direction is forbidden, are facts you write down in `archy.yaml`; archy only checks that the source still agrees with them.

Here is the failure it was built for, compressed into one line. This is archy's own source, under archy's own layer rules, with a single import of the kind an agent adds when it needs a helper and the nearest one is upward:

```python
# src/archy/graph.py
from archy.cli import main    # convenience import. The diff looks harmless.
```

```console
$ uvx archy check .
# 1 layer violation(s) (config: /path/to/archy/archy.yaml)

graph -> cli (forbidden):
  src/archy/graph.py:17: archy.graph -> archy.cli  (line: 17)
#   layer coverage: 121 of 132 modules (92%), 472 of 500 internal edges (94%); 11 module(s) match no layer (`archy check --show-unlayered`)
#   369 scanned module(s) sit outside every declared root package and are not counted above

$ echo $?
1

$ uvx archy cycles .
# 1 cycle(s) found

Cycle of 57 module(s):
  - archy.affected
  - archy.affected_since
  ...                                  (55 more modules)
Edges:
  src/archy/affected.py:30: archy.affected -> archy.graph  (line: 30)
  ...
  src/archy/cli.py:13: archy.cli -> archy.cli_graph  (line: 13)
  ...
  src/archy/cli_graph.py:20: archy.cli_graph -> archy.affected  (line: 20)
  ...
  src/archy/graph.py:17: archy.graph -> archy.cli  (line: 17)
  ...

$ uvx archy score .
# archy score: 0.617                   (0.601 before the edit)
modularity:  0.666  (83 communities, raw Q=0.499)
  call-weighted Q=0.725  (calls amplify community structure)
acyclicity:  0.886  (1 cycles, tangle=0.114)
depth:       0.381  (max depth 13)
equality:    0.485  (Gini=0.515)
complexity:  0.816  (7457 functions, cc_mean=2.47, cc_max=42)
# graph: 501 modules, 1457 edges       (1456 before the edit)
# propagation_cost: 0.1416  (diagnostic, not in score; MacCormack reverse-reach fraction)
# calls: 6012 resolved across 1080 edge(s), 5.57/edge  (diagnostic, not in score)
```

One import, one edge. A forbidden layer edge, a 57-module cycle, and a score that went **up** by 0.016. Nothing in the diff itself says any of that, and no amount of reading the file reveals it, because the rule that makes it a violation is not in the source. You supplied it.

Do not read the composite as the verdict here. Acyclicity fell (1.000 to 0.886), but depth is measured after each cycle is collapsed into one node, so the longest chain shrank from 19 to 13 and that gain was larger ([#1057](https://github.com/hslee16/archy/issues/1057)). The cycle count going 0 to 1 and `check` exiting 1 are the signals that matter. Read [`docs/SCORING.md`](SCORING.md) before treating the composite as a quality gate.

That example is a *direct* forbidden import, which is the easy case: an agent that reads `archy.yaml` first can catch it without archy. The harder and more honest case is a **transitive** violation, where the edit adds no forbidden import at all and reading the config tells you nothing. [`docs/WALKTHROUGH.md`](WALKTHROUGH.md) is a one-command reproduction of that, and it states plainly which archy surfaces catch it (one) and which miss it (three).

The output above is from archy 0.67.0 on commit `532da293`, with `...` marking lines left out; the line numbers and counts move as the tree grows. Reproduce the example above on a checkout: add that import to `src/archy/graph.py`, then run the three commands **with the `uvx` prefix**. It has to be a separate archy, because that one import is a genuine runtime import cycle, and an editable-installed archy can no longer start to report on itself. `archy check` exits 1, which is what it does in CI and what the MCP server reports to an agent before it commits.

![archy demo](demo.gif)

## How it differs from code-navigation tools

**What archy is not:** a code-navigation tool. It will not help an agent find and read code faster; that job belongs to symbol-level, multi-language graph tools like [codegraph](https://github.com/colbymchenry/codegraph), and they are better at it. archy answers the other question: *you declared this codebase should have these layers, no cycles, and this score; is the agent's edit about to break that, and has the trend been sliding for six weeks?* Navigation graphs such as colbymchenry/codegraph carry no such intent, because intent is not in the source, you supply it. Some graph tools do carry declared boundaries ([optave/codegraph](https://github.com/optave/codegraph), [tach](https://github.com/gauge-sh/tach), [agent-arch](https://pypi.org/project/agent-arch/)); what archy adds is narrower, see the comparison below.

The sharp version, about [colbymchenry/codegraph](https://github.com/colbymchenry/codegraph) (not optave/codegraph, which shares the name and does ship boundary rules), re-checked on 2026-11-09 at v1.6.2: it ships no cycle detection, no config in which to declare layers or forbidden edges, and no command that exits non-zero on a violation. It will happily *show* you that `models` imports `repositories` if you ask the right question. It cannot tell you that is wrong, because wrongness needs a declaration and there is nowhere to put one. **Descriptive tools answer questions; archy makes an assertion that breaks the build.** The two are both local MCP servers and compose fine; run them together. See [`docs/research/CODEGRAPH_COMPETITIVE_ANALYSIS.md`](research/CODEGRAPH_COMPETITIVE_ANALYSIS.md) for the full comparison, including where archy loses and why this distinction is a choice they made rather than a wall they hit.

## Why

[The failure above](#the-failure-it-catches) is the whole reason archy exists: I wanted a single number per commit that would have caught it.

AI agents generate code at machine speed, and the reasoning went: without a feedback loop on *structural* health (module coupling, import cycles, layer violations), codebases drift architecturally even when every individual change looks fine in review.

**That reasoning is the part I tested and could not support.** Twenty-five agent runs produced zero structural regressions, and human commits break their own declared rules on 0.66% of commits. The drift may still be real over long horizons, which is not what a per-edit measurement can see, but I have no evidence for it and I am not going to assert it. The rest of this section is the case as I originally made it, kept because the citations are accurate even where my inference from them was not.

**Where a feedback loop did pay is narrower, and it is the moment code is written rather than the patrol afterwards.** Building a new backend to a specified architecture, 3 of 25 unaided agents got the dependency direction wrong; with a checker in the loop, none did, and the API behaved just as well. That is one model, one framework, and the mildest of the Constraint Decay paper's conditions, so it is not a general claim. It does say the loop is worth having at generation time, where the mistake is cheap to prevent and, per the decay study, never repaired afterwards.

![archy's architecture: your Python source is parsed into an import graph, which feeds both the analysis modules and the layer policy you declare in archy.yaml, with every result reaching you through one shared set of surfaces.](assets/diagrams/architecture.png)

What that buys you is placement: it runs in CI, in pre-commit, and as an MCP server (`archy mcp`), so a coding agent can read its own architectural impact before it commits rather than after review.

The agent-feedback framing is empirically supported by 2025-2026 research: the Navigation Paradox paper shows large LLM context windows do not eliminate the need for structural graph navigation, LocAgent's ablation finds graph edges materially improve code-localization accuracy, the Constraint Decay paper ([arxiv:2605.06445](https://arxiv.org/html/2605.06445v1)) finds agents lose ~30 points in pass rate as architectural constraints accumulate (Clean Architecture layering alone costs -9.1 points, on the open and mid-tier models tested) and that its ground-truth layer/dependency-direction verifier is essentially `archy check`, and the coding-agent failure-mode literature names the specific patterns (scope drift, cross-file reasoning failure) that an architectural feedback loop is built to catch. Citations, a failure-mode-to-archy-capability mapping, and the resulting roadmap priorities are in [`docs/research/RESEARCH_METRICS.md` §14c](research/RESEARCH_METRICS.md).

### The underlying mechanism

Beneath the empirical case is a structural one. Anthony Hobday, writing about software quality, names it precisely: "as the number of things goes up, the number of relationships goes up even faster. Eventually it's impossible for people to properly consider all of those relationships." Coherence is the state where those relationships still hold together; entropy is its steady loss as a system grows. A single author keeps a codebase coherent by remembering every edge. An agent generating code at machine speed cannot, and neither can a team past a certain size.

That relationship load is exactly what archy reads. Coupling, the DSM, import cycles, and change-coupling are all measures of how far the graph has drifted from "one person can hold it in their head." archy externalizes that memory into a number and a trend, so the growth in relationships stays visible instead of being discovered during a refactor that blows up.

## Scope

- **Python only.** The cross-language story belongs to [sentrux](https://github.com/sentrux/sentrux); that division is settled. archy goes deep on Python (transitive contracts, SDP, NCCD, `if TYPE_CHECKING:` handling in `archy cycles`) rather than broad across languages; see [`docs/LEARNINGS.md`](LEARNINGS.md) §"Competitive landscape".
- **Tree-sitter powered.** Robust to in-flight edits and partial files; survives syntax errors that would crash `ast`.
- **Score that trends over time.** A single number per commit, persisted, plotted. Trend matters more than the absolute value.
- **Rules as YAML.** "Layer X cannot import Y." No DSL, no plugins (yet).

## Non-goals

- Multi-language analysis
- Replacing linters, type checkers, or test runners
- Generating code or auto-fixing violations

## In the wild

[`ADOPTERS.md`](../ADOPTERS.md) is empty and no issue has yet been filed by anyone but me. Outside **pull requests** are a different story and recent: three landed on 2026-07-25, two merged. Good-first tickets are labelled and deliberately left for others.

If you are running archy on a real codebase I would like to hear what it found, especially if the answer is "nothing useful" - that answer is now supported by measurement rather than merely possible.

## Roadmap

**This roadmap is closed. Nothing below is planned**, and the project being active again does not revive it: current work is the loop described in the [status note](#status) at the top of this page, not this list. [`docs/ROADMAP.md`](ROADMAP.md) and [`docs/FUTURE.md`](FUTURE.md) carry the same closure and the reasoning behind it.

Both phases of the index-and-install work shipped (Phase 1 install-DX in v0.25.0 / v0.26.0, Phase 2 persistent index + watcher in v0.27.0). What follows is kept as a record of what was considered and why, not as a plan. Several items rest on a premise that has since been retracted, so read [`docs/WHAT_DIDNT_WORK.md`](WHAT_DIDNT_WORK.md) before picking one up. Anyone is welcome to.

Considered and never started:

- **Per-module score breakdown** so an agent can ask "did my edit make *this module* worse?" rather than "did the project overall regress?". Pairs with `archy_diff`.
- **Opt-in agent hooks (`archy install --hooks`)**: register a lifecycle hook in the agent client (Claude `Stop`, Cursor `afterFileEdit`, ...) that runs the archy gate automatically after edits, so the loop fires whether or not the agent remembers to call the tools. Spec: [`docs/SPEC_INSTALL_HOOKS.md`](SPEC_INSTALL_HOOKS.md).
- **Static fragility proxy** (high-instability x high-fan-in) as a git-free hotspot stand-in. Advisory, not a score axis. (Duplicate-function detection has shipped as the `archy duplicates` CLI command: a two-tier surfacer with a primary "likely duplicate" list and a demoted "same-class / boilerplate variant" list. A literature review confirmed ~50% refactorability precision is the expected ceiling for any similarity-only detector, so the semantic call is left to the agent; change-history co-change is the precision layer, shipped as `demote_independent` (#242) on the change-coupling machinery [#131](https://github.com/hslee16/archy/issues/131). Exposed on both the CLI (`archy duplicates`) and MCP (`archy_duplicates`, the 14th tool).)

The shipped history moved to [`docs/SHIPPED.md`](SHIPPED.md), grouped by the part of the tool
each feature belongs to. It is a record of what was built, not evidence that any of it helped.

Empirically rejected (kept here so they don't get re-proposed): type-hint coverage in any form, `calls_per_edge` as a 6th axis, HTML output on agent-facing commands, dead-function detection, multi-language analysis. See [`docs/ROADMAP.md`](ROADMAP.md#rejected-explicitly-will-not-ship) for the evidence behind each.

See [`docs/FUTURE.md`](FUTURE.md) for the longer list and [`docs/LEARNINGS.md`](LEARNINGS.md) for design notes.

## Further reading

How the score is computed and how to read it: [`docs/SCORING.md`](SCORING.md). Benchmarks against pydantic, fastapi, flask, pytest, and archy-on-archy: [`docs/CASE_STUDIES.md`](CASE_STUDIES.md). Design rationale and comparison with sentrux: [`docs/LEARNINGS.md`](LEARNINGS.md).

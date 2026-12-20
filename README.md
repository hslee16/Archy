<!-- mcp-name: io.github.hslee16/archy -->

<p align="center"><img src="docs/assets/logo-wordmark.png" alt="archy" width="420"></p>

[![PyPI Downloads](https://static.pepy.tech/personalized-badge/archy?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads)](https://pepy.tech/projects/archy)
[![PyPI](https://img.shields.io/pypi/v/archy.svg)](https://pypi.org/project/archy/)
[![Python](https://img.shields.io/pypi/pyversions/archy.svg)](https://pypi.org/project/archy/)
[![CI](https://github.com/hslee16/archy/actions/workflows/ci.yml/badge.svg)](https://github.com/hslee16/archy/actions/workflows/ci.yml)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![License](https://img.shields.io/pypi/l/archy.svg)](LICENSE)
[![Glama](https://glama.ai/mcp/servers/hslee16/archy/badges/score.svg)](https://glama.ai/mcp/servers/hslee16/archy)

> **Your folders show your architecture. Your imports decide it.**
> archy turns a Python import graph into something an agent can *use*: blast radius before an edit, the tests that edit affects, the modules most at risk. And it *fails* when the graph disagrees with the layers you declared. Same graph either way, as a CLI and an MCP server, every session and in CI.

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
> [`docs/WHAT_DIDNT_WORK.md`](docs/WHAT_DIDNT_WORK.md), and it is the fifth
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
> published in [`docs/WHAT_DIDNT_WORK.md`](docs/WHAT_DIDNT_WORK.md) like the
> five before it. Nothing archy ships today claims a local-model benefit;
> `archy brief` (v0.46) shipped explicitly on judgment ahead of that
> measurement rather than on one, and the measurement did not later rescue it.
>
> **What is not changing.** The original use case is still supported and still
> works: layer governance in CI, blast radius and affected-tests for a frontier
> agent, the MCP server. Nothing is being removed or renamed. Bugs still get
> fixed, pull requests still get reviewed, and the `good first issue` tickets
> are still deliberately left open.

## Read this first: I measured the premise, and it was wrong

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

The full write-up, including the six measurement artifacts that nearly turned a failed study into a success story, is in [`docs/WHAT_DIDNT_WORK.md`](docs/WHAT_DIDNT_WORK.md). If you only read one thing here, read that.

## The failure it catches

![A simplified layer contract: four stacked layers, cli over policy over graph over parser, with dependencies allowed only downward and one forbidden upward edge from the graph layer into cli marked as the violation.](docs/assets/diagrams/layer-contract.png)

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
#   layer coverage: 98 of 99 modules (99%), 332 of 335 internal edges (99%); 1 module(s) match no layer (`archy check --show-unlayered`)
#   245 scanned module(s) sit outside every declared root package and are not counted above

$ echo $?
1

$ uvx archy cycles .
# 1 cycle(s) found

Cycle of 44 module(s):
  - archy.affected
  - archy.cli
  ...                                  (42 more modules)
Edges:
  src/archy/affected.py:30: archy.affected -> archy.graph  (line: 30)
  ...
  src/archy/cli.py:13: archy.cli -> archy.cli_graph  (line: 13)
  ...
  src/archy/cli_graph.py:16: archy.cli_graph -> archy.affected  (line: 16)
  ...
  src/archy/graph.py:17: archy.graph -> archy.cli  (line: 17)
  ...

$ uvx archy score .
# archy score: 0.629                   (0.604 before the edit)
modularity:  0.683  (97 communities, raw Q=0.524)
  call-weighted Q=0.759  (calls amplify community structure)
acyclicity:  0.872  (1 cycles, tangle=0.128)
depth:       0.471  (max depth 9)
equality:    0.445  (Gini=0.555)
complexity:  0.791  (4683 functions, cc_mean=2.67, cc_max=42)
# graph: 344 modules, 789 edges        (788 before the edit)
# propagation_cost: 0.1335  (diagnostic, not in score; MacCormack reverse-reach fraction)
# calls: 3712 resolved across 582 edge(s), 6.38/edge  (diagnostic, not in score)
```

One import, one edge. A forbidden layer edge, a 44-module cycle, and a score that went **up** by 0.025. Nothing in the diff itself says any of that, and no amount of reading the file reveals it, because the rule that makes it a violation is not in the source. You supplied it.

Do not read the composite as the verdict here. Acyclicity fell (1.000 to 0.872), but depth is measured after each cycle is collapsed into one node, so the longest chain shrank from 16 to 9 and that gain was larger ([#1057](https://github.com/hslee16/archy/issues/1057)). The cycle count going 0 to 1 and `check` exiting 1 are the signals that matter. Read [`docs/SCORING.md`](docs/SCORING.md) before treating the composite as a quality gate.

That example is a *direct* forbidden import, which is the easy case: an agent that reads `archy.yaml` first can catch it without archy. The harder and more honest case is a **transitive** violation, where the edit adds no forbidden import at all and reading the config tells you nothing. [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md) is a one-command reproduction of that, and it states plainly which archy surfaces catch it (one) and which miss it (three).

The output above is from archy 0.56.0 on commit `dde901e6`, with `...` marking lines left out; the line numbers and counts move as the tree grows. Reproduce the example above on a checkout: add that import to `src/archy/graph.py`, then run the three commands **with the `uvx` prefix**. It has to be a separate archy, because that one import is a genuine runtime import cycle, and an editable-installed archy can no longer start to report on itself. `archy check` exits 1, which is what it does in CI and what the MCP server reports to an agent before it commits.

![archy demo](docs/demo.gif)

**What archy is not:** a code-navigation tool. It will not help an agent find and read code faster; that job belongs to symbol-level, multi-language graph tools like [codegraph](https://github.com/colbymchenry/codegraph), and they are better at it. archy answers the other question: *you declared this codebase should have these layers, no cycles, and this score; is the agent's edit about to break that, and has the trend been sliding for six weeks?* Navigation graphs such as colbymchenry/codegraph carry no such intent, because intent is not in the source, you supply it. Some graph tools do carry declared boundaries ([optave/codegraph](https://github.com/optave/codegraph), [tach](https://github.com/gauge-sh/tach), [agent-arch](https://pypi.org/project/agent-arch/)); what archy adds is narrower, see the analysis below.

The sharp version, about [colbymchenry/codegraph](https://github.com/colbymchenry/codegraph) (not optave/codegraph, which shares the name and does ship boundary rules), re-checked on 2026-11-09 at v1.6.2: it ships no cycle detection, no config in which to declare layers or forbidden edges, and no command that exits non-zero on a violation. It will happily *show* you that `models` imports `repositories` if you ask the right question. It cannot tell you that is wrong, because wrongness needs a declaration and there is nowhere to put one. **Descriptive tools answer questions; archy makes an assertion that breaks the build.** The two are both local MCP servers and compose fine; run them together. See [`docs/research/CODEGRAPH_COMPETITIVE_ANALYSIS.md`](docs/research/CODEGRAPH_COMPETITIVE_ANALYSIS.md) for the full comparison, including where archy loses and why this distinction is a choice they made rather than a wall they hit.

## Start in one command

```bash
uvx archy install     # detects Claude Code, Cursor, Codex, opencode, Continue, Copilot CLI, Gemini CLI and wires each one up
```

Nothing lands on your PATH: the config it writes runs `uvx archy mcp` on demand. Prefer a real install? `pip install archy`, `uv tool install archy`, or `pipx install archy`. Either way, try it on a project without installing anything:

```bash
uvx archy score .        # one-shot architectural health number
uvx archy cycles .       # import cycles, Tarjan SCCs plus self-loops
uvx archy check .        # layer rules from archy.yaml; exits 1 on violation
```

**Free, MIT licensed, no commercial version planned.** One maintainer, Python only. Built by [Alex Lee](https://github.com/hslee16/Archy).

**Status:** v0.67.0, working, installed and maintained. Usable today via:

| Mode | Command |
|---|---|
| Inspection | `archy graph`, `archy cycles` |
| CI governance | `archy check` (reads `archy.yaml`; `--contracts` nests the transitive import-linter verdict in the same output, reported, never gated) |
| Transitive contracts | `archy contracts` (reads `.importlinter`, `setup.cfg` or `pyproject.toml` (canonical) or falls back to `archy.yaml`; requires `archy[contracts]`) |
| One-shot score | `archy score` |
| Trended score | `archy score --record` + `archy trend` |
| Refactor priority | `archy hotspots` (CC x git churn; `--functions FILE` ranks the functions inside one file by complexity x commits behind their lines, via `git blame`), `archy what-to-refactor-next` (`--lens fused\|behavioral\|structural`, default fused hotspots + edit-risk) |
| Per-function smells | `archy health` (excess parameters, large methods, deep nesting, complex conditionals, complex methods by CodeScene's count, each with the measured value and threshold; `--file`, `--since REF`, `--include-tests`, `--churn` for findings per commit; `# archy: disable=<smell>` above a function lists its finding under `suppressed` instead of dropping it; advisory, not a score axis) |
| Duplicate detection | `archy duplicates` (two-tier: likely duplicates vs demoted variants - same-class/boilerplate/test/vendored; opt-in `--near-miss` adds a lower-confidence Type-3 tier; advisory, not a score axis) |
| Pre-edit simulation | `archy simulate . --add SRC:DST --remove SRC:DST` (what a proposed import change does to cycles and the score, before you write it; text and JSON) |
| House style | `archy conventions` (naming families by home module, kind families by transitive base, `NAME = Ctor(...)` registries, mirrored surfaces, a gate inventory kept separate from user-error exits, model census, and the members a project's own `__all__` or docs leave out - derived from the source, so an agent stops guessing conventions; advisory, exits 0 on a successful report, and `--module NAME` switches to a complete, unranked lookup on one module - what it imports, what imports it, and whether it was set aside - which answers a negative the ranked report cannot; `--emit-headers` derives a per-module block (what it owns, what mirrors it, whether a finding here gates) from that same report and prints it, `--write` puts it in the module docstring (exiting 1 and naming any module whose docstring cannot hold it), and `--check` exits 1 when one is stale) |
| Change coupling | `archy coupling` (module pairs that co-change in git history but share no import/call edge - hidden dependencies; source-only, advisory) |
| CI impact lookup | `archy affected` (`git diff` -> impacted modules + tests) |
| Human-facing export | `archy render --view dsm\|trend` (one self-contained HTML file: no JS, no CDN, offline, byte-stable) |
| Pre-task briefing | `archy brief` (one screen composing conventions, layer coverage and the gate inventory for an agent to read BEFORE it starts, plus optional `--contracts`; advisory on content, exits 2 for an oversized scan) |
| MCP server | `archy mcp` (cached: warm graph builds in seconds even on 10k+ module repos) |
| Parse cache | `archy index sync` / `archy index clear` (persistent `.archy/index.db`; transparent under the MCP server) |
| Agent install | `archy install` / `archy uninstall` (auto-detect Claude Code, Cursor, Codex, opencode, Continue, Copilot CLI, Gemini CLI; wire in or cleanly remove the MCP server) |

How the score is computed and how to read it: [`docs/SCORING.md`](docs/SCORING.md). Benchmarks against pydantic, fastapi, flask, pytest, and archy-on-archy: [`docs/CASE_STUDIES.md`](docs/CASE_STUDIES.md). Design rationale and comparison with sentrux: [`docs/LEARNINGS.md`](docs/LEARNINGS.md).

## In the wild

[`ADOPTERS.md`](ADOPTERS.md) is empty and no issue has yet been filed by anyone but me. Outside **pull requests** are a different story and recent: three landed on 2026-07-25, two merged. Good-first tickets are labelled and deliberately left for others.

If you are running archy on a real codebase I would like to hear what it found, especially if the answer is "nothing useful" - that answer is now supported by measurement rather than merely possible.

## Why

The failure at the top of this page is the whole reason archy exists: I wanted a single number per commit that would have caught it.

AI agents generate code at machine speed, and the reasoning went: without a feedback loop on *structural* health (module coupling, import cycles, layer violations), codebases drift architecturally even when every individual change looks fine in review.

**That reasoning is the part I tested and could not support.** Twenty-five agent runs produced zero structural regressions, and human commits break their own declared rules on 0.66% of commits. The drift may still be real over long horizons, which is not what a per-edit measurement can see, but I have no evidence for it and I am not going to assert it. The rest of this section is the case as I originally made it, kept because the citations are accurate even where my inference from them was not.

**Where a feedback loop did pay is narrower, and it is the moment code is written rather than the patrol afterwards.** Building a new backend to a specified architecture, 3 of 25 unaided agents got the dependency direction wrong; with a checker in the loop, none did, and the API behaved just as well. That is one model, one framework, and the mildest of the Constraint Decay paper's conditions, so it is not a general claim. It does say the loop is worth having at generation time, where the mistake is cheap to prevent and, per the decay study, never repaired afterwards.

![archy's architecture: your Python source is parsed into an import graph, which feeds both the analysis modules and the layer policy you declare in archy.yaml, with every result reaching you through one shared set of surfaces.](docs/assets/diagrams/architecture.png)

What that buys you is placement: it runs in CI, in pre-commit, and as an MCP server (`archy mcp`), so a coding agent can read its own architectural impact before it commits rather than after review.

The agent-feedback framing is empirically supported by 2025-2026 research: the Navigation Paradox paper shows large LLM context windows do not eliminate the need for structural graph navigation, LocAgent's ablation finds graph edges materially improve code-localization accuracy, the Constraint Decay paper ([arxiv:2605.06445](https://arxiv.org/html/2605.06445v1)) finds agents lose ~30 points in pass rate as architectural constraints accumulate (Clean Architecture layering alone costs -9.1 points, on the open and mid-tier models tested) and that its ground-truth layer/dependency-direction verifier is essentially `archy check`, and the coding-agent failure-mode literature names the specific patterns (scope drift, cross-file reasoning failure) that an architectural feedback loop is built to catch. Citations, a failure-mode-to-archy-capability mapping, and the resulting roadmap priorities are in [`docs/research/RESEARCH_METRICS.md` §14c](docs/research/RESEARCH_METRICS.md).

### The underlying mechanism

Beneath the empirical case is a structural one. Anthony Hobday, writing about software quality, names it precisely: "as the number of things goes up, the number of relationships goes up even faster. Eventually it's impossible for people to properly consider all of those relationships." Coherence is the state where those relationships still hold together; entropy is its steady loss as a system grows. A single author keeps a codebase coherent by remembering every edge. An agent generating code at machine speed cannot, and neither can a team past a certain size.

That relationship load is exactly what archy reads. Coupling, the DSM, import cycles, and change-coupling are all measures of how far the graph has drifted from "one person can hold it in their head." archy externalizes that memory into a number and a trend, so the growth in relationships stays visible instead of being discovered during a refactor that blows up.

## Scope

- **Python only.** The cross-language story belongs to [sentrux](https://github.com/sentrux/sentrux); that division is settled. archy goes deep on Python (transitive contracts, SDP, NCCD, `if TYPE_CHECKING:` handling in `archy cycles`) rather than broad across languages; see [`docs/LEARNINGS.md`](docs/LEARNINGS.md) §"Competitive landscape".
- **Tree-sitter powered.** Robust to in-flight edits and partial files; survives syntax errors that would crash `ast`.
- **Score that trends over time.** A single number per commit, persisted, plotted. Trend matters more than the absolute value.
- **Rules as YAML.** "Layer X cannot import Y." No DSL, no plugins (yet).

## Non-goals

- Multi-language analysis
- Replacing linters, type checkers, or test runners
- Generating code or auto-fixing violations

## Quick start

Covered above in [Start in one command](#start-in-one-command); this section is the detail behind it.

**Requires Python 3.10+** (archy depends on `mcp>=1.28.1` which is 3.10-only). If you only have system Python 3.9 or older, install a newer Python first or use [uv](https://docs.astral.sh/uv/), which manages versions for you and is what `uvx` comes from.

```bash
pip install archy
# or: uv tool install archy
# or: pipx install archy
# or nothing at all: prefix any command with `uvx`, e.g. `uvx archy score .`
```

Using archy as an MCP server inside an AI coding agent? Skip the manual config and run `uvx archy install`, which wires it into Claude Code, Cursor, Codex, opencode, Continue, Copilot CLI, or Gemini CLI automatically and writes a config that invokes `uvx archy mcp`, so archy never needs to be on your PATH. See [`docs/INSTALL.md`](docs/INSTALL.md).

All examples below use the installed `archy` command. If you're working from a checkout, prefix them with `uv run` (e.g. `uv run archy graph .`).

See [`docs/SIXTY_SECOND_TOUR.md`](docs/SIXTY_SECOND_TOUR.md) for the copy-paste path from zero to first score.

### Inspect the graph

```bash
archy graph path/to/project --internal-only
archy graph path/to/project --format json > graph.json
archy graph path/to/project --format dot | dot -Tsvg > graph.svg
```

A reader that closes early, such as `archy graph ... | head -1`, makes archy exit 141 (as if by SIGPIPE) with nothing on stderr. That is deliberately not exit 1: `check`, `cycles --strict` and `diff --strict` use 1 for a finding, so a truncated pipeline must not read as a failed gate. `archy mcp` keeps its stdio transport and is unaffected.

### Find import cycles

![Three modules ranked by dependency depth, where pkg.a imports pkg.b and pkg.b imports pkg.c, and a back-edge from pkg.c to pkg.a closes a cycle.](docs/assets/diagrams/import-cycle.png)

Ranking the modules is what makes a cycle visible: every ordinary import points down a rank, so the one edge pointing back up is the entire finding.

Tarjan SCCs of size >= 2, plus self-loops (a module importing itself). Use `--strict` in CI to fail on any cycle.

```bash
archy cycles path/to/project
archy cycles path/to/project --format json
archy cycles path/to/project --strict
archy cycles path/to/project --strict --exclude-type-checking
```

The usual way to break an import cycle is to move the back-import under `if TYPE_CHECKING:`, where it never runs. By default archy still counts that edge, and a cycle that has such edges says so (`type_checking_edges` in JSON). `--exclude-type-checking` (or `exclude_type_checking_imports: true` in `archy.yaml`; the flag overrides it either way, `--include-type-checking` turns it back off) leaves them out. It is opt-in so exit codes do not change. With it on, the output reports how many edges it excluded, and `--format json` becomes `{"cycles": [...], "excluded_type_checking_edges": N}` so an exclusion that empties the list still shows. Only the body of a bare `if TYPE_CHECKING:` or `if typing.TYPE_CHECKING:` counts; an `else:` branch, a function-local import, and an edge that any unguarded import or call also supports stay in. `archy check` layer rules and the score's acyclicity axis are unchanged.

`cycles` lists import-time cycles first. A cycle whose every path crosses an import inside a function, or a PEP 810 `lazy import`, is labelled `(deferred: no import-time path)` with each such edge marked `[deferred]`; JSON and `archy_cycles` carry `import_time`, `deferred_edges` and a per-edge `deferred`. It is a label and an ordering only: a deferred cycle is still coupling, and the default cycle count, `check`, the score and the ratchet do not change.

### Enforce layer rules

Reads `archy.yaml` from the repo root. Exits 1 on any violation. See [Layer rules](#layer-rules-archy-check) below.

**Exit codes.** Every gate command uses the same three: `0` nothing to report, `1` a finding (a violation, a new cycle, a score drop), `2` archy could not check (a config error, an unresolvable `--since` ref, a missing or malformed baseline, a scan over `max_modules`, a root that cannot be read). Before the release that carries #1189, several of the `2` cases exited 1, so a script that tested for exactly `1` to mean "findings" should now treat `2` as a separate "could not check". CI that fails on any non-zero code, including the GitHub Action and the pre-commit hooks, is unaffected.

```bash
archy check path/to/project
archy check path/to/project --format json
archy check path/to/project --config custom.yaml
archy check path/to/project --format github   # in CI: annotate each violation on the PR diff
```

`--format github` (also on `archy diff`) prints one GitHub workflow command per finding before the usual text report, so a PR shows each new violation, cycle and required-reach failure (on `archy check`, also each SDP violation when `sdp.mode` is `error`, and a `min_layers_present` shortfall as an error with no file; on `archy diff`, each new SDP violation as a warning) at its import line from a read-only job. Paths are anchored to the git top-level (or `GITHUB_WORKSPACE` when there is no git repo, else the working directory) so annotations match the repository files even when running from a subdirectory. GitHub shows 10 annotations per level per step; past that the last annotation says how many were not shown and the rest are printed as plain lines. On `archy diff` the annotations are errors under `--strict` and warnings otherwise. The Action's `check` and `diff` commands use it.

### Transitive contracts (`archy contracts`)

`archy check` only sees direct edges. `archy contracts` wraps [import-linter](https://import-linter.readthedocs.io/) so the same layer story is enforced *transitively* (A → B → C still counts as A reaching C). It is the strictness upgrade for projects whose layers leak through indirect paths.

```bash
pip install 'archy[contracts]'
archy contracts path/to/project
archy contracts path/to/project --format json
```

`archy check --contracts` runs this same transitive verdict inline, nested under the check output. It never changes `check`'s own exit code: a flag that can turn a passing check into a failing one because an optional dependency is absent would be unsafe to leave on in CI. Use the standalone `archy contracts` when the transitive result should itself gate the build.

**A kept contract is not automatically protection.** A contract whose module expressions match nothing in the graph holds no matter what the code does, so `all_kept` calls it kept while nothing was ever checked. `archy contracts` exits non-zero on `verified` (evaluated *and* held), not on `all_kept`, and `archy check --contracts` reports `transitive_checked: false` for the same reason: a rule that could not have failed was not evaluated. The text output marks such a contract `??` rather than `OK` and names the expressions that matched no module; `--format json` adds top-level `verified` and `unverifiable` alongside `kept`/`broken`, and per-contract `matched_nothing` and `unmatched_expressions`. A config that is present but defines no contract (an `.importlinter` with no contract sections, an `archy.yaml` with no `forbid:` rules) is not verified either: `verified` is false, `unverified_reason` names the config, and `archy contracts` exits non-zero. A `.importlinter` `type = layers` contract needs no such flag: import-linter itself refuses to run when a required layer's module is absent, which archy reports as a config error, and an optional layer (written `(name)`) is absent by design.

**Directories the engine does not read.** import-linter's engine (grimp) skips a directory with no `__init__.py` once it is inside a regular package, so a path through it is invisible and the contract is reported as kept. `archy contracts` and `check --contracts` list those directories (`unscanned_dirs` in JSON and the MCP payload; one `# N directory not visible to the contracts engine` line in text). It is a note on the verdict and does not change `verified` or the exit code, since a stray scripts or fixtures directory would otherwise fail every existing gate. Add the `__init__.py` to bring the modules under the contract.

**Config resolution.** `archy contracts` reads, in order:

1. The `--config` argument if passed.
2. `.importlinter` in the project root, else a `[importlinter]` section in `setup.cfg`, else `[tool.importlinter]` in `pyproject.toml` (the three places `lint-imports` reads): the **canonical** contracts config.
3. `archy.yaml`: best-effort fallback. It refuses when import-linter would load a root package from somewhere other than the scanned tree (an install, another checkout), since that verdict would be about other code. `archy contracts` reads the one in the project root; `check --contracts`, `brief --contracts` and the MCP tools derive from the config they checked against (`--config` / `config_path`, or the one discovered above PATH). Each `forbid:` rule becomes one Forbidden contract checked transitively. Emits a `UserWarning` because this path cannot express `ignore_imports`, so any legitimate transitive edge (e.g., a service layer reaching `psycopg` *through* a sanctioned `app.libs.db.*` module) will be reported as a violation with no way to whitelist it.

Two configs, one concern each:

- **`archy.yaml`** owns layer definitions, direct-edge gating (`archy check`), required-reach rules (`required:`), `sdp:`, `exclude:`, and `roots:`.
- **`.importlinter`** owns transitive contracts: all five contract types (Forbidden, Layers, Independence, Protected, AcyclicSiblings) and `ignore_imports` whitelists.

Reach for `.importlinter` as soon as you need transitive enforcement at all; the archy.yaml fallback is a zero-config onramp, not a feature target. See the [Flask `.importlinter` example](bench/fixtures/flask_realworld.importlinter), and the [import-linter contract types reference](https://import-linter.readthedocs.io/en/stable/contract_types.html) for the full grammar.

Common case: forbid services from reaching `psycopg` but allow the sanctioned db library to do so:

```ini
[importlinter]
root_package = app

[importlinter:contract:services-must-not-reach-psycopg]
name = services must not reach psycopg
type = forbidden
source_modules =
    app.services
forbidden_modules =
    psycopg
ignore_imports =
    app.libs.db.engine -> psycopg
```

### Compute a quality score

Composite of modularity, acyclicity, depth, equality, and complexity (geometric mean of five axes). See [`docs/SCORING.md`](docs/SCORING.md) for formulas and how to interpret the breakdown. These five axes were chosen after surveying ~15 alternatives from the package-metrics literature (Martin's `I`/`A`/`D`, Lakos's NCCD, MacCormack propagation cost, Structure101 fat/tangle, reflexion models, cognitive complexity, hotspots, logical coupling, dead/duplicate-code detection); Martin's `I` and the Stable Dependencies Principle check are also shipped as a per-module diagnostic and an `archy check` rule. See [`docs/research/RESEARCH_METRICS.md`](docs/research/RESEARCH_METRICS.md) for the full validation, what was shipped, and what was deferred and why.

```bash
archy score path/to/project
archy score path/to/project --format json
```

### Track score over time

Persist per-commit scores to `.archy/history.jsonl` and chart the trend.

```bash
archy score path/to/project --record
archy trend path/to/project
archy trend path/to/project --last 30 --format json
```

### Regression gate

Fail if the current score drops more than `--strict-tolerance` (default 0.02) below the most recent recorded run of the same scope (`--internal-only` or `--all`).

Known matching rows take precedence over legacy rows, regardless of order. If no match exists, the newest legacy row is used with a `scope unknown` reason. History containing only the other scope fails with recording advice, or passes and seeds the scope with `--record`; empty history passes without a comparison. New rows store `internal_only`; old rows read as `null`. Trend text, JSON, MCP history and HTML label each row's scope, and a window holding both scopes omits sparklines and charts.

```bash
archy score path/to/project --strict
archy score path/to/project --strict --record           # check then record
archy score path/to/project --strict --strict-tolerance 0.0
```

### Compare with a git ref

```bash
base=$(git merge-base origin/main HEAD)   # where this branch left main, not main's tip
archy score path/to/project --compare-to "$base"
archy score path/to/project --compare-to "$base" --format markdown   # for a pull request or job summary
```

Lists what was added and resolved since the ref (cycles, layer, stable-dependencies and required-reach violations, function smells), matched the way `diff --since` matches them, then the score change per axis. An overall change within 0.0005 is `no change`; a drop of 0.02 or more is named `regression`. It is a report: the exit code does not depend on what it finds, so it cannot be combined with `--strict`, `--strict-tolerance`, `--record` or `--all`. Both sides are scored by the archy you run. A ref that is not an ancestor of HEAD is compared as asked, with a note, and a file that either side could not read puts a caution beside the verdict (`verdict_caveat` in JSON and MCP).

A base that cannot be compared (no Python module in the project folder at the ref, or a tree there that cannot be scanned) says `not compared` and why, and shows the current score only. A ref that is not a commit, such as one a shallow CI clone does not have, is an error. `--format json` carries the same under `comparison`, as does MCP `archy_score(compare_to=...)`.

### Blast radius

List internal modules that transitively depend on a given file. Useful before refactoring or removing a module.

```bash
archy impact path/to/project --file app/libs/db.py
archy impact path/to/project --file app/libs/db.py --file app/services/auth.py --format json
```

Both `impact` and `affected` follow implicit package-initialization edges, so
changes to `__init__.py` or its dependencies reach tests importing submodules.
Each implicit edge counts as one hop against `affected --depth`, when you pass it. Impact chains
label these hops `implicit: package_init` instead of citing a source line.

### Affected tests (CI gating)

`archy affected` is the CI-shaped cousin of `archy impact`: given changed files, it returns the impacted modules pre-classified into tests and other downstream code. It follows the full reverse closure. `-d N` / `--depth N` is an opt-in bound, and the output then says how many tests and modules lie beyond it (a `#` line in text and on stderr with `--quiet`; `tests_beyond_depth` and `modules_beyond_depth` in `--json` and MCP). Up to v0.62.0 the default was `--depth 5`. Pipes naturally from `git diff`:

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

### Design Structure Matrix (`archy dsm`)

The DSM puts modules on both axes in a chosen ordering, and cell `(row=source, col=target)` is non-empty when source imports target. Reading positionally exposes properties any single scalar would hide: block-diagonal cohesion under community grouping, below-diagonal back-edges under topological ordering, off-block layer leakage under layer grouping. Visualization-only ([`docs/research/DSM_EMPIRICS.md`](docs/research/DSM_EMPIRICS.md) for why no scalar joins the score).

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

### Static HTML export (`archy render`)

Every other archy surface targets the agent. `archy render` targets the human reviewing what the agent did: a single self-contained HTML file to attach to a PR, drop in docs, or open offline. No JavaScript, no CDN, no vendored bundle, no server, and byte-stable for a fixed input, so two exports diff cleanly.

```bash
archy render path/to/project --view dsm --out dsm.html     # the matrix, flagged cells in red
archy render path/to/project --view dsm --group topological --out cycles.html
archy render path/to/project --view trend --out trend.html # five axes over .archy/history.jsonl
archy render path/to/project --view dsm                    # HTML to stdout
```

What red means follows the ordering you asked for, because only one ordering encodes it: under `--group=topological` red is a back-edge (a cycle seed), and under `--group=community` or `--group=layer`, where block order is not a dependency order, red is an edge crossing a block boundary. The DSM view refuses matrices larger than `--max-nodes` (default 300) rather than writing an unreadable file.

There is no `graph` view. A node-link diagram is the one view that needs a vendored layout engine, and it is also the lowest-signal of the three; it stays deferred behind a usage signal (see [`docs/SPEC_VISUALIZATION.md`](docs/SPEC_VISUALIZATION.md)).

### Snapshot and diff (agent feedback loop)

Capture a baseline at the start of an editing session, then diff after edits to see exactly which cycles or layer rules changed. See [`docs/AGENT_LOOP.md`](docs/AGENT_LOOP.md) for the full playbook (also available via the MCP server's `loop` prompt).

```bash
archy snapshot path/to/project   # writes .archy/baseline.json
# ... edit code ...
archy diff path/to/project       # risk-weighted summary + score deltas + added/resolved cycles & violations
archy diff path/to/project --since HEAD   # no snapshot: compare with the project as git has it at HEAD (or any ref)
```

`--since REF` reads the baseline from git into a temporary directory, so there is nothing to forget to snapshot and your working tree and index are not touched. A ref that is not a commit, or a path outside git, is refused. With `--strict` the ref is the ratchet's baseline, so `archy diff --since origin/main --strict` fails on a cycle or layer violation the branch adds, with no committed baseline file; it cannot be combined with `--baseline`. The MCP `archy_diff` takes the same `since` and `strict`.

A `--strict` PASS does not claim layer violations when none could have been found. With no `archy.yaml`, no `forbid` rule, no governed internal edge (a mistyped layer pattern, say), or no `forbid` rule with modules in both its layers, it says layer violations were not checked and why, without changing the exit code. The verdict (`strict` in `--format json` and the MCP payload) carries `layers_not_checked`, `forbid_rules_checkable` out of `forbid_rules` (the claim needs only one, so compare them), and under `coverage` the facts `archy check` reports (`edges_governed`, `empty_layers` with `empty_layer_hints` naming the module a mistyped pattern probably meant, `governs_nothing`).

`diff` also lists the function smells (the five `archy health` detects, test files included; with `--since`, only files git tracks or would add) that were `gained` and `cleared` since the baseline, in the text output, in `--format json` under `smells`, and in the MCP payload. By default it is a report only: it changes neither `--strict`'s `passed` nor the exit code (`--format github` shows each as a warning annotation). `--strict --strict-smells` (MCP `strict_smells`, Action input `strict-smells`) also fails on a gained smell, with each one listed in `strict.findings`; if the baseline cannot compare smells the verdict says so in `strict.smells_unchecked` and the other gates decide. Gained and cleared findings are never netted, and a pair marked possibly moved still counts. A function is recognised by a fingerprint of its body and its parameter names: moving it is not a new finding when the qualified name is also the same, and neither is renaming it unless the body is trivial (no branch, call, block or nested def, such as `pass`, `...` or `return None`). One edited in place keeps its findings by file and function name. A function moved or renamed AND edited (body or parameters) in the same change shows as one cleared and one gained (when the smell, function name and parameter names match across two files, both are marked `(possibly moved)` and listed under `possibly_moved`, and neither is dropped), and two functions with the same non-trivial body and parameter names cannot be told apart, so deleting one and adding the other reads as a rename. A finding that grows (a longer Large Method) is not new, and a finding hidden by `# archy: disable=` is listed under `newly_suppressed`, not as cleared; the summary headline then says `smells newly suppressed N` and the text smells line counts them. A suppression that was already there is carried across a move plus an edit by the function name and parameter names, so that change is not listed; a rename plus an edit has neither, so it is (#1316). Adding an `exclude:` entry to `archy.yaml` (or otherwise taking a file out of the scan) shows its smells as `cleared` against a stored snapshot, though the code did not change. With `--since`, the ref's side also carries the Python files `git archive` leaves out (`export-ignore` paths), so they do not show as `gained`; ignored files and submodule contents are left out of both sides (#1231). A snapshot written before smells were recorded or by a different smell detector, or a `--findings-only` file written without `--with-smells`, cannot be compared: `compared` is false and `not_compared` says why (re-run `archy snapshot`, or use `--since`).

### Run as an MCP server

Stdio transport, so AI agents can call archy directly. See [MCP server](#mcp-server-archy-mcp) below.

```bash
archy mcp
```

## MCP server (`archy mcp`)

The server is backed by a persistent parse cache (`.archy/index.db`): each tool call re-parses only the files whose content changed since the last call, so warm graph builds stay in the low seconds even on very large repos (benchmarked: 21.5s cold to 2.5s warm on Home Assistant's 17,299 modules). The cache is transparent and disposable; deleting `.archy/index.db` only costs one cold rebuild. The server also keeps the last assembled graph and its score in memory: module discovery, the file check and the reads assembly makes still run on every call, and import resolution and `archy_score`'s scoring are skipped only when all of them report what the graph was built from. `bench/index_replay.py` compares that warm graph with a cold build across real commits. An entry written by a different archy or tree-sitter version is re-parsed, so upgrading to a new release does not serve the old release's parse. The stat shortcut compares nanosecond mtime and ctime, inode, and size; a file whose mtime is within two seconds of its last parse is hashed instead. Stale rows are still possible on filesystems that hide changes to all of those stat fields (on Windows `st_ctime` is the creation time, so a same-size edit with its mtime restored is not seen there), or in a source or editable install whose parser changed without a version bump; `archy index clear` resets them. `archy index sync` warms it explicitly; `archy index clear` removes it.

`archy mcp` exposes fifteen tools and one prompt to MCP-aware AI agents (Claude Code, the Anthropic API, etc.):

| Tool | Purpose |
|---|---|
| `archy_brief` | One call before starting on an unfamiliar repository. Composes `archy_conventions` (bounded to `top_n` rows per ranked section; `conventions.totals` says how many were dropped, while `gates`, `errors`, `export_gaps` and `doc_gaps` are never truncated), the layer `coverage` of `archy.yaml` (null when there is no usable config; `coverage_error` carries the error when one was found and parsed but its layer coverage failed validation, such as overlapping layer patterns, otherwise null; a config that does not parse is an error, as before), and with `contracts=True` the transitive import-linter verdict. Does NOT run the direct-edge check, so `transitive_checked=false` plus a `transitive_unverified_reason` means the `forbid` rules are unverified, not that they hold. Ranked and truncated, so use `archy_module_view` for a negative. Same field names as `archy brief --format json`. Advisory; mutates nothing. Report a pass together with what `coverage` says it reached: see "Reporting what a check covered" in [`skills/archy/SKILL.md`](skills/archy/SKILL.md). |
| `archy_score` | Compute the five-metric score (modularity, acyclicity, depth, equality, complexity, geometric mean); optional `record=True` and `strict=True` for the same regression-gate behaviour the CLI offers. Pass `record=True` to record a start-of-session baseline (replaces the removed `archy_record_baseline`). `view="history"` returns the recent score history from `.archy/history.jsonl` (up to `last_n` rows, oldest-first, for comparing deltas over time; replaces the removed `archy_trend`). `compare_to=REF` adds `comparison`: findings added and resolved since a git ref, then the score change (report only, no gate). |
| `archy_cycles` | Find import cycles; `exclude_type_checking` leaves out `if TYPE_CHECKING:` edges. |
| `archy_check` | Run direct-edge layer rules from `archy.yaml`. Pass `contracts=True` to also run the transitive import-linter contracts (Layers, Forbidden, Independence, Protected, AcyclicSiblings; stricter than the direct edges), nested under the `contracts` field (replaces the removed `archy_contracts`; requires `archy[contracts]`, and degrades to `available=false` with an advisory if the extra is absent). Contracts are skipped when no `archy.yaml` is found (you get a `CheckErrorPayload` first). `sdp_mode` carries the configured `"error"` (default) or `"warn"`; in `"warn"` mode SDP violations are listed but do not fail the check. Always returns `coverage`: how many modules and import edges the rules actually reach, so `passed=true` can be told apart from a config that governs almost nothing. `transitive_checked` says whether this run actually evaluated the `forbid` rules transitively; it is false when contracts were never requested, when they produced no verdict, when any contract could not have failed, and when the config defines no contract, since none of these evaluated the rules. `transitive_unverified_reason` then says which, naming `archy_check(contracts=True)` if it was never requested, the actual failure if it produced no verdict, how many contracts matched nothing if that is what happened, and the config that defines none if it is empty. So a clean pass is never silent about having seen direct edges only. `min_layers_present:` in `archy.yaml` also gates `passed` here, not just the CLI exit code. `required_violations` reports unsatisfied `required:` rules (module X must transitively reach Y, counting the implicit package-`__init__` import), and gates `passed` too; fix by adding the missing import, not by deleting the rule. Within `contracts`, read `verified`, not `all_kept`: a contract whose module expressions match nothing in the graph is `kept` because it could not have failed, `unverifiable` counts those, and each one carries `matched_nothing` and `unmatched_expressions` naming the patterns that matched no module. Report a pass together with what `coverage` says it reached: see "Reporting what a check covered" in [`skills/archy/SKILL.md`](skills/archy/SKILL.md). |
| `archy_impact` | Given changed file paths, return what they affect. `mode="blast"` (**default**) returns the modules that transitively import them (blast radius), plus `chains`: the shortest import path back to a changed module (with source lines, or `implicit` for package-init hops) explaining why each is impacted. `mode="affected"` (replaces the removed `archy_affected`) is the CI-shaped lookup instead: modules pre-classified into `impacted_tests` and `impacted_modules` over the full reverse closure; `depth` is an opt-in bound, and `tests_beyond_depth` / `modules_beyond_depth` count what it left out; `test_filter` overrides pytest test detection with a recursive glob, and one that matches no file in the graph is an error, not an empty `impacted_tests`, ending with a `did you mean` when a directory is close. `co_change=true` (blast mode, opt-in) adds a `co_changed` list: modules that historically co-change with the edit in git but have no import/call edge to it, so the structural blast radius misses them (`archy coupling` scoped to your edit; source-only, best-effort, the only path that reads git). A file that matches no module comes back in `unresolved` with a `did you mean` in `unresolved_hints`, and `nothing_resolved` is true when none matched, so an empty blast radius is not mistaken for a safe edit. `mode="affected"` does the same, adds `partly_resolved` (true when only some files matched, so the selection is partial), and a mistyped `.py` path that is close to a real module is reported in `unresolved` with its suggestion rather than as a deleted file, so "0 tests" is not read as "no tests needed". In a uv workspace the result also carries `workspace_members`. `since="<ref>"` (`mode="affected"` only, instead of `files`) takes the changed files from git: everything that differs between the ref and the working tree, untracked files included; a file git deleted or renamed away is reported as `deleted`, never a typo, and a ref that is not a commit is refused. In `mode="affected"`, a file matching `affected.run_all_when_changed` in `archy.yaml` selects every test file: `run_all` is true, `run_all_matches` names the file and pattern, and `run_all_unmatched_patterns` lists patterns that match no file. |
| `archy_snapshot` | Capture score, cycles, and violations to `.archy/baseline.json`. Call at session start. Also returns an `invariant_brief` (declared layers, forbidden edges, declared `required:` reach rules, acyclic invariant, baseline score, load-bearing modules) to read before the first edit. |
| `archy_diff` | Compare current state against the snapshot, or with `since` (a git ref, `HEAD` for uncommitted work) against the project as git has it at that ref, with no snapshot needed (not with `baseline`); returns added/resolved cycles & violations, function smells gained and cleared (`smells`, report only), per-component score deltas, and a risk-weighted `summary` whose items carry a `prompt` reframing each delta as a judgment question ("new cycle a -> b; intended, or invert an edge?"). `strict=True` with `baseline` (a committed file) or with `since` (the ref is the ratchet's baseline) adds a `strict` verdict whose `passed` is false on any cycle, layer violation or required-reach violation that baseline does not carry, with `reason` naming the closing edges or the module that does not reach its target, or the rule that cannot fire. |
| `archy_simulate` | Counterfactual pre-edit check: given a proposed import-edge delta (`add`/`remove` of `{from, to}` pairs), return the would-be cycles, cycle-closing edges, layer/SDP/required-reach violations, per-axis score delta, and blast-radius change, with no file written. Test a refactoring hypothesis before committing to it. An endpoint that matches no module gets a `did you mean` (`applied.unresolved_hints`) and its spec is listed in `applied.skipped`; `applied.coverage` is `complete`, `partial` or `none`, and `none` means nothing was simulated, so the zero deltas are not a prediction. |
| `archy_graph` | Inspect the dependency graph. With no `focus`, `response_format="summary"` (**default**) returns the top-N overview by fan-in / fan-out / PageRank plus top external deps (replaces the removed `archy_graph_summary`; `top_n` controls N); `response_format="full"` returns the complete node/edge dump matching `archy graph --format json`, refusing graphs larger than `max_nodes` (default 500) with an explicit `GraphTooLargePayload`. Pass `focus=[...]` (replaces the removed `archy_graph_focus`) for a bounded subgraph around one or more modules (qualnames or file paths): `depth` caps hops, `direction` is `in`/`out`/`both`, each edge carries import line numbers, and `response_format`/`max_nodes`/`top_n` do not apply. A `focus` name that matches no module comes back in `unresolved` with a `did you mean` in `unresolved_hints`. |
| `archy_what_to_refactor_next` | Ranked refactor-priority list (replaces the removed `archy_hotspots` and `archy_high_risk_modules` via `lens`). `lens="fused"` (**default**) sums the behavioral lens (CC x churn) and the structural lens (edit-risk: central+fragile) into a `priority`, so a module flagged by *both* generally outranks a comparable single-lens one (a dominant single-lens signal can still rank first). `lens="behavioral"` ranks CC x churn hotspots only (needs git); `lens="structural"` ranks the edit-risk composite only (git-free; pass `min_risk=0` for no floor). Each entry names which lenses fired and carries a one-line `rationale`. On the structural lens, `git_available`, `cc_sum`, `churn`, and `hotspot_score` are `null` (not consulted). An empty list plus a `note` is a real answer. `function_file` (a project-relative path) switches to a per-function ranking of that one file: `functions` holds each function's `cyclomatic`, `commits` (distinct commits behind its current lines, from git blame) and their product as `score`; `priorities` is then empty, `total` and `shown` count functions, and `since` is refused. Orders functions to look at, not a quality verdict. |
| `archy_dsm` | Design Structure Matrix view of the import graph. `response_format="summary"` (**default**) returns a compact overview (block structure, counts, back-edges, cross-block coupling) without the full cell list. `response_format="full"` returns the positional matrix (cell `(row=source, col=target)` non-empty when source imports target), refusing matrices over `DEFAULT_MAX_DSM_CELLS` cells with a `DSMTooLargePayload`. `group_by` controls row/col ordering (`community` for block-diagonal cohesion, `layer` for layer-violation forensics, `topological` to localize back-edges). `weight` is `imports` or `calls`. Narrow large projects with `focus=<qualname>` + `focus_depth` or `package=<prefix>`. When `baseline_path` is provided, returns a structured diff (regardless of `response_format`) whose `new_back_edges` field lists the added edges that close a cycle, whatever the ordering. Visualization-only; see [`docs/research/DSM_EMPIRICS.md`](docs/research/DSM_EMPIRICS.md). A `focus` or `package` that matches no module is an error, not an empty matrix, and the error ends with a `did you mean` naming the closest module names when any are close. |
| `archy_duplicates` | Cluster functions with identical normalized body shape into two tiers: `duplicates` (likely-real, investigate) and `variants` (demoted likely-intentional clusters - same-class / boilerplate / test / vendored / `independent`, each with a `variant_reason`). `co_change=true` (**default**, needs git) adds the `independent` demotion: copies in actively-maintained files that never co-change (deliberately parallel implementations), the principled precision lever that lifts the primary tier above the ~50% syntactic ceiling (§12f). Within the primary tier, `exact=true` marks byte-identical (Type-1) clusters, the highest-confidence subset. `near_miss=true` (opt-in, slower) adds a lower-confidence `near_miss` tier: Type-3 (gapped) clones the exact shape-hash misses, found by token-multiset overlap (§12h). `response_format="summary"` (**default**) returns ranking fields + one sample member per cluster; `"full"` returns member lists. Advisory surfacer, not a score axis: refactorability is a semantic call (see [`docs/research/RESEARCH_METRICS.md`](docs/research/RESEARCH_METRICS.md) §12c/§12f/§12h). `min_nodes` (default 30) skips trivial stubs. |
| `archy_health` | Per-function smells, each with its reason: excess parameters (5 or more), large methods (70 or more code lines), deep nesting (4 or more levels), complex conditionals (2 or more boolean operators in one condition), complex methods (cyclomatic complexity of 9 or more by CodeScene's count, reported as `Complex Method (CodeScene count)`, not the `archy_score` axis). Every finding carries the `smell`, the measured `value` and the `threshold` it is flagged from. `files` limits the report to project-relative files or directories; a name that matches nothing is refused with the nearest names. A whole-project scan leaves out test files unless `include_tests`; a file or directory named in `files` is scanned even if it is a test. `since` (a git ref) limits the report to the Python files that differ from it (committed, uncommitted and untracked); a ref that is not a commit is refused, files deleted or renamed away are named in `since_removed`, and a ref with no changed Python file gives an empty report whose `notes` say it is not a clean result. `findings_per_kloc` is the LoC-weighted project number; `churn` adds each file's commit count and `findings_per_commit` (commits times findings over commits), refused without git history; and a file that cannot be parsed is listed in `skipped` and left out of the totals. `notes` says the Complex Method figure is CodeScene's own count, not the `archy_score` axis. A diagnostic, never a score axis; it says which functions are over which thresholds, not that the code is healthier. |
| `archy_conventions` | Report the project's own house style, derived from its source: `naming` (class-name suffix families grouped by **home module**, so the module you are about to edit shows its own patterns), `surfaces` (mirrored helper sets like `_x_to_text`/`_x_to_json`, plus class names defined in several modules - the "wire all of these together" list), `gates` (sites where a **failed finding** exits non-zero, each with its literal exit `code` and controlling lever: `flag:--strict`, `config:<attr>`, `param:<name>`, `hardcoded`), `errors` (the separate user-error exits - bad config, missing file - kept apart so the gate count stays meaningful), `models` (base-class / frozen / tuple-vs-list census), `bases` (kind families grouped by what they derive from *transitively*, counting only bases the project defines, with suffix agreement reported so a family whose name is not the rule says so), `registries` (`NAME = Ctor(...)` families and the distribution of every keyword passed - how a project declares codes or flags when it does not use classes), `export_gaps` (members absent from an `__all__`, or from a `from .x import Y as Y` block, that already lists their siblings) and `doc_gaps` (members the project's own `.rst`/`.md` surface does not name). Call before adding a class, field, or command to a project you do not know. Advisory on content; refuses oversized scans and invalid input, mutates nothing. `min_family` (default 2) raises the reporting floor; `include_tests` censuses test modules too (default false, because test fixtures dilute a real family). |
| `archy_module_view` | Everything known about ONE module, complete and unranked - the **lookup** counterpart to `archy_conventions`'s ranked report. Because the report truncates, a module's absence from it means nothing; every list here is complete for the module named, so absence is the answer (except `exports` when `exports_complete` is false: an `__all__` built dynamically is reported as partial) to "does `risk` import `hotspots`" or "does anything still reach `layers`". Returns `imports_internal` (relative imports resolved), `imported_by` (counting test importers even when tests are otherwise set aside, because a module imported only by tests is imported), `classes`, `functions`, `exports` (null when the module declares no `__all__` and no explicit re-exports - different from an empty one), `suffix_families`, `gates`, and `status`, which says whether the module was censused or set aside and why, so an empty view is never mistaken for "nothing to report". An unknown module name raises rather than returning an empty view. Advisory: never mutates. |

Refactor priorities label a module as a hotspot only when its CC x churn score is at least 5% of the project maximum. Lower scores keep their fused rank but lose the hotspot lens and its rationale; rows below both labeling floors have empty `lenses` and a neutral rationale. The behavioral MCP view returns only qualifying hotspots, while the standalone `archy hotspots` CLI command retains all positive scores.

The server also exposes a `loop` **prompt** with the agent feedback-loop playbook (snapshot at start, impact before edit, diff after edit). Discoverable via the standard MCP `prompts/list` call. See [`docs/AGENT_LOOP.md`](docs/AGENT_LOOP.md) for the human-readable version.

The `archy mcp` server still keeps a debounced filesystem watcher warming `.archy/index.db` so graph builds stay fast, and every tool syncs on demand so a result is never stale. The index-freshness readout that used to be the `archy_status` MCP tool is now the CLI `archy index status` (#267): freshness is diagnostic plumbing an agent rarely needs mid-task, not a per-edit decision.

#### Tool output contract (structured output)

Every tool declares an `outputSchema` (JSON Schema, derived from its return model) in `tools/list`, and every `tools/call` returns both a `structuredContent` object (validated against that schema) and a text block with the same JSON, per the [2025-06-18 MCP structured-output spec](https://modelcontextprotocol.io/specification/2025-06-18). Every tool except `archy_snapshot` is annotated `readOnlyHint: true` (closed-domain, idempotent, non-destructive), so trusted clients can auto-approve archy's calls instead of prompting on every read. `archy_snapshot` overwrites `.archy/baseline.json`, so it declares `readOnlyHint: false, destructiveHint: true` and clients may ask before running it. Sequence returns (`archy_cycles`, `archy_score(view="history")`) and union returns (`archy_diff`, `archy_graph`, `archy_dsm`) are wrapped under a top-level `result` key since `structuredContent` must be a JSON object; for unions every branch (including the in-band `*ErrorPayload` shapes) is a conforming `anyOf` member.

#### Error model (recovery contract)

archy maps failures onto MCP's two error mechanisms with one convention, so an agent has a single recovery contract:

- **Usage error → `isError: true`** (a raised exception): an invalid argument *value* (e.g. `response_format="xml"`, `last_n=0`), a *malformed* `archy.yaml`, or a project over the scan ceiling. The caller must fix the call or the environment.
- **Recoverable / advisory → in-band result (`isError: false`)**: an expected precondition that isn't met but is recoverable, or a valid-but-degraded result. These are normal results the agent branches on. Either a **union variant** when there's no usable result (no baseline → `DiffErrorPayload`, output too large → `*TooLargePayload`, no config → `CheckErrorPayload`, no DSM snapshot → `DSMErrorPayload`), or an **advisory field** on an otherwise-valid payload (`ContractsPayload.available=false`, `WhatToRefactorPayload.git_available` / `WhatToRefactorPayload.note`). The marker for a "no usable result" variant: a payload with an `error` field and no success data.
- **Protocol error (JSON-RPC)**: unknown tool or a missing/mistyped required argument, handled by the framework.

#### Wiring it into your agents

One command detects your installed clients (Claude Code, Cursor, Codex CLI, opencode, Continue, Copilot CLI, Gemini CLI) and wires each one up:

```bash
uvx archy install        # detect, confirm, register the MCP server in each client
uvx archy uninstall      # the exact inverse; --dry-run to preview
```

This registers the `uvx archy mcp` server, and (on Claude Code) seeds the `permissions.allow` allowlist. With `--location local` it also writes a short rules block into that project's own `CLAUDE.md` / `AGENTS.md` / rules file; a global install writes none, because a client-wide file would put it in every project, Python or not. It does not install a binary or the Claude plugin. The full guide, including the per-client path matrix, the manual stanza for unknown clients, plugin-vs-installer guidance, and troubleshooting, is in **[`docs/INSTALL.md`](docs/INSTALL.md)**.

The lowest-friction path specifically on Claude Code is the bundled plugin at [`plugins/claude/`](plugins/claude/): `/plugin marketplace add hslee16/archy` then `/plugin install archy@archy` from inside Claude Code (or `claude --plugin-dir /path/to/archy/plugins/claude` from a checkout). See [`docs/INSTALL.md`](docs/INSTALL.md#plugin-vs-installer-which-should-i-use) for when to prefer it over the installer.

### Regression-gate semantics

`--strict` reads the most recent same-scope row from `.archy/history.jsonl` (with the legacy fallback described above). Drops beyond the tolerance fail with exit code 1. The default tolerance (0.02) matches the threshold sentrux's `gate` uses. This gives archy parity with sentrux's regression-gate use case while keeping the long-term JSONL history for `archy trend`.

## CI integration

### GitHub Action

archy ships a composite action you can drop into any workflow:

```yaml
- uses: hslee16/archy@v0.67.0
  with:
    command: score      # score | check | cycles | diff | history
    path: .
    strict: "true"      # fail on regression (score) or any cycle (cycles)
```

Inputs (all optional unless noted):

| Input | Default | Notes |
|---|---|---|
| `command` | `score` | `score`, `check`, `cycles`, `diff`, or `history` (see [`docs/CI_HISTORY.md`](docs/CI_HISTORY.md)) |
| `path` | `.` | Project root to analyze |
| `strict` | `true` | `score`/`cycles`/`diff`: fail on regression / any cycle / a new finding |
| `baseline` | `archy-baseline.json` | `diff`: the committed baseline to ratchet against; not needed when `since` applies |
| `since` | _(empty)_ | `diff`: a git ref to compare against instead of a baseline file (`archy diff --since`). `base` is the merge base of the pull request and its base commit and needs a `pull_request` event; it is also used when this is empty on a pull request and the baseline file does not exist. A checkout that lacks the ref is refused with the `fetch-depth: 0` line to add. |
| `history-branch` | `archy-history` | `history`: the orphan branch that holds the score history |
| `history-last` | `10` | `history`: how many recent records the job summary shows |
| `token` | `github.token` | `history` with `record: true`: needs `contents: write`. `score` with `comment: true`: needs `pull-requests: write` |
| `strict-tolerance` | `0.02` | `score --strict` tolerance |
| `strict-smells` | `false` | `diff` with `strict`: also fail on a gained function smell (needs a `--with-smells` baseline) |
| `compare-to` | _(empty)_ | `score`: a git ref; writes what was added and resolved since it, then the score change, to the job summary (needs `fetch-depth: 0`). A report: it never fails the step, replaces `strict`, and cannot be combined with `record` |
| `comment` | `false` | `score` with `compare-to`: also keep the report as one sticky comment on the pull request, updated in place (marker `<!-- archy-score-compare -->`). Needs `pull-requests: write` on `token`; on a fork PR the read-only token cannot write, so it warns and the job summary still has the report |
| `record` | `false` | `score`: append result to `.archy/history.jsonl`. `history`: record this commit's score on the history branch (merges only; a pull request never records) |
| `config` | (auto) | `check`: path to `archy.yaml` |
| `python-version` | `3.10` | Python to install |

### Pre-commit hook

Add to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/hslee16/archy
    rev: v0.67.0
    hooks:
      - id: archy-check          # layer rules from archy.yaml
      - id: archy-score-strict   # regression gate against last same-scope score
      - id: archy-cycles         # fail on any import cycle
      - id: archy-no-new-cycles  # fail only on cycles/violations the baseline lacks
      - id: archy-no-new-cycles-since-head  # no baseline file: fail on what the uncommitted work adds to HEAD
```

`archy-score-strict` reads `.archy/history.jsonl`; commit a baseline first with `archy score . --record`.

### Adopting on a codebase that already has cycles

`archy-cycles` fails on any cycle, so on most existing codebases it fails on day one, and a gate that always fails gets deleted. Use the ratchet instead: commit the findings you have today, then fail only on new ones.

```bash
archy snapshot . --findings-only --out archy-baseline.json
git add archy-baseline.json
```

To have the committed file compare function smells too, add `--with-smells` (`archy snapshot . --findings-only --with-smells --out archy-baseline.json`). It is opt-in because a function's body fingerprint changes on every edit, so the file changes more often; without it `diff --baseline` reports smells as not compared. A baseline taken under other `health:` thresholds is not compared: `smells.not_compared` names the differing thresholds.

Fixing a finding does not remove it from the committed file, so it could come back later and pass as carried. When `diff --baseline` finds findings the file records that no longer exist it says so (`# stale baseline:` in text, `stale_baseline` in `--format json` and in the `archy_diff` payload, with the command to run) and does not change the exit code. `archy snapshot . --shrink-only --out archy-baseline.json` rewrites the file without them and never adds a finding; it leaves recorded function smells as they are.

No baseline file is needed on a pull request: the Action's `command: diff` with no `archy-baseline.json` in the repository compares against the merge base of the pull request and its base commit (`since: base`), or against any ref you give as `since`. A checkout that cannot reach the merge base is refused with the `fetch-depth: 0` line to add, never passed; use `fetch-depth: 0` on `actions/checkout`. Locally, the `archy-no-new-cycles-since-head` hook runs `archy diff . --strict --since HEAD`.

A snapshot also records what shaped its graph (`scan`: a graph-semantics number). When a baseline was written under different semantics, because import resolution changed in a release, `diff` says so (`# baseline scan:` in text, `scan_mismatch` in `--format json` and the `archy_diff` payload) so a cycle that appears from the resolver rather than from your code is not read as a regression. It is a note and changes no exit code; a baseline written before this existed records nothing and gets no note. Regenerate the baseline to compare like with like.

With `diff --since REF`, the report opens with how many Python files differ from the ref (`since_change` in `--format json` and the `archy_diff` payload), and says `no Python files differ from REF; there was nothing to compare` when it is zero, so a run before the edit was saved, or against the wrong ref, does not read as a clean change.

Then use the `archy-no-new-cycles` hook, or `archy diff . --strict --baseline archy-baseline.json` in CI (the Action's `command: diff`). It exits 1 on a cycle, `archy.yaml` layer violation or `required:` reach violation the baseline does not carry, names the closing import edges as `path:line`, and never fails on score. The file is sorted and has no score, line numbers or SDP violations (their instability ratios move with unrelated edits), so regenerating it after paying down debt gives a reviewable diff.

What counts as new: a cycle among modules outside every baseline cycle, an existing module pulled into a cycle, or two baseline cycles merged. Shrinking or splitting a cycle passes, and so do renames, a new file joining an existing cycle, and a new import between two modules already in the same cycle. `--strict` needs `--baseline` or `--since`, and refuses `.archy/baseline.json` even when named, because `archy snapshot` and the MCP `archy_snapshot` tool overwrite it; a git ref cannot be overwritten, which is why `--since` is allowed. New findings are rare on a mature codebase (0.66% of commits in archy's own measurement), so treat this as cheap insurance that keeps the gate installed, not as a regression detector.

## Layer rules (`archy check`)

Drop an `archy.yaml` at the repo root declaring layers and forbidden directions:

```yaml
layers:
  domain:
    modules:
      - "myapp.domain.**"
  application:
    modules:
      - "myapp.application.**"
  infra:
    modules:
      - "myapp.infra.**"
      - "myapp.adapters.**"

forbid:
  - {from: domain, to: application}
  - {from: domain, to: infra}
  - {from: application, to: infra}
```

**Unknown keys are errors.** A key `archy.yaml` does not read, at any level, is refused rather than ignored: `forbidden:` for `forbid:` used to print "No layer violations" and exit 0, because a rule that cannot fire looks exactly like a clean codebase. The error names the key, the closest allowed spelling when there is one, and the allowed keys. Top level: `layers`, `forbid`, `required`, `exclude`, `roots`, `sdp`, `max_modules`, `min_layers_present`, `exclude_type_checking_imports`, `affected` (see [Affected tests](#affected-tests-ci-gating)); `affected` takes `run_all_when_changed`; a layer takes `modules`; a forbid entry `from` and `to`; a required entry `source`, `must_reach`, `reason` and `within`; `sdp` takes `enabled`, `tolerance` and `mode`. `exclude:` matches whole directory names (`generated`), never paths or globs, so an entry containing `/`, `\`, `*`, `?` or `[` is refused too.

**Pattern syntax.** Dotted-name globs: `*` matches one segment, `**` matches zero or more. `myapp.domain.**` covers the package itself and every descendant, whereas a bare `myapp.domain` matches that one module exactly and silently leaves its submodules unlayered (import-linter contracts, by contrast, match a named package together with its descendants). `archy check` flags the bare form when it leaves descendants out; see Coverage below. A layer pattern may start with `**.` to mean "this package wherever it sits" (`**.services.**` matches `services`, `conduit.services.user`, not `myservices.x`); `archy contracts` cannot derive import-linter contracts from such a layer, so it refuses with a message when a `forbid` rule uses one. Modules must belong to at most one layer.

**Layers that name a third-party package.** `orm: {modules: ["sqlalchemy.**"]}` is a real layer: `forbid: [{from: domain, to: orm}]` fires on a direct import, the layer counts toward `layers present` and `min_layers_present`, and `archy contracts` evaluates it. Edges into such a layer are reported as a separate "internal-to-external" count (`external_edges_governed` in the JSON and MCP coverage), apart from the internal edge ratio. Only the top-level name exists in the graph, because every external import collapses to its package, so write `sqlalchemy.**` or `sqlalchemy`; a deeper pattern such as `sqlalchemy.orm.**` (in a layer or a `required:` rule) can never match and is refused with that suggestion. An external layer can be the target of a forbid rule but not its source in `archy contracts`.

**Required reach (`required:`).** The inverse of `forbid:`. A forbid rule catches an edge that should not exist; a required rule catches one that should exist and does not, which forbidding cannot express:

```yaml
required:
  - source: "app.commands.*"
    must_reach: app.core.database.model_registry
    reason: standalone entrypoints need the full mapper registry
```

Every module matching `source` must **transitively** reach `must_reach`, counting the implicit package-`__init__` import Python guarantees (importing `a.b.c` runs `a/b/__init__.py` first). So one import in `app/commands/__init__.py` satisfies the rule for every command module, which is usually the correct fix -- a direct-import rule would report all of them as violations *after* that fix.

This came from a production incident: 34 command modules run standalone, each needing a SQLAlchemy model registry imported before first mapper configuration. 11 imported it, 21 crashed at runtime, and 2 passed only because they happened to reach it through unrelated imports. Those 2 are why the rule is defined over reach rather than imports.

`reason` is carried into every output surface, because "X does not reach Y" is a fact about the graph and not an explanation, and a rule nobody can justify gets deleted rather than satisfied. A rule whose patterns match nothing is reported as a violation, not passed over. Note `pkg.**` includes `pkg/__init__.py` itself; use `pkg.*` to scope the rule to submodules.

Be honest about what this does: archy cannot *derive* such a requirement (that is framework semantics, not graph structure). Someone has to know the constraint and write it down. What the rule then does is find every other module that violates it and stop the next edit from undoing the fix -- a ratchet, not a detector.

**Derived entrypoints (`source: "@entrypoints"`).** A glob covers the entrypoints its author knew about. A script added later outside it (`app/worker.py` next to `app/commands/`) is not governed, and that is exactly the module most likely to miss the bootstrap import. `@entrypoints` binds the modules archy derives as runnable instead:

```yaml
required:
  - source: "@entrypoints"
    within: "app.**"          # optional: keep only entrypoints matching this
    must_reach: app.core.database.model_registry
    reason: standalone entrypoints need the full mapper registry
```

An entrypoint is a module with a top-level `if __name__ == "__main__":` guard (parenthesized or `and`-combined forms count), a `__main__.py`, or a target of `[project.scripts]`, `[project.gui-scripts]` or `[tool.poetry.scripts]`. Script targets are read from every `pyproject.toml` between a scanned module and the repository root (the nearest directory holding `.git`, `.hg`, `.jj`, `.svn` or `.sl`; with none, nothing above the scanned directory is read), so `archy check src` sees what the project root declares and each monorepo sub-project contributes its own. Each violation says which of these made the module an entrypoint. Derivation finds every runnable file, guarded test modules and one-off scripts included, so most rules want `within:` to scope it to the part of the tree that carries the obligation; `within` is rejected on any other `source`, where editing the pattern does the same job.

A rule that derives nothing is reported as a violation. So is a `pyproject.toml` that cannot be parsed, since dropping its script targets would let the rule pass over the modules they name. A script target that matches no scanned module (an `exclude:`d directory, a re-exported third-party tool) is skipped; under a namespace package without `__init__.py`, `acme.tool.cli` is matched to the `tool.cli` archy scanned. Not read: `setup.py` and `setup.cfg` `console_scripts`, and `.py` files that sit outside every package, which have no module name in archy's graph (test files are the exception: they are named from the scan root, so `affected` can see them).

**Excluding directories.** archy skips two kinds of directory by name.

*Always*, whatever they hold: `.git`, `__pycache__`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`, `.tox`, `.eggs`, `.venv`, `node_modules`.

Other directories whose names start with a dot (`.claude/worktrees/`, `.nox`, `.github`) are skipped by default. An explicit `roots: [.github/actions]` keeps that root scanned and watched, while hidden siblings and hidden directories below it remain skipped. Only directories below the scanned one count, so running archy inside `.claude/worktrees/feat` scans that worktree. Hard skips and explicit `exclude:` names still apply to declared roots.

*Only when the directory is not a package* (no `__init__.py`): `build`, `dist`, `venv`, `site-packages`. Build output has no `__init__.py` at its top level (setuptools writes `build/lib/pkg/`), so this keeps artifacts out, while a first-party package that happens to be called `build` (pip keeps one at `src/pip/_internal/operations/build/`) is scanned instead of vanishing. Before #518 those four names were dropped unconditionally, which made `archy impact` report zero dependents for code that has them.

A directory the scan would read but cannot list is named, not skipped in silence: every command warns on stderr, and `check`, `cycles`, `score`, `diff`, `impact`, `health` and the `conventions --module` view carry it as `unreadable_dirs` in JSON and over MCP. Gates still run on what was read, so a pass beside that list does not cover those directories.

A file that does not parse cleanly (a half-written edit, say) is named the same way: every command that parses the project warns on stderr, and `check`, `cycles`, `score`, `diff`, `impact` and `affected` carry it as `unparsed_files` in JSON and over MCP. The parser recovers what it can, so edges from that file may be missing; no verdict or exit code changes. Python 3.15 `lazy import` is still reported this way ([#526](https://github.com/hslee16/archy/issues/526)).

Add an optional `exclude:` list of directory basenames for anything else (codegen output, vendored code) to skip. Each name is matched anywhere in the project tree:

```yaml
exclude:
  - baml_client
  - generated
```

A name you exclude yourself is an explicit choice and is skipped unconditionally, whether or not the directory is a package.

`exclude:` applies to every analysis (`graph`, `cycles`, `score`, `check`) and the equivalent MCP tools, and the `archy mcp` watcher uses the same predicate as a cold scan, so the two cannot disagree about what is in the project.

**Scan-size guard (`max_modules:`).** archy refuses to *start* a scan of a tree with more modules than a ceiling, so a stray vendored, cache, or generated directory that the named `exclude:` skips do not cover cannot silently wedge a scan for minutes. The default (10,000) sits well above the largest real projects; a scan that trips it stops with a message pointing at `exclude:` / a narrower path. `conventions` (including `--module` and `--emit-headers`), `brief`, and their MCP tools apply this ceiling before parsing too. Override or disable it:

```yaml
max_modules: 25000   # raise the ceiling for a genuinely large monorepo
# max_modules: 0     # disable the guard entirely
```

**Smell thresholds (`health:`).** `archy health`, `snapshot` and `diff` flag the five smells at CodeScene's Python thresholds. A `health:` block changes them, per smell and project-wide: `threshold` is the smallest value flagged, and `enabled: false` switches the smell off. There are no weights. A raised threshold or a switched-off smell is never silent: `archy health` lists it as `loosened:` (and `loosened` in JSON and MCP) with the default it replaces. A lowered threshold flags more and is not a loosening. A smell name that matches none is refused with the nearest names. A baseline taken under other thresholds is not compared: `diff` gives no smell verdict, names each smell set differently, and says to re-take the snapshot.

```yaml
health:
  smells:
    "Large Method": {threshold: 100}          # flagged from 100 code lines, not 70
    "Complex Conditional": {enabled: false}   # off; reported as loosened
  paths:                                      # limits for some files, first matching glob wins
    "tests/**":
      smells:
        "Excess Number of Function Arguments": {threshold: 9}
```

A `paths:` section starts from the project-wide limits and changes only what it names (`enabled: true` switches a smell back on). Globs are relative to the scanned directory, use `*`, `**` and `?`, and a glob that matches no Python file is refused, since a section that cannot apply looks exactly like one that works. Each loosened rule in a section is listed with its glob (`tests/**: Large Method: ...`). Changing any limit or section after a `snapshot` makes `diff` refuse the smell comparison and name the section.

**Namespace packages (`roots:`).** archy discovers packages by walking `__init__.py` files. PEP 420 namespace packages (no `__init__.py`) are invisible by default. Declare them as roots so descendants get qualified names:

```yaml
roots:
  - app           # `app/main.py` becomes `app.main`
  - src/service   # `src/service/db.py` becomes `service.db`
```

A root names the package directory itself, not the directory that contains it: `src/service` makes `service.db`, while `src` would name `src.service.db`. This is the opposite of how `PYTHONPATH` entries work.

In a uv workspace several distributions contribute to one namespace, so every directory that is named like the import needs a root, and the parent `src` directories are the wrong answer:

```yaml
roots: [packages/core/src]   # wrong: modules become `src.acme.core.*`, silently
roots:                       # right: modules become `acme.core.*` and `acme.web.*`
  - packages/core/src/acme
  - packages/web/src/acme
```

When a scanned module imports a top-level name that is a directory with no `__init__.py` holding scanned packages, `cycles`, `score` and `check` (text, JSON and the MCP tools) print a warning naming the directories to set. Without it, a cycle between `acme.core` and `acme.web` is invisible and the result reads as clean. It is a warning, not a failure, and archy does not guess the roots for you.

Without `roots:`, a project like `app/libs/db.py` (no `app/__init__.py`) is either skipped entirely or shows up as a top-level `libs.db`, which makes layer rules like `app.libs.**` match nothing.

**Layer presence (`min_layers_present:`).** Forbidding edges *between* layers says nothing about whether the layers exist. A codebase whose layers have disappeared satisfies every `forbid` rule by having no cross-layer edges at all. Set a floor on how many must exist:

```yaml
min_layers_present: 3   # at least 3 of the declared layers must contain a module
```

Empty declared layers are reported either way, because every rule naming one is dead:

```console
#   layers present: 2 of 4 declared; empty: repositories, models
#   FAIL: 2 layer(s) present, min_layers_present is 3
```

**What "present" means, and what it misses.** A layer is present when at least one module matches it, and an empty package `__init__.py` is a module (a directory with no Python file in it is not). So if the code moves into one file and each layer keeps its `__init__.py`, the floor still passes. Coverage shows it only when the code has moved outside every layer: `0 of N internal edges`, with the note that no `forbid` rule can fire. If it collapsed into one of the layers instead, coverage can still read 100%, and neither signal catches it. A layer that matches an external package is present when something imports that package.

Unset by default, so existing configs keep their exit codes. The shape is taken from the Constraint Decay paper ([arxiv:2605.06445](https://arxiv.org/abs/2605.06445)), whose architecture verifier pairs a dependency-direction rule with exactly this presence floor ("at least 3 of the 4 canonical layers present as distinct directories"). `bench/fixtures/conduit_clean/` reproduces its three cases.

**It is a backstop, not the main event, and the measurement says so.** Across 50 agent-generated backends, every single one produced all four layer directories: this check never fired once, while the direction check caught every failure. Keep it for layers that lose their last module, but if you are deciding where to spend effort in a config, spend it on `forbid` rules.

**Discovery.** `archy check` walks PATH upward to find `archy.yaml` unless `--config` is given. Exits 1 on violation.

**Coverage.** Every `check` reports how much of your code the rules actually reach, on a pass as well as a failure. The example is archy's own config before every module was layered (#686); every module but the root package is layered now:

```console
$ archy check .
# No layer violations (config: /path/to/archy/archy.yaml).
#   layer coverage: 10 of 48 modules (21%), 20 of 136 internal edges (15%); 38 module(s) match no layer (`archy check --show-unlayered`)
#   116 scanned module(s) sit outside every declared root package and are not counted above
#   6 forbid rules declared, but this check governs too little of the graph to verify them.
#   `archy check --contracts` evaluates them transitively via import-linter, which sees paths a direct-edge check cannot.
```

That line exists because **a rule set that cannot fire is indistinguishable from a clean codebase**: without it, a config governing 14% of your import edges prints the same "No layer violations" as one governing all of them. The edge percentage is the one to watch, since a config can put most modules in layers while ruling almost none of the edges between them. Coverage is scoped to the root packages your patterns name (every module is counted if a layer uses a floating `**.` pattern), so scripts and benchmarks sitting beside your package are counted separately rather than dragging the number down. `--show-unlayered` lists the modules no layer matches.

The `forbid rules declared` line is a handoff, not a warning: when the direct pass cannot reach enough of the graph to verify a declared `forbid` rule, `check` names the flag that can instead of reporting a pass it did not earn.

When the reach is degenerate, the verdict says so instead of leaving it to the next line. A config whose patterns are bare qualnames, so they match one module each and none of the code beneath it, looks like this (exit code unchanged):

```console
$ archy check .
# No layer violations, but this config governs 0 of 1 internal edges (0%), so no forbid rule can fire (config: /path/to/project/archy.yaml).
#   layer coverage: 2 of 5 modules (40%), 0 of 1 internal edges (0%); 3 module(s) match no layer (`archy check --show-unlayered`)
#   layer 'domain' matches myapp.domain exactly; 1 descendant module is unlayered (myapp.domain.models). Did you mean "myapp.domain.**"?
#   layer 'web' matches myapp.web exactly; 1 descendant module is unlayered (myapp.web.views). Did you mean "myapp.web.**"?
#   1 forbid rule declared, but this check governs too little of the graph to verify them.
#   `archy check --contracts` evaluates them transitively via import-linter, which sees paths a direct-edge check cannot.
```

If no module in the tree falls under any root the config names, the verdict says that no rule can fire.

A config with layers but no `forbid` or `required` rules, no enabled SDP check and no
`min_layers_present` reports "no rule is declared, so no rule here can fire", even
with full layer coverage. The CLI headline, JSON `transitive_unverified_reason`
and MCP check payload carry this qualification; the exit code stays 0.

The numbers above are archy's own, and they are not flattering. They are printed here because the alternative is not knowing.

archy enforces its own architecture this way; see [`archy.yaml`](archy.yaml) at the repo root and the `archy check .` step in `.github/workflows/ci.yml`.

**Stability check (`sdp:`).** Optionally enable Robert Martin's Stable Dependencies Principle: a module should not import one that is *less stable* than itself. Stability is `I = Ce / (Ce + Ca)` where `Ce` is outgoing internal imports and `Ca` is incoming, so `I = 0` means "depended on, depends on nothing" (most stable) and `I = 1` means "depends on lots, nothing depends on this" (least stable).

```yaml
sdp:
  enabled: true
  tolerance: 0.0   # ignore violations within this I gap; default 0
  mode: error      # 'error' fails the gate (default); 'warn' reports but exits 0
```

When enabled, `archy check` flags every internal import edge whose target's `I` strictly exceeds the source's (plus tolerance). Per-module `I` is also surfaced in `archy graph --format json` whether or not `sdp:` is enabled, so you can audit before turning enforcement on.

**Gradual adoption.** Existing codebases will often have SDP violations on day one. Set `mode: warn` to report violations in the output (and `archy_check`'s `sdp_violations` payload) without failing the gate, then flip to `mode: error` once the count is at zero. Layer-rule violations always fail the gate regardless of `sdp.mode`.

## Development

```bash
uv sync                    # install runtime + dev deps from uv.lock
uv run ruff check          # lint
uv run ruff format         # format
uv run ty check            # type check
uv run pytest              # tests
```

One pytest case (`test_pagerank_matches_networkx_when_available`) compares archy's hand-rolled `_pagerank` against `nx.pagerank`, which needs numpy/scipy. The dependency is intentionally not in the default install (archy stays scientific-stack free); to run that test locally, sync the optional `parity` group:

```bash
uv sync --group parity     # pulls in numpy + scipy for the parity test
uv run pytest              # the test now runs instead of being skipped
```

## Roadmap

**This roadmap is closed. Nothing below is planned**, and the project being active again does not revive it: current work is the loop described in the status note at the top of this page, not this list. [`docs/ROADMAP.md`](docs/ROADMAP.md) and [`docs/FUTURE.md`](docs/FUTURE.md) carry the same closure and the reasoning behind it.

Both phases of the index-and-install work shipped (Phase 1 install-DX in v0.25.0 / v0.26.0, Phase 2 persistent index + watcher in v0.27.0). What follows is kept as a record of what was considered and why, not as a plan. Several items rest on a premise that has since been retracted, so read [`docs/WHAT_DIDNT_WORK.md`](docs/WHAT_DIDNT_WORK.md) before picking one up. Anyone is welcome to.

Considered and never started:

- **Per-module score breakdown** so an agent can ask "did my edit make *this module* worse?" rather than "did the project overall regress?". Pairs with `archy_diff`.
- **Opt-in agent hooks (`archy install --hooks`)**: register a lifecycle hook in the agent client (Claude `Stop`, Cursor `afterFileEdit`, ...) that runs the archy gate automatically after edits, so the loop fires whether or not the agent remembers to call the tools. Spec: [`docs/SPEC_INSTALL_HOOKS.md`](docs/SPEC_INSTALL_HOOKS.md).
- **Static fragility proxy** (high-instability x high-fan-in) as a git-free hotspot stand-in. Advisory, not a score axis. (Duplicate-function detection has shipped as the `archy duplicates` CLI command: a two-tier surfacer with a primary "likely duplicate" list and a demoted "same-class / boilerplate variant" list. A literature review confirmed ~50% refactorability precision is the expected ceiling for any similarity-only detector, so the semantic call is left to the agent; change-history co-change is the precision layer, shipped as `demote_independent` (#242) on the change-coupling machinery [#131](https://github.com/hslee16/archy/issues/131). Exposed on both the CLI (`archy duplicates`) and MCP (`archy_duplicates`, the 14th tool).)

The shipped history moved to [`docs/SHIPPED.md`](docs/SHIPPED.md), grouped by the part of the tool
each feature belongs to. It is a record of what was built, not evidence that any of it helped.

Empirically rejected (kept here so they don't get re-proposed): type-hint coverage in any form, `calls_per_edge` as a 6th axis, HTML output on agent-facing commands, dead-function detection, multi-language analysis. See [`docs/ROADMAP.md`](docs/ROADMAP.md#rejected-explicitly-will-not-ship) for the evidence behind each.

See [`docs/FUTURE.md`](docs/FUTURE.md) for the longer list and [`docs/LEARNINGS.md`](docs/LEARNINGS.md) for design notes.

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for style rules. Notably: no em-dash characters (U+2014) anywhere in the repo.

## Security and what archy touches

What archy reads, writes and runs on your machine, with a test behind each claim, is in [`docs/SAFETY.md`](docs/SAFETY.md).

### Reporting security issues

Please report vulnerabilities privately via the [Security tab](https://github.com/hslee16/archy/security/advisories/new), not as a public issue. See [`SECURITY.md`](SECURITY.md) for scope and response targets.

## License

MIT, see [LICENSE](LICENSE).

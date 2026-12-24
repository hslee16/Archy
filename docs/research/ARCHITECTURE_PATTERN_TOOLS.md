# Tools enforce architectures; users still choose them

Yes, many tools point coding agents toward architecture from the current code, but **none of the ones read here was shown to analyze a Python codebase and tell the agent which named architecture to move to**. Deterministic analyzers check a style the user picks, mining tools turn existing habits into rules, modernization products propose service or domain boundaries, and prompt skills let the model judge. Some academic systems apply a pattern, but the target is usually fixed before they run. No independent evaluation seen shows that any of these recommendations improves what an agent builds. For archy this changes one factual claim (ready-made style presets are not only a Java thing) and leaves the plan alone: epics [#1718](https://github.com/hslee16/archy/issues/1718) and [#1719](https://github.com/hslee16/archy/issues/1719) need no scope change, and no new ticket is warranted. These conclusions come from sampled searches as of 22 December 2026, with nothing installed or run.

## Five ways tools decide, and who makes the call

The useful question is not whether a product mentions "hexagonal" but what picks it.

| How it decides | Examples | Who chooses the pattern |
|---|---|---|
| Checks a declared or preset style | fallow, ops-codegraph-tool, Zügel, sentrux | User |
| Mines rules from current code and history | archprint, Greptile, Qodo | The existing code, with human approval |
| Derives components or domains | vFunction, SonarQube | User sets or confirms the target |
| Model reads the code under a prompt | Agent skills and rule packs | The model, or a style fixed by the skill |
| Retrieves patterns from a requirements text | Pattern-recommending MCP servers | Retrieval plus model |

The analyzers are explicit. fallow, for TypeScript and JavaScript, ships [layered, hexagonal, feature-sliced and other presets](https://github.com/fallow-rs/fallow/blob/main/crates/config/src/config/boundaries.rs) that the user selects. ops-codegraph-tool ships [hexagonal, layered, clean and onion layer lists](https://github.com/optave/ops-codegraph-tool/blob/main/src/features/boundaries.ts), and the user maps modules onto them. vFunction states that ["you determine the target architecture"](https://vfunction.com/platform/) (vendor claim). Sonar's October announcement says the agent [proposes components and allowed relationships](https://community.sonarsource.com/t/define-your-architecture-with-your-coding-agent-in-sonarqube/190754), while its published skill puts [architecture diagnosis, model design and refactoring advice out of scope](https://raw.githubusercontent.com/SonarSource/sonarqube-agent-plugins/HEAD/skills/sonar-architecture/SKILL.md).

Mining comes closest to "specific to the current state". archprint infers the dominant dependency direction and layer roles from imports and paths, then offers them as rules; it marks path-inferred layers for human review because [they "can be wrong"](https://github.com/Tommkruix/archprint). Greptile [suggests rules from a team's patterns](https://docs.greptile.com/code-review/custom-standards) for the user to approve. This ratifies what exists, erosion included. It does not propose a better target.

Prompt skills do choose. A [blueprint generator in awesome-copilot](https://github.com/github/awesome-copilot/blob/main/skills/architecture-blueprint-generator/SKILL.md) asks the model to detect Clean, Layered, Hexagonal and other styles, mainly to document them. The most careful one found, a [hexagonal skill](https://github.com/sandlada/skill-hexagonal-architecture/blob/main/SKILL.md), demands cited file paths, can answer "not viable", and names an alternative such as vertical slices or a transaction script. It has no visible adoption and rests entirely on model judgment. Servers such as [architecture-pattern-mcp](https://github.com/olk/architecture-pattern-mcp/blob/main/skills/architecture-pattern-mcp/SKILL.md) never look at the code; they score patterns against a text description.

Commercial tool-originated suggestions concern boundaries and migrations more than code design: module or service extraction in [Copilot modernization](https://raw.githubusercontent.com/microsoft/github-copilot-modernization/main/README.md) (on request, mainly Java and .NET) and a [Strangler Fig plan from AWS Transform on a Python monolith](https://blog.devops.dev/running-aws-transform-modernization-readiness-analysis-on-a-legacy-python-monolith-4dc520731391) (one third-party blog, seen only as a search excerpt). No searched vendor documented repository or strategy recommendations, and no product was seen recommending a modular monolith.

## The evidence stops before the choice

No vendor read publishes accuracy for inferred or proposed architecture, and no independent evaluation of any product's recommendations turned up. The open-source results are self-run. The most relevant is a null: archprint's author asked whether an inferred rule stops agents crossing a boundary, and [**24 pilot runs and 17 further scored control runs produced zero violations**](https://github.com/Tommkruix/agentrulebench/blob/main/WRITEUP.md), including with no rule and no guidance. It covers one repository and one boundary, so it shows that the test could not discriminate, not that rules never help.

Research systems fill one slice each. An LLM study of dependency cycles had [17 participants rate suggestions](https://link.springer.com/article/10.1007/s10664-026-10939-8): useful mainly for cycles of two or three modules, with hallucination and vague reasoning on larger ones. Developers and the model sometimes cut different edges and both cuts were judged valid. Nobody applied or tested the suggestions. A microservice partitioner reports [F1 of 93.4% against 66.2% for the bare model](https://arxiv.org/pdf/2606.29742) on ten small Java applications, with the number of services given. A serverless migrator reached [100% deployment but 66.1% end-to-end correctness](https://arxiv.org/pdf/2604.24550) on six small apps with the target fixed. A Kotlin tool infers which pattern a repository already uses with [69.8% accuracy](https://arxiv.org/pdf/2611.40417) against authors' own labels, and recommends nothing.

Across roughly 20 academic searches, no study measured how often a system picks the right pattern on a real repository, how often it pushes one onto healthy code, or whether being told a pattern from codebase analysis beats a control. That is a gap in what was found, not proof that no such study exists. A convincing one needs a no-recommendation arm, behavior tests, independent judges of fit and a counted "recommend nothing" outcome.

## One correction and two qualifications to archy's research

Archy's [architecture guidance research](https://github.com/hslee16/archy/blob/main/docs/research/ARCHITECTURE_GUIDANCE.md) says that editable example configs for named styles are untested, and that no Python tool surveyed ships one, with ArchUnit's Java support as the counterexample. The sentence was accurate about that survey but is misleading now. **ops-codegraph-tool [analyzes Python among its 34 languages](https://github.com/optave/ops-codegraph-tool) (the project's claim) and ships [four style presets](https://github.com/optave/ops-codegraph-tool/blob/main/src/features/boundaries.ts)**, and fallow ships presets for TypeScript. The presets' accuracy on Python was not tested here. The research doc should drop the "no Python tool" framing and say that presets exist, are user-selected, and have no evaluation that was found.

The correction removes novelty as an argument for presets and adds no evidence that they help. A documentation page of example configs stays a low-priority idea with the same gate: on a fixed set of plain-language greenfield requests, configs started from the example must catch more planted violations than configs the agent writes unaided, by a margin committed before any run. If it misses the margin, do not ship it.

Two other statements need narrowing. Recovering existing architecture has newer LLM results, including a [reported weighted F1 of 0.966 against 0.860 for a baseline tool](https://arxiv.org/pdf/2601.13007) on eight projects, so "recovery is weak" should not be stated flatly; recovery still does not select a target. Cycle-cut planning also already ships elsewhere, in [Zügel](https://blog.hello2morrow.com/2026/07/sonargraph-mcp-2/), which checks a proposed dependency before it is written (vendor claim, no accuracy published).

## Keep both epics, file nothing new

#1718 asks for names on import edges, the longest chain with the cut that shortens it, and importers by name, under the rule that no pattern is inferred from the graph. #1719 asks for simulating moved definitions and explaining unchanged axes. Nothing found undercuts either. The closest products leave the target to the user, which matches "the agent proposes, archy checks". The graph-only detector archy studied itself returned a [no-go](https://github.com/hslee16/archy/blob/main/docs/research/PATTERN_DETECTION_EMPIRICS.md), and nothing here supplies the validated selection rule that would reopen it.

The existing pre-registered checks still fit: an independent `ast` match for edge names ([#1720](https://github.com/hslee16/archy/issues/1720)), every reported cut lowering depth as stated ([#1721](https://github.com/hslee16/archy/issues/1721)), beating `grep` at finding broken importers ([#1722](https://github.com/hslee16/archy/issues/1722)), and simulated results matching real moves ([#1723](https://github.com/hslee16/archy/issues/1723), [#1550](https://github.com/hslee16/archy/issues/1550)). The cycle study adds a caution for cut nomination ([#1192](https://github.com/hslee16/archy/issues/1192)): because two different cuts can both be valid, scoring against one historical choice will understate precision, so report the facts and treat a nomination as one option.

Three tempting additions do not earn a ticket. A "closest style and distance" report has no validated way to choose the style. Mining current direction into ratchet rules copies current habits and has no measured benefit. A fit verdict in the skill text would be model judgment dressed as a tool result. Revisit the first only if someone shows a selection method that beats a short declared contract on real Python repositories, with a measured false-recommendation rate on code that needs no change.

## Conclusion

The open space is real but narrow: analyze the dependency graph, then recommend or reject a target with evidence. Empty space is not demand, and it is empty partly because the judgment depends on things a graph does not hold, such as which parts will change. The tools that look most confident about naming patterns are the ones with the least mechanism behind the name.

Archy's distinct position is therefore not a longer pattern catalogue. It is being the part of the loop that can be proved right: say what crosses a boundary, predict what a proposed move does, and compare the prediction with the real tree. Whether agents design better with those facts is still unmeasured, and no claim should say otherwise.

## Verdict: what to build

**Named-pattern advice: do not build it.** Neither survey found a tool that reads a codebase and recommends a named style with evidence (sampled searches, so this is not proof none exists), no controlled test shows that naming a pattern helps an agent, and detecting patterns from the import graph was already rejected (#288).

**Facts and design testing: build, in stages.** The case for them is one session of work on archy's own code, and nothing yet shows they improve agent outcomes.

| When | Ticket | What |
|---|---|---|
| Now | #1717 | A change that rounds to zero is listed as a regression |
| Now | #1720 | Imported names on each import edge |
| Now | #1721 | The longest chain and what would shorten it |
| Then | #1724 | `simulate` says why an axis did not move |
| Only if the above get used | #1722, #1723, #1550 | Importers by name, simulating moves |


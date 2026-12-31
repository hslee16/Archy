# My tool prevents a problem that happens on 0.66% of commits. I measured it.

Here is everything I learned on the way there, including two nulls, one
retracted premise, and the part where the tool turned out to be blind to its own
blind spot.

archy is a static analysis tool for Python. It builds a module dependency
graph, holds the layer rules you declare, and reports when an edit breaks them.
I built it because I kept watching coding agents produce changes that passed
review and rotted the import graph underneath, where every individual diff
looked fine and six weeks later the cycle count had doubled.

The premise was plausible enough that a lot of tools are built on it: if you
give an agent structural feedback, its output gets structurally better, and
probably cheaper too.

I ran two controlled experiments on the *cheaper* half of that premise. Both
came back null. Then I ran the experiment that tests the actual premise, and
then a study asking whether the problem exists at all.

**The headline, up front.** Across three measurements with different subjects and
different outcome definitions, the event archy exists to catch shows up at
roughly half a percent of commits, for humans and agents alike:

| measurement | subject | rate |
| --- | --- | --- |
| Q1a, 1,072 human commits | cycles introduced | **0.5%** per commit |
| 25 live agent runs | cycles or declared-layer violations | **0%** (95% upper bound 12%) |
| 151 commit pairs, projects that declare an architecture | contract violations | **0.66%** per commit |

The problem is **real** and I have now watched it happen in the wild. It is also
**much rarer than the pitch I built the tool on**, which was that agents rot the
import graph underneath you. I no longer claim that, and this write-up is where
I retract it.

Every figure below is quoted from a document or a committed result ledger, and
where a document corrected itself, I say so.

Every figure below is quoted from a document in
[`docs/research/`](research/) that was adversarially reviewed before
publication. Where a document corrected itself, I say so.

## Experiment 1: does refactoring for cleanliness reduce an agent's footprint?

A 2026 SonarSource paper ran a controlled minimal-pair study on code
cleanliness and coding agents. It reported **no pass-rate gain** (-0.9 pp across the
dataset, untested for significance; +0.1 pp on the hotspot track, -2.6 pp on the
multi-module track), but the agent's *footprint* shrank on the clean side: input
tokens -7.1%, output
-8.5%, reasoning -11.1%, and file revisitation **-34%**, the largest effect,
concentrated on multi-module tasks. So cleanliness moved cost, and nothing showed it moving capability.

That is a claim about the effect of cleanliness in general. My question was
narrower and more self-interested: **if you apply archy's own top
recommendation to a real repo, does the agent's footprint move?**

Design: take archy's #1 `what-to-refactor-next` target on Flask, author a
behavior-preserving decomposition, then run the same task against both variants
in interleaved pairs, with a gate that fails the run if the repo's pre-existing
test suite regresses.

**Result at N=10 pairs, 11 metrics tested:**

| metric | median delta | split | sign p |
|---|---|---|---|
| `file_revisitations` (pre-registered primary) | **-1.0** | 5/5 | **1.000** |
| `footprint_tokens` | **+4,213** | 4/6 | 0.754 |
| `pre_edit_reads` | -3.0 | 7/10 | 0.344 |

The pre-registered primary is dead flat. Not "slightly positive," not
"trending." A 5/5 split at p=1.000.

The token headline leaned the *wrong* way, and I want to be careful about how
that is stated, because overclaiming a negative result is still overclaiming.
**+4,213 tokens is not evidence that archy made the agent worse.** At p=0.754
with per-pair deltas running from -28,565 to +27,125, that median sits well
inside the noise. The honest reading is: no detectable effect, and what signal
there was pointed the wrong way.

Zero test regressions across the run.

## Experiment 2: does an archy brief reduce exploratory reads before the first edit?

The second attempt targeted a different mechanism. If an agent's bill is driven
by reads rather than edits, maybe archy's value is *substitution*: inject a
structural brief up front, and the agent does less flailing to find the
relevant files.

Design: inject a 581-token archy brief into the prompt, measure
reads-before-first-edit against an unbriefed control on the same task.

**At N=10 this looked like a result**: `pre_edit_reads` median 13.0 to 8.5, a
delta of -3.5, 8 of 10 pairs, p=0.109. Promising. Underpowered, but promising.

**At N=22 it regressed to null**: median **-2.0**, 14/8, sign **p=0.286**.

That is the part worth sitting with. The effect did not fail to reach
significance for want of power; **it moved back toward zero as data
accumulated**, which is what an underpowered false positive does.

A secondary metric, `num_turns`, was nominally lower (-5, p=0.041), and it does
not survive multiple-comparison correction across the 5 metrics tested. It is
also not a read count, so relabeling it as read reduction would be a second
error on top of the first.

The most informative number was the one that didn't move at all: the paired
median delta on `pre_edit_distinct_files` was **exactly 0.0** (9/6/7,
p=0.607). The agent found the roughly 3-file spine on its own, briefed or not. There was no headroom for
any brief on a task that grep-able. That reframes the whole question: the path
to an effect here is a harder *setting*, not a better *brief*.

I shipped no feature *on this result*. The N=10 hint would have been enough to ship one.

**Postscript (v0.46).** `archy brief` did later ship ([#421](https://github.com/hslee16/archy/issues/421)), on the prior that a *local*
model, paying a far steeper decode price, has headroom this experiment could not see.
Being precise about what that is and is not: it is a **judgment call taken ahead of the
measurement**, not a measurement. The frontier-model read-substitution effect tested
here is still null, and the feature claims nothing about it. The nearest local-model
comparison that has actually run went the *other* way (seeding archy's own docs before
the task: the unseeded control scored highest and the seeded cell spent ~7% more
tokens, at n=1 per arm, which is too thin to conclude either direction). The arm that
would settle it is scheduled and unreported. If it comes back null, the honest outcome
is a third null and a feature that has to justify itself some other way. Recording that
in advance is the point of this file.

## What generalizes

The nulls are specific to archy. These four lessons are not.

**1. Repo-level separation is not evidence. Always check which items got
flagged.**

In a separate study, I tested whether architectural patterns (hexagonal,
Repository, Service Layer) could be inferred from a dependency graph. Two
positional detectors separated the corpora *perfectly*: 0/8 false positives on
repos where the pattern was present, 3/3 correct on controls where it was
absent.

Had the bench stopped at repo-level verdicts, that would have shipped.

Scoring *which modules* each detector flagged gave domain-identification
precision on the three controls of **0.00, 0.33, 0.00**. The flagged modules
were CLI entrypoints, a translation adapter, and an exception module. Every one
an adapter, and adapters are supposed to import infrastructure. **The detector
produced the right repo-level answer from modules that had nothing to do with
the property being checked.**

**2. A tautological metric flags nothing and looks clean doing it.**

A fourth detector in that study defined "domain module" as one importing
nothing external, then checked whether domain modules import external packages.
It returned zero violations across all 40 repos. Not because the codebases were
clean, but because the definition made the violation impossible to express.
Zero findings reads like a passing grade. It was a question defined out of
existence.

**3. Check the denominator before you repeat the percentage.**

I surveyed the token-reduction claims in the agent tooling space and sorted
them by mechanism rather than by size. The famous numbers mostly do not survive
their own baselines:

- **"99.9% fewer input tokens"**: measured against 2,500+ API endpoints exposed
  as individual MCP tools, estimated at 1.17M tokens. That baseline exceeds
  every production context window. The "before" case is impossible, not merely
  bad.
- **"98.7% saving"**: a single illustrative figure in an engineering blog post.
  No task set, no N, no model named.
- **"typically 95%+ on code-reading tasks"**: the raw column is *reading the
  entire repository*, which is not what an agent does. The one third-party A/B
  that source cites reports 15-25%.

The one rigorous entry (Hrubec & Cito, arXiv 2606.01326, SWE-bench Verified,
independent re-implementation) is also the only one that reports what the
reduction *costs*: **42% fewer input tokens for a 12-point drop in resolution
rate**, at maximum compression. Its own ablation gives a gentler -22% for -3pp.

There is also a pricing confound almost nobody adjusts for. Under prompt
caching, cache hits bill at 0.1x, so a token count quoted at uncached list
price overstates the real cost saving of a repeated prefix by roughly **3-6x**
over a realistic session (1.5x at N=2, 4.65x at N=10, 6.35x at N=20).

**4. After a correction pass, re-verify the corrections.**

That survey went through adversarial review and came back with 16 findings. The
NO-GO verdict survived unchanged. A lot of its supporting claims did not.

The two I find hardest to look at:

- I had cited a specific N for a vendor's benchmark. **That number appears
  nowhere in the source.** It came from a search summary I failed to check
  before repeating. In a document whose entire thesis is "check the
  denominator."
- I quoted the "42% for -12pp" figure as the representative tradeoff. It is the
  *maximum-compression corner* of that paper. Quoting only the worst point,
  while elsewhere in the same file indicting other vendors for "up to"
  framing, was me doing the exact thing I was criticizing.

A later pass over those corrections found more errors *in the corrections
themselves*, including a fabricated figure introduced while fixing a
fabrication. The full log is in the document, kept visible rather than folded
in silently, because a survey about checking denominators has to show its own.

## Experiment 3: do agents actually break the architecture?

Both nulls above are about *efficiency*: does archy make an agent cheaper or
less exploratory. That was never the point of the tool. archy exists to catch an
agent breaking the architecture, and for a long time this section said I had not
measured whether it does. **I have now.**

**Setup.** 25 live agent runs (`claude-sonnet-5`, no archy in the loop) on the 25
structurally riskiest tasks in SWE-bench, selected by a filter written before any
run. Six repositories, each given a hand-authored layer config derived from that
project's own documented conventions and validated to be silent on pristine code.
Outcome, fixed in advance: a newly introduced import cycle, or a violation of a
declared layer rule.

**Result: 0 of 25.** All 25 measurable, nothing dropped. The agents were not
idling: 332 files changed, median 12 per run, median 64 turns.

**What I pre-registered, and why it matters.** Before spending anything, I wrote
two thresholds into the repository: at `p_B >= 25%` the A/B is powered and I
proceed; at `p_B <= 10%` **the corpus is wrong, not the tool**. That second
branch is the kind of claim a motivated author invents after seeing a null, so I
committed it first, along with the measurement that justifies it: **430 of
SWE-bench Verified's 500 gold patches touch exactly one `.py` file.** A corpus of
single-file bug fixes cannot exhibit multi-file structural damage.

I also wrote down the constraint that keeps that honest: **"the corpus was wrong"
is playable once.** The successor corpus is pre-registered the same way, and if
it returns ~0 as well, that counts against the thesis rather than against the
corpus. Otherwise this becomes a search for a dataset where my tool wins.

**A confound I missed, and a reader caught.** Every one of those 25 runs edited a
*mature, human-architected* codebase: django, sympy, matplotlib. Those repos have
decades of accumulated structure, and an agent editing them copies idiom that
already exists in the files it reads. **The corpus supplied the architecture.**
So 0 of 25 is consistent with "agents inherit human architecture", which is a
different and much weaker claim than "agents do not damage architecture". The
regime that would actually test it is code largely written by agents, which is
now measurable in the wild and which I have not done.

**One number I could have reported and did not.** A score regression fired on 12
of 25 runs. "archy detects degradation in 48% of agent edits" was available from
this data. Every one of those deltas was inside the 0.005 noise floor established
by the human baseline, the largest drop being 0.004, the median exactly 0.0. It
was noise, the outcome definition excluded it in advance, and reporting it would
have been theater.

## Study 4: does the problem happen at all, to anyone?

The agent result raised a harder question than it answered. If humans introduce a
cycle on 0.5% of commits and agents did it zero times in 25, maybe the event is
rare for everyone, and the tool addresses something that barely occurs.

So I stopped measuring agents and measured the phenomenon. There are projects
that already declare an architecture and check it in CI, using `import-linter`.
Their contracts are written by their own developers, in their own words. **I
authored nothing**, which fixes the largest bias in the previous experiment,
where I wrote the rules I then measured against.

**Result: 1 of 151 commit pairs, 0.66%**, across 14 repositories. The one
violation is real and specific:

```
AndreasHeine/i3x2ua  "Application must not depend on bootstrap"
```

A developer wrote a clean-architecture rule and a later commit broke it. That is
the first time in this whole line of work that I have observed the target event
in the wild instead of constructing it, and it settles that the previous zero was
not evidence of nonexistence.

**The finding I was not looking for, which is the one that changed the roadmap.**
Zero commits in the entire sample *fixed* a standing violation, while several sat
on one: 2 of 14 repositories carry contracts that are broken and stay broken
across commits. Detection did not help those projects, because they already knew.
The interesting failure is not the moment of violation. It is **living with the
violation**.

**How thin the category is.** GitHub code search returns roughly 1,590 hits for
import-linter configuration. Of 40 repositories I sampled from it, **9 declare no
such architecture at all** (they matched a doc, a lockfile, or a deleted config).
Most of the rest had too little history to yield a rate. **14 survived**, only two
of them well known. Declaring an architecture and enforcing it in CI is a rare
practice, and that bears on whether this category has users, not just whether it
has a problem.

**Limits I am not going to bury.** 107 of 258 sampled pairs (41%) could not be
evaluated at all, clustered by repository, mostly because historical configs do
not load under a current import-linter. Those were dropped, never counted as
clean. And 1 of 151 has a 95% confidence interval running from roughly 0.02% to
3.7%: this distinguishes "rare" from "common" and not much else.

## The tool was blind to its own blind spot

While building the study above, I pointed `import-linter` at archy itself and it
reported a broken contract:

```
graph layer must not reach policy/cli layers
archy.diff is not allowed to import archy.layers
```

`archy check` on the same tree reported **"No layer violations"** and exited 0.

Not a matching bug. A coverage one: **33 of archy's 76 modules match no declared
layer at all.** Its own architecture governs 43 modules and says nothing about the
rest, and there is no output anywhere that would tell you that. I had two config
files, one claiming to mirror the other, quietly disagreeing about which modules
belong to which layer, and a real violation sitting on the main branch.

This is the same failure I had just found in my own benchmark configs, where
pattern globs matched one empty `__init__.py` instead of a 338-module package and
**every rule in two shipped configs was dead**. I fixed it there with a canary:
add a deliberately violating import, assert the check fails. Users will never do
that.

**A rule set that cannot fire is indistinguishable from a clean codebase**, and a
tool whose entire differentiator is holding the structure you declared should be
able to tell you how much of your code its rules actually reach. Mine could not.

## What I am retracting, and what I am changing

**Retracted: the premise in the second paragraph of this document.** "Agents
produce changes that pass review and rot the import graph underneath" is the
belief I built archy on, and I no longer have evidence for it. Twenty-five agent
runs produced zero structural regressions, and the honest bound is under 12%
rather than zero. If I ever write that sentence again it needs a citation I do
not currently have.

**Retracted: the framing that this is an agent problem.** Humans introduce cycles
on 0.5% of commits and break their own declared contracts on 0.66%. Whatever this
is, it is not something coding agents do to you.

**Not retracted: that the problem is real.** I watched a developer's own
architecture rule get broken by a later commit. Rare is not zero, and a rare
event can still be worth catching. But I cannot argue that from rarity alone: I
would need the cost of one occurrence, and **nobody has measured that, including
me.** Until someone does, "rare but expensive" is a hypothesis, not a defence.

**What changes.** Two findings above point somewhere different from where I was
aiming, and both arrived unbidden:

1. **Nobody fixed a standing violation.** Zero, out of 151 commit pairs, while
   2 of 14 repositories sat on broken contracts across commits. The moment of
   violation is rare and already visible in CI. *Living with* the violation is
   neither.
2. **My own rules governed 43 of 76 modules and I did not know.** Silent
   under-coverage is invisible by construction, and it is invisible in every tool
   in this category, not just mine.

Those are the same shape: **the failure is not that a rule fires and you miss it.
The failure is that the rule stopped meaning anything and nothing told you.** So
that is what I built next, and then I measured whether it was true.

## Study 5: the replacement claim is also false

The pivot above deserved the same treatment as the premise it replaced, so I
pre-registered four thresholds that would kill it and ran it over the same
corpus: 11 repositories, 107 evaluable samples of their own contracts across
their own history.

**All four came back null or untestable.**

| signal | pre-registered null | observed |
| --- | --- | --- |
| standing violations | dies if the median clears in <= 2 commits | 1 sample pair, in 1 of 11 repos |
| rule relaxation | dies below 5% of resolutions | no violations resolved at all: untestable |
| dead rules | dies if >80% of rules still govern existing modules | 89% do |
| coverage erosion | dies if the slope is >= 0 | 10 of 11 repos flat or **rising** |

The intuition was that configs get written once and silently outgrown. These
projects do the opposite: their rules govern *more* of their code over time.

Decay is real and rare, like everything else here. Two of eleven repositories
genuinely name modules that no longer exist (`brain_go_brrr.data`, `.tasks`,
`.training`, `.core`; `secondsign.audit`), and one deleted five of its six
contracts outright. That is a true thing a tool can report. It is not a product
thesis.

**The part worth keeping is how nearly this went the other way.** The first run
said 57% of samples carried dead rules, which would have vindicated the pivot
completely. It was wrong. Six measurement artifacts sat between me and that
number: root packages inflating coverage to a trivial 100%, a Layers contract's
`a : b : c` sibling syntax parsed as one nonexistent module, `pkg.*` wildcards
never matching, container-relative layer names matched absolutely, `src/`-layout
packages never discovered at all, and external dependencies like `flask` counted
as missing internal modules. Removing them took the signal from 63 to 40 to 12
of ~107 samples.

**Every single artifact pointed toward the answer I wanted.** That is not a
coincidence, it is what motivated measurement looks like from the inside, and
the only defence I had was writing the kill thresholds down before running and
refusing to reinterpret them afterwards.

So: three claims, three nulls. The problem archy addresses is real, rare, and
rare in every direction I have looked at it. I am not going to keep looking for
the direction where it is common.

## Study 6: the first thing that worked, and why it changes less than it sounds

Everything above is a null. This one is not, and it belongs here anyway because
the reason it is small is the same reason the others were null.

The Constraint Decay paper's stated open question was whether *dynamic
course-correction* during generation would help, since its agents "received
static prompts describing the architecture but no dynamic course-correction on
violations." Nobody had measured it. #369 did: 25 greenfield Conduit backends
per arm, `claude-sonnet-5`, FastAPI, the paper's own architectural constraint,
its own two-part verifier, thresholds fixed in advance.

**A checker in the loop moved structural compliance from 88.0% to 100.0%, at a
behavioral cost of -0.3 pp.** Full write-up: [`bench/greenfield_results.md`].

Three things about that number.

**The win condition was unreachable, and that is my error.** The pre-registered
WIN threshold was +25 pp, set from a plausible unaided rate near 40% inferred
from the paper. The real unaided rate was 88%, which caps the maximum possible
delta at +12. The pre-registered reading is EXPAND and it stands unrevised, but
it reads EXPAND because of the design, not because the effect is ambiguous. A
five-run pilot would have shown 88% for about an hour of agent time, before the
thresholds were frozen. **"Validate the measurement before spending agent time"
applies to the design parameters, not just the harness.**

**Headroom was the binding constraint for the fourth time.** #282 and #289 found
no efficiency benefit, #356 found 0 of 25 agent edits damaged an existing
architecture, and here 3 of 25 unaided runs got it wrong. Four studies, and each
time the limit was how rarely the problem occurs, not whether archy detects it.
The paper's own reception predicted this: its frontier models were not fully
tested, for cost reasons, so its absolute numbers are directional. On a 2026
model, the mildest architectural constraint is satisfied 88% of the time
unaided.

**The failures were more interesting than the rate.** All three had 4 of 4
layers present and the dependency direction wrong, entities reaching into data
access. Agents got the layout right and the direction wrong, and prose in a
prompt did not prevent it. Combined with the decay study's finding that standing
violations are *never resolved* (no violation in that corpus was ever fixed, and
2 of 14 repositories sat on broken contracts indefinitely), the defensible claim
is narrow and specific: a directional violation introduced at scaffolding time
is cheap to prevent and evidently never repaired later.

Whether a 12% birth-defect rate justifies a tool is a product judgment, not a
measurement, and this study does not make it.

[`bench/greenfield_results.md`]: ../bench/greenfield_results.md

## Study 7: can archy tell you a change did not reach its mirror surfaces?

The gap is real and measured. Of six agent patches on tasks naming all three of
archy's surfaces, **exactly one touched `mcp.py`**; a separate count over 25
cells found **seven that modified `layers.py` and wired nothing at all**. Every
one was pytest-green, because nothing in the suite asserts the mirror. I have
now made the same mistake myself twice in one week, in #421 and again in #426.

So [#429](https://github.com/hslee16/archy/issues/429) proposed that `archy
check` say so unasked: for a symbol the diff changed, find its callers, group
them by module, and name the caller modules the diff did not touch. The mirror
relation derived from the graph rather than declared in config.

**Pre-registered before the harness existed** ([`research/MIRROR_SURFACE_PRECISION.md`](research/MIRROR_SURFACE_PRECISION.md),
committed in `a20d22f`): precision **>= 0.70** over at least 20 firings, an
underpowered pass explicitly not a pass, and a miss means it does not ship.

**Measured over all 287 non-merge commits of archy's own history: 42 firings, 1
true positive, precision 0.024.** The threshold was missed by a factor of
thirty.

It is not the oracle's fault, which is worth saying because the oracle was
designed to be the suspect. It scores a firing true only if a later commit went
back and touched the named module for that symbol, so an omission nobody ever
fixed reads as a false positive, biasing against the feature by construction.
But the false positives are not uncorrected bugs. They look like this:

```
load_config changed in layers.py; cli.py updated, contracts.py NOT updated
LayerConfig changed in layers.py; cli.py updated, diff.py NOT updated
compute_score changed in score.py; cli.py updated, diff.py NOT updated
```

`contracts.py` calls `load_config`. It does not mirror it. Nothing about
`load_config` changing obliges any of its callers to change, and that is true of
almost every caller of almost every symbol.

**The finding, in one line: "caller" is the wrong relation.** A mirror is a
narrow thing, a set of surfaces that must all be updated when a finding kind is
added. Callers are a much wider set, and they are dominated by ordinary
consumers. The proposal conflated the two, and the graph as archy builds it
cannot tell them apart, because it records that `contracts.py` calls
`layers.load_config`, not why.

Restricting to the `cli.py` / `mcp.py` pair, the two surfaces that really are
mirrors of each other, does not rescue it: **18 firings, 1 true positive,
precision 0.056.** That subgroup was computed after the fact and is reported
because the pre-registration asked for the false positives in full, not as a
result. It is not a rescued signal, it is the same null at higher resolution.

**What this does and does not settle.** It kills the derivation #429 proposed.
It does not touch the census that motivated it: the omissions are real, they are
frequent, and pytest is green through all of them. A narrower relation, say
"symbols reached by the same renderer family that `archy conventions` already
detects as a mirrored surface", is a **different hypothesis** and would need its
own pre-registration and its own pilot. Writing that sentence is not permission
to go and fit one to this data.

Two harness bugs were caught before the number existed, both by the smoke run
that AGENTS.md requires. The first version matched symbol names as substrings
and reported 42 firings at precision 0.038, every one vocabulary collision: the
CLI commands are called `check`, `diff` and `snapshot`, so any module containing
the word "check" scored as a caller of `cli.check`. The second returned module
names without their package prefix, so no import ever matched and the detector
fired zero times on every input, which is indistinguishable from a clean
history. `bench/mirror_precision.py --canary` now asserts the resolver still
sees two known cross-surface symbols, because both bugs produced a publishable
looking number.

[`bench/mirror_precision.py`]: ../bench/mirror_precision.py

## Study 8: pushing the fact at the model costs more, twice

`conventions --emit-headers` (#428) shipped in v0.46.1 with an explicit
pre-commitment in the README: *"No claim that it helps... the result is
published either way."* This is that result.

The reasoning behind it was the strongest on this line. Over 132 agent
transcripts on a pinned tree, `read` fired in 132/132 runs with a median of 9.5
calls before the first edit, while `archy` fired in 84/132 with a median of
**zero** before it. Every archy surface is pull; the model reaches for it after
deciding. Three pushes against that corpus had already returned 0 of 89, 0 of 24
and 0 of 38. So the headers write into the one channel archy owns and the model
demonstrably reads: the file itself.

### The measurement

`archy-02` card, Qwen3.8-27B UD-Q4_K_XL, budget 1536, effort `medium`, pinned
`base_commit`, 3+3 interleaved, one blind round per arm, seven fresh no-context
judges under a frozen rubric, judges never shown cost. Cost is the
pre-registered primary.

| arm | median `eval_tokens` | ratio vs control | blind scores |
| --- | ---: | ---: | --- |
| E1, derived module headers | 116,622 | **1.26x** | 2 / 3 / 3 |
| E1 control | 92,318 | | 3 / 3 / 1 |
| E2, hand-written crux payload | 93,580 | **1.128x** | 2 / 3 / 3 |
| E2 control | 82,937 | | 3 / 3 / 3 |

**Both are null on the primary, and the point estimate is in the wrong
direction.** Not "no effect": more expensive. Correctness cannot separate the
arms, and at n=3 it never could.

E2 exists to answer the obvious objection, that module headers were simply the
wrong fact. It hand-delivers the specific insight the card turns on, through the
same channel. Same direction. **Two payloads, one channel, both more
expensive** is evidence about the channel rather than the content, which is
precisely the claim #428 rested on.

That makes **six interventions on the delivery line, none positive**, and the
count is worth spelling out rather than leaving to be inferred:

| # | intervention | result |
| ---: | --- | --- |
| 1 | `conventions` as a pull surface | 0 of 89 |
| 2 | `conventions --module` as a pull surface | 0 of 24 (see note) |
| 3 | `contracts` as a pull surface | 0 of 38 |
| 4 | a prior seeding arm on the same card set | lost to its control |
| 5 | E1, derived module headers | 1.26x, wrong direction |
| 6 | E2, hand-written crux payload | 1.128x, wrong direction |

Note on row 2: `bench/conventions_bench_results.md` attributes the 0 of 24 to the
ordinary ranked report, scored before `--module` existed (#414). Read it as a result
about the ranked report, not about `--module`, whose held-out retrievability is
unmeasured (#418, `bench/retrievability_results.md`).

### Validity, because the first attempt measured nothing

An earlier run of the same A/B was void twice over: the harness deleted its own
treatment before the agent started, and the arm's inline guard grepped a
*pooled* transcript archive, so it reported the treatment present in the control
cells too. Both bugs pointed toward believing the run had happened.

Both were fixed before the numbers above, and presence was then verified from
the model's own session record rather than the harness's intent: 15 / 19 / 23
`archy:owns` hits in the headers cells, 0 / 0 / 0 in the controls. Diff-bytes
per eval token ran 0.55-0.68 across every cell, inside the band that separates
authored work from a phantom-deletion artifact.

### A contamination finding that touches everything above

The harness never isolated `/tmp` between runs. Agents build reproduction
fixtures at hardcoded absolute paths, those persist, and later cells find the
work already done:

> *"There's already a `top/` directory in /tmp/repro (leftover from a previous
> session?)"*

Auditing every archived transcript with a tight pattern that excludes a model
describing its own edits:

| card | sessions | with cross-run evidence |
| --- | ---: | ---: |
| `archy-02` | 80 | **34 (43%)** |
| `archy-11` | 6 | 3 (50%) |
| `archy-10` | 31 | 4 (13%) |
| others | 63 | 0 |
| **total** | **181** | **42 (23%)** |

A floor, not a ceiling: it counts only cells that remarked on what they found.
It breaks the independence of repeats, so `n` was never the `n` claimed, and it
biases later cells rather than distributing randomly. It also preferentially
hands over the expensive part, building the reproduction.

**It does not rescue the null.** The direction is unfavourable: contamination
should make cells *cheaper*, and the treatment arms still came out more
expensive than their controls. Both leaks found here are now closed:
`/tmp` is quarantined per run (`TMPDIR` alone is insufficient, because the agent
writes absolute paths), and the second channel, a cell finding a symbol in its
worktree that exists only in a correct answer, has been remedied on the rig.
Results either side of those fixes should not be pooled.

### What this licenses

The feature stays. It is cheap, it is derived rather than hand-authored, and
`--check` keeps it from rotting; this repository gates itself on it because a
stale generated block is worse than none. What does not stay is any claim that
it helps a model, and the README entry at the time said so with the number attached.

The transferable finding is narrower and more useful than the feature: **on this
rig, at this size, delivering a fact to the model costs more than letting it
derive one.** That is now six results pointing one way, and a seventh
intervention on this line needs an argument for why it differs.

## Study 9: can archy spot a convention that did not propagate, cold?

[#387](https://github.com/hslee16/archy/issues/387) came from a production
incident: 34 command modules, 13 of which reached an SQLAlchemy model registry
and 21 of which did not, and the 21 crashed when run as entrypoints. Items 1 and
2 of that ticket, `required:` rules and package-`__init__` edges, shipped in
v0.43.0. They catch the bug once someone knows to write the rule. Item 4 asked
whether archy could find it *without* being told: flag any package where some
siblings reach a target and the rest do not.

**Pre-registered before the harness existed**
([`research/REACH_ASYMMETRY_PRECISION.md`](research/REACH_ASYMMETRY_PRECISION.md)):
precision >= 0.40 under a git-history oracle (a firing is true if, within a
year, a module on the missing side came to reach the target), at least twice the
propagation rate of a below-band control, and at least 30 scorable firings from
5 projects.

**Over 27 bench projects: 149 scorable firings, 32 true positives, precision
0.215.** Lift over the control was 2.91, so the signal is not zero. But a
reader acting on the list would chase four non-problems for every real one.
Without `django`, which supplied half the firings, precision was 0.257.

The false positives are not unfixed bugs. They are **role-structured
packages**: `django.db.backends.mysql` has nine siblings with nine different jobs
(`base`, `client`, `compiler`, `features` and so on), and two of them reaching
`base.features` is the design, not a gap. The incident's package was
**peer-structured**, every module an entrypoint with the same obligation, and
there a split really is an inconsistency. The import graph cannot tell a peer
package from a role package. That is the same wall Study 7 hit: the graph
records that a module reaches something, not why.

A sensor limited to packages of declared entrypoints is a different hypothesis
and would need its own pre-registration. The declared half of #387 stands.

## Study 10: would a diff-scoped "you re-implemented an existing function" finding be right?

[`archy duplicates`](CLI.md#all-commands) reports the duplication backlog of a whole tree. A
reviewer asks something narrower at change time: did this diff add a function that
already exists? Keeping only the clusters with one member in the diff's added lines and
one that already existed at base would turn the report into that check
([#548](https://github.com/hslee16/archy/issues/548)). Two earlier detectors that looked
obviously useful had missed their precision bars (Study 7 at 0.024 against 0.70, Study 9
at 0.215 against 0.40), so this one was measured before anything was built.

**Pre-registered before the harness existed**
([`research/DIFF_DUPLICATES_PRECISION.md`](research/DIFF_DUPLICATES_PRECISION.md)):
a headroom kill below 1 firing per 50 Python agent PRs or below 30 scorable firings from
10 repos; precision pass at 0.60 and kill below 0.40 under two blind labelers; and no
post-hoc subgroup rescue of a null or a kill.

**Headroom passed. Precision did not.** Over 2,000 sampled AIDev PRs, 1,049 were
measurable Python PRs and 177 of them (16.9%) produced a firing, 557 firings in 134
repos. Of 119 firings labeled blind by two models, **19 were true under the strict
reading (both labelers), 0.160, and 33 under the lenient one, 0.277**, both below the
0.40 kill line. The finding is not built.

The false firings are mostly not bugs in the detector so much as the wall Studies 7 and
9 hit: shape does not say why. The reasons the labelers gave were short functions that
clear 30 nodes, a shape repeated so widely that there is no single "existing one" to
reuse, and per-backend or per-format siblings. Near-miss (the Type-3 tier) supplied 348
of the 557 firings and was the least precise, 10 of 76. The exact tier was 4 of 10, which
is a subgroup on ten firings, reported and not counted.

Three things to hold next to the number. **No human labeled:** the second labeler was
changed from me to a second model before it ran, recorded in an addendum and
a ticket, so kappa 0.66 is model-to-model agreement and this is not human-validated. **Type-4
(semantic) redundancy, the kind the agent-PR literature measures, is not measured here**,
because this detector misses it by design. And **module-name collisions dropped 22% of
the Python PRs**, so the measured population may lean toward cleaner repositories; I did
not measure that.

Full results, including the git oracle (which could not confirm the labelers) and the
SonarQube-gate comparison, are in
[`../bench/diff_duplicates_precision_results.md`](../bench/diff_duplicates_precision_results.md).

## Study 11: would an embedding model find what the AST clone tiers miss?

Study 10 ended on what its detector misses by design: Type-4 (semantic) redundancy,
which an embedding model might see. Before building anything, an embedding model was used
as an offline oracle on agent PRs
([#587](https://github.com/hslee16/archy/issues/587)): for each new function, the most
similar function that existed at base and head, pooled with the AST tiers' pairs and
labeled blind by two models.

**Pre-registered before any embedding existed**
([`research/EMBEDDING_ORACLE_RECALL.md`](research/EMBEDDING_ORACLE_RECALL.md), four dated
addenda): one decisive model (`jina-embeddings-v2-base-code`), four sensitivity models that
cannot change the verdict, a cutoff fixed at the AST tiers' own volume before any label,
precision pass at 0.60 and kill below 0.40, a share pass at 0.30 and kill below 0.10, and
no post-hoc rescue.

**Precision kill.** Of 174 pairs the primary surfaced, **46 were true under the strict
reading (both labelers), 0.264**, interval 0.158 to 0.377, with the top under the 0.40
kill line. The AST tiers scored 0.188 on the same pool and labelers, so the embedding
model is somewhat better and still far from shippable. The only-by-B share (0.63) is not
measurable, because the 35 true units are under the pre-registered floor of 40. The four
sensitivity models scored 0.06 to 0.16 on their own arm-only pairs, which are not
comparable to the primary's number and decide nothing.

Hold next to it: **no human labeled** (two models from one vendor, kappa 0.63), the kill
is **at the AST tiers' operating point** and says nothing about a stricter cutoff,
fine-tuned models or other uses of embeddings, and byte-identical pairs are labeled true
far more often (about 0.7) than different ones (about 0.2), though there are only 12 per
generator. The embedding-evaluation run also had to be redone once after a determinism
gate fired on a halved batch; the shipped vectors are from the clean rerun.

Full results, including the departures and the arms, are in
[`../bench/embedding_oracle_recall_results.md`](../bench/embedding_oracle_recall_results.md).

## Study 12: would a project-wide "nothing imports this module" list be right?

`archy_module_view` says whether one named module is imported; nothing lists the modules
nothing imports. The proposal ([#599](https://github.com/hslee16/archy/issues/599)) was a
project-wide list, with the rule written down and the threshold fixed first: fan-in 0,
minus entry points, tests, package inits and modules a registry or config names, and
**precision below 0.80 closes it**
([`research/ORPHAN_MODULES_PRECISION.md`](research/ORPHAN_MODULES_PRECISION.md), two
amendments dated before any label).

**Precision kill.** Of 130 findings labelled across 11 projects, **30 were dead, 0.231**,
interval 0.167 to 0.310. Modules that nothing imports are very often loaded some
other way: a plugin registry names them as strings, a package init imports its children by
computed name, a framework loads a directory by convention. Whether the list is right
depends on how a project loads its code, not on the rule: `rich` and `django` scored 0 of
15 dead, `dagster` 15 of 15 (alembic migrations).

Hold next to it: the first labelling said 0.400, and auditing it found the check for
"the parent package imports its children dynamically" had never fired, because a resolved
`/private/tmp` path was compared with a `/tmp` one on all 1,250 findings. That error ran
toward the feature. The corrected number is still an **upper bound**, since the remaining
"dead" labels include modules that other files name (one is named in 77), and no label
was changed by hand. The author labelled their own detector, `numpy` and `home-assistant` were not
scanned, and an artifact check (vendored typeshed stubs in `mypy`) had to be resolved by
an amendment before labelling.

Full results are in
[`research/ORPHAN_MODULES_PRECISION.md`](research/ORPHAN_MODULES_PRECISION.md).

## Study 13: would a module's own reference graph say where to split it?

CodeScene reports Low Cohesion on a file and archy has nothing like it. The proposal
([#923](https://github.com/hslee16/archy/issues/923)) was to take a module's top-level
definitions, join two when one names the other, set aside the definitions that three or
more others name, and report the connected components of the rest as the lines to split
along. Six modules in this repository had been split by hand, so where each definition
went is on record. The bars were fixed first
([`research/LOW_COHESION_PREREG.md`](research/LOW_COHESION_PREREG.md)): an adjusted Rand
index of 0.45 or more, and above a baseline that cuts the file into equal runs in source
order, on at least 4 of 5 test modules; and at most 5% of the files CodeScene does not
flag may be flagged.

**Both bars failed.** **1 of 5** modules reached the agreement bar, and on three of the
five the source-order baseline agreed with the real split better than the detector did.
The flag fired on **27 of 107 unflagged files, 25.2%**, fifteen of which are modules
those same splits had just created. The failures were not of one kind: one module came
out as a single blob of 74 definitions, two came out right but in fragments (precision
0.85 and 0.87, recall 0.27 and 0.40), two came out mixed. The cut-off that works best is
4 for one file, 2 for another and 3 for a third.

Hold next to it: the cut-off of three was chosen on the sixth module, `layers.py`, after
an exploratory run tried three values and saw that only one gave sensible groups. That
module was kept out of the bars for that reason, and scored 0.55, the best of the six. A threshold tuned
on one file and then run on five others is what the gap between 0.55 and the rest
measures. The sample is six modules from one repository, split by one person within four
weeks, and the second bar measures agreement with CodeScene, not whether a file should be
split.

Full results are in
[`research/LOW_COHESION_RESULT.md`](research/LOW_COHESION_RESULT.md).

## Study 14: is the depth a re-export facade costs a fault in the metric?

Splitting a module and keeping the old import path alive with a facade lowered archy's own
depth axis by 0.133 while CodeScene's health went up
([#916](https://github.com/hslee16/archy/issues/916)). A facade changes no behaviour, so
the question ([#1164](https://github.com/hslee16/archy/issues/1164)) was whether that
drop is the axis being wrong. The rule was fixed first
([`research/FACADE_DEPTH_PREREG.md`](research/FACADE_DEPTH_PREREG.md)): split the largest
module of each bench project in two by definition count, edit the graph once with the
facade kept and once with it removed, and call it a metric defect only if the facade arm
lowers depth by more than 0.02 in a majority of projects while the other arm does not.

**It did not.** The facade lowered depth by more than the tolerance in **5 of 27**
projects (by 0.023 to 0.082), and in 21 the change was exactly zero. With that one split, modularity
moved by less than the tolerance in every project and both arms. Applying three splits per project
moved depth in 11 of 26, still short of a majority. So the drop on archy was the real cost
of real extra hops, #916 stays closed, and the axis is not changed.

Hold next to it: twenty-one identical zeros look like an artifact, and they were checked.
Six are modules off the longest chain. The other fifteen are on it and inside an import
cycle, which the axis collapses to one node; 17 of the 19 on-chain modules are in a cycle,
and 15 of those 17 did not move while both modules outside a cycle did. That check was made
after the run, was not pre-registered, and is an association: two modules in a cycle moved
anyway, and one of the six off-chain zeros is unexplained. It means the study mostly
measured "the largest module is in a cycle", and saw the hop it set out to measure in six
projects, five of them past the tolerance. The cut was mechanical, by definition count, and
says nothing about a split someone designed.

Full results are in
[`research/FACADE_DEPTH_RESULT.md`](research/FACADE_DEPTH_RESULT.md).

## Study 15: how often does `affected` leave a test out?

`archy affected` prints the tests a change reaches, and nothing had measured how often
that list misses one ([#1177](https://github.com/hslee16/archy/issues/1177)). The NameRTS
replication package has 500 commits of ten Python projects with, for each, the test files
that execute a modified function. The rule was fixed first
([`research/AFFECTED_RECALL_PREREG.md`](research/AFFECTED_RECALL_PREREG.md)): 99% of
selections safe to "agree with the reference", read a second time on the selections that
are under half the suite, because a whole-suite selection is safe by construction.

**The headline rate passed and the claim was withheld anyway.** The selection held every
truth file on **405 of 407** commits (99.5%). But 419 of the 450 selections were the whole
suite. Of the 13 narrow ones with a truth set, **2 left tests out**, and the rule says a
miss among fewer than 30 withholds both claims of safety. Both misses are one cause:
matplotlib loads its PDF backend from a table of strings with a computed
`importlib.import_module` call, archy has no edge for it, and three test files that save
PDFs were not selected when the backend changed. archy said nothing about it
([#1911](https://github.com/hslee16/archy/issues/1911)).

Hold next to it: `affected` **refused all 50 pylint commits**, because pylint's example and
fixture trees hold files whose invented module names collide
([#1932](https://github.com/hslee16/archy/issues/1932)). On one project in ten, as cloned,
an agent gets no list. And where the reference tool narrowed on a commit with a truth
set (17 commits), `affected`
selected the whole suite on 14, so on this sample it is mostly a safe way to run
everything. The three files the paper names as missed by another import-graph selector
were all selected.

Full results are in
[`research/AFFECTED_RECALL_RESULT.md`](research/AFFECTED_RECALL_RESULT.md).

## Study 16: does `cycles` report a circular import before its fix, and stop after?

A paper reports that Pylint flagged the circular import in 14 of 30 packages where one had
crashed, and cleared its warning in 4 of 30 after the fix, and nothing had measured `archy cycles` the same way
([#1262](https://github.com/hslee16/archy/issues/1262)). The sample is 162 commits of 12
repositories: 46 labelled, under a written rule checked by a trace of the parent's imports,
as fixes of a real circular import, plus controls taken from just before each. The bars
were fixed first ([`research/CYCLE_FIX_PREREG.md`](research/CYCLE_FIX_PREREG.md)): at most
5% of real fixes with no cycle reported through the removed import, and at most 20% where
archy still reports that import as able to fail after the fix.

**Both bars failed.** archy missed **5 of 44** measured fixes (11.4%) and still reported
the removed import on **8 of 26** creditable ones (30.8%).

Two of the five labels turned out wrong when read against the scans (one circle needs a
Python 2 implicit import, one was never found); they stay in the numbers, as the rule says.
Three of the five misses are one cause, and two of them were named before the run:
importing `pkg.sub` runs `pkg/__init__.py`, archy draws no edge to `pkg`, and a circle that
closes only there is not a cycle in its graph. On a five-file tree Python raises "most
likely due to a circular import" and `archy cycles` prints "No cycles found"
([#2135](https://github.com/hslee16/archy/issues/2135)).

The eight kept commits were read one by one. Four are the sample's own rule counting an
edited import line as a deleted one, so the import was still there and archy was right. Two
are reorders, one rewrites `from x import y` as `import x.y`, and one is a known defect
([#2132](https://github.com/hslee16/archy/issues/2132)). The share is not recomputed
without them: those kinds were listed in advance and the bar was set knowing them.

What held: 39 of 44 fixes were detected against 14 of 33 comparable ordinary commits, 46
points apart, so detection is not only a matter of how much code sits in a cycle. And of
the 26 creditable fixes, as many ended with the import labelled deferred (8) as gone (8).

Full results are in
[`research/CYCLE_FIX_RESULT.md`](research/CYCLE_FIX_RESULT.md).

## Study 17: does `check` agree with a paper's labels on rules that projects wrote down?

Everything `archy check` had been tested on was a rule archy's own authors wrote. A paper's
replication package has dependency rules that projects put into their agent context files
("`pwndbg/lib/` only imports `pwndbg/lib/`"), each read against the code and labelled broken
or held: two LLM labellers proposed, the first author set the label, a second reviewer
verified ([#1265](https://github.com/hslee16/archy/issues/1265)). The 29
Python ones were translated into archy configurations by an agent that saw the sentence and
the code and was given no label (it did list two checkouts of one project side by side, which
the pre-registration names as a way to learn one; the result gives the figures without them),
each of the 22 it could write was proved live by a canary import, and the translations were
frozen before the run. The bars came first
([`research/CHECK_LABELS_PREREG.md`](research/CHECK_LABELS_PREREG.md)): 75% of the 24 judged
rules checkable, and on those 90% agreement with the label, read only if at least four held
rules were among them.

**Both bars passed.** archy could state **19 of 24** rules
and agreed with the label on **19 of 19**: 13 broken, 6 held. Answering "broken" every
time would have scored 68%.

The size of that is smaller than it sounds, and the result says so first. On 18 of the 19
the paper's own import checker had already given the same verdict: it flagged twelve of the
13 broken rules, and the six held ones are rules where it found nothing. Those six have no
candidate import anywhere in their source directories: `grep` would pass them. Coverage rests on one
project (without pwndbg's five rules it is 73.7%, under the bar). And on the two rules whose
exception lives in a lint configuration, which the labelling had set aside, archy reported
exactly the imports it ruled out.

What it does show is thin: on one of the two rules the paper's checker missed (the other could
not be written), archy reports the imports the labelling found, and that miss was a wrong path
in the paper's rule, not something an import checker cannot see. Three of the seven rules that could not be written
forbid one submodule of an external package (`torch.distributed`), which archy cannot name
([#2140](https://github.com/hslee16/archy/issues/2140)).

Full results are in
[`research/CHECK_LABELS_RESULT.md`](research/CHECK_LABELS_RESULT.md).

## Study 18: does a list of a name's importers say what breaks when the name moves?

A ticket asked for a command that lists every place importing one name, so that an agent
moving a function knows what to edit ([#1722](https://github.com/hslee16/archy/issues/1722)).
Before building it, a prototype was run on 30 of archy's own names chosen in advance: each
definition was renamed, and the type checker and the whole test suite said what broke. The
bars came first
([`research/IMPORTERS_BY_NAME_PREREG.md`](research/IMPORTERS_BY_NAME_PREREG.md)): 95% of
the broken places listed, read on the places outside the defining module if that share is
smaller; a list at most half as long as `grep`'s with recall no more than 2 points under it;
and, for the list to add anything to a type checker, at least 10 broken places that only the
tests saw.

**The recall bar failed, and the ticket is closed.** Over the 27 names that could be
measured the prototype listed **98 of 105** broken places and **61 of 68** outside the
defining module (89.7%).

The seven it missed are not uses of the name. Six are one line, the call into the MCP SDK's
dispatcher, counted once for each of six unrelated names: the SDK raises a tool's error again
as its own. The seventh is the `with pytest.warns` line of a test, where pytest raised a
second error while the first was passing through. `grep` misses the same seven. The
pre-registration had described the first kind, said it would count against both listers, and
looked for it only in archy's own code, where there is none; it also said a tool error gives
no place, which was wrong. The bar is not moved for it: without the seven the figure would be
98 of 98, and that is not the result.

The third reading came out "not shown" and would have left the decision open either way. Of
the 50 places the tests reported, 43 were also the type checker's and the other 7 are these.
So the tests found no use the checker had not, but the sample held no string use to find (a
patch target, a `getattr` by name), which is the only thing such a list could add for someone
with a checker. What the list had beyond `ty`'s 98 was one import in `bench/`, which `ty` is
not set to check, at a twelfth the length of `grep`'s.

Full results are in
[`research/IMPORTERS_BY_NAME_RESULT.md`](research/IMPORTERS_BY_NAME_RESULT.md).

## What survived, and why archy still exists

Two nulls on agent-side benefit, one retracted premise, a study saying the
problem is rare, and one modest positive whose size is set by how rarely the
problem occurs did not kill the tool, but between them they have narrowed what
I am allowed to claim about it almost to nothing. archy's README carries no
token-savings number, and a rule in `RESEARCH_METRICS.md` §14c.7 forbids adding
one. It carries no agent-safety number either, and after Experiment 3 it never
will.

What survived is a narrower and more defensible job. A competitive analysis I
ran against the most successful tool in the adjacent category found the
distinction is **descriptive versus normative**. Navigation-first graph tools
describe the structure that *exists*: what is here, what calls what. They are
better at that than archy is, and [`BACKGROUND.md`](BACKGROUND.md) says so by name.

archy holds the structure you *declared*: layers, forbidden edges, an
acyclicity invariant, a recorded score baseline. That job needs user-supplied
intent, which is not recoverable from source code at any parsing quality. It is
the same wall the pattern-detection study hit from the inside: "domain" is a
statement of intent, and the import graph does not carry intent.

That analysis also concluded its own maintainer was working on the wrong thing.
9 of 11 archy tools had no counterpart in the competitor, so differentiation
was real. It also recorded, at the time, archy at 5 stars against 62,279, and
zero issues filed by anyone but me out of 89. The gap was not a scope problem,
and the interesting number is the zero rather than the denominator: as of
2026-07-25, across 101 issues, **not one has been filed by anyone but me.**

And the strongest counterargument to archy is in its own docs: in a 2026-05
session on a real codebase, a fresh agent caught a forbidden cross-layer import
**by reading `archy.yaml` directly**, never calling an archy tool. If reading
the config is enough, the tool adds nothing. The narrower claim that survives
is the transitive multi-hop case, where the rule breaks several imports away
from anything the diff mentions and reading does not get you there. There is a
[one-command reproduction of exactly that](WALKTHROUGH.md), and it is honest
about the three archy surfaces that miss it.

## What I decided, 2026-07-27: archy is finished, not abandoned

> A record of the position on that date, not the current one. The current status is at the top of
> [`ROADMAP.md`](ROADMAP.md).

Six studies. The tool works and I am no longer adding to it.

**The argument, in one paragraph.** There were only ever two ways to justify
building more: evidence that archy prevents something costly, or evidence that
people want it. The first is now in and it is small: the problem is real and
measured at 0.5% of human commits, 0.66% against declared contracts, 0 of 25
agent edits, and 12% of greenfield generations, with the one positive capped by
that last number rather than by the tool. The second I have chosen not to
pursue. With both closed, there is no question left that another feature would
answer, and continuing to add them would be motion rather than progress.

**What "finished" means here, concretely.** CI runs on every push across three
Python versions and three operating systems. Bugs get fixed. Pull requests get
reviewed. The `good first issue` tickets stay open and several have already been
landed by people who are not me. What stops is me driving new features, and the
roadmap is marked closed rather than quietly left to rot.

*(Added 2026-12-21: the [roadmap](ROADMAP.md) is open again, narrowed to the loop
archy already serves. The measurements above stand.)*

**What I am explicitly not claiming.** Not that archy is useless: it catches a
real defect, and a separate study found that once one of these lands it is never
repaired, so cheap prevention at the moment of writing is a coherent thing to
want. Not that the category is dead: the descriptive tools in the adjacent space
are thriving and solving a different, more frequent problem. And not that
measurement decided this on its own. Measurement told me the effect is small.
Deciding that small is not worth more of my evenings is a judgment, and I would
rather label it as one than dress it up as a result.

**The uncomfortable part, kept because removing it would be the same mistake
this document exists to correct.** I built a tool, then spent longer measuring
whether it was needed than building it, and the measurements kept saying "less
than you thought." A reasonable person could read that as a case study in not
validating an idea before building it. I would not argue with them. The reason
the studies exist at all is that the alternative was to keep shipping features
on a premise nobody had checked, and I would rather have four honest nulls and a
capped positive than a roadmap built on a feeling.

If you are deciding whether to use archy: it does what this page says, it is
maintained, and nothing here is going to be quietly rewritten to sound better
later.

## The raw work

Everything above is summarized from [`docs/research/`](research/), which holds
the full studies including their correction logs:

- [`PREWALK_READ_REDUCTION_SYNTHESIS.md`](research/PREWALK_READ_REDUCTION_SYNTHESIS.md) - the brief null, §6
- [`../bench/agent_footprint_results.md`](../bench/agent_footprint_results.md) - the footprint null, full metric table
- [`PATTERN_DETECTION_EMPIRICS.md`](research/PATTERN_DETECTION_EMPIRICS.md) - pattern inference, the tautology, the precision scoring
- [`TOKEN_REDUCTION_CLAIMS.md`](research/TOKEN_REDUCTION_CLAIMS.md) - the survey and its 16-item correction log at §10
- [`CODEGRAPH_COMPETITIVE_ANALYSIS.md`](research/CODEGRAPH_COMPETITIVE_ANALYSIS.md) - descriptive vs normative, re-verified 2026-07-27, including why that distinction is a choice the other project made rather than a wall it hit
- [`../bench/greenfield_results.md`](../bench/greenfield_results.md) - the one positive, its unreachable win threshold, and the five harness defects found by running it
- [`AXIS_REVIEW.md`](research/AXIS_REVIEW.md), [`DSM_EMPIRICS.md`](research/DSM_EMPIRICS.md), [`SCORE_SHAPE_REDESIGN_EMPIRICS.md`](research/SCORE_SHAPE_REDESIGN_EMPIRICS.md), [`TYPE_HINT_COVERAGE_EMPIRICS.md`](research/TYPE_HINT_COVERAGE_EMPIRICS.md), [`ACYCLICITY_DILUTION_EMPIRICS.md`](research/ACYCLICITY_DILUTION_EMPIRICS.md) - five more "we tested this and did not ship it"

archy is MIT, Python-only, one maintainer, and does not phone home:
[github.com/hslee16/archy](https://github.com/hslee16/archy).

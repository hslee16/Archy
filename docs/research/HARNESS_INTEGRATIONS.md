# Harness integrations: are they worth more than MCP?

**Decision: no-go on every harness-specific integration.** No epic, no
follow-up tickets. Closes the question in [#601](https://github.com/hslee16/archy/issues/601).

Desk research on 2026-12-05, with the usage signal and the two coverage gaps
rechecked on 2026-12-26. No harness was installed or run. External pages were
read partly.

## The question

Should archy plug into coding harnesses (pi, oh-my-pi, Hermes and others) at
points a model cannot reach over MCP, such as a hook after an edit or at the
end of a turn?

## What the harnesses offer

Names: **pi** is [earendil-works/pi](https://github.com/earendil-works/pi),
**omp** is [oh-my-pi](https://github.com/can1357/oh-my-pi) (a fork of pi), and
**Hermes** is [Hermes Agent](https://github.com/NousResearch/hermes-agent). Star
counts are from 2026-12-26 and are not user counts.

| Harness (stars) | Can run a check after edits or at turn end | archy today |
|---|---|---|
| Hermes (276k) | shell or Python hooks, `pre_verify` | manual MCP |
| opencode (237k) | plugin `execute.after` | adapter |
| pi (130k) | TypeScript `tool_result`, `agent_before_settle` | manual MCP |
| Gemini CLI (110k) | `AfterTool`, `AfterAgent` | adapter |
| Cline (72k) | plugin `afterTool` (can stop); `afterRun` only observes | manual MCP |
| goose (58k) | `AfterFileEdit`, and a `Stop` hook that can block | manual MCP |
| omp (42k) | extensions, `session_stop` can block | via project files (`.mcp.json`, `.codex/`, `opencode.json`) |

Claude Code, Codex and Copilot CLI have hooks of the same kind and already have
adapters. Every one of these harnesses speaks MCP, so archy reaches all of them
with no harness-specific code.

## Why no-go

A deeper integration could do three things. None clears the bar.

1. **Assemble context for the model.** This is delivering a fact to the model,
   which was measured six times with no positive result
   ([WHAT_DIDNT_WORK](../WHAT_DIDNT_WORK.md)).
2. **Feed the harness's test selection.** No harness-owned selector was found in
   the sections read. Passing `affected` to the model is delivery again.
3. **Gate after an edit or at turn end.** This one does differ in mechanism:
   silent on pass and enforced by the harness, which plain MCP cannot do. It
   does not differ in evidence. Agents editing mature codebases introduced 0
   structural regressions in 25 runs (95% upper bound 12%), so such a gate
   would rarely fire there. In greenfield generation, 3 of 25 unaided runs
   broke the declared layers, but the one positive result (88% to 100%) came
   from telling the agent to run the checker, with no hook, so it is no
   evidence that a harness-enforced gate is needed. The lever is also common to
   most harnesses, so it is no advantage of any one of them. #132 stays closed.

**Usage signal for a deeper integration: none.** ADOPTERS is empty, no outside
issue or pull request asks for one (outside fixes to the config adapters, #836
and #2050, are not that), and the repository's referrers name no harness.

## Coverage gaps (from documentation, untested)

These are config adapter questions, not deeper integrations. Neither is filed,
for want of anyone asking.

- omp reads its own user config at `~/.omp/agent/mcp.json`, and other tools'
  project files but not their home configs. A global `archy install` does not
  reach it; `--location local` should.
- Under pi's default exposure, archy's tools are callable only from `codemode`
  scripts and are not declared to the model. `"exposure": "direct"` would
  declare them.

## When to reopen

An outside user asks for a gate on a named harness, or reports a regression an
agent got past them. Then run a control arm before building anything:

- 20 runs on that harness, with the tasks and declared rules fixed in advance.
- **Kill if 2 or fewer runs (10%) add a cycle or a rule violation.**
- Passing only permits pre-registering a treatment arm.

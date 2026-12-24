# 60-second tour

Zero to your first archy score in under a minute. Every command below is copy-paste runnable.

## Requirements

- Python 3.10 or newer. archy depends on `mcp>=1.28.1,<3` which requires 3.10+. If `python --version` reports 3.9 or older, install a newer Python first (`brew install python@3.12` on macOS, `apt install python3.12` on Debian/Ubuntu, or use [uv](https://docs.astral.sh/uv/) which manages Python versions for you).
- A Python project to point archy at. Any package with `__init__.py` files will work; archy does not need build artifacts, virtualenvs, or run-time imports.

## Install

```bash
pip install archy
# or, if you prefer isolated CLI tools:
uv tool install archy
# or:
pipx install archy
```

Verify:

```bash
archy --version
```

## First score

From the root of any Python project:

```bash
archy score .
```

Expected output (numbers will differ for your project):

```
# archy score: 0.629
modularity:  0.333  (2 communities, raw Q=0.000)
  call-weighted Q=0.000  (calls roughly track community structure)
acyclicity:  1.000  (0 cycles, tangle=0.000)
depth:       0.889  (max depth 1)
equality:    0.333  (Gini=0.667)
complexity:  1.000  (0 functions, cc_mean=0.00, cc_max=0)
# graph: 3 modules, 1 edges
# propagation_cost: 0.4444  (diagnostic, not in score; MacCormack reverse-reach fraction)
# calls: 0 resolved across 0 edge(s), 0.00/edge  (diagnostic, not in score)
```

The headline number is the geometric mean of the five sub-axes (modularity, acyclicity, depth, equality, complexity). Higher is better; 1.0 is the ceiling. See [`SCORING.md`](SCORING.md) for how each axis is computed and how to read the bands.

## Turn this into a gate in 2 minutes

A score is a reading. A gate fails when an import goes where you said it must not.

1. Create `archy.yaml` in the project root. Name two or three of your own packages as layers, and say which imports are not allowed:

   ```yaml
   layers:
     domain:
       modules: ["myapp.domain.**"]
     infra:
       modules: ["myapp.infra.**"]

   forbid:
     - {from: domain, to: infra}
   ```

2. Run the check:

   ```bash
   archy check .
   ```

   Exit code 1 means a forbidden import or another broken rule. Read the `layer coverage` line: a rule that matches no code passes, and that line is how you tell. To see the gate fire, add one forbidden import, run it again, then take the import out.

3. Run `archy check .` in CI. If the project already has violations or cycles, fail only on new ones: see [Adopting on a codebase that already has cycles](CI.md#adopting-on-a-codebase-that-already-has-cycles).

## Three things to try next

1. **Find import cycles.**

   ```bash
   archy cycles . --strict
   ```

   Exit code 1 if any cycle exists. Drop `--strict` for inspection mode.

2. **Find the file most worth refactoring.**

   ```bash
   archy hotspots .
   ```

   Ranks modules by `cyclomatic_complexity * git_churn`. The top of the list is where refactoring effort pays back the most.

3. **Wire archy into your AI coding agent.**

   Add to your MCP client config (Claude Code, Cursor, Cline, any MCP client):

   ```json
   {
     "mcpServers": {
       "archy": { "command": "archy", "args": ["mcp"] }
     }
   }
   ```

   Then ask the agent to call `archy_snapshot` at the start of a session, `archy_what_to_refactor_next(lens="structural")` before editing, and `archy_diff` after the edit. The full playbook is in [`AGENT_LOOP.md`](AGENT_LOOP.md).

## Where to next

- [`SCORING.md`](SCORING.md): formulas, interpretation, and the literature each axis comes from.
- [`CASE_STUDIES.md`](CASE_STUDIES.md): archy run against pydantic, fastapi, flask, pytest, and archy-on-archy.
- [`AGENT_LOOP.md`](AGENT_LOOP.md): the snapshot/impact/diff loop for AI-assisted coding.
- [`ROADMAP.md`](ROADMAP.md): what is coming, what is deferred, and what is explicitly rejected.

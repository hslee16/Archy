<!-- mcp-name: io.github.hslee16/archy -->

<p align="center"><img src="https://raw.githubusercontent.com/hslee16/archy/main/docs/assets/logo-wordmark.png" alt="archy" width="420"></p>

[![PyPI Downloads](https://static.pepy.tech/personalized-badge/archy?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=GREEN&left_text=downloads)](https://pepy.tech/projects/archy)
[![PyPI](https://img.shields.io/pypi/v/archy.svg)](https://pypi.org/project/archy/)
[![Python](https://img.shields.io/pypi/pyversions/archy.svg)](https://pypi.org/project/archy/)
[![CI](https://github.com/hslee16/archy/actions/workflows/ci.yml/badge.svg)](https://github.com/hslee16/archy/actions/workflows/ci.yml)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![License](https://img.shields.io/pypi/l/archy.svg)](https://github.com/hslee16/archy/blob/main/LICENSE)
[![Glama](https://glama.ai/mcp/servers/hslee16/archy/badges/score.svg)](https://glama.ai/mcp/servers/hslee16/archy)
[![archy score](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hslee16/archy/archy-history/chart/score.json)](https://github.com/hslee16/archy/tree/archy-history)

**archy checks that a Python project's imports still match the architecture you intended.**

Try it on your project, with nothing to install beyond [uv](https://docs.astral.sh/uv/):

```bash
uvx archy score .     # one number for structural health, with a breakdown
uvx archy cycles .    # import cycles
```

## What archy is

archy reads your source code (it never runs it, unless you opt in to custom contract types), builds a graph of which module imports and calls which, and answers questions a file tree cannot:

- Does any import go in a direction you have forbidden, directly or through other modules?
- Are there import cycles?
- If I change this file, what else is affected, and which tests should run?

It is a command-line tool for you and your CI, and an [MCP](https://modelcontextprotocol.io) server so AI coding agents can ask the same questions while they work. Python only. Free and MIT licensed, with no commercial version planned.

![Four stacked layers, cli over policy over graph over parser, with imports allowed only downward and one upward import from graph into cli marked as a violation.](https://raw.githubusercontent.com/hslee16/archy/main/docs/assets/diagrams/layer-contract.png)

You declare the layers and the forbidden directions in a small `archy.yaml` file. archy checks that the code still agrees, and exits non-zero when it does not.

archy is not a linter, a type checker or a code search tool, and it does not fix or refactor your code.

## How it helps your codebase over time

The point of archy is the architecture as a whole: that the codebase you have in a year still has the shape you chose. A file tree shows where code lives. It does not show which way imports point, what reaches what through other modules, or where the cycles are, so those can change one reasonable-looking pull request at a time.

Once the shape is declared in `archy.yaml` and checked in CI:

| Property of the architecture | What a pull request can no longer do unnoticed |
|---|---|
| **Direction** between layers | Make `domain` import `infra`, directly, or with `archy contracts` through a chain of other modules |
| **Independence** of modules | Create an import cycle, or pull an existing module into one |
| **Required wiring** (`required:` rules) | Cut an entry point off from a module it must reach, such as your logging setup |
| **The rules themselves** | Remove or narrow a rule, or exclude the offending folder, to get a pass under `diff --strict` |

You do not have to clean up first. `archy diff --strict` carries the cycles and violations you already have and fails on new ones, so an old codebase can start today and work its list down when it suits you.

**Stop new damage.** These can fail a build:

| Keeps out | Command |
|---|---|
| Imports that break your layers | `archy check`; `archy contracts` also follows indirect paths ([extra install](https://github.com/hslee16/archy/blob/main/docs/CONFIGURATION.md#transitive-contracts-archy-contracts)) |
| New import cycles and violations, without fixing the old ones first | `archy diff --strict --since origin/main` |
| A drop in the structural score since the last recorded one | `archy score --strict`, after `archy score --record` |

`archy contracts` checks `setup.cfg` (with an `[importlinter]` section), then `.importlinter`, then `pyproject.toml` (with `[tool.importlinter]`), then `importlinter.toml`, unless `--config` is passed.

**Find what to improve.** These report and leave the decision to you:

| Question | Command |
|---|---|
| Is the structure getting better or worse? | `archy score --record`, then `archy trend` |
| What should I refactor next? | `archy what-to-refactor-next` |
| Which functions are too long, nested, bumpy or complex? | `archy health` |
| Where is code duplicated? | `archy duplicates` |
| Which modules change together without importing each other? (needs git history) | `archy coupling` |
| What does this edit reach, and which tests should run? | `archy impact --file PATH`, `archy affected --since origin/main` |

The score combines modularity, cycles, dependency depth, evenness and complexity. It is a trend to watch, not a verdict: a bad edit can raise it, so gate on `check` and `diff` first ([how scoring works](https://github.com/hslee16/archy/blob/main/docs/SCORING.md)).

**What to expect.** In our own measurements, structural damage in existing codebases was rare for both people and AI agents, and we have not shown that running archy improves one by itself. The clearest gain was in new code: 3 of 25 agents building a backend got a dependency direction wrong, and none did with a checker in the loop. Treat the gates as cheap insurance and the reports as pointers for your judgment ([the evidence](https://github.com/hslee16/archy/blob/main/docs/BACKGROUND.md#i-measured-the-premise-and-it-was-wrong)).

## How to use it

### 1. Install

```bash
uv tool install archy    # or: pipx install archy, or: pip install archy
```

Requires Python 3.10 or newer. To skip installing, prefix any command with `uvx`.

### 2. Look at your project

From the project root:

```bash
archy score .
archy cycles .
archy what-to-refactor-next .
```

### 3. Declare your architecture

Create `archy.yaml` in the project root, using your own package names:

```yaml
layers:
  domain:
    modules: ["myapp.domain.**"]
  application:
    modules: ["myapp.application.**"]
  infra:
    modules: ["myapp.infra.**"]

forbid:
  - {from: domain, to: application}
  - {from: domain, to: infra}
  - {from: application, to: infra}
```

```bash
archy check .    # exits 1 on a violation
```

A `forbid` or `required` entry may carry a `reason`, shown with each violation. Read the `layer coverage` line it prints. A rule that matches no code passes, and that line is how you tell. All the options are in [Configuration](https://github.com/hslee16/archy/blob/main/docs/CONFIGURATION.md).

### 4. Enforce it in CI

Most existing codebases already have some cycles or violations. This GitHub workflow fails a pull request only for the ones it adds:

```yaml
on: pull_request
jobs:
  archy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: hslee16/archy@v0.74.0
        with:
          command: diff
```

The same check locally is `archy diff . --strict --since "$(git merge-base origin/main HEAD)"`. Pre-commit hooks and other options are in [CI integration](https://github.com/hslee16/archy/blob/main/docs/CI.md).

### 5. Connect your AI coding agent (optional)

```bash
uvx archy install      # Claude Code, Cursor, Codex, opencode, Continue, Copilot CLI, Gemini CLI
uvx archy uninstall    # removes it again
```

This registers the archy MCP server with the agents it detects, after asking. Details are in [Installing into agents](https://github.com/hslee16/archy/blob/main/docs/INSTALL.md).

## Documentation

| To | Read |
|---|---|
| Get a first score step by step | [60-second tour](https://github.com/hslee16/archy/blob/main/docs/SIXTY_SECOND_TOUR.md) |
| Look up a command and its flags | [Command reference](https://github.com/hslee16/archy/blob/main/docs/CLI.md) |
| Write `archy.yaml` or transitive contracts | [Configuration](https://github.com/hslee16/archy/blob/main/docs/CONFIGURATION.md) |
| Set up CI and pre-commit | [CI integration](https://github.com/hslee16/archy/blob/main/docs/CI.md) |
| Use archy from an agent | [MCP server](https://github.com/hslee16/archy/blob/main/docs/MCP.md), [agent feedback loop](https://github.com/hslee16/archy/blob/main/docs/AGENT_LOOP.md) |
| Understand the score | [Scoring](https://github.com/hslee16/archy/blob/main/docs/SCORING.md), [case studies](https://github.com/hslee16/archy/blob/main/docs/CASE_STUDIES.md) |
| Choose between archy, import-linter and tach | [Choosing](https://github.com/hslee16/archy/blob/main/docs/CHOOSING.md) |
| See why archy exists and what was measured | [Background](https://github.com/hslee16/archy/blob/main/docs/BACKGROUND.md) |
| Know what archy reads and writes on your machine | [Safety](https://github.com/hslee16/archy/blob/main/docs/SAFETY.md) |

## archy on itself

![Line chart of the overall score of the archy repository, one value per day since May 2026.](https://raw.githubusercontent.com/hslee16/archy/archy-history/chart/score-history.png)

Every merge records a row on the [`archy-history` branch](https://github.com/hslee16/archy/tree/archy-history). Earlier days were scored afterwards with one version and one config.

## Contributing, security, license

Contributions are welcome: see [`CONTRIBUTING.md`](https://github.com/hslee16/archy/blob/main/CONTRIBUTING.md). Report vulnerabilities privately as described in [`SECURITY.md`](https://github.com/hslee16/archy/blob/main/SECURITY.md). If you run archy on a real codebase, I would like to hear [what it found](https://github.com/hslee16/archy/issues/new?template=first_run.yml), even if that was nothing. MIT, see [LICENSE](https://github.com/hslee16/archy/blob/main/LICENSE).

# Installing archy into your AI agents

archy ships as an MCP server. "Installing" it means telling your AI coding
agents to launch that server (`uvx archy mcp`) and giving the agent the context
to use archy's tools. This guide covers every way to do that, what each one
writes, and how to remove it.

## TL;DR

```bash
uvx archy install        # detect your agents, confirm, wire them all up
```

Then restart your agent client(s). To remove everything later:

```bash
uvx archy uninstall
```

`npx skills add hslee16/archy` installs just the skill, for agents `archy install` does not cover. It works with the CLI alone: without the MCP tools the skill tells the agent to run `archy <command>` (or `uvx archy <command>`) instead.

## What gets installed (and what does not)

`archy install` edits configuration files in the agent clients you already
have. It does **not** install a binary, and it does **not** install the Claude
Code plugin. Per client it writes up to three things:

1. **An MCP server registration** pointing at `uvx archy mcp` (stdio). This is
   the functional wiring: the client launches the archy server on startup.
   Because it uses `uvx`, archy itself is fetched and run on demand from PyPI;
   nothing is copied onto your PATH.
   The entry is `uvx archy mcp` however you installed archy. If `uvx` is not on
   your PATH (archy from `pip` or `pipx`, no uv), install prints a warning with
   what it wrote: install uv, or change the entry to run your own `archy`
   (command `archy`, the one argument `mcp`).
   A re-run keeps an entry you changed, unless you pass `--force`.
2. **An instructions/rules block, local installs only.** With `--location local`
   it writes a short, marker-fenced block into the project's own rules file
   asking the agent to run a strict `archy_diff` after its edits and saying what
   each optional lookup answers, so the guidance appears only where you opted
   archy in. A global
   install writes **no** block: a client-wide file such as `~/.claude/CLAUDE.md`
   is loaded in every project, Python or not. Running a global install on a
   machine where an earlier version wrote that block removes it, leaving the text
   around it as it was (a rules file holding only that block is deleted).
3. **A permission allowlist (Claude Code only)** so you are not prompted to
   approve each of the 14 read-only `mcp__archy__*` tools on first use.
   `archy_snapshot` is left out, because running it again overwrites the
   baseline a later `archy_diff` compares against, so Claude Code asks first:
   expect one prompt when the agent takes its first baseline. The rules it
   added are listed in `archy-permissions.json` next to `settings.json`, so that
   uninstall removes those and leaves any you had written yourself. Running
   install again over an older one takes back the `archy_snapshot` rule that
   one added; a rule you wrote yourself stays. With no
   `archy-permissions.json`, archy goes by the rules present: where all of its
   long-standing ones are allowed it takes them as its own, `archy_snapshot`
   included, and otherwise leaves every rule as it is.

It does **not** phone home, create an account, auto-update, or install the
`archy` CLI. (If you want the `archy` command on your PATH for direct CLI use,
that is a separate step: see [Installing the archy CLI](#installing-the-archy-cli-itself).)

## Install surfaces

There are three ways to wire archy in, plus the optional CLI install.

### 1. `archy install` (recommended, all clients)

Auto-detects which clients are present and configures each one. Idempotent, and
unrelated config in shared files is preserved.

An `archy` server entry that is not one archy writes (another command, extra
arguments, an `env`) is left as it is, with a warning; the rest of the install
still happens. `archy install --force` replaces it. An empty `env` or
`"type": "stdio"`, as `claude mcp add` writes, does not count as a difference.
Continue's `archy.yaml` is treated the same way once you have edited it.

A shared rules file (`CLAUDE.md`,
`AGENTS.md`) with an `<!-- archy:begin -->` line that has no `<!-- archy:end -->`
of its own is refused and left as it is: `archy install` and `archy uninstall`
name the file and the line. Delete that marker, or add the end marker right after
archy's text and before anything of yours, then re-run. A marker counts only
when it is alone on its line. Quoted with text on both sides (in backticks, say)
it is your text and is ignored; with text on one side only the file is refused,
since it could be either. Cursor's and Continue's rules files are archy's own,
but are treated the same way: uninstall removes archy's block and deletes the file
only when nothing else is in it, so text you added there is kept. A symlinked one
is never deleted: archy's block comes out of its target and the link stays.

```bash
uvx archy install                              # detect, confirm, wire all
uvx archy install --target cursor,codex --yes  # non-interactive, specific clients
uvx archy install --target all --yes           # every known client, detected or not
uvx archy install --location local             # configure just the current project
uvx archy install --print-config claude        # preview archy's lines for one client, write nothing
uvx archy install --no-permissions             # skip the Claude allowlist seed
uvx archy install --force                      # replace a customised `archy` entry
```

`pipx run archy install` works too if you use pipx instead of uv.

Upgrading archy does not rewrite the block in your rules files. `archy index
status` and `archy install --print-config <id>` print a `note:` on stderr for a
block that differs from the current one, naming any tool it mentions that the
server no longer has. `archy install --location local` rewrites a project's block.
Delete one left in your home directory by hand: a global `archy install` removes it
too, but also sets archy up for every project.

### 2. Claude Code plugin (Claude Code only)

The bundled plugin at [`plugins/claude/`](../plugins/claude/) packages the MCP
server registration and the canonical `archy` skill as one installable unit.
From a checkout:

```bash
claude --plugin-dir /path/to/archy/plugins/claude
```

Or install it from inside Claude Code via the marketplace (updates managed by
Claude Code):

```text
/plugin marketplace add hslee16/archy
/plugin install archy@archy
```

See [plugin vs installer](#plugin-vs-installer-which-should-i-use) for when to
choose which.

### 3. Manual MCP stanza (any client)

For a client the installer does not know about, add this stanza to its MCP
config by hand:

```json
{
  "mcpServers": {
    "archy": { "command": "uvx", "args": ["archy", "mcp"] }
  }
}
```

Running from a checkout instead of PyPI? Use `{"command": "uv", "args": ["run", "archy", "mcp"]}`.

### Installing the archy CLI itself

The installer does not need archy on your PATH (the MCP stanza uses `uvx`). But
if you want to run `archy score`, `archy dsm`, etc. directly:

```bash
uv tool install archy     # or: pipx install archy, or: pip install archy
```

## Plugin vs installer: which should I use?

Both point at the same `uvx archy mcp` entry point; they are different
distribution channels.

| | `archy install` | Claude Code plugin |
|---|---|---|
| Clients | Claude Code, Cursor, Codex, opencode, Continue, Copilot CLI, Gemini CLI | Claude Code only |
| Acquisition | run a command in your shell | `/plugin marketplace add hslee16/archy` then `/plugin install archy@archy` |
| Seeds Claude `permissions.allow` | yes | no (loader limitation) |
| Ships the `archy` skill as a first-class skill | no (a local install drops a `CLAUDE.md` block) | yes |
| Updates | you re-run / edit config | managed by Claude Code |
| Scriptable / CI | yes (`--yes`, `--target`, `--print-config`) | no |

They compose: if the plugin is installed, `archy install` detects it, skips
re-registering the MCP server (so tools do not appear twice), and only seeds the
permission allowlist the plugin cannot write. Practical guidance:

- **On Claude Code today:** `uvx archy install` is the simplest complete setup
  (it includes the permission seed). Use the plugin if you also want the skill
  as a first-class object.
- **On any other client:** the installer is the only option.

## What each client receives

`--location global` configures every project; `--location local` writes
project-scoped files under the current directory (or `--project-root`).

| Client | MCP config (global / local) | Instructions (local only; global writes none and removes an old block) | Permissions |
|---|---|---|---|
| Claude Code | `~/.claude.json` / `<project>/.mcp.json` | `<project>/CLAUDE.md` | `~/.claude/settings.json` (or `<project>/.claude/settings.json`) |
| Cursor | `~/.cursor/mcp.json` / `<project>/.cursor/mcp.json` | `<project>/.cursor/rules/archy.mdc` (owned) | n/a |
| Codex CLI | `~/.codex/config.toml` / `<project>/.codex/config.toml` | `<project>/AGENTS.md` | n/a |
| opencode | `~/.config/opencode/opencode.json` / `<project>/opencode.json` | `<project>/AGENTS.md` | n/a |
| GitHub Copilot CLI | `~/.copilot/mcp-config.json` / `<project>/.github/mcp.json` | `<project>/.github/copilot-instructions.md` | n/a |
| Gemini CLI | `~/.gemini/settings.json` / `<project>/.gemini/settings.json` | `<project>/GEMINI.md` | n/a |
| Continue | `~/.continue/mcpServers/archy.yaml` / `<project>/.continue/...` (owned) | `<project>/.continue/rules/archy.md` (owned) | n/a |

On Windows the homedir-anchored paths resolve under `%USERPROFILE%`, and
opencode's global config lives under `%APPDATA%\opencode\`. Set `CODEX_HOME` and
Codex's global files go there; set `XDG_CONFIG_HOME` to an absolute path (not on
Windows) and opencode's go to `$XDG_CONFIG_HOME/opencode/`. Install, uninstall,
`--print-config` and detection all follow them. "owned" marks files archy creates
exclusively; everything else is a shared file archy merges into.

For a global install, `CLAUDE_CONFIG_DIR` holds both `.claude.json` and
`settings.json`. Without it the two files stay at `~/.claude.json` and
`~/.claude/settings.json`. Copilot CLI uses `$COPILOT_HOME/mcp-config.json`
and Gemini CLI uses `$GEMINI_CLI_HOME/.gemini/settings.json` when those
variables are set. Project-local paths stay the same.
If an earlier version of archy installed to the default location, unset the
corresponding variable and run `archy uninstall` to remove that entry.

Copilot CLI and Gemini CLI ignore a project's MCP servers until you trust the
folder, so after `--location local` the entry shows as skipped or disabled until
you approve it in that client. Gemini CLI also suppresses user-level servers
in an untrusted folder, so a global install can show the same way. The first
launch can also read "Disconnected" while `uvx` fetches archy for the first
time; it connects once that finishes.

With `--location local`, a file or folder that a link takes outside the project is refused, on
install and uninstall alike: see [SAFETY.md](SAFETY.md#repositories-you-do-not-trust).

## Uninstalling

`archy uninstall` is the inverse, and takes the same target and location flags:

```bash
uvx archy uninstall                       # remove from detected clients (after confirm)
uvx archy uninstall --target all --yes     # remove from every known client
uvx archy uninstall --location local       # remove this project's config
uvx archy uninstall --dry-run              # list what would change, do nothing
```

For **shared** files (`~/.claude.json`, `mcp.json`, `config.toml`,
`opencode.json`, `settings.json`, your own `CLAUDE.md`/`AGENTS.md`) it removes
only archy's contribution and keeps the rest of your content (see below for what
can change in layout). The `archy.mdc` and
`archy.md` rule files are treated the same way. It deletes Continue's `archy.yaml`,
which archy owns, and any instruction file that contained nothing but archy's block.

A config file left holding nothing once archy's part is out (`{}`,
`{"mcpServers": {}}`, `{"mcp": {}}`, a blank `config.toml`) is deleted. With
`--location local` a directory below the project that this leaves empty is
removed too, whoever made it, so install then uninstall leaves a clean project
clean. A global uninstall removes no directory. An emptied JSON or TOML
config, or instruction file, that a client in the same uninstall reaches
through a symlinked file is not deleted: it is written, as install does, and
the link stays. A file inside a linked folder is deleted as before.
Uninstall cannot tell a shell that install made from one you had
yourself, so an empty `{"mcpServers": {}}` of yours that gained archy's entry
goes too, as does an empty `permissions.allow` in Claude's `settings.json`. A
file holding anything else of yours, a comment in `config.toml` included, stays.

Uninstall is idempotent: running it on a clean machine does nothing.

It leaves a customised `archy` server entry, or an edited Continue `archy.yaml`,
in place and says so. In Claude's `settings.json` it removes the rules listed in
`archy-permissions.json`, then deletes that record. An install made by an archy
without the record has none; then every `mcp__archy__*` tool rule is removed only
if the eight tools every version seeded (`score`, `cycles`, `check`, `impact`,
`snapshot`, `diff`, `graph`, `dsm`, less any you deny) are all allowed, and
otherwise none is. So if you removed one of those eight by hand from such an
install, uninstall leaves the others for you to delete; installing again first
records only the rules that run adds back. A record that is a link, a directory,
unreadable or not a record is left as it is, install records nothing, and
uninstall removes no rule.

A file that would not change is neither written nor listed, by install or
uninstall, so it stays byte-for-byte. A file that does change can differ in
layout beyond archy's part:

- A JSON file is written with the indent of its first indented line (spaces or
  tabs) at every level, one item per line, and keeps whether it ends in a
  newline. One with no indented line, such as a file written on a single line,
  is laid out again with two spaces.
- Line endings become the platform's own, so a CRLF file becomes LF on macOS and
  Linux.
- Codex's `config.toml` is edited in place, so its comments survive install and
  uninstall (a comment on the same line as the header or a setting of
  `[mcp_servers.archy]` goes with that line).

Two shapes of `config.toml` cannot be edited in place: `mcp_servers` written
inline (`mcp_servers = { ... }`, even `{}` or holding only other servers, which
blocks install), and an archy entry written inline or as dotted keys. Without
comments, archy rewrites the whole file. With comments it refuses to edit
the file. To fix the first, delete the `mcp_servers =`
line and add one `[mcp_servers.<name>]` table per server at the end of the file.
For the second, delete the archy entry (a `[mcp_servers.archy]` table at the end
of the file works instead).

If Gemini's `settings.json` or `opencode.json` contains comments, archy leaves
the file alone, even with `--force`. Install and `--print-config` show the entry
to merge by hand. If the server list already exists, add just the `archy`
entry to it. Uninstall tells you which entry to remove. Check `GEMINI.md`
or `AGENTS.md` for a remaining archy instruction block. Another client may
still use a shared `AGENTS.md`.

## Flag reference

Both commands share `--target`, `--location`, `--project-root`, `--yes`, and
`--no-permissions`. `install` adds `--force` (above) and `--print-config <id>` (the lines archy would
write into one client's files, plus a count of any other lines install would
change there, so your other servers' settings never print; `--full` prints each
whole file instead, secrets included);
`uninstall` adds `--dry-run` (preview all removals).

- `--target` accepts `auto` (detected clients only), `all` (every known client),
  or a comma list of ids (`claude,cursor,codex,opencode,continue,copilot,gemini`).
  With `auto` (the default), if a client fails the checks before writing,
  archy skips that client, explains why on stderr and exits 1 after processing
  the others. This applies to install, uninstall and the uninstall preview.
  With `all` or named clients, a refusal stops the whole run before any writes.
- `--location` is `global` (default) or `local`.
- `--no-permissions` leaves Claude's allowlist untouched in both directions.

## Troubleshooting

- **Tools appear twice in Claude Code** (`mcp__archy__*` and
  `mcp__plugin_archy_archy__*`): you have both a manual `mcpServers.archy` stanza
  and the plugin. Remove one. `archy install` avoids creating this by detecting
  the plugin and skipping the manual stanza.
- **`archy_what_to_refactor_next` (or other newer tools) missing:** a stale `uv tool install
  archy` can shadow the PyPI release `uvx` would fetch. Run `uv tool upgrade
  archy`, or `uv tool uninstall archy` and let `uvx` fetch fresh.
- **`Could not write ...: the file may be open in a running client`** (Windows):
  Electron clients hold an exclusive handle on their config. Close the client and
  re-run.
- **Permission prompts still appear in Claude Code:** the allowlist seed only
  applies to the scope you installed. Re-run with the matching `--location`, or
  copy the `permissions.allow` entries into that scope's settings file from the
  output of `uvx archy install --print-config claude --full --location local`
  (or `--location global`), which writes nothing.

## For maintainers: adding a client

Each client is a small adapter in
[`src/archy/install/adapters/`](../src/archy/install/adapters/) declaring how to
detect the client, where to write its config, and the paired `render` /
`unrender` (install / uninstall) for each file. Add the class to
[`registry.py`](../src/archy/install/registry.py) and mirror the per-adapter
tests. The design and cross-OS detection strategy are in
[`SPEC_INDEX_AND_INSTALL.md`](SPEC_INDEX_AND_INSTALL.md) Part 4; the test
strategy is in [`SPEC_INSTALL_TESTING.md`](SPEC_INSTALL_TESTING.md).

# What archy does on your machine

archy reads your Python source and, if you ask, edits your AI agents' config
files. This page lists what it touches. **Every claim below is pinned by a test
in [`tests/test_safety_claims.py`](../tests/test_safety_claims.py)**; a sentence
without a test is marked as such. Run `uv run pytest tests/test_safety_claims.py`
to check them against the copy you have.

For vulnerability reporting and scope, see [`SECURITY.md`](../SECURITY.md).

## In one table

| | |
|---|---|
| Network | None. archy's own code imports no networking module, and the test suite makes `connect()` fatal while every read-only command and every MCP tool runs. |
| Subprocesses | `git` only, and only `git -C <project>` with `rev-parse`, `log`, `blame`, `diff`, `ls-files`, `ls-tree`, `show`, `config` (to list filter and hook names) or `archive --format=tar`. Each reads history or lists files; none changes your repository. |
| Your analysed code | Parsed with tree-sitter, never imported or executed, unless you opt in to custom contract types (below). |
| Most commands | Write nothing at all (list below). |
| The commands that write | Each writes a fixed, named set of files (table below). |

## Network

- `src/archy` imports none of `socket`, `ssl`, `http`, `urllib`, `requests`,
  `httpx`, `aiohttp`, `ftplib`, `smtplib`, `poplib`, `imaplib`, `telnetlib`,
  `xmlrpc`, `websockets`, `websocket`.
  (`test_source_imports_no_network_module`)
- A second test catches what an import scan cannot (a call built with
  `__import__`, the raw `_socket` module, or a dependency): an audit hook
  refuses and records the interpreter's own `socket.connect`, `socket.bind`,
  `socket.getaddrinfo`, `socket.gethostbyname`, `socket.gethostbyaddr`,
  `socket.getnameinfo`, `socket.sendto`, `socket.sendmsg`, `urllib.Request` and
  `http.client.connect` events while the read-only commands run and every MCP
  tool is called, and none is recorded, even where the code catches the
  refusal. It sees calls in archy's own process, not in subprocesses or native
  code, and not a socket that calls `listen()` without `bind()`.
  (`test_runtime_attempts_no_connection`)
- The MCP server (`archy mcp`) serves over stdio and opens no listener: the real
  command answers an `initialize` request on stdout, and `lsof` shows no listening
  socket for its process. (`test_mcp_server_speaks_stdio_and_listens_on_no_port`,
  skipped where `lsof` is missing)

Installing archy is a different matter: `pip`, `uv` or `uvx` download it from
PyPI. That is your package manager, not archy.

The MCP entry that `archy install` writes runs `uvx archy mcp`, with no version
pin, so each time your agent starts the server its launcher (`uvx`, not archy)
may resolve and download archy from PyPI. Pin a version yourself by editing the
entry to `archy==X.Y.Z`, or install archy and point the entry at it, if you want
the install path to stay off the network.

## Subprocesses

Only these modules run a subprocess: `coupling.py`, `gitcheckout.py`,
`gitcmd.py`, `gitlog.py`, `hotspots.py`, `history.py` and `state_paths.py`. None uses a shell, `os.system`,
`os.popen` or `Popen`.
(`test_only_git_modules_use_subprocess`)

Before it reads an existing parse cache, archy also runs
`git -C <project> ... ls-files -z -- :(icase).archy`. For a project below the top
of its repository it asks from the top, about `:(icase,literal)<project>/.archy`.

Running the command matrix records every subprocess call: each is
`git -C <project> rev-parse ...`, `log -M [-z] --name-status --format=... [<commit>]`, `config --list -z`
(hashed in memory to notice a changed setting, never printed), `blame -w -p -- <file>`,
`diff --name-status -z -M <ref> --`, `ls-files [--cached] --others [--ignored --directory] --exclude-standard -z`,
`ls-files -v -z`, `ls-files --stage -z`,
`rev-parse --git-common-dir`, `ls-tree`, `show`, `config` (names of filters and hooks only) or `archive --format=tar <ref>`,
with the arguments the test allows for each, after the global settings that stop git running a
program the repository names (`-c core.fsmonitor=false` among them). All nine
subcommands are actually exercised. `ls-files -v` only adds the skip-worktree tag, so
`archy diff --since REF` can leave paths a sparse checkout never reads out of the baseline. `log -z` only changes how the name-status records are delimited: NUL-delimited records keep quotes, tabs and newlines in paths raw, so their churn joins the graph node. `ls-tree` and `show` read the files `git archive` leaves out of the `archy diff --since REF` baseline (`export-ignore` paths). `blame` is what
`archy hotspots --functions FILE` reads; `diff` and `ls-files` find the files
that differ from a ref (`archy health --since REF`), and `ls-files --cached` the files
a ref could hold (`archy diff --since REF`). `archive` is what
`archy diff --since REF` uses: it writes the tree at the ref to a temporary
directory, which is removed afterwards, and never touches your working tree,
index or `.git`.
(`test_runtime_subprocesses_are_read_only_git`)

Every call also turns off the settings in a repository's own git config that would
start another program: the file system monitor, hooks, signature checks, filters,
text conversion and external diff drivers. Filters from your global or system
config still run. A partial clone is not allowed to fetch missing objects, so a
command that needs one reports git's error instead.
(`tests/test_git_config_commands.py`)

A run that is killed can leave that directory behind. A later `--since` or
`--compare-to` run using the same temp directory deletes your own abandoned
`archy-at-ref-*` directories that carry archy's lock file (not on Windows or where
`flock` fails; directories left by earlier versions have no lock file and stay).
(pinned in `tests/test_gitcheckout_abandoned.py`:
`test_the_next_checkout_removes_what_a_killed_run_left`,
`test_only_this_users_locked_directories_are_swept`)

`archy contracts` and `archy check --contracts` run import-linter inside the
same Python process, not as a subprocess.

## Your analysed code is not run

archy parses source text. A module whose top level writes a file is parsed,
appears in the graph, and its side effect never happens, across the read-only
commands and all MCP tools. (`test_analysed_code_is_never_executed`)

## Commands that write nothing

These leave every file in the project and in your home directory unchanged, and
each exits 0 (a usage error would "write nothing" for free):

`check`, `cycles`, `score`, `graph`, `dsm`, `hotspots`, `coupling`,
`duplicates`, `conventions`, `brief`, `what-to-refactor-next`, `trend`, `diff`,
`render` (it prints HTML to stdout unless you pass `--out`), `impact`,
`affected`. (`test_read_only_command_writes_nothing`)

`install --print-config <agent>` also writes nothing.
(`test_install_print_config_writes_nothing`)

## Commands that write

| Command | What it writes | Test |
|---|---|---|
| `archy snapshot` | `.archy/baseline.json` in the project | `test_snapshot_writes_only_the_baseline` |
| `archy score --record` | appends to `.archy/history.jsonl` | `test_score_record_writes_only_the_history_file` |
| `archy index sync` | `.archy/index.db`, a parse cache; `archy index clear` deletes it | `test_index_sync_writes_only_the_cache` |
| `archy render --out FILE` | `FILE` only | `test_render_out_writes_only_the_named_file` |
| `archy install --target all` (global, the default) | the 9 files listed below, in your home directory | `test_global_install_writes_exactly_the_listed_files_in_home` |
| `archy install --target all --location local` | the 15 files listed below, in the project | `test_local_install_writes_exactly_the_listed_files_in_the_project` |
| `archy uninstall` | removes what install added to those files | `test_uninstall_removes_what_install_added` |
| `archy mcp` | `.archy/index.db` and `.archy/.gitignore` for the cache, plus the opt-in writes below | `test_mcp_tools_write_only_cache_and_baseline` |

Install, global (paths relative to your home directory):

```
.claude.json                       .codex/config.toml
.claude/settings.json              .config/opencode/opencode.json
.claude/archy-permissions.json     .continue/mcpServers/archy.yaml
.cursor/mcp.json                   .gemini/settings.json
.copilot/mcp-config.json
```

A global install writes no instruction block into a client-wide file such as
`~/.claude/CLAUDE.md`, because that file is loaded in every project. If an
earlier version wrote the block there, a global install removes it: it edits or
deletes that one file, leaving your own text as it was.

`CODEX_HOME` and `XDG_CONFIG_HOME`, when set, decide where the `.codex` and
`.config` files go instead. `CLAUDE_CONFIG_DIR` and `COPILOT_HOME` redirect
their clients' global files directly. Gemini uses `$GEMINI_CLI_HOME/.gemini/`.
See [the install guide](INSTALL.md) for the paths.

Install, local (paths relative to the project):

```
.mcp.json   CLAUDE.md   .claude/settings.json   AGENTS.md   opencode.json
.claude/archy-permissions.json
.codex/config.toml   .cursor/mcp.json   .cursor/rules/archy.mdc
.continue/mcpServers/archy.yaml   .continue/rules/archy.md
.github/mcp.json   .github/copilot-instructions.md   .gemini/settings.json   GEMINI.md
```

These lists are what a **clean** home directory or project gets. On an existing
setup, install edits those files in place; for the Cursor and Claude Code MCP
files, another server already in the file is kept through install and uninstall
(`test_install_and_uninstall_edit_an_existing_config_in_place`). By default
`archy install` only configures the agents it detects; `--target all` is what the test uses. The
Windows locations (`%APPDATA%`, `%LOCALAPPDATA%`) are not covered by a test.

A local install or uninstall refuses a path that a link takes outside the
project, names where it leads, and changes nothing for any client. A global
install follows your own links, as a dotfile manager needs.

An `archy` server entry that differs from the one archy writes is yours: install
leaves it as it is and says so (`--force` replaces it), and uninstall leaves it
in place; the same holds for an edited Continue `archy.yaml`.
`archy install` does not pre-approve `archy_snapshot`, the one tool that is not
annotated read-only, and a reinstall takes back the rule an older install added
(`test_a_reinstall_takes_back_a_snapshot_rule_archy_added`).
`.claude/archy-permissions.json` records the allow rules install added, so
uninstall removes only those and then deletes the record. A record that is a
link, or not a record, is never written or deleted.
(`test_a_customised_entry_and_an_earlier_allow_rule_survive_a_round_trip`)

## The MCP server

Every MCP tool except `archy_snapshot` is annotated read-only. The server keeps
`.archy/index.db` warm and refreshes it when your files change. It starts no
cache or watcher where discovery finds no modules. Before opening the cache it
creates `.archy/.gitignore` if absent. This file ignores itself and `index.db*`
(including SQLite sidecars), leaving history and snapshots available to git.
If you have your own `.archy/.gitignore`, the server leaves it alone and scans
without a cache. (`test_read_only_tool_keeps_the_cache_out_of_git`,
`test_read_only_tool_preserves_custom_ignore_rules`,
`test_no_cache_or_watcher_when_discovery_finds_no_modules`)

A comparison with a git ref also writes a temporary checkout in
the system temp directory and deletes abandoned ones, as described above.
`archy_score` is annotated read-only although `record=true`, which is off unless a
call asks for it, appends one row to `.archy/history.jsonl` (none when
`strict=true` and the gate fails). A client that
auto-approves read-only tools will not ask before that append.
`archy_snapshot` additionally writes `.archy/baseline.json` and is the only tool
not annotated read-only. A comparison with a ref runs `git diff` against a
copy of the index in the system temp directory (`archy-index-*`, removed when
the command ends; a killed run can leave it), so `.git/index` is left byte for
byte as it was; a copy that cannot be made is a refusal
([#1803](https://github.com/hslee16/archy/issues/1803)). Apart from those, no tool writes anywhere in the
project or your home directory. Deleting `.archy/` is always safe.

`.archy/` arrives with the repository, so archy refuses one that is a link, will
not write history or a baseline through a link inside it, and will not open a parse
cache that is a link or that git tracks. It says which. A committed
`history.jsonl` or `baseline.json` that is a regular file is used as usual.

## What this page does not claim

Known gap in the tests behind the claims above, tracked: the git check does
not look at flags after the subcommand
([#695](https://github.com/hslee16/archy/issues/695)).

Other limits:

- **Writes outside the project and your home directory** (for example the system
  temp directory) are not observed by the tests.
- **`archy conventions --emit-headers --write`** rewrites the derived header
  block inside your source files. It is opt-in and has no test on this page;
  `--check` is the read-only form.
- **`archy simulate` and `archy contracts`** are not in the read-only list
  above, because the test matrix does not run them.
- **Third-party dependencies** (`networkx`, `pydantic`, `click`, `tree-sitter`,
  `mcp`, `watchdog`, and `import-linter` with the `contracts` extra) run
  inside archy's process. The runtime test shows none opens a connection on the
  paths it exercises; it does not audit their code.
- **Release checksums.** PyPI publishes a SHA-256 for the wheel and the sdist on
  each file's page. archy publishes no separate checksum file.

## Custom contract types

`archy contracts`, `--contracts` and the matching MCP tools hand the work to
import-linter. A `contract_types` entry in its config names Python classes that
import-linter imports and runs, so archy refuses such a config by default. To use
your own contract types in a project whose code you trust, set
`ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES=1` in the environment that runs archy. Only the
environment is read, so the analysed project cannot switch this on.

A contracts run also reads source files itself. It is refused over a pipe, a device
or an oversized file. A link to an ordinary file outside the project is followed
there, unlike in a scan, so its module name and imports can appear in the result.

The MCP tools take `config_path`, `contracts_config_path`, `baseline` and
`baseline_path` only inside `path` or the repository that holds it. The CLI takes
them from anywhere.

## Repositories you do not trust

archy assumes the repository it analyses may be hostile. It refuses or skips the
following, and says why:

- **Source files** that are pipes or devices, larger than 32 MiB, or links leading
  outside the scanned directory are not read. They stay in the graph as modules and
  are listed as unparsed.
- **`archy.yaml`** found by discovery must be a regular file of at most 1 MiB inside
  its repository. A `--config` you name yourself may live anywhere. Layer and file
  globs are limited to 512 characters.
- **The container image** marks every directory safe for git
  (`safe.directory '*'`), because it runs as root and a mounted checkout is the
  host user's. git therefore reads a mounted repository's configuration there,
  under the same switches as everywhere else (next item).
- **git** runs with fsmonitor, hooks, external diff, textconv, signature checks and
  git-lfs, configured hooks and the repository's own filters switched off, and never fetches. A partial clone that
  is missing an object gets an error, and files that rely on a repository filter
  (git-crypt, git-lfs) are read as stored. An untouched git-lfs file whose
  timestamp changed can be listed as changed.
- **Contracts** locate your root packages without importing them, and nothing else
  in the repository is importable during the run. **Custom contract types** are
  your code, so they need `ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES=1`, which puts the
  repository on the Python path.
- **File names** holding a line break or other control character, or reading as a
  CI log command, are left out of the scan with a warning.
- **Contracts config files** found by discovery follow the `archy.yaml` rule above.
- **`.archy/`** and **local install** targets that a link takes elsewhere are refused,
  as is `snapshot --out` through a link leaving its directory.
- **MCP path arguments** must stay inside `path` or its repository.

Two things archy cannot cover. A `.archy/index.db` that arrives in a tree with no
`.git` (an archive you unpacked) is indistinguishable from archy's own, so delete
it before scanning. And `python -m archy` run from inside a repository lets Python
import that repository's files; use the `archy` command.

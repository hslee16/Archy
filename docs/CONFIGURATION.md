# Configuration: `archy.yaml` and contracts

How to declare your architecture and how `archy check` and `archy contracts` judge it. Exit codes and PR annotations are in [`docs/CI.md`](CI.md#exit-codes).

`archy check` reads `archy.yaml` from the repo root and exits 1 on any violation.

```bash
archy check path/to/project
archy check path/to/project --format json
archy check path/to/project --config custom.yaml
archy check path/to/project --format github   # in CI: annotate each violation on the PR diff
```

## Limits

Unreadable or oversized sources are skipped and listed as unparsed, a discovered `archy.yaml`
must be a regular file of at most 1 MiB inside its repository, and globs are limited to 512
characters: see [SAFETY.md](SAFETY.md#repositories-you-do-not-trust).

### Symlinked `.py` files

A `.py` symlink to a file the scan also reads is another name for that file's module,
not a module of its own. `pkg/alias.py -> real.py` adds no `pkg.alias`, and an import of
`pkg.alias` is an edge to `pkg.real`. Three kinds of link stay modules: a package's
`__init__.py`, a link named `test_*.py`, `*_test.py` or `conftest.py` (pytest collects
those by name, so `archy affected` selects them at their own path), and a link to a file
outside the project, which is named for where it sits and whose source is not read (two
such links to one outside file are one module, and the second its alias).

A file that is several modules is still one file: `duplicates` and `coupling` report it
as the module that sits at it. When only links to it are modules, they report the
package (each package, in `coupling`, when two share an `__init__.py`) before a
test-named link. Links of equal standing (two test-named links to one outside file) are
each reported. `score` counts its functions once for each module.

Known limits:

- **Use the module's name in `archy.yaml` and `simulate`, not the link's.** A layer
  pattern that names only the link (`pkg.alias`) matches nothing, and `check` reports
  that layer as empty. `simulate --add app.x:pkg.alias` reports `pkg.alias` as
  unresolved. A path (`pkg/alias.py`) works in `simulate`, because a path is followed to
  the file.
- **Relative imports are read where the file is, not where the link is.** With
  `svc/base.py -> ../common/base.py` and `from . import config` in it, Python gives
  `import svc.base` the module `svc.config`, and archy records `common.config`. A change
  to `svc/config.py` then selects no test through `svc.base`. Test-named links and
  linked `__init__.py` files are read where they sit, so they do not have this limit.
- **A link that is a test only by its directory or by `affected --filter` is still an
  alias.** `tests/case.py -> ../suites/checks.py` is not selected, though an ordinary
  file `tests/case.py` would be: only the file name decides, as it does for pytest, and
  module names are decided before any filter is read. Name such a link `test_*.py` or
  `*_test.py`.
- **An edit to a file outside the project is not a change to the link.** With
  `pkg/linked.py -> ../../shared/real.py`, `affected --since` lists `pkg.linked` when the
  link itself is added or pointed elsewhere. It does not when only `shared/real.py` is
  edited, even in the same repository, because that path is outside the project.
- **One file that is two packages gets two headers.** When `a/__init__.py` and
  `b/__init__.py` link to one file, `conventions --emit-headers` has a header for each
  and the file holds one. Where the two differ, `--write` puts in one of them and
  `--check` then reports the other as stale, so headers cannot be kept on such a file.
  `affected`, `impact` and `coupling` treat a change to that file as a change to both
  packages.

### Names that are not ASCII

An import's name is read the way Python reads an identifier (NFKC), so however a source
file composes `pké`, or if it writes a name in fullwidth letters, it names one module. A
module is named from its path exactly as the disk holds it. On macOS a directory can be
decomposed on disk while git commits it, and imports spell it, composed; the scan then
sees two different names, as Python on that machine does (#1840).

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

A forbid rule may say why it exists, and `check`, `diff` and `simulate` show the text with the violation:

```yaml
forbid:
  - from: domain
    to: infra
    reason: domain code must run without a database
```

`archy contracts` and `check --contracts` show it under a broken contract derived from the rule, and every derived contract carries it as `reason` in the JSON and MCP output. Editing a `reason` does not weaken the rule, so `diff --strict` does not report it.

**Unknown keys are errors.** A key `archy.yaml` does not read, at any level, is refused rather than ignored: `forbidden:` for `forbid:` used to print "No layer violations" and exit 0, because a rule that cannot fire looks exactly like a clean codebase. The error names the key, the closest allowed spelling when there is one, and the allowed keys. Top level: `layers`, `forbid`, `required`, `exclude`, `roots`, `sdp`, `max_modules`, `min_layers_present`, `exclude_type_checking_imports`, `affected` (see [Affected tests](CLI.md#affected-tests-ci-gating)); `affected` takes `run_all_when_changed`; a layer takes `modules`; a forbid entry `from`, `to` and `reason`; a required entry `source`, `must_reach`, `reason` and `within`; `sdp` takes `enabled`, `tolerance` and `mode`. `exclude:` matches whole directory names (`generated`), never paths or globs, so an entry containing `/`, `\`, `*`, `?` or `[` is refused too.

**Pattern syntax.** Dotted-name globs: `*` matches one segment, `**` matches zero or more. `myapp.domain.**` covers the package itself and every descendant, whereas a bare `myapp.domain` matches that one module exactly and silently leaves its submodules unlayered (import-linter contracts, by contrast, match a named package together with its descendants; a contract derived from `archy.yaml` that is wider than its rule for this reason says so in a warning). `archy check` flags the bare form when it leaves descendants out; see Coverage below. A layer pattern may start with `**.` to mean "this package wherever it sits" (`**.services.**` matches `services`, `conduit.services.user`, not `myservices.x`); `archy contracts` cannot derive import-linter contracts from such a layer, so it refuses with a message when a `forbid` rule uses one. Modules must belong to at most one layer.

**Layers that name a third-party package.** `orm: {modules: ["sqlalchemy.**"]}` is a real layer: `forbid: [{from: domain, to: orm}]` fires on a direct import, the layer counts toward `layers present` and `min_layers_present`, and `archy contracts` evaluates it. Edges into such a layer are reported as a separate "internal-to-external" count (`external_edges_governed` in the JSON and MCP coverage), apart from the internal edge ratio. Only the top-level name exists in the graph, because every external import collapses to its package, so write `sqlalchemy.**` or `sqlalchemy`; a deeper pattern such as `sqlalchemy.orm.**` (in a layer or a `required:` rule) can never match and is refused with that suggestion. An external layer can be the target of a forbid rule but not its source: `archy check` refuses a source layer that matches only external packages, and `archy contracts` refuses one that names an external package.

**Every third-party package (`external: true`).** A list of packages is complete only on the day it is written. To say "the domain imports nothing outside this project and the standard library", declare the open set:

```yaml
layers:
  domain: {modules: ["app.domain.**"]}
  allowed: {modules: ["typing_extensions"]}   # named elsewhere, so not in third_party
  third_party: {external: true}
forbid:
  - {from: domain, to: third_party, reason: domain code is framework-free}
```

The layer holds every imported top-level name that is neither the project's own, in the standard library of the Python running archy, nor claimed by another layer. Only one layer may be open, and it cannot be the `from` side of a rule. `archy contracts` checks the rule transitively.\n\nWhat archy cannot resolve to the project counts as third-party: an `exclude`d directory, a script imported through `sys.path`, an unresolved namespace package. Claim such a name in another layer to allow it. Only a pattern that starts with a package name claims one; a `**.` pattern is about your own modules. `diff --strict` reports a pattern that newly takes a package out of the open layer. Replacing an explicit list with `external: true` reads as narrowing the old patterns, so regenerate the baseline when you switch.

**Required reach (`required:`).** The inverse of `forbid:`. A forbid rule catches an edge that should not exist; a required rule catches one that should exist and does not, which forbidding cannot express:

```yaml
required:
  - source: "app.commands.*"
    must_reach: app.core.database.model_registry
    reason: standalone entrypoints need the full mapper registry
```

Every module matching `source` must **transitively** reach `must_reach`, counting the implicit package-`__init__` import Python guarantees (importing `a.b.c` runs `a/b/__init__.py` first). So one import in `app/commands/__init__.py` satisfies the rule for every command module, which is usually the correct fix -- a direct-import rule would report all of them as violations *after* that fix. An import under `if TYPE_CHECKING:` never runs, so it satisfies no `required:` rule; a violation that only such imports would satisfy says so. (`exclude_type_checking_imports` is about cycles and does not change this.)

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

A file that does not parse cleanly (a half-written edit, say) is named the same way: every command that parses the project warns on stderr (`health` and `conventions` name it in their own report instead), `check` and `diff` with `--format github` annotate it as a warning, and `check`, `cycles`, `score`, `diff`, `impact`, `affected`, `simulate` and `dsm` carry it as `unparsed_files` in JSON and over MCP, as does the `archy_snapshot` payload. `diff --since` also lists the files that did not parse cleanly at the ref, in `base_unparsed_files`, and `dsm --diff` does the same for the saved DSM. The parser recovers what it can, so edges from that file may be missing; no verdict or exit code changes. Python 3.15 `lazy import` is still reported this way ([#526](https://github.com/hslee16/archy/issues/526)).

Add an optional `exclude:` list of directory basenames for anything else (codegen output, vendored code) to skip. Each name is matched anywhere in the project tree. An entry that names no directory (a dotted name, a typo, the wrong case) is warned about when you scan the directory holding `archy.yaml`, and listed as `unmatched_excludes` by `check` and `score` (JSON and MCP):

```yaml
exclude:
  - baml_client
  - generated
```

A name you exclude yourself is an explicit choice and is skipped unconditionally, whether or not the directory is a package.

A directory that is not always there (a gitignored cache a script creates, a clone a benchmark makes) goes in `exclude_if_present:` instead. It is excluded in the same way when it exists, and nothing is said when it does not, so a clean checkout and CI do not warn about it:

```yaml
exclude_if_present:
  - bench_cache
  - repo_cache
```

Use `exclude:` for a directory that should exist, so that a typo in it is still reported. A name cannot be in both lists. `diff` reads the two lists as one: a name added to either is reported as a rule change (`exclude <name> added since ...`), and a name moved from one to the other is not.

`exclude:` applies to every analysis (`graph`, `cycles`, `score`, `check`) and the equivalent MCP tools, and the `archy mcp` watcher uses the same predicate as a cold scan, so the two cannot disagree about what is in the project.

**Scan-size guard (`max_modules:`).** archy refuses to *start* a scan of a tree with more modules than a ceiling, so a stray vendored, cache, or generated directory that the named `exclude:` skips do not cover cannot silently wedge a scan for minutes. The default (10,000) sits well above the largest real projects; a scan that trips it stops with a message pointing at `exclude:` / a narrower path. `conventions` (including `--module` and `--emit-headers`), `brief`, and their MCP tools apply this ceiling before parsing too. Override or disable it:

```yaml
max_modules: 25000   # raise the ceiling for a genuinely large monorepo
# max_modules: 0     # disable the guard entirely
```

**Smell thresholds (`health:`).** `archy health`, `snapshot` and `diff` flag the seven smells at CodeScene's Python thresholds. A `health:` block changes them, per smell and project-wide: `threshold` is the smallest value flagged (for `Overall Code Complexity`, the largest mean that is not: 4 by default), and `enabled: false` switches the smell off. There are no weights. A raised threshold or a switched-off smell is never silent: `archy health` lists it as `loosened:` (and `loosened` in JSON and MCP) with the default it replaces. A lowered threshold flags more and is not a loosening. A smell name that matches none is refused with the nearest names. A baseline taken under other thresholds is not compared: `diff` gives no smell verdict, names each smell set differently, and says to re-take the snapshot.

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

A `paths:` section starts from the project-wide limits and changes only what it names (`enabled: true` switches a smell back on). Globs are relative to the directory holding `archy.yaml`, use `*`, `**` and `?`, and a glob that matches no Python file, or only files an earlier glob claims, is refused, since a section that cannot apply looks exactly like one that works. Each loosened rule in a section is listed with its glob (`tests/**: Large Method: ...`). Changing any limit or section after a `snapshot` makes `diff` refuse the smell comparison and name the section.

**Namespace packages (`roots:`).** archy discovers packages by walking `__init__.py` files. PEP 420 namespace packages (no `__init__.py`) are invisible by default. Declare them as roots so descendants get qualified names:

```yaml
roots:
  - app           # `app/main.py` becomes `app.main`
  - src/service   # `src/service/db.py` becomes `service.db`
```

Roots are relative to the scanned directory (the PATH argument), including when archy finds `archy.yaml` in a parent directory or `--config` points elsewhere. `health` names no modules, so it also runs on a part of the project that holds none of the roots. A root names the package directory itself, not the directory that contains it: `src/service` makes `service.db`, while `src` would name `src.service.db`. This is the opposite of how `PYTHONPATH` entries work.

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
# No layer violations, but this config governs 0 of 1 internal edges (0%), so no forbid rule has an edge to judge (config: /path/to/project/archy.yaml).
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

archy enforces its own architecture this way; see [`archy.yaml`](../archy.yaml) at the repo root and the `archy check .` step in `.github/workflows/ci.yml`.

**Imports under `if TYPE_CHECKING:` and `forbid`.** A `forbid` rule counts an import that only a type checker runs, and the report marks it `(TYPE_CHECKING only)` (`type_checking_only: true` in JSON and `archy_check`). To leave those out, set the key below. It applies to `forbid` and to the contracts derived from it, and to nothing else; `exclude_type_checking_imports` still means cycles only.

```yaml
forbid_exclude_type_checking_imports: true   # default: false
```

With it on, `archy check` says how many violations it left out (`type_checking_violations_excluded`). An edge that a runtime import also supports is still refused.

**Stability check (`sdp:`).** Optionally enable Robert Martin's Stable Dependencies Principle: a module should not import one that is *less stable* than itself. Stability is `I = Ce / (Ce + Ca)` where `Ce` is outgoing internal imports and `Ca` is incoming, so `I = 0` means "depended on, depends on nothing" (most stable) and `I = 1` means "depends on lots, nothing depends on this" (least stable).

```yaml
sdp:
  enabled: true
  tolerance: 0.0   # ignore violations within this I gap; default 0
  mode: error      # 'error' fails the gate (default); 'warn' reports but exits 0
```

A block that sets `mode` or `tolerance` without `enabled` is refused. `archy check` JSON and `archy_check` carry `sdp_enabled`, so an empty `sdp_violations` can be told from a check that never ran. So do a full snapshot file (a `--findings-only` file records no SDP at all), `archy diff`, `archy simulate` and `archy score --compare-to` in JSON, and `archy_snapshot`, `archy_diff`, `archy_simulate` and `archy_score`'s `comparison`. `diff` and `score --compare-to` also carry `baseline_sdp_enabled` (null when the baseline does not say), and when the baseline checked SDP and `archy.yaml` no longer does, they compare nothing and say so rather than calling every baseline violation resolved.

When enabled, `archy check` flags every internal import edge whose target's `I` strictly exceeds the source's (plus tolerance). Per-module `I` is also surfaced in `archy graph --format json` whether or not `sdp:` is enabled, so you can audit before turning enforcement on.

**Gradual adoption.** Existing codebases will often have SDP violations on day one. Set `mode: warn` to report violations in the output (and `archy_check`'s `sdp_violations` payload) without failing the gate, then flip to `mode: error` once the count is at zero. Layer-rule violations always fail the gate regardless of `sdp.mode`.

## Transitive contracts (`archy contracts`)

`archy check` only sees direct edges. `archy contracts` wraps [import-linter](https://import-linter.readthedocs.io/) so the same layer story is enforced *transitively* (A → B → C still counts as A reaching C). It is the strictness upgrade for projects whose layers leak through indirect paths.

```bash
pip install 'archy[contracts]'
archy contracts path/to/project
archy contracts path/to/project --format json
```

On Python 3.11 and later this installs import-linter up to 2.18. On 3.10 it stops at 2.15, because import-linter 2.16 dropped 3.10, so the `private_modules` contract type needs Python 3.11 or later.

A contract whose options import-linter rejects (a missing `source_modules`, a malformed module name, and from 2.16 an option it does not recognise) is a config error naming the contract, not a skipped contract. Upgrading to 2.16 can therefore turn a config that ran before into a refusal.

`archy check --contracts` runs this same transitive verdict inline, nested under the check output. It never changes `check`'s own exit code: a flag that can turn a passing check into a failing one because an optional dependency is absent would be unsafe to leave on in CI. Use the standalone `archy contracts` when the transitive result should itself gate the build.

**A kept contract is not automatically protection.** A contract whose module expressions match nothing in the graph holds no matter what the code does, so `all_kept` calls it kept while nothing was ever checked. `archy contracts` exits non-zero on `verified` (evaluated *and* held), not on `all_kept`, and `archy check --contracts` reports `transitive_checked: false` for the same reason: a rule that could not have failed was not evaluated. The text output marks such a contract `??` rather than `OK` and names the expressions that matched no module; `--format json` adds top-level `verified` and `unverifiable` alongside `kept`/`broken`, and per-contract `matched_nothing` and `unmatched_expressions`. A config that is present but defines no contract (an `.importlinter` with no contract sections, an `archy.yaml` with no `forbid:` rules) is not verified either: `verified` is false, `unverified_reason` names the config, and `archy contracts` exits non-zero. A `.importlinter` `type = layers` contract needs no such flag: import-linter itself refuses to run when a required layer's module is absent, which archy reports as a config error, and an optional layer (written `(name)`) is absent by design.

**Directories the engine does not read.** import-linter's engine (grimp) skips a directory with no `__init__.py` once it is inside a regular package, so a path through it is invisible and the contract is reported as kept. `archy contracts` and `check --contracts` list those directories (`unscanned_dirs` in JSON and the MCP payload; one `# N directory not visible to the contracts engine` line in text). It is a note on the verdict and does not change `verified` or the exit code, since a stray scripts or fixtures directory would otherwise fail every existing gate. Add the `__init__.py` to bring the modules under the contract.

**Literal dynamic imports.** grimp does not record `importlib.import_module("a.b")` or `__import__("a.b")`, while archy's graph does. Each contract that is kept is therefore checked a second time with those edges added, and is reported broken when a forbidden path runs through one, with a warning saying so. Only a literal name archy itself resolves is added: under an `__init__.py` above the root package it knows the module by a longer name and the hop is missed. If archy cannot scan the tree, each kept contract says the literal imports were not checked and `verified` is `false`. To allow one, name it in `ignore_imports` and set `unmatched_ignore_imports_alerting = warn`: on its default import-linter rejects an entry it cannot match on its own graph.

**Config resolution.** `archy contracts` reads, in order:

1. The `--config` argument if passed.
2. In the project root, a `[importlinter]` section in `setup.cfg`, else `.importlinter`, else `[tool.importlinter]` in `pyproject.toml`, else `importlinter.toml` (the same order as `lint-imports`; import-linter reads `importlinter.toml` from 2.18, and with an older one installed archy refuses the file with that reason instead of passing over it): the **canonical** contracts config.
3. `archy.yaml`: best-effort fallback. `archy contracts` reads the one in the project root; `check --contracts`, `brief --contracts` and the MCP tools derive from the config they checked against (`--config` / `config_path`, or the one discovered above PATH). Each `forbid:` rule becomes one Forbidden contract checked transitively. Emits a `UserWarning` because this path cannot express `ignore_imports`, so any legitimate transitive edge (e.g., a service layer reaching `psycopg` *through* a sanctioned `app.libs.db.*` module) will be reported as a violation with no way to whitelist it.

Whichever config is used, the run is refused when import-linter would load a root package from somewhere other than the copy under PATH (an install, another checkout), since that verdict would be about other code. With a config file (1 and 2), a copy loaded from under PATH (not from a virtualenv there) is accepted. One loaded from elsewhere is refused when PATH is inside that package, or holds a top-level package of that name (a folder with `__init__.py`, so a namespace package is not compared this way) outside virtualenvs, hidden folders and `tests`, `fixtures`, `vendor` or `examples` folders; a root PATH does not hold is left to import-linter.

Two configs, one concern each:

- **`archy.yaml`** owns layer definitions, direct-edge gating (`archy check`), required-reach rules (`required:`), `sdp:`, `exclude:`, and `roots:`.
- **`.importlinter`** owns transitive contracts: all six contract types (Forbidden, Layers, Independence, Protected, AcyclicSiblings, PrivateModules) and `ignore_imports` whitelists.

When an import-linter config is present, `check --contracts` and `brief --contracts` run its contracts, not the `forbid:` rules in `archy.yaml`. The output names the file the contracts came from (`contracts.source`, with `contracts.derived_from_archy_yaml`), and if `archy.yaml` declares `forbid:` rules, `transitive_checked` is `false` with a reason saying those rules were not evaluated transitively.

Reach for `.importlinter` as soon as you need transitive enforcement at all; the archy.yaml fallback is a zero-config onramp, not a feature target. See the [Flask `.importlinter` example](../bench/fixtures/flask_realworld.importlinter), and the [import-linter contract types reference](https://import-linter.readthedocs.io/en/stable/contract_types/) for the full grammar. Custom `contract_types` are refused unless `ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES=1` is set, because loading them runs code ([SAFETY.md](SAFETY.md#custom-contract-types)).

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

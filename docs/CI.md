# CI integration

Running archy as a gate: the GitHub Action, the pre-commit hooks and the ratchet for codebases that already have findings. To keep a score trend across merges, see [`docs/SCORE_TREND_CI.md`](SCORE_TREND_CI.md).

## Exit codes

Every gate command uses the same three: `0` nothing to report, `1` a finding (a violation, a new cycle, a score drop), `2` archy could not check (a config error, an unresolvable `--since` ref, a missing or malformed baseline, a scan over `max_modules`, a root that cannot be read). Before the release that carries #1189, several of the `2` cases exited 1, so a script that tested for exactly `1` to mean "findings" should now treat `2` as a separate "could not check". CI that fails on any non-zero code, including the GitHub Action and the pre-commit hooks, is unaffected.

## Checkouts and custom contracts

archy never fetches, so check out with the history `--since` needs rather than a blobless or
partial clone. A contracts config with `contract_types` needs
`ARCHY_ALLOW_CUSTOM_CONTRACT_TYPES=1` in the job environment; set it only if the job does not
run on untrusted pull requests. Details: [SAFETY.md](SAFETY.md#repositories-you-do-not-trust).

## Annotations on the pull request diff

`--format github` (also on `archy diff`) prints one GitHub workflow command per finding before the usual text report, so a PR shows each new violation, cycle and required-reach failure (on `archy check`, also each SDP violation when `sdp.mode` is `error`, and a `min_layers_present` shortfall as an error with no file; on `archy diff`, each new SDP violation as a warning) at its import line from a read-only job. A file that did not parse cleanly gets a warning annotation on both, which fails nothing. Paths are anchored to the git top-level (or `GITHUB_WORKSPACE` when there is no git repo, else the working directory) so annotations match the repository files even when running from a subdirectory. GitHub shows 10 annotations per level per step; past that the last annotation says how many were not shown and the rest are printed as plain lines. On `archy diff` the annotations are errors under `--strict` and warnings otherwise; a refused strict verdict is annotated as an error too, so a red check never has no annotation. Under `--strict` four kinds stay warnings, because they do not fail the run: a cycle the ratchet carries (it sits inside one baseline cycle), a new SDP violation, a smell without `--strict-smells`, and a file that did not parse cleanly. The Action's `check` and `diff` commands use it.

## GitHub Action

archy ships a composite action you can drop into any workflow:

```yaml
- uses: hslee16/archy@v0.74.0
  with:
    command: score      # score | check | cycles | diff | history
    path: .
    strict: "true"      # fail on regression (score) or any cycle (cycles)
```

Inputs (all optional unless noted):

| Input | Default | Notes |
|---|---|---|
| `command` | `score` | `score`, `check`, `cycles`, `diff`, or `history` (see [`docs/SCORE_TREND_CI.md`](SCORE_TREND_CI.md)) |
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
| `comment` | `false` | `score` with `compare-to`: also keep the report as one sticky comment on the pull request, updated in place (marker `<!-- archy-score-compare -->`). The comment it updates starts with the marker and was written by `token`'s own account: with the default token, `github-actions[bot]`; with a personal token, that account; with a GitHub App's token, which cannot name its own account, any bot. Another person's comment is never edited, and neither is one that only quotes the marker. Needs `pull-requests: write` on `token`; on a fork PR the read-only token cannot write, so it warns and the job summary still has the report |
| `record` | `false` | `score`: append result to `.archy/history.jsonl` unless the strict gate fails. `history`: record this commit's score on the history branch (merges only; a pull request never records) |
| `config` | (auto) | `check`: path to `archy.yaml` |
| `python-version` | `3.12` | The Python archy is installed on and runs with. It must be one archy supports (3.10 or newer). What counts as a standard-library import follows this interpreter, so pin it if your score must not move when the default does |

## Pre-commit hook

Add to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/hslee16/archy
    rev: v0.74.0
    hooks:
      - id: archy-check          # layer rules from archy.yaml
      - id: archy-score-strict   # regression gate against last same-scope score
      - id: archy-cycles         # fail on any import cycle
      - id: archy-no-new-cycles  # fail only on cycles/violations the baseline lacks
      - id: archy-no-new-cycles-since-head  # no baseline file: fail on what the uncommitted work adds to HEAD
```

`archy-score-strict` reads `.archy/history.jsonl`; commit a baseline first with `archy score . --record`.

## Adopting on a codebase that already has cycles

`archy-cycles` fails on any cycle, so on most existing codebases it fails on day one, and a gate that always fails gets deleted. Use the ratchet instead: commit the findings you have today, then fail only on new ones.

```bash
archy snapshot . --findings-only --out archy-baseline.json
git add archy-baseline.json
```

To have the committed file compare function smells too, add `--with-smells` (`archy snapshot . --findings-only --with-smells --out archy-baseline.json`). It is opt-in because a function's body fingerprint changes on every edit, so the file changes more often; without it `diff --baseline` reports smells as not compared. A baseline taken under other `health:` thresholds is not compared: `smells.not_compared` names the differing thresholds.

Fixing a finding does not remove it from the committed file, so it could come back later and pass as carried. When `diff --baseline` finds findings the file records that no longer exist it says so (`# stale baseline:` in text, `stale_baseline` in `--format json` and in the `archy_diff` payload, with the command to run) and does not change the exit code. `archy snapshot . --shrink-only --out archy-baseline.json` rewrites the file without them and never adds a finding; it leaves recorded function smells as they are.

No baseline file is needed on a pull request: the Action's `command: diff` with no `archy-baseline.json` in the repository compares against the merge base of the pull request and its base commit (`since: base`), or against any ref you give as `since`. A checkout that cannot reach the merge base is refused with the `fetch-depth: 0` line to add, never passed; use `fetch-depth: 0` on `actions/checkout`. Locally, the `archy-no-new-cycles-since-head` hook runs `archy diff . --strict --since HEAD`.

A snapshot also records what shaped its graph (`scan`: a graph-semantics number). When a baseline was written under different semantics, because a release changed how imports resolve or how the graph is scored, `diff` says so (`# baseline scan:` in text, `scan_mismatch` in `--format json` and the `archy_diff` payload) so a cycle or score change that comes from archy rather than from your code is not read as a regression. It is a note and changes no exit code; a baseline written before this existed records nothing and gets no note. Regenerate the baseline to compare like with like.

With `diff --since REF`, the report opens with how many Python files differ from the ref (`since_change` in `--format json` and the `archy_diff` payload), and says `no Python files differ from REF; there was nothing to compare` when it is zero, so a run before the edit was saved, or against the wrong ref, does not read as a clean change. When only `archy.yaml` changed, it says `no Python files differ from REF, but archy.yaml does`.

Then use the `archy-no-new-cycles` hook, or `archy diff . --strict --baseline archy-baseline.json` in CI (the Action's `command: diff`). It exits 1 on a cycle, `archy.yaml` layer violation or `required:` reach violation the baseline does not carry, names the closing import edges as `path:line`, and never fails on score. The file is sorted and has no score, line numbers or SDP violations (their instability ratios move with unrelated edits), so regenerating it after paying down debt gives a reviewable diff.

What counts as new: a cycle among modules outside every baseline cycle, an existing module pulled into a cycle, or two baseline cycles merged. Shrinking or splitting a cycle passes, and so do renames, a new file joining an existing cycle, and a new import between two modules already in the same cycle. A carried cycle that now holds modules the baseline never saw still passes, but the PASS line names them (`a carried cycle holds 2 module(s) not in the baseline: ... (4 modules; the baseline's had 2)`), and `--format json` and the MCP payload list them under `strict.grown_cycles`. `--strict` needs `--baseline` or `--since`, and refuses `.archy/baseline.json` even when named, because `archy snapshot` and the MCP `archy_snapshot` tool overwrite it; a git ref cannot be overwritten, which is why `--since` is allowed. New findings are rare on a mature codebase (0.66% of commits in archy's own measurement), so treat this as cheap insurance that keeps the gate installed, not as a regression detector.

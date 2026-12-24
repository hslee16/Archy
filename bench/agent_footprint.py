"""Agent-footprint minimal-pair bench (#259).

Runs a coding agent (Claude Code, headless) on before/after variants of a repo
and measures its token footprint and file revisitation on a fixed task. See
`docs/SPEC_AGENT_FOOTPRINT_BENCH.md` for the full protocol, metric definitions,
and the anti-theater guardrails this harness must honor.

Three layers, deliberately split:

* `footprint_transcript.parse_transcript` is the **deterministic core**: a
  persisted Claude Code session `.jsonl` transcript -> token sums and file-touch
  metrics. It invokes no agent and is unit-tested in
  `tests/test_agent_footprint.py` against a synthetic fixture.
* `footprint_report` holds the run records, paired statistics and results table.
* `run_variant` / `run_pair` here are the **live runner**: they invoke `claude -p`
  headless, copy the persisted transcript, and run the repo's test suite as the
  regression gate the paper lacks. They need a working `claude` CLI (any auth:
  an API key or a subscription login, so a logged-in Claude Code session runs
  them with no key) and real agent time, so they run only when this file is
  executed directly, never in CI.

Sweep scripts are run as `python bench/agent_footprint.py`, so `bench/` is on
`sys.path[0]`; keep imports self-contained.

archy:owns        Brief, Cell, Study, VariantPair, check_variant_provenance, run_arm_c,
                  run_pair, run_variant
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from footprint_report import (
    FootprintRecord,
    drift_spearman,
    load_records,
    results_table,
    sign_test_p,
    summarize,
)
from footprint_transcript import (
    ParsedTranscript,
    _canonical_touch_path,
    load_file_map,
    parse_transcript,
)
from pydantic import BaseModel, ConfigDict

__all__ = [
    "Brief",
    "Cell",
    "FootprintRecord",
    "ParsedTranscript",
    "Study",
    "VariantPair",
    "_canonical_touch_path",
    "check_variant_provenance",
    "drift_spearman",
    "load_file_map",
    "load_records",
    "parse_transcript",
    "results_table",
    "run_arm_c",
    "run_pair",
    "run_variant",
    "sign_test_p",
    "summarize",
]

# Default tool surface handed to the agent; pinned so the two variants see an
# identical, reproducible tool set (spec section 10).
DEFAULT_ALLOWED_TOOLS = ("Read", "Write", "Edit", "Bash", "Grep", "Glob")


class Study(BaseModel):
    """What every run of one study shares."""

    model_config = ConfigDict(frozen=True)

    task_prompt: str
    n: int
    model: str
    artifact_dir: Path
    test_cmd: tuple[str, ...] | None = None
    allowed_tools: tuple[str, ...] = DEFAULT_ALLOWED_TOOLS
    reset_repo: bool = True


class Cell(BaseModel):
    """What distinguishes one agent run from the others in its study.

    `prompt_prefix` is the #289 arm-C injection (spec section 14.4): the archy
    brief is prepended to the task so its tokens land inside the run's own
    `input_tokens` (and thus `pre_edit_input_tokens`), making the net-accounting
    guard structural rather than bolted on (spec section 14.6). Arm A passes "".
    """

    model_config = ConfigDict(frozen=True)

    variant: str
    run_index: int
    repo_dir: Path
    baseline_failed: bool = False
    prompt_prefix: str = ""
    brief_tokens: int = 0
    file_map: dict[str, str] | None = None


class VariantPair(BaseModel):
    """The two checkouts of an A/B study, and B's file-equivalence map."""

    model_config = ConfigDict(frozen=True)

    a_dir: Path
    b_dir: Path
    b_file_map: dict[str, str] | None = None


class Brief(BaseModel):
    """The archy brief injected into arm C, and the tokens charged for it."""

    model_config = ConfigDict(frozen=True)

    text: str
    tokens: int = 0


# --- live runner (needs a working `claude` CLI; never invoked in CI) ---------


def _project_slug(repo_dir: Path) -> str:
    """Claude Code's on-disk project dir name for a working directory.

    Claude Code derives the `~/.claude/projects/<slug>/` dir from the resolved
    absolute path with *every* non-alphanumeric character collapsed to '-', not
    just '/': e.g. `/tmp/af_smoke` -> `-private-tmp-af-smoke` (the `_` becomes
    `-` too, and `/tmp` resolves to `/private/tmp`). Verified against a live
    headless run; the '/'-only version silently missed the transcript.
    """
    return re.sub(r"[^a-zA-Z0-9]", "-", str(repo_dir.resolve()))


def _locate_transcript(repo_dir: Path, session_id: str) -> Path:
    """Path to the persisted session transcript for a headless run."""
    return Path.home() / ".claude" / "projects" / _project_slug(repo_dir) / f"{session_id}.jsonl"


def _run_claude(repo_dir: Path, task_prompt: str, *, model: str, allowed_tools) -> dict:
    """Invoke `claude -p` headless in `repo_dir`; return the parsed JSON result.

    Isolation comes from `--setting-sources local`: only the project's own
    settings load, not the user/global CLAUDE.md / hooks / MCP, so the repo
    under test is the variable. (`--bare` would isolate more but breaks `-p`
    headless execution in a nested/sandboxed context, verified by a live run.)
    `claude` authenticates however it is configured: an ANTHROPIC_API_KEY or a
    subscription login, so no key is required inside a logged-in session.
    """
    cmd = [
        "claude",
        "-p",
        task_prompt,
        "--output-format",
        "json",
        "--model",
        model,
        "--dangerously-skip-permissions",
        "--allowedTools",
        ",".join(allowed_tools),
        "--setting-sources",
        "local",
    ]
    proc = subprocess.run(
        cmd, cwd=repo_dir, capture_output=True, text=True, stdin=subprocess.DEVNULL
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr[:500]}")
    return json.loads(proc.stdout)


def _reset_repo(repo_dir: Path) -> None:
    """Restore `repo_dir` to its pinned commit, discarding the last run's edits.

    Spec section 8 asks for a fresh checkout per run. The variants are real git
    clones pinned to their own HEAD (variant B's refactor is a commit on top of
    the pinned upstream commit), so hard-reset plus clean is that fresh checkout
    without re-cloning: run i+1 must not start from run i's edits, or every run
    after the first measures a different repo than the one under test.

    Note `-fdx` also removes an in-repo `.claude/`, so from here on a variant has
    no project-local settings for `--setting-sources local` to load. That is more
    isolation than spec section 10 describes, not less, but it is a real change in
    how the runs are configured and the variants must not rely on committed
    project settings.
    """
    subprocess.run(["git", "reset", "--hard", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "clean", "-fdxq"], cwd=repo_dir, check=True)


def _head_identity(repo_dir: Path) -> dict[str, str]:
    """HEAD's author, author date and subject, or empty strings if unavailable.

    Never raises: this feeds a diagnostic, and a diagnostic must not be the thing
    that aborts a run (an empty repo or a non-git dir would otherwise propagate a
    CalledProcessError out of `run_pair`).
    """
    # %aI/%cI, not %ad/%cd: the latter render per the repo's `log.date` config, so
    # `log.date = short` collapses a 14-hour gap to an identical string and date
    # parity silently stops detecting anything. ISO-strict is config-immune.
    # %B (full body), not %s: `git log -1` prints the body to the agent too, and
    # the body is where a description of the treatment actually hides.
    fmt = "%an <%ae>%n%aI%n%cn <%ce>%n%cI%n%B"
    proc = subprocess.run(
        ["git", "log", "-1", f"--format={fmt}"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    lines = proc.stdout.splitlines() if proc.returncode == 0 else []
    count = subprocess.run(
        ["git", "rev-list", "--count", "HEAD"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "author": lines[0] if lines else "",
        "author_date": lines[1] if len(lines) > 1 else "",
        "committer": lines[2] if len(lines) > 2 else "",
        "commit_date": lines[3] if len(lines) > 3 else "",
        "message": "\n".join(lines[4:]).strip(),
        "commit_count": count.stdout.strip() if count.returncode == 0 else "",
    }


def check_variant_provenance(variant_a_dir: Path, variant_b_dir: Path) -> dict:
    """Report how far variant B's HEAD advertises that the repo is instrumented.

    B carries the refactor as a commit on top of the pinned SHA, and the agent has
    `Bash`, so `git log -1` / `git blame` hand it whatever that commit says. In
    #282 the message was rewritten to look upstream but the author still read
    `archy bench`, because `git commit --amend` keeps the original author without
    `--reset-author`.

    Author *and* author-date parity are both checked: `git log -1` prints the date
    by default, so an upstream author with the run day's date leaks just as
    plainly (spec section 6). The subject cannot be validated automatically -- a
    careful "refactor: split the application base class" describes the treatment
    while matching every upstream convention -- so it is echoed verbatim for the
    operator to judge rather than keyword-matched, which was both false-positive
    prone ("invariant", "benchmark") and blind to the real leak.
    """
    a, b = _head_identity(variant_a_dir), _head_identity(variant_b_dir)
    leaks = []
    # Committer is checked as well as author because `--reset-author`, the remedy
    # the spec prescribes, does NOT reset the committer: `git log --format=fuller`
    # (or `git show --pretty=fuller`) still prints `archy bench` and the run day.
    # The argument for adding the author-date check applies one flag further.
    for field, label in (
        ("author", "author"),
        ("author_date", "author date"),
        ("committer", "committer"),
        ("commit_date", "commit date"),
    ):
        if b[field] != a[field]:
            leaks.append(f"{label} {b[field]!r} differs from A's {a[field]!r}")
    if b["commit_count"] != a["commit_count"]:
        leaks.append(
            f"HEAD is {b['commit_count']} commits deep against A's {a['commit_count']};"
            " `git log --oneline` and `git show --stat HEAD` expose the refactor"
        )
    return {
        "leaks": leaks,
        "variant_b_message": b["message"],
        "variant_a_head": a,
        "variant_b_head": b,
    }


def _warn_on_provenance_leak(variant_a_dir: Path, variant_b_dir: Path) -> dict:
    """`check_variant_provenance` plus a stderr warning; returns the verdict."""
    verdict = check_variant_provenance(variant_a_dir, variant_b_dir)
    for leak in verdict["leaks"]:
        print(
            f"warning: variant B's HEAD {leak}; `git log` leaks that B is"
            " instrumented. Re-commit B with --reset-author and the upstream"
            " author identity and date (spec section 6).",
            file=sys.stderr,
        )
    if verdict["variant_b_message"]:
        print(
            "note: the agent can read variant B's HEAD message in full"
            f" (`git log -1` prints the body too):\n{verdict['variant_b_message']}\n"
            "It must not describe the treatment.",
            file=sys.stderr,
        )
    return verdict


def _baseline_failed(repo_dir: Path, test_cmd: tuple[str, ...] | None) -> bool:
    """Whether the variant's own pristine suite is already red (spec section 7).

    A variant with a red baseline cannot be used to detect regressions, so this
    is measured once per variant before any agent runs and threaded into the
    per-run gate.
    """
    if test_cmd is None:
        return False
    _reset_repo(repo_dir)
    return subprocess.run(test_cmd, cwd=repo_dir, capture_output=True).returncode != 0


def _run_test_gate(repo_dir: Path, test_cmd: tuple[str, ...], baseline_failed: bool) -> bool:
    """Return True if the agent's output regressed the pre-existing suite.

    `baseline_failed` is whether the pristine variant's own suite was already
    red; a regression is a suite that passed at baseline but fails after the
    agent's edits. A variant whose baseline is already red cannot be used to
    detect regressions, so it returns False (and the caller should flag it).
    """
    if baseline_failed:
        return False
    passed = subprocess.run(test_cmd, cwd=repo_dir, capture_output=True).returncode == 0
    return not passed


def _agent_record(cell: Cell, study: Study) -> FootprintRecord:
    """Spend one agent run and turn its transcript and gate into a row."""
    prompt = study.task_prompt
    if cell.prompt_prefix:
        prompt = f"{cell.prompt_prefix}\n\n{prompt}"
    result = _run_claude(
        cell.repo_dir, prompt, model=study.model, allowed_tools=study.allowed_tools
    )
    session_id = result["session_id"]

    transcript = _locate_transcript(cell.repo_dir, session_id)
    study.artifact_dir.mkdir(parents=True, exist_ok=True)
    saved = study.artifact_dir / f"{cell.variant}_{cell.run_index}_{session_id}.jsonl"
    shutil.copy(transcript, saved)
    parsed = parse_transcript(saved, cell.file_map)

    regression = (
        _run_test_gate(cell.repo_dir, study.test_cmd, cell.baseline_failed)
        if study.test_cmd is not None
        else False
    )

    # Every field the parser and the record share is copied by name; `assistant_messages`
    # is the one parser field the row does not carry.
    return FootprintRecord(
        **parsed.model_dump(exclude={"assistant_messages"}),
        variant=cell.variant,
        run_index=cell.run_index,
        model=study.model,
        num_turns=int(result.get("num_turns", parsed.assistant_messages)),
        brief_tokens=cell.brief_tokens,
        duration_ms=int(result.get("duration_ms", 0)),
        total_cost_usd=float(result.get("total_cost_usd", 0.0)),
        task_completed=(result.get("subtype") == "success" and not result.get("is_error")),
        test_regression=regression,
        baseline_failed=cell.baseline_failed,
    )


def run_variant(cell: Cell, study: Study) -> FootprintRecord:
    """Run one agent task on one variant and return its footprint row."""
    if study.reset_repo:
        _reset_repo(cell.repo_dir)
    record = _agent_record(cell, study)
    # Append as we go: a full pair run is hours of live agent time, and a single
    # failed `claude` invocation raises out of the loop. Rows already paid for
    # survive in this file even when the process never reaches its final write.
    with (study.artifact_dir / "records.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record.model_dump()) + "\n")

    return record


def run_pair(variants: VariantPair, study: Study) -> list[FootprintRecord]:
    """Run the task n times on each variant, counterbalanced (A,B / B,A / A,B ...).

    Interleaving averages out slow drift in the service across the run;
    alternating which variant goes *first* additionally stops variant from being
    confounded with within-pair position (spec section 8). A single pair is not a
    result; n >= 10 is the floor, and an odd n leaves the design slightly
    unbalanced because one order gets the extra pair.
    """
    # Persisted, not just printed: a stderr line scrolls past in a multi-hour run,
    # and afterwards nothing in the artifacts would say whether B's history leaked.
    study.artifact_dir.mkdir(parents=True, exist_ok=True)
    provenance = _warn_on_provenance_leak(variants.a_dir, variants.b_dir)
    (study.artifact_dir / "provenance.json").write_text(json.dumps(provenance, indent=2))
    baseline = {
        "A": _baseline_failed(variants.a_dir, study.test_cmd),
        "B": _baseline_failed(variants.b_dir, study.test_cmd),
    }
    records: list[FootprintRecord] = []
    for i in range(study.n):
        # Counterbalanced, not just interleaved: running A first every pair
        # confounds variant with within-pair position. The #282 run did exactly
        # that and A's pre_edit_reads drifted upward across the run (Spearman
        # +0.78) while B's stayed flat, which flattered B on the metric of record.
        order = (("A", variants.a_dir), ("B", variants.b_dir))
        if i % 2:
            order = tuple(reversed(order))
        for variant, repo_dir in order:
            cell = Cell(
                variant=variant,
                run_index=i,
                repo_dir=repo_dir,
                baseline_failed=baseline[variant],
                # Only B's paths need mapping back; A's map is identity, so
                # both arms end up counted over the same pre-refactor surface.
                file_map=variants.b_file_map if variant == "B" else None,
            )
            records.append(run_variant(cell, study))
    return records


def run_arm_c(repo_dir: Path, brief: Brief, study: Study) -> list[FootprintRecord]:
    """#289 context-injection study: arm A (no brief) vs arm C (archy brief).

    Both arms run the identical task on the identical `repo_dir` at HEAD (spec
    section 14.2); they differ only by the brief prepended to arm C's prompt. A
    and C are interleaved and counterbalanced per run_index so neither slow
    service drift nor within-pair position is confounded with the arm (spec
    section 8), and the brief bytes are persisted alongside the transcripts so the
    injected context is reviewable.
    """
    study.artifact_dir.mkdir(parents=True, exist_ok=True)
    (study.artifact_dir / "brief.txt").write_text(brief.text, encoding="utf-8")
    baseline_red = _baseline_failed(repo_dir, study.test_cmd)
    records: list[FootprintRecord] = []
    for i in range(study.n):
        arms = (("A", "", 0), ("C", brief.text, brief.tokens))
        if i % 2:
            arms = tuple(reversed(arms))
        for variant, prefix, btoks in arms:
            cell = Cell(
                variant=variant,
                run_index=i,
                repo_dir=repo_dir,
                baseline_failed=baseline_red,
                prompt_prefix=prefix,
                brief_tokens=btoks,
            )
            records.append(run_variant(cell, study))
    return records


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Agent-footprint minimal-pair bench (#259)")
    ap.add_argument(
        "--mode",
        choices=("ab", "ac"),
        default="ab",
        help="ab = refactor study (section 3); ac = #289 context-injection (section 14)",
    )
    ap.add_argument(
        "--table",
        type=Path,
        metavar="RECORDS_JSONL",
        help=(
            "render the published results table from an existing records.jsonl and"
            " exit; no agent runs. Exists so a writeup never needs an ad-hoc"
            " analysis script (spec section 9)"
        ),
    )
    ap.add_argument("--repo-a", type=Path, help="variant A checkout (as-is)")
    ap.add_argument(
        "--repo-b", type=Path, help="variant B checkout (refactored); required for --mode ab"
    )
    ap.add_argument(
        "--brief-file",
        type=Path,
        help="archy brief prepended to arm C's prompt; required for --mode ac (section 14.4)",
    )
    ap.add_argument("--task-file", type=Path, help="file with the task prompt")
    ap.add_argument("--n", type=int, default=10, help="runs per variant (>= 10; spec section 8)")
    ap.add_argument("--model", help="pinned model id, recorded on every row")
    ap.add_argument("--out", type=Path, default=Path("/tmp/archy_footprint"))
    ap.add_argument("--test-cmd", default=None, help="test command for the regression gate")
    ap.add_argument(
        "--file-map",
        type=Path,
        help=(
            "variant B's file-equivalence map (new path -> pre-refactor path), so"
            " breadth is counted over a common surface. Required for --mode ab"
            " when B adds files, or breadth silently reproduces the #302 confound"
        ),
    )
    return ap


def _live_run_refusal(args: argparse.Namespace) -> str | None:
    """Why a live run cannot start, or None. Also prints the sample-size warnings."""
    # Required only for a live run; `--table` is a pure reporting path, so these
    # are validated here rather than by argparse's `required=`.
    missing = [n for n in ("repo_a", "task_file", "model") if getattr(args, n) is None]
    if missing:
        return f"missing required options for a live run: {missing}"

    # The runner shells out to `claude`, which authenticates however it is
    # configured: an ANTHROPIC_API_KEY, or an interactive subscription login
    # (so this bench runs inside a logged-in Claude Code session with no key).
    # Only the CLI's presence is a hard requirement.
    if shutil.which("claude") is None:
        return "`claude` CLI not found on PATH; the live runner needs it."
    if args.n < 10:
        print(f"warning: n={args.n} < 10; a single pair is not a result (spec section 8).")
    if args.n % 2:
        print(
            f"warning: n={args.n} is odd, so counterbalancing is unbalanced"
            " (one within-pair order gets the extra pair)."
        )
    return None


def _roll_aside_previous_records(out: Path) -> None:
    # A re-run into the same --out restarts run_index at 0, so appending would put
    # duplicate (variant, run_index) keys in one file and `_paired_deltas` would
    # silently keep only the last of each. Roll the old file aside instead: the
    # durability the append buys is worthless if a resume corrupts the analysis.
    existing = out / "records.jsonl"
    if existing.exists():
        nth = sum(1 for _ in out.glob("records.jsonl.prev*")) + 1
        existing.rename(existing.with_suffix(f".jsonl.prev{nth}"))
        # The provenance verdict belongs to those rows, so it moves with them
        # rather than being overwritten by the new run's.
        verdict = out / "provenance.json"
        if verdict.exists():
            verdict.rename(verdict.with_suffix(f".json.prev{nth}"))
        print(f"note: moved a pre-existing records.jsonl (and provenance) aside to .prev{nth}")


def _refuse(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def _mode_refusal(args: argparse.Namespace) -> str | None:
    """The input the chosen study needs and did not get, or None."""
    if args.mode == "ac" and args.brief_file is None:
        return "--mode ac requires --brief-file (spec section 14.4)."
    if args.mode == "ab" and args.repo_b is None:
        return "--mode ab requires --repo-b."
    return None


def _load_study(args: argparse.Namespace) -> Callable[[], list[FootprintRecord]]:
    """Read every input the study needs, and return the run that uses them."""
    task_prompt = args.task_file.read_text(encoding="utf-8")
    test_cmd = args.test_cmd.split() if args.test_cmd else None
    study = Study(
        task_prompt=task_prompt,
        n=args.n,
        model=args.model,
        artifact_dir=args.out,
        test_cmd=test_cmd,
    )
    if args.mode == "ab":
        variants = VariantPair(
            a_dir=args.repo_a, b_dir=args.repo_b, b_file_map=load_file_map(args.file_map)
        )
        return lambda: run_pair(variants, study)
    text = args.brief_file.read_text(encoding="utf-8")
    # A rough token estimate charged to arm C for the results table; the
    # real cost is already inside pre_edit_input_tokens by construction.
    brief = Brief(text=text, tokens=max(1, len(text) // 4))
    return lambda: run_arm_c(args.repo_a, brief, study)


def _write_results(out: Path, records: list[FootprintRecord]) -> None:
    summary = summarize(records)
    (out / "records.json").write_text(json.dumps([r.model_dump() for r in records], indent=2))
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


def _main(argv: list[str]) -> int:
    args = _build_parser().parse_args(argv)

    if args.table is not None:
        print(results_table(summarize(load_records(args.table))))
        return 0

    refusal = _live_run_refusal(args) or _mode_refusal(args)
    if refusal is not None:
        return _refuse(refusal)

    # Everything that can fail on the options happens before the old results move.
    run_study = _load_study(args)
    _roll_aside_previous_records(args.out)
    _write_results(args.out, run_study())
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))

"""Precision pilot for #429: does "you changed X and did not update its mirrors" fire accurately?

Pre-registration, written before this file existed and not edited since:
[`docs/research/MIRROR_SURFACE_PRECISION.md`](../docs/research/MIRROR_SURFACE_PRECISION.md).
Threshold is precision >= 0.70 over at least 20 firings, and an underpowered
pass is explicitly not a pass.

Runs over archy's own git history at zero agent cost. Nothing here touches
`src/`: the point is to find out whether the detector is worth building before
building it, because #369 is the cautionary case for the other order.

    uv run python bench/mirror_precision.py --json bench/mirror_precision.json

archy:owns        main
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

from _artifacts import refuse_artifacts

# Only archy's own package. Tests and bench are not surfaces a change mirrors
# into, and including them would inflate the firing count with noise the
# proposed `check` line would never print.
SRC_PREFIX = "src/archy/"

# The oracle's window, fixed by the pre-registration. A later commit inside it
# that touches the named module and mentions the symbol makes the firing a true
# positive: somebody had to go back and do what the original commit skipped.
ORACLE_WINDOW = 5


def _run(args: list[str]) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=False).stdout


def _commits() -> list[str]:
    """Oldest first, so a commit's oracle window is the commits after it."""
    out = _run(["git", "rev-list", "--no-merges", "--reverse", "HEAD"])
    return [line for line in out.splitlines() if line.strip()]


def _changed_files(sha: str) -> set[str]:
    out = _run(["git", "show", "--format=", "--name-only", sha])
    return {line.strip() for line in out.splitlines() if line.strip()}


def _file_at(sha: str, path: str) -> str | None:
    proc = subprocess.run(
        ["git", "show", f"{sha}:{path}"], capture_output=True, text=True, check=False
    )
    return proc.stdout if proc.returncode == 0 else None


def _top_level_symbols(source: str) -> dict[str, str]:
    """Map top-level function/class name -> its source text.

    Source text rather than a hash of the AST, because the question is whether
    the commit changed the symbol at all, and a comment-only edit still counts
    as the author having been in there.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    lines = source.splitlines()
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            end = getattr(node, "end_lineno", node.lineno)
            out[node.name] = "\n".join(lines[node.lineno - 1 : end])
    return out


def _module_name(path: str) -> str:
    """`src/archy/layers.py` -> `archy.layers`.

    The package prefix is load-bearing and was missing at first: without it the
    name came back `layers`, no `ImportFrom archy.layers` ever matched, and the
    detector fired zero times on every input. A rule set that cannot fire looks
    exactly like a clean codebase, which is why the canary below exists.
    """
    rel = path[len(SRC_PREFIX) :].removesuffix(".py").replace("/", ".")
    rel = rel.removesuffix(".__init__")
    return "archy" if rel == "__init__" else f"archy.{rel}"


def _changed_symbols(sha: str, path: str) -> set[str]:
    """Top-level symbols whose source text differs between this commit and its parent."""
    after = _file_at(sha, path)
    if after is None:
        return set()
    before = _file_at(f"{sha}~1", path)
    if before is None:
        # A new file has no mirrors to have failed to update.
        return set()
    a, b = _top_level_symbols(after), _top_level_symbols(before)
    return {name for name, text in a.items() if name in b and b[name] != text}


def _bound_names(node: ast.ImportFrom, imported: str) -> set[str]:
    """The local names this statement gives to `imported`."""
    return {alias.asname or alias.name for alias in node.names if alias.name == imported}


def _from_import_binding(
    node: ast.ImportFrom, defining_mod: str, symbol: str
) -> tuple[bool, set[str]]:
    """(does this bind `symbol` as a bare name, names it binds the module to)."""
    tail = defining_mod.rsplit(".", 1)[-1]
    if node.module == defining_mod:
        bare = any(alias.name == symbol for alias in node.names)
        # `from archy import layers` binds the module itself.
        return bare, _bound_names(node, tail) if tail != symbol else set()
    if node.module == defining_mod.rsplit(".", 1)[0]:
        return False, _bound_names(node, tail)
    return False, set()


def _bindings(tree: ast.Module, defining_mod: str, symbol: str) -> tuple[bool, set[str]]:
    """How `tree` imports the symbol: as a bare name, and/or through module aliases."""
    imported_bare = False
    module_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            bare, aliases = _from_import_binding(node, defining_mod, symbol)
            imported_bare = imported_bare or bare
            module_aliases |= aliases
        elif isinstance(node, ast.Import):
            module_aliases |= {
                alias.asname or alias.name.split(".")[0]
                for alias in node.names
                if alias.name == defining_mod
            }
    return imported_bare, module_aliases


def _is_module_attribute(node: ast.AST, symbol: str, module_aliases: set[str]) -> bool:
    """Is `node` the attribute `symbol` on one of the imported module's names?"""
    if not isinstance(node, ast.Attribute) or node.attr != symbol:
        return False
    return isinstance(node.value, ast.Name) and node.value.id in module_aliases


def _uses(node: ast.AST, symbol: str, bare_name: str | None, module_aliases: set[str]) -> bool:
    """Is `node` a use of the symbol, by its imported name or through the module?"""
    if isinstance(node, ast.Name) and node.id == bare_name:
        return True
    return _is_module_attribute(node, symbol, module_aliases)


def _references(source: str, defining_mod: str, symbol: str) -> bool:
    """Does this module actually reference `defining_mod.symbol`?

    🔴 AST, NOT SUBSTRINGS, AND THE SMOKE RUN IS WHY. The first version asked
    `symbol in source` plus a loose import test, and reported 26 firings at
    precision 0.038 with 15 on one commit. Every one was vocabulary collision:
    the CLI command functions are named `check`, `diff`, `snapshot`, so any
    module containing the word "check" scored as a caller of `cli.check`. That
    is a measurement of English, not of the call graph, and reporting it would
    have killed the feature on a harness bug.

    A caller must either import the name from the defining module and use it as
    a bare Name, or reach it as an attribute on the imported module.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False

    imported_bare, module_aliases = _bindings(tree, defining_mod, symbol)
    if not imported_bare and not module_aliases:
        return False

    bare_name = symbol if imported_bare else None
    return any(_uses(node, symbol, bare_name, module_aliases) for node in ast.walk(tree))


def _caller_modules(sha: str, tracked: list[str], defining: str, symbol: str) -> set[str]:
    """Modules that actually reference the changed symbol.

    This is the derivation #429 asks for, done by hand here because archy's
    graph is module-granular: it carries call counts on an edge, not which
    symbol was called. If the pilot passes, resolving this inside archy is part
    of the work; if it fails, that work was never worth doing.
    """
    out: set[str] = set()
    defining_mod = _module_name(defining)
    for path in tracked:
        if path == defining:
            continue
        source = _file_at(sha, path)
        # The substring test is only a cheap prefilter now; `_references`
        # decides.
        if source is None or symbol not in source:
            continue
        if _references(source, defining_mod, symbol):
            out.add(path)
    return out


def _patch_mentions(sha: str, module_path: str, symbol: str) -> bool:
    """Does a changed line of `module_path` in this commit mention the symbol?"""
    patch = _run(["git", "show", "--format=", "-U0", sha, "--", module_path])
    return any(line.startswith(("+", "-")) and symbol in line for line in patch.splitlines())


def _oracle(later: list[str], module_path: str, symbol: str) -> tuple[bool, str | None]:
    """True positive iff a commit in the window touches the module and mentions the symbol."""
    for sha in later:
        if module_path in _changed_files(sha) and _patch_mentions(sha, module_path, symbol):
            return True, sha
    return False, None


# Symbols that are known to be referenced from BOTH surfaces. If the resolver
# stops seeing them it has silently stopped working, and a detector that cannot
# fire reports a clean history indistinguishable from a real null. Both of this
# harness's bugs were caught here rather than in a result: substring matching
# that fired on the word "check", and a module name missing its package prefix
# so no import ever matched.
#
# The canary reads the tree at the commit the pilot's result was published at,
# not at HEAD. It checks the resolver, which behaves as it did then; where archy
# keeps these functions has changed, which made a canary on HEAD fail for a
# reason that says nothing about the harness (#1712).
#
# What that gives up: the canary no longer says anything about the tree as it
# is now. A package that moved out of `SRC_PREFIX` is caught below (no source
# file at HEAD), but a tree that turned to relative imports, or one this
# interpreter cannot parse, would lose firings without a word.
_CANARY_REF = "97e506203ce95e48e5e4d34d74489b1c722d23f8"
_CANARY = (
    ("find_violations", "src/archy/layers.py", ("archy/cli.py", "archy/mcp.py")),
    ("compute_coverage", "src/archy/layers.py", ("archy/cli.py", "archy/mcp.py")),
)


def _canary() -> bool:
    tracked = _source_files(_CANARY_REF)
    if not tracked:
        print(f"# canary FAIL: {_CANARY_REF[:8]} is not in this clone's history")
        return False
    if not _source_files("HEAD"):
        print(f"# canary FAIL: no Python file under {SRC_PREFIX} at HEAD")
        return False
    ok = True
    for symbol, defining, expected in _CANARY:
        callers = _caller_modules(_CANARY_REF, tracked, defining, symbol)
        hit = all(any(c.endswith(e) for c in callers) for e in expected)
        print(f"# canary {'PASS' if hit else 'FAIL'}: {symbol} -> {sorted(callers)}")
        ok = ok and hit
    return ok


def _source_files(ref: str) -> list[str]:
    """The Python files under `SRC_PREFIX` at `ref`."""
    return [
        p
        for p in _run(["git", "ls-tree", "-r", "--name-only", ref]).splitlines()
        if p.startswith(SRC_PREFIX) and p.endswith(".py")
    ]


class _Commit(NamedTuple):
    """One scanned commit: what it changed, what existed then, what came after."""

    sha: str
    changed: set[str]
    tracked: list[str]
    later: list[str]


def _symbol_firings(commit: _Commit, path: str, symbol: str) -> list[dict]:
    """One firing per caller of `symbol` that the commit left alone."""
    callers = _caller_modules(commit.sha, commit.tracked, path, symbol)
    if len(callers) < 2:
        # No mirror relation to be missing.
        return []
    untouched = sorted(callers - commit.changed)
    if not untouched or not (callers & commit.changed):
        # The asymmetry IS the signal: the commit has to have
        # updated one caller and skipped another.
        return []
    firings = []
    for module_path in untouched:
        hit, by = _oracle(commit.later, module_path, symbol)
        firings.append(
            {
                "commit": commit.sha[:12],
                "producer": path,
                "symbol": symbol,
                "unmirrored": module_path,
                "updated": sorted(callers & commit.changed),
                "true_positive": hit,
                "corrected_by": by[:12] if by else None,
            }
        )
    return firings


def _commit_firings(commits: list[str], i: int) -> list[dict]:
    """The firings of `commits[i]`, scored against the commits that follow it."""
    sha = commits[i]
    changed = _changed_files(sha)
    touched_src = sorted(p for p in changed if p.startswith(SRC_PREFIX) and p.endswith(".py"))
    if not touched_src:
        return []
    commit = _Commit(sha, changed, _source_files(sha), commits[i + 1 : i + 1 + ORACLE_WINDOW])
    return [
        firing
        for path in touched_src
        for symbol in sorted(_changed_symbols(sha, path))
        for firing in _symbol_firings(commit, path, symbol)
    ]


def _report(firings: list[dict], json_path: Path | None) -> None:
    tp = sum(1 for f in firings if f["true_positive"])
    n = len(firings)
    # No canary count: `main` already stops when `_canary` fails. No per-project
    # metric: the only project is archy.
    refuse_artifacts(units=n, canary_fired=None, per_project={})
    precision = tp / n if n else 0.0
    per_commit = defaultdict(int)
    for f in firings:
        per_commit[f["commit"]] += 1

    print(f"\n# firings: {n}  true positives: {tp}  precision: {precision:.3f}")
    print(f"# distinct commits that fired: {len(per_commit)}")
    if per_commit:
        worst = max(per_commit.values())
        print(f"# most firings on a single commit: {worst}")

    # The pre-registered gate, read back rather than re-decided.
    verdict = (
        "UNDERPOWERED (no verdict; not a pass)"
        if n < 20
        else ("PASS" if precision >= 0.70 else "FAIL (does not ship)")
    )
    print(f"# threshold: precision >= 0.70 over n >= 20  ->  {verdict}")

    if json_path:
        json_path.write_text(
            json.dumps(
                {
                    "firings": n,
                    "true_positives": tp,
                    "precision": round(precision, 4),
                    "distinct_commits": len(per_commit),
                    "verdict": verdict,
                    "detail": firings,
                },
                indent=2,
            )
            + "\n"
        )
        print(f"# wrote {json_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, help="Write the full result here.")
    parser.add_argument("--limit", type=int, default=0, help="Only the last N commits (smoke).")
    parser.add_argument(
        "--canary", action="store_true", help="Only check that the resolver still works."
    )
    args = parser.parse_args()

    if not _canary():
        print("# the canary failed; any number produced now is a fact about the harness")
        return 1
    if args.canary:
        return 0

    commits = _commits()
    if args.limit:
        commits = commits[-args.limit :]
    print(f"# scanning {len(commits)} non-merge commits")

    firings = [f for i in range(len(commits)) for f in _commit_firings(commits, i)]
    _report(firings, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

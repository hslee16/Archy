"""Which function smells a change gained and cleared, for `archy diff` (#872, phase 1).

A report only: nothing here changes an exit code or a `passed`. Detection is
`archy health`'s (`archy.health.file_findings`), run over every `.py` file the
scan may read, tests included; against a git ref, only the files git tracks or
would add. Gained and cleared findings are listed
separately and never netted, so a change that swaps one smell for another shows
both.

Which findings count as the same one, and the comparison itself, are
`archy.smell_compare`.

archy:owns        collect_smells, collect_smells_at_ref, measured_for, with_smells
archy:mirrored-by measured_for -> archy.cli_history, archy.mcp_runs_diff,
                  with_smells -> archy.cli_history, archy.mcp_runs_diff,
                  archy.score_compare
"""

from __future__ import annotations

import ast
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from archy.complexity import FunctionFeatures, extract_function_features
from archy.gitlog import git_visible_python
from archy.health import (
    _config_base,
    _config_project,
    _config_relative,
    findings_in,
    limits_for,
    python_files,
    refuse_dead_sections,
)
from archy.health_models import MODULE_SCOPE, Finding, SkippedFile
from archy.layers_config import health_rules
from archy.scan_config import graph_kwargs
from archy.smell_compare import SmellInventory, SmellRecord, unreadable_baseline
from archy.smell_thresholds import HealthRules, Thresholds, as_rules
from archy.source_files import parse_python, read_source_text

_CACHED_FILES = 8192


_Snap = TypeVar("_Snap", bound=BaseModel)


def with_smells(
    snapshot: _Snap,
    root: Path,
    scan_kwargs: dict,
    *,
    git_visible: bool = False,
) -> _Snap:
    """`snapshot` carrying the smells under `root`, the tree it was taken from.

    Set `git_visible` for a working tree compared with a git ref: a file the ref
    can never hold would otherwise report every smell in it as gained.
    """
    only = git_visible_python(root) if git_visible else None
    smells = collect_smells(root, only=only, thresholds=health_rules(root), **scan_kwargs)
    return snapshot.model_copy(update={"smells": smells})


def measured_for(
    baseline: SmellInventory | None,
    snapshot: _Snap,
    root: Path,
    *,
    git_visible: bool = False,
) -> _Snap:
    """`snapshot` ready to compare with `baseline`: `with_smells`, unless `baseline`
    cannot be compared anyway and the tree need not be measured.

    The empty inventory it then carries is never read: `compare_smells` gives the
    reason from the baseline alone. A `health.paths` section that applies to no file
    is refused either way (#1835): a config `archy health` rejects must not pass here
    because nothing was measured.
    """
    rules, scan_kwargs = health_rules(root), graph_kwargs(root)
    if not unreadable_baseline(baseline, rules):
        return with_smells(snapshot, root, scan_kwargs, git_visible=git_visible)
    if rules.sections:
        _refuse_dead_sections(root, python_files(root, scan_kwargs), rules, scan_kwargs)
    return snapshot.model_copy(update={"smells": SmellInventory.empty(rules)})


def collect_smells(
    root: Path,
    *,
    only: frozenset[str] | None = None,
    thresholds: Thresholds | HealthRules | None = None,
    **scan_kwargs,
) -> SmellInventory:
    """The smells under `root`. A file that cannot be measured is recorded in
    `skipped` with the reason. Raises ValueError when a `health.paths` section
    applies to no file: measuring every file with other limits would make a
    dead section look like a working one.

    `thresholds` are the limits to measure with: one set for every file, or the whole
    `health:` block with its path sections. `scan_kwargs` are the `archy.yaml` scan
    options (`ignored_dirs`, `extra_roots`).
    """
    rules = as_rules(thresholds)
    known = python_files(root, scan_kwargs)
    _refuse_dead_sections(root, known, rules, scan_kwargs)
    return _inventory(root, known if only is None else _only(known, only), rules)


def _refuse_dead_sections(
    root: Path, known: dict[str, Path], rules: HealthRules, scan_kwargs: dict
) -> None:
    """Raise ValueError for a `health.paths` section whose limits reach no file."""
    if rules.sections:
        refuse_dead_sections(rules, _config_project(root, known, scan_kwargs))


def collect_smells_at_ref(
    root: Path, *, only: frozenset[str], thresholds: HealthRules, **scan_kwargs
) -> SmellInventory:
    """`collect_smells` for the tree of a git ref, where a `health.paths` section may
    have had no file yet, so no section is refused here.
    """
    return _inventory(root, _only(python_files(root, scan_kwargs), only), thresholds)


def _only(known: dict[str, Path], only: frozenset[str]) -> dict[str, Path]:
    return {rel: file for rel, file in known.items() if rel in only}


def _inventory(root: Path, known: dict[str, Path], rules: HealthRules) -> SmellInventory:
    records: list[SmellRecord] = []
    skipped: list[SkippedFile] = []
    base = _config_base(root)
    for rel, file in sorted(known.items()):
        try:
            source = _SourceKey(read_source_text(file, inside=root))
            limits = limits_for(rules, _config_relative(root, rel, base))
            records.extend(_source_records(source, rel, limits))
        # ValueError covers a directive naming no smell and undecodable bytes;
        # RecursionError, a tree the parser built but too deep to walk.
        except (OSError, SyntaxError, ValueError, RecursionError) as exc:
            skipped.append(SkippedFile(path=rel, reason=f"{type(exc).__name__}: {exc}"))
    return SmellInventory(
        thresholds=rules.default,
        sections=rules.sections,
        records=tuple(records),
        skipped=tuple(skipped),
    )


class _SourceKey:
    """A file's text as a cache key: equal by digest, and dropped once measured, so
    the cache does not keep every source it has seen alive in the MCP server."""

    def __init__(self, text: str) -> None:
        self.text: str | None = text
        self.digest = hashlib.sha256(text.encode("utf-8")).digest()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _SourceKey) and self.digest == other.digest

    def __hash__(self) -> int:
        return hash(self.digest)


# Most files are the same on both sides of a `--since` diff, and between two calls
# to the MCP server, so each (source, path, thresholds) is measured once.
@lru_cache(maxsize=_CACHED_FILES)
def _source_records(key: _SourceKey, rel: str, limits: Thresholds) -> tuple[SmellRecord, ...]:
    # Only a miss runs this, with the key object it was just called with.
    source, key.text = key.text, None
    assert source is not None
    tree = parse_python(source)
    found = findings_in(tree, source, rel, limits)
    if not (found.kept or found.suppressed):
        return ()
    features = extract_function_features(source.encode("utf-8"))
    signatures = _signatures(tree)
    return tuple(
        _record(finding, *_body(finding, features, signatures), suppressed)
        for group, suppressed in ((found.kept, False), (found.suppressed, True))
        for finding in group
    )


def _body(
    finding: Finding, features: dict[int, FunctionFeatures], signatures: dict[int, str]
) -> tuple[FunctionFeatures | None, str]:
    """The body and signature the finding is about. A per-file one is about every
    function in the file, so a file moved unchanged is carried, not gained."""
    if finding.function == MODULE_SCOPE:
        hashes = sorted(f.concrete_hash for f in features.values())
        return FunctionFeatures(concrete_hash=",".join(hashes)), ""
    return features.get(finding.line), signatures[finding.line]


def _record(
    finding: Finding, body: FunctionFeatures | None, signature: str, suppressed: bool
) -> SmellRecord:
    # No features means no fingerprint, and then only the name can match.
    body = body or FunctionFeatures()
    return SmellRecord(
        finding=finding,
        fingerprint=body.concrete_hash,
        signature=signature,
        trivial=body.is_trivial,
        suppressed=suppressed,
    )


def _signatures(tree: ast.Module) -> dict[int, str]:
    """Each function's parameter names, keyed by its `def` line."""
    return {
        node.lineno: _parameter_names(node.args)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def _parameter_names(args: ast.arguments) -> str:
    """`a,b,*rest,**kw`. A leading `self`/`cls` is left out, so a method that
    becomes a module function without using it is still the same one."""
    positional = [a.arg for a in (*args.posonlyargs, *args.args)]
    if positional[:1] in (["self"], ["cls"]):
        positional = positional[1:]
    star = [f"*{args.vararg.arg}"] if args.vararg else []
    double = [f"**{args.kwarg.arg}"] if args.kwarg else []
    return ",".join([*positional, *star, *(a.arg for a in args.kwonlyargs), *double])

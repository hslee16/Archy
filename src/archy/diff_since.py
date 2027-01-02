"""The baseline for `archy diff --since REF`: a snapshot of the project at a git ref (#905).

The ref is extracted into a temporary directory (`gitcheckout`), scanned the way
the current tree is, and snapshotted; the directory is gone when this returns or
raises. Same `compute_diff`; the baseline differs from a saved one in where it
comes from and in also carrying the findings of today's rules (`baseline_at_ref`).

archy:owns        baseline_at_ref, remembered_baseline_at_ref
archy:mirrored-by baseline_at_ref -> archy.cli_history, archy.mcp_runs_check
"""

from __future__ import annotations

import warnings
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import NamedTuple, TypeVar

from archy.diff import Snapshot, take_snapshot
from archy.diff_models import LoadPair, ScanOptions
from archy.diff_since_memo import Kept, baseline_key
from archy.gitcheckout import RefScanError, checkout_at, checkout_top, without_checkout
from archy.gitlog import git_visible_python
from archy.graph_models import LayerConfigError, ScanTooLargeError
from archy.graph_ref_scan import scanning_ref
from archy.health import python_files
from archy.layers_config import LayerConfig, discover_config, health_rules, load_config
from archy.ratchet import RulesFingerprint
from archy.since_change import config_changed
from archy.smell_diff import collect_smells_at_ref

_Row = TypeVar("_Row")

BASELINES: Kept[Snapshot] = Kept()


class _Asked(NamedTuple):
    """What `baseline_at_ref` was called with."""

    path: Path
    ref: str
    load_pair: LoadPair
    scan: ScanOptions


def _never_in_a_ref(path: Path, scan: ScanOptions) -> frozenset[str]:
    """Python files on disk that git neither tracks nor would add (ignored, submodules).

    The checkout carries them so the graph sides match (#1231), but the current
    side's smells already leave them out, so the baseline's must too.
    """
    return frozenset(python_files(path, scan(path))) - git_visible_python(path)


@contextmanager
def _ref_errors(ref: str, folder: Path) -> Generator[None]:
    """Report a failure to scan the checkout in `folder` as one about `ref`."""
    try:
        yield
    except (OSError, ValueError, LayerConfigError, ScanTooLargeError) as exc:
        raise RefScanError(ref, without_checkout(str(exc), folder)) from exc


def baseline_at_ref(path: Path, ref: str, load_pair: LoadPair, scan: ScanOptions) -> Snapshot:
    """A snapshot of `path` as it was at `ref`; ValueError names why that is impossible.

    Its findings are those of the ref tree, scanned with the ref's own `exclude` and
    `roots`, judged by today's rules and by its own. Today's keep an import `ref`
    already had from reading as new when a layer, forbid, required or sdp rule is
    added or tightened (#1236), though not when the scan itself is widened. The
    ref's keep the findings of a removed rule visible, which the report and the
    weakened-rule check need. The rules fingerprint is the ref's (`_rules_at_ref`).
    Today's rules that cannot be applied to that tree are skipped, with a warning.
    """
    return _at_ref(_Asked(path, ref, load_pair, scan), None)


def remembered_baseline_at_ref(
    path: Path, ref: str, load_pair: LoadPair, scan: ScanOptions
) -> Snapshot:
    """`baseline_at_ref` for the MCP server, which asks about one ref again and
    again: an unchanged checkout is not rescanned (#1991). `load_pair` is then not
    called, so it must have no effect its caller relies on.
    """
    return _at_ref(_Asked(path, ref, load_pair, scan), BASELINES)


def _at_ref(asked: _Asked, kept: Kept[Snapshot] | None) -> Snapshot:
    path, ref, _, scan = asked
    with checkout_at(path, ref) as base, scanning_ref(ref):
        # Outside `_ref_errors`: a fault in today's settings is not one of the ref's.
        never = _never_in_a_ref(path, scan)
        with _ref_errors(ref, base):
            then = _scanned(asked, base, never, kept)
            return then.model_copy(update={"rules": _rules_at_ref(then.rules, path, ref, base)})


def _scanned(
    asked: _Asked, base: Path, never: frozenset[str], kept: Kept[Snapshot] | None
) -> Snapshot:
    """The baseline of the checkout at `base`, from `kept` when it holds this one."""
    if kept is None:
        return _scan_ref(asked, base, never, {"config_path": discover_config(asked.path)})[0]
    path, ref = asked.path, asked.ref
    # Read once, so the key and the scan cannot judge by different files.
    try:
        config = _todays_config(path)
    except LayerConfigError:
        # The scan meets the same refusal and warns; nothing is kept.
        return _scan_ref(asked, base, never, {"config_path": discover_config(path)})[0]
    top = checkout_top(base, path, ref)
    key = baseline_key(top, str(path.resolve()), ref, sorted(never), repr(config))
    held = kept.recall(key)
    if held is not None:
        return held
    then, judged = _scan_ref(asked, base, never, {"config": config})
    # A rule set that did not fit is warned about on every call.
    if judged:
        kept.keep(key, then)
    return then


def _todays_config(path: Path) -> LayerConfig | None:
    """Today's archy.yaml as the baseline is judged by it."""
    found = discover_config(path)
    return None if found is None else load_config(found, scan_root=path)


def _scan_ref(
    asked: _Asked, base: Path, never: frozenset[str], todays: dict
) -> tuple[Snapshot, bool]:
    """The baseline of the checkout at `base`, and whether today's rules judged it.

    `todays` names those rules for `take_snapshot`, loaded or by path.
    """
    path, ref, load_pair, scan = asked
    graph, full = load_pair(base)
    then = take_snapshot(graph, config_path=discover_config(base), scan_root=base, reach_graph=full)
    today = partial(
        take_snapshot,
        graph,
        **todays,
        scan_root=path,
        reach_graph=full,
        score=then.score,
    )
    findings = _with_todays_findings(then, today, ref)
    only = frozenset(python_files(base, scan(base))) - never
    smells = collect_smells_at_ref(base, only=only, thresholds=health_rules(base), **scan(base))
    # Returned unchanged when today's rules did not fit.
    return findings.model_copy(update={"smells": smells}), findings is not then


def _rules_at_ref(
    own: RulesFingerprint | None, path: Path, ref: str, base: Path
) -> RulesFingerprint | None:
    """The `own` rules of `ref`, or an empty set where today's archy.yaml is new since then.

    A ref with no archy.yaml excluded nothing. That is known, not missing, so an `exclude:`
    in a first archy.yaml is an added one (#1920). Its rules are unknown (None) when git sees
    no change to today's archy.yaml, which then only `base` lacks (one above the repository),
    or when the ref's is a link and its target is not in `base` (an ignored file, a submodule).
    """
    if own is not None:
        return own
    # `own` would hold the rules of one that can be read, so a link found here dangles.
    linked = any((folder / "archy.yaml").is_symlink() for folder in (base, *base.parents))
    return None if linked or not config_changed(path, ref) else RulesFingerprint()


def _with_todays_findings(then: Snapshot, today: Callable[[], Snapshot], ref: str) -> Snapshot:
    """`then` plus what only today's rules report on the ref's tree.

    A forbid or sdp row is left out when the ref's own rules already flag that
    import, so a renamed layer still reads as one; a required row only when they
    report the same rule for that module. A dead rule's row (no module) is never
    added: a rule that could not fire is nothing the ref's code had.
    """
    try:
        now = today()
    except LayerConfigError as e:
        warnings.warn(
            f"today's rules do not fit the tree at {ref}, so only its own rules judged it: {e}",
            stacklevel=2,
        )
        return then
    live = tuple(v for v in now.required_violations if v.module is not None)
    return then.model_copy(
        update={
            "violations": _plus_unflagged(
                then.violations, now.violations, lambda v: (v.source, v.target)
            ),
            "required_violations": _plus_unflagged(
                then.required_violations,
                live,
                lambda v: (v.rule.source, v.rule.within, v.rule.must_reach, v.module),
            ),
            "sdp_violations": _plus_unflagged(
                then.sdp_violations, now.sdp_violations, lambda v: (v.source, v.target)
            ),
            "sdp_enabled": then.sdp_enabled or now.sdp_enabled,
        }
    )


def _plus_unflagged(
    own: tuple[_Row, ...], todays: tuple[_Row, ...], what: Callable[[_Row], object]
) -> tuple[_Row, ...]:
    """`own`, then each of `todays` about something no row of `own` is about."""
    flagged = {what(v) for v in own}
    return own + tuple(v for v in todays if what(v) not in flagged)

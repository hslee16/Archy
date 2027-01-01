"""Reading and validating `archy.yaml`: layers, forbid and required rules, scan options.

archy:owns        discover_config, health_rules, load_config, load_health_config,
                  refuse_unsafe_config
archy:mirrored-by health_rules -> archy.diff_since, archy.health, archy.smell_diff
"""

from __future__ import annotations

import copy
import difflib
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import TypeGuard, cast

import yaml
from yaml.constructor import ConstructorError

from archy.entrypoints import repo_root
from archy.graph_discovery import validate_extra_roots
from archy.graph_models import LayerConfigError
from archy.layer_spec import LayerSpec
from archy.layers_models import ENTRYPOINTS_SOURCE, ForbidRule, LayerConfig, RequiredRule, SdpConfig
from archy.layers_open import check_open_layers, parse_open_layer
from archy.layers_patterns import file_glob_problem, validate_layer_pattern, validate_pattern
from archy.smell_thresholds import SMELL_FIELD, SMELLS, HealthRules, PathLimits, Thresholds
from archy.source_files import exists_or_refuse, read_capped, refusal, require_enterable

# The keys `load_config` reads at each level, spelled out so a key it does NOT read
# is an error rather than a silent no-op (#525). `forbidden:` for `forbid:` used to
# print "No layer violations" and exit 0: a rule that cannot fire looks exactly like
# a clean codebase. Keep these in step with the readers below; a test loads every
# tracked archy.yaml, so a key added to a reader but not here fails there.
_TOP_LEVEL_KEYS = (
    "layers",
    "forbid",
    "required",
    "exclude",
    "exclude_if_present",
    "roots",
    "sdp",
    "max_modules",
    "min_layers_present",
    "exclude_type_checking_imports",
    "forbid_exclude_type_checking_imports",
    "affected",
    "health",
)


_LAYER_KEYS = ("modules", "external")


_FORBID_KEYS = ("from", "to", "reason")


_REQUIRED_KEYS = ("source", "must_reach", "reason", "within")


_SDP_KEYS = ("enabled", "tolerance", "mode")


_AFFECTED_KEYS = ("run_all_when_changed",)

MAX_CONFIG_BYTES = 1024 * 1024

_HEALTH_KEYS = ("smells", "paths")

_SECTION_KEYS = ("smells",)

_SMELL_RULE_KEYS = ("threshold", "enabled")


# `exclude:` entries are compared as whole directory names, so an entry with any of
# these can never match a directory and would read as a rule that silently does nothing.
_EXCLUDE_NOT_A_NAME = ("/", "\\", "*", "?", "[")


def _reject_unknown_keys(
    keys: Iterable[object], allowed: tuple[str, ...], where: str, path: Path
) -> None:
    """Raise when `keys` (a mapping's keys) holds one the reader never looks at (#525).

    Every unknown key is named, each with its closest allowed spelling when there
    is one, because the usual cause is a typo (`forbidden`, `module`, `enable`).
    A key with no close match (`severity` on a forbid entry) gets the allowed list
    instead, since that is a misunderstanding of the format rather than a slip.
    """
    unknown = [key for key in keys if key not in allowed]
    if not unknown:
        return
    described = [_with_hint(key, allowed) for key in unknown]
    allowed_text = ", ".join(f"`{a}`" for a in allowed)
    noun = "key" if len(unknown) == 1 else "keys"
    raise LayerConfigError(
        f"unknown {noun} in {where} of {path}: {'; '.join(described)}. "
        f"Allowed keys: {allowed_text}."
    )


def _with_hint(key: object, allowed: tuple[str, ...]) -> str:
    close = difflib.get_close_matches(str(key), allowed, n=1)
    hint = f" (did you mean `{close[0]}`?)" if close else ""
    return f"`{key}`{hint}"


def _reject_path_like_excludes(exclude: list[str], key: str, path: Path) -> None:
    for entry in exclude:
        bad = next((ch for ch in _EXCLUDE_NOT_A_NAME if ch in entry), None)
        if bad is not None:
            raise LayerConfigError(
                f"`{key}` entry {entry!r} in {path} contains {bad!r}, but `{key}` "
                "matches whole directory names only (for example `generated`), never "
                "paths or globs, so this entry could never match."
            )


def _check_unique_keys(loader: yaml.SafeLoader, node: yaml.MappingNode) -> None:
    seen: set[object] = set()
    for key_node, _ in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge" or not isinstance(key_node, yaml.ScalarNode):
            continue
        key = loader.construct_scalar(key_node)
        if key in seen:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        seen.add(key)


class _StrictSafeLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate explicit mapping keys before merge flattening."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self._checked_mappings: set[int] = set()

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        node_id = id(node)
        if node_id not in self._checked_mappings:
            self._checked_mappings.add(node_id)
            _check_unique_keys(self, node)
        super().flatten_mapping(node)


def load_config(path: Path, *, scan_root: Path | None = None) -> LayerConfig:
    """Read archy.yaml. `roots:` are checked against `scan_root`, the directory
    the scan applies them to, or the config's own directory without one (#1587).
    """
    raw = _read_config_mapping(path)
    layers = _parse_layers(raw.get("layers", {}), path)
    forbid = _parse_forbid(raw.get("forbid", []), {layer.name for layer in layers}, path)
    check_open_layers(layers, forbid, path)
    required = _parse_required(raw.get("required", []), path)
    exclude = _parse_exclude(raw.get("exclude", []), "exclude", path)
    exclude_if_present = _parse_exclude(
        raw.get("exclude_if_present", []), "exclude_if_present", path
    )
    _reject_excluded_both_ways(exclude, exclude_if_present, path)
    roots = _parse_str_list(raw.get("roots", []), "roots", path)
    sdp = _parse_sdp(raw.get("sdp"), path)
    max_modules = _parse_max_modules(raw.get("max_modules"), path)
    min_layers_present = _parse_min_layers_present(raw.get("min_layers_present"), len(layers), path)
    exclude_type_checking = _parse_optional_bool(
        raw.get("exclude_type_checking_imports"), "exclude_type_checking_imports", path
    )
    forbid_exclude_type_checking = _parse_optional_bool(
        raw.get("forbid_exclude_type_checking_imports"),
        "forbid_exclude_type_checking_imports",
        path,
    )
    run_all_when_changed = _parse_run_all_when_changed(raw.get("affected"), path)
    health = _parse_health(raw.get("health"), path)
    # Last, so a refused root never hides a mistake elsewhere from `load_health_config`.
    validate_extra_roots(scan_root or path.parent, roots, config_path=path)
    return LayerConfig(
        layers=tuple(layers),
        forbid=tuple(forbid),
        required=tuple(required),
        exclude=tuple(exclude),
        exclude_if_present=tuple(exclude_if_present),
        roots=tuple(roots),
        sdp=sdp,
        max_modules=max_modules,
        min_layers_present=min_layers_present,
        exclude_type_checking_imports=exclude_type_checking,
        forbid_exclude_type_checking_imports=bool(forbid_exclude_type_checking),
        run_all_when_changed=run_all_when_changed,
        health=health,
    )


def load_health_config(path: Path, scan_root: Path) -> LayerConfig:
    """`load_config` for `health`, which reads files and names no module by its root.

    A part of a project need not hold the project's roots, so they may instead all be
    in the config's own directory.
    """
    try:
        return load_config(path, scan_root=scan_root)
    except LayerConfigError as under_scan_root:
        try:
            return load_config(path)
        except LayerConfigError:
            raise under_scan_root from None


def _read_config_mapping(path: Path) -> dict:
    """The parsed YAML root: a mapping holding only keys `load_config` reads."""
    raw = _load_yaml(path)
    if not isinstance(raw, dict):
        raise LayerConfigError(f"config root must be a mapping in {path}")
    _reject_unknown_keys(raw, _TOP_LEVEL_KEYS, "the top level", path)
    return raw


# One command asks for the same archy.yaml up to six times, and parsing is the
# costly part (#1988). Keyed on the text, which is read every time, so an edit is
# always seen. A text that does not parse raises, and so is not kept.
@lru_cache(maxsize=8)
def _parse_yaml(text: str) -> object:
    return yaml.load(text, Loader=_StrictSafeLoader)


def _load_yaml(path: Path) -> object:
    if not path.exists():
        raise LayerConfigError(f"config file not found: {path}")
    try:
        # Only the size is bounded here: a path the user names may be a pipe
        # (`--config <(...)`). One the scan finds is checked by `discover_config`.
        text = read_capped(path, MAX_CONFIG_BYTES).decode("utf-8")
        # The copy is the caller's to change; the cached one is not.
        return copy.deepcopy(_parse_yaml(text))
    except (OSError, UnicodeError) as exc:
        raise LayerConfigError(f"could not read config at {path}: {exc}") from exc
    # PyYAML's constructors leak these for a value they cannot build, such as
    # the date 2020-13-45 or `!!bool abc` (#1751).
    except (
        yaml.YAMLError,
        ValueError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
    ) as exc:
        raise LayerConfigError(f"could not parse YAML at {path}: {_yaml_problem(exc)}") from exc


def _yaml_problem(exc: Exception) -> str:
    """What is wrong and where, without the lines of the file that PyYAML quotes."""
    if isinstance(exc, yaml.MarkedYAMLError):
        return _marked_problem(exc)
    if isinstance(exc, (yaml.YAMLError, ValueError, RecursionError)):
        return str(exc)
    return f"a value could not be built ({type(exc).__name__})"


def _marked_problem(exc: yaml.MarkedYAMLError) -> str:
    mark = exc.problem_mark or exc.context_mark
    where = "" if mark is None else f"line {mark.line + 1}, column {mark.column + 1}"
    said = ": ".join(part for part in (exc.context, exc.problem) if part)
    return ", ".join(part for part in (said, where) if part)


def _parse_exclude(raw: object, key: str, path: Path) -> list[str]:
    exclude = _parse_str_list(raw, key, path)
    _reject_path_like_excludes(exclude, key, path)
    return exclude


def _reject_excluded_both_ways(exclude: list[str], if_present: list[str], path: Path) -> None:
    """One name in both lists says two things about whether its absence is a mistake."""
    both = sorted(set(exclude) & set(if_present))
    if both:
        named = ", ".join(repr(name) for name in both)
        raise LayerConfigError(
            f"{named} in {path} is in both `exclude` and `exclude_if_present`. Keep it in "
            "`exclude` if the directory should always be there, in `exclude_if_present` "
            "if it may be absent."
        )


def _parse_health(raw: object, path: Path) -> HealthRules:
    """Validate the `health:` block (#873): project-wide `smells`, and `paths` sections.

    ```yaml
    health:
      smells: {"Large Method": {threshold: 100}}
      paths:
        "tests/**": {smells: {"Excess Number of Function Arguments": {enabled: false}}}
    ```

    Absent means the defaults. A smell name or key that matches none is an error naming the
    near misses, so a misspelled rule cannot look like a rule that was set. A section starts
    from the project-wide limits and changes only what it names.
    """
    if raw is None:
        return HealthRules()
    body = _as_str_dict(raw, "`health`", path)
    _reject_unknown_keys(body, _HEALTH_KEYS, "`health`", path)
    default = _apply_smells(Thresholds(), body.get("smells", {}), "`health.smells`", path)
    paths = _as_str_dict(body.get("paths", {}), "`health.paths`", path)
    return HealthRules(
        default=default,
        sections=tuple(_parse_section(glob, raw, default, path) for glob, raw in paths.items()),
    )


def _parse_section(glob: str, raw: object, default: Thresholds, path: Path) -> PathLimits:
    problem = file_glob_problem(glob)
    if problem is not None:
        raise LayerConfigError(f"`health.paths` glob {glob!r} in {path} {problem}")
    where = f"`health.paths` section {glob!r}"
    body = _as_str_dict(raw, where, path)
    _reject_unknown_keys(body, _SECTION_KEYS, where, path)
    limits = _apply_smells(default, body.get("smells", {}), f"{where} `smells`", path)
    return PathLimits(glob=glob, thresholds=limits)


def _apply_smells(base: Thresholds, raw: object, where: str, path: Path) -> Thresholds:
    """`base` with the `smells` mapping `raw` applied: thresholds set, smells switched off or on."""
    smells = _as_str_dict(raw, where, path)
    _reject_unknown_keys(smells, SMELLS, where, path)
    updates: dict[str, int] = {}
    disabled = set(base.disabled)
    for smell in SMELLS:
        if smell not in smells:
            continue
        limit, enabled = _parse_smell_rule(smell, smells[smell], path)
        if enabled is False:
            disabled.add(smell)
        elif enabled is True:
            disabled.discard(smell)
        if limit is not None:
            updates[SMELL_FIELD[smell][0]] = limit
    kept = tuple(smell for smell in SMELLS if smell in disabled)
    return base.model_copy(update={**updates, "disabled": kept})


def _parse_smell_rule(smell: str, raw: object, path: Path) -> tuple[int | None, bool | None]:
    """One smell entry: its `threshold` (None when absent) and `enabled` (None when absent)."""
    where = f"`health.smells` entry {smell!r}"
    rule = _as_str_dict(raw, where, path)
    _reject_unknown_keys(rule, _SMELL_RULE_KEYS, where, path)
    enabled = _parse_optional_bool(rule.get("enabled"), f"health.smells.{smell}.enabled", path)
    if "threshold" not in rule:
        return None, enabled
    return _positive_int(rule["threshold"], smell, path), enabled


def _positive_int(value: object, smell: str, path: Path) -> int:
    # `type(...) is int` rather than isinstance: True is an int, and is not a threshold.
    if type(value) is int and value >= 1:
        return value
    raise LayerConfigError(
        f"`threshold` of {smell!r} must be a positive whole number in {path}, got {value!r}"
    )


def _parse_run_all_when_changed(raw: object, path: Path) -> tuple[str, ...]:
    """Validate `affected: {run_all_when_changed: [...]}`. Absent -> no patterns."""
    if raw is None:
        return ()
    body = _as_str_dict(raw, "`affected`", path)
    _reject_unknown_keys(body, _AFFECTED_KEYS, "`affected`", path)
    patterns = body.get("run_all_when_changed")
    if patterns is None:
        return ()
    field = "affected.run_all_when_changed"
    if not isinstance(patterns, list):
        raise LayerConfigError(f"`{field}` must be a list of non-empty strings in {path}")
    parsed = _parse_str_list(patterns, field, path)
    _reject_dead_file_globs(parsed, field, path)
    return tuple(parsed)


def _reject_dead_file_globs(patterns: list[str], field: str, path: Path) -> None:
    for pattern in patterns:
        problem = file_glob_problem(pattern)
        if problem is not None:
            raise LayerConfigError(f"`{field}` pattern {pattern!r} in {path} {problem}")


def _parse_optional_bool(value: object, field: str, path: Path) -> bool | None:
    """Validate a boolean config knob. None when the key is absent.

    Only a real YAML boolean passes: `"yes"` and `1` are rejected rather than
    guessed at, so a typo cannot silently turn a gate on or off.
    """
    if value is None:
        return None
    if not isinstance(value, bool):
        raise LayerConfigError(f"`{field}` must be true or false in {path}, got {value!r}")
    return value


def _parse_non_negative_int(value: object, field: str, path: Path) -> int | None:
    """Shared guard for the integer config knobs. None when the key is absent.

    `bool` is an `int` subclass in Python, so `true` would otherwise sail
    through as 1 and configure something the author never asked for.
    """
    if value is None:
        return None
    if not _is_non_negative_int(value):
        raise LayerConfigError(f"`{field}` must be a non-negative integer in {path}, got {value!r}")
    return value


def _is_non_negative_int(value: object) -> TypeGuard[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return value >= 0


def _parse_min_layers_present(value: object, declared: int, path: Path) -> int | None:
    """Validate `min_layers_present:`. Absent -> None (no presence gate).

    Rejects a floor higher than the number of layers actually declared, because
    such a config can never pass and the failure would otherwise look like a
    finding about the codebase rather than a typo in the config.
    """
    parsed = _parse_non_negative_int(value, "min_layers_present", path)
    if parsed is None:
        return None
    if parsed > declared:
        raise LayerConfigError(
            f"`min_layers_present` is {parsed} in {path} but only {declared} layer(s) are "
            "declared, so the check could never pass."
        )
    return parsed


def _parse_max_modules(value: object, path: Path) -> int | None:
    """Validate `max_modules:` from archy.yaml. Absent -> None (use the default).

    Rejects non-integers and negatives (a `bool` is an `int` subclass in Python,
    so it is rejected explicitly). `0` is allowed and means "disable the guard".
    """
    return _parse_non_negative_int(value, "max_modules", path)


def discover_config(start: Path) -> Path | None:
    """Walk from `start` up toward the filesystem root looking for archy.yaml."""
    current = start.resolve()
    if current.is_file():
        current = current.parent
    require_enterable(current)
    for directory in (current, *current.parents):
        candidate = directory / "archy.yaml"
        if exists_or_refuse(candidate):
            refuse_unsafe_config(candidate)
            return candidate
    return None


def refuse_unsafe_config(path: Path) -> None:
    """Refuse a found config that is not an ordinary file of this project.

    The project is the repository holding it, or its own directory outside one.
    """
    project = repo_root(path.parent) or path.parent
    reason = refusal(path, inside=project, limit=MAX_CONFIG_BYTES)
    if reason is not None:
        raise LayerConfigError(f"refusing to read {path}: {reason.replace('scanned', 'project')}")


def health_rules(start: Path) -> HealthRules:
    """The smell limits the `health:` block of the archy.yaml governing `start` sets.

    No config, or no `health:` block, means the defaults. A malformed config
    propagates, as for every other reader here.
    """
    config_path = discover_config(start)
    if config_path is None:
        return HealthRules()
    return load_health_config(config_path, start).health


def _parse_layers(raw: object, path: Path) -> list[LayerSpec]:
    raw_layers = _as_str_dict(raw, "`layers`", path)
    return [_parse_layer(name, body_raw, path) for name, body_raw in raw_layers.items()]


def _parse_layer(name: str, body_raw: object, path: Path) -> LayerSpec:
    if not name:
        raise LayerConfigError(f"layer names must be non-empty strings in {path}")
    body = _as_str_dict(body_raw, f"layer {name!r} body", path)
    _reject_unknown_keys(body, _LAYER_KEYS, f"layer {name!r}", path)
    if "external" in body:
        return parse_open_layer(name, body, path)
    modules_raw = body.get("modules", [])
    if not _is_non_empty_str_list(modules_raw):
        raise LayerConfigError(
            f"layer {name!r} must define `modules` as a list of non-empty strings in {path}"
        )
    modules = tuple(modules_raw)
    for pattern in modules:
        validate_layer_pattern(pattern, name, path)
    return LayerSpec(name=name, patterns=modules)


def _require_str_keys(
    entry: dict[str, object], keys: tuple[str, ...], kind: str, path: Path
) -> list[str]:
    """Check that `keys` are present on `entry` and are strings, and return them.

    Both `forbid` and `required` entries had their own copy of this, differing
    only in the key names and the message. The file already extracts this class
    of validation (`_parse_non_negative_int`, `_check_known_layer`), so a third
    inline copy was the odd one out. Returns the values in `keys` order so the
    caller does not re-index what was just validated.
    """
    _require_present(entry, keys, kind, path)
    values = [entry[key] for key in keys]
    if not all(isinstance(value, str) for value in values):
        named = "/".join(f"`{key}`" for key in keys)
        raise LayerConfigError(f"{kind} {named} values must be strings in {path}")
    return cast("list[str]", values)


def _require_present(
    entry: dict[str, object], keys: tuple[str, ...], kind: str, path: Path
) -> None:
    for key in keys:
        if key not in entry:
            raise LayerConfigError(f"{kind} entry is missing required key {key!r} in {path}")


def _parse_forbid(raw: object, known_layers: set[str], path: Path) -> list[ForbidRule]:
    if not isinstance(raw, list):
        raise LayerConfigError(f"`forbid` must be a list in {path}")
    return [
        _parse_forbid_entry(entry_raw, index, known_layers, path)
        for index, entry_raw in enumerate(raw)
    ]


def _parse_forbid_entry(
    entry_raw: object, index: int, known_layers: set[str], path: Path
) -> ForbidRule:
    entry = _as_str_dict(entry_raw, "forbid entry", path)
    _reject_unknown_keys(entry, _FORBID_KEYS, f"forbid entry {index}", path)
    source, target = _require_str_keys(entry, ("from", "to"), "forbid", path)
    _check_known_layer(source, "from", known_layers, path)
    _check_known_layer(target, "to", known_layers, path)
    reason = entry.get("reason", "")
    if not isinstance(reason, str):
        raise LayerConfigError(f"forbid `reason` must be a string in {path}")
    # A YAML block scalar keeps its newlines, which would break the line it is printed on.
    reason = " ".join(reason.split())
    return ForbidRule(from_layer=source, to_layer=target, reason=reason)


def _parse_required(raw: object, path: Path) -> list[RequiredRule]:
    """Validate `required:`. Absent, null or `[]` -> no required-reach rules.

    Both patterns are validated as dotted-name globs at load time for the same
    reason layer patterns are: `commands` matches one exact module while
    `commands.**` matches the package and its descendants, and a config that
    meant the latter and wrote the former produces a dead rule that reads as a
    clean pass.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LayerConfigError(f"`required` must be a list in {path}")
    return [_parse_required_entry(entry_raw, index, path) for index, entry_raw in enumerate(raw)]


def _parse_required_entry(entry_raw: object, index: int, path: Path) -> RequiredRule:
    entry = _as_str_dict(entry_raw, "required entry", path)
    _reject_unknown_keys(entry, _REQUIRED_KEYS, f"required entry {index}", path)
    source, must_reach = _require_str_keys(entry, ("source", "must_reach"), "required", path)
    reason = entry.get("reason", "")
    if not isinstance(reason, str):
        raise LayerConfigError(f"required `reason` must be a string in {path}")
    reason = " ".join(reason.split())
    within = entry.get("within")
    if within is not None and not isinstance(within, str):
        raise LayerConfigError(f"required `within` must be a string in {path}")
    _validate_required_scope(source, within, path)
    validate_pattern(must_reach, "required rule has an invalid `must_reach` pattern", path)
    return RequiredRule(source=source, must_reach=must_reach, reason=reason, within=within)


def _validate_required_scope(source: str, within: str | None, path: Path) -> None:
    if source == ENTRYPOINTS_SOURCE:
        if within is not None:
            validate_pattern(within, "required rule has an invalid `within` pattern", path)
        return
    if within is not None:
        # Accepting it would make `within` a second spelling of an
        # intersection the `source` glob already expresses, and a reader
        # could not tell which of the two the author meant to bind.
        raise LayerConfigError(
            f"required `within` only applies to `source: {ENTRYPOINTS_SOURCE!r}` in "
            f"{path}; narrow a written pattern by editing `source` instead."
        )
    validate_pattern(source, "required rule has an invalid `source` pattern", path)


def _check_known_layer(name: str, field: str, known: set[str], path: Path) -> None:
    if name not in known:
        raise LayerConfigError(
            f"forbid `{field}` references unknown layer {name!r} in {path}; "
            f"known layers: {sorted(known)}"
        )


def _parse_sdp(raw: object, path: Path) -> SdpConfig:
    if raw is None:
        return SdpConfig()
    body = _as_str_dict(raw, "`sdp`", path)
    _reject_unknown_keys(body, _SDP_KEYS, "`sdp`", path)
    enabled = body.get("enabled", False)
    if not isinstance(enabled, bool):
        raise LayerConfigError(f"`sdp.enabled` must be a bool in {path}")
    tolerance = _parse_sdp_tolerance(body.get("tolerance", 0.0), path)
    mode = body.get("mode", "error")
    if not isinstance(mode, str) or mode not in ("error", "warn"):
        raise LayerConfigError(f"`sdp.mode` must be 'error' or 'warn' in {path} (got {mode!r})")
    config = SdpConfig(enabled=enabled, tolerance=tolerance, mode=mode)
    _reject_silent_sdp(body, path)
    return config


def _reject_silent_sdp(body: dict[str, object], path: Path) -> None:
    """Settings without `enabled` configure a check that never runs (#1591)."""
    if body and "enabled" not in body:
        raise LayerConfigError(
            f"`sdp` sets {', '.join(sorted(body))} without `enabled`, so no check would run, "
            f"in {path}; add `enabled: true`, or `enabled: false` to leave it off."
        )


def _parse_sdp_tolerance(value: object, path: Path) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise LayerConfigError(f"`sdp.tolerance` must be a number in {path}")
    # Range-check before float(): a huge YAML integer overflows it. NaN and both
    # infinities fail this comparison too.
    if not 0.0 <= value <= 1.0:
        raise LayerConfigError(
            f"`sdp.tolerance` must be a finite number between 0 and 1 in {path} (got {value!r})"
        )
    return float(value)


def _parse_str_list(raw: object, field: str, path: Path) -> list[str]:
    # Shared shape check for the optional list-of-strings keys (`exclude`,
    # `exclude_if_present`, `roots`, `affected.run_all_when_changed`). `exclude` adds directory
    # basenames to the built-in ignore set (.venv, node_modules, ...) for
    # codegen and vendored trees. `roots` declares PEP 420 namespace-package
    # roots so descendants get rooted qualnames without forcing __init__.py
    # markers into the source tree.
    # Only null counts as absent: `false`, `0` and `{}` are mistakes (#1591).
    if raw is None:
        return []
    if not _is_non_empty_str_list(raw):
        raise LayerConfigError(f"`{field}` must be a list of non-empty strings in {path}")
    return list(raw)


def _is_non_empty_str_list(value: object) -> TypeGuard[list[str]]:
    """A list (possibly empty) whose every item is a non-empty string."""
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def _as_str_dict(value: object, label: str, path: Path) -> dict[str, object]:
    """Validate `value` is a mapping with str keys and return it with precise types."""
    if not isinstance(value, dict):
        raise LayerConfigError(f"{label} must be a mapping in {path}")
    result: dict[str, object] = {}
    for key, val in value.items():
        if not isinstance(key, str):
            raise LayerConfigError(f"{label} keys must be strings in {path}")
        result[key] = val
    return result

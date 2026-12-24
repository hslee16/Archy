"""`archy.yaml` loading: a valid document loads as written, a broken one is refused.

The expected `LayerConfig` is built by hand from the same drawn data the YAML is
dumped from, and every defect is one the config reference calls an error. A
refusal must name what is wrong, so each defect carries the text to look for.
"""

from __future__ import annotations

import copy
import tempfile
from collections import Counter
from pathlib import Path

import pytest
import yaml

pytest.importorskip("hegel")

import hegel
import hegel.generators as gs

from archy.layers_config import discover_config, load_config
from archy.layers_models import (
    ForbidRule,
    LayerConfig,
    LayerConfigError,
    LayerSpec,
    RequiredRule,
    SdpConfig,
)
from archy.smell_thresholds import HealthRules, PathLimits, Thresholds
from tests.hegel_support import hegel_test

LAYERS = ("domain", "services", "web-api", "on", "null")
PATTERNS = ("app.**", "app.core", "app.*.io", "**.services.**", "lib_2.x")
SMELL_FIELDS = {
    "Excess Number of Function Arguments": "min_arguments",
    "Large Method": "min_code_lines",
    "Deep, Nested Complexity": "min_nesting",
    "Complex Conditional": "min_bool_ops",
    "Complex Method (CodeScene count)": "min_cyclomatic",
    "Bumpy Road Ahead": "min_bumps",
    "Overall Code Complexity": "max_mean_cyclomatic",
}


def maybe(tc: hegel.TestCase) -> bool:
    return tc.draw(gs.booleans())


def some(tc: hegel.TestCase, pool: tuple[str, ...], min_size: int = 0) -> list[str]:
    return tc.draw(gs.lists(gs.sampled_from(pool), min_size=min_size, max_size=3, unique=True))


def smells(tc: hegel.TestCase) -> dict:
    out = {}
    for name in some(tc, tuple(SMELL_FIELDS)):
        rule: dict = {}
        if maybe(tc):
            rule["threshold"] = tc.draw(gs.integers(1, 500))
        if maybe(tc):
            rule["enabled"] = maybe(tc)
        out[name] = rule
    return out


def thresholds(base: Thresholds, rules: dict) -> Thresholds:
    updates: dict = {}
    off = set(base.disabled)
    for name, rule in rules.items():
        if "threshold" in rule:
            updates[SMELL_FIELDS[name]] = rule["threshold"]
        if rule.get("enabled") is False:
            off.add(name)
        elif rule.get("enabled") is True:
            off.discard(name)
    updates["disabled"] = tuple(name for name in SMELL_FIELDS if name in off)
    return base.model_copy(update=updates)


class Document:
    """A document being drawn, beside the config fields it must load as."""

    def __init__(self, tc: hegel.TestCase, shapes: Counter[str]) -> None:
        self.tc = tc
        self.shapes = shapes
        self.names = some(tc, LAYERS, min_size=1)
        layers = {name: {"modules": some(tc, PATTERNS)} for name in self.names}
        self.raw: dict = {"layers": layers}
        self.expected: dict = {
            "layers": tuple(
                LayerSpec(name=n, patterns=tuple(layers[n]["modules"])) for n in self.names
            ),
            "forbid": (),
        }

    def put(self, key: str, raw: object, loaded: object) -> None:
        if maybe(self.tc):
            self.shapes[key] += 1
            self.raw[key] = raw
            self.expected[key] = loaded

    def put_forbid(self) -> None:
        name = gs.sampled_from(self.names)
        pairs = self.tc.draw(gs.lists(gs.tuples(name, name), max_size=3))
        reasons = ["why: it must" if maybe(self.tc) else "" for _ in pairs]
        self.put(
            "forbid",
            [
                {"from": a, "to": b, **({"reason": why} if why else {})}
                for (a, b), why in zip(pairs, reasons, strict=True)
            ],
            tuple(
                ForbidRule(from_layer=a, to_layer=b, reason=why)
                for (a, b), why in zip(pairs, reasons, strict=True)
            ),
        )

    def put_scalars(self) -> None:
        limit = self.tc.draw(gs.integers(0, 10_000))
        self.put("max_modules", limit, limit)
        floor = self.tc.draw(gs.integers(0, len(self.names)))
        self.put("min_layers_present", floor, floor)
        flag = maybe(self.tc)
        self.put("exclude_type_checking_imports", flag, flag)

    def put_affected(self) -> None:
        globs = some(self.tc, ("uv.lock", "data/**/*.json", "docs/*"))
        if maybe(self.tc):
            self.raw["affected"] = {"run_all_when_changed": globs}
            self.expected["run_all_when_changed"] = tuple(globs)
            self.shapes["affected"] += 1

    def put_health(self) -> None:
        project = smells(self.tc)
        sections = {glob: smells(self.tc) for glob in some(self.tc, ("tests/**", "bench/*.py"))}
        default = thresholds(Thresholds(), project)
        self.put(
            "health",
            {"smells": project, "paths": {g: {"smells": s} for g, s in sections.items()}},
            HealthRules(
                default=default,
                sections=tuple(
                    PathLimits(glob=g, thresholds=thresholds(default, s))
                    for g, s in sections.items()
                ),
            ),
        )


def required_entry(tc: hegel.TestCase) -> dict:
    entry = {"source": "@entrypoints", "must_reach": tc.draw(gs.sampled_from(PATTERNS[:3]))}
    if maybe(tc):
        entry["source"] = "app.cli.**"
    elif maybe(tc):
        entry["within"] = "app.**"
    if maybe(tc):
        entry["reason"] = "why: it must"
    return entry


def sdp_section(tc: hegel.TestCase) -> dict:
    sdp = {}
    if maybe(tc):
        sdp["enabled"] = maybe(tc)
    if maybe(tc):
        sdp["tolerance"] = tc.draw(gs.sampled_from((0, 1, 0.25, 0.1)))
    if maybe(tc):
        sdp["mode"] = tc.draw(gs.sampled_from(("error", "warn")))
    # A block with settings and no `enabled` is refused (#1591).
    if sdp and "enabled" not in sdp:
        sdp["enabled"] = maybe(tc)
    return sdp


@hegel.composite
def documents(tc: hegel.TestCase, shapes: Counter[str]) -> tuple[dict, LayerConfig]:
    """A valid document, and the config it must load as."""
    document = Document(tc, shapes)
    document.put_forbid()
    required = [required_entry(tc) for _ in range(tc.draw(gs.integers(0, 2)))]
    document.put("required", required, tuple(RequiredRule(**entry) for entry in required))
    for key in ("exclude", "roots"):
        values = some(tc, ("gen", "vendor", "third_party"))
        document.put(key, values, tuple(values))
    sdp = sdp_section(tc)
    document.put("sdp", sdp, SdpConfig(**sdp))
    document.put_scalars()
    document.put_affected()
    document.put_health()
    return document.raw, LayerConfig(**document.expected)


def write(directory: Path, document: dict, roots: tuple[str, ...], text: str | None = None) -> Path:
    for root in roots:
        (directory / root).mkdir(exist_ok=True)
    path = directory / "archy.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False) if text is None else text)
    return path


def test_valid_documents_load_as_written() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=60)
    def run(tc: hegel.TestCase) -> None:
        document, expected = tc.draw(documents(shapes))
        style = tc.draw(gs.sampled_from((True, False)))
        text = yaml.safe_dump(document, default_flow_style=style, sort_keys=maybe(tc))
        with tempfile.TemporaryDirectory() as tmp:
            loaded = load_config(write(Path(tmp), document, expected.roots, text))
        # `sort_keys` reorders mappings, and layer and section order follow the file.
        written = yaml.safe_load(text)
        layer_order = list(written["layers"])
        assert [layer.name for layer in loaded.layers] == layer_order, text
        health = loaded.health
        wanted_health = expected.health
        assert sorted(health.sections, key=lambda s: s.glob) == sorted(
            wanted_health.sections, key=lambda s: s.glob
        ), text
        assert health.default == wanted_health.default, text
        ordered = tuple(sorted(expected.layers, key=lambda s: layer_order.index(s.name)))
        assert loaded == expected.model_copy(update={"layers": ordered, "health": health}), text

    run()
    wanted = ["forbid", "required", "exclude", "roots", "sdp", "max_modules", "health"]
    wanted += ["min_layers_present", "exclude_type_checking_imports", "affected"]
    assert all(shapes[k] for k in wanted), shapes


BASE = {
    "layers": {"low": {"modules": ["app.low.**"]}, "high": {"modules": ["app.high.**"]}},
    "forbid": [{"from": "low", "to": "high"}],
}


def set_at(*keys: object):
    """A defect that assigns the last element of `keys` at the path before it."""
    *path, key, value = keys

    def apply(document: dict) -> None:
        node: object = document
        for step in path:
            node = node[step]
        node[key] = value

    return apply


REQUIRED = {"source": "app.**", "must_reach": "app.low"}
# (defect, text the refusal must contain)
DEFECTS = (
    (set_at("forbidden", []), "forbidden"),
    (set_at("layers", "low", "module", []), "module"),
    (set_at("layers", "low", "modules", "app.**"), "modules"),
    (set_at("layers", "low", "modules", ["app..x"]), "empty path segment"),
    (set_at("layers", "low", "modules", ["**"]), "Python package name"),
    (set_at("layers", []), "layers"),
    (set_at("forbid", {}), "forbid"),
    (set_at("forbid", 0, "to", "hihg"), "hihg"),
    (set_at("forbid", 0, "reason", 3), "reason"),
    (set_at("forbid", 0, "severity", "x"), "severity"),
    (set_at("forbid", [{"from": "low"}]), "'to'"),
    (set_at("required", [{**REQUIRED, "must_reach": "app.class"}]), "must_reach"),
    (set_at("required", [{**REQUIRED, "within": "app.**"}]), "within"),
    (set_at("required", [{"source": "app.**"}]), "must_reach"),
    (set_at("required", [{**REQUIRED, "reason": 3}]), "reason"),
    (set_at("exclude", ["src/gen"]), "src/gen"),
    (set_at("exclude", [""]), "exclude"),
    (set_at("roots", ["no_such_dir"]), "no_such_dir"),
    (set_at("sdp", {"enabled": "yes"}), "sdp.enabled"),
    (set_at("sdp", {"tolerance": -0.1}), "sdp.tolerance"),
    (set_at("sdp", {"tolerance": float("nan")}), "sdp.tolerance"),
    (set_at("sdp", {"tolerance": True}), "sdp.tolerance"),
    (set_at("sdp", {"mode": "off"}), "sdp.mode"),
    (set_at("max_modules", -1), "max_modules"),
    (set_at("max_modules", True), "max_modules"),
    (set_at("min_layers_present", 3), "min_layers_present"),
    (set_at("exclude_type_checking_imports", 1), "exclude_type_checking_imports"),
    (set_at("affected", {"run_all_when_changed": "uv.lock"}), "run_all_when_changed"),
    (set_at("affected", {"run_all_when_changed": ["/abs"]}), "/abs"),
    (set_at("health", {"smells": {"Large method": {}}}), "Large method"),
    (set_at("health", {"smells": {"Large Method": {"threshold": 0}}}), "threshold"),
    (set_at("health", {"paths": {"a**/x": {}}}), "a**/x"),
)


def test_each_defect_is_refused_and_named() -> None:
    drawn: Counter[int] = Counter()

    @hegel_test(test_cases=300)
    def run(tc: hegel.TestCase) -> None:
        index = tc.draw(gs.integers(0, len(DEFECTS) - 1))
        defect, named = DEFECTS[index]
        document = copy.deepcopy(BASE)
        defect(document)
        drawn[index] += 1
        with tempfile.TemporaryDirectory() as tmp, pytest.raises(LayerConfigError) as refusal:
            load_config(write(Path(tmp), document, ()))
        assert named in str(refusal.value)

    run()
    assert set(drawn) == set(range(len(DEFECTS))), drawn


def indent_of(line: str) -> int:
    return len(line) - len(line.lstrip())


def in_block(line: str, indent: int) -> bool:
    """Whether `line` still belongs to the block of a key written at `indent`.

    PyYAML does not indent a list under its key, so `- ` lines at that depth belong to it.
    """
    if indent_of(line) == indent:
        return line.lstrip().startswith("- ")
    return indent_of(line) > indent


def repeating(key: str) -> str:
    """`BASE` as YAML, with `key` written a second time."""
    lines = yaml.safe_dump(BASE, sort_keys=False).splitlines()
    at = next(i for i, line in enumerate(lines) if line.lstrip("- ").startswith(f"{key}:"))
    repeat = lines[at].partition(":")[0].replace("- ", "  ") + ": x"
    # Repeat the key after its own block, at the same indentation.
    indent = indent_of(repeat)
    end = at + 1
    while end < len(lines) and in_block(lines[end], indent):
        end += 1
    return "\n".join([*lines[:end], repeat, *lines[end:]])


def test_a_repeated_key_is_refused() -> None:
    @hegel_test(test_cases=30)
    def run(tc: hegel.TestCase) -> None:
        key = tc.draw(gs.sampled_from(("layers", "forbid", "low", "modules", "from")))
        text = repeating(key)
        refused = pytest.raises(LayerConfigError, match=f"duplicate key '{key}'")
        with tempfile.TemporaryDirectory() as tmp, refused:
            load_config(write(Path(tmp), BASE, (), text))

    run()


def check_discovery(tc: hegel.TestCase, top: Path, shapes: Counter[str]) -> None:
    depth = tc.draw(gs.integers(1, 4))
    chain = [top]
    for i in range(depth):
        chain.append(chain[-1] / f"d{i}")
    chain[-1].mkdir(parents=True)
    holders = [d for d in chain if maybe(tc)]
    for directory in holders:
        (directory / "archy.yaml").write_text("layers: {}\n")
    start = chain[-1]
    if maybe(tc):
        start = start / "module.py"
        start.write_text("")
    assert_nearest(discover_config(start), holders, top, shapes)


def assert_nearest(
    found: Path | None, holders: list[Path], top: Path, shapes: Counter[str]
) -> None:
    if holders:
        assert found == holders[-1] / "archy.yaml"
        shapes["several" if len(holders) > 1 else "one"] += 1
    else:
        # Anything found must sit above the scratch tree.
        assert found is None or not found.is_relative_to(top)
        shapes["none"] += 1


def test_discovery_picks_the_nearest_config() -> None:
    shapes: Counter[str] = Counter()

    @hegel_test(test_cases=40)
    def run(tc: hegel.TestCase) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            check_discovery(tc, Path(tmp).resolve(), shapes)

    run()
    assert all(shapes[k] for k in ("none", "one", "several")), shapes

"""Tests for layers: config."""

from __future__ import annotations

from pathlib import Path

import networkx as nx
import pytest

from archy.layers import (
    ForbidRule,
    LayerConfigError,
    compute_coverage,
    discover_config,
    governed_roots,
    load_config,
    match_layer,
)
from tests.layers_helpers import _cfg


def test_load_config_minimal(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(
        "layers:\n"
        "  core:\n"
        "    modules: [myapp.core.**]\n"
        "  cli:\n"
        "    modules: [myapp.cli.**]\n"
        "forbid:\n"
        "  - {from: core, to: cli}\n"
    )
    config = load_config(cfg)
    assert {layer.name for layer in config.layers} == {"core", "cli"}
    assert config.forbid == (ForbidRule(from_layer="core", to_layer="cli"),)


def test_load_config_missing_file(tmp_path: Path):
    with pytest.raises(LayerConfigError, match="not found"):
        load_config(tmp_path / "missing.yaml")


def test_load_config_non_utf8_names_path_and_reason(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_bytes(b"layers: {}\n# \xff\n")
    with pytest.raises(LayerConfigError) as caught:
        load_config(cfg)
    assert str(cfg) in str(caught.value)
    assert "utf-8" in str(caught.value)
    assert isinstance(caught.value.__cause__, UnicodeDecodeError)


def test_load_config_read_error_names_path_and_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers: {}\n", encoding="utf-8")
    error = PermissionError("permission denied")

    def unreadable(path: Path, limit: int) -> bytes:
        raise error

    monkeypatch.setattr("archy.layers_config.read_capped", unreadable)
    with pytest.raises(LayerConfigError) as caught:
        load_config(cfg)
    assert str(cfg) in str(caught.value)
    assert str(error) in str(caught.value)
    assert caught.value.__cause__ is error


def test_load_config_utf8_layer_name(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers: {caf\u00e9: {modules: [pkg.**]}}\n", encoding="utf-8")
    assert load_config(cfg).layers[0].name == "caf\u00e9"


def test_load_config_malformed_yaml(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers: {core: [unclosed]\n")
    with pytest.raises(LayerConfigError, match="parse YAML"):
        load_config(cfg)


def test_load_config_unknown_layer_in_forbid(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(
        "layers:\n  core: {modules: [myapp.core.**]}\nforbid:\n  - {from: core, to: ghost}\n"
    )
    with pytest.raises(LayerConfigError, match="ghost"):
        load_config(cfg)


def test_load_config_missing_forbid_key(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers:\n  core: {modules: [myapp.core.**]}\nforbid:\n  - {from: core}\n")
    with pytest.raises(LayerConfigError, match="missing required key"):
        load_config(cfg)


def test_load_config_exclude_omitted_defaults_to_empty(tmp_path: Path):
    assert _cfg(tmp_path, "layers:\n  core: {modules: [myapp.core.**]}\nforbid: []\n").exclude == ()


def test_load_config_exclude_parsed(tmp_path: Path):
    config = _cfg(
        tmp_path,
        "layers:\n  core: {modules: [myapp.core.**]}\n"
        "forbid: []\n"
        "exclude:\n  - baml_client\n  - generated\n",
    )
    assert config.exclude == ("baml_client", "generated")


def test_load_config_exclude_must_be_list_of_strings(tmp_path: Path):
    with pytest.raises(LayerConfigError, match="exclude"):
        _cfg(
            tmp_path,
            "layers: {core: {modules: [myapp.core.**]}}\nforbid: []\nexclude: not_a_list\n",
        )


def test_load_config_roots_omitted_defaults_to_empty(tmp_path: Path):
    assert _cfg(tmp_path, "layers:\n  core: {modules: [myapp.core.**]}\nforbid: []\n").roots == ()


def test_load_config_roots_parsed(tmp_path: Path):
    (tmp_path / "app").mkdir()
    (tmp_path / "experiments").mkdir()
    config = _cfg(
        tmp_path,
        "layers:\n  core: {modules: [app.**]}\nforbid: []\nroots:\n  - app\n  - experiments\n",
    )
    assert config.roots == ("app", "experiments")


def test_load_config_roots_must_be_list_of_strings(tmp_path: Path):
    with pytest.raises(LayerConfigError, match="roots"):
        _cfg(tmp_path, "layers: {core: {modules: [app.**]}}\nforbid: []\nroots: not_a_list\n")


def test_load_config_rejects_missing_roots_directory(tmp_path: Path):
    with pytest.raises(LayerConfigError, match=r"`roots` entry 'missing'.*does not exist"):
        _cfg(tmp_path, "layers: {}\nforbid: []\nroots:\n  - missing\n")


def test_load_config_rejects_roots_file(tmp_path: Path):
    (tmp_path / "module.py").write_text("x = 1\n")

    with pytest.raises(LayerConfigError, match=r"`roots` entry 'module\.py'.*not a directory"):
        _cfg(tmp_path, "layers: {}\nforbid: []\nroots:\n  - module.py\n")


def test_load_config_rejects_roots_outside_project(tmp_path: Path):
    outside = tmp_path.parent / "outside-root"
    outside.mkdir(exist_ok=True)

    with pytest.raises(LayerConfigError, match=r"`roots` entry '\.\./outside-root'.*outside"):
        _cfg(tmp_path, "layers: {}\nforbid: []\nroots:\n  - ../outside-root\n")


def test_load_config_rejects_symlink_roots_outside_project(tmp_path: Path):
    outside = tmp_path.parent / "outside-symlink-target"
    outside.mkdir(exist_ok=True)
    (tmp_path / "linked-root").symlink_to(outside, target_is_directory=True)

    with pytest.raises(LayerConfigError, match=r"`roots` entry 'linked-root'.*outside"):
        _cfg(tmp_path, "layers: {}\nforbid: []\nroots:\n  - linked-root\n")


@pytest.mark.parametrize(
    "body, message",
    [
        # A list holding a non-string or an empty string is as invalid as a
        # non-list: `modules: [5]` otherwise loads as a layer with zero
        # patterns, a rule set that cannot fire while `check` exits 0 (#804).
        (
            "layers: {ui: {modules: [5]}}\nforbid: []\n",
            "must define `modules` as a list of non-empty strings",
        ),
        (
            "layers: {ui: {modules: ['']}}\nforbid: []\n",
            "must define `modules` as a list of non-empty strings",
        ),
        (
            "layers: {ui: {modules: [app.**]}}\nforbid: []\nexclude: [5]\n",
            "`exclude` must be a list of non-empty strings",
        ),
        (
            "layers: {ui: {modules: [app.**]}}\nforbid: []\nexclude: ['']\n",
            "`exclude` must be a list of non-empty strings",
        ),
        (
            "layers: {ui: {modules: [app.**]}}\nforbid: []\nroots: [5]\n",
            "`roots` must be a list of non-empty strings",
        ),
        (
            "layers: {ui: {modules: [app.**]}}\nforbid: []\nroots: ['']\n",
            "`roots` must be a list of non-empty strings",
        ),
    ],
)
def test_load_config_list_entries_must_be_non_empty_strings(
    tmp_path: Path, body: str, message: str
):
    with pytest.raises(LayerConfigError, match=message):
        _cfg(tmp_path, body)


@pytest.mark.parametrize(
    "bad",
    [
        "**",  # leading ** -> contracts root extraction would yield "**"
        "*",  # leading * -> root "*"
        "**.*",  # floating needs a real package name after the **
        "**.",  # nothing after the **
        "**.import",  # keyword is never a package name
        "*foo",  # wildcard not a whole segment
        "foo**bar",  # ** not a whole segment -> previously a wrong regex
        ".foo",  # leading dot -> empty root segment
        "foo.",  # trailing dot -> empty trailing segment
        "a..b",  # doubled dot -> empty segment between them
        "import",  # Python keyword -> never an importable package name
        "class.foo",  # keyword root would defer to a cryptic import-linter error
    ],
)
def test_load_config_rejects_malformed_layer_pattern(tmp_path: Path, bad: str):
    # Malformed patterns must fail at load with a clear archy error rather than
    # surfacing later as a cryptic import-linter ModuleNotFoundError or a
    # silently-wrong match regex. Quote the pattern to keep YAML happy.
    with pytest.raises(LayerConfigError, match="invalid module pattern"):
        _cfg(tmp_path, f'layers:\n  core: {{modules: ["{bad}"]}}\nforbid: []\n')


@pytest.mark.parametrize("good", ["myapp", "myapp.core.**", "myapp.*", "app.routers.user"])
def test_load_config_accepts_canonical_layer_patterns(tmp_path: Path, good: str):
    config = _cfg(tmp_path, f'layers:\n  core: {{modules: ["{good}"]}}\nforbid: []\n')
    assert config.layers[0].patterns == (good,)


def test_floating_pattern_matches_whole_segments_at_any_depth(tmp_path: Path):
    config = _cfg(tmp_path, 'layers:\n  svc: {modules: ["**.services.**"]}\nforbid: []\n')
    layers = config.layers
    assert match_layer("services", layers) == "svc"  # zero leading segments
    assert match_layer("conduit.services", layers) == "svc"
    assert match_layer("conduit.services.user", layers) == "svc"
    assert match_layer("a.b.services.user.deep", layers) == "svc"
    assert match_layer("myservices.x", layers) is None  # whole segment only
    assert match_layer("conduit.myservices", layers) is None
    assert match_layer("conduit.services_x", layers) is None


def test_coverage_counts_modules_a_floating_pattern_reaches(tmp_path: Path):
    """A floating pattern names no root, so coverage must not scope by one.

    `lib.services.z` sits under a root (`lib`) that no pattern's first segment
    names. Scoping by the bogus root `**` counted it as outside and zeroed the
    coverage of a config whose only layer is floating.
    """
    config = _cfg(tmp_path, 'layers:\n  svc: {modules: ["**.services.**"]}\nforbid: []\n')
    graph = nx.DiGraph()
    graph.add_edge("lib.services.z", "lib.services.y")
    graph.add_edge("lib.other", "lib.services.y")
    coverage = compute_coverage(graph, config)
    assert governed_roots(config) == frozenset()
    assert coverage.modules_outside_declared_roots == 0
    assert coverage.modules_total == 3
    assert coverage.modules_matched == 2
    assert coverage.unlayered_modules == ("lib.other",)
    assert coverage.edges_governed == 1


def test_floating_pattern_overlap_is_a_loud_error(tmp_path: Path):
    config = _cfg(
        tmp_path,
        'layers:\n  api: {modules: ["**.api.**"]}\n  data: {modules: ["**.data.**"]}\nforbid: []\n',
    )
    with pytest.raises(LayerConfigError, match="matches multiple layers"):
        match_layer("conduit.api.data", config.layers)


def test_discover_finds_config_in_parent(tmp_path: Path):
    (tmp_path / "archy.yaml").write_text("layers: {}\n")
    nested = tmp_path / "src" / "pkg"
    nested.mkdir(parents=True)
    assert discover_config(nested) == (tmp_path / "archy.yaml")


@pytest.mark.parametrize("marker", [".git", ".hg", ".jj", ".svn", ".sl"])
def test_discover_accepts_a_config_linked_within_any_repository(tmp_path: Path, marker: str):
    (tmp_path / marker).mkdir()
    (tmp_path / "archy.yaml").write_text("layers: {}\n")
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "archy.yaml").symlink_to("../archy.yaml")
    assert discover_config(nested) == nested / "archy.yaml"


@pytest.mark.parametrize("marker", [".git", ".hg", ".jj", ".svn", ".sl"])
def test_discover_refuses_a_config_linked_out_of_the_repository(tmp_path: Path, marker: str):
    (tmp_path / "archy.yaml").write_text("layers: {}\n")
    project = tmp_path / "project"
    (project / marker).mkdir(parents=True)
    (project / "archy.yaml").symlink_to("../archy.yaml")
    with pytest.raises(LayerConfigError, match="symlink to a file outside"):
        discover_config(project)


def test_discover_returns_none_when_absent(tmp_path: Path):
    assert discover_config(tmp_path) is None


def test_load_config_max_modules_valid(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers: {}\nforbid: []\nmax_modules: 2500\n")
    assert load_config(cfg).max_modules == 2500


def test_load_config_max_modules_absent_is_none(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers: {}\nforbid: []\n")
    assert load_config(cfg).max_modules is None


def test_load_config_max_modules_zero_allowed(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers: {}\nforbid: []\nmax_modules: 0\n")
    assert load_config(cfg).max_modules == 0


@pytest.mark.parametrize("bad", ["-1", "3.5", "'lots'", "true"])
def test_load_config_max_modules_rejects_invalid(tmp_path: Path, bad: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(f"layers: {{}}\nforbid: []\nmax_modules: {bad}\n")
    with pytest.raises(LayerConfigError, match="max_modules"):
        load_config(cfg)


def test_bare_qualname_pattern_hints_at_unlayered_descendants(tmp_path: Path):
    """The walkthrough's own config shape: `modules: ["shipping.store"]`.

    `_translate_pattern` matches that exactly, so every submodule is unlayered
    and no forbid rule can fire -- while import-linter, matching the identical
    string by package, governs the whole subtree.
    """
    config = _cfg(
        tmp_path,
        "layers:\n"
        "  store:\n"
        "    modules: ['shipping.store']\n"
        "  api:\n"
        "    modules: ['shipping.api']\n"
        "forbid:\n"
        "  - {from: store, to: api}\n",
    )
    graph = nx.DiGraph()
    graph.add_nodes_from(
        ["shipping.store", "shipping.store.repository", "shipping.api", "shipping.api.context"]
    )
    graph.add_edges_from([("shipping.store.repository", "shipping.api.context")])

    coverage = compute_coverage(graph, config)

    assert coverage.governs_no_edges is True
    hints = {hint.layer: hint for hint in coverage.exact_pattern_hints}
    assert set(hints) == {"store", "api"}
    assert hints["store"].pattern == "shipping.store"
    assert hints["store"].unlayered_descendants == ("shipping.store.repository",)
    assert hints["store"].suggestion == "shipping.store.**"


def test_glob_patterns_never_hint(tmp_path: Path):
    """A glob author got what globbing gives; an unlayered descendant of one is
    a different problem, and hinting "you wrote an exact pattern" about it would
    be a false positive.

    `shipping.*` matches a single segment, so `shipping.store` is layered and
    `shipping.store.repository` is not. That unlayered descendant is the fixture
    precondition: it is exactly what a bare `shipping.store` pattern would
    (correctly) be hinted about, so it is asserted first. The earlier fixture
    used `shipping.store.**`, which matched both nodes and left nothing
    unlayered, and the hint scan iterates only over unlayered modules (#440).
    """
    config = _cfg(
        tmp_path,
        "layers:\n  store:\n    modules: ['shipping.*']\nforbid: []\n",
    )
    graph = nx.DiGraph()
    graph.add_nodes_from(["shipping.store", "shipping.store.repository"])

    coverage = compute_coverage(graph, config)

    assert coverage.unlayered_modules == ("shipping.store.repository",)
    assert coverage.exact_pattern_hints == ()


@pytest.mark.parametrize(("raw", "expected"), [("true", True), ("false", False), (None, None)])
def test_load_config_exclude_type_checking_imports(tmp_path: Path, raw: str | None, expected):
    cfg = tmp_path / "archy.yaml"
    extra = "" if raw is None else f"exclude_type_checking_imports: {raw}\n"
    cfg.write_text("layers: {}\nforbid: []\n" + extra)
    assert load_config(cfg).exclude_type_checking_imports is expected


@pytest.mark.parametrize("bad", ["1", "'yes'", "[true]"])
def test_load_config_exclude_type_checking_imports_rejects_a_non_boolean(tmp_path: Path, bad: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(f"layers: {{}}\nforbid: []\nexclude_type_checking_imports: {bad}\n")
    with pytest.raises(LayerConfigError, match="exclude_type_checking_imports"):
        load_config(cfg)


@pytest.mark.parametrize("raw", ["0", "0.0", "0.25", "1", "1.0"])
def test_load_config_sdp_tolerance_accepts_unit_interval_bounds(tmp_path: Path, raw: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(f"layers: {{}}\nforbid: []\nsdp:\n  enabled: true\n  tolerance: {raw}\n")
    assert load_config(cfg).sdp.tolerance == float(raw)


@pytest.mark.parametrize(
    "bad",
    [
        ".nan",
        ".inf",
        "-.inf",
        "-0.1",
        "-5",
        "1.01",
        "2",
        pytest.param("1" + "0" * 400, id="int-too-large-for-float"),
        pytest.param("-1" + "0" * 400, id="negative-int-too-large-for-float"),
    ],
)
def test_load_config_sdp_tolerance_rejects_non_finite_or_out_of_range(tmp_path: Path, bad: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(f"layers: {{}}\nforbid: []\nsdp:\n  enabled: true\n  tolerance: {bad}\n")
    with pytest.raises(LayerConfigError, match=r"sdp\.tolerance"):
        load_config(cfg)


@pytest.mark.parametrize("bad", ['"0.5"', "high", "true", "[0.5]"])
def test_load_config_sdp_tolerance_rejects_a_non_number(tmp_path: Path, bad: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(f"sdp:\n  tolerance: {bad}\n")
    with pytest.raises(LayerConfigError, match=r"`sdp\.tolerance` must be a number"):
        load_config(cfg)


def test_load_config_accepts_a_floating_pattern_that_ends_at_its_package(tmp_path: Path):
    """`**.services` is the shortest floating pattern: `**` and one package name."""
    cfg = tmp_path / "archy.yaml"
    cfg.write_text("layers:\n  a: {modules: ['**.services']}\n")
    assert load_config(cfg).layers[0].patterns == ("**.services",)


@pytest.mark.parametrize("pattern", ["pkg.1x", "**.services.1x"])
def test_load_config_checks_the_first_segment_after_the_package(tmp_path: Path, pattern: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(f"layers:\n  a: {{modules: ['{pattern}']}}\n")
    with pytest.raises(LayerConfigError, match="segment '1x' must be a package name"):
        load_config(cfg)


@pytest.mark.parametrize(
    ("body", "dup_key"),
    [
        (
            "layers:\n  domain: {modules: [app.domain.**]}\n"
            "forbid:\n  - {from: domain, to: domain}\nforbid: []\n",
            "forbid",
        ),
        (
            "layers:\n  domain: {modules: [app.domain.**]}\n"
            "  domain: {modules: [app.other.**]}\nforbid: []\n",
            "domain",
        ),
        (
            "layers:\n  domain:\n    modules: [app.domain.**]\n    modules: []\nforbid: []\n",
            "modules",
        ),
    ],
)
def test_load_config_rejects_duplicate_mapping_keys(tmp_path: Path, body: str, dup_key: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(body)
    with pytest.raises(LayerConfigError, match=dup_key):
        load_config(cfg)


def test_load_config_allows_merge_key_override_and_chained_merge(tmp_path: Path):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(
        "layers:\n"
        "  domain: &d\n"
        "    modules: [domain.**]\n"
        "  infra: &i\n"
        "    <<: *d\n"
        "    modules: [infra.**]\n"
        "  api:\n"
        "    <<: *i\n"
        "    modules: [api.**]\n"
        "forbid: []\n"
    )
    loaded = load_config(cfg)
    assert [(layer.name, layer.patterns) for layer in loaded.layers] == [
        ("domain", ("domain.**",)),
        ("infra", ("infra.**",)),
        ("api", ("api.**",)),
    ]


@pytest.mark.parametrize("bad_yaml", ["? [a, b]\n: 1\n", "layers: !!map [a]\nforbid: []\n"])
def test_load_config_malformed_mapping_keys_raise_layer_config_error(tmp_path: Path, bad_yaml: str):
    cfg = tmp_path / "archy.yaml"
    cfg.write_text(bad_yaml)
    with pytest.raises(LayerConfigError):
        load_config(cfg)

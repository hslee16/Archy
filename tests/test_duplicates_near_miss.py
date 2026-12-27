"""Type-3 near-miss: token-multiset overlap (#246), from source files to output."""

from __future__ import annotations

import json as _json
from collections import Counter
from pathlib import Path

import pytest
from click.testing import CliRunner

from archy.cli import main
from archy.complexity import (
    extract_token_bags,
)
from archy.duplicates import (
    _jaccard,
    compute_duplicates,
    compute_near_duplicates,
)
from archy.graph import parse_project
from tests.duplicates_helpers import make_pkg


def test_jaccard_multiset_math():
    assert _jaccard(Counter("aabbc"), Counter("aabbc")) == 1.0
    # inter = min per token = a:2,b:1 -> 3; union = max = a:2,b:2,c:1 -> 5
    assert _jaccard(Counter("aab"), Counter("abbc")) == pytest.approx(2 / 5)
    assert _jaccard(Counter(), Counter()) == 0.0


def test_extract_token_bags_folds_like_shape_hash():
    # A rename + literal change (Type-2) must yield the IDENTICAL bag: the bag
    # reuses shape-hash's identifier/literal folding.
    seed = b"def f(xs):\n    t = 0\n    for x in xs:\n        t = t + x\n    return t\n"
    t2 = b"def g(ys):\n    s = 9\n    for y in ys:\n        s = s + y\n    return s\n"
    assert extract_token_bags(seed)[1] == extract_token_bags(t2)[1]


_NEAR_BODY = (
    "def {n}(items):\n"
    "    total = 0\n"
    "    kept = []\n"
    "    for it in items:\n"
    "        if it > 0:\n"
    "            total = total + it\n"
    "            kept.append(it)\n"
    "    return total, kept\n"
)


def _near_variant(name: str, *, after: str = "kept = []", insert: str = "seen = set()") -> str:
    """`_NEAR_BODY` with one statement inserted: a Type-3 clone with its own shape_hash."""
    return _NEAR_BODY.format(n=name).replace(f"    {after}\n", f"    {after}\n    {insert}\n")


def test_near_miss_clusters_gapped_clone(tmp_path: Path):
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    # beta = alpha + one inserted statement -> different shape_hash (Type-3).
    (pkg / "b.py").write_text(_near_variant("beta"))
    modules, results = parse_project(tmp_path)
    assert compute_duplicates(modules, results, min_size=10) == []  # shapes differ
    near = compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups
    assert len(near) == 1
    g = near[0]
    assert g.category == "near_miss"
    # beta's token bag is alpha's 52 tokens plus the 9 the inserted statement
    # folds to, and a multiset superset makes the intersection alpha's bag and
    # the union beta's, so Jaccard is 52 / 61. Pinned, because `>= 0.8` is what
    # `min_similarity=0.8` already guarantees about every group the scan can
    # return: a containment score would read 1.0 here and still pass (#440).
    assert g.similarity == pytest.approx(52 / 61)
    assert {m.qualified_name for m in g.members} == {"alpha", "beta"}


_LOOP = (
    "    for it in items:\n"
    "        if it > 0:\n"
    "            total = total + it\n"
    "            kept.append(it)\n"
)


def _big_near_body(name: str, extra: str = "") -> str:
    """A function of six `_LOOP`s, so it is much larger than `_NEAR_BODY`."""
    head = f"def {name}(items):\n    total = 0\n    kept = []\n"
    return head + _LOOP * 6 + extra + "    return total, kept\n"


def test_near_miss_groups_rank_by_similarity_before_size(tmp_path: Path):
    """The more similar pair ranks first even though the other pair is four times the size.

    Pair A is `_NEAR_BODY` plus one inserted statement (Jaccard 52/61 = 0.852, redundancy 61).
    Pair B is a much larger function plus five inserted statements, so it is the less similar
    pair (0.838) and the bigger one (redundancy 259). Sorting by redundancy would put B first.
    """
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="a_one"))
    (pkg / "b.py").write_text(_near_variant("a_two"))
    extra = (
        "    seen = set()\n"
        "    seen.add(total)\n"
        "    count = len(seen)\n"
        "    other = [count]\n"
        "    more = other\n"
    )
    (pkg / "c.py").write_text(_big_near_body("b_one"))
    (pkg / "d.py").write_text(_big_near_body("b_two", extra))
    modules, results = parse_project(tmp_path)

    groups = compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups

    # the fixture reaches the branch: similarity and size disagree about the order
    by_name = {g.members[0].qualified_name: g for g in groups}
    sim_a, sim_b = by_name["a_one"].similarity, by_name["b_one"].similarity
    assert sim_a is not None
    assert sim_b is not None
    assert sim_a > sim_b
    assert by_name["a_one"].redundancy < by_name["b_one"].redundancy
    assert [g.members[0].qualified_name for g in groups] == ["a_one", "b_one"]
    assert by_name["a_one"].similarity == pytest.approx(52 / 61)
    # a near-miss is never byte-identical, and `_near_miss_group` never sets the flag
    assert [g.exact for g in groups] == [False, False]


def test_near_miss_members_order_by_module_then_line_then_name(tmp_path: Path):
    """Same order as the exact pass: module, then line, then name.

    pkg.a holds zeta (line 1) and alpha (line 10), so line order and name order
    disagree; pkg.b sorts after both. Each function is a distinct one-statement
    variant of `_NEAR_BODY`, so all three shapes are singletons and the exact
    pass cannot claim them.
    """
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="zeta") + "\n" + _near_variant("alpha"))
    (pkg / "b.py").write_text(_near_variant("beta", after="total = 0", insert="count = 1"))
    modules, results = parse_project(tmp_path)
    assert compute_duplicates(modules, results, min_size=10) == []
    (group,) = compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups
    assert [(m.module, m.line, m.qualified_name) for m in group.members] == [
        ("pkg.a", 1, "zeta"),
        ("pkg.a", 10, "alpha"),
        ("pkg.b", 1, "beta"),
    ]


def test_near_miss_excludes_unrelated(tmp_path: Path):
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(
        "def gamma(text):\n"
        "    parts = text.split(',')\n"
        "    out = {}\n"
        "    for p in parts:\n"
        "        k, v = p.split('=')\n"
        "        out[k] = v.strip()\n"
        "    return out\n"
    )
    modules, results = parse_project(tmp_path)
    assert compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups == ()


def test_near_miss_excludes_exact_clustered(tmp_path: Path):
    # Two byte-identical bodies share a shape_hash (an exact cluster): one shape,
    # so there is nothing for the near-miss pass to pair it with.
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(_NEAR_BODY.format(n="beta"))
    modules, results = parse_project(tmp_path)
    assert len(compute_duplicates(modules, results, min_size=10)) == 1  # exact cluster
    assert compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups == ()


def test_a_second_exact_copy_does_not_hide_the_gapped_clone(tmp_path: Path):
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(_NEAR_BODY.format(n="beta"))
    (pkg / "c.py").write_text(_near_variant("gamma"))
    modules, results = parse_project(tmp_path)

    (exact,) = compute_duplicates(modules, results, min_size=10)
    (near,) = compute_near_duplicates(modules, results, min_size=10, min_similarity=0.8).groups

    assert [m.qualified_name for m in exact.members] == ["alpha", "beta"]
    assert [m.qualified_name for m in near.members] == ["alpha", "beta", "gamma"]
    assert near.member_count == 3
    assert near.similarity == pytest.approx(52 / 61)
    # The middle of the three sizes, one of the two copies', not the gapped one's.
    assert near.size == exact.size
    assert near.redundancy == exact.size * 2


def test_cli_duplicates_near_miss_json(tmp_path: Path):
    pkg = make_pkg(tmp_path)
    (pkg / "a.py").write_text(_NEAR_BODY.format(n="alpha"))
    (pkg / "b.py").write_text(_near_variant("beta"))
    result = CliRunner().invoke(
        main,
        ["duplicates", str(tmp_path), "--min-nodes", "10", "--near-miss", "--format", "json"],
    )
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    assert payload["near_total"] == 1
    assert payload["near_miss"][0]["category"] == "near_miss"
    # Off by default: no --near-miss key populated.
    off = CliRunner().invoke(
        main, ["duplicates", str(tmp_path), "--min-nodes", "10", "--format", "json"]
    )
    assert _json.loads(off.output)["near_total"] == 0

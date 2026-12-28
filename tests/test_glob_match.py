"""The glob matchers say exactly what the regexes they replaced said, in linear time."""

from __future__ import annotations

import itertools
import random
import re
import time

import pytest

from archy.layers import LayerConfigError, load_config
from archy.layers_match import _compile_pattern
from archy.run_all import compile_glob


def _dotted_regex(pattern: str) -> re.Pattern[str]:
    """The translation `layers_match` used before, kept here as the oracle."""
    parts: list[str] = []
    if pattern.startswith("**."):
        parts.append(r"(?:.*\.)?")
        pattern = pattern[3:]
    for token in re.findall(r"\*\*|\*|[^*]", pattern):
        if token == "*":
            parts.append(r"[^.]*")
        elif token != "**":
            parts.append(re.escape(token))
        elif parts and parts[-1] == r"\.":
            parts[-1] = r"(?:\..*)?"
        else:
            parts.append(r".*")
    return re.compile("^" + "".join(parts) + "$")


def _file_regex(pattern: str) -> re.Pattern[str]:
    """The translation `run_all.compile_glob` used before, kept here as the oracle."""
    tokens = re.compile(
        r"(?P<dirs>(?<![^/])\*\*/)"
        r"|(?P<rest>(?<![^/])\*\*\Z)"
        r"|(?P<star>\*\*?)"
        r"|(?P<one>\?)"
        r"|(?P<literal>[^*?]+)"
    )
    regex = {"dirs": "(?:.*/)?", "rest": ".*", "star": "[^/]*", "one": "[^/]"}
    return re.compile(
        "".join(
            re.escape(t.group()) if t.lastgroup == "literal" else regex[str(t.lastgroup)]
            for t in tokens.finditer(pattern)
        )
    )


def _words(alphabet: str, longest: int) -> list[str]:
    return [
        "".join(letters)
        for length in range(longest + 1)
        for letters in itertools.product(alphabet, repeat=length)
    ]


def _differences(compile_new, oracle, patterns, names) -> list[tuple[str, str]]:
    found = []
    for pattern in patterns:
        matcher, regex = compile_new(pattern), oracle(pattern)
        found += [
            (pattern, name)
            for name in names
            if matcher.fullmatch(name) != (regex.fullmatch(name) is not None)
        ]
    return found[:5]


def test_every_short_layer_pattern_matches_as_its_regex_did() -> None:
    short = _words("a.*", 5)
    patterns = short + ["**." + p for p in short]
    assert _differences(_compile_pattern, _dotted_regex, patterns, _words("ab.\n", 5)) == []


def test_every_short_file_glob_matches_as_its_regex_did() -> None:
    assert _differences(compile_glob, _file_regex, _words("a/*?", 5), _words("ab/\n", 5)) == []


@pytest.mark.parametrize(
    ("compile_new", "oracle", "pieces"),
    [
        (_compile_pattern, _dotted_regex, ["a", "b", "ab", ".", "*", "**", "**.", ".**", "[", "+"]),
        (compile_glob, _file_regex, ["a", "b", "ab", "/", "*", "**", "**/", "/**", "?", "["]),
    ],
)
def test_longer_random_globs_match_as_their_regex_did(compile_new, oracle, pieces) -> None:
    rng = random.Random(1)
    names = ["".join(rng.choices([*pieces[:4], "["], k=rng.randint(0, 9))) for _ in range(300)]
    patterns = ["".join(rng.choices(pieces, k=rng.randint(0, 6))) for _ in range(600)]
    assert _differences(compile_new, oracle, patterns, names) == []


@pytest.mark.parametrize(
    ("matcher", "name"),
    [
        (_compile_pattern("pkg" + ".**.b" * 40 + ".zz"), "pkg." + "b." * 80 + "c"),
        (_compile_pattern("pkg" + ".**" * 80 + ".zz"), "pkg." + "b." * 80 + "c"),
        (compile_glob("**/b/" * 40 + "zz"), "b/" * 80 + "c"),
    ],
)
def test_many_repeats_do_not_backtrack(matcher, name) -> None:
    started = time.perf_counter()
    assert not matcher.fullmatch(name)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "body",
    [
        "layers:\n  l:\n    modules: ['pkg" + ".**" * 200 + "']\n",
        "health:\n  paths:\n    '" + "a/" * 300 + "*.py': {}\n",
    ],
)
def test_an_overlong_pattern_is_refused(tmp_path, body) -> None:
    config = tmp_path / "archy.yaml"
    config.write_text(body)
    with pytest.raises(LayerConfigError, match="longer than 512"):
        load_config(config)

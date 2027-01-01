"""One parse serves every read of an unchanged archy.yaml (#1988)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from archy import layers_config
from archy.layers_config import LayerConfigError, load_config

FIRST = "max_modules: 11\nexclude: [build_one]\n"
SECOND = "max_modules: 22\nexclude: [build_two]\n"


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    real = yaml.load

    def counting(text, Loader):
        seen.append(text)
        return real(text, Loader=Loader)

    layers_config._parse_yaml.cache_clear()
    monkeypatch.setattr(layers_config.yaml, "load", counting)
    return seen


def test_an_unchanged_file_is_parsed_once(tmp_path: Path, parses: list[str]):
    path = tmp_path / "archy.yaml"
    path.write_text(FIRST)

    assert load_config(path) == load_config(path)
    assert parses == [FIRST]


def test_an_edit_is_seen_even_with_the_same_size_and_time(tmp_path: Path, parses: list[str]):
    path = tmp_path / "archy.yaml"
    path.write_text(FIRST)
    stamp = path.stat()
    assert load_config(path).max_modules == 11

    path.write_text(SECOND)
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

    assert load_config(path).max_modules == 22
    assert parses == [FIRST, SECOND]


def test_a_caller_cannot_change_what_the_next_one_reads(tmp_path: Path, parses: list[str]):
    path = tmp_path / "archy.yaml"
    path.write_text(FIRST)

    raw = layers_config._load_yaml(path)
    assert isinstance(raw, dict)
    raw["exclude"].append("injected")

    assert load_config(path).exclude == ("build_one",)


def test_a_refused_file_is_refused_every_time(tmp_path: Path, parses: list[str]):
    path = tmp_path / "archy.yaml"
    path.write_text("roots: []\nroots: []\n")

    for _ in range(2):
        with pytest.raises(LayerConfigError, match="duplicate key"):
            load_config(path)
    assert len(parses) == 2

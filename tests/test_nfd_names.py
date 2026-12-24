"""A decomposed name on disk joins to the composed one git reports (#1626)."""

from __future__ import annotations

import subprocess
import unicodedata
from pathlib import Path

import pytest

from archy.disk_names import disk_spelling
from archy.gitlog import changed_python_since, git_churn, git_visible_python
from tests.git_helpers import git, init_git_repo

NFD = unicodedata.normalize("NFD", "café")
NFC = unicodedata.normalize("NFC", "café")


def test_the_disks_own_spelling_is_returned(tmp_path: Path):
    (tmp_path / NFD).mkdir()
    (tmp_path / NFD / f"{NFD}.py").write_text("")

    assert disk_spelling(tmp_path, f"{NFC}/{NFC}.py") == f"{NFD}/{NFD}.py"
    assert disk_spelling(tmp_path, f"{NFC}/gone.py") == f"{NFD}/gone.py"
    assert disk_spelling(tmp_path, f"none/{NFC}.py") == f"none/{NFC}.py"


def test_churn_changes_and_listing_name_the_file_on_disk(tmp_path: Path):
    init_git_repo(tmp_path)
    git(tmp_path, "config", "core.precomposeunicode", "true")
    (tmp_path / "pkg").mkdir()
    files = [tmp_path / "pkg" / f"{NFD}.py", tmp_path / "pkg" / "plain.py"]
    for number in range(3):
        for file in files:
            file.write_text(f"x = {number}\n")
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-q", "-m", str(number))
        if number == 1:
            git(tmp_path, "tag", "t1")
    listed = subprocess.run(
        ["git", "-C", str(tmp_path), "ls-files", "-z"], check=True, capture_output=True
    ).stdout.decode()
    if NFC not in listed:
        pytest.skip("this git does not compose names, so there is nothing to map back")

    churn = git_churn(tmp_path) or {}

    assert {churn.get(str(file.resolve())) for file in files} == {3}
    assert f"pkg/{NFD}.py" in changed_python_since(tmp_path, "t1").present
    assert f"pkg/{NFD}.py" in git_visible_python(tmp_path)

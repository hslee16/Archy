"""The Dockerfile pin and the action's description must not drift from the package.

Both are read by people evaluating archy (the Docker image, the Marketplace
listing) and by no code, so nothing fails when they go stale. The Dockerfile sat
at 0.19.0 for 34 releases (#654); `server.json` had the same drift (#340) and is
guarded the same way, in `tests/test_server_json.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

import tomli
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    return tomli.loads(text)["project"]["version"]


def test_dockerfile_pins_the_package_version():
    text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    pins = re.findall(r"^ARG ARCHY_VERSION=(\S+)$", text, flags=re.MULTILINE)
    assert pins == [_pyproject_version()], (
        "Dockerfile ARG ARCHY_VERSION must equal the pyproject.toml version; "
        f"bump it with the release. Found {pins!r}. See #654."
    )


def test_dockerfile_installs_git_for_history_commands():
    text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert re.search(r"apt-get install[^\n]*\bgit\b", text), (
        "The image must include git: diff --since, hotspots and coupling read "
        "repository history at runtime. See #1554."
    )


def test_dockerfile_trusts_a_mounted_checkout_owned_by_another_user():
    """The image runs as root; a bind mount on Linux is the host user's (#1886)."""
    text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert re.search(
        r"^RUN git config --system --add safe\.directory '\*'$", text, flags=re.MULTILINE
    ), (
        "The image must mark every directory safe for git, or the history "
        "commands fail on a mounted checkout with 'dubious ownership'. See #1886."
    )


# The pages that tell a user which version to pin. `docs/SCORE_TREND_CI.md`
# names an old release on purpose (the first with `command: history`).
PINNED_PAGES = ("README.md", "docs/CI.md")
PIN = re.compile(r"hslee16/archy@v(\S+)|^\s*rev: v(\S+)", re.MULTILINE)


def _doc_pins() -> list[tuple[str, str]]:
    found = []
    for page in PINNED_PAGES:
        text = (REPO_ROOT / page).read_text(encoding="utf-8")
        found += [(page, action or rev) for action, rev in PIN.findall(text)]
    return found


def test_the_docs_tell_users_to_pin_the_version_being_released():
    """A release bumps these lines by hand; one forgotten ships docs that
    install the previous version (#1891)."""
    pins = _doc_pins()

    # One `uses:` in the README, one in docs/CI.md, and the pre-commit `rev:` there.
    assert sorted(page for page, _ in pins) == ["README.md", "docs/CI.md", "docs/CI.md"]
    stale = [(page, pin) for page, pin in pins if pin != _pyproject_version()]
    assert stale == [], f"bump these with the release: {stale}"


def test_the_package_says_it_is_typed_and_ships_the_marker():
    project = tomli.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    assert (REPO_ROOT / "src" / "archy" / "py.typed").is_file()
    assert "Typing :: Typed" in project["classifiers"]


def test_the_licence_is_an_spdx_expression_with_its_file():
    """PEP 639. A `License ::` classifier may not sit beside the expression."""
    project = tomli.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]

    assert project["license"] == "MIT"
    assert project["license-files"] == ["LICENSE"]
    assert (REPO_ROOT / "LICENSE").is_file()
    assert [c for c in project["classifiers"] if c.startswith("License ::")] == []


def test_action_description_names_every_command_input_choice():
    """The Marketplace shows `description`; it must list each command `command` accepts."""
    action = yaml.safe_load((REPO_ROOT / "action.yml").read_text(encoding="utf-8"))
    choices = re.findall(r'"(\w+)"', action["inputs"]["command"]["description"])
    assert len(choices) >= 5, f"fixture check: expected the command list, got {choices!r}"
    missing = [c for c in choices if c not in action["description"]]
    assert missing == [], f"action.yml description omits {missing!r}; see #654"

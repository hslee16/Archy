"""Every relative Markdown link in user-facing docs resolves to a real path (#1579)."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parents[1]
FENCE = re.compile(r"(?ms)^\s*(```|~~~).*?^\s*\1\s*$")
INLINE_CODE = re.compile(r"`+[^`\n]*`+")
COMMENT = re.compile(r"(?s)<!--.*?-->")
LINK = re.compile(r"!?\[[^\]]*\]\(\s*(?:<([^>]+)>|([^)\s]+))")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def _user_facing_docs() -> list[Path]:
    return [
        REPO_ROOT / "README.md",
        *sorted((REPO_ROOT / "docs").rglob("*.md")),
        REPO_ROOT / "skills" / "archy" / "SKILL.md",
        REPO_ROOT / "plugins" / "claude" / "skills" / "archy" / "SKILL.md",
    ]


def _relative_links(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    text = COMMENT.sub("", text)
    text = FENCE.sub("", text)
    text = INLINE_CODE.sub("", text)
    links: list[str] = []
    for match in LINK.finditer(text):
        target = match.group(1) or match.group(2)
        target = unquote(target).replace("\\ ", " ").strip()
        if (
            not target
            or target.startswith(("#", "/"))
            or SCHEME.match(target)
            or target.startswith("{{")
        ):
            continue
        links.append(target.split("#", 1)[0].split("?", 1)[0])
    return links


def _broken_links(paths: list[Path]) -> tuple[int, list[tuple[Path, str]]]:
    checked = 0
    broken: list[tuple[Path, str]] = []
    for path in paths:
        for target in _relative_links(path):
            checked += 1
            if not (path.parent / target).resolve().exists():
                broken.append((path, target))
    return checked, broken


def test_every_relative_markdown_link_in_user_docs_resolves():
    checked, broken = _broken_links(_user_facing_docs())

    assert checked >= 150, f"link extractor found only {checked} relative links"
    assert broken == [], "\n".join(f"{path}: {target}" for path, target in broken)


def test_the_checker_finds_a_deliberately_broken_link(tmp_path: Path):
    doc = tmp_path / "doc.md"
    doc.write_text("[missing](missing.md)\n", encoding="utf-8")

    checked, broken = _broken_links([doc])

    assert checked == 1
    assert broken == [(doc, "missing.md")]

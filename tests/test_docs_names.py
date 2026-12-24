"""Every tool, command and flag named in the user-facing docs exists (#1543).

Scanned: inline code spans and fenced blocks of README.md, docs/*.md, both
SKILL.md copies and the block `archy install` writes.

A flag after `archy <command>` must belong to that command. A span that starts
with a flag names no command, so it only has to belong to some archy command:
that misses a flag removed from one command while another still has it.

Named `test_*` without `mcp`: `create_server` already puts it in the mcp 2.x job.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator

import click
from pydantic import BaseModel, ConfigDict

from archy.cli import main
from archy.install.base import instructions_block
from archy.mcp import create_server
from tests.mcp_helpers import _list_tools
from tests.test_docs_relative_links import FENCE, REPO_ROOT

# Dated records and design specs: they name what was proposed or since removed.
# docs/research/ is out too, because the glob below does not recurse.
PAST = re.compile(r"(AGENT_LOOP_CONTRACTS_TEST|FUTURE|LEARNINGS|SHIPPED|SPEC_\w+)\.md")

REMOVED_TOOLS = frozenset(
    {
        "archy_affected",
        "archy_contracts",
        "archy_graph_focus",
        "archy_graph_summary",
        "archy_high_risk_modules",
        "archy_hotspots",
        "archy_record_baseline",
        "archy_status",
        "archy_trend",
    }
)
# A removed tool may be named only just after words saying it is gone.
SAYS_GONE = re.compile(r"replac(?:es|ing)\b|used to be|\bfolded\b")
GONE_WINDOW = 90

# (file, name): why this one mention is right although nothing has the name.
ALLOWED = {
    ("docs/SCORING.md", "archy redundancy"): "a command that section says may never ship",
    ("docs/ROADMAP.md", "archy_exemplars"): "a proposed tool, listed as not built",
    ("docs/WALKTHROUGH.md", "archy_contracts"): "verbatim quote of a 2026-05 finding",
}

# A code block also holds comments, imports and prose, so there `archy` counts
# only where a shell would run it.
AT_COMMAND = re.compile(
    r"(?:^|&&|\||;|`|\$\(|\brun:)\s*(?:[$-]\s+)?(?:(?:uvx|uv run)\s+(?:--from\s+\S+\s+)?"
    r"|python3? -m )?$"
)
INLINE = re.compile(r"(`+)((?:(?!\n[ \t]*\n).)+?)\1", re.DOTALL)
TOOL = re.compile(r"(?:(?<=mcp__archy__)|(?<![\w.]))archy_[a-z][a-z_]*(?![a-z_*])")
COMMAND = re.compile(
    r"(?<![\w/.:@-])archy(?:\.cli)?(?![\w.])[ \t]+"
    r"(?:([a-z][a-z-]*)(?:[ \t]+([a-z][a-z-]*))?|(?=--))"
)
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")
# Where the flags of one invocation stop.
NEXT_COMMAND = re.compile(r"\s\|\s|&&|;|\s#|\barchy\b")


class Surface(BaseModel):
    model_config = ConfigDict(frozen=True)

    tools: frozenset[str]
    flags: dict[str, frozenset[str]]  # command path ("" is `archy` itself) to its options
    groups: frozenset[str]


class Unit(BaseModel):
    """One inline code span, or one logical line of a fenced block."""

    model_config = ConfigDict(frozen=True)

    text: str
    before: str  # the document up to this unit, for SAYS_GONE
    fenced: bool


class Token(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: str
    name: str
    known: bool
    before: str = ""


def _walk(command: click.Command, path: str) -> Iterator[tuple[str, click.Command]]:
    yield path, command
    if isinstance(command, click.Group):
        for name, child in command.commands.items():
            yield from _walk(child, f"{path} {name}".strip())


def _options(command: click.Command) -> frozenset[str]:
    options = [p for p in command.params if isinstance(p, click.Option)]
    return frozenset({"--help"}.union(*(p.opts + p.secondary_opts for p in options)))


def _surface() -> Surface:
    commands = dict(_walk(main, ""))
    return Surface(
        tools=frozenset(tool.name for tool in _list_tools(create_server())),
        flags={path: _options(command) for path, command in commands.items()},
        groups=frozenset(p for p, c in commands.items() if p and isinstance(c, click.Group)),
    )


def _documents() -> dict[str, str]:
    paths = [
        REPO_ROOT / "README.md",
        *(p for p in sorted((REPO_ROOT / "docs").glob("*.md")) if not PAST.fullmatch(p.name)),
        REPO_ROOT / "skills" / "archy" / "SKILL.md",
        REPO_ROOT / "plugins" / "claude" / "skills" / "archy" / "SKILL.md",
    ]
    texts = {p.relative_to(REPO_ROOT).as_posix(): p.read_text(encoding="utf-8") for p in paths}
    return texts | {"archy install": instructions_block()}


def _fenced_units(block: re.Match[str]) -> Iterator[Unit]:
    body = block[0].strip().split("\n")[1:-1]
    for line in "\n".join(body).replace("\\\n", " ").split("\n"):
        yield Unit(text=line, before=block.string[: block.start()], fenced=True)


def _units(text: str) -> Iterator[Unit]:
    for block in FENCE.finditer(text):
        yield from _fenced_units(block)
    prose = FENCE.sub("\n\n", text)
    for span in INLINE.finditer(prose):
        yield Unit(text=" ".join(span[2].split()), before=prose[: span.start()], fenced=False)


def _tool_tokens(unit: Unit, surface: Surface) -> Iterator[Token]:
    for found in TOOL.finditer(unit.text):
        before = (unit.before + unit.text[: found.start()])[-GONE_WINDOW:]
        yield Token(kind="tool", name=found[0], known=found[0] in surface.tools, before=before)


def _command_path(found: re.Match[str], surface: Surface) -> str:
    first, second = found[1] or "", found[2]
    if first in surface.groups and second:
        return f"{first} {second}"
    return first


def _invocation_tokens(unit: Unit, found: re.Match[str], surface: Surface) -> Iterator[Token]:
    path = _command_path(found, surface)
    known = path in surface.flags
    if path:
        yield Token(kind="command", name=f"archy {path}", known=known)
    if not known:
        return
    rest = unit.text[found.end(1) if found[1] else found.end() :]
    for flag in FLAG.findall(NEXT_COMMAND.split(rest)[0]):
        name = f"archy {path} {flag}"
        yield Token(kind="flag", name=name, known=flag in surface.flags[path])


def _command_tokens(unit: Unit, surface: Surface) -> Iterator[Token]:
    for found in COMMAND.finditer(unit.text):
        if not unit.fenced or AT_COMMAND.search(unit.text[: found.start()]):
            yield from _invocation_tokens(unit, found, surface)


def _bare_flag_tokens(unit: Unit, surface: Surface) -> Iterator[Token]:
    names_a_command = bool(COMMAND.search(unit.text))
    if unit.fenced or names_a_command:
        return
    everywhere = frozenset().union(*surface.flags.values())
    if not unit.text.startswith("--"):
        return
    for flag in FLAG.findall(unit.text):
        yield Token(kind="bare flag", name=flag, known=flag in everywhere)


def _tokens(text: str, surface: Surface) -> Iterator[Token]:
    for unit in _units(text):
        yield from _tool_tokens(unit, surface)
        yield from _command_tokens(unit, surface)
        yield from _bare_flag_tokens(unit, surface)


def _says_it_is_gone(token: Token) -> bool:
    return token.name in REMOVED_TOOLS and bool(SAYS_GONE.search(token.before))


def _scan(documents: dict[str, str]) -> tuple[Counter[str], set[tuple[str, str]]]:
    """How many tokens of each kind were checked, and the (file, name) pairs nothing has."""
    surface = _surface()
    checked: Counter[str] = Counter()
    unknown: set[tuple[str, str]] = set()
    for source, text in documents.items():
        for token in _tokens(text, surface):
            checked[token.kind] += 1
            if not (token.known or _says_it_is_gone(token)):
                unknown.add((source, token.name))
    return checked, unknown


def test_every_name_in_the_docs_exists():
    checked, unknown = _scan(_documents())
    report = f"checked {dict(checked)}"
    print(report)

    assert unknown - ALLOWED.keys() == set(), report
    assert ALLOWED.keys() - unknown == set(), "allowlist entries that excuse nothing"
    assert checked["tool"] >= 300, report
    assert checked["command"] >= 300, report
    assert checked["flag"] >= 140, report
    assert checked["bare flag"] >= 160, report


def test_the_install_block_and_both_skills_yield_tokens():
    documents = _documents()

    for source in (
        "archy install",
        "skills/archy/SKILL.md",
        "plugins/claude/skills/archy/SKILL.md",
    ):
        assert _scan({source: documents[source]})[0]["tool"], source


def test_the_removed_tools_are_really_gone():
    assert REMOVED_TOOLS & _surface().tools == set()


def test_made_up_names_are_reported():
    doc = (
        "Call `archy_nope` or `archy_affected`, run `archy nope`, `archy index nope`,\n"
        "`archy check\n--nope` or `--nope-either`. It replaces `archy_status`.\n"
        "```bash\n# archy is not a command here\nuvx archy score \\\n  --nope\n```\n"
    )

    _, unknown = _scan({"doc.md": doc})

    assert {name for _, name in unknown} == {
        "archy_nope",
        "archy_affected",
        "archy nope",
        "archy index nope",
        "archy check --nope",
        "--nope-either",
        "archy score --nope",
    }

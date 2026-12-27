"""Every tool, command and flag named in the user-facing docs exists (#1543).

Scanned: inline code spans and fenced blocks of README.md, docs/*.md, both
SKILL.md copies and the block `archy install` writes.

A flag after `archy <command>` must belong to that command, and so must one in a
span such as `score --strict`. A span that starts with a flag names no command,
so it only has to belong to some archy command: that misses a flag removed from
one command while another still has it.

Not read: JSON or TOML argument arrays, indented code blocks, text around a
stray backtick, and a span without `archy` whose command no longer exists.

Named `test_*` without `mcp`: `create_server` already puts it in the mcp 2.x job.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator

import click
import pytest
from pydantic import BaseModel, ConfigDict

from archy.cli import main
from archy.install.base import instructions_block
from archy.mcp import create_server
from tests.mcp_helpers import _list_tools
from tests.test_docs_relative_links import FENCE, README, REPO_ROOT, SKILL_DOCS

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
# A removed tool may be named only as the object of words saying it is gone, alone
# or in a list: "replaces the old `archy_a` and `archy_b`".
SAYS_GONE = re.compile(
    # `>` because the sentence may wrap inside a block quote.
    r"\b(?:replaces|replaced|replacing|used to be|folded)"
    r"(?:[\s>]+(?:the|old|former|removed))*[\s>]+"
    r"(?:`archy_\w+`(?:,[\s>]*(?:and[\s>]+)?|[\s>]+and[\s>]+))*$"
)
GONE_WINDOW = 200

# (file, name): why this one mention is right although nothing has the name.
ALLOWED = {
    ("docs/SAFETY.md", "archy diff --name-status"): "`git diff`, in a list of git calls",
    ("docs/SCORING.md", "archy redundancy"): "a command that section says may never ship",
    ("docs/ROADMAP.md", "archy_exemplars"): "a proposed tool, listed as not built",
    ("docs/WALKTHROUGH.md", "archy_contracts"): "verbatim quote of a 2026-05 finding",
}

# A code block also holds comments, imports and prose, so there `archy` counts
# only where a shell would run it.
AT_COMMAND = re.compile(
    r"(?:^|&&|\||;|`|\(|\b(?:run|entry):)\s*(?:[$-]\s+)?(?:(?:if|!|time|xargs)\s+)*"
    r"""(?:[A-Z_][A-Z0-9_]*=(?:"[^"]*"|'[^']*'|[^\s"']*)\s+)*"""
    r"(?:(?:uvx|uv run|uv tool run|pipx run)\s+"
    r"(?:(?:(?:--(?:from|with|python|directory|project|extra|group)|-p)\s+[^\s-]\S*"
    r"|--?\w[\w-]*(?:=\S+)?)\s+)*"
    r"|python3? -m )?(?:\S*/bin/)?$"
)
INLINE = re.compile(r"(`+)((?:(?!\n[ \t]*\n).)+?)\1", re.DOTALL)
# Each name takes every word character after it, so a longer name is not read as
# the real one it starts with.
TOOL = re.compile(r"(?:(?<=mcp__archy__)|(?<![\w.]))archy_[a-z]\w*(?![\w*])")
COMMAND = re.compile(
    r"(?:(?<![\w/.:@-])|(?<=/bin/))archy(?:\.cli|@[\w.]+)?(?![\w.])[ \t]+"
    r"(?:([a-z][\w-]*)(?:[ \t]+([a-z][\w-]*))?|(?=--))"
)
SHORT_COMMAND = re.compile(r"([a-z][\w-]*)(?:[ \t]+([a-z][\w-]*))?(?![\w.-])")
FLAG = re.compile(r"(?<![\w-])--[a-z][\w-]*")
# `--format text|json`: these pipes separate values, not commands.
CHOICES = re.compile(r"(--[\w-]+[ =][<{\[]?)[\w.-]+(?:\\?\|[\w.-]+)+")
SUBSTITUTION = re.compile(r"\$\([^()]*\)")
# A `|`, `)` or `;` in a placeholder or a quoted value does not end the command.
QUOTED = re.compile(r"<[^<>]*>|'[^']*'|\"[^\"]*\"")
# `[--a|--b]`: a synopsis offering both.
OPTIONAL = re.compile(r"\[[^\[\]]*\]")
# Where the flags of one invocation stop.
NEXT_COMMAND = re.compile(r"\||&&|;|`|\$\(|\)|\s#")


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
    docs = sorted((REPO_ROOT / "docs").glob("*.md"))
    paths = [README, *(p for p in docs if not PAST.fullmatch(p.name)), *SKILL_DOCS]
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


def _own_arguments(rest: str) -> str:
    """`rest` up to where another command starts."""
    rest = QUOTED.sub(" VALUE ", rest)
    rest = OPTIONAL.sub(lambda group: group[0].replace("|--", " --"), rest)
    rest = SUBSTITUTION.sub(" ", CHOICES.sub(r"\1VALUE", rest))
    return NEXT_COMMAND.split(rest)[0]


def _flag_tokens(rest: str, path: str, surface: Surface) -> Iterator[Token]:
    for flag in FLAG.findall(_own_arguments(rest)):
        name = f"archy {path} {flag}"
        yield Token(kind="flag", name=name, known=flag in surface.flags[path])


def _invocation_tokens(unit: Unit, found: re.Match[str], surface: Surface) -> Iterator[Token]:
    path = _command_path(found, surface)
    known = path in surface.flags
    if path:
        yield Token(kind="command", name=f"archy {path}", known=known)
    if known:
        rest = unit.text[found.end(1) if found[1] else found.end() :]
        yield from _flag_tokens(rest, path, surface)


def _command_tokens(unit: Unit, surface: Surface) -> Iterator[Token]:
    for found in COMMAND.finditer(unit.text):
        if not unit.fenced or AT_COMMAND.search(unit.text[: found.start()]):
            yield from _invocation_tokens(unit, found, surface)


def _short_form_tokens(unit: Unit, surface: Surface) -> Iterator[Token]:
    """The flags of a span such as `score --strict`."""
    found = None if unit.fenced else SHORT_COMMAND.match(unit.text)
    if not found:
        return
    path = _command_path(found, surface)
    if path not in surface.flags:
        return
    for token in _flag_tokens(unit.text[found.end(1) :], path, surface):
        yield token.model_copy(update={"kind": "short form flag"})


def _bare_flag_tokens(unit: Unit, surface: Surface) -> Iterator[Token]:
    is_flag_span = not unit.fenced and unit.text.startswith("--")
    if not is_flag_span or COMMAND.search(unit.text):
        return
    everywhere = frozenset().union(*surface.flags.values())
    for flag in FLAG.findall(unit.text):
        yield Token(kind="bare flag", name=flag, known=flag in everywhere)


def _tokens(text: str, surface: Surface) -> Iterator[Token]:
    for unit in _units(text):
        yield from _tool_tokens(unit, surface)
        yield from _command_tokens(unit, surface)
        yield from _short_form_tokens(unit, surface)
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
    assert checked["short form flag"] >= 15, report


def test_the_install_block_and_both_skills_yield_tokens():
    documents = _documents()

    skills = [path.relative_to(REPO_ROOT).as_posix() for path in SKILL_DOCS]
    for source in ("archy install", *skills):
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


def _unknown(doc: str) -> set[str]:
    return {name for _, name in _scan({"doc.md": doc})[1]}


def _fence(line: str) -> str:
    return f"```bash\n{line}\n```\n"


@pytest.mark.parametrize(
    "doc",
    [
        "`archy check --config archy.yaml --nope`",
        "`archy check src/archy --nope`",
        "`check --nope`",
        "`archy check --format text|json --nope`",
        r"`archy check --format text\|json --nope`",
        "`archy check $(git ls-files) --nope`",
        _fence("uvx archy@latest check --nope"),
        _fence("uvx archy@0.67.0 check --nope"),
        _fence("uv run --no-sync archy check --nope"),
        _fence(".venv/bin/archy check --nope"),
        _fence("FOO=1 archy check --nope"),
        _fence('FOO="a b" archy check --nope'),
        _fence("uv run --extra mcp archy check --nope"),
        _fence("uv run --group dev archy check --nope"),
        _fence("uv tool run archy check --nope"),
        _fence("uvx -p 3.12 archy check --nope"),
        _fence("entry: archy check --nope"),
        _fence("if archy check --nope; then"),
        _fence("! archy check --nope"),
        _fence("time archy check --nope"),
        _fence("git ls-files | xargs archy check --nope"),
        _fence("(archy check --nope)"),
        "`archy check <dir|file> --nope`",
        "`archy check [--config X|--nope]`",
        _fence("archy check --config 'a|b)' --nope"),
    ],
)
def test_a_wrong_flag_is_reported_however_the_command_is_written(doc):
    assert _unknown(doc) == {"archy check --nope"}


@pytest.mark.parametrize(
    ("doc", "name"),
    [
        ("`archy check --strict_nope`", "archy check --strict_nope"),
        ("`--strict_nope`", "--strict_nope"),
        ("`archy check2`", "archy check2"),
        ("`archy score_card`", "archy score_card"),
        ("`archy_score2`", "archy_score2"),
        ("`archy_scoreX`", "archy_scoreX"),
    ],
)
def test_a_name_that_only_starts_like_a_real_one_is_reported(doc, name):
    assert _unknown(doc) == {name}


@pytest.mark.parametrize(
    "doc",
    [
        "It replaces `archy_hotspots`. Then call `archy_trend`.",
        "It replaces `archy_hotspots`, then call `archy_trend`.",
        "It replaces `archy_hotspots` (`archy_trend`).",
    ],
)
def test_one_replaces_does_not_excuse_the_next_removed_tool(doc):
    assert _unknown(doc) == {"archy_trend"}


@pytest.mark.parametrize(
    "words", ["It replaced", "It replaces the former", "It is replacing the removed"]
)
def test_a_tool_said_to_be_gone_is_excused(words):
    assert _unknown(f"{words} `archy_trend`.") == set()


def test_a_list_of_replaced_tools_is_excused():
    doc = "It folded\n`archy_trend`, `archy_status`, and `archy_contracts` into others."

    assert _unknown(doc) == set()


@pytest.mark.parametrize("joint", ["||", "|", " | ", "&&", ";"])
def test_the_next_commands_flags_are_not_charged_to_archy(joint):
    assert _unknown(_fence(f"archy check{joint}grep --nope")) == set()


@pytest.mark.parametrize("line", ["archy check $(git rev-parse --nope)", "x=$(archy check) --nope"])
def test_a_substitution_keeps_its_own_flags(line):
    assert _unknown(_fence(line)) == set()

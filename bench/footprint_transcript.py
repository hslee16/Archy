"""Deterministic transcript parsing for the agent-footprint bench (#259).

A persisted Claude Code session `.jsonl` goes in, a `ParsedTranscript` of token
sums and file-touch metrics comes out. It invokes no agent and is unit-tested in
`tests/test_agent_footprint.py`; the live runner is `bench/agent_footprint.py`.

archy:owns        ParsedTranscript, footprint_tokens, load_file_map, parse_transcript
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict

# Tool names that name a single target file (their `file_path` input is the
# touched path). Grep/Glob/Bash are excluded: they have no single unambiguous
# target, so they do not count as a file touch (spec section 5).
_READ_TOOLS = frozenset({"Read"})
_WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
_FILE_TOOLS = _READ_TOOLS | _WRITE_TOOLS
# Exploratory-read surface for the #289 reads-before-first-edit metric: the tool
# calls an agent makes to *find* what to look at (spec section 14.3). Grep/Glob
# have no single file target so they are not file touches, but they ARE reads for
# this metric. Bash is excluded: it is not unambiguously a source read.
_SEARCH_TOOLS = frozenset({"Grep", "Glob"})
_EXPLORE_TOOLS = _READ_TOOLS | _SEARCH_TOOLS


def footprint_tokens(input_tokens: int, output_tokens: int) -> int:
    """Headline token footprint: non-cache input + output (spec section 5).

    Shared by both value types so the definition lives in one place.
    """
    return input_tokens + output_tokens


def load_file_map(path: str | Path | None) -> dict[str, str]:
    """Load a variant's file-equivalence map (new path -> pre-refactor path).

    A decomposition variant splits one file into several, so a raw count of
    distinct files opened is **not variant-neutral**: reaching the same surface
    in B necessarily touches more files than in A, by construction. The map is
    authored with variant B, pre-registered alongside it, and reviewed as part of
    the variant diff; A's map is empty (identity).
    """
    if path is None:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _canonical_touch_path(normalized: str, file_map: dict[str, str]) -> str:
    """Map a touched path back to its pre-refactor equivalent.

    Keys are repo-relative and matched as path suffixes, because transcripts
    record absolute paths inside a per-variant checkout. Longest key first, so a
    more specific mapping wins over a shorter one that also matches.
    """
    for key in sorted(file_map, key=len, reverse=True):
        if normalized.endswith(key):
            return normalized[: -len(key)] + file_map[key]
    return normalized


def _normalize_touch_path(raw: str) -> str:
    """Lexically normalize a tool's file_path so equivalent paths collapse.

    `os.path.normpath` (not `pathlib`) is deliberate: it is a pure-string
    normalizer, whereas pathlib has no lexical equivalent and `Path.resolve()`
    would touch the filesystem -- wrong here, since we parse a transcript whose
    repo may not be checked out on this machine.
    """
    return os.path.normpath(raw)


class ParsedTranscript(BaseModel):
    """Everything derivable from a session transcript alone (no run config).

    Token fields are summed across every assistant message: each assistant
    message carries the usage for *its own* generation, so the sum is the total
    the run consumed. `cache_read_input_tokens` is reported separately and never
    folded into the footprint headline, because cache hit/miss is a cross-run
    artifact, not agent effort (spec section 4).
    """

    model_config = ConfigDict(frozen=True)

    input_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    output_tokens: int
    assistant_messages: int
    distinct_files_touched: int
    file_revisitations: int
    # #289 reads-before-first-edit (arm C metric of record, spec section 14.3),
    # measured over the transcript prefix up to the first Edit/Write.
    pre_edit_reads: int
    pre_edit_distinct_files: int
    pre_edit_input_tokens: int
    made_edit: bool  # False -> the whole run is the prefix; report separately.
    # Breadth counted over *pre-refactor* paths, so the two arms are comparable
    # even though B splits one file into several (spec section 5). Identical to
    # the raw counts on variant A, whose map is empty.
    canonical_distinct_files_touched: int
    canonical_pre_edit_distinct_files: int
    canonical_file_revisitations: int

    @property
    def footprint_tokens(self) -> int:
        return footprint_tokens(self.input_tokens, self.output_tokens)


def _touched_path(name: str, block: dict) -> str | None:
    """The normalized file a tool_use block names, or None if it is not a file tool."""
    if name not in _FILE_TOOLS:
        return None
    raw = (block.get("input") or {}).get("file_path")
    return _normalize_touch_path(str(raw)) if raw else None


def _iter_tool_uses(message: dict):
    """Yield (tool_name, file_path|None) for each tool_use block, in order."""
    for block in message.get("content", []):
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        name = block.get("name", "")
        yield name, _touched_path(name, block)


def _main_chain_entry(line: str) -> dict | None:
    """A parent-run assistant line, parsed; None for any other line."""
    line = line.strip()
    if not line:
        return None
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return None
    if entry.get("type") != "assistant":
        return None
    # Sidechain entries are a subagent's own transcript interleaved into
    # this file; folding them in would attribute a subagent's tool calls
    # to the parent run.
    if entry.get("isSidechain"):
        return None
    return entry


def _read_messages(path: Path) -> list[dict]:
    """One `{"usage", "content"}` dict per logical message, in transcript order."""
    # Claude Code writes ONE LINE PER CONTENT BLOCK: the same `message.id` repeats
    # across consecutive lines, each carrying identical `usage` and a `content`
    # list holding exactly one block (a `thinking` block, then one `tool_use`, and
    # so on). So usage must be counted once per id, but blocks must be
    # CONCATENATED across the lines.
    #
    # An earlier version kept the last line per id, on the theory that the final
    # copy was a complete streaming partial. It is not: last-wins silently dropped
    # every block but the last, undercounting tool calls whenever a message
    # carried more than one (1.9% of blocks in the #282 run transcripts, ~12% in
    # sessions that batch parallel tool calls). That is a data-dependent
    # undercount of every file metric, so it is not even a constant offset.
    messages: dict[str, dict] = {}
    unkeyed = 0
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            entry = _main_chain_entry(line)
            if entry is None:
                continue
            message = entry.get("message", {})
            mid = message.get("id")
            if not mid:
                # No id to group on: treat each occurrence as its own message.
                mid = f"_noid_{unkeyed}"
                unkeyed += 1
            if mid not in messages:
                messages[mid] = {"usage": message.get("usage") or {}, "content": []}
            messages[mid]["content"].extend(
                b for b in (message.get("content") or []) if isinstance(b, dict)
            )
    return list(messages.values())


@dataclass
class _TokenTally:
    """Usage sums over every message, plus the input spent up to the first edit."""

    input: int = 0
    cache_read: int = 0
    cache_creation: int = 0
    output: int = 0
    pre_edit_input: int = 0

    def add(self, usage: dict, *, before_edit: bool) -> None:
        msg_input = int(usage.get("input_tokens", 0) or 0)
        self.input += msg_input
        self.cache_read += int(usage.get("cache_read_input_tokens", 0) or 0)
        self.cache_creation += int(usage.get("cache_creation_input_tokens", 0) or 0)
        self.output += int(usage.get("output_tokens", 0) or 0)
        if before_edit:
            self.pre_edit_input += msg_input


@dataclass
class _FileTally:
    """File-touch metrics, accumulated over tool uses in causal order."""

    file_map: dict[str, str]
    touched: set[str] = field(default_factory=set)
    written: set[str] = field(default_factory=set)
    revisitations: int = 0
    canonical_touched: set[str] = field(default_factory=set)
    canonical_written: set[str] = field(default_factory=set)
    canonical_revisitations: int = 0
    # #289 pre-edit accumulators: everything before the first Edit/Write, walked
    # in the same causal order (spec section 14.3). `made_edit` flips at the first
    # write block.
    pre_edit_reads: int = 0
    pre_edit_files: set[str] = field(default_factory=set)
    canonical_pre_edit_files: set[str] = field(default_factory=set)
    made_edit: bool = False

    def add(self, name: str, file_path: str | None) -> None:
        if not self.made_edit:
            self._add_pre_edit(name, file_path)
        # file_path is non-None only for a file tool (Read/Edit/Write), so
        # any such touch of an already-written path is a revisit.
        if file_path is not None:
            self._add_touch(name, file_path)

    def _add_pre_edit(self, name: str, file_path: str | None) -> None:
        if name in _WRITE_TOOLS:
            # The confident point: stop counting exploratory reads. The
            # write's own file touch is not a "read", so it is excluded.
            self.made_edit = True
            return
        if name not in _EXPLORE_TOOLS:
            return
        self.pre_edit_reads += 1
        if name in _READ_TOOLS and file_path is not None:
            self.pre_edit_files.add(file_path)
            self.canonical_pre_edit_files.add(_canonical_touch_path(file_path, self.file_map))

    def _add_touch(self, name: str, file_path: str) -> None:
        self.touched.add(file_path)
        canonical_path = _canonical_touch_path(file_path, self.file_map)
        self.canonical_touched.add(canonical_path)
        if file_path in self.written:
            self.revisitations += 1
        # Revisitation is path-keyed too, so it has the same variant-neutrality
        # problem as breadth (#302): in A, writing then re-reading console.py is
        # one revisit, while in B the same logical surface spans two files and
        # the second touch lands on a different path, silently scoring B better.
        # Counting over pre-refactor paths makes the arms comparable.
        if canonical_path in self.canonical_written:
            self.canonical_revisitations += 1
        if name in _WRITE_TOOLS:
            self.written.add(file_path)
            self.canonical_written.add(canonical_path)


def parse_transcript(path: str | Path, file_map: dict[str, str] | None = None) -> ParsedTranscript:
    """Parse a persisted Claude Code session `.jsonl` into footprint metrics.

    Deterministic and agent-free: this is the unit-test boundary. Token sums
    come from the `usage` on assistant messages; file metrics come from their
    `tool_use` blocks, walked in transcript order so revisitation is causal.

    Revisitation (the paper's "returns to files it has already edited", spec
    section 5): maintain the set of paths already written (`Edit`/`Write`);
    every subsequent `Read`/`Edit` of a path already in that set is one
    revisitation. The first write of a file is not a revisit; a read *before*
    any write is not a revisit.
    """
    messages = _read_messages(Path(path))
    tally = _FileTally(file_map or {})
    tokens = _TokenTally()
    for message in messages:
        # "up to the turn containing the first edit": this message's input tokens
        # must be added *before* its blocks are scanned.
        tokens.add(message["usage"], before_edit=not tally.made_edit)
        for name, file_path in _iter_tool_uses(message):
            tally.add(name, file_path)

    return ParsedTranscript(
        input_tokens=tokens.input,
        cache_read_input_tokens=tokens.cache_read,
        cache_creation_input_tokens=tokens.cache_creation,
        output_tokens=tokens.output,
        assistant_messages=len(messages),
        distinct_files_touched=len(tally.touched),
        file_revisitations=tally.revisitations,
        pre_edit_reads=tally.pre_edit_reads,
        pre_edit_distinct_files=len(tally.pre_edit_files),
        canonical_distinct_files_touched=len(tally.canonical_touched),
        canonical_pre_edit_distinct_files=len(tally.canonical_pre_edit_files),
        canonical_file_revisitations=tally.canonical_revisitations,
        pre_edit_input_tokens=tokens.pre_edit_input,
        made_edit=tally.made_edit,
    )

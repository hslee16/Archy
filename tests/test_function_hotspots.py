"""`archy hotspots --functions FILE` and `function_file` on the MCP tool (#902).

The ranking is cyclomatic complexity x the distinct commits behind a function's
current lines. Every expectation is worked out by hand from a history these tests
build, and each test that depends on the history first asserts the history really
holds the case it is about (a ranking checked where every value ties is sorted both
ways and proves nothing).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

import archy.hotspots as hotspots_module
from archy.cli import main
from archy.hotspots import compute_function_hotspots
from archy.mcp import create_server
from archy.mcp_compat import ToolError
from archy.mcp_runs import run_function_hotspots
from archy.refactor_notes import FUNCTION_HOTSPOT_BASIS
from tests.git_helpers import git, init_git_repo
from tests.mcp_helpers import call_tool

# Eight `if`s: cyclomatic 1 + 8 = 9, written once and never touched again.
COMPLEX_STABLE = (
    "def complex_stable(x):\n"
    + "".join(f"    if x == {i}:\n        x += {i}\n" for i in range(8))
    + "    return x\n"
)
APPENDS = 10


def _commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def busy_vs_stable(tmp_path: Path) -> Path:
    """`simple_busy` (cyclomatic 1) gains a line in each of 11 commits; `complex_stable`
    (cyclomatic 9) is written once.

    By hand: simple_busy has 1 + 10 = 11 commits behind its lines, so 1 x 11 = 11;
    complex_stable has 1 commit, so 9 x 1 = 9. Ranked by complexity alone
    complex_stable wins; ranked by the product simple_busy does.
    """
    init_git_repo(tmp_path)
    body = "def simple_busy():\n    x = 0\n"
    (tmp_path / "m.py").write_text(body + "\n\n" + COMPLEX_STABLE, encoding="utf-8")
    _commit(tmp_path, "start")
    for i in range(APPENDS):
        body += f"    x += {i}\n"
        (tmp_path / "m.py").write_text(body + "\n\n" + COMPLEX_STABLE, encoding="utf-8")
        _commit(tmp_path, f"touch {i}")
    return tmp_path


def test_a_busy_simple_function_outranks_a_complex_one_nobody_touches(busy_vs_stable: Path):
    rows = compute_function_hotspots(busy_vs_stable, "m.py")
    by_name = {r.function: r for r in rows}

    # The fixture holds the case: the two orderings disagree.
    assert by_name["complex_stable"].cyclomatic > by_name["simple_busy"].cyclomatic
    assert by_name["simple_busy"].commits > by_name["complex_stable"].commits

    assert [(r.function, r.cyclomatic, r.commits, r.score) for r in rows] == [
        ("simple_busy", 1, 11, 11),
        ("complex_stable", 9, 1, 9),
    ]
    assert rows[0].function != max(rows, key=lambda r: r.cyclomatic).function


def test_each_row_carries_its_line_range(busy_vs_stable: Path):
    rows = {r.function: r for r in compute_function_hotspots(busy_vs_stable, "m.py")}
    assert (rows["simple_busy"].line, rows["simple_busy"].end_line) == (1, 12)  # def + 11 lines
    assert rows["complex_stable"].line == 15
    assert rows["complex_stable"].end_line == 15 + 17  # def, 8 x 2 lines, return


def test_a_tie_goes_to_the_more_complex_function_then_to_the_name(tmp_path: Path):
    init_git_repo(tmp_path)
    # One commit, so every function has 1. beta has cyclomatic 3 (score 3); alpha and
    # gamma have cyclomatic 2 (score 2). alpha and gamma tie on everything but the name.
    (tmp_path / "t.py").write_text(
        "def gamma(a):\n    if a:\n        return 1\n    return 0\n\n\n"
        "def beta(a):\n    if a:\n        return 1\n"
        "    if a == 2:\n        return 2\n    return 0\n\n\n"
        "def alpha(a):\n    if a:\n        return 1\n    return 0\n",
        encoding="utf-8",
    )
    _commit(tmp_path, "one")
    rows = compute_function_hotspots(tmp_path, "t.py")
    assert [(r.function, r.score) for r in rows] == [("beta", 3), ("alpha", 2), ("gamma", 2)]


def test_methods_are_qualified_and_nested_functions_are_left_out(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "c.py").write_text(
        "class Editor:\n    def edit(self, x):\n        def inner(y):\n            return y\n"
        "        return inner(x)\n",
        encoding="utf-8",
    )
    _commit(tmp_path, "one")
    assert [r.function for r in compute_function_hotspots(tmp_path, "c.py")] == ["Editor.edit"]


def test_an_uncommitted_edit_does_not_add_a_commit(busy_vs_stable: Path):
    before = {r.function: r.commits for r in compute_function_hotspots(busy_vs_stable, "m.py")}
    assert before == {"simple_busy": 11, "complex_stable": 1}
    path = busy_vs_stable / "m.py"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("    x = 0\n", "    x = 99\n", 1), encoding="utf-8")
    after = {r.function: r.commits for r in compute_function_hotspots(busy_vs_stable, "m.py")}
    # The edited line blames to the all-zero id, which is no commit, so the count holds.
    assert after == {"simple_busy": 11, "complex_stable": 1}


def test_functions_under_a_module_block_and_in_nested_classes_are_ranked(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "c.py").write_text(
        "try:\n    import x\nexcept ImportError:\n    def fallback():\n        return 1\n"
        "class Outer:\n    class Inner:\n        def deep(self):\n            return 1\n",
        encoding="utf-8",
    )
    _commit(tmp_path, "one")
    found = sorted(r.function for r in compute_function_hotspots(tmp_path, "c.py"))
    assert found == ["Outer.Inner.deep", "fallback"]


def test_a_file_with_no_functions_is_an_empty_answer_with_a_note(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "k.py").write_text("X = 1\n", encoding="utf-8")
    _commit(tmp_path, "one")
    assert compute_function_hotspots(tmp_path, "k.py") == []
    result = CliRunner().invoke(main, ["hotspots", str(tmp_path), "--functions", "k.py"])
    assert result.exit_code == 0
    assert result.output.startswith("# No functions found in k.py.")


def test_refusals_say_why(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not inside a git repository"):
        compute_function_hotspots(plain, "a.py")

    repo = tmp_path / "repo"
    repo.mkdir()
    init_git_repo(repo)
    (repo / "real.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _commit(repo, "one")
    with pytest.raises(ValueError, match=r"No file 'rael\.py'.*Did you mean: real\.py"):
        compute_function_hotspots(repo, "rael.py")

    (repo / "new.py").write_text("def g():\n    return 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not tracked by git"):
        compute_function_hotspots(repo, "new.py")

    (repo / "bad.py").write_text("def f(:\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.py does not parse"):
        compute_function_hotspots(repo, "bad.py")


def test_a_missing_file_suggests_a_non_ascii_name(tmp_path: Path):
    """git quotes `café.py` as `"caf\\303\\251.py"` unless asked for NUL-separated names."""
    init_git_repo(tmp_path)
    (tmp_path / "café.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _commit(tmp_path, "one")
    with pytest.raises(ValueError, match=r"No file 'cafe\.py'.*Did you mean: café\.py\?"):
        compute_function_hotspots(tmp_path, "cafe.py")


def test_cli_text_lists_score_commits_cyclomatic_and_lines(busy_vs_stable: Path):
    result = CliRunner().invoke(main, ["hotspots", str(busy_vs_stable), "--functions", "m.py"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == "# 2 function(s) in m.py; showing top 2"
    assert lines[3].split() == ["11", "11", "1", "1-12", "simple_busy"]
    assert lines[4].split() == ["9", "1", "9", "15-32", "complex_stable"]
    assert f"# {FUNCTION_HOTSPOT_BASIS}" in result.output


def test_cli_top_truncates_but_total_counts_every_function(busy_vs_stable: Path):
    result = CliRunner().invoke(
        main,
        ["hotspots", str(busy_vs_stable), "--functions", "m.py", "--top", "1", "--format", "json"],
    )
    payload = json.loads(result.output)
    assert (payload["total"], payload["shown"]) == (2, 1)
    assert [f["function"] for f in payload["functions"]] == ["simple_busy"]


def test_cli_refuses_a_commit_window_and_a_missing_file(busy_vs_stable: Path):
    since = CliRunner().invoke(
        main, ["hotspots", str(busy_vs_stable), "--functions", "m.py", "--since", "2020-01-01"]
    )
    assert since.exit_code == 2
    assert "--since does not apply to a per-function ranking" in since.output
    missing = CliRunner().invoke(main, ["hotspots", str(busy_vs_stable), "--functions", "n.py"])
    assert missing.exit_code == 2
    assert "No file 'n.py'" in missing.output


def test_the_three_surfaces_agree_on_the_rows_and_the_note(busy_vs_stable: Path):
    cli = json.loads(
        CliRunner()
        .invoke(main, ["hotspots", str(busy_vs_stable), "--functions", "m.py", "--format", "json"])
        .output
    )
    _content, wire = call_tool(
        create_server(),
        "archy_what_to_refactor_next",
        {"path": str(busy_vs_stable), "function_file": "m.py"},
    )
    assert wire is not None
    for key in ("function_file", "total", "shown", "functions", "note"):
        assert wire[key] == cli[key], key
    assert wire["priorities"] == []  # the per-module list is empty in this mode
    assert wire["modules_scanned"] is None  # one file, not a project scan
    assert wire["note"] == FUNCTION_HOTSPOT_BASIS
    assert [f["score"] for f in wire["functions"]] == [11, 9]  # model_dump() carries every field


def test_mcp_refuses_since_and_a_missing_file_with_the_reason(busy_vs_stable: Path):
    with pytest.raises(ValueError, match="since does not apply to a per-function ranking"):
        run_function_hotspots(busy_vs_stable, "m.py", top_n=5, since="2020-01-01", min_risk=0.5)
    with pytest.raises(ToolError, match=r"No file 'n\.py'"):
        call_tool(
            create_server(),
            "archy_what_to_refactor_next",
            {"path": str(busy_vs_stable), "function_file": "n.py"},
        )
    with pytest.raises(ToolError, match="since does not apply"):
        call_tool(
            create_server(),
            "archy_what_to_refactor_next",
            {"path": str(busy_vs_stable), "function_file": "m.py", "since": "2020-01-01"},
        )


def test_without_function_file_the_payload_is_unchanged(busy_vs_stable: Path):
    _content, wire = call_tool(
        create_server(), "archy_what_to_refactor_next", {"path": str(busy_vs_stable)}
    )
    assert wire is not None
    assert wire["function_file"] is None
    assert wire["functions"] == []


def test_mcp_top_n_truncates_the_rows_but_total_counts_every_function(busy_vs_stable: Path):
    _content, wire = call_tool(
        create_server(),
        "archy_what_to_refactor_next",
        {"path": str(busy_vs_stable), "function_file": "m.py", "top_n": 1},
    )
    assert wire is not None
    assert (wire["total"], wire["shown"]) == (2, 1)
    assert [f["function"] for f in wire["functions"]] == ["simple_busy"]
    assert wire["git_available"] is True


def test_a_decorated_function_is_ranked_with_its_complexity(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "d.py").write_text(
        "import functools\n\n\n@functools.cache\n@functools.wraps(len)\n"
        "def cached(a, b):\n    if a and b:\n        return 1\n    return 0\n",
        encoding="utf-8",
    )
    _commit(tmp_path, "one")
    (row,) = compute_function_hotspots(tmp_path, "d.py")
    assert (row.function, row.cyclomatic, row.commits) == ("cached", 3, 1)  # 1 + if + and


def test_an_async_function_is_ranked(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "a.py").write_text(
        "async def fetch(a):\n    if a:\n        return 1\n    return 0\n", encoding="utf-8"
    )
    _commit(tmp_path, "one")
    (row,) = compute_function_hotspots(tmp_path, "a.py")
    assert (row.function, row.cyclomatic, row.commits) == ("fetch", 2, 1)


def test_equal_scores_split_by_complexity_before_name(tmp_path: Path):
    """zeta: cyclomatic 3 x 1 commit = 3; alpha: cyclomatic 1 x 3 commits = 3.

    The scores tie, so the more complex function leads even though its name sorts
    last, and the name only decides between equal complexity.
    """
    init_git_repo(tmp_path)
    zeta_lines = ["def zeta(a):", "    if a:", "        return 1"]
    zeta_lines += ["    if a == 2:", "        return 2", "    return 0"]
    zeta = "\n".join(zeta_lines) + "\n"
    alpha = "def alpha():\n    x = 0\n"
    (tmp_path / "t.py").write_text(alpha + "\n\n" + zeta, encoding="utf-8")
    _commit(tmp_path, "one")
    for i in range(2):
        alpha += f"    x += {i}\n"
        (tmp_path / "t.py").write_text(alpha + "\n\n" + zeta, encoding="utf-8")
        _commit(tmp_path, f"touch {i}")
    rows = compute_function_hotspots(tmp_path, "t.py")
    assert [(r.function, r.cyclomatic, r.commits, r.score) for r in rows] == [
        ("zeta", 3, 1, 3),
        ("alpha", 1, 3, 3),
    ]


def test_a_whitespace_only_commit_does_not_count_as_churn(tmp_path: Path):
    init_git_repo(tmp_path)
    path = tmp_path / "w.py"
    path.write_text("def f(a):\n    x = a\n    y = x\n    return y\n", encoding="utf-8")
    _commit(tmp_path, "one")
    path.write_text("def f(a):\n    x = a   \n    y = x   \n    return y   \n", encoding="utf-8")
    _commit(tmp_path, "trailing whitespace only")
    (row,) = compute_function_hotspots(tmp_path, "w.py")
    # The fixture holds the case: plain blame credits the whitespace commit with three lines.
    plain = subprocess.run(
        ["git", "-C", str(tmp_path), "blame", "-p", "--", "w.py"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert (
        len({m.group(1) for ln in plain.split("\n") if (m := re.match(r"^([0-9a-f]{40}) ", ln))})
        == 2
    )
    assert row.commits == 1  # `blame -w` sees through it, so only the first commit counts


def test_cli_text_top_shows_only_that_many_rows(busy_vs_stable: Path):
    result = CliRunner().invoke(
        main, ["hotspots", str(busy_vs_stable), "--functions", "m.py", "--top", "1"]
    )
    assert result.output.splitlines()[0] == "# 2 function(s) in m.py; showing top 1"
    assert "simple_busy" in result.output
    assert "complex_stable" not in result.output


def test_a_function_tree_sitter_did_not_see_is_left_out_not_given_a_guessed_value(
    busy_vs_stable: Path, monkeypatch: pytest.MonkeyPatch
):

    monkeypatch.setattr(hotspots_module, "compute_function_complexity", lambda source: ())
    assert compute_function_hotspots(busy_vs_stable, "m.py") == []


def test_function_mode_refuses_a_non_positive_top_n(busy_vs_stable: Path):
    with pytest.raises(ValueError, match="top_n must be >= 1; got 0"):
        run_function_hotspots(busy_vs_stable, "m.py", top_n=0, since=None, min_risk=0.5)


def test_the_cli_refactor_json_and_the_mcp_payload_carry_the_same_keys(busy_vs_stable: Path):
    """The per-function fields exist, empty, on the ordinary ranking of both surfaces."""
    cli = json.loads(
        CliRunner()
        .invoke(main, ["what-to-refactor-next", str(busy_vs_stable), "--format", "json"])
        .output
    )
    _content, wire = call_tool(
        create_server(), "archy_what_to_refactor_next", {"path": str(busy_vs_stable)}
    )
    assert wire is not None
    assert set(cli) == set(wire)
    assert {"function_file", "functions"} <= set(cli)


@pytest.mark.parametrize("encoding", ["utf-8-sig", "latin-1"])
def test_function_hotspots_respects_python_source_encoding(tmp_path: Path, encoding: str):
    init_git_repo(tmp_path)
    header = "# coding: latin-1\n" if encoding == "latin-1" else ""
    source = header + "def café(a, b, c, d, e):\n    return a\n"
    (tmp_path / "m.py").write_bytes(source.encode(encoding))
    _commit(tmp_path, "add encoded source")
    rows = compute_function_hotspots(tmp_path, "m.py")
    assert [(row.function, row.commits) for row in rows] == [("café", 1)]


def test_a_non_utf8_file_is_refused_with_the_reason_not_a_bare_decode_error(
    busy_vs_stable: Path,
):
    (busy_vs_stable / "latin.py").write_bytes(b"x = '\xe9'\n")
    _commit(busy_vs_stable, "add a non-UTF-8 file")
    with pytest.raises(ValueError, match=r"latin\.py cannot be read as UTF-8 text"):
        compute_function_hotspots(busy_vs_stable, "latin.py")


def test_a_path_outside_the_project_root_is_refused(busy_vs_stable: Path):
    other = busy_vs_stable.parent / (busy_vs_stable.name + "_other")
    other.mkdir()
    outside = other / "elsewhere.py"
    outside.write_text("def f():\n    return 1\n")
    assert outside.is_file()  # the file exists, so only the root check can refuse it
    for bad in (f"../{other.name}/elsewhere.py", str(outside)):
        with pytest.raises(ValueError, match="is outside"):
            compute_function_hotspots(busy_vs_stable, bad)


def _sha256_repo(repo: Path) -> None:
    """`init_git_repo` with the SHA-256 object format, so blame ids are 64 characters."""
    done = subprocess.run(
        ["git", "init", "-q", "--object-format=sha256", "-b", "main", str(repo)],
        capture_output=True,
    )
    if done.returncode != 0:
        pytest.skip("git here cannot create a SHA-256 repository")
    git(repo, "config", "user.email", "t@t.t")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "commit.gpgsign", "false")


def _stdout(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def test_a_sha256_repository_counts_the_commits_behind_a_function(tmp_path: Path):
    """Blame ids are 64 hex characters there, not the 40 a SHA-1 repository gives."""
    _sha256_repo(tmp_path)
    (tmp_path / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _commit(tmp_path, "one")
    # The history really is SHA-256, so a reader that only accepts 40 characters fails here.
    assert len(_stdout(tmp_path, "rev-parse", "HEAD").strip()) == 64
    (tmp_path / "m.py").write_text("def f():\n    x = 0\n    return x\n", encoding="utf-8")
    _commit(tmp_path, "two")

    rows = compute_function_hotspots(tmp_path, "m.py")

    assert [(r.function, r.commits, r.cyclomatic) for r in rows] == [("f", 2, 1)]


def test_an_uncommitted_line_is_not_counted_as_a_commit(tmp_path: Path):
    init_git_repo(tmp_path)
    (tmp_path / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    _commit(tmp_path, "one")
    (tmp_path / "m.py").write_text("def f():\n    return 1\n    x = 2\n", encoding="utf-8")
    # The appended line really does blame to the all-zero id, so it would be counted.
    assert re.search(r"^0{40} ", _stdout(tmp_path, "blame", "-w", "-p", "--", "m.py"), re.M)

    rows = compute_function_hotspots(tmp_path, "m.py")

    assert [(r.function, r.commits) for r in rows] == [("f", 1)]


def test_a_file_whose_lines_blame_to_no_commit_is_refused(tmp_path: Path):
    """A row of zeros reads as a measurement, so the file is refused instead."""
    init_git_repo(tmp_path)
    (tmp_path / "README.md").write_text("x\n", encoding="utf-8")
    _commit(tmp_path, "one")
    # Tracked and staged, never committed: every line blames to the all-zero id.
    (tmp_path / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    git(tmp_path, "add", "m.py")
    assert re.search(r"^0{40} ", _stdout(tmp_path, "blame", "-w", "-p", "--", "m.py"), re.M)

    with pytest.raises(ValueError, match=r"gave no line for m\.py"):
        compute_function_hotspots(tmp_path, "m.py")

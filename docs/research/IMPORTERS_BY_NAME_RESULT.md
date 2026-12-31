# Does a list of a name's importers say what breaks when the name moves? Result (#1722)

Judged by [`IMPORTERS_BY_NAME_PREREG.md`](IMPORTERS_BY_NAME_PREREG.md) (merged in
#2151 before the run). Produced by `uv run python bench/importers_by_name.py run
--group study` and then `report --group study`, on archy at commit `6a61787f`
with harness `f06d8e3c287c`; the report is
[`bench/importers_by_name_report.json`](../../bench/importers_by_name_report.json).
Run 2026-12-31. It is the first complete run of the 30 study names: every name
has an "ok" row, none was given up.

**The recall bar fails, so #1722 is not built.** The prototype listed **98 of
the 105** broken places (93.3%), and **61 of the 68** outside the module that
defines the name (89.7%). The bar is 95% on the smaller of the two.

The seven places it missed were read, as the pre-registration requires, and
**none of them is a use of the name**. That does not turn the reading into a
pass. It is said here because it is what the misses are, and the section
[below](#the-seven-missed-places) gives each one.

| Reading | Bar | Measured | Result |
|---|---|---|---|
| Recall, every broken place | | 98 of 105 (93.3%) | |
| Recall, outside the defining module | 95% on the smaller | 61 of 68 (89.7%) | **misses** |
| Against `grep`: recall | no more than 2 points under | 98 of 105 for both | holds |
| Against `grep`: length | at most half | 99 places against 1,148 (8.6%) | holds, as known before the run; with the row above, **beats** |
| Beyond the type checker | 10 places only the tests saw | 7, none listed | **not shown** |

## What was measured

27 of the 30 names are in the numbers. Three stop the test suite from starting
when renamed (`layers_models:ENTRYPOINTS_SOURCE`, `smell_thresholds:HealthRules`,
`smell_thresholds:SMELL_BUMPY`); the pre-registration named all three before the
run and keeps such names out of every number.

For the 27, renaming the definition broke 105 places: the type checker reported
98, the tests 50, and 43 of those are the same place. So **7 places were seen
by the tests alone**. The floor the pre-registration sets for reading anything
(50 broken places, 10 names where something broke) is met: 105 places, 26 names.

The prototype listed 99 places as certain, none as likely and 20 as possible.
98 of the 99 broke. By kind, the 98 are 56 imports, 37 uses inside the defining
module and 5 attribute uses through an imported module. No place it marked
possible broke.

`grep` for the bare word listed 1,148 places and found the same 98. One name,
`cli:mcp`, gives 441 of those and broke nothing (its three failing tests do
not name the missing name, so they give no place); without it `grep` lists 707 and the prototype's list
is 14% as long.

## The seven missed places

| Place | Names it is counted for | What is on the line |
|---|---|---|
| `src/archy/mcp_compat.py:71` | `duplicates:_sized_functions`, `gitcheckout_overlay:_write`, `contracts_copies:foreign_location`, `contracts_copies:find_spec`, `health_bumps:_branches`, `diff:_read_text` | `return await super().call_tool(name, arguments, *args, **kwargs)` |
| `tests/test_duplicates_truncation.py:156` | `duplicates:_sized_functions` | `with pytest.warns(UserWarning, match="token-comparison budget") as caught:` |

Neither line holds any of the names. Each is the last frame inside the checkout
of a traceback that carries, somewhere in its chain, the error about the missing
name. There are two mechanisms:

- **Six: an error raised again by the MCP SDK.** A tool's `NameError` is caught
  in the SDK (`mcp/server/fastmcp/tools/base.py`) and raised again as a tool
  error `from` it. The last frame of that second traceback inside the checkout
  is the call into the SDK's dispatcher, line 71.
- **One: a second error raised while the first was being handled.** The
  `NameError` comes from `src/archy/duplicates.py:401`, inside a `pytest.warns`
  block. On the way out pytest finds that no warning was given and fails the
  test with its own error, whose only frame in the checkout is the `with` line.

This is read from the code and the ledger; the failures were not run again one
by one. For each of the six names, every other broken place is one the
prototype and the type checker both report.

The pre-registration describes the first mechanism under "What this cannot
show": a place can be the wrong line when an error is re-raised, and such a
place counts against both listers. It adds that no such `raise` was found in
`src/archy` or in the tests. That is true as written and was too narrow: the
search stopped at archy's own code, and both of these are in libraries the
code is called through. The sentence that was wrong is the next one, that an
error "turned into a tool error" gives no place. It gave one, six times,
because the report prints the whole chain and the harness takes the last
checkout frame of all of it. The second mechanism is not in the
pre-registration at all. `grep` misses the same seven and no others.

Taking the seven out would give 98 of 98 and 61 of 61. **That is not the
result.** The bar was set on the places the harness reports, the rule for such
places was written down first, and moving it afterwards because the number
came out under the bar is the thing a pre-registration exists to prevent.

## What the misses decide

The pre-registration's consequence for recall under the bar: every missed place
is read and given its kind; if one kind accounts for the misses and can be
listed, the ticket is rewritten around it and checked again on new names;
otherwise the ticket is closed.

One kind accounts for all seven in the sense that matters to that rule: each is
the last checkout frame of a chained traceback and not a use, by one of the two
mechanisms above. It cannot be listed, because there is nothing there to list.
So **#1722 is closed**.

## Beyond the type checker

This reading would have left the decision open even with recall at the bar. It
needs 10 broken places that only the tests saw; there are 7, so it reads **"not
shown"**: the list has not been shown to add anything to the type checker.

All 7 are the places above. Of the 50 places the tests reported, 43 were also
reported by `ty` and the other 7 are not uses, so the tests found no use the
checker had not.

That is weaker than it may sound, and it is not evidence that a checker is
enough. The uses a checker cannot see are a patch target written as a string or
a `getattr` by name, and this sample held none to find: the prototype marked no
place likely, so no dotted-path string for these names is in the tracked files
(of its 20 possible bare strings, 17 are for `cli:mcp`). The pre-registration's
own limits apply as well: a test behind a broken top-level import is never
reached, an error the code swallows gives no place, and three names are out.

What the list held that the checker did not is one place:
`bench/health_parity.py:28`, a real import in a directory `ty` is not
configured to check. Otherwise it is the checker's 98.

## Checks for artifacts

From the pre-registration's list:

- **Recall of exactly 1.0.** Not the case as measured. With the seven set aside
  it would be, and the kinds say why: imports, uses in the defining module and
  attribute uses, with no string place. The sample did not test the strings.
- **No place that only the tests saw.** Seven by count, none that is a use. The
  tests' half of the truth was not exercised, so the recall is a recall against
  the type checker.
- **A name whose test run left no report.** The three named above, as expected.
- **Failures about the name with no frame in the checkout.** None (`unplaced`
  is 0 for every name).
- **Names whose tests failed with no place to show.** One of 27 (`cli:mcp`),
  under the fifth that would call the truth incomplete.
- **Names where nothing broke.** One (`cli:mcp`). The second reading is given
  above with and without it.
- **A listed place that did not break, read by hand.** There is one, not 20:
  `bench/health_parity.py:28`, an import of `health:file_findings`. It is a
  real import. `ty` is configured for `src` and `tests`, and no test imports that
  file, so it is a reference nothing exercises, and the prototype's 99%
  precision is a floor.

## What this does not show

- Anything about a codebase other than archy, or about a mover with no type
  checker. For that mover the list holds what `ty` reported, plus the one import
  in `bench/`, at a twelfth the length of `grep`'s; this study did not ask
  whether that is worth a command.
- That the prototype finds string uses. It listed none as certain, and nothing
  here tested it on one.
- What the three names left out would have added. One of them,
  `HealthRules`, has the most listed places of the 30.

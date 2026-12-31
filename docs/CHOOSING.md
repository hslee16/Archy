# Choosing between import-linter, tach and archy

All three check that a Python project's imports follow rules you declare. They differ in what else they do.

Checked on 2026-12-23 against import-linter 2.18, tach 0.35.3 and their documentation. If something here is out of date, please [open an issue](https://github.com/hslee16/archy/issues).

| You want | [import-linter](https://import-linter.readthedocs.io/) | [tach](https://github.com/tach-org/tach) | archy |
|---|---|---|---|
| Rules between layers or modules | Yes, as contracts | Yes, as declared dependencies and layers | Yes, as `layers`, `forbid` and `required` |
| Rules that follow indirect imports | Yes | Its docs describe checks on direct imports | `required` rules; `forbid` through import-linter (`archy contracts`) |
| A public interface per module | Partly: `protected` and `private_modules` contracts | Yes, `interfaces` name what a module exposes | Only what import-linter's contracts give |
| No import cycles | `acyclic_siblings` contract | `forbid_circular_dependencies` setting | `archy cycles`; `diff --strict` for new ones only |
| Adopting with existing violations | List them in the contract's ignored imports | `tach sync` declares missing dependencies; layer and interface errors still need `tach-ignore` or other exceptions | `diff --strict` against a git ref or a saved baseline fails only on new cycles and `check` violations |
| Run only the tests a change affects | Not offered | `tach test` and a pytest plugin | `archy affected` lists them |
| A structural score and its trend | Not offered | Not offered | `archy score`, `archy trend` |
| An MCP server for coding agents | Not offered | Not offered | `archy mcp` |

"Not offered" means the tool's documentation lists no such feature.

## You already use import-linter

Keep it. Your contracts stay the source of truth, and archy runs them:

```bash
uvx --from "archy[contracts]" archy contracts .
```

Add archy if you want the score, the affected tests or the MCP server. One limit: on Python 3.10 archy stops at import-linter 2.15, because 2.16 dropped 3.10 (on 3.11 and later it installs up to 2.18). An import-linter before 2.18 does not read `importlinter.toml`, and archy refuses the file with that reason instead of passing over it. It also does not know the 2.18 option names: write `ignore_imports` there, since 2.16 and 2.17 reject `ignored_imports` and `allowed_imports`, and 2.15 and earlier pass over them without a word, so the contract reports the imports you meant to allow.

The ratchet in `diff --strict` does not cover `archy contracts` findings.

## You are starting from nothing

With archy, look first and write rules second:

```bash
uvx archy score .
uvx archy cycles .
```

Then declare two or three layers in `archy.yaml`, as in the [60-second tour](SIXTY_SECOND_TOUR.md#turn-this-into-a-gate-in-2-minutes).

With tach, `tach init` walks you through marking module boundaries interactively, and `tach check` enforces them.

## You need to enforce public interfaces

Use tach. archy has no rule that says which names a module exposes. You can run both: tach for interfaces, archy for the score, cycles and agent tools.

## Other tools you may meet

Two more tools check Python layer rules and are not in the table above, because they were read but not run for this page (READMEs read on 2026-12-31):

- [deply](https://github.com/vashkatsi/deply) declares layers in a `deply.yaml` and enforces them, with a violation baseline and inline ignore comments. It is closest to import-linter and tach: rules only, no score.
- [pyscn](https://github.com/ludo-technologies/pyscn) is a Go binary that scores a Python codebase from 0 to 100, reports circular imports, layer rule violations from presets, duplicated code and complexity, and ships an MCP server. Of the two it is the closer to archy, and it covers dead code and clone detection, which archy does not. One difference: archy records the score over time and gates on a change against that record, where pyscn's documentation tells you to store its score per commit yourself. Its README names nothing that reads git history; archy's `hotspots`, `coupling` and `health --churn` do.

If you have used either next to archy, [an issue](https://github.com/hslee16/archy/issues) saying how they compare would improve this page.

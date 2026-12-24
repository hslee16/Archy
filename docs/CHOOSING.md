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

Add archy if you want the score, the affected tests or the MCP server. Two limits: on Python 3.11 and later archy installs import-linter up to 2.17 ([#1793](https://github.com/hslee16/archy/issues/1793)), and it does not yet read `importlinter.toml` ([#1792](https://github.com/hslee16/archy/issues/1792)). On Python 3.10 it stops at 2.15. Under those versions, write `ignore_imports`: the 2.18 spelling `ignored_imports` is rejected.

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

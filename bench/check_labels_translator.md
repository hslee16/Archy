# Brief for the translator (#1265)

This is the whole procedure for turning one documented dependency rule into an
`archy.yaml`. It is fixed by `docs/research/CHECK_LABELS_PREREG.md` (which the
translator does not need and does not open) and given to the translator word for
word. The translator is a reader that has seen neither the human labels nor any
`archy check` result for these rules.

## What you are given

For each rule, a list with these fields and no others:

- `id` (a hash; it means nothing), `repo`, `commit`;
- `rule_text`: one sentence from the project's agent context file;
- `context_file`: the path of that file in the repository;
- `part`: usually null. When set, the sentence states several rules and this row
  is only the rule about the code under that path.

You are also given the repository checked out at `commit`, and archy's
`docs/CONFIGURATION.md`.

## What you must not do

- Do not open the replication package (`bench/cache/check_labels/package` or any
  other copy of `github-context-mining`), the paper, a ledger
  (`bench/cache/check_labels/*.jsonl`), or any file that
  holds labels or results for these rules. Do not open the harness
  (`bench/check_labels.py`), its tests (`tests/test_bench_check_labels*.py`) or
  the pre-registration: each says things about the rules that you must not know.
- Do not run `git` in a repository. You are given its files at one commit, and
  its history is not part of the rule.
- Two repositories appear at two commits. Read each rule only in the checkout of
  its own commit, and do not compare the two checkouts or work out which is the
  older.
- Do not run `archy check`, `archy contracts` or any other tool that evaluates
  rules on the repository, and do not search the repository for imports that
  would break the rule.
- Do not edit the repository.

You may read the context file in full, list directories, and read package
`__init__.py` files, `pyproject.toml`, `setup.py` and `setup.cfg` to learn how the
project's modules are named. When the sentence itself names the place where the
rule is defined or enforced ("enforced by import-linter in `pyproject.toml`"), you
may read that place too, for what the sentence's terms mean.

## How to translate

1. **Meaning.** Take the rule from the sentence, read in the context file around
   it. An exception stated in the sentence or in the text around it is part of
   the rule. Do not make the rule stricter or looser than the sentence. A rule
   worded softly ("avoid X where possible") is translated as the rule it names.
   A sentence that exempts imports used only for type annotations is translated
   without the exemption, which the configuration cannot state; say so in
   `notes`. A term
   the sentence leaves open ("higher-level modules") takes its meaning from the
   place the sentence points to, if it points to one; say so in `notes`.
2. **Layers.** A set of the project's own modules is a layer with patterns such
   as `pkg.sub.**`, or an exact module name. Do not write a pattern that matches
   part of a name (`pkg._test*`); list the modules. A third-party library is a
   layer with its top-level name only (`torch`). Name modules the way
   `docs/CONFIGURATION.md` says archy names them; a wrong name gives a dead rule
   and uses the retry.
3. **What does not count.** Tests, examples, demos, scripts and vendored code do
   not count as breaking a rule. Put every directory named `tests`, `test`,
   `testing`, `examples`, `example`, `demo`, `demos`, `scripts`, `vendor`,
   `vendored` or `third_party` that exists under the `scan` directory in `exclude:`. Leave a
   name out when the rule is about that directory, or when a directory of that
   name is the project's own library code inside a layer of the rule, and say so
   in `notes`. Add nothing else to `exclude:`. This step is about directories: a
   rule about test modules that are files beside the code is translated with
   those modules named.
4. **`scan`.** The directory to give archy, relative to the repository root. Use
   `.` unless the project's importable packages sit under a subdirectory such as
   `src` or `python`, in which case use that subdirectory. Where the packages
   the rule names sit under several directories, use the one directory that
   holds them all. A rule about the whole project has every package under
   `scan` in its source layer, `docs`, `tools` and `benchmarks` included, less
   the directories of step 3.
5. **What the configuration may hold.** `layers:`, `forbid:` and `exclude:`, and
   no other key. The harness lifts archy's limit on the size of a project
   itself.
6. **"Only X may import L".** Write it as forbid rules from every other top-level
   part of the project to L, listing those parts from the tree at the commit.
7. **An exception to a forbid rule** ("except in X"), and a rule about
   "everything but X", are written by leaving X out of the source layer: list
   the other parts by name from the tree at the commit. If the configuration
   cannot say that, the rule is inexpressible (`other`).
8. **When there is no translation.** Give `status: "inexpressible"` and one
   shape, the first of these that fits:
   - `external_submodule`: the rule is about one part of a third-party library
     (`somelib.internals`, where the rest of `somelib` is allowed), which archy
     cannot name. Do not widen it to the whole library.
   - `imported_name`: the rule is about which name is imported, or under what
     alias, and not about which module.
   - `other`: anything else, with the reason in `notes`.

   A sentence that states several things, of which only some can be written,
   has no translation: a rule that checks half of a sentence would hold when
   the other half is broken.
9. **Canary.** For a translated rule, name one new file (a path that does not
   exist, under the `scan` directory and inside a source layer of the rule,
   relative to the repository root) and
   its content: one import statement that the rule forbids. A module of the
   project that it imports must exist; a third-party library need not be
   installed. Where the source layer is a list of names, put the file inside one
   of the listed packages. The harness adds the file, checks that `archy check`
   reports it, and removes it.

## What you return

One JSON object, keyed by rule `id`:

```json
{
  "R-1a2b3c4d": {
    "status": "translated",
    "scan": ".",
    "config": "layers:\n  ports:\n    modules: [\"pkg.ports.**\"]\n...",
    "canary": {"path": "pkg/ports/_archy_canary.py", "source": "from pkg.adapters import db\n"},
    "notes": "one sentence: what the rule was taken to mean"
  },
  "R-5e6f7a8b": {"status": "inexpressible", "shape": "external_submodule", "notes": "..."}
}
```

## One retry

The harness reports back, for each translated rule, only one of: `fired`, `dead`
(no violation was reported in the canary file) or `unmeasured` with archy's
refusal line. For a
rule that is `dead` or `unmeasured` you may return one revised translation, or
change it to `inexpressible`. You are told nothing about what `archy check` found
in the project's own code.

# CodeScene metric definitions: what is published, and what only probes can settle

Ticket: #1461 (epic: match CodeScene's metrics). Companion to
[CODESCENE_HEALTH_MODEL.md](CODESCENE_HEALTH_MODEL.md) (what `cs` flags on
archy's own code) and [COMPLEX_METHOD_PREREG.md](COMPLEX_METHOD_PREREG.md)
(the pre-registered Complex Method replication).

CodeScene publishes thresholds, not algorithms. The sections below record, per
metric, what the vendor documents and where, collected from public pages. Where
the public text is silent, section 20 lists what only experiments on `cs` can
settle.

## Probe result: Bumpy Road Ahead (2026-12-18, `cs review`, 16 synthetic files)

A function is flagged once it holds two or more separate blocks nested to depth
2, and the reported `bumps` equals the number of such blocks.

- `if`, `for` and `while` bodies nest; `try` and `with` bodies did not.
- An `elif` branch containing a nested block counts as its own bump.
- An `else` branch containing a nested block counts as its own bump.
- One outer block holding several inner blocks is one bump.
- A depth-3 chain counts once, not per level.

These are probes of one `cs` version, not a result; any replication needs its
own pre-registration.

# CodeScene code health: what the public sources say (research, 2026-12-18)

Scope: how CodeScene (`cs` CLI) defines and computes each code health metric, so a Python
reimplementation can match it. Every claim has a URL. Labels used:

- CONFIRMED: stated by CodeScene (docs, help center, vendor repo, vendor-authored paper, vendor-published JSON).
- OBSERVED (3rd party): measured or reported by someone outside CodeScene (GitHub issues, PR bot output, user probes). Treat as evidence, not specification.
- UNCONFIRMED: no public source found. Do not treat as known.

Headline finding: CodeScene publishes the thresholds and the smell names, but NOT the algorithms
(what counts as a branch, how lines are counted, how a bump is delimited, how smells become a
1 to 10 score). The score is an ML-calibrated model whose weights are not public. Sections below
say exactly where the public trail stops.

Pages fetched and read in full or in the relevant parts are listed in "Source index" at the end.
Local copies of the fetched pages are in the `pages/` directory next to this file.

---------------------------------------------------------------------------------------------

## 0. The master threshold table (primary source: vendor JSON)

CodeScene publishes the default rules as one JSON file per language, linked from the help center
article "What Are the Default Threshold Values for Different Programming Languages?"

- Article: https://helpcenter.codescene.com/articles/6084507-what-are-the-default-threshold-values-for-different-programming-languages
- Zip of JSON files: https://codescene.com/hubfs/Technical%20Support%20Data/default-rules.zip
  (25 files, `code-health-rules.<ext>.json`, downloaded and parsed for this report.)

Python (`code-health-rules.py.json`), CONFIRMED, verbatim names and values:

| threshold name | value |
|---|---|
| function_cyclomatic_complexity_warning | 9 |
| function_cyclomatic_complexity_alert | 100 |
| function_lines_of_code_warning | 70 |
| function_lines_of_code_alert | 500 |
| function_max_arguments | 4 |
| constructor_max_arguments | 5 |
| function_nesting_depth_warning | 4 |
| function_bumpy_road_bumps_for_warning | 2 |
| function_bumpy_road_nesting_level_depth | 2 |
| function_complex_conditional_branches_warning | 2 |
| function_complex_conditional_branches_alert | 10 |
| file_lines_of_code_for_warning | 600 |
| file_lines_of_code_for_alert | 3000 |
| file_lines_of_code_for_critical_alert | 6000 |
| file_mean_cyclomatic_complexity_warning | 4 |
| file_primitive_obsession_percentage_for_warning | 30 |
| function_duplication_min_lines_of_code_for_check | 10 |
| function_duplication_min_similarity_percentage | 75 |
| unit_test_consecutive_asserts_for_large_block | 4 |
| unit_test_suite_number_of_large_assertion_blocks | 4 |

The Python file also lists 23 rule names, each with `weight: 1.0`:
Brain Method, Bumpy Road Ahead, Code Duplication, Complex Conditional, Complex Method,
Constructor Over-Injection, Deep Global Nested Complexity ("Deep, Global Nested Complexity"),
Deep Nested Complexity ("Deep, Nested Complexity"), Duplicated Assertion Blocks, Excess Number of
Function Arguments, Global Conditionals, Large Assertion Blocks, Large Embedded Code Block, Large
Method, Lines of Code in a Single File, Lines of Declarations in a Single File, Low Cohesion,
Missing Arguments Abstractions, Number of Functions in a Single Module, Overall Code Complexity,
Overall Function Size, Primitive Obsession, String Heavy Function Arguments.

Things the JSON tells us by ABSENCE (CONFIRMED that these are not tunable thresholds):
no threshold exists for Low Cohesion, Number of Functions in a Single Module, Brain Method,
String Heavy Function Arguments, Global Conditionals, Duplicated Assertion Blocks, Overall
Function Size. Those have fixed internal values (see sections below for what is observed).

Cross-language diffs against Python (computed from the 25 files), CONFIRMED:
- Go: file_mean_cyclomatic_complexity 5, primitive obsession 40, function_cyclomatic_complexity_alert 150, function_lines_of_code_warning 80, file LoC 1000/5000/10000.
- Perl: mean CC 5, CC alert 150, function LoC warning 80, file LoC 1000/5000/10000.
- Clojure: CC warning 8, CC alert 30, function LoC 50/200, file LoC 400/2000/4000, consecutive asserts 6.
- Java, C#, C++, JS, Rust, Swift, Kotlin-like others: same as Python except file LoC 1000/5000/10000 (Kotlin and Scala match Python exactly; Ruby has file critical 5500).
- Elixir adds function_embedded_content_lines_of_code warning 100 / alert 600 (Large Embedded Code Block).
- Complex Method warning is 9 for Python, Java, C#, C++, JS, Go etc.; so "per language" differences for the complexity thresholds are small (Clojure 8 is the only lower one).

Independent corroboration of Python defaults (paper arXiv 2610.33343, Table E4, "identical across
the C++, Java, and Python rule sets"): Large Method >= 70 lines, Complex Method CC >= 9, Complex
Conditional >= 2 operators, Deep Nested depth >= 4, Bumpy Road >= 2 bumps, Overall Code
Complexity mean CC >= 4, Code Duplication >= 10 lines and >= 75% similar, Excess Arguments > 4,
Primitive Obsession >= 30% primitives, Constructor Over-Injection > 5.
https://arxiv.org/pdf/2610.33343 (appendix Table E4; authorship not verified as vendor-affiliated here, so treat the table as a reading of the same defaults, which match the JSON exactly)

Inclusive vs exclusive comparison, summary (each from different evidence):
- Complex Method fires AT 9 (PR bot: "cyclomatic complexity of 9, threshold = 9", OBSERVED 3rd party, seen in search result for codescene-research/3sx PR #58 and similar; paper table says CC >= 9).
- Large Method fires AT 70 (OBSERVED, archy issue https://github.com/hslee16/Archy/issues/1336, CodeScene reported three functions of LoC = 70; the archy repo is the user's own).
- Arguments fire ABOVE 4 (paper: "> 4 args"; archy probe 5 fires, 4 does not).
- Deep nesting fires AT 4 (paper: "Depth >= 4").

---------------------------------------------------------------------------------------------

## 1. Complex Method

Definition (CONFIRMED): "Many conditional statements (e.g. if, for, while) leads to lower code
health. Measured using cyclomatic complexity."
https://codescene.io/docs/guides/technical/code-health.html (Function Smells)
Vendor-paper wording: "Assigned to functions with high cyclomatic complexity, which means that they
contain many independent logical paths." https://arxiv.org/pdf/2507.00788 (Appendix C)

Threshold: warning 9 (fires at CC >= 9), alert 100, for Python. Table in section 0.
Overridable via `function_cyclomatic_complexity_warning`
(https://codescene.io/docs/guides/technical/code-health.html, "Override the low-level thresholds").
A study co-authored by a CodeScene employee (Echoes of AI) used a custom rule set with Complex Method at 4 and Nested Complexity at 3
(https://arxiv.org/pdf/2507.00788 Section on CH measurement), which confirms both are plain integer
thresholds on the same metrics.

How it is counted: NOT PUBLISHED. The docs say only "cyclomatic complexity". The only public
guidance on what a branch is: Tornhill's generic wording, "each if-statement, each control
structure like a for or while loop adds complexity"
(https://codescene.com/blog/bumpy-road-code-complexity-in-context/). Nothing says whether boolean
operators, `else`, `except`, `case`, ternaries, comprehensions, lambdas or `raise` count.
- OBSERVED (3rd party): cs counts `raise`, does not count ternary or `case`. Source is the user's own repo notes (archy #886, docs/research and bench/health_repro_results.md), consistent with a second repo's note. Not vendor-confirmed.
- The X-Ray doc gives a rule of thumb "any cyclomatic complexity value above 10 is likely to be problematic... beyond 25 ... maintenance nightmare" but that is the X-Ray (hotspot, method-level) metric, supported only for "Java, Kotlin, Groovy; C#; C, C++; Objective-C" in that page, so it is NOT the Python code health metric. https://codescene.io/docs/guides/technical/xray.html

Key relevance finding (CONFIRMED, vendor): "When we implemented CodeScene's Code Health metric, our ML
algorithms ended up weighting cyclomatic complexity very low; the predictive value of cyclomatic
complexity wasn't good... Instead, we ended up weighting nested complexity much more heavily."
https://codescene.com/blog/bumpy-road-code-complexity-in-context/
Implication: matching CC exactly matters for the Complex Method flag and Overall Code Complexity,
but contributes little to the final score weighting.

Does NOT say: which constructs count, language-specific counting rules, how `match`/`case` or
comprehensions are treated, whether nested functions are counted separately (the language page only
says C# local functions are first-class analysis elements,
https://codescene.io/docs/usage/language-support.html; no Python statement).

---------------------------------------------------------------------------------------------

## 2. Bumpy Road Ahead

Definition (CONFIRMED, Tornhill): "The Bumpy Road code smell is a function that contains multiple
chunks of nested conditional logic." Severity rules he states he follows: "The deeper the nested
conditional logic of each bump, the higher the tax on our working memory. The more bumps we find,
the more expensive it is to refactor... The larger each bump, that is, the more lines of code it
spans, the harder it is to build up a mental model of the function."
https://codescene.com/blog/bumpy-road-code-complexity-in-context/

Thresholds (CONFIRMED, JSON): `function_bumpy_road_bumps_for_warning = 2` and
`function_bumpy_road_nesting_level_depth = 2`. So: a bump is a chunk of conditional logic nested to
depth >= 2, and the smell fires at >= 2 bumps. The vendor paper table says "A function containing
multiple consecutive chunks of nested conditional logic... >= 2 bumps".
https://arxiv.org/pdf/2610.33343 (Table E4)

What a bump is, empirically (OBSERVED 3rd party, cs 1.0.52 oracle run, 2026-11-08):
- Two nested regions (an `if` inside a `match` arm, and an `if` inside a `while let` body) gave `Bumpy Road Ahead, details "bumps = 2"`; removing either region removed the finding. The RFC states "a bump requires two levels of conditionals".
- cs reports the count in the finding detail string ("bumps = N").
https://github.com/leynos/whitaker/blob/main/docs/rfcs/rfc-0013-bumpy-road-semantic-alignment.md
(PR: https://github.com/leynos/whitaker/pull/584)

Does NOT say: whether `for`, `while`, `try`, `with`, `match` count as a nesting level; whether a
bump is one outermost nested chain or each separate depth-2 block; whether two adjacent bumps merge;
whether the minimum bump size in lines matters (Tornhill says size affects severity, but gives no
number and the JSON has no size threshold); how the finding affects the score beyond "more and
deeper bumps are worse". Also: Tornhill says they "re-train[ed] our code health classification
algorithm so that it takes bumpy roads into consideration", i.e. Bumpy Road has a learned weight.

Related smell Deep, Nested Complexity is separate: max nesting depth >= 4 (JSON
`function_nesting_depth_warning`). Docs: "if-statements inside other if-statements and/or loops".
https://codescene.io/docs/guides/technical/code-health.html
There is also a rule named "Deep, Global Nested Complexity" in the JSON (nesting at module scope,
by name only; no public description or threshold). UNCONFIRMED semantics.

---------------------------------------------------------------------------------------------

## 3. Deep, Nested Complexity

CONFIRMED: threshold `function_nesting_depth_warning = 4` (Python). Description: "If-statements or
loops inside others increase defect risk" (https://helpcenter.codescene.com/articles/9204152-how-is-code-health-calculated),
"Control structures, such as loops and conditionals, are nested within each other to multiple levels"
(https://arxiv.org/pdf/2507.00788 App. C). Paper table: "Depth >= 4".
Does NOT say: which constructs raise the depth (try/with/match/lambda/comprehension), whether depth
is measured from the function body (0) or from 1, whether the `elif` chain counts as nesting.
(The existing archy probes found nesting 3 clean and 4 fires; the counting convention is therefore
"depth 4 fires", but the base level of the function body is not published.)

---------------------------------------------------------------------------------------------

## 4. Complex Conditional

CONFIRMED: "A complex conditional is an expression inside a branch (e.g. if, for, while) which
consists of multiple, logical operators such as AND/OR."
https://codescene.io/docs/guides/technical/code-health.html
Threshold: `function_complex_conditional_branches_warning = 2`, alert 10. Paper table: ">= 2 operators".
Note the JSON calls the unit "branches"; the paper reads it as logical operators in one condition.
Does NOT say: whether `not` counts, whether a condition inside a comprehension or ternary counts,
whether each `if` condition is scored separately and the maximum is reported, how the alert (10)
changes the weight. The existing archy probe (two `and`s fire, one does not) fits ">= 2 operators".

---------------------------------------------------------------------------------------------

## 5. Large Method (function lines of code)

CONFIRMED: threshold `function_lines_of_code_warning = 70`, alert 500 (Python). Definition:
"Large functions with many lines of code are generally harder to understand."
https://codescene.io/docs/guides/technical/code-health.html
How lines are counted: NOT PUBLISHED. Evidence is only indirect: archy #1336 reports cs flagged
functions whose "LoC = 70" and that archy's "code lines" (no blank or comment lines) matched, which
suggests comments and blank lines are excluded. OBSERVED, weak, and says nothing about docstrings or
multi-line strings. https://github.com/hslee16/Archy/issues/1336
Docstrings: UNCONFIRMED. The hotspots complexity-trend page says its indentation metric strips
"comments and blank lines" but that is a different metric
(https://codescene.io/docs/guides/technical/complexity-trends.html).
There is also a rule "Overall Function Size" (file-level aggregate of function sizes) in the JSON
with no threshold and no description. UNCONFIRMED.

---------------------------------------------------------------------------------------------

## 6. Excess Number of Function Arguments (and Constructor Over-Injection)

CONFIRMED: `function_max_arguments = 4` (fires above 4, paper "> 4 args"); `constructor_max_arguments
= 5` ("> 5 args"). "Constructor Over-Injection is assigned when a constructor has many arguments."
https://arxiv.org/pdf/2507.00788 (App. C), https://arxiv.org/pdf/2610.33343 (Table E4)
Does NOT say: whether `self`/`cls` count, whether defaulted, keyword-only, `*args`/`**kwargs` count,
how a Python `__init__` is identified as a constructor (the JSON key is generic across languages).
All UNCONFIRMED. (The user's earlier probes matched "more than 4" for plain functions.)

---------------------------------------------------------------------------------------------

## 7. Brain Method

CONFIRMED definition: "Brain Method aka God Function: A complex function/method that centers the
behavior of the class/module and becomes a local hotspot."
https://codescene.io/docs/guides/technical/code-health.html
CONFIRMED composition: "to report a Brain Method, CodeScene combines metrics on a) lines of code, b)
cyclomatic complexity, c) deeply nested logic, and d) a centrality score."
https://codescene.io/docs/guides/technical/code-health.html ("Override the low-level code health
thresholds"). Paper wording: "A long function that also concentrates high complexity and deep nesting,
centralizing much of the file's logic" and its threshold column shows "-" (composite rule).
https://arxiv.org/pdf/2610.33343 (Table E4)
Brain Class (module level) = large module (many lines) AND many functions AND at least one Brain Method
(https://codescene.io/docs/guides/technical/code-health.html).
Critical rule: PR docs list "Brain/God Functions" among the critical rules
(https://codescene.io/docs/guides/pr-integration/integrate-into-ci-cd.html).

Does NOT say: the centrality definition (not even whether it is calls, shared state or access to
class members), the thresholds on the other three metrics (no Brain-specific entry exists in the
default JSON), whether it fires in addition to Complex Method and Large Method on the same function,
or whether it applies to Python module-level functions (no class). UNCONFIRMED. For context only
(not CodeScene): Lanza and Marinescu's "Brain Method" strategy also combines LOC, cyclomatic
complexity, nesting and variable access; the CodeScene "centrality" may be derived from that
lineage, but no source says so.

---------------------------------------------------------------------------------------------

## 8. Overall Code Complexity (file level)

CONFIRMED threshold: `file_mean_cyclomatic_complexity_warning = 4` (Python; Go and Perl 5).
Definition (paper arXiv 2610.33343, authorship not verified): "The file-level average cyclomatic complexity across its
functions", threshold "Mean CC >= 4". https://arxiv.org/pdf/2610.33343 (Table E4)
CodeScene PR bot wording (OBSERVED, 3rd party): "This module has a mean cyclomatic complexity of 4.43
across 7 functions." with "mean complexity threshold is 4" (https://github.com/chris-yyau/busdriver/issues/1352).
Does NOT say: which functions are averaged (methods, nested functions, module-level code, lambdas),
whether the mean is over functions or weighted by size, how it is treated for files with a single
function, inclusive or exclusive comparison at exactly 4.0. UNCONFIRMED. It inherits the unpublished
cyclomatic counting rules of section 1, so it cannot match more closely than Complex Method does.

---------------------------------------------------------------------------------------------

## 9. Low Cohesion (module)

CONFIRMED: "Cohesion is calculated using the LCOM4 metric. Low cohesion means that the module/class
has multiple unrelated responsibilities, doing too many things and breaking the Single
Responsibility Principle." https://codescene.io/docs/guides/technical/code-health.html
Critical rule: "Low Cohesion, Deep Nested Logic, Bumpy Road, Brain/God Functions"
(https://codescene.io/docs/guides/pr-integration/integrate-into-ci-cd.html).
Threshold (OBSERVED from CodeScene PR bot text quoted in many repos, no public JSON key):
"This module has at least N different responsibilities amongst its M functions, threshold = 3."
Examples with N = 3 at M = 38, and N = 70 at M = 82, were reported in public PRs, so the smell fires
at LCOM4-style component count >= 3. Search-result evidence only, specific PRs not individually
re-opened: https://github.com/linagora/twake-calendar-side-service/pull/1635 and
https://github.com/Limen-Neural/brainstem-daemon/pull/76
Standard LCOM4 (background, not vendor-specific): functions are nodes, an edge joins two that share a
field or call each other, the value is the number of connected components.
Does NOT say: what links functions in a Python module (shared module-level names? shared class
attributes? calls?), whether it applies per class or per file, how decorators, dunder methods or
nested functions are treated, whether the "responsibilities" count is the raw component count (the
N = 70 of 82 example implies near-singleton components). The only evidence of which Python files fire
is user probes (a 600-line synthetic file of unrelated functions fired it). UNCONFIRMED.
It cannot be disabled by `@codescene(disable)` (file-level smell).

---------------------------------------------------------------------------------------------

## 10. Lines of Code in a Single File, and Lines of Declarations

CONFIRMED thresholds, Python: warning 600, alert 3000, critical alert 6000; most other languages
1000 / 5000 / 10000 (section 0). "Lines of Code: Large files receive lower code health."
https://codescene.io/docs/guides/technical/code-health.html
How lines are counted: NOT PUBLISHED. PR bot text says "lines of code" (OBSERVED: an issue reports
"CodeScene counted 828 lines of code in one file against a threshold of 600",
https://github.com/jainal09/envdrift/issues/1027, search-result evidence). Blank and comment
handling UNCONFIRMED.
"Lines of Declarations in a Single File": rule name present in the JSON; no description, no
threshold anywhere public. UNCONFIRMED.
Contradiction to be aware of (OBSERVED, user's probes in the existing archy doc): synthetic Python
files of 1,500 lines did not fire it while a real 1,003-line file did, so either lines are counted
differently (e.g. only function bodies or only some statement kinds) or other conditions gate it.
Not explained by any public source.

---------------------------------------------------------------------------------------------

## 11. Number of Functions in a Single Module

CONFIRMED: rule exists in the JSON, no tunable threshold. Treated as an advisory rule.
OBSERVED threshold in CodeScene PR bot text, many repos (TypeScript, Rust, Java, C): "This module has
N functions, threshold = 75" (e.g. a bot paraphrase "83 functions (threshold 75)":
https://github.com/ThePlenkov/bro/pull/1134; others in search results: border-ledger #95, harnx #2014,
esn-sabre #866, ourios #840). A C repo reports threshold 110
(https://github.com/empear-analytics/ImageMagick-uplift/pull/65), so the value is language
dependent.
Conflict: the user's synthetic Python probe fired it at about 333 functions, not 75. A Python value
is therefore UNCONFIRMED. Possible explanations (none sourced): language-specific threshold, or
function-size gating.
Does NOT say: whether it counts methods, nested functions, lambdas, test functions; the Python
value.

---------------------------------------------------------------------------------------------

## 12. Code Duplication / Duplicated Function Blocks

CONFIRMED (help center): "function_duplication_min_lines_of_code_for_check: minimum number of lines a
function must have to be considered for code duplication analysis. By default 10 lines of code."
"function_duplication_min_similarity_percentage: the minimum structural similarity percentage required
for two or more functions to be flagged as duplicates... default 75%, meaning functions will only be
considered duplicates if their structural similarity exceeds this percentage."
"Previously, CodeScene's code duplication analysis took file size into account... now evaluated
independently of file size."
https://helpcenter.codescene.com/articles/6840742-what-are-configurable-code-duplication-criteria-in-custom-code-health
Paper (Echoes of AI, co-authored by a CodeScene employee): "Code Duplication is a file-level smell" (a finding is reported per file;
https://arxiv.org/pdf/2507.00788 App. C), table: "Duplicated logic across functions in the file,
>= 10 lines, >= 75% similar".
Docs framing: "CodeScene detects duplicated logic that is actually changed together in predictable
patterns" (https://codescene.io/docs/guides/technical/code-health.html), which refers to the
history-based variant; the cs CLI on a single checkout cannot use change history, so the delta and
review path must use the structural variant.
Does NOT say: the similarity measure (AST edit distance? token sequence? normalised AST hash?), what
"structural" normalises (identifiers, literals), whether the similarity is symmetric, how lines are
counted for the 10 line minimum, whether cross-file duplicates are found (paper says within the
file). The existing archy probe (a 16-line duplicated pair did not fire) shows other conditions
exist. All UNCONFIRMED.

---------------------------------------------------------------------------------------------

## 13. Primitive Obsession and String Heavy Function Arguments

CONFIRMED definition: "Code that uses a high degree of built-in primitives such as integers,
strings, floats, often lacks a domain language that encapsulates the validation and semantics of
function arguments." https://codescene.io/docs/guides/technical/code-health.html
CONFIRMED threshold: `file_primitive_obsession_percentage_for_warning = 30` (Python), 40 for Go. The
paper arXiv 2610.33343 reads it as ">= 30% primitives". The unit is a share of a file's function
arguments (the JSON key says "file" and "percentage"; the existing archy note reads it the same way).
String Heavy Function Arguments: rule exists; no tunable threshold (paper marks it "-").
OBSERVED, 3rd party experiments, not vendor-confirmed: a minimum file size is needed (about 7
functions and 11 primitive typed arguments for Primitive Obsession; 7 functions and 12 arguments for
String Heavy), String Heavy fired at about 39 to 40 percent string arguments, and "arguments are
counted even though the message says functions"
(https://github.com/Fluch-IT-Consulting/rechnungsgenerator/issues/611 and /613;
https://github.com/yorukot/superfile/issues/974 quotes a String Heavy threshold of 39 and a
Primitive Obsession threshold of 40, which matches the Go JSON).
Does NOT say: the type list that counts as primitive in Python (annotations only? defaults? `Optional`
wrappers? `Path`?), how un-annotated parameters are handled (likely not primitive, UNCONFIRMED), the
minimum-count gates. The user's own probe that four small functions did not fire matches the
observed minimum-size gate, which is useful but 3rd party.

---------------------------------------------------------------------------------------------

## 14. Global Conditionals

Rule exists (JSON). Definition (paper arXiv 2610.33343 table): "Conditional logic at module scope,
outside any function"; threshold "-" (rule match with no tunable number).
https://arxiv.org/pdf/2610.33343 (Table E4)
Does NOT say: whether `if __name__ == "__main__":` is exempt (very relevant for Python), how many
module-level branches trigger it, whether loops count. UNCONFIRMED.

---------------------------------------------------------------------------------------------

## 15. Large Assertion Blocks and Duplicated Assertion Blocks (test code)

CONFIRMED thresholds: `unit_test_consecutive_asserts_for_large_block = 4` and
`unit_test_suite_number_of_large_assertion_blocks = 4` (Python; Clojure 6 for the first).
Definitions: "Blocks of large, consecutive assert statements indicate a missing abstraction" and
"Indicates a DRY violation as the same assertion block is copy-pasted across a test suite"
(https://codescene.io/docs/guides/technical/code-health.html).
OBSERVED PR bot wording: "Large Assertion Blocks (a test with 4 or more consecutive asserts)"
(https://github.com/jensholdgaard/ourios/pull/840).
The assertion analysis only runs when the test framework is recognised; the language page documents
this for C++ (Microsoft Unit Testing Framework, GoogleTest): "CodeScene will recognize the test
methods as well as analyze the assertion patterns" and "These findings are included in the Code
Health calculation" (https://codescene.io/docs/usage/language-support.html). Python frameworks are not
named there. UNCONFIRMED which Python frameworks (pytest `assert`, `unittest` `self.assert*`) are
recognised and how a test function is identified.
Duplicated Assertion Blocks: no numeric threshold published; how a "block" and "same" are defined
is UNCONFIRMED. The second JSON threshold name suggests a suite level count of large blocks (4) but
what it gates is UNCONFIRMED.
Other rule: "we do not differentiate between test code and application code" except these
test-specific smells (https://helpcenter.codescene.com/articles/6680495-how-does-codescene-approach-test-code-vs-application-code).

---------------------------------------------------------------------------------------------

## 16. The Code Health score

### 16.1 What is public (CONFIRMED)

- Scale: 1.0 to 10.0, "higher is better", computed per FILE ("Code Health is calculated at the file-level where each file is given a composite score of 1.0 to 10.0").
  https://github.com/codescene-oss/codehealth-mcp/blob/main/src/docs/code-health/how-it-works.md
- Inputs: "an aggregated metric based on 25+ factors scanned from the source code" at three levels
  (module, function, implementation).
  https://codescene.io/docs/guides/technical/code-health.html
  Python has 25 detected smells; "CodeScene combines the number and severity of detected smells into
  a file-level score from 1 to 10" (https://arxiv.org/html/2601.02200).
  "The presence of code smells is combined into a numeric value between 1 and 10"
  (https://arxiv.org/pdf/2408.10754).
- Model nature: "CodeScene then weights and scores the findings according to an extensive set of
  baseline data from real-world codebases to come up with the normalized code health metric."
  https://codescene.com/blog/measure-code-health-of-your-codebase
  Cut-offs "were decided by their internal team via a baseline library of hand-scored code examples"
  (Code Red paper, https://arxiv.org/pdf/2203.04374, Section 2.1). Tornhill: "we made sure to
  re-train our code health classification algorithm" after adding Bumpy Road
  (https://codescene.com/blog/bumpy-road-code-complexity-in-context/).
  => The mapping from smells to score is a calibrated/trained model. NO formula, weights or
  per-smell penalties are published anywhere I could find. Code Red states only that it is
  "a proprietary metric".
- Per-rule weights are user adjustable: weight 1.0 default, 0.5 "still implies a code health hit but
  only at 50% of the default impact", 0.0 disables, and disabled rules are removed from the
  calculation (https://codescene.io/docs/guides/technical/code-health.html and
  https://helpcenter.codescene.com/articles/0926097-how-to-customize-code-health-rules-with-codescenecode-health-rulesjson).
  This implies the score is a function of per-smell impacts that can be scaled by a rule weight, but
  it does not give the function.
- Not scored: files with no function ("CodeScene requires at least one method or function to compute
  a score") give N/A
  (https://helpcenter.codescene.com/articles/6650328-why-does-codescene-show-na-code-health-score-for-some).
  Matches archy's observed `null_score` files.
- Optimal score: "a Code Health 10.0 is optimized for both human and AI comprehension"; a score of
  10 means "free from code smells" (https://codescene.com/blog/code-health-a-prerequisite-for-successful-agent-deployment).

### 16.2 Category bands (the sources disagree; list all)

| source | healthy | warning | alert |
|---|---|---|---|
| Code Red paper 2022, Section 2.1 (https://arxiv.org/pdf/2203.04374) | cut-off 8.0 ("healthy" at or above 8.0) | between | cut-off 4.0 |
| Ghost Echoes 2024 (https://arxiv.org/pdf/2408.10754) and Code for Machines 2026 (https://arxiv.org/html/2601.02200) | >= 9 | 4 <= CH < 9 | < 4 |
| Vendor MCP docs (https://github.com/codescene-oss/codehealth-mcp/blob/main/src/docs/code-health/how-it-works.md) | Green 9 to 9.9; Optimal 10.0 | Yellow 4 to 8.9 | Red 1.0 to 3.9 |
| Vendor blog (https://codescene.com/blog/deterministic-code-health-gate-for-ai-agents) | "Healthy for humans >= 9.0", "AI-ready >= 9.5" | | |

The older 8.0 healthy cutoff is superseded by 9.0 in later vendor material. Use 9 and 4.
Reference points: industry average 5.15 and "top 5%" 9.1
(https://github.com/codescene-oss/codehealth-mcp/blob/main/docs/tools.md and src/business_case.rs);
the same repo ships cubic polynomials mapping Code Health to relative defect count and time-in-
development (src/regression/defects.json and time.json), originating from the Increasing, not
Diminishing paper (https://arxiv.org/pdf/2401.13407). Those are outcome regressions, NOT the score
formula; do not mistake them for it.

### 16.3 Aggregation (CONFIRMED)

- Project and component scores: weighted average of file scores, weight = lines of code of the file.
  Docs example: a.c 2.0 with 5000 LoC, b.c 10.0 with 100 LoC, c.c 10.0 with 10 LoC. Plain mean 7.33,
  weighted 2.18. Check: (2.0*5000 + 10*100 + 10*10) / 5110 = 11100/5110 = 2.172, i.e. 2.17 (docs print 2.18;
  tiny rounding difference or a slightly different weight, UNCONFIRMED which).
  https://codescene.io/docs/guides/technical/code-health.html (Advanced: How is the weighted average calculated?)
- KPIs: Hotspot Code Health (LoC-weighted average over the hotspot files), Average Code Health
  (LoC-weighted over all files), Worst Performer (lowest file score; range 1 to 10).
  https://helpcenter.codescene.com/articles/8038123-what-are-the-different-code-health-scores
- Team score: "typically an average of the Code Health scores for those touched files, weighted by the
  degree of involvement" https://helpcenter.codescene.com/articles/8829664-how-is-code-health-for-a-team-calculated
- File "declining": alerts only when the score falls by at least 0.1 ("the code health has to decline
  by at least 0.1"); "improved" likewise at least 0.1 over the last month.
  https://codescene.io/docs/guides/technical/code-health.html
- Delta / PR gate: vendor MCP wrapper judges each file by comparing `old-score` and `new-score`:
  new > old improved, new < old degraded, equal stable; a new file with only a new score is degraded
  in that wrapper; any degraded file fails the gate
  (https://github.com/codescene-oss/codehealth-mcp/blob/main/src/delta.rs). That is the MCP wrapper's
  rule over the `cs delta` JSON, not necessarily CodeScene's server-side rule. PR quality profiles
  (Bare Minimum: critical rules, no new tech debt, no hotspot decline; Clean Code Collective: also
  advisory rules and "fail for any file where the code health declines"):
  https://codescene.io/docs/guides/pr-integration/integrate-into-ci-cd.html
- Critical vs advisory split: critical = Low Cohesion, Deep Nested Logic, Bumpy Road, Brain/God
  Functions "etc."; advisory example: max function arguments
  (https://codescene.io/docs/guides/pr-integration/integrate-into-ci-cd.html and
  https://helpcenter.codescene.com/articles/0946337-how-does-codescene-handle-code-health-for-embedded-and-firmware).
  The full critical list is UNCONFIRMED.

### 16.4 What is NOT public

- The per-smell penalty, the combination function (additive? multiplicative? saturating?), how
  severity within a smell (e.g. CC 9 versus CC 40, the alert levels, bump count, nesting depth) maps
  to penalty, how file size modulates it (the duplication article says file size USED to matter and
  no longer does for duplication, which implies it mattered for others), and the 1.0 floor.
- Nothing in the Code Red paper gives a formula; the paper uses the score as an input only
  (Pearson r = -0.58 between Code Health and issue resolution time; Alert/Warning/Healthy categories).
  https://arxiv.org/pdf/2203.04374
- Therefore a Python reimplementation can match smell FLAGS from published thresholds, but any
  score formula must be fitted empirically to `cs review` output. This is exactly what the existing
  archy work did (Spearman -0.889 of smell count vs score).

---------------------------------------------------------------------------------------------

## 17. How CodeScene counts lines of code

- For the Code Health weighting and thresholds: NOT PUBLISHED. No page defines whether blank lines,
  comments or docstrings are excluded.
- For the hotspot complexity proxy: older docs say "We use the lines of code in each file as a proxy
  for complexity" (https://docs.enterprise.codescene.io/versions/2.4.0/guides/technical/hotspots.html;
  Tornhill, https://codescene.com/blog/software-revolution-part1/: "lines of code is both language
  neutral and intuitive").
- For the complexity-trend metric: indentation based, "with comments and blank lines stripped away",
  "tabs are translated to spaces"
  (https://codescene.io/docs/guides/technical/complexity-trends.html). That is a separate metric
  and not the Code Health LoC.
- Indirect OBSERVED evidence only: cs messages say "lines of code" and an archy probe matched a
  blank-and-comment-free count at the 70 line Large Method boundary (archy #1336).
- The Code for Machines paper filters its sample by SLOC, but that uses the authors' own counter, not cs.

---------------------------------------------------------------------------------------------

## 18. Hotspots: how churn combines with code health

CONFIRMED (docs): Hotspots are "the code with the highest development activity". Historically:
"These Hotspots are calculated from two different data sources: We use the lines of code in each file
as a proxy for complexity. We use the change frequency of each file as a proxy for the effort you've
spent on that code. By default, CodeScene uses the commit frequency of each file as the Hotspot
criteria." Alternative: "Relative Code Churn... calculates the amount of change in each file in terms
of Lines of Code... weighted against the total size of the code in each file."
https://docs.enterprise.codescene.io/versions/2.4.0/guides/technical/hotspots.html and
https://codescene.com/blog/software-revolution-part1/ (change frequency = "the number of commits as
recorded in the version-control data").
Current docs: hotspot relevance is "calculated from the development activity in the code"; severity is
Code Health ("The lower the code health, the more red"); "CodeScene starts by identifying files with
high change frequency and low Code Health. Then CodeScene factors in other aspects" (change coupling,
number of developers, coordination bottleneck) and ranks refactoring targets with "algorithms that look
at deeper change patterns". Hotspots are computed at file, architectural component, and function level
(X-Ray). https://codescene.io/docs/guides/technical/hotspots.html and
https://codescene.io/docs/terminology/codescene-terminology.html
Blog: "mine the change frequency, number of commits, of each piece of code and use that as a proxy for
developer impact"; low code health with low change frequency is "technical debt but also with low
interest" (https://codescene.com/blog/prioritize-technical-debt-by-impact/).
Hotspot Code Health KPI: LoC-weighted average of file Code Health over hotspot files; the hotspot
cut-off is a "hotspot cut-off" that changes if unscored files are filtered out
(https://codescene.io/docs/guides/technical/code-health.html).
Does NOT say: the numeric hotspot cut-off, the time window default (older docs say configurable),
whether churn is normalised per file or ranked relative to the rest of the repository, the weights of
the "other aspects" in the refactoring target priority. UNCONFIRMED. A simple faithful model of the
public description is: rank files by commit count in a window, call the top slice hotspots, colour by
Code Health; a product (churn x (10 - health)) is NOT stated anywhere.

---------------------------------------------------------------------------------------------

## 19. Directives, suppression and rule weights (reimplementation-relevant behaviour)

CONFIRMED: `// @codescene(disable:"Complex Method")` (comment directive; works only for FUNCTION level
smells, applies to the next function, exact name match, unknown names ignored, a non-blocking warning
is shown); `disable-all`; file-level smells cannot be disabled by directive.
`.codescene/code-health-rules.json`: `rule_sets` with `matching_content_path` glob, first matching rule
set wins and rule sets do not merge; `rules` (name, weight) and `thresholds` (name, value).
https://codescene.io/docs/guides/technical/code-health.html and
https://helpcenter.codescene.com/articles/0926097-how-to-customize-code-health-rules-with-codescenecode-health-rulesjson
CLI: `cs rules-config list-thresholds --language <name> --format json` lists defaults;
`cs review` prints JSON, `cs check` lint style, `cs delta` branch comparison
(https://codescene.io/docs/cli/command-reference.html).

---------------------------------------------------------------------------------------------

## 20. Gaps summary (what only experiments on `cs` can settle)

1. Exact cyclomatic counting for Python (raise yes, ternary no, case no is only 3rd party observed).
2. Line counting (blank, comment, docstring) for Large Method, file LoC, duplication minimum size.
3. Bump definition: which constructs nest, depth baseline, merging of adjacent chunks.
4. Brain Method internals (centrality and the three sub-thresholds).
5. Low Cohesion graph edges for Python; Number of Functions threshold for Python.
6. Duplication similarity measure.
7. Primitive Obsession type set and minimum-size gates; String Heavy threshold and gates.
8. Global Conditionals exemptions (`__main__` guard).
9. The score function (fit empirically).
10. `self`/`cls` and default/`*args` handling for argument counts.

---------------------------------------------------------------------------------------------

## Source index (all fetched during this research)

Vendor docs and repos
- https://codescene.io/docs/guides/technical/code-health.html (also mirrored at https://docs.enterprise.codescene.io/latest/guides/technical/code-health.html and /versions/7.1.1/)
- https://codescene.io/docs/guides/technical/hotspots.html, /code-churn.html, /complexity-trends.html, /xray.html
- https://codescene.io/docs/guides/pr-integration/integrate-into-ci-cd.html
- https://codescene.io/docs/terminology/codescene-terminology.html, /usage/language-support.html, /cli/command-reference.html
- https://helpcenter.codescene.com/articles/ (6084507, 9204152, 8038123, 8829664, 7786291, 6840742, 6650328, 6680495, 0926097, 0946337)
- https://codescene.com/hubfs/Technical%20Support%20Data/default-rules.zip
- https://github.com/codescene-oss/codehealth-mcp (src/docs/code-health/how-it-works.md, src/delta.rs, src/business_case.rs, src/regression/*.json, docs/tools.md)
- Blog: https://codescene.com/blog/bumpy-road-code-complexity-in-context/, /measure-code-health-of-your-codebase, /deterministic-code-health-gate-for-ai-agents, /software-revolution-part1/, /prioritize-technical-debt-by-impact/, /code-health-a-prerequisite-for-successful-agent-deployment
- `cs docs code-health-rules` (local CLI v1.0.58 text, points to the code-health docs page above)

Papers (Tornhill, Borg and co-authors)
- Code Red, https://arxiv.org/pdf/2203.04374
- Increasing, not Diminishing, https://arxiv.org/pdf/2401.13407
- Ghost Echoes Revealed, https://arxiv.org/pdf/2408.10754
- Echoes of AI (Appendix C smell descriptions), https://arxiv.org/pdf/2507.00788
- Code for Machines, https://arxiv.org/html/2601.02200
- From Cosmetic to Structural (Table E4 default thresholds), https://arxiv.org/pdf/2610.33343

Third-party observations (not vendor)
- https://github.com/leynos/whitaker/blob/main/docs/rfcs/rfc-0013-bumpy-road-semantic-alignment.md
- https://github.com/hslee16/Archy/issues/1336, /927, /1338, /1339 (the user's own repo)
- PR bot output in public repos: linagora/twake-calendar-side-service #1635, Limen-Neural/brainstem-daemon #76, ThePlenkov/bro #1134, jensholdgaard/ourios #840, chris-yyau/busdriver #1352, empear-analytics/ImageMagick-uplift #65, Fluch-IT-Consulting/rechnungsgenerator #611 #613, yorukot/superfile #974, jainal09/envdrift #1027.

Not found: any public CodeScene page that defines the per-smell algorithms; any patent; any
published score formula; the older "codescene.io/docs/guides/technical/code-smells.html" page (404).
Pages that returned 403 to a plain fetch: docs.enterprise.codescene.io/versions/latest/... (use
/latest/ or codescene.io/docs instead).

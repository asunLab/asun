# Canonical-encoding harness

Encodes the same logical values with asun-rs, asun-go, asun-zig and asun-js in
all four text modes (`plain` = `encode`, `typed` = `encodeTyped`/`encode_typed`,
`pretty`, `pretty-typed`). Every output is compared byte for byte with the
canonical form defined in [`CANONICAL.md`](CANONICAL.md) (rules C1–C13), and
checked against `../GRAMMAR.abnf` v1.7. The expected bytes come from
`oracle.py`, an independent reference encoder written from CANONICAL.md. No
implementation is the reference.

```bash
python3 conformance/canonical/run.py              # generate, build, run, compare, validate
python3 conformance/canonical/run.py --no-build   # reuse built programs (~3 s)
python3 conformance/canonical/run.py --only zig     # one language, isolated (safe in parallel)
python3 conformance/canonical/run.py --only zig --no-build --rule C9 --no-matrix
python3 conformance/canonical/run.py --case 'map\.' --details all
python3 conformance/canonical/oracle.py --show --case '^rec\.'   # expectations only
python3 conformance/canonical/gen.py --check      # validate cases.json only
python3 conformance/canonical/check_semantics.py '{v,kids@[]}:(1,[(2,[])])'
```

Needs cargo, go, zig 0.17.1 and node on PATH. `run.py` runs `npm run build` in
`asun-js` (skip with `--no-js-build`). A clean build takes about 25 s (Zig is
the slowest); later runs reuse the caches.

The ABNF check needs a Python with the `abnf` package (`pip install abnf`, the
same dependency as `../runners/abnf/check.py`). `run.py` uses the current
interpreter if it has it, else `--abnf-python PATH`, `$ASUN_ABNF_PYTHON`, or
`/tmp/abnf-venv/bin/python`. Without one it prints a note and skips only that
check.

`check.py`'s parser recurses once per nesting level. In-process, under the
default stack and recursion limit, `accepts()` wrongly rejects documents
deeper than about 100, so the harness runs it in worker processes, each with a
thread that has a 512 MB stack and `sys.setrecursionlimit(1_000_000)`.

The depth-128 pretty documents are about 80 KB and take seconds each, so the
checks run in up to 8 parallel workers, and the results are cached in
`abnf-cache.json` next to the reports (`out/` or `out/LANG/`). The cache is
keyed by a hash of each document, dropped when `GRAMMAR.abnf` or `check.py`
change, and replaced atomically. A cold check takes about 35 s; a warm one
takes under a second.

`gen.py`, `oracle.py`, `run.py` and `check_semantics.py` also run in such a
thread (`gen.run_deep`). The Rust program sets `#![recursion_limit = "1024"]`
for the 129-deep types.

## One language at a time (`--only`)

`--only LANG` generates, builds, runs and reports only that language, and
never touches another language's files:

| What | Where |
| ---- | ----- |
| generated sources, build artifacts | `gen/LANG/`: `gen/rust/target/` (`--target-dir`, overrides `$CARGO_TARGET_DIR`), `gen/zig/.zig-cache/` + `gen/zig/zig-out/` (`--cache-dir`, `--prefix`), `gen/go/asun-canonical-go`, `gen/js/main.mjs` |
| program output | `out/LANG/output.jsonl` |
| expectations, reports, ABNF cache | `out/LANG/expected.jsonl`, `out/LANG/report.json`, `out/LANG/by_rule.json`, `out/LANG/abnf-cache.json` |

The matrix, summary, oracle self-check and exit status cover only LANG.
`npm run build` in `asun-js` runs only for `--only js`. The shared caches
(Cargo registry, Go build cache, Zig global cache) handle concurrent use, so
one `--only` run per language can run at the same time as the others. Two
runs for the same language, or a run without `--only` (which writes every
`gen/<lang>/` and `out/<lang>/`), must not overlap with them.

Without `--only`, `run.py` covers the languages in `--lang` (default all).
Program output still goes to `out/<lang>/output.jsonl`, and the combined
`expected.jsonl`, `report.json` and `by_rule.json` go to `out/`.

## Layout

| Path                  | Purpose |
| --------------------- | ------- |
| `CANONICAL.md`        | The canonical text encoding (C1–C13). |
| `cases.json`          | Language-neutral cases (hand-edited): 400 cases, 211 written out and 189 expanded from templates. |
| `oracle.py`           | Reference encoder: CANONICAL.md applied to `cases.json`; writes `out/expected.jsonl`. |
| `gen.py`              | Writes `gen/{rust,go,zig,js}/` from `cases.json`. |
| `run.py`              | Builds and runs the programs, writes `out/<lang>/output.jsonl` and the expectations and reports, prints the matrix and the per-rule summary. |
| `check_semantics.py`  | v1.7 checks: ABNF bridge plus a binding-guided parser for S1, S3–S8, S10–S13 and a round-trip comparison with the case value. |
| `gen/`                | Generated sources (regenerated on every run; do not edit). |
| `out/`                | Run output. |

Build artifacts and `out/` are ignored by `../.gitignore`. The repository root
ignores dotfiles, so this directory has no `.gitignore` of its own.

Each generated program prints one JSON line per case and mode:
`{"case","mode","asun"}`, or `{"case","mode","error"}` when the encoder fails.

## The oracle

`oracle.py` has two profiles:

* `static` (Rust, Go, Zig): bindings come from the declared types (C7 static,
  C8 for recursive types). A `dyn<T>` slot (Go `any`, Zig `std.json.Value`) is
  encoded from its value (C7 dynamic), and floats stay floats there.
* `js`: the whole value is dynamic (C7 dynamic) and follows JS number rules
  (C3):
  * A safe integer (`Number.isSafeInteger`, not `-0`) or a bigint is an
    integer, and is never written with `.0`, even under an inferred `@float`.
  * Every other number is a float: non-integral, `-0`, or integral beyond
    ±(2^53−1), such as `1e16` and `1e21`.
  * Struct fields come in JS property order: array-index keys such as `"65"`
    come first, ascending.

  So JS gets its own expectation wherever the rules say it legitimately
  differs (integral floats, null or empty fields with no type). No skip is
  needed for that.

An expectation is the canonical text or an encode error with a category and
a rule:

* `top-level-map` (C9);
* `non-finite` (C3);
* `s8-no-binding` (C10 top-level arrays, C11 enum payloads and tuple
  elements);
* `invalid-shape` (C7);
* `mixed-column` (C7): a dynamic column (an object field, S12) whose
  non-null values mix kinds, across rows, array elements and map values.
  Integers and floats (and JS bigints) are one kind. Array elements and map
  values themselves may mix;
* `mixed-keys` (C9): a dynamic map whose keys mix integers and strings
  (S11);
* `depth-limit` (C13): the oracle measures every compact output, and more
  than 128 brackets open at once is this error.

Any error message from a language counts as the expected error. The
`depth.*` / `dyn.depth.*` cases sit exactly at 128 (ok) and 129 (error):

* lists of 128 / 129 records;
* rows of 127- / 128-deep lists;
* 64-level trees (each level opens `{` and `[`), alone and in rows;
* `vec<...>` nested 128 / 129 deep, at the top and in a field;
* the same with dynamic values (Go `any`, Zig `std.json.Value`, JS).

An expectation can be marked `unresolved` when CANONICAL.md does not decide
it. It is shown as `u` and not counted. No current rule produces one.

`run.py` runs the ABNF and semantic checks on the oracle's own outputs too.
It also checks that `expect: "error"` in `cases.json` agrees with the oracle.
Any problem is reported under "Oracle self-check" and fails the run.

## cases.json

* `types`: named structs, each an ordered list of `[field name, type]`.
  Field names may be anything a language can express: Rust uses
  `#[asun(rename)]`, Go uses `asun:"..."` tags, Zig uses `@"..."` fields.
* `enums`: variants `{"name"}` (unit), `{"name","newtype":T}`,
  `{"name","tuple":[T..]}`, `{"name","fields":[[n,T]..]}`. Only Rust and Zig
  have them. An enum with only unit variants writes the bare name; one with
  a data variant writes every variant as an array, `[Unit]` included (C11).
* Type expressions:
  * `i64 u64 i32 f64 f32 bool str unit`, `opt<T>`, `vec<T>`.
  * `box<T>`: pointer indirection (Rust `Box`, Go `*T`, Zig `*const T`).
  * `dyn<T>`: a dynamically typed slot (Go `any`, Zig `std.json.Value`, JS
    plain value; Rust has none).
  * `map<str|i64,V>`: Rust `BTreeMap`, Go `map`, Zig `std.array_hash_map`
    (insertion order), JS `Map`.
  * `hmap<str|i64,V>`: Rust `HashMap`, Go `map`, Zig
    `std.StringHashMapUnmanaged` / `std.AutoHashMapUnmanaged`, JS `Map`.
  * `map<any,V>`: string and integer keys mixed (JS only): an encode error
    (C9 `mixed-keys`).
  * `json`: any JSON value, encoded dynamically. Objects can have different
    field sets per value. Go uses `any` (objects become anonymous structs),
    Zig `std.json.Value`, JS a plain value; Rust has none. The `dyn.map.*`
    cases use it to check that dynamic merging follows the written
    (sorted-key) order of map values (C7, C9), the `dyn.column.*` cases that
    a column mixing kinds is an encode error while array elements and map
    values may mix (C7).
  * `tuple<A,B,..>`, and struct/enum names.
* Values are JSON, read according to the type:
  * Integers are JSON numbers or decimal strings (`"18446744073709551615"`),
    for values JSON doubles cannot hold.
  * `f64` / `f32` take a number, or `"nan"`, `"inf"` or `"-inf"`. An `f32`
    value is rounded to f32 when the case is loaded.
  * `opt` none and `unit` are `null`.
  * A map is a list of `[key, value]` pairs in insertion order.
  * An enum is `"Variant"` or `{"Variant": payload}`.
  * Integers beyond ±2^53 become `BigInt` in JS.
* `samples` + `templates`: each template is expanded once per sample, with
  `"$v"` in its value replaced by the sample. This gives the string-quoting
  cases (field value, top-level value, map key) and the long-string cases.
* Optional case keys:
  * `cat`: category.
  * `note`: free text.
  * `expect: "error"`: CANONICAL.md requires an encode error. It must agree
    with the oracle.
  * `only: [langs]` + `reason`: the other languages cannot express the case
    and are not generated.
  * `skip: [{lang, reason, modes?, generate?}]`:
    * With `generate: false`, the language cannot express the case and is
      not generated.
    * Otherwise the language runs and its output is shown, but a difference
      from the oracle (and any v1.7 violation) in `modes` is tolerated.
      `modes` is a list, or `"all"` (default), `"typed"` (typed +
      pretty-typed), or `"untyped"`.
    * No case uses this form now. Model a legitimate language difference in
      the oracle instead.

## Reading the output

The matrix has one row per case and four columns of `R G Z J`, one column per
mode. Each cell compares the language with its oracle expectation:

| Symbol | Meaning |
| ------ | ------- |
| `=`    | the expected bytes |
| `~`    | differs only in layout (whitespace) |
| `x`    | differs in content |
| `E`    | encode error, as expected |
| `!`    | error where output is expected, or output where an error is |
| `u`    | differs from an `unresolved` expectation (not counted) |
| `s`    | differs, tolerated by a skip |
| `-`    | not generated |
| `?`    | output missing |
| `*` (suffix) | the output violates v1.7 (ABNF or a semantic rule) |

Below the matrix, each failing (case, mode) shows the expectation(s) and the
distinct outputs, with the languages that produced them. Under each output are
the CANONICAL.md rules it breaks (from a structural diff) and its v1.7
findings.

The summary has a table of mismatches per language and rule (cases /
(case, mode) pairs) and one example per language and rule. `--rule C4`
limits the details to one rule, and `--lang` to some languages.
`out/by_rule.json` lists every failing (case, mode) per language and rule.

How a difference is assigned to a rule:

* Layout is checked first. For compact modes, any whitespace is C1. For
  pretty modes, the output must equal C12 `pretty_format` of its own
  content, otherwise C12.
* Content is compared next, by a structural diff of the two documents with
  layout removed:
  * top-level form: C10 (C11 for enums, tuples and unit);
  * field-name spelling or order: C6;
  * scalar hints, key types or structural bindings: C7 (C8 in recursive
    types);
  * number spelling: C2 / C3;
  * quoting: C4;
  * escapes inside a quoted string: C5;
  * map entry order: C9;
  * shape changes in data: C10, C8 in recursive types, C11 for enums and
    tuples.
* `check_semantics.py` also reports `DEPTH` for any output deeper than 128
  (C13).
* An unexpected error, or missing error, is assigned by the expected error's
  rule. When an error was not expected, it goes by the case category.

`run.py` exits with status 0 only when no output differs from the oracle
(apart from `u` and `s`), no output violates v1.7, and the oracle is clean. It
exits with 2 when a build fails.

## Adding a case

Add an entry to `cases` (or a sample to `samples.strings`). Run
`python3 gen.py --check`, then `python3 oracle.py --show --case NAME` to see
the expectation, then `python3 run.py`. If a language cannot express the case,
add `only` or a `skip` with `generate: false` and say why in `reason`.

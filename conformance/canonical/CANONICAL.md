# ASUN canonical text encoding (grammar v1.7)

`GRAMMAR.abnf` (v1.7) defines what a decoder must accept. Many documents are
valid for the same value; this file fixes the single form every encoder
(`asun-rs`, `asun-go`, `asun-js`, `asun-zig`) must produce, so that the same
value encodes to the same bytes in every language. Where 1.7 mandates a form,
that form is used; where it allows several, the most compact valid one is
chosen. `run.py` checks every implementation against these rules.

Terms: *plain* = `encode`, *typed* = `encodeTyped`, *pretty* =
`encodePretty` / `encodePrettyTyped` (C12).

## C1. Layout

Plain and typed output contain no whitespace, comments or newlines outside
string content, and no trailing newline. Pretty layout is C12.

## C2. Integers

Decimal, `-` for negatives, no `+`, no leading zeros: `0`, `-5`,
`18446744073709551615`.

## C3. Floats

- Digits: the shortest decimal that round-trips to the same value **at the
  value's own precision** (an `f32` uses the shortest digits that round-trip
  as `f32`: `1.5e-7`, not `1.500000053056283e-7`). When several shortest
  decimals round-trip, take the one nearest the exact value, then the one
  with an even last digit.
- The thresholds below are judged on that shortest decimal.
- `1e-5 <= |x| < 1e16`: plain decimal; an integral value gets `.0`
  (`2.0`, `100.0`, `0.1`, `123456789.125`).
- Otherwise exponent form `D[.DDD]e[-]N`: no `+`, no leading zeros in the
  exponent, mantissa `.0` omitted (`1e16`, `1e21`, `1.5e300`, `1e-6`,
  `5e-324`, `1.7976931348623157e308`).
- Zero is `0.0`; negative zero is `-0.0`.
- NaN and ±Infinity are an encode error (S4).
- JS has one number type: a number for which `Number.isSafeInteger` holds
  (and that is not `-0`) is an integer (C2); every other number (non-integral,
  `-0`, or integral beyond ±(2^53−1)) is a float and follows these rules
  (`1e21`, `-0.0`). `bigint` is an integer (C2). JS never adds `.0` to a
  safe integer, in any mode.

## C4. Strings

A string is written plain (unquoted) unless any of these holds, in which case
it is a quoted string (C5):

1. it is empty;
2. it starts or ends with SP or HTAB;
3. it contains `,` `(` `)` `[` `]` `{` `}` `"` `\`, any U+0000–U+001F, or
   the sequence `/*`;
4. it is exactly `_`, `true` or `false` (S7);
5. it matches `<number>` exactly (S7). `007`, `+1`, `.5`, `5.`, `1e`, `-`
   and `- 5` do not match and stay plain, as do `TRUE` and `null` (not
   keywords);
6. it starts with U+FEFF.

Map keys (C9) use the same rule plus: a key containing `:` is quoted. The rule
does not depend on the key type or the mode.

## C5. Escapes

Inside a quoted string: `\"`, `\\`, `\b` `\f` `\n` `\r` `\t`; every other
U+0000–U+001F as `\u00xx` (lowercase hex). Everything else is written raw,
including `/`, DEL, C1 controls, U+2028/U+2029 and all non-ASCII.

## C6. Field names

Bare when the name matches `[A-Za-z0-9_]+` (ASCII), including `65`, `007`,
`true`, `null`, `_`. Otherwise a quoted string (C5). Fields appear in
declaration order.

## C7. Schema bindings

- A field with an empty binding is written as the bare name (no `@`).
- Plain mode carries no scalar hints and no map key types. Typed mode adds
  `@int` (all integer types), `@float` (all float types), `@str` (strings,
  chars), `@bool`, and the map key type `str` / `int`.
- Structural bindings are always written (S8):
  - struct `T` → `@{f1,f2,...}` with each field's binding;
  - sequence of `U` → `@[B(U)]` (plain `Vec<i64>` → `@[]`, typed `@[int]`;
    `Vec<Vec<i64>>` → `@[[]]` / `@[[int]]`; `Vec<T>` → `@[{...}]`);
  - map `K → V` → plain `@[:B(V)]`, typed `@[str:B(V)]` / `@[int:B(V)]`
    (`@[:]`, `@[str:int]`, `@[:{x,y}]`);
  - optional `U` → the binding of `U`.
- Static types: the binding comes from the type, so a null, empty or absent
  value still gets the full binding (`lead@{id,title}`, typed
  `flags@[bool]`), except at recursive positions (C8).
- Dynamic values (JS values, Go `any` — even when it holds a typed struct —,
  Zig `std.json.Value`): the binding is derived from the values at that
  position across the whole document (all rows / elements):
  - objects merge field-wise: the field list is the union in first-seen
    order — the order in which the values appear in the written document,
    so map values are visited in sorted key order (C9) — and an object
    missing a field writes `_` in that slot;
  - nulls add nothing; an empty container contributes only its kind
    (`@[]`, `@[:]`, `@{}`);
  - a scalar hint is written (typed mode) only when every non-null value at
    that position has the same scalar kind, where integers and floats
    together count as float (`@float` accepts integers, S3); at an
    array-element or map-value position, scalars of different kinds get no
    hint;
  - a column (an object field, S12) must hold one kind of non-null value:
    number (integers and floats, JS `bigint` included), string, boolean,
    object, array or map. A column mixing kinds is an encode error
    (`mixed-column`), e.g. `[{zip:90210},{zip:"007"}]` or
    `[{v:1},{v:[1]}]`. Array elements and map values are not columns:
    `[1,"a",true]` is fine;
  - a dynamic map whose keys mix integers and strings is an encode error
    (`mixed-keys`, S11);
  - values of incompatible shapes at one position (object vs scalar, map vs
    array, array vs scalar, ...) are an encode error.
- "Is or contains" in C10/C11 is judged from the type for static types and
  from the value for dynamic values.

## C8. Recursive types

Binding derivation tracks the struct types currently being expanded on the
path from the root. A struct type that is already being expanded (an
ancestor) is expanded again **only if at least one non-null value of it
exists at that path in the document** (across all rows / elements);
otherwise it contributes an empty binding, and the containers around it
follow C7 (`Vec<Node>` → `@[]`, `Option<Node>` → no binding,
`Map<K,Node>` → `@[:]` / `@[str:]`). Non-recursive parts stay type-derived.

    Node{v:int, kids:Vec<Node>}, value 1[2[3], 4]
      plain  {v,kids@[{v,kids@[{v,kids@[]}]}]}:(1,[(2,[(3,[])]),(4,[])])
      typed  {v@int,kids@[{v@int,kids@[{v@int,kids@[]}]}]}:(...)
    List{v:int, next:Option<Box<List>>}, value 1→2→3
      plain  {v,next@{v,next@{v,next}}}:(1,(2,(3,_)))

Encoders that cache per-type schemas keep doing so for non-recursive types;
recursive types need a pass over the value before the header is written.

## C9. Maps

- Written `[k:v,...]`; the empty map is `[]`; a null map is `_`.
- Keys are sorted: integer keys numerically ascending; string keys by Unicode
  code point (= UTF-8 byte order; JS must not use UTF-16 order). A map
  mixing integer and string keys is an encode error (S11).
- Integer keys must be integers representable by the language's integer
  types (JS: a safe-integer `number` or a `bigint`); two keys that write the
  same text (JS `1` and `1n`) are a duplicate: encode error (S11).
- A map is never a top-level value: encode error.

## C10. Top-level forms

- struct (or a non-null optional struct) → `{schema}:(slots)`;
- sequence of structs (no null element) → `[{schema}]:(row),(row),...`,
  schema from the element type (or merged across rows for dynamic values);
  an empty sequence → `[]`;
- dynamic sequence whose elements are all non-null objects → rows, as above;
- other sequences → `[e,e,...]` — but if an element is or contains a tuple or
  a map anywhere (e.g. `Vec<Option<T>>`, `Vec<Vec<T>>`, `Vec<Map>`), it is an
  encode error: a plain array has no place for the binding S8 requires;
- scalar → its token; null → `_`;
- map → error (C9).

## C11. Enums and tuples (Rust, Zig)

- An enum whose variants are all unit variants → the variant name as a
  string (C4): `Active`.
- An enum with at least one variant that carries data → every variant as an
  array: `[Name]` for a unit variant, `[Name,p1,p2,...]` otherwise;
  struct-variant fields are flattened in declaration order. The form is
  chosen from the type, not the value, so a column of one enum type never
  mixes strings and arrays (S12).
- Decoders accept a unit variant in either form (`Unit` or `[Unit]`); S12
  still rejects a column that mixes them.
- Tuples and tuple structs → `[a,b,...]`. A tuple field's binding is `@[]`;
  an enum field has no binding; a sequence of enums is `@[]`.
- An enum payload or tuple element that is or contains a tuple (struct) or a
  map is an encode error (S8: a heterogeneous array has no binding form).
- Rust unit struct (`struct U;`) and `()` → `_` with no binding; a
  zero-field struct (`struct E {}`, Zig/Go `struct{}`) → `()` with `@{}`.

## C12. Pretty layout

The pretty encoders reflow the compact (C1) output; the reflow is a pure
function of those bytes (`pretty_format`), identical in every language. It is
the algorithm of `asun-rs/src/pretty.rs` with two rules fixed:

- inside an inline (single-line) group every separating `,` is followed by
  one space at every nesting depth: `{name, addr@{city, zip}, tags@[]}:(Ann,
  (NYC, 10001), [a, b])`, `[a:1, b:2]`;
- the output never ends with a newline (for every top-level form, including
  a rows document with zero rows: `[{a}]:` stays `[{a}]:`).

Line widths are measured in UTF-8 bytes. A top-level plain array or scalar
is copied verbatim (as asun-rs does). JS object fields follow JS property
order (integer-like keys first), which is the only order JS can observe.

Quoted strings and their content are never altered.

## C13. Nesting limit

The rule is GRAMMAR.abnf S14; this section restates it for encoders.

- The depth of a document is the largest number of brackets `(` `[` `{`
  open at the same time, ignoring brackets inside quoted strings and
  comments. Schema and data are measured by the same rule (they are
  lexically separate, so a list of n nested records has schema depth n and
  data depth n; the rows form adds one for the outer `[`).
- Encoders: when the output would exceed depth **128**, encoding fails
  (`depth-limit`). Pretty output has the same depth as compact output.
- Decoders: a document of depth ≤ 128 MUST be accepted (as far as other
  rules allow) and a document of depth > 128 MUST be rejected, for every
  target type and for skipped values alike (S14).
- So every document one implementation encodes decodes in every other one.

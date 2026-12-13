# ASUN Format Specification v1.7

> **ASUN** = Array-Schema Unified Notation  
> _"The efficiency of arrays, the structure of objects."_

ASUN is a serialization format designed for large-scale data transmission and LLM (Large Language Model) interactions. By **separating schema from data**, it eliminates the repetitive key redundancy found in JSON and introduces a Markdown-inspired, row-oriented syntax that minimizes token consumption while maintaining excellent human readability.

> **Normative sources.** The syntax and the semantic rules S1–S14 are defined by [`conformance/GRAMMAR.abnf`](../conformance/GRAMMAR.abnf); the canonical encoder output (rules C1–C13) by [`conformance/canonical/CANONICAL.md`](../conformance/canonical/CANONICAL.md). This document explains them with examples. Where the two disagree, `GRAMMAR.abnf` and `CANONICAL.md` win.

---

## 1. Design Philosophy

- **Schema/Data Separation**: Structure is declared once; the data section carries only values.
- **Row-Oriented**: Supports multi-line format to enhance vertical visual flow, making it easy to read and stream.
- **Structural Harmony**: Uses `{}` to define the skeleton (Schema) and `()` to carry the body (Data) — symbols with clearly distinct semantics.
- **Token Optimization**: Compared to JSON, reduces token consumption by 30–70% in list scenarios.
- **Extreme Parse Performance**: Zero key-hashing and schema-driven parsing deliver deserialization speeds far exceeding JSON.

---

## 1.1 Why ASUN?

### JSON vs ASUN

```json
// JSON: 100 tokens
{
  "users": [
    { "id": 1, "name": "Alice", "active": true },
    { "id": 2, "name": "Bob", "active": false }
  ]
}
```

```asun
/* ASUN: ~35 tokens (65% token saving) */
[{id@int, name@str, active@bool}]:
  (1, Alice, true),
  (2, Bob, false)
```

| Aspect               | JSON            | ASUN              |
| -------------------- | --------------- | ----------------- |
| **Token Efficiency** | 100%            | 30–70% ✓          |
| **Key Repetition**   | Every row       | Declared once ✓   |
| **Human Readable**   | High            | High ✓            |
| **Learning Curve**   | Zero            | Low               |
| **Nesting**          | Arbitrary depth | Clear & bounded ✓ |
| **Streaming**        | Line-by-line    | Native support ✓  |

---

## 1.2 Extreme Parse Performance

Beyond token savings in LLM scenarios, ASUN also dramatically outperforms JSON in traditional serialization/deserialization (serde) use cases — behaving much more like CSV or Protobuf:

1. **Zero Key-Hashing**:
   - **JSON**: When parsing an array of objects, every key in every row must be read, hashed, and matched against the target struct. 1,000 rows means 1,000 repeated hash lookups.
   - **ASUN**: The parser first parses the schema to build a positional index (e.g., `0 → id`, `1 → name`). When parsing data rows, values are assigned via array index in O(1) — zero hash computation or string matching throughout.

2. **Schema-Driven Parsing**:
   - **JSON**: The parser must dynamically infer the type of each value by peeking at the next character (`"`, `t`, `f`, `[`, `{`, digit), causing frequent CPU branch mispredictions.
   - **ASUN**: The schema provides structural information (e.g., `{id, name, active}`), so the parser reads each field value in a fixed, known order without dynamic type inference. In a serde framework the target struct's type is already known at compile time, and the parser calls `parse_int()` etc. directly. In schema text, `@` is the binding marker between a field and its following schema/type description: scalar hints like `{id@int}` are optional, while structural bindings such as `@{}`, `@[]` and `@[K:V]` describe the shape of complex fields and are always written by encoders (§3.2).

3. **Low Memory Footprint**:
   - JSON builds a dynamic DOM tree that allocates memory for every key string in every object. ASUN data rows are essentially a flat tuple array — all rows share a single schema reference, keeping memory overhead minimal.

---

## 1.3 Core Architecture Philosophy

ASUN's design goes beyond just saving tokens; its deep architectural philosophy dictates its extreme performance and precise semantics:

1. **Physical Isolation via `Header : Body`**
   - ASUN uses `:` to strictly divide the text into Schema (Blueprint) and Data (Body).
   - This physical isolation allows the parser to split the payload in **O(1)** time. The front-end parser can parse the Schema independently, pre-allocate structural memory, and then engage in high-speed or multi-threaded streaming of massive Data rows, completely discarding JSON's inefficient paradigm of continuously inferring object boundaries while parsing data.

2. **Tuple Semantics `()` vs Object Semantics `{}`**
   - In ASUN, Schema uses `{}` to define the blueprint — an ordered list of field names, where position *i* names the *i*-th value — but crucially, **data bodies are strictly wrapped in `()`**.
   - `()` represents a **Tuple** in programming languages — a strictly ordered, keyless, position-bound data structure. It sends a strong signal to humans and AI: data must perfectly align with the schema positions and cannot be shuffled like in JSON. This architectural "harmony of shapes" visually isolates structural definitions from pure data with extreme sharpness, drastically reducing structure-related parsing errors.

3. **Native Immunity to Key Collisions**
   - JSON syntax allows ambiguous key duplications (e.g., `{"age": 30, "age": 40}`), often leading to the latter covering the former.
   - By confining keys exclusively to the Schema header, ASUN data regions consist solely of compact values (`(30), (40)`), completely insulating the format from key collisions at the syntactic source. Maps/Dictionaries are a first-class type declared in the schema (`attrs@[str:int]`) and written as `[age:30,score:95]`; duplicate map keys are an error too, so the format stays collision-free.

---

## 1.4 Changes in v1.7

v1.7 changes no syntax: the ABNF productions are the same, and every v1.6 document still parses. It tightens the semantic rules so that the same document means the same thing in every implementation:

| Area                    | v1.6                                                        | v1.7                                                                        |
| ----------------------- | ----------------------------------------------------------- | --------------------------------------------------------------------------- |
| Column types            | `[{zip}]:(90210),(007)` read as a number, then a string     | Error: each column has one kind (S12, §3.4); array elements may still mix   |
| Map keys                | Keys could mix integers and strings: `[a:1,1:2]`            | Error: all keys of one map have the type of the first key (S11, §6.15)      |
| Tuples without a schema | `[(1,a)]` silently read as an array                         | Error for untyped decoders: a tuple needs a schema (S13, §8.3)              |
| Dynamic integer range   | Varied by implementation                                    | Exactly [-2^63, 2^64-1] without a target type; outside is an error (S4, §3) |
| Integer into float      | Not stated                                                  | Stated: `@int` or unhinted `87` into a float target is `87.0` (S3, §3.2)    |
| Nesting limit           | Encoder rule (CANONICAL C13)                                | Grammar rule S14: depth 128 (§9.1)                                          |
| Encoding dynamic values | Mixed columns written without a hint; mixed keys sorted integers first | Encode errors `mixed-column` and `mixed-keys` (C7, C9, §8.11)    |
| Enums (Rust, Zig)       | Unit variant always a bare name                             | An enum with a data-carrying variant writes unit variants as `[Unit]` (C11) |

### Changes in v1.6

| Area              | v1.5                                          | v1.6                                                              |
| ----------------- | --------------------------------------------- | ----------------------------------------------------------------- |
| Null              | Blank slot or `null`                          | `_` only; `null` is no longer a keyword (it is the string `"null"`); `"_"` is a string |
| Empty slots       | `(a,)` = `a, null`; `(,)` = two nulls         | Error: every position holds a value; `()` is zero elements        |
| Plain strings     | Backslash escapes (`a\,b`)                    | No escapes; a string with `,()[]{}"\` or `/*` must be quoted       |
| Quoted strings    | JSON escapes + `\,` `\(` `\)` `\[` `\]` `\{` `\}` `\:` `\@` | JSON escapes only                                                 |
| Numbers           | `-?[0-9]+…` (leading zeros allowed)           | JSON number grammar: `007` is the string `"007"`                  |
| Maps              | Arrays of `{key,value}` tuples                | First-class: schema `attrs@[str:int]`, data `[age:30,score:95]`   |

---

## 2. Core Syntax Preview

```asun
[{id@int, name@str, tags@[str]}]:
  (1, Alice, [rust, go]),
  (2, Bob, [python, c++])
```

- `{...}` **(Schema)**: Defines field names, nested objects `{}`, or array types `[...]`
- `:` **(Separator)**: Marks the boundary between schema and data
- `(...)` **(Data Tuple)**: Carries values in order, strictly aligned with the schema definition

## 3. Data Type Rules

| Type            | Example         | Description                                                |
| --------------- | --------------- | ---------------------------------------------------------- |
| Integer         | `42`, `-100`    | JSON integer: `-?(0\|[1-9][0-9]*)`                          |
| Float           | `3.14`, `-0.5`, `1e10` | JSON number with a fraction and/or exponent                |
| Boolean         | `true`, `false` | Must be lowercase literals                                 |
| Null            | `_`             | The only null literal; `null` is a plain string            |
| Empty string    | `""`            | Explicit empty string                                      |
| Unquoted string | `Hello World`   | Leading/trailing spaces auto-trimmed; no escapes           |
| Quoted string   | `" Space "`     | Spaces preserved as-is; JSON escaping rules                |

Keywords (`true`, `false`, `_`) and type names (`int`, `float`, `str`, `bool`) are **case-sensitive**: `TRUE` and `@INT` are not keywords or types. `null` is not a keyword either; it is an ordinary string.

**Range (S4).** The grammar does not bound numbers; a value must fit its target type, and decoders never truncate, wrap or round to infinity (`300` into a `u8`, `1.5` into an integer and `1e309` are errors). Without a target type (dynamic decoding), every integer in [-2^63, 2^64-1] is read exactly and anything outside is an error: `18446744073709551615` is fine, `18446744073709551616` is not. Under `@float` an integer literal is a float, so only overflow to infinity is an error there.

### 3.1 String Rules

ASUN supports two string forms:

| Form     | Example       | Behavior                                      |
| -------- | ------------- | --------------------------------------------- |
| Unquoted | `hello world` | Leading/trailing whitespace auto-trimmed      |
| Quoted   | `" hello "`   | Content preserved verbatim (including spaces) |

**When to use quotes:** a string must be quoted when it

- is empty: `""`
- starts or ends with a space or tab (to preserve it): `" hello "`
- contains `,` `(` `)` `[` `]` `{` `}` `"` `\`, the sequence `/*`, or a control character U+0000–U+001F such as a line break (a reader also accepts a tab between two words unquoted): `"a,b"`, `"f(x)"`, `"a/*b"`
- would otherwise read as null, a boolean or a number — it is exactly `_`, `true` or `false`, or matches the number grammar (§8.1): `"_"`, `"true"`, `"123"`, `"-1.5e3"`

Everything else may be written plain, including `@ : / * # '` and text that only looks like a keyword or a number: `007`, `001234`, `+1`, `.5`, `null`, `TRUE`, `//x` and `https://a.com` are already strings without quotes.

Encoders quote in exactly these cases (a tab anywhere included) and when the string starts with U+FEFF; every other string is written plain (C4, §8.11).

### 3.2 Field Binding and Optional Scalar Hints

**ASUN v1.4 introduces the `@` binding syntax.** `@` is not merely a type-annotation symbol; it is the **field binding marker** between a field name and its following schema/type description.

> **Core principle: `@` carries both structural binding and optional scalar hints.** For terminal scalar fields, `@type` is an optional hint; for complex fields, `@{}` / `@[]` / `@[K:V]` are structural bindings that encoders always write. Both of the following are layout-equivalent. Without scalar hints:
>
> ```asun
> {id,name,active}:(1,Alice,true)
> ```
>
> With scalar hints — identical parse result:
>
> ```asun
> {id@int,name@str,active@bool}:(1,Alice,true)
> ```

**Supported types:**

| Type    | Syntax  | Example        | Description           |
| ------- | ------- | -------------- | --------------------- |
| String  | `str`   | `name@str`     | Text data             |
| Integer | `int`   | `id@int`       | Signed integer        |
| Float   | `float` | `salary@float` | Floating-point number |
| Boolean | `bool`  | `active@bool`  | Boolean value         |

Type names are lowercase and case-sensitive; `@INT` or `@Str` is an error.

**Hints are authoritative.** When a field carries a scalar hint, every non-null value must satisfy it, otherwise decoding fails:

| Hint     | Accepts                                   | Rejects                     |
| -------- | ----------------------------------------- | --------------------------- |
| `@int`   | integer literals                          | `1.5`, `1e3`, `007`, `hello` |
| `@float` | integer or float literals (`3` → `3.0`)   | `hello`, `true`             |
| `@bool`  | `true`, `false`                           | `True`, `1`, `yes`          |
| `@str`   | anything: unquoted `42` / `true` → string | — (`_` stays null)          |

A typed decoder must also reject a hint that contradicts the target type, e.g. `{age@str}` decoded into an integer field. An integer, hinted `@int` or unhinted, is compatible with a float target: `{x@int}:(87)` decoded into a float field is `87.0` (S3).

**Example with scalar hints:**

```asun
/* Full scalar hints */
[{id@int, name@str, salary@float, active@bool}]:
  (1, Alice, 5000.50, true),
  (2, Bob, 4500.00, false),
  (3, "Carol Smith", 6200.75, true)
```

**Key properties:**

- ✅ **Unified meaning**: `@` is the field binding marker for both scalar hints and complex structures
- ✅ **Optional scalar hints**: `@int`, `@str`, `@bool`, and `@float` can be omitted when you do not need extra type clarity
- ✅ **Structural bindings always written**: encoders always write `@{}`, `@[]` and `@[K:V]` for nested objects, arrays and maps (see below)
- ✅ **Partial**: You can add scalar hints only to selected terminal fields
- ✅ **Negligible overhead**: Scalar hints only affect schema header parsing, not the data body. Vec scenarios <0.1%, single struct ~3% — constant overhead, does not grow with data volume

**Use cases:**

- **LLM prompts**: A schema with scalar hints can help the model understand and generate correct data
- **API documentation**: Self-describing structure without external docs
- **Cross-language exchange**: Eliminates type ambiguity (`42` — is it `int` or `float`?)
- **Debugging**: Field types visible at a glance

**Partial annotation example:**

```asun
/* Annotate only key fields (recommended style) */
[{id@int, name@str, email@str, age@int, bio@str}]:
  (1, Alice, alice@example.com, 30, "Engineer"),
  (2, Bob, bob@example.com, 28, "Designer")
```

**⚠️ Structural bindings for complex fields (S8)**

While `@type` for terminal scalar data (numbers, strings, etc.) is only an optional hint, the structural binding of a **complex field** — `@{...}` for a nested object, `@[...]` for an array (`@[{...}]` for an array of objects), `@[K:V]` for a map — is how a reader without a target type learns its shape:

- **Encoders MUST write it** for every complex field; with a declared type the binding comes from the type, so even a null or empty value gets it (C7).
- **Untyped decoders need it**: without `@{...}` / `@[{...}]` the values of a nested tuple cannot be named, and without `@[K:V]` the text `[a:1]` is the array `["a:1"]`, not a map (§6.15).
- **Typed decoders MAY accept its absence**, because the target type already describes the shape.

- ✅ **Annotated nesting**: `dept@{title@str}`
- ✅ **Structural nesting without scalar hints**: `dept@{title}` (dropped `@str`, but kept `@{}`, which tells the parser that `dept` is an object with a field `title`)
- ✅ **Array without scalar hints**: `tags@[]` (kept `@[]`, which marks the field as an array)
- ❌ **Omitted binding**: `{dept}:((Manager))` — an encoder never writes this; an untyped decoder cannot tell that `(Manager)` is an object whose field is `title`, so it rejects the tuple (S13, §8.3), and only a typed decoder that knows the target type may accept it

### 3.3 Distinguishing Schema vs Value Character Rules

`schema` and `value` live in the same text, but characters do not mean the same thing in both places. Pay special attention to `@`, whitespace, and special characters:

| Position          | Rule                                                                                                                                                                                                                        |
| ----------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Schema field name | `@` is part of the structural/type marker, such as `name@str` or `users@[{id@int}]`. Here, `@` is **not field-name content**.                                                                                               |
| Schema field name | A bare field name is any run of ASCII letters, digits and `_`, so `id`, `65`, `1st`, `007`, `true`, `null` and `_` are bare names (§8.4). A name with spaces, punctuation or non-ASCII characters is written quoted, such as `"id uuid"` or `"{}[]@\\\""`. `65` and `"65"` name the same field; encoders write the bare form. |
| Data value        | In the data section `@` and `:` have **no structural meaning**; they are ordinary characters and need no quotes: `alice@example.com`, `12:30`, `https://a.com/x`. (One exception: inside a map entry the first `:` ends the key, §6.15.) |
| Data value        | Unquoted strings automatically trim leading and trailing spaces. To preserve outer whitespace, use quotes, for example `"  Alice  "`.                                                                                       |
| Data value        | An unquoted string must not contain raw `,` `(` `)` `[` `]` `{` `}` `"` `\`, control characters (except a tab between words), or the sequence `/*` (it opens a comment). Quote the value instead; plain strings have no escapes. |

Example:

```text
{"id uuid"@str,65@bool,"{}[]@\\\""@str}:
(@Alice,true,value@demo)
```

Explanation:

- `"id uuid"` and `"{}[]@\\\""` are quoted **schema field names**; `65` is a bare one (bare names may start with a digit)
- `@Alice` and `value@demo` are **data values**
- The same `@` character marks structure in schema, but is plain string content in value

### 3.4 One Kind per Column (S12)

Like a CSV column, each field of a schema is a **column**, and a column holds one kind of value. The non-null values of a column — in every row, every element of an `@[{...}]` array and every value of an `@[K:{...}]` map — must all have the kind of its first non-null value. The kinds are **number** (integers and floats mix), **string**, **boolean**, **tuple**, **array** and **map**; `_` is allowed in every column.

An unhinted scalar takes its kind from its text (§8.1), so a quoted value is a string and `007` is a string, but `90210` is a number:

```text
[{zip}]:(90210),(007)          /* error: a number, then a string */
[{zip@str}]:(90210),(007)      /* ok: @str makes every value a string */
[{zip}]:("90210"),(007)        /* ok: both strings */
[{score}]:(95.5),(87)          /* ok: both numbers; 87 stays an integer */
[{v}]:(true),(1)               /* error: a boolean, then a number */
[{tags}]:([1,a]),([b])         /* ok: tags is always an array; its elements may mix */
```

- A scalar hint fixes the kind of every value (§3.2), so a hinted column can never change kind.
- Each field declaration is its own column: in `{a@{v},b@{v}}` the columns `a.v` and `b.v` are independent, while in `{a@[{v}]}:([(1),(x)])` both values belong to the one column `v` (an error).
- Array elements and map values are not columns and may mix kinds (§6.11).
- The rule applies to typed decoders too: `[{zip}]:(90210),(007)` is an error even when the target field is a string, which would accept both. A typed decoder may skip the check for source fields its target does not have.

The rule is S12 in [`GRAMMAR.abnf`](../conformance/GRAMMAR.abnf).

---

## 4. Escape Rules

Escapes exist **only inside quoted strings**, and they are exactly the JSON escapes. A plain (unquoted) string has no escapes: it is the source text as written, and a `\` outside quotes is an error. A value that contains a structural character is written as a quoted string.

| Character      | Escape            | Description                          |
| -------------- | ----------------- | ------------------------------------ |
| `"`            | `\"`              | Double quote                         |
| `\`            | `\\`              | Backslash                            |
| `/`            | `\/`              | Slash (accepted, as in JSON; encoders write `/` raw) |
| Control chars  | `\n` `\t` `\r` `\b` `\f` | Line feed, tab, CR, backspace, form feed |
| Unicode        | `\uXXXX`          | UTF-16 code unit (e.g., `\u4e2d`)    |

```text
{title@str,expr@str}:("Hello, World", "f(x) = [a, b]")
```

**Notes:**

- A document is UTF-8. A single leading BOM (U+FEFF) is skipped by decoders; encoders never write it.
- Unquoted strings must not contain raw `,()[]{}"\` or `/*`; quote such values.
- Quoted strings follow JSON (RFC 8259): `"` and `\` must be escaped, and so must every control character U+0000–U+001F (a raw newline or tab inside quotes is an error). DEL, C1 controls, U+2028/U+2029 may appear raw. Structural characters (`,()[]{}:@`) and `/*` are ordinary content inside quotes.
- Characters outside the BMP are written raw or as a surrogate pair (`\ud83d\ude00` → 😀). A lone surrogate is an error.
- Any other escape (e.g. `\,`, `\(`, `\x`, `\q`, `\ ` ) is an error.
- Encoders escape only what must be escaped: `\"`, `\\`, `\b` `\f` `\n` `\r` `\t`, and every other U+0000–U+001F as `\u00xx` with lowercase hex (`\u0001`, `\u001f`). Everything else is written raw — `/`, DEL, C1 controls, U+2028/U+2029 and all non-ASCII text — so encoders never write `\/`, surrogate pairs or other `\uXXXX` escapes (C5, §8.11).

## 5. Comments

ASUN has exactly **one** comment syntax, the block comment `/* ... */`:

```text
/* This is a user list */
[{name@str,age@int}]:(Alice,30),(Bob,25)
```

Multi-line comments:

```text
/*
  User data
  Last updated: 2024-01-01
*/
[{name@str,age@int}]:
  (Alice,30),
  (Bob,25)
```

**Comment placement:**  
A comment is layout, exactly like whitespace: it may appear between **any** two tokens — in the schema, around `:` and `,`, and inside data tuples, arrays and maps. It may not appear inside a literal (quoted string, plain string, number, keyword). Encoders never write comments (§8.11).

✅ Correct:

```text
/* username */ {name@str, age@int /* years */}:
  (Alice /* name */, /* age */ 30)
```

```text
[{id@int, tags@[str]}]:
  (1, [a, /* deprecated: b, */ c]),
  (2, [])  /* last row */
```

❌ Incorrect — a comment cannot split a plain string:

```text
{name@str}:(Ali/* x */ce)
```

**Rules:**

- `/* ... */` is the only comment form. Outside a quoted string, `/*` **always** opens a comment, so a plain string ends where `/*` begins: `(x /* note */)` is the string `x`. Write a literal `/*` inside quotes: `"a/*b"`; inside a quoted string `/*` is ordinary content.
- Comments do not nest: the first `*/` closes the comment. In `{a}:(1) /* a /* b */ c */` the comment ends after `b`, and the leftover ` c */` is an error. An unterminated comment is an error too.
- A comment cannot split a literal: `Ali/* x */ce` is two values without a comma between them, which is an error.
- `//` is **not** a comment. Like a lone `/` or `*`, it is ordinary content: `//x`, `a/b*c` and `https://a.com` are plain strings, and a line such as `// note` in front of a schema is an error.

## 6. Syntax Rules

### 6.1 Single Object

```text
{name@str,age@int}:(Alice,30)
```

→ `{name: "Alice", age: 30}`

### 6.2 Array of Objects (same structure, multiple rows)

```text
[{name@str,age@int}]:(Alice,30),(Bob,25),(Charlie,35)
```

→ Array of 3 objects

> **Note:** An array of objects uses the `[{schema}]:` prefix, distinguishing it from a single object's `{schema}:`. The parser determines the format by the first character — `[` vs `{`.

### 6.3 Null / Optional Fields

```text
{name@str,age@int,email@str}:(Alice,30,_)
```

→ `{name: "Alice", age: 30, email: null}`

`_` stands for null in any value position and for any type, including a whole nested object, array or map. Only two places cannot hold null: a row of `[{schema}]:` (§8.3) and a map key (§6.15). A position is never left blank: `(Alice,30,)` is an error.

### 6.4 Nested Object

```text
{name@str,addr@{city@str,zip@int}}:(Alice,(NYC,10001))
```

→ `{name: "Alice", addr: {city: "NYC", zip: 10001}}`

### 6.5 Object with a Simple Array Field

```text
{name@str,scores@[int]}:(Alice,[90,85,92])
```

→ `{name: "Alice", scores: [90, 85, 92]}`

### 6.6 Object with an Array-of-Objects Field

```text
{team@str,users@[{id@int,name@str}]}:(Dev,[(1,Alice),(2,Bob)])
```

→ `{team: "Dev", users: [{id: 1, name: "Alice"}, {id: 2, name: "Bob"}]}`

### 6.7 Plain Array (no schema)

```text
[1,2,3]
```

→ `[1, 2, 3]`

### 6.8 Array of Arrays

```text
[[1,2],[3,4]]
```

→ `[[1, 2], [3, 4]]`

### 6.9 Empty Array

```text
[]
```

`[ ]` is also empty. An array holding a single null is `[_]`.

### 6.10 Empty Object

```text
{}:()
```

A zero-field schema matches `()`, the tuple with zero elements.

### 6.11 Mixed-Type Array

```text
[1,hello,true,3.14]
```

→ `[1, "hello", true, 3.14]`

Array elements and map values may mix kinds. Only a column — a field of a schema — must keep one kind across rows (§3.4): `[{v}]:(1),(hello)` is an error, `[{v}]:([1,hello])` is not.

### 6.12 Complex Nesting Example

```text
{company@str,employees@[{id@int,name@str,skills@[str]}],active@bool}:(ACME,[(1,Alice,[rust,go]),(2,Bob,[python])],true)
```

**Parsed result:**

- `company` = `"ACME"`
- `employees` = array of 2 objects
  - `{id: 1, name: "Alice", skills: ["rust", "go"]}`
  - `{id: 2, name: "Bob", skills: ["python"]}`
- `active` = `true`

### 6.13 String Handling Examples

```text
[{name@str,city@str,zip@str,note@str}]:
  (Alice, New York, "001234", hello world),
  (Bob, "  Los Angeles  ", 90210, "say \"hi\"")
```

**Parsed result:**

| Field | Alice row                                   | Bob row                                        |
| ----- | ------------------------------------------- | ---------------------------------------------- |
| name  | `"Alice"` (unquoted, auto-trimmed)          | `"Bob"` (unquoted, auto-trimmed)               |
| city  | `"New York"` (unquoted, auto-trimmed)       | `"  Los Angeles  "` (quoted, spaces preserved) |
| zip   | `"001234"` (quoted string)                  | `"90210"` (`@str` takes the token text)        |
| note  | `"hello world"` (unquoted, auto-trimmed)    | `"say \"hi\""` (quoted, escape supported)      |

An encoder writes the same two rows as (typed mode, §8.11):

```text
[{name@str,city@str,zip@str,note@str}]:(Alice,New York,001234,hello world),(Bob,"  Los Angeles  ","90210","say \"hi\"")
```

`001234` is not a number, so it stays plain; `90210` is quoted so that it reads back as a string even without the hint (§3.1). Without the hint and the quotes, the `zip` column would hold a string and then a number, which is an error (§3.4).

### 6.14 Real-World Example: Database Query Results

```asun
[{id@int, name@str, dept@{title@str}, skills@[str], active@bool}]:
  (1, Alice, (Manager), [Rust, Go], true),
  (2, Bob, (Engineer), [Python, "C++"], false),
  (3, "Carol Smith", (Director), [Leadership, Strategy], true)
```

**Equivalent JSON:**

```json
[
  {
    "id": 1,
    "name": "Alice",
    "dept": { "title": "Manager" },
    "skills": ["Rust", "Go"],
    "active": true
  },
  {
    "id": 2,
    "name": "Bob",
    "dept": { "title": "Engineer" },
    "skills": ["Python", "C++"],
    "active": false
  },
  {
    "id": 3,
    "name": "Carol Smith",
    "dept": { "title": "Director" },
    "skills": ["Leadership", "Strategy"],
    "active": true
  }
]
```

**Token savings:** ASUN ~65 tokens vs JSON ~180 tokens — **64% reduction** 🌟

### 6.15 Map Field

A map is declared in the schema as `@[K:V]` and written as `[key:value, ...]`:

```text
{user@str,attrs@[str:int]}:(Alice,[age:30,score:95])
```

→ `{user: "Alice", attrs: {age: 30, score: 95}}`

| Schema              | Data                        | Meaning                              |
| ------------------- | --------------------------- | ------------------------------------ |
| `m@[str:int]`       | `[a:1,b:2]`                 | string keys, integer values          |
| `m@[int:str]`       | `[1:one,2:two]`             | integer keys                         |
| `m@[str:{x,y}]`     | `[a:(1,2),b:(3,4)]`         | struct values                        |
| `m@[str:[int]]`     | `[a:[1,2],b:[]]`            | array values                         |
| `m@[:]`             | `[a:1,b:x]`                 | untyped keys and values (resolved like any untyped value; values may mix kinds) |
| `m@[str:int]`       | `[]`                        | empty map                            |

**Rules:**

- A value is a map **only** when its binding is `@[K:V]`. Everywhere else `[` starts an array and `:` is ordinary content, so `[a:1,12:30]` with an array binding is `["a:1", "12:30"]`.
- The key type `K` is `str`, `int`, or omitted, and the value type `V` may be omitted too (`@[str:]`, `@[:]`). Without a key type a key is resolved like an untyped value (§8.1); either way it must be a string or an integer — never null, boolean or float.
- All keys of one map have one type, the type of the first key (S11). With the key type omitted, `[1:x,2:y]` and `[a:x,"1":y]` are fine, but `[1:x,"1":y]` and `[a:1,1:2]` are errors. Under `@[str:...]` every key is read as text, so `[a:x,1:y]` is fine; under `@[int:...]` every key must be an integer.
- The first `:` ends the key. A key that contains `:` must be quoted (`["12:30":5]`); the value may contain `:` freely (`[start:12:30]` → `start` = `"12:30"`).
- Duplicate keys are an error. Entry order is preserved but has no meaning.
- A map is not a top-level form; wrap it in an object.
- Encoders write the keys sorted — integer keys ascending, string keys by Unicode code point — and quote a key under the string rules (§3.1) or when it contains `:`. A dynamic map that mixes integer and string keys is an encode error. The empty map is `[]` and a null map is `_` (§8.11).

---

## 7. Syntax Quick Reference

| Element                | Schema Syntax                  | Data Syntax         |
| ---------------------- | ------------------------------ | ------------------- |
| Single object          | `{field1@type,field2@type}:`   | `(val1,val2)`       |
| Array of objects       | `[{field1@type,field2@type}]:` | `(v1,v2),(v3,v4)`   |
| Simple array field     | `field@[type]`                 | `[v1,v2,v3]`        |
| Array-of-objects field | `field@[{f1@type,f2@type}]`    | `[(v1,v2),(v3,v4)]` |
| Nested object field    | `field@{f1@type,f2@type}`      | `(v1,(v3,v4))`      |
| Map field              | `field@[ktype:vtype]` (both optional: `@[:]`) | `[k1:v1,k2:v2]`     |
| Null value             | —                              | `_`                 |
| Empty array / map      | —                              | `[]`                |
| Empty object           | `{}:`                          | `()`                |

## 8. Detailed Rules

### 8.1 Type Resolution Priority

When parsing a value, the following order is attempted:

1. `_` → `null`
2. **Boolean** → `true` or `false` (lowercase only)
3. **Integer** → matches `-?(0|[1-9][0-9]*)`
4. **Float** → a JSON number with a fraction or an exponent: `-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?`
5. **String** → everything else

Quoted values are always strings. This order applies to values without a hint; a scalar hint overrides it (see §3.2). The result also gives the value its kind for the column rule (§3.4).

A typed decoder that reads an unquoted, non-null value into a **string target** takes the token text as is, exactly as if the field had `@str`: `90210` → `"90210"`, `true` → `"true"`. `_` is still null, so it is an error for a non-optional string.

Examples:

| Value     | Parsed as         |
| --------- | ----------------- |
| `_`       | `null`            |
| `"_"`     | string `"_"`      |
| `true`    | boolean `true`    |
| `123`     | integer `123`     |
| `3.14`    | float `3.14`      |
| `hello`   | string `"hello"`  |
| `123abc`  | string `"123abc"` |
| `007`     | string `"007"`    |
| `+5`, `.5` | string `"+5"`, `".5"` |
| `null`    | string `"null"`   |
| `TRUE`    | string `"TRUE"`   |

### 8.2 Null vs Empty String

| ASUN                            | Parse result              |
| ------------------------------- | ------------------------- |
| `{name@str,bio@str}:(Alice,_)`  | `bio = null`              |
| `{name@str,bio@str}:(Alice,"")` | `bio = ""` (empty string) |
| `{name@str,bio@str}:(Alice,"_")` | `bio = "_"` (string)     |
| `{name@str,bio@str}:(Alice,)`   | Error: blank position     |

Example:

```text
[{name@str,bio@str}]:
  (Alice,_),        /* bio = null */
  (Bob,"")          /* bio = "" (empty string) */
```

### 8.3 Top-Level Structure Detection

There are **four top-level forms**, determined by the first character(s):

| First char | Type                         | Example                                 |
| ---------- | ---------------------------- | --------------------------------------- |
| `{`        | Single object with schema    | `{name@str,age@int}:(Alice,30)`         |
| `[{`       | Array of objects with schema (rows) | `[{id@int,name@str}]:(1,Alice),(2,Bob)` |
| `[`        | Plain array                  | `[1,2,3]`                               |
| Other      | Scalar (resolved as in §8.1) | `42`, `true`, `hello`, `_`, `"a,b"`     |

**Key rules:**

- After `{schema}:` there can be **exactly one** `(...)` data tuple (single object).
- After `[{schema}]:` there can be **zero or more** `(...)` data tuples, comma-separated (array of objects). Zero tuples is an empty array. Rows are never null and the row list has no trailing comma.
- The parser determines format from the first character — `{` vs `[` — no need for separate `_vec`-style APIs. After `[`, a `{` (whitespace or comments may come between) always starts the rows form, because no array element can begin with `{`.
- A bare tuple `(...)` at the top level is forbidden. A tuple needs a schema that gives it fields (S13): the data of `{schema}:`, a row of `[{schema}]:`, or a value under an `@{...}` or `@[{...}]` binding. An untyped decoder rejects any other tuple, e.g. `[(1,a)]` or `{t}:((1,a))`; `{t@{x,y}}:((1,a))` is fine. A typed decoder whose target is a struct may still accept a missing binding (S8).
- An empty document (only whitespace/comments) is **invalid**, as in JSON. A top-level null is written `_`.
- A map is never a top-level form (§6.15). Which form an encoder writes for a value is fixed by §8.11 (C10).

### 8.4 Field Name Rules

- **Bare names**: one or more of `a-z`, `A-Z`, `0-9`, `_`; may start with a digit (`1st`, `2name`, `65`) and may look like a number or keyword — `007`, `true`, `null` and `_` are ordinary bare names, because a field name is never resolved as a value
- **Anything else** (spaces, punctuation, non-ASCII) must use a quoted name: `"id uuid"`, `"中文"`, `"a,b"`
- A quoted name is compared after unescaping, as in JSON: `{"a"}` and `{a}` name the same field. No Unicode normalization is applied.
- **Duplicate names** in one schema (after unescaping) are an error.
- Encoders write a name bare when it matches `[A-Za-z0-9_]+` and quoted otherwise, with the fields in declaration order (C6).

### 8.5 Whitespace Handling

| Location             | Rule                                                        |
| -------------------- | ----------------------------------------------------------- |
| Between tokens       | Spaces, tabs, CR/LF line breaks and `/* */` comments are ignored |
| Inside a bare name   | Not allowed: `{a b}` is an error, write `{"a b"}`           |
| Inside a plain value | Internal spaces/tabs preserved; leading/trailing trimmed    |
| Inside a quoted value | Preserved verbatim                                         |

Example:

```text
{name@str, age@int}:(Alice Smith, 30)
```

is equivalent to:

```text
{name@str,age@int}:(Alice Smith,30)
```

→ `{"name": "Alice Smith", "age": 30}`

### 8.6 Multi-Line Format

Newlines and indentation are treated as whitespace during parsing:

```text
[{name@str,age@int}]:
  (Alice,30),
  (Bob,25),
  (Charlie,35)
```

is equivalent to:

```text
[{name@str,age@int}]:(Alice,30),(Bob,25),(Charlie,35)
```

Encoders write the compact single-line form above (§8.11). The pretty encoders (`encodePretty` / `encodePrettyTyped`) write a fixed, width-based layout instead: each row on its own line, groups that do not fit broken across lines, `, ` after every comma inside a line at every depth, and no trailing newline. This is `encodePrettyTyped` output:

```text
[{name@str, age@int}]:
  (Alice, 30),
  (Bob, 25),
  (Charlie, 35)
```

### 8.7 Negative Number Rules

The minus sign `-` must immediately precede the digit — no space allowed:

| Input   | Parsed as        | Note                       |
| ------- | ---------------- | -------------------------- |
| `-123`  | integer `-123`   | ✓ Correct                  |
| `- 123` | string `"- 123"` | ✗ Space → parsed as string |
| `-3.14` | float `-3.14`    | ✓ Correct                  |
| `-0`    | integer `0`      | ✓ Special case             |
| `007`   | string `"007"`   | Leading zeros: not a number |

### 8.8 Data Alignment Rule (Strict Mode)

**The number of data items must exactly match the number of schema fields.**

| Schema                | Data        | Result                   |
| --------------------- | ----------- | ------------------------ |
| `{a@int,b@int,c@int}` | `(1,2,3)`   | ✓ Correct                |
| `{a@int,b@int,c@int}` | `(1,2)`     | ✗ Error: missing field   |
| `{a@int,b@int,c@int}` | `(1,2,3,4)` | ✗ Error: too many fields |
| `{a@int,b@int,c@int}` | `(1,_,3)`   | ✓ Correct: `b = null`    |
| `{a@int,b@int,c@int}` | `(1,,3)`    | ✗ Error: blank position  |
| `{a@int,b@int,c@int}` | `(1,2,)`    | ✗ Error: blank position  |
| `{a@int,b@int}`       | `(_,_)`     | ✓ Correct: both null     |
| `{a@int,b@int}`       | `()`        | ✗ Error: 0 elements      |

**Rationale**: ASUN is a position-sensitive format. A field-count mismatch causes data misalignment and must be reported as a parse error. Decoders must never pad, truncate or silently skip values; a missing value is written `_`.

### 8.9 Common Error Examples

| Incorrect                   | Reason                     | Correct                                     |
| --------------------------- | -------------------------- | ------------------------------------------- |
| `{a@int,b@int}:(1,2,3)`     | Too many values            | `{a@int,b@int,c@int}:(1,2,3)`               |
| `{a@int,b@int}:(1)`         | Missing field              | `{a@int,b@int}:(1,_)`                       |
| `{a@int,b@int,c@int}:(1,2)` | Insufficient data          | `{a@int,b@int,c@int}:(1,2,_)`               |
| `{a@int,b@int}:(1,)`        | Blank position             | `{a@int,b@int}:(1,_)`                       |
| `(1,2,3)`                   | Bare tuple needs schema    | `{a@int,b@int,c@int}:(1,2,3)`               |
| `{a@int,b@int}`             | Schema with no data        | `{a@int,b@int}:(_,_)` or `{a@int,b@int}:(1,2)` |
| `{a@int,b@int}:(1,2,)`      | Trailing comma             | `{a@int,b@int}:(1,2)`                       |
| `{a@str}:(a\,b)`            | No escapes in plain strings | `{a@str}:("a,b")`                          |
| `{a@int,b@int}[1,2]`        | Missing colon after schema | `{a@int,b@int}:(1,2)`                       |
| `[(1,a),(2,b)]`             | Tuples without a schema    | `[{id,name}]:(1,a),(2,b)`                   |
| `[{zip}]:(90210),(007)`     | Column changes kind        | `[{zip@str}]:(90210),(007)`                 |
| `{m@[:]}:([1:x,a:y])`       | Map keys of two types      | `{m@[str:]}:([1:x,a:y])`                    |

### 8.10 No Blank Positions

A comma only separates two values. Every position in a tuple, array or map holds exactly one value, and null is written `_`. A leading, trailing or doubled comma is an error.

| Input           | Elements | Parsed result            |
| --------------- | -------- | ------------------------ |
| `()`            | 0        | `()` (matches `{}`)      |
| `(_)`           | 1        | `(null)`                 |
| `(Alice, 30, _)`| 3        | `("Alice", 30, null)`    |
| `[]` / `[ ]`    | 0        | `[]`                     |
| `[_]`           | 1        | `[null]`                 |
| `[1, _, 3]`     | 3        | `[1, null, 3]`           |
| `(a,)`, `(,)`, `[1,,3]`, `[1,2,]` | — | Error         |

Schema field lists and row lists have no blank positions either: `{a,b,}` and `[{a}]:(1),` are errors.

### 8.11 Canonical Encoding

A decoder accepts many spellings of the same value; an encoder writes exactly one. Conforming encoders produce the canonical form summarized below, so the same value encodes to the same bytes in every language — `asun-rs`, `asun-go`, `asun-js` and `asun-zig` are checked byte for byte. The precise, normative definition is [`conformance/canonical/CANONICAL.md`](../conformance/canonical/CANONICAL.md) (rules C1–C13), and [`conformance/canonical/run.py`](../conformance/canonical/run.py) checks the implementations against it. Modes: *plain* = `encode`, *typed* = `encodeTyped`, *pretty* = `encodePretty` / `encodePrettyTyped`.

| Rule | Encoders write |
| ---- | -------------- |
| C1 Layout | plain and typed: no whitespace, comments or newlines outside strings, and no trailing newline |
| C2 Integers | decimal, `-` for negatives, no `+`, no leading zeros: `0`, `-5`, `18446744073709551615` |
| C3 Floats | the shortest digits that round-trip at the value's own precision (`f32` included); plain decimal when `1e-5 <= abs(x) < 1e16`, with `.0` for integral values (`2.0`, `0.1`); exponent form otherwise, without `+` or leading zeros (`1e16`, `1.5e300`, `1e-6`); zero is `0.0` / `-0.0`; NaN and ±Infinity are an encode error. JS: a safe integer is an integer, every other number a float |
| C4 Strings | plain, unless the string is empty, starts or ends with SP/HTAB, contains `,()[]{}"\`, U+0000–U+001F or `/*`, is exactly `_` / `true` / `false`, matches a number, or starts with U+FEFF — then quoted (§3.1). `007`, `+1`, `.5`, `null`, `TRUE`, `//x` stay plain |
| C5 Escapes | only `\"` `\\` `\b` `\f` `\n` `\r` `\t`, and lowercase `\u00xx` for the other U+0000–U+001F; everything else raw (§4) |
| C6 Field names | bare when the name matches `[A-Za-z0-9_]+` (`65`, `007`, `true`, `null`, `_` included), quoted otherwise; declaration order |
| C7 Bindings | structural bindings always (`@{...}`, `@[...]`, `@[K:V]`); for static types they come from the type, so null, empty or absent values get them too; scalar hints (`@int`, `@float`, `@str`, `@bool`) and map key types (`str`, `int`) only in typed mode. For dynamic values the binding is merged across all rows / elements; incompatible shapes at one position are an encode error, and so is a column whose non-null values mix kinds (`mixed-column`, §3.4; integers and floats are one kind, array elements and map values may mix) |
| C8 Recursive types | a struct type already being expanded on the path is expanded again only where a non-null value of it exists; otherwise it contributes an empty binding (`kids@[]`) |
| C9 Maps | `[k:v,...]` with sorted keys (integers ascending, strings by code point), quoted per C4 or when they contain `:`; `[]` empty, `_` null; duplicate keys, a dynamic map mixing integer and string keys (`mixed-keys`) and top-level maps are encode errors |
| C10 Top level | struct → `{schema}:(...)`; sequence of structs → `[{schema}]:(...),...` (empty → `[]`); other sequence → `[...]`, but a tuple or map anywhere inside a plain array is an encode error (it has no place for its binding); scalar → its token; null → `_`; map → error |
| C11 Enums, tuples | (Rust, Zig) an enum with only unit variants → the variant name (`Active`); an enum with at least one data-carrying variant → every variant as an array: `[Unit]` for unit variants, `[Name,p1,...]` for the others, chosen from the type so one column never mixes the two forms; decoders accept `Unit` and `[Unit]`; tuples → `[a,b,...]` |
| C12 Pretty | a reflow of the compact output, identical in every language: inside a single-line group every `,` is followed by one space at every depth; the output never ends with a newline |
| C13 Depth | output deeper than 128 is an encode error (`depth-limit`, S14, §9.1) |

Example: the value `{name: "Ann", addr: {city: "NYC", zip: 10001}, tags: ["a", "b"]}` in plain mode:

```text
{name,addr@{city,zip},tags@[]}:(Ann,(NYC,10001),[a,b])
```

typed mode:

```text
{name@str,addr@{city@str,zip@int},tags@[str]}:(Ann,(NYC,10001),[a,b])
```

pretty mode:

```text
{name, addr@{city, zip}, tags@[]}:(Ann, (NYC, 10001), [a, b])
```

---

## 9. Implementation Notes

### 9.1 Parser Implementation Highlights

1. **Non-greedy matching**: When parsing `plain_str`, delimiters `,()[]{}"` and the sequence `/*` end the value (inside a map entry's key, `:` too). A `\` in a plain value is an error.
2. **Zero-copy plain values**: Plain strings have no escapes, so after trimming a plain value is exactly a slice of the input.
3. **Comments are layout**: Skip `/* */` wherever whitespace is skipped. Never strip them from inside quoted strings.
4. **Streaming parse**: After parsing the schema, build a field index table; fill data fields by position.
5. **Progress guarantee**: Every skip/recovery loop must consume input or fail; a malformed byte must produce an error, never a hang.
6. **Nesting limit (S14)**: The depth of a document is the largest number of brackets `(` `[` `{` open at the same time, outside quoted strings and comments, schema and data alike: `{a@{b}}:((1))` has depth 2 and `[{a@{b}}]:((1))` depth 3. The limit is 128. Decoders accept every document up to 128 and reject anything deeper, for every target type and inside skipped values too; encoders fail (`depth-limit`, C13) rather than write a deeper document. The rule itself is S14 in `GRAMMAR.abnf`.

### 9.2 Error Handling

| Error Type           | Example                 | Handling                       |
| -------------------- | ----------------------- | ------------------------------ |
| Field count mismatch | `{a@int,b@int}:(1,2,3)` | Throw error with location info |
| Unclosed quote       | `("hello)`              | Throw error                    |
| Unclosed bracket     | `{a@int,b@int}:(1,2`    | Throw error                    |
| Unclosed comment     | `/* comment`            | Throw error                    |
| Invalid escape       | `"\x"`, `"\,"`, `a\,b`  | Throw error                    |
| Blank position       | `(1,,3)`, `[1,]`        | Throw error                    |
| Duplicate map key    | `[a:1,a:2]`             | Throw error                    |
| Hint mismatch        | `{a@int}:(1.5)`         | Throw error                    |
| Duplicate field      | `{a,a}:(1,2)`           | Throw error                    |
| Number out of range  | `1e309`, `{a@int}` into `u8` with `300`, `[18446744073709551616]` | Throw error |
| Column changes kind  | `[{zip}]:(90210),(007)` | Throw error                    |
| Mixed map key types  | `{m@[:]}:([1:x,"1":y])` | Throw error                   |
| Tuple without schema | `[(1,a)]`, `{t}:((1,a))` | Throw error                   |
| Empty document       | _(empty)_               | Throw error                    |
| Nesting too deep     | depth > 128 (§9.1)      | Throw error                    |

---

## 10. Complete Grammar BNF (Simplified)

The authoritative grammar is [`conformance/GRAMMAR.abnf`](../conformance/GRAMMAR.abnf) (RFC 5234 + RFC 7405, loadable by standard ABNF tools); this is a readable summary.

```bnf
asun        ::= BOM? ows (object_expr | array_expr | array | scalar) ows

object_expr ::= schema ":" tuple
array_expr  ::= "[" schema "]" ":" (tuple ("," tuple)*)?
schema      ::= "{" (field ("," field)*)? "}"
field       ::= name ("@" binding)?
binding     ::= "int" | "float" | "str" | "bool" | schema
              | "[" binding? "]"                      /* array; @[] is untyped */
              | "[" ("str" | "int")? ":" binding? "]" /* map;   @[:] is untyped */
name        ::= [a-zA-Z0-9_]+ | quoted_str

tuple       ::= "(" (element ("," element)*)? ")"     /* no empty slots */
array       ::= "[" (element ("," element)*)? "]"
map         ::= "[" entry ("," entry)* "]"            /* only under a map binding */
entry       ::= key ":" element
key         ::= keyword | number | quoted_str | plain_str_without_colon  /* must resolve to str or int */
element     ::= scalar | tuple | array | map

scalar      ::= keyword | number | quoted_str | plain_str
keyword     ::= "true" | "false" | "_"                /* "_" is null; there is no null keyword */
number      ::= "-"? ("0" | [1-9][0-9]*) ("." [0-9]+)? ([eE] [+-]? [0-9]+)?  /* JSON: not +5 .5 5. 007 */
quoted_str  ::= '"' (char_no_ctrl_quote_bs | escape)* '"'
plain_str   ::= word ([ \t]+ word)*            /* no raw ,()[]{}"\ ctrl, no "/*", no escapes */
escape      ::= "\" ( '"' | "\" | "/" | "b" | "f" | "n" | "r" | "t" | "u" hex hex hex hex )

ows         ::= ( " " | "\t" | "\r" | "\n" | comment )*
comment     ::= "/*" ... "*/"                  /* the only comment form; no nesting */
```

**Notes:**

- All literals are case-sensitive.
- Layout (`ows`, including comments) is allowed between any two tokens.
- `plain_str` values never include surrounding whitespace, so they are trimmed by construction.
- Semantic rules S1–S14 (element alignment, token resolution, hints, numeric range, escapes and surrogates, field names, null, bindings, rows, BOM, maps, column types, tuples need a schema, nesting depth) are listed at the end of `GRAMMAR.abnf`.

---

## 11. ASUN Binary Format Specification

In addition to the human-readable text format, ASUN defines a compact binary wire format for high-performance serialization/deserialization. This section describes the format as implemented by `asun-rs`, the reference implementation.

### 11.1 Design Principles

- **No schema header**: The binary format contains no field names or type tags — it relies entirely on the target type for positional decoding. Both sides must agree on the type definition.
- **Variable-length integers**: Integers use LEB128 varints (signed integers are zigzag-encoded first), so small values take one byte.
- **Length-prefixed**: Strings, byte strings and sequences are preceded by a varint length or element count.
- **Zero-copy decoding**: String fields can borrow directly from the input buffer — no new memory allocated.

### 11.2 Varints

`uvarint` is unsigned LEB128: 7 payload bits per byte, least significant group first; the high bit (`0x80`) is set on every byte except the last. A `u64` takes at most 10 bytes.

`ivarint` maps a signed value to unsigned with zigzag, `(v << 1) ^ (v >> 63)` (`0 → 0`, `-1 → 1`, `1 → 2`, `-2 → 3`, …), then writes it as a `uvarint`.

Each value has exactly one valid encoding. A decoder rejects:

- padded encodings: a multi-byte varint whose last byte is `0x00` (e.g. `80 00` for 0);
- a tenth byte other than `0x01`, and any eleventh byte (more than 64 bits);
- a value too large for the target type (e.g. 65536 for `u16`, or a code point above U+10FFFF for `char`).

### 11.3 Type Encoding Rules

| Type                    | Encoding                                                                |
| ----------------------- | ----------------------------------------------------------------------- |
| `bool`                  | 1 byte: `0x00` = false, `0x01` = true; other values are an error        |
| `i8` / `u8`             | 1 raw byte                                                              |
| `i16` / `i32` / `i64`   | `ivarint`                                                               |
| `u16` / `u32` / `u64`   | `uvarint`                                                               |
| `f32` / `f64`           | IEEE 754 bits, 4 / 8 bytes little-endian (NaN payloads and `-0.0` kept) |
| `char`                  | `uvarint` of the Unicode scalar value (surrogates are an error)         |
| `str`                   | `uvarint` byte length + UTF-8 bytes (invalid UTF-8 is an error)         |
| `Option<T>`             | tag byte `0x00` = none, or `0x01` + encoding of `T`; other tags are an error |
| `Vec<T>` / array        | `uvarint` element count + each element encoded in order                 |
| map                     | `uvarint` entry count + each entry as key encoding then value encoding  |
| tuple                   | elements encoded in order, no prefix                                    |
| `struct`                | fields encoded in declaration order, no prefix, padding or alignment    |
| `enum`                  | `uvarint` variant index (declaration order, from 0) + the variant's fields in order |
| `()` / unit struct      | nothing (0 bytes)                                                       |

Fields skipped with `#[asun(skip)]`-style attributes are omitted on both sides, so encoder and decoder stay aligned.

### 11.4 Single Struct vs Struct Array

**Single struct**: Fields encoded in declaration order directly, no wrapper.

```text
struct User { id: i64, name: string, active: bool }

Encoding: [ivarint][uvarint len + UTF-8 bytes][u8]
```

**Struct array**: Prefixed with a `uvarint` element count, followed by each element's encoding.

```text
Array<User>

Encoding: [uvarint count][User₁][User₂]...[Userₙ]
```

> **Important**: Single structs and struct arrays use different binary layouts. A single struct has no count prefix; a struct array does. The decoder must know whether the target type is a single instance or an array.

### 11.5 Encoding Examples

```text
struct User { id: i64, name: string, active: bool }
Value: { id: 42, name: "Alice", active: true }

Binary (8 bytes):
  54                        ← ivarint: 42 (zigzag 84)
  05                        ← uvarint: string length 5
  41 6C 69 63 65            ← UTF-8: "Alice"
  01                        ← bool: true
```

```text
Array<Point> = [{ x: 1.0, y: 2.0 }, { x: 3.0, y: 4.0 }]   (x, y: f32)

Binary (17 bytes):
  02                        ← uvarint: count = 2
  00 00 80 3F 00 00 00 40   ← Point₁: (1.0, 2.0)
  00 00 40 40 00 00 80 40   ← Point₂: (3.0, 4.0)
```

```text
Integers and options:
  i64 300          → D8 04            (zigzag 600)
  i64 -1           → 01
  u64 300          → AC 02
  Option<str> "hi" → 01 02 68 69
  Option<str> none → 00

enum Shape { Unit, New(i32) }
  Shape::Unit      → 00
  Shape::New(-5)   → 01 09
```

### 11.6 Correspondence with Text Format

| Text format                      | Binary format                       |
| -------------------------------- | ----------------------------------- |
| `{schema}:(data)` single object  | Fields encoded in order, no wrapper |
| `[{schema}]:(d1),(d2),...` array | `uvarint` count + element sequence  |
| `[v1,v2,v3]` plain array         | `uvarint` count + element sequence  |
| `[k1:v1,k2:v2]` map              | `uvarint` count + key/value pairs   |
| `true` / `false`                 | Single byte `0x01` / `0x00`         |
| `_` / Option null                | Single byte `0x00`                  |
| Option some(v)                   | `0x01` + value encoding             |

### 11.7 Decoding Untrusted Input

A conforming decoder must fail cleanly — never crash, hang or exhaust memory — on malformed input:

- Truncated input, and lengths or counts larger than the remaining input, are errors.
- Sequence counts are capped (`asun-rs`: 16 Mi elements by default, configurable). The same budget bounds the total number of zero-sized elements in one input, since they consume no bytes.
- Memory reserved up front for a sequence is bounded (`asun-rs`: 1 MiB); a large claimed count must not allocate before its elements arrive.
- Sequence nesting is limited to 128 levels, so recursive types cannot overflow the stack.
- Trailing bytes after a value may be rejected (`asun-rs` `decode_binary_exact`) or left for the caller (`decode_binary`).

### 11.8 Performance Characteristics

| Characteristic   | Text Format                        | Binary Format                           |
| ---------------- | ---------------------------------- | --------------------------------------- |
| Human readable   | ✓                                  | ✗                                       |
| Encode speed     | Fast (1.5–2× JSON)                 | Extremely fast (6–8× JSON)              |
| Decode speed     | Fast (1.5–2.3× JSON)               | Extremely fast (17–47× JSON)            |
| Size             | Compact (50–55% smaller than JSON) | More compact (39–55% smaller)           |
| Zero-copy decode | ✗                                  | ✓ (strings reference input buffer)      |
| Use cases        | API communication, LLM, debug      | RPC, IPC, high-frequency data pipelines |

### 11.9 Byte Order and Layout

- Fixed-width floats use **little-endian** byte order; integers are varints and have no byte order.
- String content uses **UTF-8** encoding.
- No alignment padding.
- No metadata or magic numbers.

---

## 12. LLM Best Practices & Benchmarks

ASUN is optimized for interaction with large language models. This section provides prompt templates, accuracy benchmarks, and corrections for common LLM errors.

### 12.1 Core Design Advantages

| Dimension              | ASUN Advantage                                             |
| ---------------------- | ---------------------------------------------------------- |
| **Token efficiency**   | 30–70% fewer tokens than JSON → more context headroom      |
| **Structure clarity**  | Schema declared once → lower model comprehension cost      |
| **Generation pattern** | Row-oriented table format matches LLM training data        |
| **Streaming**          | Native row-by-row streaming, no need to buffer full output |

### 12.2 Recommended System Prompt

```text
You are a data format conversion expert. Output data in ASUN format (Array-Schema Unified Notation).

Core ASUN rules:
1. Single object: `{field1@type, field2@type, ...}:(val1, val2, ...)`
2. Array of objects: `[{field1@type, field2@type, ...}]:(val1, val2, ...),(val3, val4, ...)`
3. Scalar hints are optional: `@int`, `@float`, `@str`, `@bool` (`{id@int, name}` is valid)
4. Nested object fields: `addr@{city, zip}` with value `(NYC, 10001)`
5. Array fields: `tags@[str]` with value `[a, b]`; array of objects: `users@[{id, name}]` with value `[(1, Alice), (2, Bob)]`
6. Map fields: `attrs@[str:int]` with value `[age:30, score:95]`

You must follow:
- Single objects use `{schema}:` prefix; arrays of objects use `[{schema}]:` prefix
- Always write the binding of a nested object, array or map field (`@{...}`, `@[...]`, `@[K:V]`)
- Number of values in each (...) = number of fields in its schema (strict alignment); data never uses { }
- A field holds one kind of value in every row: all numbers, all strings, all booleans, ...; for codes such as zip codes write `zip@str` (or quote every value)
- Null values are written `_`; never leave a position blank and never write `null` (it would be read as the string "null"); no leading, trailing or doubled commas
- Quote a string when it is empty, starts or ends with a space, contains any of , ( ) [ ] { } " \ or /*, a tab or a line break, or is exactly _, true, false or a number such as 42, -1.5 or 1e3: "", " a", "a,b", "true", "42"
- Inside quotes write \" for " and \\ for \ (\n for a line break, \t for a tab)
- Everything else needs no quotes: Alice Smith, alice@example.com, 12:30, https://a.com, 007, null
- `true` and `false` are lowercase

Output ASUN only, no additional explanation.
```

### 12.3 Few-Shot Examples

```text
# Example 1: Multiple user records
Input: User Alice age 30, User Bob age 25
Output:
[{name@str, age@int}]:
  (Alice, 30),
  (Bob, 25)

# Example 2: Single user
Input: ID 1 Alice Email alice@example.com Active true
Output:
{id@int, name@str, email@str, active@bool}:
  (1, Alice, alice@example.com, true)

# Example 3: Nested data
Input: Company Acme, Department Engineering, Head Alice
Output:
{company@str, dept@{name@str, head@str}}:
  (Acme, (Engineering, Alice))
```

### 12.4 Accuracy Benchmarks

| Model             | Format Correct | Type Correct | Recommended |
| ----------------- | -------------- | ------------ | ----------- |
| GPT-4 Turbo       | 99%+           | 97%+         | ⭐⭐⭐⭐⭐  |
| Claude 3.5 Sonnet | 98%+           | 96%+         | ⭐⭐⭐⭐⭐  |
| GPT-4o            | 96%+           | 93%+         | ⭐⭐⭐⭐    |
| Llama-2 70B       | 90%            | 85%          | ⭐⭐⭐      |

### 12.5 Common Errors and Fixes

#### Error 1: Field Count Mismatch

❌ Wrong — three values for a two-field schema:

```asun
{id@int,name@str}:(1,Alice,true)
```

✅ Right:

```asun
{id@int,name@str,active@bool}:(1,Alice,true)
```

#### Error 2: Wrong Bracket Type for Nesting

❌ Wrong — curly braces in the data:

```asun
{user@{id@int,name@str}}:({1,Alice})
```

✅ Right — nested data uses parentheses:

```asun
{user@{id@int,name@str}}:((1,Alice))
```

#### Error 3: Wrong Bracket Type for Arrays

❌ Wrong — curly braces in the data:

```asun
{tags@[str]}:({python,rust})
```

✅ Right — arrays use square brackets:

```asun
{tags@[str]}:([python,rust])
```

### 12.6 Token Cost Comparison

Test data: 500 user records, 8 fields each

| Format | Token count | Cost (GPT-4) | Savings |
| ------ | ----------- | ------------ | ------- |
| JSON   | 12,450      | $0.55        | —       |
| ASUN   | 4,280       | $0.19        | **65%** |

### 12.7 Integration Workflow

```
Request → Build prompt (system role + few-shot + data)
  ↓
Call LLM (temperature = 0.1–0.3)
  ↓
Validate format (field count, alignment, types)
  ├─ ✓ Pass → return ASUN
  └─ ✗ Fail → retry (max 3 times)
```

---

## 13. Appendix A: Type System Reference

### A.1 Type Annotation Quick Reference

| Scenario                     | Schema             | Data        | Note                |
| ---------------------------- | ------------------ | ----------- | ------------------- |
| No annotations (v1.3 compat) | `{id,name}`        | `(1,Alice)` | Implicit inference  |
| Explicit string              | `{name@str}`       | `(Alice)`   | Clear type          |
| Integer                      | `{id@int}`         | `(1)`       | Integer type        |
| Float                        | `{score@float}`    | `(95.5)`    | Floating-point      |
| Boolean                      | `{active@bool}`    | `(true)`    | Boolean             |
| Array                        | `{tags@[str]}`     | `([a,b,c])` | Array type          |
| Nested                       | `{user@{id@int}}`  | `((1))`     | Nested object       |
| Map                          | `{m@[str:int]}`    | `([a:1])`   | Map type            |
| Null                         | `{id@int}`         | `(_)`       | Null value          |
| Mixed                        | `{id@int,bio@str}` | `(1,Bio)`   | Partial annotations |

### A.2 Type Assertion Examples

> **Note**: Scalar hints are authoritative (§3.2): a value that does not satisfy its hint is a decode error.

✅ Correctly typed data:

```asun
[{id@int, score@float, pass@bool, name@str}]:
  (1, 95.5, true, Alice),      /* all values match their hints */
  (2, 87.0, false, Bob),
  (3, 76, true, "Carol Sue")   /* 76 is an integer literal, which @float accepts; a float target reads 76.0 */
```

❌ Type mismatches — each of these documents fails to decode:

```asun
/* error: id is @int, but "1" is a quoted string */
[{id@int, score@float, pass@bool, name@str}]:("1", 95.5, true, Alice)
```

```asun
/* error: score is @float, but "95.5" is a quoted string */
[{id@int, score@float, pass@bool, name@str}]:(1, "95.5", true, Alice)
```

---

## 14. Appendix B: Comparison with Other Formats

### B.1 ASUN vs JSON vs CSV

```json
// JSON (100 tokens)
{
  "users": [
    { "id": 1, "name": "Alice", "role": "engineer", "active": true },
    { "id": 2, "name": "Bob", "role": "designer", "active": false }
  ]
}
```

```csv
// CSV (80 tokens, but no type information)
id,name,role,active
1,Alice,engineer,true
2,Bob,designer,false
```

```asun
/* ASUN (35 tokens, with type information) */
[{id@int, name@str, role@str, active@bool}]:
  (1, Alice, engineer, true),
  (2, Bob, designer, false)
```

### B.2 Nested Data Comparison

```json
// JSON
{
  "employees": [
    { "id": 1, "name": "Alice", "dept": { "name": "Eng", "budget": 500000 } }
  ]
}
```

```asun
/* ASUN — more compact */
{employees@[{id@int, name@str, dept@{name@str, budget@int}}]}:
  ([(1, Alice, (Eng, 500000))])
```

---

## 15. Appendix C: Implementation Checklist

### C.1 Parser Checklist

- [ ] Lexer: recognize all symbols (`{`, `}`, `(`, `)`, `[`, `]`, `:`, `,`)
- [ ] Comment handling: `/* */` is the only comment form; no nesting; `//` is ordinary text
- [ ] BOM: skip one leading U+FEFF
- [ ] String parsing: support both quoted and unquoted forms
- [ ] Escape rules: JSON escapes inside quoted strings only; reject `\` in plain strings
- [ ] Null and blanks: `_` is null; reject blank positions
- [ ] Maps: parse `[k:v,...]` under `@[K:V]` bindings; reject duplicate keys and keys of two types in one map (S11)
- [ ] Column types: each column keeps the kind of its first non-null value, in typed decoders too (S12)
- [ ] Tuples: reject a tuple that no schema gives fields (S13, untyped decoders)
- [ ] Integers: read [-2^63, 2^64-1] exactly when there is no target type, reject anything outside (S4)
- [ ] Type annotation parsing: recognize `@int`, `@str`, etc.
- [ ] Schema parsing: recursively parse nested structures
- [ ] Alignment check: verify data field count matches schema field count
- [ ] Nesting limit: accept depth ≤ 128 and reject depth > 128, in skipped values too (S14, §9.1)
- [ ] Error reporting: location-aware error messages

### C.2 Serializer Checklist

Encoders produce the canonical form of §8.11 ([`conformance/canonical/CANONICAL.md`](../conformance/canonical/CANONICAL.md), checked by `conformance/canonical/run.py`):

- [ ] Value → ASUN: serialize in-memory objects to text in the top-level form of C10; report the encode errors of C9–C11 and C13
- [ ] Layout: compact output without whitespace (C1); pretty output per C12 (`, ` after every comma inside a line, no trailing newline)
- [ ] Bindings: always write structural bindings; scalar hints and map key types only in typed mode (C7, C8)
- [ ] Quoting and escapes: quote exactly per C4, escape per C5, field names per C6
- [ ] Numbers: integers per C2, shortest round-trip floats per C3; reject NaN and ±Infinity
- [ ] Maps: keys sorted (C9)
- [ ] Dynamic values: reject a column that mixes kinds (C7) and a map that mixes integer and string keys (C9)
- [ ] Enums (Rust, Zig): unit-only enums as a bare name, other enums as arrays with `[Unit]` (C11)
- [ ] Performance optimization: streaming serialization for large datasets

### C.3 Validation Tool Checklist

- [ ] Format check: ASUN syntactic correctness
- [ ] Type check: field types match data (optional strict mode)
- [ ] Data alignment: field count consistency
- [ ] Schema validation: field name legality
- [ ] LLM output validation: catch common LLM generation errors

---

## 16. Appendix D: FAQ

### Q1: Why doesn't ASUN use a human-friendly format similar to JSON?

**A**: ASUN is optimized for LLMs, which requires:

1. Minimizing token consumption (every character counts)
2. Clear structural boundaries (easy to parse)
3. Natural support for row-by-row streaming

Compared to JSON's indented readability, token savings and LLM friendliness take priority.

### Q2: If implicit type inference is supported, why add scalar hints with `@type`?

**A**:

- **Unified binding model**: `@` consistently binds a field to its following schema or type description
- **Production safety**: Explicit scalar hints help prevent misinterpretation (e.g., `"123"` vs `123`)
- **LLM friendliness**: Models generate more accurate data when scalar hints are explicit
- **Optional for scalars**: Developers use them only when needed on terminal fields

### Q3: Does ASUN support large files?

**A**: Yes. The row-oriented format naturally supports:

- Streaming without loading the entire file
- Each row is independent, suitable for distributed processing
- For very large datasets, the ASUNL format is recommended (similar to JSONL)

### Q4: How does ASUN compare to MessagePack and Protocol Buffers?

**A**:

- **MessagePack**: Binary format, more compact but not human-readable
- **Protocol Buffers**: Requires `.proto` definition files, higher complexity
- **ASUN**: Text format for LLM use, balancing token efficiency with readability

### Q5: What are the most common errors when LLMs generate ASUN?

**A**: See Section 12.5 for details. The three most common:

1. Field count mismatch
2. Wrong bracket type for nesting
3. Wrong bracket type for arrays

### Q6: Is ASUN's parse performance really faster than JSON?

**A**: Yes. When processing arrays of objects (list data), ASUN's parse performance far exceeds JSON, due to **schema-driven parsing**:

1. **Zero key-hashing**: No need to repeatedly read key strings and compute hashes as JSON does.
2. **Excellent branch prediction**: The parser knows the type of the next value in advance, maximizing CPU instruction pipeline efficiency.
3. **Minimal memory usage**: All data rows share a single schema reference — no per-row key memory allocation.

---

**Document version**: v1.7.0  
**Last updated**: 2026-12-11  
**License**: MIT  
**GitHub**: https://github.com/asunLab/asun

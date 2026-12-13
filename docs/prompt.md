# ASUN (Array-Schema Unified Notation) Vibe Coding Prompt Guide

If you are an AI generating or processing ASUN data, you MUST strictly adhere to the following architectural rules and syntax. ASUN is designed for high-performance, token-efficient serialization, focusing on a clean separation of schema and data.

## 1. The Golden Rule: `Header : Body` Separation

ASUN uses a colon `:` to physically isolate the Schema (Header) from the Data (Body).

- **Everything before `:`** is the structure blueprint.
- **Everything after `:`** is pure, key-less data.
- **Example**: `{name@str, age@int}: (Alice, 30)`

## 2. Structural Harmony: `{}` vs `()`

- **`{}` (Object Schema)**: Used ONLY in the Header to define a set of field names.
- **`()` (Data Tuple)**: Used ONLY in the Body to hold values. Data must be strictly positional. ASUN data bodies _never_ use `{}` because they are positional tuples, not key-value objects. This prevents key collisions natively.

✅ **Correct**: `{name, age} : (Bob, 25)`
❌ **Incorrect**: `{name, age} : {Bob, 25}` (Never use curly braces for data)
❌ **Incorrect**: `{name, age} : (name: Bob, age: 25)` (Never repeat keys in data)

## 3. Top-level Structures

- **Single Object**: Starts with `{`. Example: `{id@int} : (1)`
- **Array of Objects**: Starts with `[{`. Example: `[{id@int}] : (1), (2)`
- **Plain Array**: `[1, 2, 3]`

## 4. The `@` Field Binding Marker

`@` is the field binding marker between a field name and its following schema/type description.
For scalar types (int, str, bool), the `@type` portion is an optional hint (`name@str` and `name` are layout-equivalent).
**HOWEVER**, for nested objects and arrays, the `@` followed by `{}` or `[]` is a required structural binding. You **MUST NOT** omit it.

- **Nested Object**: `dept@{title@str, level@int}` or `dept@{title, level}` (Notice `@` and `{}` must remain even without scalar types).
- **Array Field**: `tags@[str]` or `tags@[]`
- **Map/Dict Field**: `attrs@[str:int]` with value `[age:30, score:95]`. Quote a key that contains `:`.

✅ **Correct Nested**: `{user, metadata@{created_at}} : (Alice, (2024))`
❌ **Incorrect**: `{user, metadata} : (Alice, (2024))` (without `@{created_at}`, a decoder that has no target type cannot tell that `(2024)` is an object with a `created_at` field, so it rejects the tuple; writers always emit the binding).
❌ **Incorrect**: `[(1, Alice), (2, Bob)]` (a tuple always needs a schema that names its fields; write `[{id, name}] : (1, Alice), (2, Bob)`).

## 5. Value and Edge Case Rules

- Strings do not need quotes unless they are empty (`""`), need to preserve leading/trailing spaces, or contain `, ( ) [ ] { } " \`, `/*`, a tab or a line break (there are no backslash escapes outside quotes; inside quotes use JSON escapes such as `\"`, `\\`, `\n`). `@` and `:` are fine unquoted (`alice@example.com`, `12:30`).
- Keywords are lowercase and case-sensitive (`true`, `false`, `_`). Quote a string that is exactly `_`, `true` or `false`, or a number: `"_"`, `"true"`, `"42"`, `"-1.5"`. `007`, `null` and `TRUE` are not keywords or numbers and need no quotes.
- Null is written `_`: `(Alice, _, 30)` means the middle field is null. Never leave a position blank, and never write `null`: it is read as the string "null".
- One kind per column: like a CSV column, a field holds the same kind of value in every row (all numbers, all strings, all booleans, ...; integers and floats may mix, `_` is always allowed). `[{zip}] : (90210), (007)` is an error, because `90210` is a number and `007` a string; write `zip@str` or quote every value (`("90210"), ("007")`). Array elements may mix: `[1, a, true]`.
- All keys of one map have one type: `[1:x, 2:y]` or `[a:x, b:y]`, never `[1:x, a:y]`.
- Commas only separate values: no leading, trailing or doubled commas. `(1, 2,)` and `(1,,3)` are errors.
- Comments: `/* ... */` is the only comment form; it may appear between any two tokens and does not nest. `//` is not a comment but ordinary text (`https://a.com` is a plain string).

## Summary Examples for AI Generation

**1. Multiple records with nested structures (With Scalar Hints)**

```asun
[{id@int, profile@{name@str, active@bool}}]:
  (1, (Alice, true)),
  (2, (Bob, false))
```

**2. Configuration object with array of objects (Minimal / Without Scalar Hints)**

```asun
{service, rules@[{path, secure}]}:
  (api, [(/auth, true), (/health, false)])
```

**CRITICAL REMINDER**: Never mix JSON habits into ASUN. There are no keys in the data section. Strictly use `()` for data tuples, and always bind nested fields using `@{...}` or `@[...]` in the schema header.

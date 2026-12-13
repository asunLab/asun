#!/usr/bin/env python3
"""
ASUN conformance case generator.

Emits conformance/cases.json: an array of test vectors that all language
implementations must satisfy.

Schema of each case:
  {
    "id":        "<unique dotted id>",
    "category":  "primitives | strings | objects | arrays | nested | comments | whitespace | errors | ...",
    "desc":      "<short human description>",
    "input":     "<raw ASUN text>",
    "kind":      "ok" | "error",
    // when kind == "ok":
    "expected":  <canonical JSON value>,   // result of decoding
    // when kind == "error":
    "errorHint": "<rough category, advisory only>"
  }

Decoders are checked by:
    decode(input) deep-equals expected     (ok)
    decode(input) raises a parse/format error (error)

The canonical JSON value uses these conventions:
  - integers   -> JSON number (must round-trip exactly)
  - floats     -> JSON number with a decimal point
  - booleans   -> true / false
  - null       -> null
  - strings    -> JSON string (UTF-8)
  - objects    -> JSON object {fieldName: value, ...} (order = schema order)
  - maps       -> JSON object {key: value, ...}; integer keys appear as
                  their decimal text
  - arrays     -> JSON array

Implementations whose native dynamic type cannot represent something
(e.g. "int" vs "float" distinction in JS) MAY normalise to a numeric value
that compares equal; conformance runners are responsible for tolerant
numeric comparison.
"""
from __future__ import annotations

import json
import os
from typing import Any

CASES: list[dict] = []
ENC_CASES: list[dict] = []

def add(id_: str, category: str, desc: str, input_: str, expected: Any) -> None:
    CASES.append({
        "id": id_,
        "category": category,
        "desc": desc,
        "input": input_,
        "kind": "ok",
        "schemaDriven": _is_schema_driven(input_),
        "expected": expected,
    })

def err(id_: str, category: str, desc: str, input_: str, hint: str) -> None:
    CASES.append({
        "id": id_,
        "category": category,
        "desc": desc,
        "input": input_,
        "kind": "error",
        "schemaDriven": _is_schema_driven(input_),
        "errorHint": hint,
    })


def add_enc(id_: str, category: str, desc: str, value: Any, *, note: str | None = None) -> None:
    """Add a round-trip encode case.

    Semantics: `decode(encode(value))` must deep-equal `value`. Implementations
    are free to choose any quoting / escaping strategy that preserves the
    value; we do NOT require byte-exact output across implementations.
    """
    case = {
        "id": id_,
        "category": category,
        "desc": desc,
        "value": value,
        "kind": "round-trip",
    }
    if note is not None:
        case["note"] = note
    ENC_CASES.append(case)


def _is_schema_driven(input_: str) -> bool:
    """An input is schema-driven if its top-level form starts with `{` or `[{`
    (after stripping leading whitespace and block comments). Such inputs require
    a typed decoder; untyped/dynamic decoders need not support them.
    """
    s = input_.lstrip(" \t\r\n")
    # strip leading block comments
    while s.startswith("/*"):
        end = s.find("*/")
        if end < 0:
            break
        s = s[end + 2 :].lstrip(" \t\r\n")
    if s.startswith("{"):
        return True
    return s.startswith("[") and len(s) > 1 and s.lstrip("[ \t\r\n").startswith("{")

# ---------------------------------------------------------------------------
# 1. Bare values (top-level scalars)
# ---------------------------------------------------------------------------

def gen_bare_values():
    cat = "primitives.bare"
    add(f"{cat}.int.zero",        cat, "bare int 0",         "0",          0)
    add(f"{cat}.int.pos",         cat, "positive int",       "42",         42)
    add(f"{cat}.int.neg",         cat, "negative int",       "-7",         -7)
    add(f"{cat}.int.large",       cat, "i64-range int",      "9223372036854775807", 9223372036854775807)
    add(f"{cat}.int.minusZero",   cat, "negative zero int",  "-0",         0)
    add(f"{cat}.float.basic",     cat, "float 3.14",         "3.14",       3.14)
    add(f"{cat}.float.neg",       cat, "negative float",     "-2.5",       -2.5)
    add(f"{cat}.float.tiny",      cat, "small float",        "0.1",        0.1)
    # ABNF requires both integer-part and fractional-part to have >= 1 digit;
    # leading "+" is forbidden. The following tokens are therefore plain strings.
    add(f"{cat}.float.dotPrefix",     cat, "leading-dot is NOT a number per ABNF; treated as plain-string", ".5",   ".5")
    add(f"{cat}.float.dotPrefixNeg",  cat, "leading -. is NOT a number per ABNF; treated as plain-string", "-.5", "-.5")
    add(f"{cat}.float.dotSuffix",     cat, "trailing-dot is NOT a number per ABNF; treated as plain-string", "5.",   "5.")
    add(f"{cat}.float.plusPrefix",    cat, "leading + is NOT a number per ABNF; treated as plain-string",   "+5",   "+5")
    add(f"{cat}.float.plusDotPrefix", cat, "leading +. is NOT a number per ABNF; treated as plain-string",  "+.5", "+.5")
    add(f"{cat}.float.dotPrefixExp",  cat, "leading-dot with exponent is NOT a number; treated as plain-string", ".5e2", ".5e2")
    add(f"{cat}.float.expEmpty",      cat, "exponent without digits is NOT a number; treated as plain-string", "1e",   "1e")
    add(f"{cat}.float.expSignOnly",   cat, "exponent with sign but no digits is NOT a number; treated as plain-string", "1e+", "1e+")
    add(f"{cat}.float.exp",           cat, "scientific notation is a number",                "1e10",   1e10)
    add(f"{cat}.float.expSigned",     cat, "scientific notation with signed exponent",       "1.5e-3", 1.5e-3)
    add(f"{cat}.float.expIntOnly",    cat, "scientific notation without decimal part (lowercase)", "1e6",  1e6)
    add(f"{cat}.float.expIntOnlyCap", cat, "scientific notation without decimal part (uppercase)", "1E6",  1e6)
    add(f"{cat}.float.expBig",        cat, "scientific notation with positive sign",          "-2.0E+10", -2.0e10)
    add(f"{cat}.bool.true",       cat, "boolean true",       "true",       True)
    add(f"{cat}.bool.false",      cat, "boolean false",      "false",      False)
    add(f"{cat}.null",            cat, "_ is null",          "_",          None)
    add(f"{cat}.nullWord",        cat, "null is not a keyword: it is a plain string", "null", "null")
    add(f"{cat}.string.quoted.underscore", cat, "quoted _ is a string", '"_"', "_")
    add(f"{cat}.string.underscoreWord", cat, "only the exact token _ is null", "_foo", "_foo")
    add(f"{cat}.string.doubleUnderscore", cat, "__ is a string", "__", "__")
    add(f"{cat}.string.underscoreSpaced", cat, "'_ _' is a string", "_ _", "_ _")
    # Numbers follow JSON: no leading zeros in the integer part.
    add(f"{cat}.leadingZero.int",    cat, "007 is not a number -> string", "007", "007")
    add(f"{cat}.leadingZero.neg",    cat, "-007 is not a number -> string", "-007", "-007")
    add(f"{cat}.leadingZero.double", cat, "00 is not a number -> string", "00", "00")
    add(f"{cat}.leadingZero.float",  cat, "01.5 is not a number -> string", "01.5", "01.5")
    add(f"{cat}.leadingZero.exp",    cat, "01e3 is not a number -> string", "01e3", "01e3")
    add(f"{cat}.zeroFraction",       cat, "0.5 is a number", "0.5", 0.5)
    add(f"{cat}.zeroExp",            cat, "0e3 is a number", "0e3", 0.0)
    add(f"{cat}.case.TRUE",       cat, "keywords are case-sensitive: TRUE is a string", "TRUE", "TRUE")
    add(f"{cat}.case.Null",       cat, "keywords are case-sensitive: Null is a string", "Null", "Null")
    add(f"{cat}.string.quoted.null", cat, "quoted null is a string", '"null"', "null")
    add(f"{cat}.string.email",    cat, "@ is plain content in data", "alice@example.com", "alice@example.com")
    add(f"{cat}.string.time",     cat, ": is plain content in data", "12:30", "12:30")
    add(f"{cat}.string.url",      cat, "URL needs no quotes",  "https://a.com/x?y=1", "https://a.com/x?y=1")
    add(f"{cat}.string.slashStar", cat, "lone / and * are plain content", "a/b*c", "a/b*c")
    add(f"{cat}.string.internalTab", cat, "internal tab kept", "a\tb", "a\tb")
    add(f"{cat}.string.bomSkipped", cat, "leading BOM is skipped", "\ufeffhello", "hello")
    add(f"{cat}.string.plain",    cat, "bare plain string",  "hello",      "hello")
    add(f"{cat}.string.alphanum", cat, "alphanumeric",       "abc123",     "abc123")
    add(f"{cat}.string.startsDigit", cat, "starts with digit (mixed)", "123abc", "123abc")
    add(f"{cat}.string.quoted.empty",  cat, "quoted empty",  '""',         "")
    add(f"{cat}.string.quoted.basic",  cat, "quoted basic",  '"hello"',    "hello")
    add(f"{cat}.string.quoted.spaces", cat, "preserves spaces", '"  hi  "', "  hi  ")
    add(f"{cat}.string.quoted.unicode",cat, "unicode literal", '"中文"',    "中文")

    # Whitespace handling on bare plain strings (trimmed)
    add(f"{cat}.string.trim.leading",  cat, "leading ws trimmed",  "  hello",   "hello")
    add(f"{cat}.string.trim.trailing", cat, "trailing ws trimmed", "hello   ",  "hello")
    add(f"{cat}.string.trim.both",     cat, "both sides trimmed",  "  hello  ", "hello")
    add(f"{cat}.string.internalWs",    cat, "internal ws kept",    "hello world", "hello world")

    # Negative-number rules
    add(f"{cat}.minus.notNumber",      cat, "space after minus -> string", "- 5", "- 5")
    add(f"{cat}.minus.dashWord",       cat, "lone dash word",     "-foo",  "-foo")

# ---------------------------------------------------------------------------
# 2. Quoted-string escape coverage
# ---------------------------------------------------------------------------

def gen_escapes():
    cat = "strings.escape"
    add(f"{cat}.bs.quote",     cat, "escaped quote",      r'"a\"b"',     'a"b')
    add(f"{cat}.bs.backslash", cat, "escaped backslash",  r'"a\\b"',     'a\\b')
    add(f"{cat}.bs.newline",   cat, "newline escape",     r'"a\nb"',     'a\nb')
    add(f"{cat}.bs.tab",       cat, "tab escape",         r'"a\tb"',     'a\tb')
    add(f"{cat}.bs.cr",        cat, "carriage return",    r'"a\rb"',     'a\rb')
    add(f"{cat}.bs.unicode.bmp",   cat, "unicode BMP",    r'"\u4e2d\u6587"', "中文")
    add(f"{cat}.bs.unicode.ascii", cat, "unicode ascii",  r'"\u0041"',   "A")
    add(f"{cat}.raw.delims",       cat, "structural chars are raw in quoted", '"a,b(c)[d]{e}:f@g"', "a,b(c)[d]{e}:f@g")
    add(f"{cat}.raw.slashStar",    cat, "/* inside quotes is content", '"a/*b"', "a/*b")
    err(f"{cat}.err.delim.comma",  cat, "\\, is not a JSON escape",  r'"a\,b"', "lex.bad_escape")
    err(f"{cat}.err.delim.lparen", cat, "\\( is not a JSON escape",  r'"a\(b"', "lex.bad_escape")
    err(f"{cat}.err.delim.rparen", cat, "\\) is not a JSON escape",  r'"a\)b"', "lex.bad_escape")
    err(f"{cat}.err.delim.lbrack", cat, "\\[ is not a JSON escape",  r'"a\[b"', "lex.bad_escape")
    err(f"{cat}.err.delim.rbrack", cat, "\\] is not a JSON escape",  r'"a\]b"', "lex.bad_escape")
    add(f"{cat}.bs.slash",         cat, "JSON \\/ escape",  r'"a\/b"',     "a/b")
    add(f"{cat}.bs.backspace",     cat, "\\b escape",       r'"a\bb"',     "a\bb")
    add(f"{cat}.bs.formfeed",      cat, "\\f escape",       r'"a\fb"',     "a\fb")
    err(f"{cat}.err.braces",       cat, "\\{ \\} are not JSON escapes", r'"\{\}"', "lex.bad_escape")
    err(f"{cat}.err.colonAt",      cat, "\\: \\@ are not JSON escapes", r'"\:\@"', "lex.bad_escape")
    add(f"{cat}.bs.unicode.upperHex", cat, "uppercase hex",  r'"\u4E2D"',  "中")
    add(f"{cat}.bs.unicode.nul",   cat, "escaped NUL",    r'"a\u0000b"', "a\u0000b")
    add(f"{cat}.bs.unicode.pair",  cat, "surrogate pair", r'"\ud83d\ude00"', "😀")
    add(f"{cat}.raw.del",          cat, "raw DEL allowed (as JSON)", '"a\x7fb"', "a\x7fb")
    add(f"{cat}.raw.u2028",        cat, "raw U+2028 allowed (as JSON)", '"a\u2028b"', "a\u2028b")
    err(f"{cat}.err.loneHigh",     cat, "lone high surrogate", r'"\ud83d"',   "semantic.S5.lone_surrogate")
    err(f"{cat}.err.loneLow",      cat, "lone low surrogate",  r'"\ude00x"',  "semantic.S5.lone_surrogate")
    err(f"{cat}.err.shortUnicode", cat, "\\u needs 4 hex digits", r'"\u12"', "lex.bad_escape")
    err(f"{cat}.err.rawNewline",   cat, "raw LF inside quotes", '"a\nb"',  "lex.control_char")
    err(f"{cat}.err.rawTab",       cat, "raw TAB inside quotes", '"a\tb"', "lex.control_char")
    err(f"{cat}.err.rawNul",       cat, "raw NUL inside quotes", '"a\x00b"', "lex.control_char")
    err(f"{cat}.err.unknown",      cat, "unknown escape \\q",  r'"a\qb"', "lex.bad_escape")

    # Plain strings have no escapes: a backslash outside quotes is an error.
    cat2 = "strings.plainBackslash"
    err(f"{cat2}.comma",    cat2, "plain string a\\,b",   r"{a}:(a\,b)",   "lex.bad_escape")
    err(f"{cat2}.lparen",   cat2, "plain string a\\(b",   r"{a}:(a\(b)",   "lex.bad_escape")
    err(f"{cat2}.rbrack",   cat2, "plain string a\\]b",   r"[a\]b]",       "lex.bad_escape")
    err(f"{cat2}.bsbs",     cat2, "plain string a\\\\b",  r"a\\b",        "lex.bad_escape")
    err(f"{cat2}.slashStar", cat2, "plain string a\\/*b", r"a\/*b",        "lex.bad_escape")
    err(f"{cat2}.lone",     cat2, "lone backslash in a plain string", r"a\b", "lex.bad_escape")
    err(f"{cat2}.trailingBackslash", cat2, "trailing backslash", "{a}:(abc\\)", "lex.bad_escape")
    add(f"{cat2}.quotedInstead", cat2, "quote the value instead", '{a,b}:("a,b","x\\\\y")', {"a": "a,b", "b": "x\\y"})
    err(f"{cat2}.rawQuote", cat2, "raw quote inside plain string", '{a}:(5" screen)', "lex.raw_quote")
    err(f"{cat2}.rawNewline", cat2, "raw LF inside plain string", "{a}:(a\nb)", "lex.control_char")
    err(f"{cat2}.quotedThenJunk", cat2, "quoted string followed by more text", '{a}:("a"b)', "parse.unexpected")

# ---------------------------------------------------------------------------
# 3. Single object
# ---------------------------------------------------------------------------

def gen_single_object():
    cat = "objects.single"
    add(f"{cat}.basic",
        cat, "basic 3-field",
        "{id,name,active}:(1,Alice,true)",
        {"id": 1, "name": "Alice", "active": True})
    add(f"{cat}.typed",
        cat, "with @-types",
        "{id@int,name@str,active@bool}:(1,Alice,true)",
        {"id": 1, "name": "Alice", "active": True})
    add(f"{cat}.float",
        cat, "with float field",
        "{x@float,y@float}:(1.5,-2.5)",
        {"x": 1.5, "y": -2.5})
    add(f"{cat}.nullField",
        cat, "_ -> null",
        "{name@str,age@int}:(Alice,_)",
        {"name": "Alice", "age": None})
    err(f"{cat}.blankField",
        cat, "a blank slot is an error, write _",
        "{name@str,age@int}:(Alice,)",
        "parse.empty_slot")
    add(f"{cat}.emptyString",
        cat, "explicit empty string",
        '{name@str,bio@str}:(Alice,"")',
        {"name": "Alice", "bio": ""})
    add(f"{cat}.singleField",
        cat, "single field",
        "{name@str}:(Alice)",
        {"name": "Alice"})
    add(f"{cat}.partialHints",
        cat, "partial hints",
        "{id@int,name,active@bool}:(1,Alice,true)",
        {"id": 1, "name": "Alice", "active": True})
    add(f"{cat}.numericLikeStringQuoted",
        cat, "leading-zero kept in quoted",
        '{zip@str}:("001234")',
        {"zip": "001234"})
    add(f"{cat}.spaceAroundComma",
        cat, "schema with spaces",
        "{ id @ int , name @ str }:(1,Alice)",
        {"id": 1, "name": "Alice"})
    add(f"{cat}.boolForcedString",
        cat, "quoted bool stays string",
        '{flag@str}:("true")',
        {"flag": "true"})
    add(f"{cat}.fieldNameWithDigit",
        cat, "field name starts with digit",
        "{1st@int,2nd@int}:(10,20)",
        {"1st": 10, "2nd": 20})
    add(f"{cat}.fieldNameAllDigits",
        cat, "all-digit field names are bare names",
        "{65,0,007@int}:(1,2,3)",
        {"65": 1, "0": 2, "007": 3})
    add(f"{cat}.fieldNameKeywords",
        cat, "keyword-like field names are bare names",
        "{true,false,null,_@int}:(1,2,3,4)",
        {"true": 1, "false": 2, "null": 3, "_": 4})
    add(f"{cat}.numberLikePlainStrings",
        cat, "non-<number> tokens are plain strings",
        "{a,b,c,d,e,f}:(+1,.5,5.,-,- 5,1e)",
        {"a": "+1", "b": ".5", "c": "5.", "d": "-", "e": "- 5", "f": "1e"})
    add(f"{cat}.plainDel",
        cat, "raw DEL is allowed in a plain string",
        "{a}:(a\x7fb)",
        {"a": "a\x7fb"})
    add(f"{cat}.nullWord",
        cat, "null in a slot is a plain string",
        "{a,b}:(null,1)",
        {"a": "null", "b": 1})
    add(f"{cat}.underscoreNull",
        cat, "_ in a slot",
        "{a,b}:(_,1)",
        {"a": None, "b": 1})
    add(f"{cat}.quotedUnderscore",
        cat, "quoted _ is a string",
        '{a,b@str}:("_","_")',
        {"a": "_", "b": "_"})
    add(f"{cat}.quotedNull",
        cat, "quoted null is a string",
        '{a}:("null")',
        {"a": "null"})
    add(f"{cat}.strHintMakesString",
        cat, "@str: unquoted 42 / true are strings",
        "{a@str,b@str,c@str,d@str}:(42,true,_,null)",
        {"a": "42", "b": "true", "c": None, "d": "null"})
    add(f"{cat}.strHintLeadingZero",
        cat, "@str: unquoted 007 keeps its zeros",
        "{zip@str}:(007)",
        {"zip": "007"})
    add(f"{cat}.untypedLeadingZero",
        cat, "no hint: 007 is a string",
        "{zip}:(001234)",
        {"zip": "001234"})
    add(f"{cat}.floatHintAcceptsInt",
        cat, "@float accepts an integer literal",
        "{x@float}:(3)",
        {"x": 3.0})
    add(f"{cat}.quotedFieldName",
        cat, "quoted field name equals bare name",
        '{"id",name}:(1,Alice)',
        {"id": 1, "name": "Alice"})
    add(f"{cat}.quotedFieldNameSpecial",
        cat, "quoted field names with specials",
        r'{"id uuid","a,b","q\"q",""}:(1,2,3,4)',
        {"id uuid": 1, "a,b": 2, 'q"q': 3, "": 4})
    add(f"{cat}.emptySchema",
        cat, "zero-field schema matches the zero-element tuple ()",
        "{}:()",
        {})
    add(f"{cat}.untypedArrayBinding",
        cat, "@[] binding without element type",
        "{tags@[]}:([a,b])",
        {"tags": ["a", "b"]})
    add(f"{cat}.fieldNameUnderscore",
        cat, "field name with underscore",
        "{_id@int,user_name@str}:(7,bob)",
        {"_id": 7, "user_name": "bob"})

# ---------------------------------------------------------------------------
# 4. Array of objects
# ---------------------------------------------------------------------------

def gen_array_of_objects():
    cat = "objects.array"
    add(f"{cat}.basic",
        cat, "two rows",
        "[{id@int,name@str,active@bool}]:(1,Alice,true),(2,Bob,false)",
        [{"id": 1, "name": "Alice", "active": True},
         {"id": 2, "name": "Bob", "active": False}])
    add(f"{cat}.empty",
        cat, "empty array of objects",
        "[{id@int,name@str}]:",
        [])
    add(f"{cat}.singleRow",
        cat, "single row in array form",
        "[{id@int,name@str}]:(1,Alice)",
        [{"id": 1, "name": "Alice"}])
    err(f"{cat}.trailingComma",
        cat, "rows have no trailing comma (S9)",
        "[{id@int,name@str}]:(1,Alice),(2,Bob),",
        "parse.trailing_comma")
    err(f"{cat}.emptyRow",
        cat, "rows are never null (S9)",
        "[{id@int}]:(1),,(2)",
        "parse.empty_row")
    add(f"{cat}.spaced",
        cat, "layout around [ { } ] :",
        "[ {id@int} ] : (1) , (2)",
        [{"id": 1}, {"id": 2}])
    add(f"{cat}.multilineIndented",
        cat, "indented multi-line",
        "[{id@int,name@str,active@bool}]:\n  (1, Alice, true),\n  (2, Bob, false)",
        [{"id": 1, "name": "Alice", "active": True},
         {"id": 2, "name": "Bob", "active": False}])

    # Auto-generate 50 rows
    rows = ",".join(f"({i},user_{i:03d},{('true' if i%2 else 'false')})" for i in range(50))
    add(f"{cat}.fifty.rows",
        cat, "50 rows",
        f"[{{id@int,name@str,active@bool}}]:{rows}",
        [{"id": i, "name": f"user_{i:03d}", "active": (i % 2 == 1)} for i in range(50)])

# ---------------------------------------------------------------------------
# 5. Nested structures
# ---------------------------------------------------------------------------

def gen_nested():
    cat = "nested"
    add(f"{cat}.objectInObject",
        cat, "addr@{...}",
        "{name@str,addr@{city@str,zip@int}}:(Alice,(NYC,10001))",
        {"name": "Alice", "addr": {"city": "NYC", "zip": 10001}})
    add(f"{cat}.arrayInObject",
        cat, "scores@[int]",
        "{name@str,scores@[int]}:(Alice,[90,85,92])",
        {"name": "Alice", "scores": [90, 85, 92]})
    add(f"{cat}.arrayObjectsInObject",
        cat, "users@[{...}]",
        "{team@str,users@[{id@int,name@str}]}:(Dev,[(1,Alice),(2,Bob)])",
        {"team": "Dev", "users": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}]})
    add(f"{cat}.deep",
        cat, "deeply nested",
        "{a@{b@{c@{d@int}}}}:((((42))))",
        {"a": {"b": {"c": {"d": 42}}}})
    add(f"{cat}.complexBig",
        cat, "company example",
        "{company@str,employees@[{id@int,name@str,skills@[str]}],active@bool}:(ACME,[(1,Alice,[rust,go]),(2,Bob,[python])],true)",
        {"company": "ACME",
         "employees": [{"id": 1, "name": "Alice", "skills": ["rust", "go"]},
                       {"id": 2, "name": "Bob",   "skills": ["python"]}],
         "active": True})
    add(f"{cat}.arrayOfArrays",
        cat, "array of arrays in field",
        "{m@[[int]]}:([[1,2],[3,4]])",
        {"m": [[1, 2], [3, 4]]})

# ---------------------------------------------------------------------------
# 6. Plain arrays
# ---------------------------------------------------------------------------

def gen_plain_arrays():
    cat = "arrays.plain"
    add(f"{cat}.empty",   cat, "empty array",       "[]",           [])
    add(f"{cat}.ints",    cat, "int array",         "[1,2,3]",      [1, 2, 3])
    add(f"{cat}.floats",  cat, "float array",       "[1.0,2.5,3.25]", [1.0, 2.5, 3.25])
    add(f"{cat}.strings", cat, "plain strings",     "[a,b,c]",      ["a", "b", "c"])
    add(f"{cat}.mixed",   cat, "mixed types",       "[1,hello,true,3.14]", [1, "hello", True, 3.14])
    add(f"{cat}.nested",  cat, "nested arrays",     "[[1,2],[3,4]]", [[1, 2], [3, 4]])
    err(f"{cat}.trailingComma", cat, "no trailing comma", "[1,2,3,]", "parse.empty_slot")
    add(f"{cat}.emptySpaced", cat, "[ ] is empty",      "[ ]",          [])
    err(f"{cat}.twoBlanks",   cat, "[,] has blank elements", "[,]",     "parse.empty_slot")
    add(f"{cat}.twoNulls",    cat, "[_,_] is two nulls", "[_,_]",       [None, None])
    add(f"{cat}.singleNull",  cat, "[_] is one null",   "[_]",          [None])
    add(f"{cat}.nullWord", cat, "[null] holds the string null", "[null]", ["null"])
    err(f"{cat}.leadingComma", cat, "no leading comma", "[,1]",         "parse.empty_slot")
    add(f"{cat}.leadingNull", cat, "[_,1] leading null", "[_,1]",       [None, 1])
    add(f"{cat}.singletonString", cat, "single string", "[hello]",   ["hello"])
    add(f"{cat}.boolArray", cat, "bool array",      "[true,false,true]", [True, False, True])
    add(f"{cat}.sparseNull", cat, "null in the middle", "[1,_,3]",    [1, None, 3])
    err(f"{cat}.doubleComma", cat, "[1,,3] has a blank element", "[1,,3]", "parse.empty_slot")
    add(f"{cat}.colonIsContent", cat, "without a map binding : is content", "[a:1,12:30]", ["a:1", "12:30"])
    add(f"{cat}.size200",  cat, "200-element ints",
        "[" + ",".join(str(i) for i in range(200)) + "]",
        list(range(200)))

# ---------------------------------------------------------------------------
# 7. Whitespace / multi-line / formatting
# ---------------------------------------------------------------------------

def gen_whitespace():
    cat = "whitespace"
    add(f"{cat}.schemaSpaces",
        cat, "spaces inside schema",
        "{ id @ int , name @ str }:(1, Alice)",
        {"id": 1, "name": "Alice"})
    add(f"{cat}.dataSpaceTrim",
        cat, "spaces around plain string trimmed",
        "{name@str}:(   Alice   )",
        {"name": "Alice"})
    add(f"{cat}.dataSpaceQuoted",
        cat, "spaces preserved in quoted",
        '{name@str}:("   Alice   ")',
        {"name": "   Alice   "})
    add(f"{cat}.crlf",
        cat, "CRLF line endings",
        "[{id@int,name@str}]:\r\n  (1,Alice),\r\n  (2,Bob)",
        [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}])
    add(f"{cat}.tabIndent",
        cat, "tab indentation",
        "[{id@int,name@str}]:\n\t(1,Alice),\n\t(2,Bob)",
        [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}])
    add(f"{cat}.leadingDocWs",
        cat, "leading document whitespace",
        "   \n  {id@int}:(1)",
        {"id": 1})
    add(f"{cat}.trailingDocWs",
        cat, "trailing document whitespace",
        "{id@int}:(1)\n   \n",
        {"id": 1})

# ---------------------------------------------------------------------------
# 8. Comments
# ---------------------------------------------------------------------------

def gen_comments():
    cat = "comments"
    add(f"{cat}.leading",
        cat, "leading block comment",
        "/* hello */ {id@int}:(1)",
        {"id": 1})
    add(f"{cat}.trailing",
        cat, "trailing block comment",
        "{id@int}:(1) /* tail */",
        {"id": 1})
    add(f"{cat}.between",
        cat, "comment in schema",
        "{id@int /* pk */, name@str}:(1,Alice)",
        {"id": 1, "name": "Alice"})
    add(f"{cat}.multiline",
        cat, "multiline comment",
        "/*\n  doc\n*/\n{id@int}:(1)",
        {"id": 1})
    add(f"{cat}.insideTuple",
        cat, "comments are layout inside tuples",
        "{a@int,b@int}:(1, /* b */ 2)",
        {"a": 1, "b": 2})
    add(f"{cat}.afterPlainString",
        cat, "/* ends a plain string",
        "{a,b}:(x /* c */,y/*d*/)",
        {"a": "x", "b": "y"})
    add(f"{cat}.insideArray",
        cat, "comments inside arrays",
        "[/* first */ 1, 2 /* last */]",
        [1, 2])
    add(f"{cat}.special",
        cat, "+, emoji and stars inside a comment",
        "/* a+b 😀 ** */{a}:(1)",
        {"a": 1})
    add(f"{cat}.starsOnly",
        cat, "/***/ is a complete comment",
        "/***/{a}:(1)",
        {"a": 1})
    err(f"{cat}.splitsPlainString",
        cat, "a comment cannot sit inside a plain string",
        "{a}:(x/*c*/y)",
        "parse.unexpected")
    err(f"{cat}.nested",
        cat, "comments do not nest",
        "/* /* */ */{a}:(1)",
        "parse.unexpected")
    add(f"{cat}.betweenRows",
        cat, "comment between rows",
        "[{id@int}]:(1) /* row1 */ ,(2)",
        [{"id": 1}, {"id": 2}])

# ---------------------------------------------------------------------------
# 9. Trailing-comma vs null semantics
# ---------------------------------------------------------------------------

def gen_commas():
    cat = "commas"
    err(f"{cat}.trail",
        cat, "(1,2,) has a blank element",
        "{a@int,b@int}:(1,2,)",
        "parse.empty_slot")
    err(f"{cat}.trailBlank",
        cat, "(1,) has a blank element",
        "{a@int,b@int}:(1,)",
        "parse.empty_slot")
    add(f"{cat}.trailIsNull",
        cat, "final null is written _",
        "{a@int,b@int}:(1,_)",
        {"a": 1, "b": None})
    err(f"{cat}.onlyComma",
        cat, "(,) has blank elements",
        "{a@int,b@int}:(,)",
        "parse.empty_slot")
    add(f"{cat}.twoNulls",
        cat, "(_,_) is two nulls",
        "{a@int,b@int}:(_,_)",
        {"a": None, "b": None})
    err(f"{cat}.emptyTupleOneField",
        cat, "() has zero elements, schema has one",
        "{a@int}:()",
        "parse.field_count")
    err(f"{cat}.emptyTupleTwoFields",
        cat, "() has zero elements, schema has two",
        "{a@int,b@int}:()",
        "parse.field_count")
    err(f"{cat}.consec",
        cat, "consecutive commas are an error",
        "{a@int,b@int,c@int}:(1,,3)",
        "parse.empty_slot")
    add(f"{cat}.middleNull",
        cat, "null in the middle is written _",
        "{a@int,b@int,c@int}:(1,_,3)",
        {"a": 1, "b": None, "c": 3})
    err(f"{cat}.leading",
        cat, "leading comma is an error",
        "{a@int,b@int}:(,1)",
        "parse.empty_slot")
    add(f"{cat}.allNull",
        cat, "all nulls",
        "{a@int,b@int,c@int}:(_,_,_)",
        {"a": None, "b": None, "c": None})
    add(f"{cat}.spacedNull",
        cat, "layout around _",
        "{a@int,b@int}:( _ , 2 )",
        {"a": None, "b": 2})
    add(f"{cat}.nestedNull",
        cat, "_ for a whole nested object or array",
        "{a@{x,y},b@[int]}:(_,_)",
        {"a": None, "b": None})

# ---------------------------------------------------------------------------
# 10. Errors
# ---------------------------------------------------------------------------

def gen_errors():
    cat = "errors"
    err(f"{cat}.unclosedQuote",
        cat, "unterminated quoted string",
        '{a@str}:("hello)',
        "lex.unterminated_string")
    err(f"{cat}.unclosedTuple",
        cat, "missing close paren",
        "{a@int,b@int}:(1,2",
        "parse.unclosed_tuple")
    err(f"{cat}.unclosedSchema",
        cat, "missing close brace",
        "{a@int,b@int:(1,2)",
        "parse.unclosed_schema")
    err(f"{cat}.unclosedComment",
        cat, "unterminated comment",
        "/* nope {a@int}:(1)",
        "lex.unterminated_comment")
    err(f"{cat}.tooMany",
        cat, "too many values",
        "{a@int,b@int}:(1,2,3)",
        "parse.field_count")
    err(f"{cat}.tooFew",
        cat, "too few values",
        "{a@int,b@int}:(1)",
        "parse.field_count")
    err(f"{cat}.bareTuple",
        cat, "bare tuple at top",
        "(1,2,3)",
        "parse.bare_tuple")
    err(f"{cat}.missingColon",
        cat, "missing : after schema",
        "{a@int,b@int}(1,2)",
        "parse.missing_colon")
    err(f"{cat}.invalidEscape",
        cat, "invalid escape sequence",
        r'{a@str}:("a\xb")',
        "lex.bad_escape")
    err(f"{cat}.emptyDocument",
        cat, "an empty document is not valid",
        "",
        "parse.empty")
    err(f"{cat}.blankDocument",
        cat, "a whitespace/comment-only document is not valid",
        "  /* c */ \n",
        "parse.empty")
    err(f"{cat}.schemaTrailingComma",
        cat, "schema fields have no trailing comma",
        "{a,b,}:(1,2)",
        "parse.trailing_comma")
    err(f"{cat}.duplicateField",
        cat, "duplicate field name (S6)",
        "{a,a}:(1,2)",
        "semantic.S6.duplicate_field")
    err(f"{cat}.duplicateQuotedField",
        cat, "duplicate after unescaping (S6)",
        '{a,"a"}:(1,2)',
        "semantic.S6.duplicate_field")
    err(f"{cat}.typeUppercase",
        cat, "type names are case-sensitive",
        "{a@INT}:(1)",
        "parse.bad_type")
    err(f"{cat}.unknownType",
        cat, "unknown scalar type",
        "{a@integer}:(1)",
        "parse.bad_type")
    err(f"{cat}.intHintFloat",
        cat, "@int rejects a fractional literal",
        "{a@int}:(1.5)",
        "type.coercion")
    err(f"{cat}.intHintExp",
        cat, "@int rejects an exponent literal",
        "{a@int}:(1e3)",
        "type.coercion")
    err(f"{cat}.floatOverflow",
        cat, "float literal overflowing to infinity (S4)",
        "1e309",
        "semantic.S4.overflow")
    err(f"{cat}.intHintNullWord",
        cat, "null is a string, so @int rejects it (S3)",
        "{a@int}:(null)",
        "type.coercion")
    err(f"{cat}.boolHintNullWord",
        cat, "null is a string, so @bool rejects it (S3)",
        "{a@bool}:(null)",
        "type.coercion")
    err(f"{cat}.intHintLeadingZero",
        cat, "007 is a string, so @int rejects it (S3)",
        "{a@int}:(007)",
        "type.coercion")
    err(f"{cat}.floatHintLeadingZero",
        cat, "01.5 is a string, so @float rejects it (S3)",
        "{a@float}:(01.5)",
        "type.coercion")
    err(f"{cat}.intHintSpacedDigits",
        cat, "4 2 is the string '4 2', not an int (S3)",
        "{a@int}:(4 2)",
        "type.coercion")
    err(f"{cat}.twoDocuments",
        cat, "only one top-level form",
        "{a}:(1)\n{a}:(2)",
        "parse.trailing")
    err(f"{cat}.objectBeforeMoreTuples",
        cat, "single-object form takes exactly one tuple",
        "{a}:(1),(2)",
        "parse.trailing")
    err(f"{cat}.typeMismatch",
        cat, "string in @int field",
        "{a@int}:(hello)",
        "type.coercion")
    err(f"{cat}.boolWrongCase",
        cat, "True (capitalised) is a string, not boolean",
        "{a@bool}:(True)",
        "type.coercion")

# ---------------------------------------------------------------------------
# 11. Parameterised int/float ranges
# ---------------------------------------------------------------------------

def gen_numeric_sweep():
    cat = "primitives.numeric"
    int_values = [0, 1, -1, 10, -10, 127, -128, 32767, -32768, 2147483647, -2147483648,
                  9223372036854775806, -9223372036854775807, 100, 1000, 100000, 1000000]
    for v in int_values:
        add(f"{cat}.int.{v}", cat, f"int {v} in tuple",
            f"{{x@int}}:({v})", {"x": v})
    floats = [0.0, 1.0, -1.0, 0.5, -0.5, 3.14, -3.14, 2.5, 100.25, -1000.125, 0.125, 1.5, 99.99]
    for v in floats:
        add(f"{cat}.float.{str(v).replace('.','_').replace('-','m')}",
            cat, f"float {v} in tuple",
            f"{{x@float}}:({v})", {"x": v})

# ---------------------------------------------------------------------------
# 12. String-shape sweep
# ---------------------------------------------------------------------------

def gen_string_shapes():
    cat = "strings.shape"
    cases = [
        ("ascii_lower", "hello",           "hello"),
        ("ascii_upper", "HELLO",           "HELLO"),
        ("ascii_mixed", "Hello",           "Hello"),
        ("with_dash",   "a-b-c",           "a-b-c"),
        ("with_dot",    "file.ext",        "file.ext"),
        ("with_slash",  "path/to/file",    "path/to/file"),
        ("with_eq",     "a=b",             "a=b"),
        ("with_amp",    "a&b",             "a&b"),
        ("with_pct",    "100%",            "100%"),
        ("with_plus",   "a+b",             "a+b"),
        ("with_star",   "a*b",             "a*b"),
        ("with_q",      "a?b",             "a?b"),
        ("with_excl",   "wow!",            "wow!"),
        ("with_hash",   "#tag",            "#tag"),
        ("with_dollar", "$amount",         "$amount"),
        ("emoji",       '"🚀"',             "🚀"),
        ("cjk_kr",      '"한국어"',          "한국어"),
        ("cjk_jp",      '"日本語"',          "日本語"),
        ("rtl_ar",      '"العربية"',       "العربية"),
        ("mixed_unicode", '"Hi 🌍 안녕"',    "Hi 🌍 안녕"),
    ]
    for name, lit, val in cases:
        add(f"{cat}.{name}", cat, f"string shape {name}",
            f"{{x@str}}:({lit})", {"x": val})

# ---------------------------------------------------------------------------
# 13. Optional / nullable sweep
# ---------------------------------------------------------------------------

def gen_optionals():
    cat = "optionals"
    add(f"{cat}.someInt",  cat, "Some(int)",  "{x@int}:(7)",   {"x": 7})
    add(f"{cat}.noneInt",  cat, "None(int)",  "{x@int}:(_)",   {"x": None})
    add(f"{cat}.someStr",  cat, "Some(str)",  "{x@str}:(hi)",  {"x": "hi"})
    add(f"{cat}.noneStr",  cat, "None(str)",  "{x@str}:(_)",   {"x": None})
    add(f"{cat}.emptyStrSome", cat, "explicit empty string is some",
        '{x@str}:("")', {"x": ""})
    add(f"{cat}.middleNone", cat, "middle field is null",
        "{a@int,b@int,c@int}:(1,_,3)",
        {"a": 1, "b": None, "c": 3})

# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 14. Bulk row sweep — array-of-objects with N in {1..30}
# ---------------------------------------------------------------------------

def gen_bulk_rows():
    cat = "objects.array.bulk"
    for n in range(1, 31):
        rows = ",".join(f"({i},u{i})" for i in range(n))
        add(f"{cat}.n{n:02d}", cat, f"{n} rows",
            f"[{{id@int,name@str}}]:{rows}",
            [{"id": i, "name": f"u{i}"} for i in range(n)])

# ---------------------------------------------------------------------------
# 15. Plain-array length sweep
# ---------------------------------------------------------------------------

def gen_array_lengths():
    cat = "arrays.length"
    for n in [1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 100]:
        items = list(range(n))
        text = "[" + ",".join(str(i) for i in items) + "]"
        add(f"{cat}.int.n{n}", cat, f"int array len={n}", text, items)
    for n in [1, 2, 4, 8, 16, 32]:
        items = [f"s{i}" for i in range(n)]
        text = "[" + ",".join(items) + "]"
        add(f"{cat}.str.n{n}", cat, f"str array len={n}", text, items)

# ---------------------------------------------------------------------------
# 16. Schema width sweep — object with k fields
# ---------------------------------------------------------------------------

def gen_object_widths():
    cat = "objects.width"
    for k in [1, 2, 3, 4, 5, 8, 12, 16, 24, 32]:
        fields = ",".join(f"f{i}@int" for i in range(k))
        values = ",".join(str(i * 7) for i in range(k))
        add(f"{cat}.k{k:02d}", cat, f"{k}-field object",
            f"{{{fields}}}:({values})",
            {f"f{i}": i * 7 for i in range(k)})

# ---------------------------------------------------------------------------
# 17. Nesting-depth sweep
# ---------------------------------------------------------------------------

def gen_depth():
    cat = "nested.depth"
    for d in range(1, 9):
        schema = "{a@" + "{a@" * (d - 1) + "int" + "}" * d
        data = "(" * d + "1" + ")" * d
        text = f"{schema}:{data}"
        # build expected
        v: Any = 1
        for _ in range(d):
            v = {"a": v}
        add(f"{cat}.d{d}", cat, f"depth={d}", text, v)
    # Nesting limit (canonical C13 / SPEC 9.1): depth 128 must be accepted.
    d = 128
    schema = "{a@" * (d - 1) + "{a@int" + "}" * d
    data = "(" * d + "1" + ")" * d
    v = 1
    for _ in range(d):
        v = {"a": v}
    add(f"{cat}.d128", cat, "depth=128 (the nesting limit) is accepted",
        f"{schema}:{data}", v)
    arr: Any = []
    for _ in range(d - 1):
        arr = [arr]
    add(f"{cat}.array128", cat, "array depth=128 is accepted",
        "[" * d + "]" * d, arr)

# ---------------------------------------------------------------------------
# 18. Quoted vs unquoted equivalence
# ---------------------------------------------------------------------------

def gen_quoted_equiv():
    cat = "strings.quotedEquiv"
    pairs = [
        ("hello", '"hello"', "hello"),
        ("hello world", '"hello world"', "hello world"),
        ("abc", '"abc"', "abc"),
        ("with-dash", '"with-dash"', "with-dash"),
    ]
    for i, (plain, quoted, expected) in enumerate(pairs):
        add(f"{cat}.unquoted.{i}", cat, f"unquoted {plain!r}",
            f"{{x@str}}:({plain})", {"x": expected})
        add(f"{cat}.quoted.{i}",   cat, f"quoted {quoted!r}",
            f"{{x@str}}:({quoted})", {"x": expected})

# ---------------------------------------------------------------------------
# 19. Mixed null / value patterns over 5-field schema
# ---------------------------------------------------------------------------

def gen_null_patterns():
    cat = "objects.nullPatterns"
    for mask in range(32):
        bits = [(mask >> i) & 1 for i in range(5)]
        vals = []
        expected = {}
        for i, bit in enumerate(bits):
            field = f"f{i}"
            if bit:
                vals.append(str(i + 1))
                expected[field] = i + 1
            else:
                vals.append("_")
                expected[field] = None
        schema = ",".join(f"f{i}@int" for i in range(5))
        text = f"{{{schema}}}:({','.join(vals)})"
        add(f"{cat}.m{mask:02d}", cat, f"null-mask {mask:05b}", text, expected)


# ---------------------------------------------------------------------------
# 20. Maps (S11)
# ---------------------------------------------------------------------------

def gen_maps():
    cat = "maps"
    add(f"{cat}.basic", cat, "str -> int map",
        "{user@str,attrs@[str:int]}:(Alice,[age:30,score:95])",
        {"user": "Alice", "attrs": {"age": 30, "score": 95}})
    add(f"{cat}.empty", cat, "[] is the empty map",
        "{attrs@[str:int]}:([])",
        {"attrs": {}})
    add(f"{cat}.single", cat, "one entry",
        "{attrs@[str:str]}:([lang:zh])",
        {"attrs": {"lang": "zh"}})
    add(f"{cat}.spaced", cat, "layout around : and ,",
        "{attrs@[str:int]}:([ age : 30 , score:95 ])",
        {"attrs": {"age": 30, "score": 95}})
    add(f"{cat}.keyWithSpace", cat, "plain key with internal space",
        "{pop@[str:int]}:([New York:8,Los Angeles:4])",
        {"pop": {"New York": 8, "Los Angeles": 4}})
    add(f"{cat}.quotedKey", cat, "a key containing : must be quoted",
        '{m@[str:int]}:(["12:30":1,"a,b":2])',
        {"m": {"12:30": 1, "a,b": 2}})
    add(f"{cat}.valueWithColon", cat, "the first : splits; the value may contain :",
        "{m@[str:str]}:([start:12:30,url:https://a.com])",
        {"m": {"start": "12:30", "url": "https://a.com"}})
    add(f"{cat}.numericStrKey", cat, "@[str:...] keys take the token text",
        "{m@[str:int]}:([1:10,007:20])",
        {"m": {"1": 10, "007": 20}})
    add(f"{cat}.intKey", cat, "int keys (shown as decimal text)",
        "{m@[int:str]}:([1:one,-2:minus two])",
        {"m": {"1": "one", "-2": "minus two"}})
    add(f"{cat}.nullValue", cat, "_ is a null value",
        "{m@[str:int]}:([a:_,b:2])",
        {"m": {"a": None, "b": 2}})
    add(f"{cat}.nullMap", cat, "_ for the whole map",
        "{m@[str:int]}:(_)",
        {"m": None})
    add(f"{cat}.structValue", cat, "struct values",
        "{pts@[str:{x@int,y@int}]}:([a:(1,2),b:(3,4)])",
        {"pts": {"a": {"x": 1, "y": 2}, "b": {"x": 3, "y": 4}}})
    add(f"{cat}.arrayValue", cat, "array values",
        "{m@[str:[int]]}:([a:[1,2],b:[]])",
        {"m": {"a": [1, 2], "b": []}})
    add(f"{cat}.mapValue", cat, "map of maps",
        "{m@[str:[str:int]]}:([a:[x:1],b:[]])",
        {"m": {"a": {"x": 1}, "b": {}}})
    add(f"{cat}.arrayOfMaps", cat, "array of maps",
        "{m@[[str:int]]}:([[a:1],[b:2,c:3]])",
        {"m": [{"a": 1}, {"b": 2, "c": 3}]})
    add(f"{cat}.untyped", cat, "@[:] untyped map: keys and values by S2; values may mix kinds",
        "{m@[:]}:([a:1,b:x,c:true])",
        {"m": {"a": 1, "b": "x", "c": True}})
    add(f"{cat}.untypedIntKeys", cat, "@[:] with integer keys only",
        "{m@[:]}:([1:x,-2:y])",
        {"m": {"1": "x", "-2": "y"}})
    add(f"{cat}.untypedQuotedNumericKey", cat, "a quoted \"1\" is a string key, like a",
        '{m@[:]}:([a:1,"1":2])',
        {"m": {"a": 1, "1": 2}})
    add(f"{cat}.strKeyTypeNumericLooking", cat, "@[str:] reads 1 as the string key \"1\"",
        "{m@[str:]}:([a:x,1:y])",
        {"m": {"a": "x", "1": "y"}})
    add(f"{cat}.valueTypeOnly", cat, "@[:int] untyped key",
        "{m@[:int]}:([a:1])",
        {"m": {"a": 1}})
    add(f"{cat}.inRows", cat, "maps inside rows",
        "[{id@int,tags@[str:str]}]:(1,[env:prod]),(2,[])",
        [{"id": 1, "tags": {"env": "prod"}}, {"id": 2, "tags": {}}])
    add(f"{cat}.comments", cat, "comments are layout inside maps",
        "{m@[str:int]}:([a /* k */ : /* v */ 1])",
        {"m": {"a": 1}})
    err(f"{cat}.duplicateKey", cat, "duplicate key",
        "{m@[str:int]}:([a:1,a:2])",
        "semantic.S11.duplicate_key")
    err(f"{cat}.duplicateAfterResolve", cat, "1 and \"1\" are the same str key",
        '{m@[str:int]}:([1:1,"1":2])',
        "semantic.S11.duplicate_key")
    err(f"{cat}.nullKey", cat, "_ is not a valid key",
        "{m@[str:int]}:([_:1])",
        "semantic.S11.bad_key")
    err(f"{cat}.boolKeyUntyped", cat, "untyped key true is a boolean, not allowed",
        "{m@[:]}:([true:1])",
        "semantic.S11.bad_key")
    err(f"{cat}.floatKeyUntyped", cat, "untyped key 1.5 is a float, not allowed",
        "{m@[:]}:([1.5:1])",
        "semantic.S11.bad_key")
    err(f"{cat}.mixedIntThenStr", cat, "S11: integer key then string key",
        '{m@[:]}:([1:x,"1":y])',
        "semantic.S11.mixed_keys")
    err(f"{cat}.mixedStrThenInt", cat, "S11: string keys then an integer key",
        "{m@[:]}:([a:1,b:x,1:true])",
        "semantic.S11.mixed_keys")
    err(f"{cat}.mixedIntThenBare", cat, "S11: integer key then plain string key",
        "{m@[:]}:([1:x,a:y])",
        "semantic.S11.mixed_keys")
    err(f"{cat}.mixedValueTypeOnly", cat, "S11: @[:int] keys still must agree",
        "{m@[:int]}:([a:1,2:3])",
        "semantic.S11.mixed_keys")
    err(f"{cat}.intKeyNotInt", cat, "@[int:...] rejects a non-integer key",
        "{m@[int:str]}:([a:x])",
        "type.coercion")
    err(f"{cat}.valueTypeMismatch", cat, "value must satisfy the value type",
        "{m@[str:int]}:([a:x])",
        "type.coercion")
    err(f"{cat}.entryWithoutColon", cat, "a map entry needs key:value",
        "{m@[str:int]}:([1,2])",
        "semantic.S11.not_map")
    err(f"{cat}.blankEntry", cat, "no blank entries",
        "{m@[str:int]}:([a:1,,b:2])",
        "parse.empty_slot")
    err(f"{cat}.trailingComma", cat, "no trailing comma",
        "{m@[str:int]}:([a:1,])",
        "parse.empty_slot")
    err(f"{cat}.missingValue", cat, "a null value is written _",
        "{m@[str:int]}:([a:])",
        "semantic.S11.not_map")
    err(f"{cat}.bareColonKey", cat, "plain key cannot be empty",
        "{m@[str:int]}:([:1])",
        "semantic.S11.not_map")
    err(f"{cat}.mapWithoutBinding", cat, "a map value needs a map binding (S8)",
        "{m@[]}:([a:(1)])",
        "semantic.S11.not_map")
    err(f"{cat}.topLevel", cat, "a map is never a top-level form",
        "[a:(1)]",
        "parse.unexpected")
    err(f"{cat}.badKeyType", cat, "key type must be str or int",
        "{m@[float:int]}:([])",
        "parse.bad_type")
    err(f"{cat}.structKeyType", cat, "key type cannot be a struct",
        "{m@[{x}:int]}:([])",
        "parse.bad_type")

# =============================================================================
# Encode (round-trip) cases
# =============================================================================
#
# Each case provides a JSON-serialisable value. The runner must verify that
# `decode(encode(value))` deep-equals `value`. Implementations are free to
# choose any quoting / escaping strategy that preserves the value; we do NOT
# require byte-exact output across implementations.
#
# Why this catches real bugs that the decode-only suite cannot:
#
#   * If an encoder emits the string "42" without quoting, a downstream
#     decoder will read the integer 42 — round-trip BROKEN.
#   * If an encoder emits the string "{x}" without quoting, an untyped
#     decoder will see a schema header (or a bare-tuple error) — round-trip
#     BROKEN. (asun-rs has this exact bug; see simd.rs special-char list.)
#   * If an encoder emits the string "" as nothing, the decoder reads
#     null (or array element absence) — round-trip BROKEN.
#   * Strings containing structural chars (`,`, `(`, `)`, `[`, `]`, `@`,
#     `"`, `\`) inside a plain array become parser ambiguities.

def gen_encode_strings_lookalike():
    """Strings that, if emitted bare, would be parsed as a different type."""
    cat = "encode.string.lookalike"
    cases: list[tuple[str, str, str]] = [
        # int-like
        ("zero",            "string '0'",      "0"),
        ("posInt",          "string '1'",      "1"),
        ("smallPos",        "string '42'",     "42"),
        ("negInt",          "string '-7'",     "-7"),
        ("negZero",         "string '-0'",     "-0"),
        ("longInt",         "20-digit int str","12345678901234567890"),
        ("plusSign",        "string '+5' (not a valid number, but starts oddly)", "+5"),
        ("leadingZero",     "string '007'",    "007"),
        # float-like
        ("zeroFloat",       "string '0.0'",    "0.0"),
        ("negZeroFloat",    "string '-0.0'",   "-0.0"),
        ("pi",              "string '3.14'",   "3.14"),
        ("scientific",      "string '1e10'",   "1e10"),
        ("scientificCap",   "string '1E10'",   "1E10"),
        ("scientificNeg",   "string '1.5e-3'", "1.5e-3"),
        ("noLeadDigit",     "string '.5'",     ".5"),
        ("trailingDot",     "string '5.'",     "5."),
        ("twoDots",         "string '1.2.3'",  "1.2.3"),
        # bool / null lookalikes
        ("bareTrue",        "string 'true'",   "true"),
        ("bareFalse",       "string 'false'",  "false"),
        ("capTrue",         "string 'True'",   "True"),
        ("upTrue",          "string 'TRUE'",   "TRUE"),
        ("yes",             "string 'yes'",    "yes"),
        ("no",              "string 'no'",     "no"),
        ("bareNull",        "string 'null'",   "null"),
        ("underscore",      "string '_'",      "_"),
        ("underscoreWord",  "string '_x'",     "_x"),
        ("capNull",         "string 'Null'",   "Null"),
        ("nilStr",          "string 'nil'",    "nil"),
        ("none",            "string 'None'",   "None"),
        # decoder-fallback edge cases (from the existing decode suite)
        ("dashSpaceDigit",  "string '- 5'",    "- 5"),
        ("dashWord",        "string '-foo'",   "-foo"),
        ("digitsThenWord",  "string '123abc'", "123abc"),
        ("digitsThenSpace", "string '123 abc'","123 abc"),
    ]
    for sub, desc, val in cases:
        add_enc(f"{cat}.{sub}", cat, desc, val)


def gen_encode_strings_whitespace():
    """Strings made entirely of, or surrounded by, whitespace.

    SPEC §S2: unquoted plain strings are trimmed. So a string like " hi "
    can only round-trip if the encoder QUOTES it.
    """
    cat = "encode.string.whitespace"
    cases: list[tuple[str, str, str]] = [
        ("empty",         "empty string",                 ""),
        ("spaceOnly",     "single space",                 " "),
        ("spaces",        "two spaces",                   "  "),
        ("tabOnly",       "single tab",                   "\t"),
        ("newlineOnly",   "single newline",               "\n"),
        ("crOnly",        "single carriage return",       "\r"),
        ("leadingSpace",  "leading space",                " hi"),
        ("trailingSpace", "trailing space",               "hi "),
        ("bothSpace",     "leading and trailing space",   " hi "),
        ("doubleBoth",    "double leading/trailing",      "  hi  "),
        ("internalTab",   "internal tab",                 "a\tb"),
        ("internalNL",    "internal newline",             "a\nb"),
        ("internalCR",    "internal CR",                  "a\rb"),
        ("internalSpace", "internal space (bare-OK)",     "a b"),
    ]
    for sub, desc, val in cases:
        add_enc(f"{cat}.{sub}", cat, desc, val)


def gen_encode_strings_structural():
    """Strings containing ASUN structural chars (`,()[]{}@"\\:<>`)."""
    cat = "encode.string.structural"
    cases: list[tuple[str, str, str]] = [
        # single structural chars
        ("comma",       "string ','",          ","),
        ("lparen",      "string '('",          "("),
        ("rparen",      "string ')'",          ")"),
        ("lbracket",    "string '['",          "["),
        ("rbracket",    "string ']'",          "]"),
        ("lbrace",      "string '{'",          "{"),
        ("rbrace",      "string '}'",          "}"),
        ("at",          "string '@'",          "@"),
        ("colon",       "string ':'",          ":"),
        ("lt",          "string '<'",          "<"),
        ("gt",          "string '>'",          ">"),
        ("dquote",      "string '\"'",         '"'),
        ("backslash",   "string '\\\\'",       "\\"),
        ("slashStar",   "string '/*'",         "/*"),
        ("starSlash",   "string '*/'",         "*/"),
        # combinations
        ("commaInWord", "string 'a,b'",        "a,b"),
        ("parenInWord", "string 'a(b)c'",      "a(b)c"),
        ("brackInWord", "string 'a[b]c'",      "a[b]c"),
        ("braceInWord", "string 'a{b}c'",      "a{b}c"),
        ("atInWord",    "string 'x@int'",      "x@int"),
        # whole-string mimicry of structural forms
        ("looksLikeBareTuple",     "string '(1,2,3)'",      "(1,2,3)"),
        ("looksLikeArray",         "string '[1,2,3]'",      "[1,2,3]"),
        ("looksLikeSchemaHead",    "string '{x}'",          "{x}"),
        ("looksLikeStruct",        "string '{a}:(1)'",      "{a}:(1)"),
        ("looksLikeVecStruct",     "string '[{a}]:(1)'",    "[{a}]:(1)"),
        ("looksLikeSchemaWithAt",  "string '{x@int}'",      "{x@int}"),
        ("emptyParens",            "string '()'",           "()"),
        ("emptyBrackets",          "string '[]'",           "[]"),
        ("emptyBraces",            "string '{}'",           "{}"),
        # would-be comments
        ("commentOpen",            "string starts with /*", "/* not a comment"),
        ("blockComment",           "string '/* x */'",      "/* x */"),
    ]
    for sub, desc, val in cases:
        add_enc(f"{cat}.{sub}", cat, desc, val)


def gen_encode_strings_escape():
    """Strings whose bytes require escape sequences to survive a round-trip."""
    cat = "encode.string.escape"
    cases: list[tuple[str, str, str]] = [
        ("backslash",        "lone backslash",           "\\"),
        ("backslashN",       "literal '\\n' (2 chars)",  "\\n"),
        ("backslashTimes2",  "two backslashes",          "\\\\"),
        ("quote",            "lone double quote",        '"'),
        ("escSeq",           "string '\\\"'",            '\\"'),
        ("nlInside",         "embedded newline",         "line1\nline2"),
        ("crlf",             "embedded CRLF",            "line1\r\nline2"),
        ("tabInside",        "embedded tab",             "col1\tcol2"),
        ("formFeed",         "embedded form feed",       "a\x0cb"),
        ("verticalTab",      "embedded vertical tab",    "a\x0bb"),
        ("backspace",        "embedded backspace",       "a\x08b"),
        ("nullByte",         "embedded NUL",             "a\x00b"),
        ("ctrl01",           "control char U+0001",      "a\x01b"),
        ("ctrl1F",           "control char U+001F",      "a\x1fb"),
        ("del",              "DEL U+007F",               "a\x7fb"),
        # decoder will need this string verbatim:
        ("plainEscaped",     r"string 'a\,b' literal",   "a\\,b"),
    ]
    for sub, desc, val in cases:
        add_enc(f"{cat}.{sub}", cat, desc, val)


def gen_encode_strings_unicode():
    cat = "encode.string.unicode"
    cases: list[tuple[str, str, str]] = [
        ("ascii",         "plain ASCII",            "hello world"),
        ("latin1",        "Latin-1 char 'café'",    "café"),
        ("cjk",           "CJK '中文'",             "中文"),
        ("japanese",      "Japanese '日本語'",      "日本語"),
        ("emoji",         "single emoji",           "🎉"),
        ("emojiZWJ",      "ZWJ family emoji",       "👨\u200d👩\u200d👧"),
        ("flag",          "regional indicator flag","🇺🇸"),
        ("rtl",           "RTL Arabic",             "مرحبا"),
        ("combining",     "combining mark",         "e\u0301"),  # é via combining
        ("bom",           "BOM at start",           "\ufeffhello"),
        ("u0080",         "boundary U+0080",        "\u0080"),
        ("u07FF",         "boundary U+07FF",        "\u07ff"),
        ("u0800",         "boundary U+0800",        "\u0800"),
        ("uFFFF",         "boundary U+FFFF",        "\uffff"),
        ("supplementary", "U+1F600 grinning",       "😀"),
    ]
    for sub, desc, val in cases:
        add_enc(f"{cat}.{sub}", cat, desc, val)


def gen_encode_numbers():
    cat = "encode.number"
    cases: list[tuple[str, str, Any]] = [
        ("intZero",       "0",                       0),
        ("intOne",        "1",                       1),
        ("intNegOne",     "-1",                      -1),
        ("intMaxI32",     "i32 max",                 2147483647),
        ("intMinI32",     "i32 min",                 -2147483648),
        ("intMaxI64",     "i64 max",                 9223372036854775807),
        ("intMinI64",     "i64 min",                 -9223372036854775808),
        ("floatZero",     "0.0",                     0.0),
        ("floatHalf",     "0.5",                     0.5),
        ("floatPi",       "3.141592653589793",       3.141592653589793),
        ("floatNeg",      "-2.5",                    -2.5),
        ("floatBig",      "1e100",                   1e100),
        ("floatSmall",    "1e-100",                  1e-100),
        ("floatTiny",     "5e-324 subnormal",        5e-324),
    ]
    for sub, desc, val in cases:
        add_enc(f"{cat}.{sub}", cat, desc, val)


def gen_encode_bool_null():
    add_enc("encode.bool.true",  "encode.bool", "true",  True)
    add_enc("encode.bool.false", "encode.bool", "false", False)
    add_enc("encode.null.bare",  "encode.null", "null",  None)


def gen_encode_arrays():
    cat = "encode.array"
    add_enc(f"{cat}.empty",       cat, "empty array",        [])
    add_enc(f"{cat}.singleInt",   cat, "[1]",                [1])
    add_enc(f"{cat}.ints",        cat, "[1,2,3]",            [1, 2, 3])
    add_enc(f"{cat}.floats",      cat, "[1.5,2.5]",          [1.5, 2.5])
    add_enc(f"{cat}.bools",       cat, "[true,false]",       [True, False])
    add_enc(f"{cat}.strings",     cat, "['a','b','c']",      ["a", "b", "c"])
    add_enc(f"{cat}.singleNull",  cat, "[null]",             [None])
    add_enc(f"{cat}.nulls",       cat, "[null,null,null]",   [None, None, None])
    add_enc(f"{cat}.mixed",       cat, "[1,'two',true,null]",[1, "two", True, None])
    add_enc(f"{cat}.singleEmpty", cat, "['']",               [""])
    add_enc(f"{cat}.severalEmpty",cat, "['','','']",         ["", "", ""])


def gen_encode_array_of_lookalikes():
    """Arrays containing strings that, if not quoted, would alias other types.

    This is the highest-value cross-language test set: it directly exercises
    the encoder's quoting-discipline contract.
    """
    cat = "encode.array.lookalike"
    cases: list[tuple[str, str, list]] = [
        ("intStrings",      "['1','2','3']",                 ["1", "2", "3"]),
        ("floatStrings",    "['1.5','2.5']",                 ["1.5", "2.5"]),
        ("boolStrings",     "['true','false']",              ["true", "false"]),
        ("nullStrings",     "['null','null']",               ["null", "null"]),
        ("underscoreStrs",  "['_','_']",                     ["_", "_"]),
        ("nullAndUnderscore", "[null,'_']",                  [None, "_"]),
        ("emptyStrings",    "['','','']",                    ["", "", ""]),
        ("commaStrings",    "['a,b','c,d']",                 ["a,b", "c,d"]),
        ("parenStrings",    "['(1)','(2)']",                 ["(1)", "(2)"]),
        ("bracketStrings",  "['[1]','[2]']",                 ["[1]", "[2]"]),
        ("braceStrings",    "['{a}','{b}']",                 ["{a}", "{b}"]),
        ("atStrings",       "['x@int','y@str']",             ["x@int", "y@str"]),
        ("backslashStrs",   "['a\\\\b','c\\\\d']",           ["a\\b", "c\\d"]),
        ("quoteStrs",       "['a\"b']",                      ['a"b']),
        ("nlStrings",       "['line1\\nline2']",             ["line1\nline2"]),
        ("wsStrings",       "[' a ',' b ',' ']",             [" a ", " b ", " "]),
        ("dashStrings",     "['-foo','- 5']",                ["-foo", "- 5"]),
        ("digitWord",       "['123abc','7q']",               ["123abc", "7q"]),
        ("commentLooking",  "['/* x */','y']",               ["/* x */", "y"]),
        ("mixed",           "[1,'1',1.5,'1.5',true,'true']", [1, "1", 1.5, "1.5", True, "true"]),
    ]
    for sub, desc, val in cases:
        add_enc(f"{cat}.{sub}", cat, desc, val)


def gen_encode_nested_arrays():
    cat = "encode.array.nested"
    add_enc(f"{cat}.depth2",     cat, "[[1,2],[3,4]]",         [[1, 2], [3, 4]])
    add_enc(f"{cat}.depth3",     cat, "[[[1]]]",                [[[1]]])
    add_enc(f"{cat}.empties",    cat, "[[],[]]",                [[], []])
    add_enc(f"{cat}.mixedDepth", cat, "[1,[2,3],[],[[4]]]",     [1, [2, 3], [], [[4]]])
    add_enc(f"{cat}.strNested",  cat, "[['a,b'],['c)d']]",      [["a,b"], ["c)d"]])


# ---------------------------------------------------------------------------
# 1.7: column types (S12), schema-less tuples (S13), dynamic int range (S4)
# ---------------------------------------------------------------------------

def gen_v17():
    cat = "columns"
    add(f"{cat}.sameNumber", cat, "S12: a column of numbers",
        "[{zip}]:(90210),(12345)",
        [{"zip": 90210}, {"zip": 12345}])
    add(f"{cat}.sameString", cat, "S12: a quoted and a non-number plain value are both strings",
        '[{zip}]:("90210"),(007)',
        [{"zip": "90210"}, {"zip": "007"}])
    add(f"{cat}.strHint", cat, "S12: @str fixes the kind of every value",
        "[{zip@str}]:(90210),(007)",
        [{"zip": "90210"}, {"zip": "007"}])
    add(f"{cat}.intThenFloat", cat, "S12: integers and floats are both numbers",
        "[{s}]:(87),(95.5)",
        [{"s": 87}, {"s": 95.5}])
    add(f"{cat}.floatThenInt", cat, "S12: floats and integers are both numbers",
        "[{s}]:(95.5),(87)",
        [{"s": 95.5}, {"s": 87}])
    add(f"{cat}.nulls", cat, "S12: _ is allowed in every column",
        "[{v}]:(_),(x),(_),(y)",
        [{"v": None}, {"v": "x"}, {"v": None}, {"v": "y"}])
    add(f"{cat}.allNull", cat, "S12: a column of nulls",
        "[{v}]:(_),(_)",
        [{"v": None}, {"v": None}])
    add(f"{cat}.bools", cat, "S12: a column of booleans",
        "[{b}]:(true),(false),(_)",
        [{"b": True}, {"b": False}, {"b": None}])
    add(f"{cat}.quotedBoolIsString", cat, "S12: \"true\" is a string, like x",
        '[{b}]:("true"),(x)',
        [{"b": "true"}, {"b": "x"}])
    add(f"{cat}.arrayElementsFree", cat, "S12: array elements are not columns",
        "[{t}]:([1,a]),([b,true])",
        [{"t": [1, "a"]}, {"t": ["b", True]}])
    add(f"{cat}.distinctDeclarations", cat, "S12: a.v and b.v are different columns",
        "{a@{v},b@{v}}:((1),(x))",
        {"a": {"v": 1}, "b": {"v": "x"}})
    add(f"{cat}.arrayOfObjects", cat, "S12: one column across array elements",
        "{a@[{v}]}:([(1),(2.5),(_)])",
        {"a": [{"v": 1}, {"v": 2.5}, {"v": None}]})
    add(f"{cat}.mapOfObjects", cat, "S12: one column across map values",
        "{m@[str:{v}]}:([a:(1),b:(2)])",
        {"m": {"a": {"v": 1}, "b": {"v": 2}}})
    add(f"{cat}.nestedInRows", cat, "S12: a nested column across rows",
        "[{p@{v}}]:((x)),((y))",
        [{"p": {"v": "x"}}, {"p": {"v": "y"}}])
    for id_, desc, inp in [
        ("numThenStr",     "number then string",              "[{zip}]:(90210),(007)"),
        ("strThenNum",     "string then number",              "[{zip}]:(007),(90210)"),
        ("numThenQuoted",  "number then quoted string",       '[{zip}]:(90210),("90210")'),
        ("boolThenNum",    "boolean then number",             "[{v}]:(true),(1)"),
        ("strThenBool",    "string then boolean",             "[{v}]:(x),(true)"),
        ("strThenArray",   "string then array",               "[{v}]:(x),([1])"),
        ("arrayThenNum",   "array then number",               "[{v}]:([1]),(2)"),
        ("afterNull",      "the first non-null value decides", "[{v}]:(_),(1),(x)"),
        ("arrayOfObjectsMixed", "one column across array elements", "{a@[{v}]}:([(1),(x)])"),
        ("mapOfObjectsMixed",   "one column across map values",    "{m@[str:{v}]}:([a:(1),b:(x)])"),
        ("nestedInRowsMixed",   "a nested column across rows",     "[{p@{v}}]:((1)),((x))"),
        ("deepInRows",     "a deeper column across rows",     "[{p@{q@{v}}}]:(((1))),(((x)))"),
        ("arrayInRows",    "array-element objects across rows", "[{a@[{v}]}]:([(1)]),([(x)])"),
        ("singleObject",   "two elements of one array field", "{id,a@[{v}]}:(1,[(true),(x)])"),
    ]:
        err(f"{cat}.{id_}", cat, f"S12: {desc}", inp, "semantic.S12.mixed_column")

    cat = "tuples"
    add(f"{cat}.bound", cat, "S13: a tuple under @{...}",
        "{t@{x,y}}:((1,a))",
        {"t": {"x": 1, "y": "a"}})
    for id_, desc, inp in [
        ("topLevelArray", "tuples in a top-level array",        "[(1,a),(2,b)]"),
        ("fieldNoBinding", "a tuple in a field with no binding", "{t}:((1,a))"),
        ("arrayNoElementBinding", "a tuple under @[]",           "{t@[]}:([(1)])"),
        ("mapValueNoSchema", "a tuple as a map value under @[str:]", "{m@[str:]}:([a:(1)])"),
        ("nestedArray", "a tuple inside nested arrays",          "[[(1)]]"),
    ]:
        err(f"{cat}.{id_}", cat, f"S13: {desc}", inp, "semantic.S13.unbound_tuple")

    cat = "intRange"
    add(f"{cat}.maxU64", cat, "S4: 2^64-1 is in the dynamic range",
        "[18446744073709551615]", [18446744073709551615])
    add(f"{cat}.minI64", cat, "S4: -2^63 is in the dynamic range",
        "[-9223372036854775808]", [-9223372036854775808])
    add(f"{cat}.floatHintBig", cat, "S4: under @float a big integer literal is a float",
        "{a@float}:(18446744073709551616)", {"a": 18446744073709551616.0})
    for id_, desc, inp in [
        ("aboveU64", "2^64 is outside the dynamic range",      "[18446744073709551616]"),
        ("belowI64", "-2^63-1 is outside the dynamic range",   "[-9223372036854775809]"),
        ("huge",     "a 23-digit integer",                     "{a}:(99999999999999999999999)"),
    ]:
        err(f"{cat}.{id_}", cat, f"S4: {desc}", inp, "semantic.S4.overflow")


def main():
    gen_bare_values()
    gen_escapes()
    gen_single_object()
    gen_array_of_objects()
    gen_nested()
    gen_plain_arrays()
    gen_whitespace()
    gen_comments()
    gen_commas()
    gen_errors()
    gen_numeric_sweep()
    gen_string_shapes()
    gen_optionals()
    gen_bulk_rows()
    gen_array_lengths()
    gen_object_widths()
    gen_depth()
    gen_quoted_equiv()
    gen_null_patterns()
    gen_maps()
    gen_v17()

    # Encode (round-trip) cases.
    gen_encode_strings_lookalike()
    gen_encode_strings_whitespace()
    gen_encode_strings_structural()
    gen_encode_strings_escape()
    gen_encode_strings_unicode()
    gen_encode_numbers()
    gen_encode_bool_null()
    gen_encode_arrays()
    gen_encode_array_of_lookalikes()
    gen_encode_nested_arrays()

    # Sanity: unique IDs
    seen = set()
    for c in CASES:
        if c["id"] in seen:
            raise SystemExit(f"duplicate id: {c['id']}")
        seen.add(c["id"])

    out_path = os.path.join(os.path.dirname(__file__), "cases.json")
    manifest = {
        "version": 4,  # v4 (1.7): S11 key types, S12 columns, S13 tuples, S4 range
        "spec":    "../docs/SPEC.md",
        "grammar": "GRAMMAR.abnf",
        "count":   len(CASES),
        "cases":   CASES,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"wrote {out_path} ({len(CASES)} cases)")

    # Encode cases — separate manifest, round-trip semantics.
    enc_seen: set[str] = set()
    for c in ENC_CASES:
        if c["id"] in enc_seen:
            raise SystemExit(f"duplicate encode id: {c['id']}")
        enc_seen.add(c["id"])
    enc_path = os.path.join(os.path.dirname(__file__), "encode-cases.json")
    enc_manifest = {
        "version": 3,
        "spec":    "../docs/SPEC.md",
        "grammar": "GRAMMAR.abnf",
        "count":   len(ENC_CASES),
        "semantics": "round-trip",
        "rule":    "decode(encode(value)) deep-equals value",
        "cases":   ENC_CASES,
    }
    with open(enc_path, "w", encoding="utf-8") as f:
        json.dump(enc_manifest, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"wrote {enc_path} ({len(ENC_CASES)} encode cases)")

if __name__ == "__main__":
    main()

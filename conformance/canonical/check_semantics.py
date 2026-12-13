#!/usr/bin/env python3
"""Check ASUN text against GRAMMAR.abnf v1.7: grammar + semantic rules.

Two independent checks, both used by run.py:

1. ABNF derivability with the stock RFC 5234 parser used by
   conformance/runners/abnf/check.py (`abnf_accepts_many`). The `abnf` package
   must be importable, or a Python that has it given via --abnf-python /
   $ASUN_ABNF_PYTHON (default /tmp/abnf-venv/bin/python when present).

2. The semantic rules ABNF cannot express (`analyze`). A small parser walks
   the document *guided by the schema bindings* (S11: whether "[" opens a map
   depends on the binding) and reports:

     S1   tuple element count != schema field count (recursively)
     S3   value does not satisfy its scalar hint (@int/@float/@bool)
     S4   float literal that overflows to infinity
     S5   lone surrogate escape
     S6   duplicate field name in one schema
     S7   a string value that reads back as null/bool/number was not quoted
          (bare token under @str or a str map key, or round-trip shows it)
     S8   a tuple or map in a field without a structural binding
          (@{...}, @[{...}], @[K:V])
     S10  document starts with U+FEFF
     DEPTH  more than 128 brackets open at once (CANONICAL.md C13, S14)
     S11  map key resolving to null/bool/float, duplicate map keys, keys of
          one map with different types under an omitted key type (@[:V]),
          a map value where the binding is not a map type
     S12  a column (one field declaration of a schema, across every tuple
          that uses it) whose non-null values change kind: number (int and
          float), string, boolean, tuple, array, map. Unhinted scalars take
          their kind from S2; a scalar hint fixes it (not tracked)
     S13  a tuple that no schema gives fields (a top-level array element,
          a field or array element without @{...}/@[{...}], ...): untyped
          decoders reject it. In a field it is also S8

   With the case's type and logical value it also decodes the document per
   S2/S3 (untyped resolution + hints) and compares (`RT` issues): a float that
   reads back as an int, a lost -0.0 sign, a map without a map binding, ...

    python3 check_semantics.py 'DOC' ...      # print issues for documents
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import pathlib
import re
import subprocess
import sys

import gen

HERE = pathlib.Path(__file__).resolve().parent
ABNF_CHECK = HERE.parent / "runners" / "abnf" / "check.py"
MAX_DEPTH = 128  # CANONICAL.md C13 / S14
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")
BARE_NAME = re.compile(r"[A-Za-z0-9_]+")
VALUE_STOP = set(',()[]{}"\\')
SCALAR_HINTS = ("int", "float", "str", "bool")


class ParseError(Exception):
    pass


class Tuple(list):
    """A tuple read without a struct binding (field names unknown)."""


class Map(list):
    """A map value: list of (key, value) in text order."""


# ---------------------------------------------------------------------------
# Bindings: None | ("scalar", hint) | ("struct", [(name, binding)])
#           | ("array", binding) | ("map", keytype|None, binding)
# ---------------------------------------------------------------------------


def binding_text(b) -> str:
    if b is None:
        return ""
    if b[0] == "scalar":
        return b[1]
    if b[0] == "struct":
        return "{" + ",".join(n + ("@" + binding_text(fb) if fb else "") for n, fb in b[1]) + "}"
    if b[0] == "array":
        return "[" + binding_text(b[1]) + "]"
    return "[" + (b[1] or "") + ":" + binding_text(b[2]) + "]"


class Parser:
    def __init__(self, text: str):
        self.s = text
        self.i = 0
        self.issues: list[tuple[str, str, str]] = []  # (rule, path, message)
        # S12: (id(schema field list), index) -> (kind, path) of the column's
        # first non-null value; the schema lists live as long as the parser.
        self.columns: dict = {}
        self.mixed_columns: set = set()

    # -- helpers -------------------------------------------------------------
    def err(self, msg):
        raise ParseError(f"at {self.i}: {msg}")

    def issue(self, rule, path, msg):
        self.issues.append((rule, path, msg))

    def peek(self, k=0):
        j = self.i + k
        return self.s[j] if j < len(self.s) else ""

    def eat(self, ch):
        if self.peek() != ch:
            self.err(f"expected {ch!r}, got {self.peek()!r}")
        self.i += 1

    def ows(self):
        s = self.s
        while self.i < len(s):
            c = s[self.i]
            if c in " \t\r\n":
                self.i += 1
            elif s.startswith("/*", self.i):
                j = s.find("*/", self.i + 2)
                if j < 0:
                    self.err("unterminated comment")
                self.i = j + 2
            else:
                break

    # -- document --------------------------------------------------------------
    def document(self):
        if self.s.startswith("\ufeff"):
            self.issue("S10", "$", "document starts with a BOM (encoders MUST NOT emit it)")
            self.i = 1
        self.ows()
        c = self.peek()
        if c == "":
            self.err("empty document")
        if c == "{":
            schema = self.schema("$")
            self.ows()
            self.eat(":")
            self.ows()
            if self.peek() != "(":
                self.err("object form needs a tuple")
            value = self.element(("struct", schema), "$")
            form = "object"
        elif c == "[" and self._rows_ahead():
            self.eat("[")
            self.ows()
            schema = self.schema("$")
            self.ows()
            self.eat("]")
            self.ows()
            self.eat(":")
            self.ows()
            value = []
            if self.i < len(self.s):
                while True:
                    if self.peek() == "_":
                        self.err("S9: a row is never null")
                    if self.peek() != "(":
                        self.err("expected a row tuple")
                    value.append(self.element(("struct", schema), f"$[{len(value)}]"))
                    self.ows()
                    if self.peek() == ",":
                        self.i += 1
                        self.ows()
                        continue
                    break
            form = "rows"
        elif c == "[":
            value = self.element(None, "$")
            form = "array"
        else:
            value = self.element(None, "$")
            form = "scalar"
        self.ows()
        if self.i != len(self.s):
            self.err(f"trailing text {self.s[self.i:self.i + 10]!r}")
        return form, value

    def _rows_ahead(self) -> bool:
        save = self.i
        self.i += 1
        try:
            self.ows()
            return self.peek() == "{"
        finally:
            self.i = save

    # -- schema ----------------------------------------------------------------
    def schema(self, path):
        self.eat("{")
        self.ows()
        fields = []
        if self.peek() == "}":
            self.i += 1
            return fields
        while True:
            if self.peek() == '"':
                name = self.quoted(path + "{name}")
            else:
                m = BARE_NAME.match(self.s, self.i)
                if not m:
                    self.err("expected a field name")
                name = m.group(0)
                self.i = m.end()
            self.ows()
            b = None
            if self.peek() == "@":
                self.i += 1
                self.ows()
                b = self.binding(f"{path}.{name}")
                self.ows()
            if any(n == name for n, _ in fields):
                self.issue("S6", path, f"duplicate field name {name!r}")
            fields.append((name, b))
            if self.peek() == ",":
                self.i += 1
                self.ows()
                continue
            self.eat("}")
            return fields

    def binding(self, path):
        c = self.peek()
        if c == "{":
            return ("struct", self.schema(path))
        if c == "[":
            self.i += 1
            self.ows()
            if self.peek() == "]":
                self.i += 1
                return ("array", None)
            if self.peek() == ":":
                self.i += 1
                self.ows()
                vb = None if self.peek() == "]" else self.binding(path + "[:]")
                self.ows()
                self.eat("]")
                return ("map", None, vb)
            b = self.binding(path + "[]")
            self.ows()
            if self.peek() == ":":
                if b[0] != "scalar" or b[1] not in ("str", "int"):
                    self.err("map key type must be str or int")
                self.i += 1
                self.ows()
                vb = None if self.peek() == "]" else self.binding(path + "[:]")
                self.ows()
                self.eat("]")
                return ("map", b[1], vb)
            self.eat("]")
            return ("array", b)
        m = re.compile(r"[A-Za-z0-9_]+").match(self.s, self.i)
        if m and m.group(0) in SCALAR_HINTS:
            self.i = m.end()
            return ("scalar", m.group(0))
        self.err("expected a binding")

    # -- scalars ----------------------------------------------------------------
    def quoted(self, path) -> str:
        self.eat('"')
        s, out = self.s, []
        while True:
            if self.i >= len(s):
                self.err("unterminated string")
            c = s[self.i]
            if c == '"':
                self.i += 1
                break
            if ord(c) < 0x20:
                self.err("raw control character in a quoted string")
            if c != "\\":
                out.append(c)
                self.i += 1
                continue
            e = self.peek(1)
            simple = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
            if e in simple:
                out.append(simple[e])
                self.i += 2
                continue
            if e != "u" or not re.fullmatch(r"[0-9A-Fa-f]{4}", s[self.i + 2:self.i + 6]):
                self.err(f"invalid escape \\{e}")
            cu = int(s[self.i + 2:self.i + 6], 16)
            self.i += 6
            if 0xD800 <= cu <= 0xDBFF:
                if s[self.i:self.i + 2] == "\\u" and re.fullmatch(r"[dD][c-fC-F][0-9A-Fa-f]{2}", s[self.i + 2:self.i + 6]):
                    lo = int(s[self.i + 2:self.i + 6], 16)
                    self.i += 6
                    out.append(chr(0x10000 + ((cu - 0xD800) << 10) + (lo - 0xDC00)))
                    continue
                self.issue("S5", path, "lone high surrogate escape")
                out.append("\ufffd")
            elif 0xDC00 <= cu <= 0xDFFF:
                self.issue("S5", path, "lone low surrogate escape")
                out.append("\ufffd")
            else:
                out.append(chr(cu))
        return "".join(out)

    def plain(self, key=False) -> str:
        s, start = self.s, self.i
        while self.i < len(s):
            c = s[self.i]
            if c in VALUE_STOP or c in "\r\n" or (ord(c) < 0x20 and c != "\t"):
                break
            if key and c == ":":
                break
            if s.startswith("/*", self.i):
                break
            self.i += 1
        tok = s[start:self.i].rstrip(" \t")
        self.i = start + len(tok)
        if not tok:
            if self.peek() == "\\":
                self.err("S5: '\\' outside a quoted string")
            self.err(f"expected an element, got {self.peek()!r}")
        return tok

    @staticmethod
    def resolve(tok: str):
        """S2 resolution of an unquoted token."""
        if tok == "_":
            return None
        if tok == "true":
            return True
        if tok == "false":
            return False
        m = NUMBER.fullmatch(tok)
        if m:
            if m.group(1) or m.group(2):
                return float(tok)
            return int(tok)
        return tok

    def scalar_token(self, hint, path):
        tok = self.plain()
        if tok == "_":
            return None
        v = self.resolve(tok)
        if isinstance(v, float) and math.isinf(v):
            self.issue("S4", path, f"float literal {tok} overflows to infinity")
        if hint is None:
            return v
        if hint == "str":
            if not isinstance(v, str):
                self.issue("S7", path, f"string {tok!r} written unquoted (reads back as {type_name(v)} without @str)")
            return tok
        if hint == "int":
            if not isinstance(v, int) or isinstance(v, bool):
                self.issue("S3", path, f"{tok!r} under @int is not an integer literal")
            return v
        if hint == "float":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                self.issue("S3", path, f"{tok!r} under @float is not a number")
                return v
            return float(v)
        if hint == "bool":
            if not isinstance(v, bool):
                self.issue("S3", path, f"{tok!r} under @bool is not true/false")
            return v
        return v

    # -- elements ----------------------------------------------------------------
    def element(self, b, path):
        c = self.peek()
        kind = b[0] if b else None
        if c == "_" and self._is_null():
            self.i += 1
            return None
        if c == "(":
            if kind == "struct":
                return self.tuple(b[1], path)
            self.issue("S13", path, "tuple that no schema gives fields (untyped decoders must reject it)"
                       + (f"; the binding is @{binding_text(b)}" if b else ""))
            if "." in path:  # S8 is worded for fields: the field needs a structural binding
                if kind is None:
                    self.issue("S8", path, "tuple without a struct binding (untyped decoders cannot name its fields)")
                else:
                    self.issue("S8", path, f"tuple where the binding is @{binding_text(b)}")
            return self.tuple(None, path)
        if c == "[":
            if kind == "map":
                return self.map(b, path)
            if kind == "array":
                return self.array(b[1], path)
            if kind is not None:
                self.issue("S8", path, f"array where the binding is @{binding_text(b)}")
            return self.array(None, path)
        if kind in ("struct", "array", "map"):
            self.issue("S8", path, f"scalar where the binding is @{binding_text(b)}")
            kind = None
        if c == '"':
            s = self.quoted(path)
            if kind == "scalar" and b[1] in ("int", "float", "bool"):
                self.issue("S3", path, f"quoted string under @{b[1]}")
            return s
        return self.scalar_token(b[1] if kind == "scalar" else None, path)

    def _is_null(self) -> bool:
        save = self.i
        try:
            return self.plain() == "_"
        except ParseError:
            return False
        finally:
            self.i = save

    def _items(self, close, item):
        self.i += 1
        self.ows()
        out = []
        if self.peek() == close:
            self.i += 1
            return out
        while True:
            out.append(item(len(out)))
            self.ows()
            if self.peek() == ",":
                self.i += 1
                self.ows()
                continue
            self.eat(close)
            return out

    def tuple(self, schema, path):
        if schema is None:
            return Tuple(self._items(")", lambda k: self.element(None, f"{path}({k})")))
        vals = self._items(")", lambda k: self.element(schema[k][1] if k < len(schema) else None,
                                                        f"{path}.{schema[k][0]}" if k < len(schema) else f"{path}({k})"))
        self.columns_check(schema, vals, path)
        if len(vals) != len(schema):
            self.issue("S1", path, f"tuple has {len(vals)} elements, schema {{{','.join(n for n, _ in schema)}}} has {len(schema)}")
        return {n: v for (n, _), v in zip(schema, vals)} if len(vals) == len(schema) else Tuple(vals)

    def columns_check(self, schema, vals, path):
        """S12: every non-null value of a column has the kind of its first one.

        Tuples that use one schema are never nested in each other, so the
        order of these calls is the text order of each column's values."""
        for k, ((name, fb), v) in enumerate(zip(schema, vals)):
            if fb is not None and fb[0] == "scalar":
                continue  # a scalar hint fixes the kind (S3 checks the values)
            kd = value_kind(v)
            if kd is None:
                continue
            col = (id(schema), k)
            first = self.columns.setdefault(col, (kd, f"{path}.{name}"))
            if first[0] != kd and col not in self.mixed_columns:
                self.mixed_columns.add(col)  # report a column once
                self.issue("S12", f"{path}.{name}", f"column {name!r} changes kind: {first[0]} "
                                                     f"(first at {first[1]}), then {kd}")

    def array(self, eb, path):
        return self._items("]", lambda k: self.element(eb, f"{path}[{k}]"))

    def map(self, b, path):
        _, kt, vb = b
        seen = set()
        first = []  # S11: [type of the first key] when the key type is omitted

        def entry(k):
            if self.peek() == '"':
                key = self.quoted(f"{path}<key {k}>")
                if kt == "int":
                    self.issue("S11", path, f"quoted key {key!r} under int key type")
            else:
                tok = self.plain(key=True)
                if kt == "str":
                    key = tok
                    rv = self.resolve(tok)
                    if rv is None:
                        self.issue("S11", path, "key '_' is null under the str key type")
                    elif not isinstance(rv, str):
                        self.issue("S7", path, f"string key {tok!r} written unquoted")
                elif kt == "int":
                    key = self.resolve(tok)
                    if not isinstance(key, int) or isinstance(key, bool):
                        self.issue("S11", path, f"key {tok!r} is not an integer literal")
                else:
                    key = self.resolve(tok)
                    if key is None or isinstance(key, (bool, float)):
                        self.issue("S11", path, f"key {tok!r} resolves to {type_name(key)} (must be a string or integer)")
            if kt is None and isinstance(key, (int, str)) and not isinstance(key, bool):
                kk = "a string" if isinstance(key, str) else "an integer"
                if not first:
                    first.append(kk)
                elif kk != first[0] and len(first) == 1:
                    first.append(kk)  # report a map once
                    self.issue("S11", path, f"key {key!r} is {kk}, the first key is {first[0]} "
                                            "(all keys of one map have one type)")
            if key in seen:
                self.issue("S11", path, f"duplicate key {key!r}")
            seen.add(key)
            self.ows()
            self.eat(":")
            self.ows()
            return (key, self.element(vb, f"{path}[{key!r}]"))

        return Map(self._items("]", entry))


def value_kind(v) -> str | None:
    """S12 kind of a decoded value; None for null."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, Map):
        return "map"
    if isinstance(v, (Tuple, dict)):
        return "tuple"
    return "array"


def type_name(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "string"
    if isinstance(v, Map):
        return "map"
    if isinstance(v, Tuple):
        return "schema-less tuple"
    if isinstance(v, dict):
        return "object"
    return "array"


# ---------------------------------------------------------------------------
# Round trip: decoded document vs the case's logical value
# ---------------------------------------------------------------------------


def _js_order(names: list) -> list:
    """JS own-property order: array-index keys ascending, then insertion order."""
    def is_index(n):
        return re.fullmatch(r"0|[1-9][0-9]*", n) is not None and int(n) < 2**32 - 1
    return sorted((n for n in names if is_index(n)), key=int) + [n for n in names if not is_index(n)]


def _f32(x: float) -> float:
    import struct
    try:
        return struct.unpack("<f", struct.pack("<f", x))[0]
    except OverflowError:
        return math.copysign(math.inf, x)


def _compare_json(exp, got, path, out, js):
    """Round trip of a plain JSON value (type `json`): objects may read back
    with extra null fields (the merged schema of C7)."""
    if exp is None:
        if got is not None:
            out.append(("RT", path, f"null reads back as {got!r}"))
        return
    if isinstance(exp, (bool, str)):
        if got != exp or type(got) is not type(exp):
            out.append(("S7" if isinstance(exp, str) else "RT", path, f"{exp!r} reads back as {got!r}"))
        return
    if isinstance(exp, (int, float)):
        if isinstance(got, bool) or not isinstance(got, (int, float)) or got != exp:
            out.append(("RT", path, f"{exp!r} reads back as {got!r}"))
        elif isinstance(exp, float) and isinstance(got, int) and not (js and abs(exp) <= 2**53 - 1):
            out.append(("RT", path, f"float {exp!r} written as an integer literal"))
        return
    if isinstance(exp, list):
        if not isinstance(got, list) or isinstance(got, (Map, Tuple)) or len(got) != len(exp):
            out.append(("RT", path, f"array reads back as {type_name(got)}"))
            return
        for i, (e, g) in enumerate(zip(exp, got)):
            _compare_json(e, g, f"{path}[{i}]", out, js)
        return
    if not isinstance(got, dict):
        out.append(("S8" if isinstance(got, Tuple) else "RT", path, f"object reads back as {type_name(got)}"))
        return
    for n, e in exp.items():
        if n not in got:
            out.append(("RT", path, f"field {n!r} missing"))
        else:
            _compare_json(e, got[n], f"{path}.{n}", out, js)
    for n in set(got) - set(exp):
        if got[n] is not None:
            out.append(("RT", path, f"extra field {n!r} = {got[n]!r}"))


def compare(spec, ty, exp, got, path, out, js=False):
    """Append (rule, path, message) for each way `got` fails to mean `exp`.

    js: the document came from JS, where a safe integer is an integer
    (CANONICAL.md C3) and object fields follow JS property order.
    """
    k = ty.kind
    if k in ("opt", "box", "dyn"):
        if exp is None:
            if got is not None:
                out.append(("S7" if got == "null" else "RT", path, f"null written as {got!r}"))
            return
        return compare(spec, ty.args[0], exp, got, path, out, js)
    if k == "unit":
        if got is not None:
            out.append(("RT", path, f"unit should read back as null, got {got!r}"))
        return
    if k == "json":
        return _compare_json(exp, got, path, out, js)
    if got is None:
        out.append(("RT", path, f"expected {type_name(exp)}, got null"))
        return
    if k == "str":
        if not isinstance(got, str):
            out.append(("S7", path, f"string {exp!r} reads back as {type_name(got)} {got!r} (must be quoted)"))
        elif got != exp:
            out.append(("RT", path, f"string {exp!r} reads back as {got!r}"))
        return
    if k in ("i64", "u64", "i32"):
        if isinstance(got, bool) or not isinstance(got, int):
            out.append(("RT", path, f"integer {exp} reads back as {type_name(got)} {got!r}"))
        elif got != exp:
            out.append(("RT", path, f"integer {exp} reads back as {got}"))
        return
    if k in ("f64", "f32"):
        # CANONICAL.md C3: JS writes a safe integer (not -0) as an integer.
        js_int = js and math.isfinite(exp) and exp == int(exp) and abs(exp) <= 2**53 - 1 \
            and not (exp == 0 and math.copysign(1, exp) < 0)
        if isinstance(got, bool) or not isinstance(got, (int, float)):
            out.append(("RT", path, f"float {exp!r} reads back as {type_name(got)} {got!r}"))
        elif isinstance(got, int) and js_int:
            if got != int(exp):
                out.append(("RT", path, f"JS integral number {exp!r} reads back as {got}"))
        elif isinstance(got, int):
            out.append(("RT", path, f"float {exp!r} written as an integer literal: reads back as int {got} (S2)"))
        elif k == "f32" and _f32(got) != exp:
            out.append(("RT", path, f"f32 {exp!r} reads back as {got!r}"))
        elif k == "f64" and got != exp:
            out.append(("RT", path, f"float {exp!r} reads back as {got!r}"))
        elif exp == 0 and math.copysign(1, exp) != math.copysign(1, got):
            out.append(("RT", path, f"sign of {exp!r} lost"))
        return
    if k == "bool":
        if got is not exp:
            out.append(("RT", path, f"bool {exp} reads back as {got!r}"))
        return
    if k == "vec":
        if not isinstance(got, list) or isinstance(got, (Map, Tuple)):
            out.append(("RT", path, f"array reads back as {type_name(got)}"))
            return
        if len(got) != len(exp):
            out.append(("RT", path, f"array of {len(exp)} reads back with {len(got)} elements"))
            return
        for i, (e, g) in enumerate(zip(exp, got)):
            compare(spec, ty.args[0], e, g, f"{path}[{i}]", out, js)
        return
    if k == "tuple":
        if not isinstance(got, list) or len(got) != len(exp):
            out.append(("RT", path, f"tuple reads back as {type_name(got)} {got!r}"))
            return
        for i, (a, e, g) in enumerate(zip(ty.args, exp, got)):
            compare(spec, a, e, g, f"{path}[{i}]", out, js)
        return
    if k in ("map", "hmap"):
        if not isinstance(got, Map):
            out.append(("S8", path, f"map reads back as {type_name(got)} (no @[K:V] binding)"))
            return
        kt, vt = ty.args
        gd = {}
        for gk, gv in got:
            if kt.kind == "str" and not isinstance(gk, str):
                out.append(("S7", path, f"string key reads back as {type_name(gk)} {gk!r} (must be quoted)"))
                gk = str(gk)
            gd[gk] = gv
        if set(gd) != {mk for mk, _ in exp}:
            out.append(("RT", path, f"map keys {sorted(map(repr, gd))} != {sorted(repr(mk) for mk, _ in exp)}"))
            return
        for mk, mv in exp:
            compare(spec, vt, mv, gd[mk], f"{path}[{mk!r}]", out, js)
        return
    if k == "struct":
        fields = spec.structs[ty.name]
        if js:
            order = _js_order([n for n, _ in fields])
            fields = sorted(fields, key=lambda f: order.index(f[0]))
        if isinstance(got, Tuple):
            vals = list(got)  # S8/S1 already reported; compare positionally
        elif isinstance(got, dict):
            if list(got) != [n for n, _ in fields]:
                out.append(("RT", path, f"fields {list(got)} != {[n for n, _ in fields]}"))
                return
            vals = list(got.values())
        else:
            out.append(("RT", path, f"object reads back as {type_name(got)}"))
            return
        if len(vals) != len(fields):
            out.append(("RT", path, f"{len(vals)} values for {len(fields)} fields"))
            return
        for (fn, ft), g in zip(fields, vals):
            compare(spec, ft, exp[fn], g, f"{path}.{fn}", out, js)
        return
    if k == "enum":
        var, pv = exp
        if var.kind == "unit":
            # C11: `Unit` (unit-only enum) or `[Unit]` (an enum with a data
            # variant); decoders accept either form.
            plain = isinstance(got, list) and not isinstance(got, (Map, Tuple))
            if got != var.name and not (plain and got == [var.name]):
                out.append(("RT", path, f"variant {var.name} reads back as {got!r}"))
            return
        if not isinstance(got, list) or not got or got[0] != var.name:
            out.append(("RT", path, f"variant {var.name} reads back as {got!r}"))
            return
        if var.kind == "newtype":
            parts = [(var.types[0], pv)]
        elif var.kind == "tuple":
            parts = list(zip(var.types, pv))
        else:
            parts = [(ft, pv[fn]) for fn, ft in var.types]
        if len(got) - 1 != len(parts):
            out.append(("RT", path, f"variant {var.name} payload {got[1:]!r}"))
            return
        for i, ((pt, pe), g) in enumerate(zip(parts, got[1:])):
            compare(spec, pt, pe, g, f"{path}.{var.name}[{i}]", out, js)
        return
    out.append(("RT", path, f"unhandled type {ty}"))


def depth(text: str) -> int:
    """Most brackets open at once, outside quoted strings and comments (C13)."""
    d = best = i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c == "/" and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 1
        elif c in "([{":
            d += 1
            best = max(best, d)
        elif c in ")]}":
            d -= 1
        i += 1
    return best


def analyze(text: str, spec=None, ty=None, value=None, js=False) -> dict:
    """{'parse_error': str|None, 'issues': [(rule, path, msg)]}.

    js: judge the round trip by JS number and property-order rules.
    """
    p = Parser(text)
    deep = depth(text)
    if deep > MAX_DEPTH:
        p.issue("DEPTH", "$", f"depth {deep} > {MAX_DEPTH}: encoders must fail with depth-limit (CANONICAL.md C13)")
    try:
        _form, decoded = p.document()
    except ParseError as e:
        return {"parse_error": str(e), "issues": p.issues}
    issues = list(p.issues)
    if spec is not None and ty is not None:
        rt = []
        compare(spec, ty, value, decoded, "$", rt, js)
        have = {(r, path) for r, path, _ in issues}
        # Do not repeat what the walk already attributed to a rule.
        issues += [x for x in rt if (x[0], x[1]) not in have
                   and not (x[0] == "S8" and any(r in ("S8", "S13") for r, _ in have))]
    return {"parse_error": None, "issues": issues}


# ---------------------------------------------------------------------------
# ABNF derivability
# ---------------------------------------------------------------------------

# check.py's parser recurses once per nesting level: in-process accepts()
# falsely rejects documents deeper than ~100 under the default stack and
# recursion limit, so the worker runs it in a thread with a large stack.
_ABNF_WORKER = r"""
import importlib.util, json, sys, threading
spec = importlib.util.spec_from_file_location("abnfcheck", sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
texts = json.load(sys.stdin)
sys.setrecursionlimit(1_000_000)
threading.stack_size(512 * 1024 * 1024)
out = []
t = threading.Thread(target=lambda: out.append([m.accepts(x) for x in texts]))
t.start(); t.join()
print(json.dumps(out[0]))
"""


def find_abnf_python(explicit: str | None = None) -> str | None:
    """A Python interpreter that can `import abnf`, or None."""
    cands = [explicit, os.environ.get("ASUN_ABNF_PYTHON"), sys.executable, "/tmp/abnf-venv/bin/python"]
    for c in cands:
        if not c or not pathlib.Path(c).exists():
            continue
        if c == sys.executable and importlib.util.find_spec("abnf") is not None:
            return c
        if c != sys.executable:
            r = subprocess.run([c, "-c", "import abnf"], capture_output=True, check=False)
            if r.returncode == 0:
                return c
    return None


def _abnf_batch(texts: list[str], python: str) -> list[bool]:
    r = subprocess.run([python, "-c", _ABNF_WORKER, str(ABNF_CHECK)], input=json.dumps(texts),
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def abnf_accepts_many(texts: list[str], python: str, cache: pathlib.Path | None = None) -> list[bool]:
    """ABNF derivability of each text, in parallel worker processes.

    Deep pretty documents take seconds each, so results can be cached in
    `cache` (a JSON file keyed by text hash; it is discarded when
    GRAMMAR.abnf or check.py change). The file is replaced atomically, so
    concurrent runs with different cache files never interfere.
    """
    import hashlib
    from concurrent.futures import ThreadPoolExecutor

    def h(b: bytes) -> str:
        return hashlib.sha256(b).hexdigest()

    stamp = h(ABNF_CHECK.read_bytes() + (HERE.parent / "GRAMMAR.abnf").read_bytes())
    known = {}
    if cache is not None and cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("stamp") == stamp:
                known = data.get("results", {})
        except (ValueError, OSError):
            known = {}
    keys = [h(t.encode("utf-8")) for t in texts]
    todo = sorted({k: t for k, t in zip(keys, texts) if k not in known}.items(), key=lambda kt: -len(kt[1]))
    if todo:
        n = max(1, min(os.cpu_count() or 4, 8, len(todo)))
        batches = [todo[i::n] for i in range(n)]  # longest first, round-robin: balanced
        with ThreadPoolExecutor(n) as ex:
            for batch, res in zip(batches, ex.map(lambda b: _abnf_batch([t for _, t in b], python), batches)):
                known.update({k: r for (k, _), r in zip(batch, res)})
        if cache is not None:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_name(f"{cache.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"stamp": stamp, "results": known}), encoding="utf-8")
            os.replace(tmp, cache)
    return [known[k] for k in keys]


def main() -> int:
    args = sys.argv[1:]
    py = None
    if args[:1] == ["--abnf-python"]:
        py, args = args[1], args[2:]
    py = find_abnf_python(py)
    grammar = abnf_accepts_many(args, py) if py and args else [None] * len(args)
    bad = 0
    for text, g in zip(args, grammar):
        r = analyze(text)
        ok = g is not False and not r["parse_error"] and not r["issues"]
        bad += not ok
        print(f"{'OK  ' if ok else 'BAD '} {text!r}")
        if g is False:
            print("     ABNF: not derivable from <asun-document>")
        if g is None:
            print("     ABNF: not checked (no Python with the `abnf` package; see --abnf-python)")
        if r["parse_error"]:
            print(f"     parse: {r['parse_error']}")
        for rule, path, msg in r["issues"]:
            print(f"     {rule} {path}: {msg}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(gen.run_deep(main))

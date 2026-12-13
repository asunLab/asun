#!/usr/bin/env python3
"""Reference ASUN text encoder: CANONICAL.md (C1-C13) applied to cases.json.

This encoder is written from CANONICAL.md alone. It does not call or copy any
asun-* package, apart from C12, which CANONICAL.md defines as asun-rs's
`pretty_format` with two fixes. run.py compares every language against it.

    python3 oracle.py                       # write out/expected.jsonl
    python3 oracle.py --case 'rec\\.' --show  # print the expectations

There are two profiles:

  static  Rust, Go and Zig. Bindings come from the declared types (C7 static,
          C8). A `dyn<T>` position (Go `any`, Zig `std.json.Value`) is
          encoded from its value (C7 dynamic). Floats stay floats there.
  js      JavaScript. The whole value is dynamic (C7 dynamic) and uses JS
          number rules (C3): a safe integer (Number.isSafeInteger, not -0)
          or a bigint is an integer; every other number (non-integral, -0,
          integral beyond +-(2^53-1)) is a float. Struct fields come in JS
          property order: integer-index keys ("65") first, ascending.

An expectation is {"asun": text} or {"error": category, "rule": "Cn"}.
Error categories: top-level-map (C9), non-finite (C3), s8-no-binding (C10
top-level arrays, C11 enum payloads / tuple elements), invalid-shape (C7),
mixed-column (C7: a dynamic column, i.e. an object field, whose non-null
values mix kinds), mixed-keys (C9: a dynamic map whose keys mix integers and
strings), depth-limit (C13: the output would have more than 128 brackets open
at once).
An expectation may also carry "unresolved": [reasons] when CANONICAL.md does
not decide it; run.py shows those as `u` and does not count them. No rule
produces one at present.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
from decimal import Decimal
from fractions import Fraction

import gen

NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
BARE_NAME = re.compile(r"[A-Za-z0-9_]+")
INTS = ("i64", "u64", "i32")
FLOATS = ("f64", "f32")
JS_INDEX = re.compile(r"0|[1-9][0-9]*")
JS_MAX_SAFE = 2**53 - 1
MAX_DEPTH = 128  # C13


class EncodeError(Exception):
    def __init__(self, category: str, rule: str, msg: str):
        super().__init__(msg)
        self.category, self.rule, self.msg = category, rule, msg


class NotExpressible(Exception):
    pass


# ---------------------------------------------------------------------------
# C2 / C3: numbers
# ---------------------------------------------------------------------------


def f32_round(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _f32_from_bits(b: int) -> float:
    return struct.unpack("<f", struct.pack("<I", b))[0]


def _shortest_f64(x: float) -> tuple[str, int]:
    """(digits, n) with x = d.ddd * 10^n, digits without trailing zeros."""
    # repr() is the shortest round-trip decimal (nearest to x on ties).
    _sign, digs, exp = Decimal(repr(x)).normalize().as_tuple()
    d = "".join(map(str, digs))
    return d, exp + len(d) - 1


def _shortest_f32(x: float) -> tuple[str, int]:
    """Shortest decimal that rounds to the f32 `x` (x > 0, finite)."""
    bits = struct.unpack("<I", struct.pack("<f", x))[0]
    fx = Fraction(x)
    prev = Fraction(_f32_from_bits(bits - 1)) if bits > 0 else Fraction(0)
    nb = bits + 1
    nxt = fx + (fx - prev) if nb >= 0x7F800000 else Fraction(_f32_from_bits(nb))
    lo, hi = (prev + fx) / 2, (fx + nxt) / 2
    even = bits % 2 == 0

    def rounds_to_x(c: Fraction) -> bool:
        if lo < c < hi:
            return True
        return even and (c == lo or c == hi)

    for p in range(1, 10):
        s = f"{x:.{p - 1}e}"
        _m, e = s.split("e")
        e = int(e)
        step = Fraction(10) ** (e - p + 1)
        c0 = Fraction(Decimal(s))
        good = [c for c in (c0 - step, c0, c0 + step) if c > 0 and rounds_to_x(c)]
        if good:
            # Nearest to x; an exact tie goes to the even last digit.
            best = min(good, key=lambda c: (abs(c - fx), (c / step) % 2 != 0))
            dec = Decimal(best.numerator) / Decimal(best.denominator)
            _sign, digs, exp = dec.normalize().as_tuple()
            d = "".join(map(str, digs))
            return d, exp + len(d) - 1
    raise AssertionError(f"no f32 digits for {x!r}")


def fmt_float(x: float, f32: bool = False) -> str:
    if math.isnan(x) or math.isinf(x):
        raise EncodeError("non-finite", "C3", f"{x!r} has no text form (S4)")
    if x == 0:
        return "-0.0" if math.copysign(1.0, x) < 0 else "0.0"
    sign = "-" if x < 0 else ""
    digits, n = (_shortest_f32 if f32 else _shortest_f64)(abs(x))
    if -5 <= n <= 15:  # 1e-5 <= |x| < 1e16, judged on the shortest decimal
        if n >= 0:
            ip, fp = digits[:n + 1].ljust(n + 1, "0"), digits[n + 1:] or "0"
        else:
            ip, fp = "0", "0" * (-n - 1) + digits
        return f"{sign}{ip}.{fp}"
    mant = digits[0] + ("." + digits[1:] if len(digits) > 1 else "")
    return f"{sign}{mant}e{n}"


# ---------------------------------------------------------------------------
# C4 / C5 / C6: strings and names
# ---------------------------------------------------------------------------

_ESC = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
_SPECIAL = set(',()[]{}"\\')


def quote(s: str) -> str:
    out = []
    for ch in s:
        if ch in _ESC:
            out.append(_ESC[ch])
        elif ord(ch) < 0x20:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def needs_quote(s: str, key: bool = False) -> bool:
    if s == "":
        return True
    if s[0] in " \t" or s[-1] in " \t":
        return True
    if any(ch in _SPECIAL or ord(ch) < 0x20 for ch in s) or "/*" in s:
        return True
    if s in ("_", "true", "false") or NUMBER.fullmatch(s):
        return True
    if s[0] == "\ufeff":
        return True
    return key and ":" in s


def string(s: str, key: bool = False) -> str:
    return quote(s) if needs_quote(s, key) else s


def field_name(n: str) -> str:
    return n if BARE_NAME.fullmatch(n) else quote(n)


# ---------------------------------------------------------------------------
# Bindings. One node type serves static types and dynamic values:
#   ("none",)                    no binding
#   ("scalar", {kinds})          int/float/str/bool (a set: dynamic values mix)
#   ("arr", elem)                ("map", {key kinds}, value)
#   ("obj", [(name, node)])      ("tuple",)  ("enum",)
# ---------------------------------------------------------------------------

NONE = ("none",)


def scalar_kind(kinds) -> str | None:
    if len(kinds) == 1:
        return next(iter(kinds))
    if kinds == {"int", "float"}:  # C3: JS infers @float for int + float
        return "float"
    return None


def btext(b, typed: bool) -> str:
    t = b[0]
    if t in ("none", "enum"):
        return ""
    if t == "scalar":
        return (scalar_kind(b[1]) or "") if typed else ""
    if t == "arr":
        return "[" + btext(b[1], typed) + "]"
    if t == "tuple":
        return "[]"
    if t == "map":
        kk = scalar_kind(b[1]) if typed and b[1] else None
        return "[" + (kk or "") + ":" + btext(b[2], typed) + "]"
    parts = []
    for n, fb in b[1]:
        x = btext(fb, typed)
        parts.append(field_name(n) + ("@" + x if x else ""))
    return "{" + ",".join(parts) + "}"


_KIND = {"int": "number", "float": "number", "str": "string", "bool": "boolean",
         "obj": "object", "arr": "array", "map": "map"}


def kind(b) -> str:
    """C7 / S12 kind of a dynamic shape: integers and floats are one kind."""
    if b[0] == "scalar":
        return "/".join(sorted({_KIND[k] for k in b[1]}))
    return _KIND[b[0]]


def merge(a, b, path="$", column=False):
    """Merge two dynamic shapes at one position. column: the position is an
    object field (S12), whose non-null values must all have one kind (C7)."""
    if a[0] == "none":
        return b
    if b[0] == "none":
        return a
    if column and kind(a) != kind(b):
        raise EncodeError("mixed-column", "C7", f"column {path} changes kind: {kind(a)}, then {kind(b)}")
    if a[0] != b[0]:
        raise EncodeError("invalid-shape", "C7", f"{path}: {a[0]} and {b[0]} values at one position")
    if a[0] == "scalar":
        return ("scalar", a[1] | b[1])
    if a[0] == "arr":
        return ("arr", merge(a[1], b[1], path + "[]"))
    if a[0] == "map":
        return ("map", a[1] | b[1], merge(a[2], b[2], path + "[:]"))
    if a[0] == "obj":
        out = dict(a[1])
        for n, fb in b[1]:
            out[n] = merge(out[n], fb, f"{path}.{n}", column=True) if n in out else fb
        return ("obj", list(out.items()))
    return a


# ---------------------------------------------------------------------------
# Dynamic values: ("null",) ("bool", b) ("int", n) ("float", x, is_f32)
#   ("str", s) ("arr", [d]) ("obj", [(name, d)]) ("map", [(key d, d)])
# ---------------------------------------------------------------------------


def js_order(fields: list) -> list:
    """JS own-property order: array-index keys ascending, then insertion order."""
    idx = [(int(n), (n, v)) for n, v in fields if JS_INDEX.fullmatch(n) and int(n) < 2**32 - 1]
    rest = [(n, v) for n, v in fields if not (JS_INDEX.fullmatch(n) and int(n) < 2**32 - 1)]
    return [nv for _, nv in sorted(idx, key=lambda p: p[0])] + rest


def to_dyn(spec, t, v, js: bool):
    """A typed value as a dynamic value. js: JS number and property rules."""
    k = t.kind
    if v is None and k in ("opt", "dyn", "unit", "json"):
        return ("null",)
    if k == "json":
        return json_dyn(v, js)
    if k in INTS:
        return ("int", v)  # JS: a number when safe, else a bigint; both integers
    if k in FLOATS:
        if js:
            if k == "f32":
                raise NotExpressible("JS has no f32")
            # C3: Number.isSafeInteger(x) && !Object.is(x, -0) -> integer.
            if math.isfinite(v) and v == int(v) and abs(v) <= JS_MAX_SAFE \
                    and not (v == 0 and math.copysign(1.0, v) < 0):
                return ("int", int(v))
        return ("float", v, k == "f32")
    if k == "bool":
        return ("bool", v)
    if k == "str":
        return ("str", v)
    if k == "any":
        return ("str", v) if isinstance(v, str) else ("int", v)
    if k in ("opt", "box", "dyn"):
        return to_dyn(spec, t.args[0], v, js)
    if k == "vec":
        return ("arr", [to_dyn(spec, t.args[0], e, js) for e in v])
    if k in ("map", "hmap"):
        kt, vt = t.args
        return ("map", [(to_dyn(spec, kt, mk, js), to_dyn(spec, vt, mv, js)) for mk, mv in v])
    if k == "struct":
        fields = [(n, to_dyn(spec, ft, v[n], js)) for n, ft in spec.structs[t.name]]
        return ("obj", js_order(fields) if js else fields)
    raise NotExpressible(f"{t} has no dynamic form")


def json_dyn(v, js: bool):
    """A plain JSON value (type `json`) as a dynamic value."""
    if v is None:
        return ("null",)
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, int):
        return ("int", v)
    if isinstance(v, float):
        if js and math.isfinite(v) and v == int(v) and abs(v) <= JS_MAX_SAFE \
                and not (v == 0 and math.copysign(1.0, v) < 0):
            return ("int", int(v))
        return ("float", v, False)
    if isinstance(v, str):
        return ("str", v)
    if isinstance(v, list):
        return ("arr", [json_dyn(e, js) for e in v])
    fields = [(n, json_dyn(e, js)) for n, e in v.items()]
    return ("obj", js_order(fields) if js else fields)


def dshape(d, path="$"):
    k = d[0]
    if k == "null":
        return NONE
    if k in ("bool", "int", "float", "str"):
        return ("scalar", {"bool": {"bool"}, "int": {"int"}, "float": {"float"}, "str": {"str"}}[k])
    if k == "arr":
        b = NONE
        for i, e in enumerate(d[1]):
            b = merge(b, dshape(e, f"{path}[{i}]"), f"{path}[]")
        return ("arr", b)
    if k == "map":
        kinds = {mk[0] for mk, _ in d[1]}
        check_keys(kinds, path)
        b = NONE
        # C7: "first seen" = order in the written document, i.e. sorted keys (C9).
        for mk, mv in sorted(d[1], key=lambda e: _key_order(e[0])):
            b = merge(b, dshape(mv, f"{path}[{mk[1]!r}]"), f"{path}[:]")
        return ("map", kinds, b)
    return ("obj", [(n, dshape(fv, f"{path}.{n}")) for n, fv in d[1]])


def dcontains(d) -> bool:
    """Whether a dynamic value is or contains an object or a map."""
    if d[0] in ("obj", "map"):
        return True
    return d[0] == "arr" and any(dcontains(e) for e in d[1])


def check_keys(kinds, path):
    """C9: one map's keys are all integers or all strings (S11)."""
    if len(kinds) > 1:
        raise EncodeError("mixed-keys", "C9", f"{path}: map keys mix integers and strings (S11)")


def _key_order(k):
    return (0, k[1], "") if k[0] == "int" else (1, 0, k[1])


def _key_dyn(mk):
    return ("str", mk) if isinstance(mk, str) else ("int", mk)


# ---------------------------------------------------------------------------
# The encoder
# ---------------------------------------------------------------------------


class Encoder:
    def __init__(self, spec, typed: bool, js: bool):
        self.spec, self.typed, self.js = spec, typed, js

    # -- static bindings (C7 static, C8, C11) --------------------------------
    def contains(self, t, seen=frozenset()) -> bool:
        """Type-based: t is or contains a struct (tuple) or a map."""
        k = t.kind
        if k in ("struct", "map", "hmap", "json"):
            return True  # json: judged from the value at the top level (dtop)
        if k in ("opt", "box", "vec", "dyn"):
            return self.contains(t.args[0], seen)
        if k == "tuple":
            return any(self.contains(a, seen) for a in t.args)
        if k == "enum":
            if t.name in seen:
                return False
            return any(self.contains(x[1] if isinstance(x, tuple) else x, seen | {t.name})
                       for var in self.spec.enums[t.name] for x in var.types)
        return False

    def check_enum(self, t):
        for var in self.spec.enums[t.name]:
            for x in var.types:
                pt = x[1] if isinstance(x, tuple) else x
                if self.contains(pt):
                    raise EncodeError("s8-no-binding", "C11",
                                      f"enum {t.name}::{var.name} payload {pt} is or contains a struct or map")

    def check_tuple(self, t):
        for a in t.args:
            if self.contains(a):
                raise EncodeError("s8-no-binding", "C11", f"tuple element {a} is or contains a struct or map")

    def bind(self, t, vals: list, anc: frozenset, path="$", column=False):
        """column: t is (an optional of) a struct field's type, i.e. an S12
        column; only matters for dynamic values (C7)."""
        k = t.kind
        if k in INTS:
            return ("scalar", {"int"})
        if k in FLOATS:
            return ("scalar", {"float"})
        if k in ("bool", "str"):
            return ("scalar", {k})
        if k == "unit":
            return NONE
        if k == "opt":
            return self.bind(t.args[0], [v for v in vals if v is not None], anc, path, column)
        if k == "box":
            return self.bind(t.args[0], vals, anc, path, column)
        if k == "vec":
            return ("arr", self.bind(t.args[0], [e for v in vals for e in v], anc, path + "[]"))
        if k in ("map", "hmap"):
            kt, vt = t.args
            if kt.kind == "any":
                kinds = set()
                for v in vals:
                    vk = {"str" if isinstance(mk, str) else "int" for mk, _ in v}
                    check_keys(vk, path)
                    kinds |= vk
            else:
                kinds = {"str" if kt.kind == "str" else "int"}
            # C7: values are visited in written order (sorted keys, C9).
            ents = [e for v in vals for e in sorted(v, key=lambda e: _key_order(_key_dyn(e[0])))]
            return ("map", kinds, self.bind(vt, [mv for _, mv in ents], anc, path + "[:]"))
        if k == "tuple":
            self.check_tuple(t)
            return ("tuple",)
        if k == "enum":
            self.check_enum(t)
            return ("enum",)
        if k == "struct":
            if t.name in anc and not vals:
                return NONE  # C8: an ancestor type with no value here
            a2 = anc | {t.name}
            return ("obj", [(n, self.bind(ft, [v[n] for v in vals], a2, f"{path}.{n}", column=True))
                            for n, ft in self.spec.structs[t.name]])
        if k in ("dyn", "json"):
            b = NONE
            for v in vals:
                b = merge(b, dshape(self.dynv(t, v), path), path, column)
            return b
        raise AssertionError(t)

    def dyn(self, t, v):
        return to_dyn(self.spec, t, v, self.js)

    def dynv(self, t, v):
        """The dynamic value at a dyn<T> or json position."""
        return self.dyn(t.args[0] if t.kind == "dyn" else t, v)

    # -- static data ---------------------------------------------------------
    def data(self, t, v, b) -> str:
        k = t.kind
        if v is None and k in ("opt", "unit", "dyn", "json"):
            return "_"
        if k in INTS:
            return str(v)
        if k in FLOATS:
            return fmt_float(v, k == "f32")
        if k == "bool":
            return "true" if v else "false"
        if k == "str":
            return string(v)
        if k in ("opt", "box"):
            return self.data(t.args[0], v, b)
        if k == "vec":
            eb = b[1] if b[0] == "arr" else NONE
            return "[" + ",".join(self.data(t.args[0], e, eb) for e in v) + "]"
        if k in ("map", "hmap"):
            _kt, vt = t.args
            vb = b[2] if b[0] == "map" else NONE
            ents = sorted(v, key=lambda e: _key_order(("str", e[0]) if isinstance(e[0], str) else ("int", e[0])))
            return "[" + ",".join(self.key(mk) + ":" + self.data(vt, mv, vb) for mk, mv in ents) + "]"
        if k == "struct":
            fb = dict(b[1]) if b[0] == "obj" else {}
            return "(" + ",".join(self.data(ft, v[n], fb.get(n, NONE)) for n, ft in self.spec.structs[t.name]) + ")"
        if k == "tuple":
            self.check_tuple(t)
            return "[" + ",".join(self.data(a, e, NONE) for a, e in zip(t.args, v)) + "]"
        if k == "enum":
            self.check_enum(t)
            var, pv = v
            if var.kind == "unit":
                # C11: the form comes from the type. A unit-only enum writes the
                # bare name; an enum with a data variant writes [Unit].
                if all(x.kind == "unit" for x in self.spec.enums[t.name]):
                    return string(var.name)
                return "[" + string(var.name) + "]"
            if var.kind == "newtype":
                parts = [self.data(var.types[0], pv, NONE)]
            elif var.kind == "tuple":
                parts = [self.data(a, e, NONE) for a, e in zip(var.types, pv)]
            else:
                parts = [self.data(ft, pv[n], NONE) for n, ft in var.types]
            return "[" + ",".join([string(var.name)] + parts) + "]"
        if k in ("dyn", "json"):
            return self.ddata(self.dynv(t, v), b)
        raise AssertionError(t)

    def key(self, mk) -> str:
        return str(mk) if isinstance(mk, int) else string(mk, key=True)

    # -- dynamic data ----------------------------------------------------------
    def ddata(self, d, b) -> str:
        k = d[0]
        if k == "null":
            return "_"
        if k == "bool":
            return "true" if d[1] else "false"
        if k == "str":
            return string(d[1])
        if k == "int":
            return str(d[1])  # C3: never ".0", even under an inferred @float
        if k == "float":
            return fmt_float(d[1], d[2])
        if k == "arr":
            eb = b[1] if b[0] == "arr" else NONE
            return "[" + ",".join(self.ddata(e, eb) for e in d[1]) + "]"
        if k == "map":
            vb = b[2] if b[0] == "map" else NONE
            ents = sorted(d[1], key=lambda e: _key_order(e[0]))
            return "[" + ",".join((str(mk[1]) if mk[0] == "int" else string(mk[1], key=True)) + ":" + self.ddata(mv, vb)
                                  for mk, mv in ents) + "]"
        vals = dict(d[1])
        fields = b[1] if b[0] == "obj" else [(n, NONE) for n, _ in d[1]]
        return "(" + ",".join(self.ddata(vals.get(n, ("null",)), fb) for n, fb in fields) + ")"

    # -- top level (C10) -------------------------------------------------------
    def top(self, t, v) -> str:
        if self.js:
            return self.dtop(self.dyn(t, v))
        k = t.kind
        if k in ("opt", "box"):
            return "_" if v is None else self.top(t.args[0], v)
        if k in ("dyn", "json"):
            return self.dtop(self.dynv(t, v))
        if k in ("map", "hmap"):
            raise EncodeError("top-level-map", "C9", "a map is never a top-level value")
        if k == "struct":
            b = self.bind(t, [v], frozenset())
            return btext(b, self.typed) + ":" + self.data(t, v, b)
        if k == "vec":
            et = t.args[0]
            while et.kind == "box":
                et = et.args[0]
            if et.kind in ("dyn", "json"):
                return self.dtop(("arr", [self.dynv(et, e) for e in v]))
            if et.kind == "struct":
                if not v:
                    return "[]"
                b = self.bind(et, v, frozenset())
                return "[" + btext(b, self.typed) + "]:" + ",".join(self.data(et, e, b) for e in v)
            if self.contains(et):
                raise EncodeError("s8-no-binding", "C10",
                                  f"top-level array of {et}: an element is or contains a tuple or map")
            b = self.bind(t, [v], frozenset())
            return self.data(t, v, b)
        return self.data(t, v, self.bind(t, [v], frozenset()))

    def dtop(self, d) -> str:
        k = d[0]
        if k == "map":
            raise EncodeError("top-level-map", "C9", "a map is never a top-level value")
        if k == "obj":
            b = dshape(d)
            return btext(b, self.typed) + ":" + self.ddata(d, b)
        if k == "arr":
            els = d[1]
            if not els:
                return "[]"
            if all(e[0] == "obj" for e in els):
                b = NONE
                for i, e in enumerate(els):
                    b = merge(b, dshape(e, f"$[{i}]"), "$[]")
                return "[" + btext(b, self.typed) + "]:" + ",".join(self.ddata(e, b) for e in els)
            if any(dcontains(e) for e in els):
                raise EncodeError("s8-no-binding", "C10",
                                  "top-level array: an element is or contains a tuple or map (or a null row)")
            return "[" + ",".join(self.ddata(e, NONE) for e in els) + "]"
        return self.ddata(d, NONE)


# ---------------------------------------------------------------------------
# C12: pretty layout = asun-rs pretty_format with (a) ", " at every depth of
# an inline group and (b) no trailing newline.
# ---------------------------------------------------------------------------

PRETTY_MAX_WIDTH = 100


def _atom_len(src: bytes, i: int) -> int:
    n = len(src)
    c = src[i]
    if c == 0x22:  # "
        j = i + 1
        while j < n:
            if src[j] == 0x5C:
                j += 2
            elif src[j] == 0x22:
                return j + 1 - i
            else:
                j += 1
        return n - i
    if c == 0x2F and i + 1 < n and src[i + 1] == 0x2A:  # /*
        j = i + 2
        while j + 1 < n:
            if src[j] == 0x2A and src[j + 1] == 0x2F:
                return j + 2 - i
            j += 1
        return n - i
    return 0


class _Pretty:
    def __init__(self, src: bytes):
        self.src, self.out, self.pos, self.depth = src, bytearray(), 0, 0
        n = len(src)
        self.mat = [-1] * n
        stack, i = [], 0
        while i < n:
            a = _atom_len(src, i)
            if a:
                i += a
                continue
            c = src[i]
            if c in b"{([":
                stack.append(i)
            elif c in b"})]" and stack:
                j = stack.pop()
                self.mat[j], self.mat[i] = i, j
            i += 1

    def at(self, i):
        return self.src[i] if i < len(self.src) else None

    def write_top(self):
        s = self.src
        if self.pos >= len(s):
            return
        if s[self.pos] == 0x5B and self.at(self.pos + 1) == 0x7B:
            self.write_array_top()
        elif s[self.pos] == 0x7B:
            self.write_object_top()
        else:
            self.out += s[self.pos:]

    def write_object_top(self):
        s = self.src
        self.write_group()
        if self.pos < len(s) and s[self.pos] == 0x3A:
            self.out.append(0x3A)
            self.pos += 1
            if self.pos < len(s):
                close = self.mat[self.pos]
                if close >= 0 and close - self.pos < PRETTY_MAX_WIDTH:
                    self.write_inline(self.pos, close + 1)
                    self.pos = close + 1
                else:
                    self.out.append(0x0A)
                    self.depth += 1
                    self.write_indent()
                    self.write_group()
                    self.depth -= 1

    def write_array_top(self):
        s = self.src
        self.out.append(0x5B)
        self.pos += 1
        self.write_group()
        if self.pos < len(s) and s[self.pos] == 0x5D:
            self.out.append(0x5D)
            self.pos += 1
        if self.pos < len(s) and s[self.pos] == 0x3A:
            self.out += b":"
            self.pos += 1
        self.depth += 1
        first = True
        while self.pos < len(s):
            if s[self.pos] == 0x2C:
                self.pos += 1
            if self.pos >= len(s):
                break
            # Each row starts a line; zero rows leave `[{...}]:` alone (C12:
            # no trailing newline).
            self.out += b"\n" if first else b",\n"
            first = False
            self.write_indent()
            before = self.pos
            self.write_group()
            if self.pos == before:
                self.out.append(s[self.pos])
                self.pos += 1
        # C12 (b): no trailing newline.
        self.depth -= 1

    def write_group(self):
        s = self.src
        if self.pos >= len(s):
            return
        ch = s[self.pos]
        if ch not in b"{([":
            self.write_value()
            return
        if ch == 0x5B and self.at(self.pos + 1) == 0x7B:
            cb, ck = self.mat[self.pos + 1], self.mat[self.pos]
            if cb >= 0 and ck >= 0 and cb + 1 == ck:
                if ck - self.pos + 1 <= PRETTY_MAX_WIDTH:
                    self.write_inline(self.pos, ck + 1)
                    self.pos = ck + 1
                    return
                self.out.append(0x5B)
                self.pos += 1
                self.write_group()
                self.out.append(0x5D)
                self.pos += 1
                return
        close = self.mat[self.pos]
        if close < 0:
            self.out.append(ch)
            self.pos += 1
            return
        if close - self.pos + 1 <= PRETTY_MAX_WIDTH:
            self.write_inline(self.pos, close + 1)
            self.pos = close + 1
            return
        close_ch = s[close]
        self.out.append(ch)
        self.pos += 1
        if self.pos >= close:
            self.out.append(close_ch)
            self.pos = close + 1
            return
        self.out.append(0x0A)
        self.depth += 1
        first = True
        while self.pos < close:
            if not first and s[self.pos] == 0x2C:
                self.pos += 1
            if not first:
                self.out += b",\n"
            first = False
            self.write_indent()
            self.write_element(close)
        self.out.append(0x0A)
        self.depth -= 1
        self.write_indent()
        self.out.append(close_ch)
        self.pos = close + 1

    def write_element(self, boundary):
        s = self.src
        while self.pos < boundary and s[self.pos] != 0x2C:
            ch = s[self.pos]
            if ch in b"{([":
                self.write_group()
            elif _atom_len(s, self.pos):
                self.write_atom()
            else:
                self.out.append(ch)
                self.pos += 1

    def write_value(self):
        s = self.src
        while self.pos < len(s):
            ch = s[self.pos]
            if ch in b",)}]":
                break
            if _atom_len(s, self.pos):
                self.write_atom()
            else:
                self.out.append(ch)
                self.pos += 1

    def write_atom(self):
        end = self.pos + _atom_len(self.src, self.pos)
        self.out += self.src[self.pos:end]
        self.pos = end

    def write_inline(self, start, end):
        s = self.src
        depth, i = 0, start
        while i < end:
            a = min(_atom_len(s, i), end - i)
            if a:
                self.out += s[i:i + a]
                i += a
                continue
            ch = s[i]
            if ch in b"{([":
                depth += 1
            elif ch in b"})]":
                depth -= 1
            self.out.append(ch)
            if ch == 0x2C and depth >= 1:  # C12 (a): asun-rs spaces depth 1 only
                self.out.append(0x20)
            i += 1

    def write_indent(self):
        self.out += b"  " * self.depth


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


def pretty_format(text: str) -> str:
    if not text:
        return ""
    p = _Pretty(text.encode("utf-8"))
    p.write_top()
    return p.out.decode("utf-8")


# ---------------------------------------------------------------------------
# Expectations
# ---------------------------------------------------------------------------

PROFILES = {"rust": "static", "go": "static", "zig": "static", "js": "js"}


def expect(spec, case, profile: str) -> dict:
    """{mode: {"asun": text} | {"error": category, "rule": r, "message": m}}."""
    out = {}
    for typed in (False, True):
        enc = Encoder(spec, typed, profile == "js")
        try:
            text = enc.top(case.ty, case.value)
            d = depth(text)
            if d > MAX_DEPTH:
                raise EncodeError("depth-limit", "C13", f"depth {d} > {MAX_DEPTH}")
            res = {"asun": text}
            pres = {"asun": pretty_format(text)}
        except EncodeError as e:
            res = {"error": e.category, "rule": e.rule, "message": e.msg}
            pres = dict(res)
        out["typed" if typed else "plain"] = res
        out["pretty-typed" if typed else "pretty"] = pres
    return out


def expectations(spec, langs=gen.LANGS) -> dict:
    """{(case, lang, mode): expectation} for every generated (case, lang)."""
    res = {}
    cache = {}
    for c in spec.cases:
        for lang in langs:
            if not gen.generated(c, lang):
                continue
            prof = PROFILES[lang]
            if (c.name, prof) not in cache:
                cache[(c.name, prof)] = expect(spec, c, prof)
            for mode, e in cache[(c.name, prof)].items():
                res[(c.name, lang, mode)] = e
    return res


def write_jsonl(spec, exps, path, langs=gen.LANGS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for c in spec.cases:
        for lang in langs:
            for mode in gen.MODES:
                e = exps.get((c.name, lang, mode))
                if e is not None:
                    lines.append(json.dumps({"case": c.name, "lang": lang, "mode": mode, **e}, ensure_ascii=False))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", default="", help="regex: only these cases (with --show)")
    ap.add_argument("--show", action="store_true", help="print the expectations instead of writing them")
    ap.add_argument("--out", default=str(gen.HERE / "out" / "expected.jsonl"))
    args = ap.parse_args()
    spec = gen.load_spec()
    exps = expectations(spec)
    if not args.show:
        import pathlib
        write_jsonl(spec, exps, pathlib.Path(args.out))
        print(f"wrote {len(exps)} expectations to {args.out}")
        return 0
    rx = re.compile(args.case)
    for c in spec.cases:
        if not rx.search(c.name):
            continue
        print(f"== {c.name}  ({c.ty})")
        seen = {}
        for lang in gen.LANGS:
            for mode in gen.MODES:
                e = exps.get((c.name, lang, mode))
                if e is not None:
                    seen.setdefault((mode, json.dumps(e, ensure_ascii=False)), []).append(lang)
        for (mode, e), langs in seen.items():
            print(f"  {mode:<13} {','.join(langs):<16} {e}")
    return 0


if __name__ == "__main__":
    sys.exit(gen.run_deep(main))

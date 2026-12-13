#!/usr/bin/env python3
"""Generate per-language ASUN encoder programs from cases.json.

    python3 gen.py                 # writes gen/{rust,go,zig,js}/
    python3 gen.py --check         # only load + validate cases.json

Every generated program encodes every case it can express in the four text
modes and prints one JSON line per (case, mode):

    {"case": "...", "mode": "plain", "asun": "..."}     on success
    {"case": "...", "mode": "plain", "error": "..."}    on an encode error

run.py imports this module (load_spec / generated / tolerated) so both
scripts agree on what each language is expected to print.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import pathlib
import re
import struct
import sys
from dataclasses import dataclass, field

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
LANGS = ["rust", "go", "zig", "js"]
MODES = ["plain", "typed", "pretty", "pretty-typed"]
MODE_GROUPS = {
    "all": MODES,
    "typed": ["typed", "pretty-typed"],
    "untyped": ["plain", "pretty"],
}
PKG = {
    "rust": REPO / "asun-rs",
    "go": REPO / "asun-go",
    "zig": REPO / "asun-zig" / "src" / "asun.zig",
    "js": REPO / "asun-js" / "dist" / "index.js",
}

I64 = (-(1 << 63), (1 << 63) - 1)
U64 = (0, (1 << 64) - 1)
I32 = (-(1 << 31), (1 << 31) - 1)
SCALARS = {"i64", "u64", "i32", "f64", "f32", "bool", "str", "unit", "json"}
JS_SAFE = (1 << 53) - 1


class SpecError(Exception):
    pass


def run_deep(fn):
    """Run fn() in a thread with a 512 MB stack and a high recursion limit.

    The generators, the oracle and the checkers recurse once (or a few times)
    per nesting level; the depth-limit cases (CANONICAL.md C13) nest 129 deep.
    """
    import threading

    sys.setrecursionlimit(1_000_000)
    threading.stack_size(512 * 1024 * 1024)
    result, error = [], []

    def target():
        try:
            result.append(fn())
        except BaseException as e:  # noqa: BLE001 - re-raised in the caller's thread
            error.append(e)

    t = threading.Thread(target=target)
    t.start()
    t.join()
    if error:
        raise error[0]
    return result[0]


# ---------------------------------------------------------------------------
# Type expressions
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Ty:
    kind: str  # scalar name, json, opt, vec, box, dyn, map, hmap, tuple, struct, enum
    args: tuple = ()
    name: str = ""

    def __str__(self) -> str:
        if self.kind in ("struct", "enum"):
            return self.name
        if self.args:
            return f"{self.kind}<{','.join(map(str, self.args))}>"
        return self.kind


def parse_type(src: str, structs: dict, enums: dict) -> Ty:
    toks = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[<>,]|\S", src)
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else None

    def take(expect=None):
        nonlocal pos
        t = peek()
        if t is None or (expect is not None and t != expect):
            raise SpecError(f"bad type {src!r}: expected {expect or 'a type'} at token {pos}")
        pos += 1
        return t

    def one() -> Ty:
        name = take()
        if not re.match(r"[A-Za-z_]", name):
            raise SpecError(f"bad type {src!r}: unexpected {name!r}")
        args = []
        if peek() == "<":
            take("<")
            args.append(one())
            while peek() == ",":
                take(",")
                args.append(one())
            take(">")
        if name in SCALARS:
            if args:
                raise SpecError(f"bad type {src!r}: {name} takes no arguments")
            return Ty(name)
        if name in ("opt", "vec", "box", "dyn"):
            if len(args) != 1:
                raise SpecError(f"bad type {src!r}: {name}<T> takes one argument")
            return Ty(name, tuple(args))
        if name in ("map", "hmap"):
            keys = ("str", "i64", "any") if name == "map" else ("str", "i64")
            if len(args) != 2 or args[0].kind not in keys:
                raise SpecError(f"bad type {src!r}: {name}<{'|'.join(keys)},V>")
            return Ty(name, tuple(args))
        if name == "any":  # only as a map key: mixed string / integer keys (JS)
            if args:
                raise SpecError(f"bad type {src!r}: any takes no arguments")
            return Ty("any")
        if name == "tuple":
            if not args:
                raise SpecError(f"bad type {src!r}: tuple<...> needs elements")
            return Ty("tuple", tuple(args))
        if args:
            raise SpecError(f"bad type {src!r}: {name} takes no arguments")
        if name in structs:
            return Ty("struct", name=name)
        if name in enums:
            return Ty("enum", name=name)
        raise SpecError(f"bad type {src!r}: unknown type {name!r}")

    t = one()
    if pos != len(toks):
        raise SpecError(f"bad type {src!r}: trailing tokens")
    return t


def walk_types(t: Ty):
    yield t
    for a in t.args:
        yield from walk_types(a)


# ---------------------------------------------------------------------------
# Spec loading
# ---------------------------------------------------------------------------


@dataclass
class Variant:
    name: str
    kind: str  # unit, newtype, tuple, struct
    types: list = field(default_factory=list)  # newtype/tuple: [Ty]; struct: [(name, Ty)]


@dataclass
class Case:
    name: str
    cat: str
    ty: Ty
    value: object  # normalized (see norm())
    raw: object
    only: list | None = None
    reason: str = ""
    skip: dict = field(default_factory=dict)  # lang -> {"generate", "modes", "reason"}
    expect: str | None = None
    note: str = ""


@dataclass
class Spec:
    structs: dict  # name -> [(field name, Ty)]
    enums: dict  # name -> [Variant]
    cases: list  # [Case]
    by_name: dict


def _int(v, lo_hi, path):
    if isinstance(v, bool):
        raise SpecError(f"{path}: expected integer, got bool")
    if isinstance(v, str) and re.fullmatch(r"-?[0-9]+", v):
        v = int(v)
    if not isinstance(v, int):
        raise SpecError(f"{path}: expected integer (number or decimal string), got {v!r}")
    if not lo_hi[0] <= v <= lo_hi[1]:
        raise SpecError(f"{path}: {v} out of range")
    return v


def _float(v, path):
    if isinstance(v, bool):
        raise SpecError(f"{path}: expected float, got bool")
    if isinstance(v, str):
        if v in ("nan", "inf", "-inf"):
            return float(v)
        try:
            return float(v)
        except ValueError:
            raise SpecError(f"{path}: bad float string {v!r}")
    if isinstance(v, (int, float)):
        return float(v)
    raise SpecError(f"{path}: expected float, got {v!r}")


def norm(spec: Spec, t: Ty, v, path: str):
    """Validate a JSON value against a type and return its normalized form.

    ints -> int, f64 -> float, opt none / unit -> None, vec/tuple -> list,
    map -> list of (key, value) in insertion order, struct -> dict in field
    order, enum -> (Variant, payload).
    """
    k = t.kind
    if k == "i64":
        return _int(v, I64, path)
    if k == "u64":
        return _int(v, U64, path)
    if k == "i32":
        return _int(v, I32, path)
    if k == "f64":
        return _float(v, path)
    if k == "f32":
        x = _float(v, path)
        return x if math.isnan(x) or math.isinf(x) else struct.unpack("<f", struct.pack("<f", x))[0]
    if k == "any":  # a mixed map key
        if isinstance(v, str):
            return v
        return _int(v, I64, path)
    if k == "bool":
        if not isinstance(v, bool):
            raise SpecError(f"{path}: expected bool, got {v!r}")
        return v
    if k == "str":
        if not isinstance(v, str):
            raise SpecError(f"{path}: expected string, got {v!r}")
        return v
    if k == "unit":
        if v is not None:
            raise SpecError(f"{path}: unit is written null")
        return None
    if k == "json":  # any JSON value, encoded dynamically (Go any, Zig std.json.Value, JS)
        return v
    if k == "opt":
        return None if v is None else norm(spec, t.args[0], v, path)
    if k in ("box", "dyn"):
        return norm(spec, t.args[0], v, path)
    if k == "vec":
        if not isinstance(v, list):
            raise SpecError(f"{path}: expected array")
        return [norm(spec, t.args[0], e, f"{path}[{i}]") for i, e in enumerate(v)]
    if k == "tuple":
        if not isinstance(v, list) or len(v) != len(t.args):
            raise SpecError(f"{path}: expected {len(t.args)}-element array")
        return [norm(spec, a, e, f"{path}[{i}]") for i, (a, e) in enumerate(zip(t.args, v))]
    if k in ("map", "hmap"):
        if not isinstance(v, list) or not all(isinstance(e, list) and len(e) == 2 for e in v):
            raise SpecError(f"{path}: a map is a list of [key, value] pairs")
        out, seen = [], set()
        for i, (mk, mv) in enumerate(v):
            nk = norm(spec, t.args[0], mk, f"{path}<key {i}>")
            if nk in seen:
                raise SpecError(f"{path}: duplicate key {nk!r}")
            seen.add(nk)
            out.append((nk, norm(spec, t.args[1], mv, f"{path}[{nk!r}]")))
        return out
    if k == "struct":
        fields = spec.structs[t.name]
        if not isinstance(v, dict):
            raise SpecError(f"{path}: expected object for {t.name}")
        names = [n for n, _ in fields]
        if set(v) != set(names):
            raise SpecError(f"{path}: {t.name} needs exactly fields {names}, got {list(v)}")
        return {n: norm(spec, ft, v[n], f"{path}.{n}") for n, ft in fields}
    if k == "enum":
        variants = {var.name: var for var in spec.enums[t.name]}
        if isinstance(v, str):
            var = variants.get(v)
            if var is None or var.kind != "unit":
                raise SpecError(f"{path}: {v!r} is not a unit variant of {t.name}")
            return (var, None)
        if not isinstance(v, dict) or len(v) != 1:
            raise SpecError(f"{path}: enum value is \"Variant\" or {{\"Variant\": payload}}")
        (vn, pv), = v.items()
        var = variants.get(vn)
        if var is None or var.kind == "unit":
            raise SpecError(f"{path}: {vn!r} is not a payload variant of {t.name}")
        if var.kind == "newtype":
            return (var, norm(spec, var.types[0], pv, f"{path}.{vn}"))
        if var.kind == "tuple":
            if not isinstance(pv, list) or len(pv) != len(var.types):
                raise SpecError(f"{path}.{vn}: expected {len(var.types)}-element array")
            return (var, [norm(spec, a, e, f"{path}.{vn}[{i}]") for i, (a, e) in enumerate(zip(var.types, pv))])
        if not isinstance(pv, dict) or set(pv) != {n for n, _ in var.types}:
            raise SpecError(f"{path}.{vn}: expected fields {[n for n, _ in var.types]}")
        return (var, {n: norm(spec, ft, pv[n], f"{path}.{vn}.{n}") for n, ft in var.types})
    raise SpecError(f"{path}: unhandled type {t}")


def _subst(v, s):
    if v == "$v":
        return s
    if isinstance(v, list):
        return [_subst(e, s) for e in v]
    if isinstance(v, dict):
        return {(s if k == "$v" else k): _subst(e, s) for k, e in v.items()}
    return v


def _parse_skips(raw: list, path: str) -> dict:
    out = {}
    for s in raw or []:
        lang = s.get("lang")
        if lang not in LANGS:
            raise SpecError(f"{path}: skip lang must be one of {LANGS}")
        if lang in out:
            raise SpecError(f"{path}: duplicate skip for {lang}")
        if not s.get("reason"):
            raise SpecError(f"{path}: skip for {lang} needs a reason")
        modes = s.get("modes", "all")
        if isinstance(modes, str):
            if modes not in MODE_GROUPS:
                raise SpecError(f"{path}: modes group must be one of {list(MODE_GROUPS)}")
            modes = MODE_GROUPS[modes]
        if not set(modes) <= set(MODES):
            raise SpecError(f"{path}: unknown modes {modes}")
        out[lang] = {"generate": bool(s.get("generate", True)), "modes": list(modes), "reason": s["reason"]}
    return out


def load_spec(path: pathlib.Path | str = HERE / "cases.json") -> Spec:
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    raw_types = data.get("types", {})
    raw_enums = data.get("enums", {})
    structs, enums = {}, {}
    for n in list(raw_types) + list(raw_enums):
        if not re.fullmatch(r"[A-Z][A-Za-z0-9]*", n):
            raise SpecError(f"type name {n!r} must be CamelCase ASCII")
    if set(raw_types) & set(raw_enums):
        raise SpecError("a name is both a struct and an enum")
    # Two passes so types may refer to each other (and themselves).
    for n in raw_types:
        structs[n] = None
    for n in raw_enums:
        enums[n] = None
    for n, fields in raw_types.items():
        names = [f[0] for f in fields]
        if len(set(names)) != len(names):
            raise SpecError(f"{n}: duplicate field names")
        structs[n] = [(f[0], parse_type(f[1], structs, enums)) for f in fields]
    for n, variants in raw_enums.items():
        out = []
        for v in variants:
            vn = v["name"]
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", vn):
                raise SpecError(f"{n}: variant name {vn!r} must be a plain identifier")
            if "newtype" in v:
                out.append(Variant(vn, "newtype", [parse_type(v["newtype"], structs, enums)]))
            elif "tuple" in v:
                out.append(Variant(vn, "tuple", [parse_type(x, structs, enums) for x in v["tuple"]]))
            elif "fields" in v:
                fl = [(f[0], parse_type(f[1], structs, enums)) for f in v["fields"]]
                for fn, _ in fl:
                    if not re.fullmatch(r"[a-z_][a-z0-9_]*", fn):
                        raise SpecError(f"{n}.{vn}: field {fn!r} must be a plain identifier")
                out.append(Variant(vn, "struct", fl))
            else:
                out.append(Variant(vn, "unit"))
        enums[n] = out
    spec = Spec(structs, enums, [], {})

    raw_cases = list(data.get("cases", []))
    samples = data.get("samples", {})
    for tpl in data.get("templates", []):
        for slug, s in samples[tpl["over"]]:
            c = {k: v for k, v in tpl.items() if k not in ("over", "case", "value")}
            c["case"] = tpl["case"].format(slug=slug)
            c["value"] = _subst(tpl["value"], s)
            raw_cases.append(c)

    for rc in raw_cases:
        name = rc["case"]
        if name in spec.by_name:
            raise SpecError(f"duplicate case {name}")
        if not re.fullmatch(r"[A-Za-z0-9_.\-]+", name):
            raise SpecError(f"case name {name!r} must match [A-Za-z0-9_.-]+")
        ty = parse_type(rc["type"], structs, enums)
        only = rc.get("only")
        if only is not None and (not set(only) <= set(LANGS) or not rc.get("reason")):
            raise SpecError(f"{name}: only must list languages and come with a reason")
        if rc.get("expect") not in (None, "error"):
            raise SpecError(f"{name}: expect must be \"error\"")
        c = Case(
            name=name,
            cat=rc.get("cat", "misc"),
            ty=ty,
            value=norm(spec, ty, rc["value"], name),
            raw=rc["value"],
            only=only,
            reason=rc.get("reason", ""),
            skip=_parse_skips(rc.get("skip"), name),
            expect=rc.get("expect"),
            note=rc.get("note", ""),
        )
        spec.cases.append(c)
        spec.by_name[name] = c
    return spec


def generated(case: Case, lang: str) -> bool:
    """Whether `lang`'s program contains the case at all."""
    if case.only is not None and lang not in case.only:
        return False
    s = case.skip.get(lang)
    return not (s and not s["generate"])


def not_generated_reason(case: Case, lang: str) -> str:
    if case.only is not None and lang not in case.only:
        return case.reason
    return case.skip[lang]["reason"]


def tolerated(case: Case, lang: str, mode: str) -> str | None:
    """The skip reason when a difference of `lang` in `mode` is expected."""
    s = case.skip.get(lang)
    if s and s["generate"] and mode in s["modes"]:
        return s["reason"]
    return None


def lang_cases(spec: Spec, lang: str) -> list:
    return [c for c in spec.cases if generated(c, lang)]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def f64_bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def f32_bits(x: float) -> int:
    return struct.unpack("<I", struct.pack("<f", x))[0]


def used_structs(spec: Spec, cases: list) -> list:
    """Struct and enum names reachable from the cases, in spec order."""
    seen = set()

    def visit(t: Ty):
        for s in walk_types(t):
            if s.kind == "struct" and s.name not in seen:
                seen.add(s.name)
                for _, ft in spec.structs[s.name]:
                    visit(ft)
            elif s.kind == "enum" and s.name not in seen:
                seen.add(s.name)
                for var in spec.enums[s.name]:
                    for x in var.types:
                        visit(x[1] if isinstance(x, tuple) else x)

    for c in cases:
        visit(c.ty)
    order = list(spec.structs) + list(spec.enums)
    return [n for n in order if n in seen]


def escape_str(s: str, simple: dict, other) -> str:
    out = []
    for ch in s:
        if ch in simple:
            out.append(simple[ch])
        else:
            o = ord(ch)
            if o < 0x20 or 0x7F <= o < 0xA0 or o in (0x2028, 0x2029, 0xFEFF):
                out.append(other(o))
            else:
                out.append(ch)
    return '"' + "".join(out) + '"'


_SIMPLE = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


def rust_str(s):
    return escape_str(s, _SIMPLE, lambda o: f"\\u{{{o:x}}}")


def go_str(s):
    return escape_str(s, _SIMPLE, lambda o: f"\\u{o:04x}")


def zig_str(s):
    return escape_str(s, _SIMPLE, lambda o: f"\\x{o:02x}" if o < 0x80 else f"\\u{{{o:x}}}")


def js_str(s):
    return json.dumps(s)


def to_json(spec: Spec, t: Ty, v):
    """The logical value as plain JSON (for dynamic-value languages)."""
    k = t.kind
    if v is None or k in ("i64", "u64", "i32", "bool", "str", "json"):
        return v
    if k in ("f64", "f32"):
        if math.isnan(v) or math.isinf(v):
            raise SpecError("dyn<T>: non-finite floats have no JSON form")
        return v
    if k in ("opt", "box", "dyn"):
        return to_json(spec, t.args[0], v)
    if k in ("vec", "tuple"):
        args = t.args if k == "tuple" else [t.args[0]] * len(v)
        return [to_json(spec, a, e) for a, e in zip(args, v)]
    if k == "struct":
        return {n: to_json(spec, ft, v[n]) for n, ft in spec.structs[t.name]}
    raise SpecError(f"dyn<T>: {t} has no plain JSON form")


# ---------------------------------------------------------------------------
# Rust
# ---------------------------------------------------------------------------

RUST_KEYWORDS = {
    "abstract", "as", "async", "await", "become", "box", "break", "const", "continue",
    "crate", "do", "dyn", "else", "enum", "extern", "false", "final", "fn", "for",
    "gen", "if", "impl", "in", "let", "loop", "macro", "match", "mod", "move", "mut",
    "override", "priv", "pub", "ref", "return", "Self", "self", "static", "struct",
    "super", "trait", "true", "try", "type", "typeof", "unsafe", "unsized", "use",
    "virtual", "where", "while", "yield",
}


def rust_field_ident(name: str, i: int) -> tuple[str, bool]:
    if re.fullmatch(r"[a-z_][a-z0-9_]*", name) and name != "_" and name not in RUST_KEYWORDS:
        return name, False
    return f"f{i}", True


def rust_ty(t: Ty) -> str:
    k = t.kind
    simple = {"i64": "i64", "u64": "u64", "i32": "i32", "f64": "f64", "f32": "f32", "bool": "bool", "str": "String", "unit": "()"}
    if k in simple:
        return simple[k]
    if k == "any":
        raise SpecError("rust: mixed map keys are not expressible")
    if k == "json":
        raise SpecError("rust: json is not expressible (asun-rs has no dynamic value type); skip rust")
    if k == "opt":
        return f"Option<{rust_ty(t.args[0])}>"
    if k == "vec":
        return f"Vec<{rust_ty(t.args[0])}>"
    if k == "box":
        return f"Box<{rust_ty(t.args[0])}>"
    if k == "dyn":
        raise SpecError("rust: dyn<T> is not expressible (asun-rs has no dynamic value type); skip rust")
    if k == "map":
        return f"BTreeMap<{rust_ty(t.args[0])}, {rust_ty(t.args[1])}>"
    if k == "hmap":
        return f"HashMap<{rust_ty(t.args[0])}, {rust_ty(t.args[1])}>"
    if k == "tuple":
        inner = ", ".join(rust_ty(a) for a in t.args)
        return f"({inner},)" if len(t.args) == 1 else f"({inner})"
    return t.name


def rust_val(spec: Spec, t: Ty, v) -> str:
    k = t.kind
    if k == "i64":
        return "i64::MIN" if v == I64[0] else f"{v}i64"
    if k == "u64":
        return f"{v}u64"
    if k == "i32":
        return "i32::MIN" if v == I32[0] else f"{v}i32"
    if k == "f64":
        return f"f64::from_bits(0x{f64_bits(v):016x})"
    if k == "f32":
        return f"f32::from_bits(0x{f32_bits(v):08x})"
    if k == "bool":
        return "true" if v else "false"
    if k == "str":
        return f"String::from({rust_str(v)})"
    if k == "unit":
        return "()"
    if k == "opt":
        return "None" if v is None else f"Some({rust_val(spec, t.args[0], v)})"
    if k == "box":
        return f"Box::new({rust_val(spec, t.args[0], v)})"
    if k == "vec":
        return "vec![" + ", ".join(rust_val(spec, t.args[0], e) for e in v) + "]"
    if k == "tuple":
        inner = ", ".join(rust_val(spec, a, e) for a, e in zip(t.args, v))
        return f"({inner},)" if len(v) == 1 else f"({inner})"
    if k in ("map", "hmap"):
        mt = "BTreeMap" if k == "map" else "HashMap"
        if not v:
            return f"{mt}::new()"
        kt, vt = t.args
        return f"{mt}::from([" + ", ".join(f"({rust_val(spec, kt, mk)}, {rust_val(spec, vt, mv)})" for mk, mv in v) + "])"
    if k == "struct":
        parts = []
        for i, (fname, ft) in enumerate(spec.structs[t.name]):
            ident, _ = rust_field_ident(fname, i)
            parts.append(f"{ident}: {rust_val(spec, ft, v[fname])}")
        return t.name + " { " + ", ".join(parts) + " }"
    if k == "enum":
        var, pv = v
        if var.kind == "unit":
            return f"{t.name}::{var.name}"
        if var.kind == "newtype":
            return f"{t.name}::{var.name}({rust_val(spec, var.types[0], pv)})"
        if var.kind == "tuple":
            return f"{t.name}::{var.name}(" + ", ".join(rust_val(spec, a, e) for a, e in zip(var.types, pv)) + ")"
        return f"{t.name}::{var.name} {{ " + ", ".join(f"{fn}: {rust_val(spec, ft, pv[fn])}" for fn, ft in var.types) + " }"
    raise SpecError(f"rust: unhandled {t}")


RUST_PRELUDE = r'''// GENERATED by conformance/canonical/gen.py from cases.json -- do not edit.
#![allow(dead_code, unused_imports, non_camel_case_types, non_snake_case, clippy::all)]
#![recursion_limit = "1024"]

use asun::{encode, encode_pretty, encode_pretty_typed, encode_typed, AsunEncode};
use std::collections::{BTreeMap, HashMap};
use std::io::Write;
use std::panic::{catch_unwind, AssertUnwindSafe};

fn json_str(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn line(out: &mut impl Write, case: &str, mode: &str, r: std::thread::Result<asun::Result<String>>) {
    let (key, val) = match r {
        Ok(Ok(s)) => ("asun", s),
        Ok(Err(e)) => ("error", e.to_string()),
        Err(p) => {
            let msg = p
                .downcast_ref::<String>()
                .cloned()
                .or_else(|| p.downcast_ref::<&str>().map(|s| s.to_string()))
                .unwrap_or_default();
            ("error", format!("panic: {msg}"))
        }
    };
    writeln!(out, "{{\"case\":{},\"mode\":{},\"{}\":{}}}", json_str(case), json_str(mode), key, json_str(&val)).unwrap();
}

fn emit<T: AsunEncode>(out: &mut impl Write, case: &str, v: &T) {
    line(out, case, "plain", catch_unwind(AssertUnwindSafe(|| encode(v))));
    line(out, case, "typed", catch_unwind(AssertUnwindSafe(|| encode_typed(v))));
    line(out, case, "pretty", catch_unwind(AssertUnwindSafe(|| encode_pretty(v))));
    line(out, case, "pretty-typed", catch_unwind(AssertUnwindSafe(|| encode_pretty_typed(v))));
}
'''


def gen_rust(spec: Spec, out: pathlib.Path) -> None:
    cases = lang_cases(spec, "rust")
    src = [RUST_PRELUDE]
    for n in used_structs(spec, cases):
        if n in spec.structs:
            fields = spec.structs[n]
            src.append("#[derive(AsunEncode)]")
            if not fields:
                src.append(f"struct {n} {{}}\n")
                continue
            src.append(f"struct {n} {{")
            for i, (fname, ft) in enumerate(fields):
                ident, rename = rust_field_ident(fname, i)
                if rename:
                    src.append(f"    #[asun(rename = {rust_str(fname)})]")
                src.append(f"    {ident}: {rust_ty(ft)},")
            src.append("}\n")
        else:
            src.append("#[derive(AsunEncode)]")
            src.append(f"enum {n} {{")
            for var in spec.enums[n]:
                if var.kind == "unit":
                    src.append(f"    {var.name},")
                elif var.kind in ("newtype", "tuple"):
                    src.append(f"    {var.name}(" + ", ".join(rust_ty(x) for x in var.types) + "),")
                else:
                    src.append(f"    {var.name} {{ " + ", ".join(f"{fn}: {rust_ty(ft)}" for fn, ft in var.types) + " },")
            src.append("}\n")
    chunk = 40
    fns = []
    for ci in range(0, len(cases), chunk):
        name = f"cases_{ci // chunk}"
        fns.append(name)
        src.append(f"fn {name}(out: &mut impl Write) {{")
        for c in cases[ci:ci + chunk]:
            src.append(f"    {{ let v: {rust_ty(c.ty)} = {rust_val(spec, c.ty, c.value)}; emit(out, {rust_str(c.name)}, &v); }}")
        src.append("}\n")
    src.append("fn main() {")
    src.append("    std::panic::set_hook(Box::new(|_| {}));")
    src.append("    let stdout = std::io::stdout();")
    src.append("    let mut out = std::io::BufWriter::new(stdout.lock());")
    for f in fns:
        src.append(f"    {f}(&mut out);")
    src.append("    out.flush().unwrap();")
    src.append("}")
    d = out / "rust"
    (d / "src").mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(PKG["rust"], d)
    (d / "Cargo.toml").write_text(
        "# GENERATED by conformance/canonical/gen.py -- do not edit.\n"
        "[package]\nname = \"asun-canonical-rust\"\nversion = \"0.0.0\"\nedition = \"2024\"\npublish = false\n\n"
        f"[dependencies]\nasun = {{ path = \"{rel}\" }}\n\n[workspace]\n",
        encoding="utf-8",
    )
    (d / "src" / "main.rs").write_text("\n".join(src) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Go
# ---------------------------------------------------------------------------


def go_ty(t: Ty) -> str:
    k = t.kind
    simple = {"i64": "int64", "u64": "uint64", "i32": "int32", "f64": "float64", "f32": "float32", "bool": "bool", "str": "string"}
    if k in simple:
        return simple[k]
    if k == "opt":
        inner = t.args[0]
        if inner.kind == "box":  # opt<box<T>> is one pointer
            return go_ty(inner)
        if inner.kind == "opt":
            raise SpecError("go: opt<opt<T>> is not expressible")
        return "*" + go_ty(inner)
    if k == "box":
        return "*" + go_ty(t.args[0])
    if k in ("dyn", "json"):
        return "any"
    if k == "vec":
        return "[]" + go_ty(t.args[0])
    if k in ("map", "hmap"):
        return f"map[{go_ty(t.args[0])}]{go_ty(t.args[1])}"
    if k == "struct":
        return t.name
    raise SpecError(f"go: {t} is not expressible")


def go_val(spec: Spec, t: Ty, v) -> str:
    k = t.kind
    if k == "i64":
        return f"int64({v})"
    if k == "u64":
        return f"uint64({v})"
    if k == "i32":
        return f"int32({v})"
    if k == "f64":
        return f"math.Float64frombits(0x{f64_bits(v):016x})"
    if k == "f32":
        return f"math.Float32frombits(0x{f32_bits(v):08x})"
    if k == "bool":
        return "true" if v else "false"
    if k == "str":
        return go_str(v)
    if k == "dyn":
        if v is None:
            return "nil"  # an untyped nil interface
        return go_val(spec, t.args[0], v)
    if k == "json":
        return go_json(v)
    if k in ("opt", "box"):
        inner = t.args[0]
        if v is None:
            return f"({go_ty(t)})(nil)"
        if k == "opt" and inner.kind == "box":
            return go_val(spec, inner, v)
        if inner.kind == "struct":
            return "&" + go_val(spec, inner, v)
        return f"ptr({go_val(spec, inner, v)})"
    if k == "vec":
        return f"{go_ty(t)}{{" + ", ".join(go_val(spec, t.args[0], e) for e in v) + "}"
    if k in ("map", "hmap"):
        kt, vt = t.args
        return f"{go_ty(t)}{{" + ", ".join(f"{go_val(spec, kt, mk)}: {go_val(spec, vt, mv)}" for mk, mv in v) + "}"
    if k == "struct":
        parts = [f"F{i}: {go_val(spec, ft, v[fname])}" for i, (fname, ft) in enumerate(spec.structs[t.name])]
        return t.name + "{" + ", ".join(parts) + "}"
    raise SpecError(f"go: {t} is not expressible")


def go_json(v) -> str:
    """A JSON value as a Go value: objects become anonymous structs (fields in
    order, typed `any`), arrays []any, numbers int64 / float64."""
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return f"int64({v})"
    if isinstance(v, float):
        return f"math.Float64frombits(0x{f64_bits(v):016x})"
    if isinstance(v, str):
        return go_str(v)
    if isinstance(v, list):
        return "[]any{" + ", ".join(go_json(e) for e in v) + "}"
    names = list(v)
    for n in names:
        if "`" in n:
            raise SpecError(f"go: field name {n!r} cannot go in a struct tag")
    ty = "struct{ " + "; ".join(f"F{i} any `asun:{go_str(n)}`" for i, n in enumerate(names)) + " }"
    return ty + "{" + ", ".join(f"F{i}: {go_json(v[n])}" for i, n in enumerate(names)) + "}"


GO_PRELUDE = r'''// GENERATED by conformance/canonical/gen.py from cases.json -- do not edit.
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"math"
	"os"

	asun "github.com/asunLab/asun-go"
)

var _ = math.Float64frombits

func ptr[T any](v T) *T { return &v }

var out = bufio.NewWriter(os.Stdout)

func jstr(s string) string {
	b, _ := json.Marshal(s)
	return string(b)
}

func line(name, mode string, f func(any) ([]byte, error), v any) {
	var b []byte
	var err error
	func() {
		defer func() {
			if r := recover(); r != nil {
				err = fmt.Errorf("panic: %v", r)
			}
		}()
		b, err = f(v)
	}()
	if err != nil {
		fmt.Fprintf(out, "{\"case\":%s,\"mode\":%s,\"error\":%s}\n", jstr(name), jstr(mode), jstr(err.Error()))
		return
	}
	fmt.Fprintf(out, "{\"case\":%s,\"mode\":%s,\"asun\":%s}\n", jstr(name), jstr(mode), jstr(string(b)))
}

func emit(name string, v any) {
	line(name, "plain", asun.Encode, v)
	line(name, "typed", asun.EncodeTyped, v)
	line(name, "pretty", asun.EncodePretty, v)
	line(name, "pretty-typed", asun.EncodePrettyTyped, v)
}
'''


def gen_go(spec: Spec, out: pathlib.Path) -> None:
    cases = lang_cases(spec, "go")
    src = [GO_PRELUDE]
    for n in used_structs(spec, cases):
        if n not in spec.structs:
            raise SpecError(f"go: enum {n} is not expressible (mark the case only/skip)")
        fields = spec.structs[n]
        src.append(f"type {n} struct {{")
        for i, (fname, ft) in enumerate(fields):
            if "`" in fname:
                raise SpecError(f"go: field name {fname!r} cannot go in a struct tag")
            src.append(f"\tF{i} {go_ty(ft)} `asun:{go_str(fname)}`")
        src.append("}\n")
    src.append("func main() {")
    src.append("\tdefer out.Flush()")
    for c in cases:
        src.append(f"\t{{\n\t\tvar v {go_ty(c.ty)} = {go_val(spec, c.ty, c.value)}\n\t\temit({go_str(c.name)}, v)\n\t}}")
    src.append("}")
    d = out / "go"
    d.mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(PKG["go"], d)
    (d / "go.mod").write_text(
        "// GENERATED by conformance/canonical/gen.py -- do not edit.\n"
        "module asun-canonical-go\n\ngo 1.24.0\n\n"
        "require github.com/asunLab/asun-go v0.0.0\n\n"
        f"replace github.com/asunLab/asun-go => {rel}\n",
        encoding="utf-8",
    )
    (d / "main.go").write_text("\n".join(src) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Zig
# ---------------------------------------------------------------------------


def zig_ident(name: str) -> str:
    if name == "":
        raise SpecError("zig: identifiers cannot be empty")
    return "@" + zig_str(name)


def zig_ty(spec: Spec, t: Ty) -> str:
    k = t.kind
    simple = {"i64": "i64", "u64": "u64", "i32": "i32", "f64": "f64", "f32": "f32", "bool": "bool", "str": "[]const u8", "unit": "void"}
    if k in simple:
        return simple[k]
    if k == "opt":
        return "?" + zig_ty(spec, t.args[0])
    if k == "box":
        return "*const " + zig_ty(spec, t.args[0])
    if k in ("dyn", "json"):
        return "std.json.Value"
    if k == "vec":
        return "[]const " + zig_ty(spec, t.args[0])
    if k == "map":
        kt, vt = t.args
        if kt.kind == "str":
            return f"std.array_hash_map.String({zig_ty(spec, vt)})"
        return f"std.array_hash_map.Auto(i64, {zig_ty(spec, vt)})"
    if k == "hmap":
        kt, vt = t.args
        if kt.kind == "str":
            return f"std.StringHashMapUnmanaged({zig_ty(spec, vt)})"
        return f"std.AutoHashMapUnmanaged(i64, {zig_ty(spec, vt)})"
    if k == "any":
        raise SpecError("zig: mixed map keys are not expressible")
    if k == "tuple":
        return "struct { " + ", ".join(zig_ty(spec, a) for a in t.args) + " }"
    return t.name


def zig_val(spec: Spec, t: Ty, v) -> str:
    k = t.kind
    if k in ("i64", "u64", "i32"):
        return f"@as({k}, {v})"
    if k == "f64":
        return f"@as(f64, @bitCast(@as(u64, 0x{f64_bits(v):016x})))"
    if k == "f32":
        return f"@as(f32, @bitCast(@as(u32, 0x{f32_bits(v):08x})))"
    if k == "bool":
        return "true" if v else "false"
    if k == "str":
        return zig_str(v)
    if k == "unit":
        return "{}"
    if k == "opt":
        return "null" if v is None else zig_val(spec, t.args[0], v)
    if k == "box":
        inner = t.args[0]
        return f"try box({zig_ty(spec, inner)}, g, {zig_val(spec, inner, v)})"
    if k == "dyn":
        return f"try dyn(g, {zig_str(json.dumps(to_json(spec, t.args[0], v)))})"
    if k == "json":
        return f"try dyn(g, {zig_str(json.dumps(v))})"
    if k == "vec":
        et = zig_ty(spec, t.args[0])
        return f"try dupe({et}, g, &[_]{et}{{ " + ", ".join(zig_val(spec, t.args[0], e) for e in v) + " })"
    if k == "tuple":
        return ".{ " + ", ".join(zig_val(spec, a, e) for a, e in zip(t.args, v)) + " }"
    if k in ("map", "hmap"):
        kt, vt = t.args
        vts = zig_ty(spec, vt)
        keys = ", ".join(zig_val(spec, kt, mk) for mk, _ in v)
        vals = ", ".join(zig_val(spec, vt, mv) for _, mv in v)
        kts = "[]const u8" if kt.kind == "str" else "i64"
        fn = ("str" if kt.kind == "str" else "int") + ("Map" if k == "map" else "HashMap")
        return f"try {fn}({vts}, g, &[_]{kts}{{ {keys} }}, &[_]{vts}{{ {vals} }})"
    if k == "struct":
        parts = [f".{zig_ident(fname)} = {zig_val(spec, ft, v[fname])}" for fname, ft in spec.structs[t.name]]
        return t.name + "{ " + ", ".join(parts) + " }"
    if k == "enum":
        var, pv = v
        variants = spec.enums[t.name]
        if all(x.kind == "unit" for x in variants):
            return f"{t.name}.{zig_ident(var.name)}"
        if var.kind == "unit":
            return f"{t.name}{{ .{zig_ident(var.name)} = {{}} }}"
        if var.kind == "newtype":
            return f"{t.name}{{ .{zig_ident(var.name)} = {zig_val(spec, var.types[0], pv)} }}"
        if var.kind == "tuple":
            payload = ".{ " + ", ".join(zig_val(spec, a, e) for a, e in zip(var.types, pv)) + " }"
        else:
            payload = ".{ " + ", ".join(f".{zig_ident(fn)} = {zig_val(spec, ft, pv[fn])}" for fn, ft in var.types) + " }"
        return f"{t.name}{{ .{zig_ident(var.name)} = {payload} }}"
    raise SpecError(f"zig: unhandled {t}")


ZIG_PRELUDE = r'''// GENERATED by conformance/canonical/gen.py from cases.json -- do not edit.
const std = @import("std");
const asun = @import("asun");
const Allocator = std.mem.Allocator;

fn dupe(comptime T: type, g: Allocator, items: []const T) ![]const T {
    return g.dupe(T, items);
}

fn dyn(g: Allocator, text: []const u8) !std.json.Value {
    return std.json.parseFromSliceLeaky(std.json.Value, g, text, .{});
}

fn box(comptime T: type, g: Allocator, v: T) !*const T {
    const p = try g.create(T);
    p.* = v;
    return p;
}

fn strMap(comptime V: type, g: Allocator, keys: []const []const u8, vals: []const V) !std.array_hash_map.String(V) {
    var m: std.array_hash_map.String(V) = .empty;
    for (keys, vals) |k, v| try m.put(g, k, v);
    return m;
}

fn intMap(comptime V: type, g: Allocator, keys: []const i64, vals: []const V) !std.array_hash_map.Auto(i64, V) {
    var m: std.array_hash_map.Auto(i64, V) = .empty;
    for (keys, vals) |k, v| try m.put(g, k, v);
    return m;
}

fn strHashMap(comptime V: type, g: Allocator, keys: []const []const u8, vals: []const V) !std.StringHashMapUnmanaged(V) {
    var m: std.StringHashMapUnmanaged(V) = .empty;
    for (keys, vals) |k, v| try m.put(g, k, v);
    return m;
}

fn intHashMap(comptime V: type, g: Allocator, keys: []const i64, vals: []const V) !std.AutoHashMapUnmanaged(i64, V) {
    var m: std.AutoHashMapUnmanaged(i64, V) = .empty;
    for (keys, vals) |k, v| try m.put(g, k, v);
    return m;
}

const Ok = struct { case: []const u8, mode: []const u8, asun: []const u8 };
const Err = struct { case: []const u8, mode: []const u8, @"error": []const u8 };

fn emit(comptime T: type, io: std.Io, g: Allocator, name: []const u8, v: T) !void {
    const modes = [_][]const u8{ "plain", "typed", "pretty", "pretty-typed" };
    inline for (0..4) |i| {
        const r: anyerror![]const u8 = if (i == 0)
            asun.encode(T, v, g)
        else if (i == 1)
            asun.encodeTyped(T, v, g)
        else if (i == 2)
            asun.encodePretty(T, v, g)
        else
            asun.encodePrettyTyped(T, v, g);
        const json = if (r) |doc|
            try std.json.Stringify.valueAlloc(g, Ok{ .case = name, .mode = modes[i], .asun = doc }, .{})
        else |e|
            try std.json.Stringify.valueAlloc(g, Err{ .case = name, .mode = modes[i], .@"error" = @errorName(e) }, .{});
        try std.Io.File.stdout().writeStreamingAll(io, json);
        try std.Io.File.stdout().writeStreamingAll(io, "\n");
    }
}
'''

ZIG_BUILD = '''// GENERATED by conformance/canonical/gen.py -- do not edit.
const std = @import("std");

pub fn build(b: *std.Build) void {
    const target = b.standardTargetOptions(.{});
    const optimize = b.standardOptimizeOption(.{});
    const asun_mod = b.createModule(.{
        .root_source_file = b.path("%s"),
        .target = target,
        .optimize = optimize,
    });
    const mod = b.createModule(.{
        .root_source_file = b.path("src/main.zig"),
        .target = target,
        .optimize = optimize,
    });
    mod.addImport("asun", asun_mod);
    const exe = b.addExecutable(.{ .name = "asun-canonical-zig", .root_module = mod });
    b.installArtifact(exe);
}
'''


def gen_zig(spec: Spec, out: pathlib.Path) -> None:
    cases = lang_cases(spec, "zig")
    src = [ZIG_PRELUDE]
    for n in used_structs(spec, cases):
        if n in spec.structs:
            fields = spec.structs[n]
            body = ", ".join(f"{zig_ident(fn)}: {zig_ty(spec, ft)}" for fn, ft in fields)
            src.append(f"const {n} = struct {{ {body} }};" if body else f"const {n} = struct {{}};")
        else:
            variants = spec.enums[n]
            if all(v.kind == "unit" for v in variants):
                src.append(f"const {n} = enum {{ " + ", ".join(zig_ident(v.name) for v in variants) + " };")
                continue
            parts = []
            for var in variants:
                if var.kind == "unit":
                    parts.append(f"{zig_ident(var.name)}: void")
                elif var.kind == "newtype":
                    parts.append(f"{zig_ident(var.name)}: {zig_ty(spec, var.types[0])}")
                elif var.kind == "tuple":
                    parts.append(f"{zig_ident(var.name)}: struct {{ " + ", ".join(zig_ty(spec, x) for x in var.types) + " }")
                else:
                    parts.append(f"{zig_ident(var.name)}: struct {{ " + ", ".join(f"{zig_ident(fn)}: {zig_ty(spec, ft)}" for fn, ft in var.types) + " }")
            src.append(f"const {n} = union(enum) {{ " + ", ".join(parts) + " };")
    src.append("")
    src.append("pub fn main() !void {")
    src.append("    var arena_impl = std.heap.ArenaAllocator.init(std.heap.smp_allocator);")
    src.append("    defer arena_impl.deinit();")
    src.append("    const g = arena_impl.allocator();")
    src.append("    var io_impl: std.Io.Threaded = .init(std.heap.smp_allocator, .{});")
    src.append("    defer io_impl.deinit();")
    src.append("    const io = io_impl.io();")
    for c in cases:
        src.append(f"    {{\n        const v: {zig_ty(spec, c.ty)} = {zig_val(spec, c.ty, c.value)};\n"
                   f"        try emit({zig_ty(spec, c.ty)}, io, g, {zig_str(c.name)}, v);\n    }}")
    src.append("}")
    d = out / "zig"
    (d / "src").mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(PKG["zig"], d)
    (d / "build.zig").write_text(ZIG_BUILD % rel, encoding="utf-8")
    (d / "src" / "main.zig").write_text("\n".join(src) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# JS
# ---------------------------------------------------------------------------


def js_int(v: int) -> str:
    return str(v) if -JS_SAFE <= v <= JS_SAFE else f"{v}n"


def js_val(spec: Spec, t: Ty, v) -> str:
    k = t.kind
    if k in ("i64", "u64", "i32"):
        return js_int(v)
    if k == "any":
        return js_str(v) if isinstance(v, str) else js_int(v)
    if k == "json":
        return json.dumps(v)  # a JSON text is a JS expression
    if k == "f32":
        raise SpecError("js: f32 is not expressible (JS has one number type)")
    if k == "f64":
        if math.isnan(v):
            return "NaN"
        if math.isinf(v):
            return "Infinity" if v > 0 else "-Infinity"
        return repr(v)
    if k == "bool":
        return "true" if v else "false"
    if k == "str":
        return js_str(v)
    if k in ("opt", "box", "dyn"):
        return "null" if v is None else js_val(spec, t.args[0], v)
    if k == "vec":
        return "[" + ", ".join(js_val(spec, t.args[0], e) for e in v) + "]"
    if k in ("map", "hmap"):
        kt, vt = t.args
        return "new Map([" + ", ".join(f"[{js_val(spec, kt, mk)}, {js_val(spec, vt, mv)}]" for mk, mv in v) + "])"
    if k == "struct":
        return "{" + ", ".join(f"{js_str(fn)}: {js_val(spec, ft, v[fn])}" for fn, ft in spec.structs[t.name]) + "}"
    raise SpecError(f"js: {t} is not expressible")


JS_PRELUDE = '''// GENERATED by conformance/canonical/gen.py from cases.json -- do not edit.
import { encode, encodeTyped, encodePretty, encodePrettyTyped } from "%s";

const lines = [];
function emit(name, v) {
  for (const [mode, f] of [["plain", encode], ["typed", encodeTyped], ["pretty", encodePretty], ["pretty-typed", encodePrettyTyped]]) {
    try {
      lines.push(JSON.stringify({ case: name, mode, asun: f(v) }));
    } catch (e) {
      lines.push(JSON.stringify({ case: name, mode, error: String(e && e.message || e) }));
    }
  }
}
'''


def gen_js(spec: Spec, out: pathlib.Path) -> None:
    cases = lang_cases(spec, "js")
    d = out / "js"
    d.mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(PKG["js"], d).replace(os.sep, "/")
    src = [JS_PRELUDE % rel]
    for c in cases:
        src.append(f"emit({js_str(c.name)}, {js_val(spec, c.ty, c.value)});")
    src.append('process.stdout.write(lines.join("\\n") + "\\n");')
    (d / "main.mjs").write_text("\n".join(src) + "\n", encoding="utf-8")


GENERATORS = {"rust": gen_rust, "go": gen_go, "zig": gen_zig, "js": gen_js}


def generate(spec: Spec, out: pathlib.Path = HERE / "gen", langs=LANGS) -> None:
    for lang in langs:
        GENERATORS[lang](spec, out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", default=str(HERE / "cases.json"))
    ap.add_argument("--out", default=str(HERE / "gen"))
    ap.add_argument("--lang", default=",".join(LANGS), help="comma-separated subset of " + ",".join(LANGS))
    ap.add_argument("--check", action="store_true", help="validate cases.json only")
    args = ap.parse_args()
    try:
        spec = load_spec(args.cases)
        if not args.check:
            generate(spec, pathlib.Path(args.out), [l for l in args.lang.split(",") if l])
    except SpecError as e:
        print(f"cases.json: {e}", file=sys.stderr)
        return 2
    counts = {l: len(lang_cases(spec, l)) for l in LANGS}
    print(f"{len(spec.cases)} cases; generated per language: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(run_deep(main))

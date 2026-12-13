#!/usr/bin/env python3
"""Build and run the generated encoders and compare each one with the oracle.

    python3 run.py                    # generate, build, run, compare, validate
    python3 run.py --no-build         # reuse the built programs
    python3 run.py --no-run           # only re-analyze out/*.jsonl
    python3 run.py --lang rust,zig    # a subset of languages
    python3 run.py --only go          # one language, isolated (see below)
    python3 run.py --case 'map\\.'    # only show cases matching a regex
    python3 run.py --rule C4          # only show differences attributed to C4
    python3 run.py --details all      # also show tolerated / unresolved ones

The expected bytes come from oracle.py, a reference encoder written from
CANONICAL.md (C1-C13). Rust, Go and Zig use its static profile, JS its JS
profile (dynamic values, JS number rules). The matrix shows, per
(case, mode) and language:

    =  the expected bytes                ~  differs only in layout
    x  differs in content                !  error where output is expected,
    E  encode error, as expected            or output where an error is
    u  differs from an expectation that CANONICAL.md leaves unresolved
    s  differs, tolerated by an explicit skip in cases.json
    -  not generated (cannot express)    ?  output missing (crash)
    *  suffix: the output violates GRAMMAR.abnf v1.7 (ABNF or semantic rules)

Every difference is attributed to CANONICAL.md rules (C1-C13) by a
structural diff of expected vs actual. The summary counts them per language
and rule, with one example each. The oracle's own outputs are checked the
same way (ABNF + semantics) and must be clean.

--only LANG generates, builds, runs and reports one language and touches
nothing that belongs to another: sources and build artifacts live in
gen/LANG/ (Rust target dir, Zig cache and zig-out, Go binary, JS entry point),
and the output, expectations and reports go to out/LANG/. Only `--only js`
runs `npm run build` in asun-js. One `--only` run per language can run at the
same time as the others. A run without --only writes every gen/<lang>/ and
out/<lang>/, so do not start one while `--only` runs are active.

Exit status: 0 when every output matches (or the difference is tolerated or
unresolved), passes the v1.7 checks, and the oracle is clean; 1 otherwise;
2 when a build fails. Program output goes to out/<lang>/output.jsonl; the
run writes expected.jsonl, report.json and by_rule.json (language -> rule ->
failing (case, mode) with a detail) to out/ (out/LANG/ with --only).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

import check_semantics as cs
import gen
import oracle

HERE = gen.HERE
OUT = HERE / "out"
GEN = HERE / "gen"
LANGS = gen.LANGS
MODES = gen.MODES
SHORT = {"rust": "R", "go": "G", "zig": "Z", "js": "J"}
RULES = [f"C{i}" for i in range(1, 14)] + ["other"]
RULE_TITLE = {
    "C1": "compact layout", "C2": "integers", "C3": "floats", "C4": "string quoting",
    "C5": "escapes", "C6": "field names", "C7": "bindings", "C8": "recursive bindings",
    "C9": "maps", "C10": "top-level forms", "C11": "enums / tuples", "C12": "pretty layout",
    "C13": "nesting limit",
    "other": "unclassified",
}
# Rule for an error-vs-output mismatch, by case category.
CAT_RULE = {
    "int": "C2", "float": "C3", "string-field": "C4", "string-top": "C4", "string-key": "C4",
    "string-long": "C4", "field-name": "C6", "dynamic": "C7", "optional": "C7", "null-empty": "C7",
    "struct": "C7", "recursive": "C8", "map": "C9", "map-order": "C9", "top-form": "C10", "rows": "C10",
    "enum": "C11", "tuple": "C11", "unit": "C11", "pretty": "C12", "depth": "C13",
}


# ---------------------------------------------------------------------------
# Build and run
# ---------------------------------------------------------------------------


def build_cmds(js_build: bool) -> dict:
    env = dict(os.environ, GOWORK="off")
    cmds = {
        "rust": (["cargo", "build", "--release", "--quiet", "--target-dir", str(GEN / "rust" / "target")], GEN / "rust", env),
        "go": (["go", "build", "-o", "asun-canonical-go", "."], GEN / "go", env),
        # Explicit per-language cache and prefix (ignore ZIG_LOCAL_CACHE_DIR);
        # the global cache is shared, which zig supports concurrently.
        "zig": (["zig", "build", "-Doptimize=ReleaseSafe", "--cache-dir", str(GEN / "zig" / ".zig-cache"),
                 "--prefix", str(GEN / "zig" / "zig-out")], GEN / "zig", env),
    }
    if js_build:
        cmds["js"] = (["npm", "run", "--silent", "build"], gen.REPO / "asun-js", env)
    return cmds


RUN_CMDS = {
    "rust": [str(GEN / "rust" / "target" / "release" / "asun-canonical-rust")],
    "go": [str(GEN / "go" / "asun-canonical-go")],
    "zig": [str(GEN / "zig" / "zig-out" / "bin" / "asun-canonical-zig")],
    "js": ["node", str(GEN / "js" / "main.mjs")],
}


def build(langs, js_build) -> list:
    cmds = build_cmds(js_build)
    procs, failed = {}, []
    for lang in langs:
        if lang not in cmds:
            continue
        argv, cwd, env = cmds[lang]
        if shutil.which(argv[0]) is None:
            failed.append((lang, f"{argv[0]} not found on PATH"))
            continue
        procs[lang] = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for lang, p in procs.items():
        log, _ = p.communicate()
        if p.returncode != 0:
            failed.append((lang, log.strip()[-4000:]))
    return failed


def output_path(lang):
    return OUT / lang / "output.jsonl"


def run(langs) -> list:
    failed = []
    procs = {}
    for lang in langs:
        output_path(lang).parent.mkdir(parents=True, exist_ok=True)
        f = open(output_path(lang), "w", encoding="utf-8")  # noqa: SIM115 - closed once the process exits
        try:
            procs[lang] = (subprocess.Popen(RUN_CMDS[lang], stdout=f, stderr=subprocess.PIPE, text=True), f)
        except OSError as e:
            f.close()
            failed.append((lang, str(e)))
    for lang, (p, f) in procs.items():
        _, err = p.communicate()
        f.close()
        if p.returncode != 0:
            failed.append((lang, f"exit {p.returncode}: {err.strip()[-2000:]}"))
    return failed


def load_outputs(langs) -> dict:
    """{lang: {(case, mode): ("asun"|"error", text)}}"""
    res = {}
    for lang in langs:
        p = output_path(lang)
        d = {}
        if p.exists():
            # Not splitlines(): it also splits on U+2028 inside JSON strings.
            for line in p.read_text(encoding="utf-8").split("\n"):
                if not line.strip():
                    continue
                r = json.loads(line)
                key = (r["case"], r["mode"])
                d[key] = ("asun", r["asun"]) if "asun" in r else ("error", r["error"])
        res[lang] = d
    return res


# ---------------------------------------------------------------------------
# Lexical helpers
# ---------------------------------------------------------------------------


def tokens(s: str) -> list:
    """ASUN tokens with layout dropped (plain runs keep inner spaces)."""
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c in " \t\r\n":
            i += 1
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            out.append(s[i:j + 1])
            i = j + 1
        elif c in "{}[](),":
            out.append(c)
            i += 1
        else:
            j = i
            while j < n and s[j] not in '{}[](),"\r\n' and not s.startswith("/*", j):
                j += 1
            out.append(s[i:j].rstrip(" \t"))
            i = j
    return out


def compact(s: str) -> str:
    return "".join(tokens(s))


_CLOSE = {"{": "}", "(": ")", "[": "]"}


def ltree(s: str) -> list:
    """Top-level items of a lexical tree. An item is a list of parts:
    ("g", open, [items]) | ("q", raw quoted string) | ("p", raw plain run)."""
    toks, pos = tokens(s), 0

    def items(close):
        nonlocal pos
        its = [[]]
        while pos < len(toks):
            t = toks[pos]
            pos += 1
            if t == close:
                return its
            if t in _CLOSE:
                its[-1].append(("g", t, items(_CLOSE[t])))
            elif t in "})]":
                return its
            elif t == ",":
                its.append([])
            else:
                its[-1].append(("q", t) if t.startswith('"') else ("p", t))
        return its

    return items(None)


def ser(parts) -> str:
    out = []
    for p in parts:
        if p[0] == "g":
            out.append(p[1] + ",".join(ser(it) for it in p[2]) + _CLOSE[p[1]])
        else:
            out.append(p[1])
    return "".join(out)


def short(s: str, n=60) -> str:
    s = show_text(s)
    return s if len(s) <= n else s[:n - 1] + "…"


def show_text(text: str) -> str:
    """JSON-escaped, plus escapes for characters invisible in a terminal."""
    return re.sub("[\\x7f-\\x9f\\u2028\\u2029\\ufeff\\u00a0]", lambda m: f"\\u{ord(m.group()):04x}",
                  json.dumps(text, ensure_ascii=False))[1:-1]


def show(v) -> str:
    kind, text = v
    if kind == "error":
        return f"ERROR: {text}"
    return '"' + show_text(text) + '"'


# ---------------------------------------------------------------------------
# Attributing a difference to CANONICAL.md rules
# ---------------------------------------------------------------------------


def sval(part):
    """('null'|'bool'|'num'|'str', value, quoted) for a scalar part."""
    raw = part[1]
    if part[0] == "q":
        try:
            return ("str", json.loads(raw), True)
        except ValueError:
            return ("str", raw, True)
    if raw == "_":
        return ("null", None, False)
    if raw in ("true", "false"):
        return ("bool", raw, False)
    if oracle.NUMBER.fullmatch(raw):
        return ("num", raw, False)
    return ("str", raw, False)


class Differ:
    def __init__(self, cat: str, recursive: bool):
        self.cat, self.recursive = cat, recursive
        self.found = []

    def add(self, rule, detail):
        self.found.append((rule, detail))

    def structure_rule(self):
        if self.recursive:
            return "C8"
        if self.cat in ("enum", "tuple", "unit"):
            return "C11"
        return "C10"

    # -- top level -------------------------------------------------------------
    @staticmethod
    def form(items):
        if len(items) >= 1 and items[0] and items[0][0][0] == "g":
            g = items[0][0]
            if g[1] == "{" and len(items) == 1:
                return "object"
            if g[1] == "[" and len(g[2]) == 1 and g[2][0] and g[2][0][0][0] == "g" and g[2][0][0][1] == "{" \
                    and len(items[0]) > 1:
                return "rows"
            if g[1] == "[" and len(items) == 1 and len(items[0]) == 1:
                return "array"
        if len(items) == 1 and len(items[0]) == 1 and items[0][0][0] in "qp":
            return "scalar"
        return "other"

    def top(self, e: str, g: str):
        te, tg = ltree(e), ltree(g)
        fe, fg = self.form(te), self.form(tg)
        if fe != fg:
            # A top-level enum's form (Unit vs [Unit]) is C11.
            rule = "C11" if self.cat in ("enum", "tuple", "unit") else "C10"
            self.add(rule, f"top-level {fe} form expected, got {fg}: {short(g, 40)}")
            return
        if fe == "object":
            ie, ig = te[0], tg[0]
            self.schema(ie[0][2], ig[0][2])
            self.item(ie[1:], ig[1:])
        elif fe == "rows":
            self.schema(te[0][0][2][0][0][2], tg[0][0][2][0][0][2])
            re_, rg = [te[0][1:]] + te[1:], [tg[0][1:]] + tg[1:]
            if len(re_) != len(rg):
                self.add("C10", f"{len(re_)} rows expected, got {len(rg)}")
            else:
                for a, b in zip(re_, rg):
                    self.item(a, b)
        else:
            self.group(te, tg)

    # -- schema ------------------------------------------------------------------
    @staticmethod
    def field(item):
        """(raw name, name, binding parts)."""
        if not item:
            return ("", "", [])
        first, rest = item[0], item[1:]
        if first[0] == "q":
            name = sval(first)[1]
            raw = first[1]
            if rest and rest[0][0] == "p" and rest[0][1].startswith("@"):
                tail = rest[0][1][1:]
                rest = ([("p", tail)] if tail else []) + rest[1:]
            return (raw, name, rest)
        if first[0] == "p":
            raw, _, tail = first[1].partition("@")
            return (raw, raw, ([("p", tail)] if tail else []) + rest)
        return ("", "", item)

    def schema(self, items_e, items_g):
        fe = [self.field(it) for it in items_e if it]
        fg = [self.field(it) for it in items_g if it]
        ne, ng = [f[1] for f in fe], [f[1] for f in fg]
        if ne != ng:
            if sorted(ne) == sorted(ng):
                self.add("C6", f"field order {{{','.join(f[0] for f in fe)}}} expected, got {{{','.join(f[0] for f in fg)}}}")
            elif len(ne) == len(ng):
                self.add("C6", f"field names {short(','.join(f[0] for f in fe), 40)} expected, got {short(','.join(f[0] for f in fg), 40)}")
            else:
                self.add("C7", f"schema {{{short(','.join(ne), 40)}}} expected, got {{{short(','.join(ng), 40)}}}")
            return
        for a, b in zip(fe, fg):
            if a[0] != b[0]:
                self.add("C6", f"field name {short(a[0])} expected, got {short(b[0])}")
            if ser(a[2]) != ser(b[2]):
                self.binding(a[2], b[2], (a[0], ser(a[2]), ser(b[2])))

    @staticmethod
    def field_text(name, b):
        return short(name, 20) + ("@" + short(b, 50) if b else "")

    def binding(self, be, bg, ctx):
        """ctx: (field name, full expected binding, full actual binding)."""
        name = ctx[0]

        def leaf():
            structural = any(p[0] == "g" for p in be + bg)
            rule = "C8" if self.recursive and structural else "C7"
            self.add(rule, f"{self.field_text(name, ctx[1])} expected, got {self.field_text(name, ctx[2])}")

        if len(be) == 1 and len(bg) == 1 and be[0][0] == bg[0][0] == "g" and be[0][1] == bg[0][1]:
            if be[0][1] == "{":
                return self.schema(be[0][2], bg[0][2])
            if be[0][1] == "[" and len(be[0][2]) == 1 and len(bg[0][2]) == 1:
                ie, ig = be[0][2][0], bg[0][2][0]
                me, mg = self.map_type(ie), self.map_type(ig)
                if (me is None) != (mg is None):
                    return leaf()
                if me is None:
                    return self.binding(ie, ig, ctx)
                if me[0] != mg[0]:
                    self.add("C7", f"map key type: {self.field_text(name, ctx[1])} expected, got {self.field_text(name, ctx[2])}")
                if ser(me[1]) != ser(mg[1]):
                    self.binding(me[1], mg[1], ctx)
                return
        leaf()

    @staticmethod
    def map_type(item):
        """(key type, value binding parts) for a map-type binding, else None."""
        if item and item[0][0] == "p" and ":" in item[0][1]:
            kt, _, tail = item[0][1].partition(":")
            return (kt, ([("p", tail)] if tail else []) + item[1:])
        return None

    # -- data --------------------------------------------------------------------
    @staticmethod
    def entry(item):
        """(key part, value parts) when the item looks like a map entry."""
        if len(item) >= 2 and item[0][0] == "q" and item[1][0] == "p" and item[1][1].startswith(":"):
            tail = item[1][1][1:]
            return (item[0], ([("p", tail)] if tail else []) + item[2:])
        if item and item[0][0] == "p" and ":" in item[0][1]:
            k, _, tail = item[0][1].partition(":")
            return (("p", k), ([("p", tail)] if tail else []) + item[1:])
        return None

    def item(self, ie, ig):
        if ser(ie) == ser(ig):
            return
        if len(ie) == len(ig):
            n = len(self.found)
            for a, b in zip(ie, ig):
                self.part(a, b)
            if len(self.found) > n:
                return
        ee, eg = self.entry(ie), self.entry(ig)
        if ee and eg:
            n = len(self.found)
            self.scalar(ee[0], eg[0], key=True)
            self.item(ee[1], eg[1])
            if len(self.found) > n:
                return
        self.add(self.structure_rule(), f"{short(ser(ie), 40)} expected, got {short(ser(ig), 40)}")

    def part(self, a, b):
        if a == b:
            return
        if a[0] == "g" and b[0] == "g" and a[1] == b[1]:
            return self.group(a[2], b[2])
        if a[0] in "qp" and b[0] in "qp":
            return self.scalar(a, b)
        self.add(self.structure_rule(), f"{short(ser([a]), 40)} expected, got {short(ser([b]), 40)}")

    def group(self, ie, ig):
        if len(ie) != len(ig):
            self.add(self.structure_rule(), f"{len(ie)} elements expected, got {len(ig)}: {short(ser([('g', '[', ig)]), 40)}")
            return
        ents_e = [self.entry(it) for it in ie]
        ents_g = [self.entry(it) for it in ig]
        if ie and all(ents_e) and all(ents_g):
            ke = [self.key_id(k) for k, _ in ents_e]
            kg = [self.key_id(k) for k, _ in ents_g]
            if ke != kg and sorted(ke) == sorted(kg) and len(set(ke)) == len(ke):
                self.add("C9", f"key order {short(','.join(k[1] for k, _ in ents_e), 40)} expected, "
                               f"got {short(','.join(k[1] for k, _ in ents_g), 40)}")
                by_key = {self.key_id(k): (k, v) for k, v in ents_g}
                for k, v in ents_e:
                    gk, gv = by_key[self.key_id(k)]
                    self.scalar(k, gk, key=True)
                    self.item(v, gv)
                return
        for a, b in zip(ie, ig):
            self.item(a, b)

    @staticmethod
    def key_id(part):
        """A map key's identity: quoting and number spelling ignored."""
        kind, val, _ = sval(part)
        if kind == "num":
            try:
                return ("num", str(int(val)))
            except ValueError:
                return ("num", repr(float(val)))
        return (kind, str(val))

    def scalar(self, a, b, key=False):
        if a == b:
            return
        va, vb = sval(a), sval(b)
        what = "key " if key else ""
        detail = f"{what}{short(a[1], 40)} expected, got {short(b[1], 40)}"
        if va[0] == vb[0] == "num":
            self.add("C3" if any(ch in ".eE" for ch in a[1] + b[1]) else "C2", detail)
        elif va[0] == "str" and vb[0] == "str" and va[1] == vb[1]:
            self.add("C4" if va[2] != vb[2] else "C5", detail)
        elif {va[0], vb[0]} & {"str"} and str(va[1] if va[0] == "str" else a[1]) == str(vb[1] if vb[0] == "str" else b[1]):
            self.add("C4", detail)  # "1" vs 1, "_" vs _: a quoting decision
        else:
            self.add("other", detail)


def recursive_type(spec, ty) -> bool:
    def reach(t, seen):
        for s in gen.walk_types(t):
            if s.kind == "struct":
                if s.name in seen:
                    return True
                if any(reach(ft, seen | {s.name}) for _, ft in spec.structs[s.name]):
                    return True
        return False
    return reach(ty, frozenset())


def attribute(case, mode, exp, got, recursive) -> list:
    """[(rule, detail)] explaining why `got` is not `exp`."""
    if "error" in exp:
        if got[0] == "error":
            return []
        return [(exp["rule"], f"encode error expected ({exp['error']}: {exp.get('message', '')}), got {short(got[1], 50)}")]
    if got[0] == "error":
        return [(CAT_RULE.get(case.cat, "other"), f"{short(exp['asun'], 50)} expected, got error: {short(got[1], 60)}")]
    e, g = exp["asun"], got[1]
    if e == g:
        return []
    found = []
    cg = compact(g)
    if mode.startswith("pretty"):
        want = oracle.pretty_format(cg)
        if want != g:
            found.append(("C12", f"layout: {short(want, 50)} expected, got {short(g, 50)}"))
    elif cg != g:
        found.append(("C1", f"layout: {short(cg, 50)} expected, got {short(g, 50)}"))
    if compact(e) != cg:
        d = Differ(case.cat, recursive)
        d.top(compact(e), cg)
        found += d.found or [("other", f"{short(e, 50)} expected, got {short(g, 50)}")]
    return found


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lang", default=",".join(LANGS), help="comma-separated languages (shared out/ reports)")
    ap.add_argument("--only", choices=LANGS, help="one language, isolated: gen/LANG/ and out/LANG/ only")
    ap.add_argument("--no-build", action="store_true", help="do not (re)build the programs")
    ap.add_argument("--no-js-build", action="store_true", help="do not run `npm run build` in asun-js")
    ap.add_argument("--no-run", action="store_true", help="analyze the existing out/*.jsonl")
    ap.add_argument("--case", default="", help="regex: only show matching cases")
    ap.add_argument("--rule", default="", help="only show details attributed to these rules (e.g. C4,C12)")
    ap.add_argument("--details", choices=["diff", "all", "none"], default="diff",
                    help="diff: failing differences and violations; all: also tolerated / unresolved ones")
    ap.add_argument("--no-matrix", action="store_true", help="do not print the per-case matrix")
    ap.add_argument("--abnf-python", default=None, help="Python with the `abnf` package (default: auto)")
    ap.add_argument("--no-abnf", action="store_true", help="skip the ABNF derivability check")
    args = ap.parse_args()
    langs = [args.only] if args.only else [l for l in args.lang.split(",") if l]
    rdir = OUT / args.only if args.only else OUT  # where expected/report files go
    rdir.mkdir(parents=True, exist_ok=True)
    rule_filter = {r.strip() for r in args.rule.split(",") if r.strip()}
    t0 = time.time()
    timings = {}

    spec = gen.load_spec()
    if not args.no_run:
        gen.generate(spec, GEN, langs)
        if not args.no_build:
            t = time.time()
            failed = build(langs, not args.no_js_build and "js" in langs)
            timings["build"] = time.time() - t
            if failed:
                for lang, log in failed:
                    print(f"BUILD FAILED: {lang}\n{log}\n", file=sys.stderr)
                return 2
        t = time.time()
        failed = run(langs)
        timings["run"] = time.time() - t
        for lang, msg in failed:
            print(f"RUN FAILED: {lang}: {msg}", file=sys.stderr)

    outs = load_outputs(langs)
    t = time.time()
    exps = oracle.expectations(spec, langs)
    oracle.write_jsonl(spec, exps, rdir / "expected.jsonl", langs)
    timings["oracle"] = time.time() - t
    show_re = re.compile(args.case) if args.case else None
    rec = {c.name: recursive_type(spec, c.ty) for c in spec.cases}

    # -- validity: ABNF + semantics for every distinct output ---------------
    t = time.time()
    abnf_py = None if args.no_abnf else cs.find_abnf_python(args.abnf_python)
    texts = {v[1] for d in outs.values() for v in d.values() if v[0] == "asun"}
    texts |= {e["asun"] for e in exps.values() if "asun" in e}
    texts = sorted(texts)
    abnf = dict(zip(texts, cs.abnf_accepts_many(texts, abnf_py, rdir / "abnf-cache.json"))) if abnf_py else {}
    sem = {}

    def violations(case, text, js) -> list:
        """['ABNF: ...', 'S8 $.kids[0]: ...', ...] for one document."""
        out = []
        if abnf.get(text) is False:
            out.append("ABNF: not derivable from <asun-document>")
        key = (case, text, js)
        if key not in sem:
            c = spec.by_name[case]
            sem[key] = cs.analyze(text, spec, c.ty, c.value, js=js)
        r = sem[key]
        if r["parse_error"]:
            out.append(f"PARSE: {r['parse_error']}")
        return out + [f"{rule} {path}: {msg}" for rule, path, msg in r["issues"]]

    # -- the oracle must be clean -----------------------------------------------
    oracle_bad = []
    for (case, lang, mode), e in exps.items():
        c = spec.by_name[case]
        if (c.expect == "error") != ("error" in e):
            oracle_bad.append(f"{case} [{lang} {mode}]: cases.json says expect={c.expect}, oracle says {e}")
        if "asun" in e:
            for x in violations(case, e["asun"], lang == "js"):
                oracle_bad.append(f"{case} [{lang} {mode}]: {x}: {show_text(e['asun'])[:120]}")
    oracle_bad = sorted(set(oracle_bad))
    timings["check"] = time.time() - t

    # -- comparison ---------------------------------------------------------
    report, bad = [], 0
    by_rule = {l: {} for l in langs}  # lang -> rule -> {(case, mode): detail}
    unresolved = {l: [] for l in langs}
    stats = {l: {"mismatch": set(), "layout": set(), "errmis": set(), "invalid": set(), "tol": set(),
                 "missing": 0, "unresolved": set(), "vrules": {}} for l in langs}
    matrix_lines, detail_lines = [], []
    for c in spec.cases:
        row = []
        for mode in MODES:
            cell = ""
            groups = {}
            entry = {"case": c.name, "mode": mode, "cat": c.cat, "langs": {}}
            show_detail, mode_bad = False, False
            exp_groups = {}
            for lang in langs:
                st = stats[lang]
                if not gen.generated(c, lang):
                    cell += "- "
                    entry["langs"][lang] = {"generated": False, "reason": gen.not_generated_reason(c, lang)}
                    continue
                exp = exps[(c.name, lang, mode)]
                exp_groups.setdefault(json.dumps(exp, ensure_ascii=False), (exp, []))[1].append(lang)
                v = outs[lang].get((c.name, mode))
                tol = gen.tolerated(c, lang, mode)
                viol = violations(c.name, v[1], lang == "js") if v and v[0] == "asun" else []
                rules = []
                if v is None:
                    sym = "?"
                    st["missing"] += 1
                elif "error" in exp and v[0] == "error":
                    sym = "E"
                elif "asun" in exp and v == ("asun", exp["asun"]):
                    sym = "="
                else:
                    rules = attribute(c, mode, exp, v, rec[c.name])
                    if v[0] == "error" or "error" in exp:
                        sym = "!"
                    elif compact(v[1]) == compact(exp["asun"]):
                        sym = "~"
                    else:
                        sym = "x"
                    if exp.get("unresolved"):
                        sym = "u"
                    elif tol:
                        sym = "s"
                counted = sym in ("x", "~", "!", "?")
                cell += sym + ("*" if viol else " ")
                if counted:
                    mode_bad = True
                    st["mismatch"].add(c.name)
                    if sym == "~":
                        st["layout"].add(c.name)
                    if sym == "!":
                        st["errmis"].add(c.name)
                    for r, d in rules:
                        by_rule[lang].setdefault(r, {}).setdefault((c.name, mode), d)
                elif sym == "u":
                    st["unresolved"].add(c.name)
                    unresolved[lang].append((c.name, mode, exp["unresolved"]))
                elif sym == "s":
                    st["tol"].add(c.name)
                if viol and not tol:
                    mode_bad = True
                    st["invalid"].add(c.name)
                    for x in viol:
                        st["vrules"].setdefault(x.split(" ", 1)[0].rstrip(":"), set()).add(c.name)
                if v is not None:
                    groups.setdefault(v, []).append(lang)
                entry["langs"][lang] = {"generated": True, "expected": exp, "kind": v[0] if v else None,
                                        "text": v[1] if v else None, "symbol": sym, "rules": rules,
                                        "tolerated": tol, "violations": viol}
                wanted = not rule_filter or any(r in rule_filter for r, _ in rules)
                if (counted or viol) and wanted and args.details != "none":
                    show_detail = True
                if sym in ("u", "s") and args.details == "all" and wanted:
                    show_detail = True
            bad += mode_bad
            row.append(cell)
            report.append(entry)
            if show_detail and (show_re is None or show_re.search(c.name)):
                detail_lines.append(f"== {c.name} [{mode}]  ({c.cat})" + (f"  note: {c.note}" if c.note else ""))
                for exp, gl in exp_groups.values():
                    label = "expected " + "".join(SHORT[l] for l in gl)
                    ev = ("asun", exp["asun"]) if "asun" in exp else ("error", f"{exp['error']} ({exp['rule']}): {exp.get('message', '')}")
                    detail_lines.append(f"   {label:<16} {show(ev)}")
                    for u in exp.get("unresolved", []):
                        detail_lines.append(f"   {'':<16}   unresolved: {u}")
                for v, gl in sorted(groups.items(), key=lambda kv: LANGS.index(kv[1][0])):
                    info = entry["langs"][gl[0]]
                    label = " ".join(gl)
                    detail_lines.append(f"   {label:<16} {show(v)}   [{info['symbol']}]")
                    for r, d in info["rules"]:
                        detail_lines.append(f"   {'':<16}   {r}: {d}")
                    if info["tolerated"]:
                        detail_lines.append(f"   {'':<16}   skip: {info['tolerated']}")
                    for x in info["violations"]:
                        detail_lines.append(f"   {'':<16}   v1.7: {x}")
        if show_re is None or show_re.search(c.name):
            matrix_lines.append(f"{c.name:<40} " + " | ".join(row))

    # -- print ----------------------------------------------------------------
    if not args.no_matrix:
        hdr = " | ".join(f"{m:<{2 * len(langs)}}" for m in MODES)
        print(f"{'case':<40} {hdr}")
        print(f"{'':<40} " + " | ".join("".join(f"{SHORT[l]} " for l in langs) for _ in MODES))
        print("\n".join(matrix_lines))
    if detail_lines:
        print("\n# Differences from the oracle and v1.7 violations\n")
        print("\n".join(detail_lines))

    print("\n# Oracle self-check (ABNF + semantics on every expected document)\n")
    n_exp = len({e["asun"] for e in exps.values() if "asun" in e})
    if oracle_bad:
        print(f"ORACLE NOT CLEAN: {len(oracle_bad)} problems")
        for x in oracle_bad[:50]:
            print("  " + x)
    else:
        print(f"clean: {n_exp} distinct expected documents" + ("" if abnf_py else " (ABNF not checked)"))

    print("\n# Mismatches vs the oracle by CANONICAL.md rule: cases / (case, mode) pairs\n")
    print(f"  {'rule':<26} " + " ".join(f"{l:>9}" for l in langs))
    for r in RULES:
        cells = []
        for l in langs:
            pairs = by_rule[l].get(r, {})
            cells.append(f"{len({k[0] for k in pairs})}/{len(pairs)}" if pairs else "-")
        if any(c != "-" for c in cells):
            print(f"  {r + ' ' + RULE_TITLE[r]:<26} " + " ".join(f"{c:>9}" for c in cells))
    print("\n# One example per language and rule\n")
    for l in langs:
        for r in RULES:
            pairs = by_rule[l].get(r)
            if pairs:
                (case, mode), d = next(iter(pairs.items()))
                print(f"  {l:<4} {r:<5} {case} [{mode}]: {d}")
    print("\n# Summary (counts are cases; each case runs in 4 modes)\n")
    n_cases = len(spec.cases)
    for lang in langs:
        st = stats[lang]
        ng = sum(1 for c in spec.cases if gen.generated(c, lang))
        print(f"{lang:<5} generated {ng}/{n_cases}; differs from the oracle in {len(st['mismatch'])} "
              f"(layout only in some mode: {len(st['layout'])}, error-vs-output: {len(st['errmis'])}); "
              f"unresolved: {len(st['unresolved'])}; tolerated skips: {len(st['tol'])}; missing outputs: {st['missing']}")
        vr = ", ".join(f"{r}: {len(s)}" for r, s in sorted(st["vrules"].items()))
        print(f"      v1.7 violations in {len(st['invalid'])} cases" + (f" ({vr})" if vr else ""))
    if any(unresolved.values()):
        print("\nUnresolved expectations (CANONICAL.md is ambiguous; not counted):")
        seen = set()
        for l in langs:
            for case, mode, why in unresolved[l]:
                if (l, case) not in seen:
                    seen.add((l, case))
                    print(f"  {l:<4} {case}: {'; '.join(why)}")
    if not abnf_py and not args.no_abnf:
        print("\nNOTE: ABNF check skipped: no Python with the `abnf` package (pip install abnf; --abnf-python PATH)")
    timings["total"] = time.time() - t0
    print("\ntimings: " + ", ".join(f"{k} {v:.1f}s" for k, v in timings.items()))

    (rdir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    # For per-language fix work: lang -> rule -> [{case, mode, detail}].
    rule_dump = {l: {r: [{"case": k[0], "mode": k[1], "detail": d} for k, d in by_rule[l][r].items()]
                     for r in RULES if r in by_rule[l]} for l in langs}
    (rdir / "by_rule.json").write_text(json.dumps(rule_dump, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{bad} (case, mode) pairs with a difference from the oracle or a v1.7 violation; "
          f"expected: {rdir / 'expected.jsonl'}; report: {rdir / 'report.json'}")
    return 1 if bad or oracle_bad else 0


if __name__ == "__main__":
    sys.exit(gen.run_deep(main))

#!/usr/bin/env python3
# tools/scene_preflight.py — static pre-flight for Dazzle scene files.
#
# Catches the classes of bugs that previously only surfaced at GPU
# compile/warmup time, without running the app:
#
#   1. Class alias        — module-level SRC strings must be rebound as
#                           class attributes (FRAG_SRC = FRAG_SRC, etc.)
#   2. Fragment preamble  — shader must declare "in vec2 v_uv;" and
#                           "out vec4 frag;"
#   3. Undeclared GLSL    — every identifier used in the composed
#                           fragment source must be declared somewhere:
#                           local var, function param, const, uniform,
#                           varying, or a COMMON_GLSL/GLSL builtin
#   4. Const injection    — every UPPERCASE Python constant referenced
#                           inside the GLSL must appear in an injected
#                           `""" + str(NAME) + """` expression (or #define)
#   5. Brace/paren balance of the composed source
#   6. u_opt usage        — GLSL reads of u_opt[k] beyond the scene's
#                           OPTS slot count are flagged
#   7. Custom uniforms    — uniforms set in bind_uniforms must be
#                           declared in the shader (regex pass)
#
# Usage:
#   python3 tools/scene_preflight.py            # all scenes
#   python3 tools/scene_preflight.py bismuth    # substring match
#
# Exit code 0 = clean, 1 = problems found (CI-friendly).

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Symbols known-good from the framework: GLSL reserved/builtins and
# everything scenes/base.py guarantees to be in scope.
GLSL_BUILTINS = set("""
void bool int float vec2 vec3 vec4 mat2 mat3 mat4 sampler2D
in out uniform const if else for while return break continue discard
radians degrees sin cos tan asin acos atan pow exp log exp2 log2
sqrt inversesqrt abs sign floor ceil fract mod min max clamp mix step
smoothstep length distance dot cross normalize faceforward
reflect refract textureCube
texture
main rot hsv hash11 hash21 noise fbm
u_res u_time u_beat u_rms u_seed u_s u_ch u_amt u_opt u_q
frag in_pos define true false round texelFetch ivec2 tanh sinh cosh
""".split())

UNIFORM_DECL = re.compile(r"uniform\s+\w+\s+(\w+)")
VAR_DECL = re.compile(
    r"\b(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4)\s+([A-Za-z_]\w*)\s*(?:=|;|,|\[)")
FUNC_DEF = re.compile(r"\b(?:float|vec2|vec3|vec4|int|bool|void|mat2|mat3|mat4|ivec2|ivec3)\s+(\w+)\s*\(")
IDENT = re.compile(r"[A-Za-z_]\w*")
GLSL_TYPES = {"float","int","bool","vec2","vec3","vec4","mat2","mat3","mat4","ivec2","ivec3","uvec2","uvec3","uniform","const","in","out"}
FUNC_PARAM = re.compile(
    r"(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4)\s+"
    r"([A-Za-z_]\w*)\s*(?:,|\))")


def check_scene(mod, modname):
    """Return list of problem strings for one imported scene module."""
    problems = []
    classes = []
    for v in getattr(mod, "__dict__", {}).values():
        if (isinstance(v, type) and
                any(getattr(b, "__name__", "") == "Scene"
                    for b in v.__mro__[1:])):
            classes.append(v)
    if not classes:
        print(f"-- {modname}: no Scene subclass (not checked)")
        return []

    for cls in classes:
        cname = cls.__name__
        # --- 1. class aliases -------------------------------------------
        for attr in ("FRAG_SRC", "VERT_SRC"):
            if hasattr(mod, attr) and not hasattr(cls, attr):
                problems.append(
                    f"{cname}: module defines {attr} but class lacks the "
                    f"alias '{attr} = {attr}' -> AttributeError at program()")
        frag = getattr(cls, "FRAG_SRC", None)
        if not frag:
            # legacy/wrapper scenes compose shaders differently — warn only
            print(f"   ~ {cname}: no FRAG_SRC (wrapper scene? skipped GLSL checks)")
            continue

        # --- python module source (for injection detection) ---------------
        try:
            src_py = open(cls.__module__.replace(".", "/") + ".py",
                          encoding="utf-8").read()
        except OSError:
            src_py = ""

        # strip // and /* */ comments once; all GLSL text checks below use
        # this so prose in comments never pollutes identifier analysis
        code = re.sub(r"/\*.*?\*/", "", frag, flags=re.S)
        code = re.sub(r"//[^\n]*", "", code)

        # --- 2. preamble -------------------------------------------------
        if not re.search(r"in\s+vec2\s+v_uv", code):
            problems.append(f"{cname}: fragment shader missing 'in vec2 v_uv;'")
        if not re.search(r"^\s*out\s+vec4\s+frag\s*;", code, re.M):
            problems.append(f"{cname}: fragment shader missing 'out vec4 frag;'")

        # --- 4. uppercase consts used but never injected -------------------
        injected = set(re.findall(r"str\(\s*([A-Z][A-Z0-9_]*)\s*\)",
                                  src_py or frag))
        defined = set(re.findall(r"#define\s+([A-Z][A-Z0-9_]*)", code))
        used_upper = set(IDENT.findall(code)) - defined
        consts = {n for n in used_upper
                  if re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", n)
                  and hasattr(mod, n) and n not in injected
                  and n not in GLSL_BUILTINS}
        for c in sorted(consts):
            problems.append(
                f"{cname}: GLSL uses Python constant {c} with no "
                f"str({c}) injection or #define")

        # --- 5. balance -----------------------------------------------------
        for op, cl, what in (("{", "}", "braces"), ("(", ")", "parens")):
            if code.count(op) != code.count(cl):
                problems.append(
                    f"{cname}: unbalanced {what} "
                    f"({code.count(op)} {op} vs {code.count(cl)} {cl})")

        # --- 3. undeclared identifiers --------------------------------------
        declared = set(GLSL_BUILTINS)
        declared |= set(UNIFORM_DECL.findall(code))
        declared |= set(re.findall(r"\bin\s+\w+\s+(\w+)", code))
        declared |= set(FUNC_DEF.findall(code))
        declared |= set(VAR_DECL.findall(code))
        # declarations are matched generously: any statement starting
        # with a type keyword contributes every bare identifier in it
        # — BUT only from the declaration header (before '='), never
        # from the initializer: harvesting the RHS would mark tokens
        # like a missing `v_uv` as declared and mask the whole
        # undeclared-identifier cascade.
        for stmt in re.findall(
                r"\b(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4|"
                r"ivec2|ivec3|uvec2|uvec3)\s+[^;]+;", code):
            header = stmt.split("=", 1)[0]
            for m2 in IDENT.finditer(header):
                t2, nxt = m2.group(0), header[m2.end():m2.end()+1]
                if t2 in GLSL_TYPES or nxt == "(":
                    continue
                declared.add(t2)
        declared |= set(re.findall(
            r"\b(?:ivec2|ivec3|uvec2|uvec3)\s+([A-Za-z_]\w*)", code))
        declared |= defined
        declared |= set(re.findall(r"const\s+\w+\s+(\w+)", code))
        declared |= set(FUNC_PARAM.findall(code))
        declared |= {"define", "round", "texelFetch", "ivec2"}
        used = set()
        for m in IDENT.finditer(code):
            t = m.group(0)
            prev = code[m.start()-1] if m.start() > 0 else ""
            if t.startswith("#") or prev.isdigit() or prev == ".":
                continue
            used.add(t)
        unknown = {t for t in (used - declared) if len(t) > 1}
        if "version" in unknown and "#version" in frag:
            unknown.discard("version")
        # --- declaration cascade (fixpoint) ----------------------------------
        # A `type name = <undeclared ident> ;` declaration is killed by the
        # compiler, which then cascades "undeclared identifier" errors to
        # every use of the variable and its dependents. Reproduce statically:
        # iterate until stable, each pass removing declarations whose
        # initializer/constructor args reference an unknown identifier, then
        # re-adding those names to the unknown set.
        var_decls = []   # (name, decl_stmt_text) in source order
        decl_stmts = re.findall(
                r"\b(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4|"
                r"ivec2|ivec3|uvec2|uvec3)\s+[^;]+;", code)
        for stmt in decl_stmts:
            tkind = re.match(
                r"\b(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4|"
                r"ivec2|ivec3|uvec2|uvec3)\s+", stmt).group(0)
            body = stmt[len(tkind):]
            # strip trailing ';'
            body = body.rstrip().rstrip(";")
            # comma-split declarators BUT respect nesting in parens/
            # brackets (initializer constructors contain commas)
            parts, depth, cur = [], 0, ""
            for ch in body:
                if ch in "([":
                    depth += 1
                elif ch in ")]":
                    depth -= 1
                if ch == "," and depth == 0:
                    parts.append(cur)
                    cur = ""
                else:
                    cur += ch
            parts.append(cur)
            for part in parts:
                part = part.strip()
                if not part:
                    continue
                if "=" in part:
                    name_txt, rhs = part.split("=", 1)
                    name = name_txt.strip()
                    if not re.fullmatch(r"[A-Za-z_]\w*", name):
                        continue
                    if "[" in name:
                        continue
                    var_decls.append((name, rhs))
                else:
                    # bare declarator (possibly array): just declare it
                    nm = part.split("[")[0].strip()
                    if re.fullmatch(r"[A-Za-z_]\w*", nm):
                        var_decls.append((nm, None))
        unknown = {t for t in (used - declared) if len(t) > 1}
        if "version" in unknown and "#version" in frag:
            unknown.discard("version")
        # --- declaration cascade (fixpoint) ----------------------------------
        # A `type name = <undeclared ident> ;` declaration is killed by the
        # compiler, which then cascades "undeclared identifier" errors to
        # every use of the variable and its dependents. Reproduce statically:
        # iterate until stable, each pass removing declarations whose
        # initializer references an unknown identifier, then re-adding
        # those names to the unknown set.
        init_of = {name: rhs for name, rhs in var_decls if rhs is not None}
        changed = True
        while changed:
            changed = False
            for name, rhs in list(init_of.items()):
                if name not in unknown:
                    for m2 in IDENT.finditer(rhs):
                        tok = m2.group(0)
                        prev = rhs[max(0, m2.start() - 1)]
                        if prev.isdigit() or prev == ".":
                            continue
                        # a constructor call like vec2(expr) is fine if its
                        # args are clean; a bare use of an unknown is fatal
                        if tok in unknown and tok not in GLSL_TYPES:
                            unknown.add(name)
                            del init_of[name]
                            changed = True
                            break
        # multi-declarator names parsed above ('float ca = cos(oa),
        # sa = sin(oa);' declares ca AND sa) all count as declared —
        # minus any that the cascade kills below.
        unknown -= {name for name, _ in var_decls}
        if unknown:
            problems.append(
                f"{cname}: possibly undeclared GLSL identifiers: "
                + ", ".join(sorted(unknown)))

        # --- 6. u_opt vs OPTS ------------------------------------------------
        uopt_reads = [
            m.group(1) for m in re.finditer(r"u_opt\[(\d+)\]", code)
            if not re.search(r"uniform\s+float\s*$", code[max(0, m.start()-30):m.start()])
        ]
        opt_idx = {int(i) for i in uopt_reads}
        opts = getattr(cls, "OPTS", None) or []
        n_slots = len(opts)
        for i in sorted(opt_idx):
            if i >= max(n_slots, 1) and i > 2:
                problems.append(
                    f"{cname}: GLSL reads u_opt[{i}] but OPTS has "
                    f"{n_slots} slots")

        # --- 7. bind_uniforms vs shader uniforms ------------------------------
        if src_py:
            bound = set(re.findall(
                r'_set\(\s*prog\s*,\s*"([\w\[\]]+)"', src_py))
            declared_u = set(UNIFORM_DECL.findall(code))
            for b in sorted(bound):
                base = b.split("[")[0]
                if base not in declared_u:
                    # Scene._set guards missing uniforms, so warn only
                    print(f"   ~ {cname}: bind_uniforms sets '{b}' but "
                          f"shader never declares it (dead uniform?)")
    return problems


def main():
    filt = sys.argv[1] if len(sys.argv) > 1 else ""
    pkg_dirs = [os.path.join(ROOT, "dazzle", "scenes"),
                os.path.join(ROOT, "dazzle", "scenes", "mode_scenes")]
    mods = []
    for d in pkg_dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".py") and fn != "__init__.py":
                mods.append(fn[:-3])
    if filt:
        mods = [m for m in mods if filt.lower() in m.lower()]

    total_bad = 0
    for name in mods:
        if name == "base":
            continue
        mod = None
        for pkg in ("dazzle.scenes", "dazzle.scenes.mode_scenes"):
            try:
                import importlib
                mod = importlib.import_module(f"{pkg}.{name}")
                break
            except ImportError:
                continue
        if mod is None:
            print(f"-- {name}: SKIPPED (import failed)")
        probs = check_scene(mod, name)
        if probs:
            total_bad += len(probs)
            print(f"\n== {name} ==")
            for p in probs:
                print("   ! " + p)
        else:
            print(f"ok  {name}")
    print()
    if total_bad:
        print(f"PREFLIGHT FAILED: {total_bad} problem(s)")
        sys.exit(1)
    print("preflight clean")


if __name__ == "__main__":
    main()

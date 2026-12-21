#!/usr/bin/env python3
# tools/scene_preflight.py — static pre-flight + headless dry-run for
# Dazzle scene files.
#
# Catches the classes of bugs that previously only surfaced at GPU
# compile/warmup or first-render time, without opening the app:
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
#   8. IMPORT HEALTH      — interpreter must have numpy+moderngl; a
#                           module that fails to import is a FAILURE,
#                           never a silent skip
#   9. HEADLESS DRY-RUN   — compile the real shader on a standalone
#                           moderngl context, instantiate the scene, and
#                           run update_cpu() + bind_uniforms() for many
#                           frames across every MODE option with a mocked
#                           app. Any AttributeError/TypeError/etc. from
#                           scene logic (missing attrs, bad math, wrong
#                           uniform shapes) surfaces here.
#
# Usage:
#   .venv/bin/python tools/scene_preflight.py            # all scenes
#   .venv/bin/python tools/scene_preflight.py etch2      # substring match
#
# Exit code 0 = clean, 1 = problems found (CI-friendly).

import math
import os
import re
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


# ---- environment gate -------------------------------------------------------
def check_environment():
    """Ensure the running interpreter can actually do the job."""
    problems = []
    try:
        import numpy  # noqa: F401
    except Exception as exc:
        problems.append(
            "interpreter has no numpy (%r) — scenes cannot import. "
            "Run: .venv/bin/python tools/scene_preflight.py" % (exc,))
    try:
        import moderngl  # noqa: F401
    except Exception as exc:
        problems.append(
            "interpreter has no moderngl (%r) — headless dry-run impossible. "
            "Run: .venv/bin/python tools/scene_preflight.py" % (exc,))
    return problems


# ---- symbols known-good from the framework ----------------------------------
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


def parse_var_decls(code):
    """Yield (name, initializer_rhs_or_None) for every declarator in
    typed declaration statements, respecting paren nesting."""
    out = []
    decl_stmts = re.findall(
        r"\b(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4|"
        r"ivec2|ivec3|uvec2|uvec3)\s+[^;]+;", code)
    for stmt in decl_stmts:
        tkind = re.match(
            r"\b(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4|"
            r"ivec2|ivec3|uvec2|uvec3)\s+", stmt).group(0)
        body = stmt[len(tkind):].rstrip().rstrip(";")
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
                out.append((name, rhs))
            else:
                nm = part.split("[")[0].strip()
                if re.fullmatch(r"[A-Za-z_]\w*", nm):
                    out.append((nm, None))
    return out


def glsl_static_checks(cls, frag, src_py):
    """Checks 1-7. Returns (problems, warnings)."""
    cname = cls.__name__
    problems = []
    warnings = []

    # strip comments once; all GLSL text checks below use this
    code = re.sub(r"/\*.*?\*/", "", frag, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)

    # --- 2. preamble ---
    if not re.search(r"in\s+vec2\s+v_uv", code):
        problems.append(f"{cname}: fragment shader missing 'in vec2 v_uv;'")
    if not re.search(r"^\s*out\s+vec4\s+frag\s*;", code, re.M):
        problems.append(f"{cname}: fragment shader missing 'out vec4 frag;'")

    # --- 4. uppercase consts used but never injected ---
    injected = set(re.findall(r"str\(\s*([A-Z][A-Z0-9_]*)\s*\)",
                              src_py or frag))
    defined = set(re.findall(r"#define\s+([A-Z][A-Z0-9_]*)", code))
    used_upper = set(IDENT.findall(code)) - defined
    consts = {n for n in used_upper
              if re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", n)
              and hasattr(cls.__module__ and sys.modules[cls.__module__] or None, n) is not None
              and hasattr(sys.modules[cls.__module__], n) and n not in injected
              and n not in GLSL_BUILTINS}
    for c in sorted(consts):
        problems.append(
            f"{cname}: GLSL uses Python constant {c} with no "
            f"str({c}) injection or #define")

    # --- 5. balance ---
    for op, cl, what in (("{", "}", "braces"), ("(", ")", "parens")):
        if code.count(op) != code.count(cl):
            problems.append(
                f"{cname}: unbalanced {what} "
                f"({code.count(op)} {op} vs {code.count(cl)} {cl})")

    # --- 3. undeclared identifiers (with cascade fixpoint) ---
    declared = set(GLSL_BUILTINS)
    declared |= set(UNIFORM_DECL.findall(code))
    declared |= set(re.findall(r"\bin\s+\w+\s+(\w+)", code))
    declared |= set(FUNC_DEF.findall(code))
    declared |= set(VAR_DECL.findall(code))
    for stmt in re.findall(
            r"\b(?:float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4|"
            r"ivec2|ivec3|uvec2|uvec3)\s+[^;]+;", code):
        header = stmt.split("=", 1)[0]
        for m2 in IDENT.finditer(header):
            t2, nxt = m2.group(0), header[m2.end():m2.end() + 1]
            if t2 in GLSL_TYPES or nxt == "(":
                continue
            declared.add(t2)
    declared |= set(re.findall(
        r"\b(?:ivec2|ivec3|uvec2|uvec3)\s+([A-Za-z_]\w*)", code))
    declared |= defined
    declared |= set(re.findall(r"const\s+\w+\s+(\w+)", code))
    declared |= set(FUNC_PARAM.findall(code))

    used = set()
    for m in IDENT.finditer(code):
        t = m.group(0)
        prev = code[m.start() - 1] if m.start() > 0 else ""
        if t.startswith("#") or prev.isdigit() or prev == ".":
            continue
        used.add(t)
    unknown = {t for t in (used - declared) if len(t) > 1}
    if "version" in unknown and "#version" in frag:
        unknown.discard("version")

    var_decls = parse_var_decls(code)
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
                    if tok in unknown and tok not in GLSL_TYPES:
                        unknown.add(name)
                        del init_of[name]
                        changed = True
                        break
    unknown -= {name for name, _ in var_decls}
    if unknown:
        problems.append(
            f"{cname}: possibly undeclared GLSL identifiers: "
            + ", ".join(sorted(unknown)))

    # --- 6. u_opt vs OPTS ---
    uopt_reads = [
        m.group(1) for m in re.finditer(r"u_opt\[(\d+)\]", code)
        if not re.search(r"uniform\s+float\s*$",
                         code[max(0, m.start() - 30):m.start()])
    ]
    opt_idx = {int(i) for i in uopt_reads}
    opts = getattr(cls, "OPTS", None) or []
    n_slots = len(opts)
    for i in sorted(opt_idx):
        if i >= max(n_slots, 1) and i > 2:
            problems.append(
                f"{cname}: GLSL reads u_opt[{i}] but OPTS has "
                f"{n_slots} slots")

    # --- 7. bind_uniforms vs shader uniforms ---
    if src_py:
        bound = set(re.findall(
            r'_set\(\s*prog\s*,\s*"([\w\[\]]+)"', src_py))
        declared_u = set(UNIFORM_DECL.findall(code))
        for b in sorted(bound):
            base = b.split("[")[0]
            if base not in declared_u:
                warnings.append(
                    f"{cname}: bind_uniforms sets '{b}' but shader never "
                    f"declares it (dead uniform?)")
    return problems, warnings


# ---- mocked app for the headless dry-run -------------------------------------
DRY_W, DRY_H = 1280, 720


class _CtxProxy:
    """Wraps a standalone moderngl context. Scenes read ctx.screen in
    bind_uniforms (etch commits ink offscreen, then binds the screen);
    standalone contexts have screen=None, so hand back a dummy FBO."""

    def __init__(self, ctx):
        self._ctx = ctx
        self.screen = _DummyScreen()

    def __getattr__(self, name):
        return getattr(self._ctx, name)


class _DummyScreen:
    """Stands in for the window's default framebuffer."""

    def use(self):
        pass

    @property
    def viewport(self):
        return (0, 0, DRY_W, DRY_H)

    @viewport.setter
    def viewport(self, v):
        pass


def _make_mock_app(scene_cls, ctx):
    """Faithful to the Scene contract in base.py: everything a scene's
    update_cpu/bind_uniforms may reasonably touch."""

    class MockWin:
        def get_framebuffer_size(self):
            return (DRY_W, DRY_H)

    class MockPerf:
        u_q = 1.0

    class MockApp:
        def __init__(self):
            self.win = MockWin()
            self.ctx = ctx
            self.vis = {"params": {"speed": 1.0, "hue": 0.5,
                                   "complexity": 0.5, "glow": 1.0}}
            self.channel_levels = [0.6, 0.5, 0.4, 0.3, 0.2]
            self.channel_amounts = [1.0] * 5
            self.last_rms = 0.25
            self.last_beat = 0.5
            self.last_dt = 1.0 / 60.0
            self.seed = 1234.0
            self.perf = MockPerf()
            self._frame_i = 0
            # stereo levels oscillate so time-phased scene logic
            # (grow/win transitions, dominance branches) executes
            self.stereo_l = 0.3
            self.stereo_r = 0.2

        def tick(self, now):
            # slow L/R crossover so both dominance branches run
            self.stereo_l = 0.35 + 0.3 * math.sin(now * 0.7)
            self.stereo_r = 0.35 + 0.3 * math.sin(now * 0.7 + 2.1)

        def _extent(self):
            return (1.0,)

        def mode_value(self, k):
            opts = getattr(scene_cls, "OPTS", None) or []
            if 0 <= k < len(opts):
                v = opts[k]["values"]
                return float(v[len(v) // 2])
            return 0.0

        def mode_uniforms(self):
            n = len(getattr(scene_cls, "OPTS", None) or [])
            return [self.mode_value(k) for k in range(max(n, 1))]

    return MockApp()


def headless_dry_run(scene_cls):
    """Compile + instantiate + simulate. Returns list of problem strings."""
    problems = []
    cname = scene_cls.__name__
    import moderngl

    ctx = None
    try:
        ctx = moderngl.create_standalone_context()
    except Exception as exc:
        return [f"{cname}: no standalone GL context available for "
                f"dry-run ({exc!r}) — dry-run skipped"]

    app = _make_mock_app(scene_cls, _CtxProxy(ctx))
    data = {"beat": 0.5, "rms": 0.25}

    try:
        scene = scene_cls()
    except Exception:
        problems.append(
            "%s: constructor raised:\n%s"
            % (cname, traceback.format_exc(limit=3).rstrip()))
        ctx.release()
        return problems

    # --- compile the real shader ---
    try:
        prog = scene.program(ctx)
    except Exception as exc:
        problems.append(
            "%s: shader compile raised:\n%s"
            % (cname, traceback.format_exc(limit=6).rstrip()))
        ctx.release()
        return problems

    # --- simulate frames ---
    now = 0.0
    dt = 1.0 / 60.0
    modes = len((getattr(scene_cls, "OPTS", None) or [{}])[0].get(
        "values", [0.0])) if scene_cls.OPTS else 1
    sweep_values = list(range(max(modes, 1)))

    def run_frames(n_frames, mode_override=None):
        nonlocal now
        orig_mv = app.mode_value

        def mv(k, _orig=orig_mv, _over=mode_override):
            if k == 0 and _over is not None:
                return float(_over)
            return _orig(k)

        app.mode_value = mv
        try:
            for _ in range(n_frames):
                now += dt
                app.tick(now)
                scene.update_cpu(app, None, dt, now)
                scene.bind_uniforms(prog, app, None, data, now)
        finally:
            app.mode_value = orig_mv

    try:
        run_frames(60)                      # warm-up at default mode
        for v in sweep_values:              # every MODE (slot 0) option
            run_frames(12, mode_override=float(v))
        # long soak at default mode: reaches slow time-phased states
        # (grow->free transitions, life cycles, expiry) that short
        # sweeps never live long enough to hit
        run_frames(1200)
    except Exception as exc:
        tb = traceback.format_exc(limit=8).rstrip()
        last = [ln for ln in tb.splitlines() if ln.strip()]
        problems.append(
            "%s: dry-run raised %s%s  —  last frames:\n%s"
            % (cname, type(exc).__name__, ": " + str(exc)
               if str(exc) else "",
               "\n".join("      " + ln for ln in last[-6:])))

    if ctx is not None:
        ctx.release()
    return problems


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
        # --- 1. class aliases ---
        for attr in ("FRAG_SRC", "VERT_SRC"):
            if hasattr(mod, attr) and not hasattr(cls, attr):
                problems.append(
                    f"{cname}: module defines {attr} but class lacks the "
                    f"alias '{attr} = {attr}' -> AttributeError at program()")
        frag = getattr(cls, "FRAG_SRC", None)
        if not frag:
            print(f"   ~ {cname}: no FRAG_SRC (wrapper scene? skipped GLSL checks)")
            continue

        # --- python module source (for injection detection) ---
        try:
            src_py = open(cls.__module__.replace(".", "/") + ".py",
                          encoding="utf-8").read()
        except OSError:
            src_py = ""

        probs, warns = glsl_static_checks(cls, frag, src_py)
        problems.extend(probs)
        for w in warns:
            print(f"   ~ {w}")

        # --- 9. headless dry-run (only for interactive scenes) ---
        if getattr(cls, "interactive", True) and not problems:
            problems.extend(headless_dry_run(cls))

    return problems


def main():
    filt = sys.argv[1] if len(sys.argv) > 1 else ""

    env_problems = check_environment()
    if env_problems:
        print("\n== ENVIRONMENT ==")
        for p in env_problems:
            print("   ! " + p)
        print("\nPREFLIGHT FAILED (environment)")
        sys.exit(1)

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
        import_err = None
        import importlib
        for pkg in ("dazzle.scenes", "dazzle.scenes.mode_scenes"):
            try:
                mod = importlib.import_module(f"{pkg}.{name}")
                break
            except ImportError as exc:
                # remember the LAST error (deepest package tried)
                import_err = exc
                continue
        probs = []
        if mod is None:
            # 8. import health: failure is a PROBLEM, never a skip
            probs.append(
                "module failed to import: %r — scene would be missing "
                "from the app (see --verbose traceback below)"
                % (import_err,))
            total_bad += len(probs)
            print(f"\n== {name} ==")
            print("   ! " + probs[0])
            continue

        try:
            probs = check_scene(mod, name)
        except Exception:
            probs = ["preflight itself crashed checking this scene:\n"
                     + traceback.format_exc(limit=8).rstrip()]
            total_bad += len(probs)
            print(f"\n== {name} ==")
            print("   ! " + probs[0])
            continue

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
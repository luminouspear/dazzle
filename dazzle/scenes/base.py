# dazzle/scenes/base.py
# Scene framework: shared GLSL preamble, the Scene base class, and the
# mode-key contract.
#
# MODE CONTRACT (required — the legacy channel contract is retired):
#   The app owns six MODE SLOTS mapped to keys Q W E R T Y with FIXED
#   semantics:
#     Q = MODE      — the scene's primary structural variation
#     W = COLOR     — palette / hue family cycling (W also recolors)
#     E = BACKGROUND — background treatment selection
#     R = RESPONSIVENESS — audio reactivity strength
#     T, Y = CONTEXTUAL — free slots, scene-defined (may be omitted)
#   Each scene declares OPTS: a list of up to 6 option dicts, one per
#   slot it uses, IN SLOT ORDER:
#       {"name": "PENS", "labels": ["7","12","20"], "values": [7,12,20]}
#   Pressing the key cycles that option's index; the app persists the
#   indices (and any fine-tuned overrides). Every frame the effective
#   float value of slot k arrives in the shader as u_opt[k]
#   (u_opt[8], padded with zeros). Arrow keys fine-tune the
#   last-selected option when it is tunable. Document each option's
#   meaning in the scene file's header comment.
#
#   Registration VALIDATES this contract: a scene with no OPTS, or an
#   OPTS entry missing name/labels/values, produces a loud warning at
#   startup naming the offending scene (scenes are not bricked, but
#   the warning cannot be missed).
#
#   Helper builders (opt / MODE / COLOR / BACKGROUND / RESPONSIVENESS)
#   make conforming scenes terse; see below.
VERT_SRC = """
#version 330
in vec2 in_pos;
out vec2 v_uv;
void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    v_uv = in_pos * 0.5 + 0.5;
}
"""
COMMON_GLSL = """
mat2 rot(float a) {
    float c = cos(a), s = sin(a);
    return mat2(c, -s, s, c);
}

vec3 hsv(float h, float s, float v) {
    vec3 k = mod(vec3(5.0, 3.0, 1.0) + h * 6.0, 6.0);
    return v - v * s * clamp(min(k, 4.0 - k), 0.0, 1.0);
}

float hash11(float n) { return fract(sin(n) * 43758.5453); }
float hash21(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

float noise(vec3 x) {
    vec3 i = floor(x), f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    float n = i.x + i.y * 57.0 + i.z * 113.0;
    return mix(mix(mix(hash11(n), hash11(n + 1.0), f.x),
                   mix(hash11(n + 57.0), hash11(n + 58.0), f.x), f.y),
               mix(mix(hash11(n + 113.0), hash11(n + 114.0), f.x),
                   mix(hash11(n + 170.0), hash11(n + 171.0), f.x), f.y),
               f.z);
}

float fbm(vec3 p) {
    float v = 0.0, a = 0.5;
    for (int i = 0; i < 3; i++) {
        v += a * noise(p);
        p *= 2.03;
        a *= 0.5;
    }
    return v;
}
"""

# standard uniform block every interactive scene shares
INTERACT_UNIFORMS = """
uniform vec2  u_res;
uniform float u_time;
uniform float u_beat;
uniform float u_rms;
uniform float u_seed;
uniform float u_s[4];     // scene params: speed, hue, complexity, glow
uniform float u_ch[5];    // legacy channel levels (kept for old JSONs)
uniform float u_amt[5];   // legacy per-channel amounts (kept for old JSONs)
uniform float u_opt[8];   // mode-slot effective values (the contract)
uniform float u_q;        // perf tier quality hint (1.0 high / 0.66 med / 0.4 low)
"""

# ---- mode-slot roles (fixed semantics; index = QWERTY order) ----
SLOT_ROLES = ("MODE", "COLOR", "BACKGROUND", "RESPONSIVENESS",
              "CONTEXTUAL", "CONTEXTUAL")

# standard default value sets for the fixed-role slots
RESPONSIVENESS_VALUES = [0.5, 1.0, 1.6, 2.4]
RESPONSIVENESS_LABELS = ["CHILL", "NORMAL", "HOT", "WILD"]


def opt(name, labels, values, tunable=False, lo=None, hi=None, step=None):
    """Build one OPTS entry. labels/values are index-aligned lists;
    tunable opts allow arrow-key fine-tuning between lo and hi."""
    o = {"name": name, "labels": list(labels), "values": list(values)}
    if tunable:
        o["tunable"] = True
        if lo is None:
            lo = min(values)
        if hi is None:
            hi = max(values)
        o["lo"] = lo
        o["hi"] = hi
        if step is not None:
            o["step"] = step
    return o


def MODE(name, labels, values, tunable=False, lo=None, hi=None, step=None):
    """Slot 0 (Q): the scene's primary structural option."""
    return opt(name, labels, values, tunable, lo, hi, step)


def COLOR(name="COLOR", labels=None, values=None):
    """Slot 1 (W): palette / hue-family selection."""
    labels = labels if labels is not None else \
        ["EMBER", "OCEAN", "NEON", "VIOLET", "GOLD"]
    values = values if values is not None else \
        [0.02, 0.55, 0.80, 0.72, 0.11]
    return opt(name, labels, values)


def BACKGROUND(name="BACKGROUND", labels=None, values=None):
    """Slot 2 (E): background treatment selection."""
    labels = labels if labels is not None else \
        ["BLACK", "NEBULA", "GRID", "GLOW"]
    values = values if values is not None else [0.0, 1.0, 2.0, 3.0]
    return opt(name, labels, values)


def RESPONSIVENESS(name="RESPONSE"):
    """Slot 3 (R): audio reactivity strength multiplier."""
    return opt(name, RESPONSIVENESS_LABELS, RESPONSIVENESS_VALUES)


def contextual(name, labels, values, tunable=False, lo=None, hi=None,
               step=None):
    """Slots 4/5 (T/Y): scene-defined free slots."""
    return opt(name, labels, values, tunable, lo, hi, step)


def standard_opts(mode, extra4=None, extra5=None, color=None,
                  background=None, responsiveness=None):
    """Assemble a full conforming OPTS list: primary mode plus the
    fixed COLOR / BACKGROUND / RESPONSIVENESS slots (defaults if not
    given), then optional contextual slots. Never pads — the app
    tolerates short lists (unused keys simply do nothing)."""
    out = [mode,
           color if color is not None else COLOR(),
           background if background is not None else BACKGROUND(),
           responsiveness if responsiveness is not None
           else RESPONSIVENESS()]
    if extra4 is not None:
        out.append(extra4)
    if extra5 is not None:
        out.append(extra5)
    return out


class Scene:
    """Base class for a self-contained visualization scene.

    Subclasses define:
      scene_id      str key used in visualization JSONs ("synthwave")
      display_name  human-readable name
      default_params (speed, hue, complexity, glow)
      FRAG_SRC      complete fragment shader (#version 330, own main())
      OPTS          REQUIRED list of mode options (see module docstring
                    for the fixed Q/W/E/R/T/Y slot roles). Use the
                    standard_opts() helper to fill the fixed roles.

    Optional overrides:
      needs_feedback   True if the scene reads/writes the feedback FBOs
                       (etch). Default False: rendered straight to screen.
      interactive      True (default): scene participates in the
                       interactive mode system. Legacy/no-input scenes
                       set False and app.current_scene_obj() then
                       returns None for them.
      update_cpu(app, vals, dt, now)   per-frame CPU simulation hook
      bind_uniforms(prog, app, vals, data, now)  upload scene uniforms
    """
    scene_id = None
    display_name = "?"
    default_params = (1.0, 0.55, 0.5, 1.0)
    needs_feedback = False
    interactive = True       # participates in the mode-key system
    OPTS = None              # REQUIRED: validated at registration

    def __init__(self):
        self._prog = None

    # ---- standard helpers subclasses can use in bind_uniforms ----
    # rate-limited uniform error reporting (shared by all scenes)
    _uniform_warn = {}          # name -> count already shown
    _uniform_warn_suppressed = 0
    @staticmethod
    def _set(prog, name, value):
        """Coerce scalars/arrays to float; log-and-skip on rejection."""
        if name not in prog:
            return
        try:
            # rate-limited, float-coercing uniform set (see _set docs)
            if isinstance(value, (tuple, list)):
                if value and isinstance(value[0], (tuple, list)):
                    # array of vectors: flatten to a flat float tuple
                    prog[name].value = tuple(
                        float(c) for row in value for c in row)
                else:
                    prog[name].value = tuple(
                        float(v) if isinstance(v, (int, float)) else 0.0
                        for v in value)
            elif isinstance(value, int) and not isinstance(value, bool):
                prog[name].value = value
            elif isinstance(value, (int, float)):
                prog[name].value = float(value)
            else:
                prog[name].value = value
        except Exception:
            # Format probe chain: different moderngl builds accept
            # different shapes for array uniforms. Try each until one
            # sticks; only log if all fail.
            try:
                import numpy as np
                if isinstance(value, (tuple, list)) and value \
                        and isinstance(value[0], (tuple, list)):
                    # nested vectors: (N, comps) shaped array
                    prog[name].value = np.array(value, dtype='f4')
                else:
                    flat = []
                    for item in value if isinstance(value, (tuple, list)) \
                            else [value]:
                        if isinstance(item, (tuple, list)):
                            flat.extend(item)
                        else:
                            flat.append(item)
                    all_int = all(isinstance(v, int)
                                  and not isinstance(v, bool)
                                  for v in flat)
                    prog[name].value = np.array(
                        flat, dtype=(np.int32 if all_int else 'f4'))
                return
            except Exception:
                pass
            try:
                # old-moderngl fallback: array uniforms exposed as
                # 'name[0]', 'name[1]', ... set each element separately
                if isinstance(value, (tuple, list)) and value \
                        and isinstance(value[0], (tuple, list)):
                    for i, row in enumerate(value):
                        prog['%s[%d]' % (name, i)].value = tuple(row)
                else:
                    for i, v in enumerate(value if
                                          isinstance(value, (tuple, list))
                                          else [value]):
                        prog['%s[%d]' % (name, i)].value = v
                return
            except Exception as exc:
                # The GLSL compiler may TRIM an array uniform to fewer
                # elements than declared (u_amt[8] -> [1] when only
                # [0] is read). Shape-match numpy to the accepted size
                # and cache the recipe so we never probe again.
                try:
                    import numpy as np
                    u = prog[name]
                    n = u.array_length or 1
                    dim = u.dimension or 1
                    flat = []
                    for item in value if isinstance(value, (tuple, list))                             else [value]:
                        if isinstance(item, (tuple, list)):
                            flat.extend(item)
                        else:
                            flat.append(item)
                    flat = [float(v) for v in flat]
                    need = n * dim
                    if len(flat) >= need:
                        flat = flat[:need]
                    else:
                        flat = flat + [0.0] * (need - len(flat))
                    arr = np.array(flat, dtype='f4')
                    u.value = arr.reshape((n, dim)) if dim > 1 else arr
                    return
                except Exception:
                    pass
                # Log ONCE per name, ever (not per frame): repeated
                # rejection messages flooded the console (120+/s) and
                # froze the app when the terminal backed up.
                if name not in Scene._uniform_warn:
                    Scene._uniform_warn[name] = 1
                    print("[uniform] %s rejected (%s); value=%s"
                          % (name, exc, repr(value)[:40]), flush=True)
                else:
                    Scene._uniform_warn_suppressed += 1

    def program(self, ctx):
        """Compile (once) and return this scene's program."""
        if self._prog is None:
            import time as _t
            t0 = _t.perf_counter()
            from .base import VERT_SRC
            self._prog = ctx.program(vertex_shader=VERT_SRC,
                                     fragment_shader=self.FRAG_SRC)
            import os as _os
            if _os.environ.get("DAZZLE_VERBOSE"):
                print("compiled %-14s %.3fs" % (self.scene_id,
                                                _t.perf_counter() - t0))
        return self._prog

    def update_cpu(self, app, vals, dt, now):
        pass

    def bind_uniforms(self, prog, app, vals, data, now):
        """Default binder: standard uniforms + channels + mode values.
        Scenes with extra inputs override and call super()."""
        w, h = app.win.get_framebuffer_size()
        vis = app.vis
        self._set(prog, "u_res", (float(w), float(h)))
        self._set(prog, "u_time", now)
        self._set(prog, "u_beat", data["beat"])
        self._set(prog, "u_rms", data["rms"])
        self._set(prog, "u_seed", float(app.seed))
        self._set(prog, "u_s", tuple(float(vis["params"][k]) for k in
                                     ("speed", "hue", "complexity", "glow")))
        self._set(prog, "u_ch", tuple(float(v) for v in app.channel_levels))
        self._set(prog, "u_amt", tuple(float(v) for v in app.channel_amounts))
        # u_opt upload: GLSL compilers trim a uniform array to the
        # elements the shader actually reads (declared `float u_opt[8]`
        # may expose array_length 6 when only u_opt[0..5] are used),
        # and oversize uploads are rejected ("invalid uniform size"),
        # silently killing all mode updates. Clamp to live array_length.
        u_opt = prog.get("u_opt", None)
        vals = app.mode_uniforms()
        al = getattr(u_opt, "array_length", None) if u_opt is not None \
            else None
        if al is not None and len(vals) > al:
            vals = vals[:al]
        self._set(prog, "u_opt", tuple(vals))
        self._set(prog, "u_q", getattr(app, "perf", None).u_q
                  if hasattr(app, "perf") else 1.0)
    @classmethod
    def validate(cls):
        """Check the mode contract for this scene. Returns a list of
        human-readable problems (empty = conforms). Loudly reported at
        registration by the scene loader."""
        problems = []
        sid = getattr(cls, "scene_id", None) or cls.__name__
        if not cls.OPTS:
            problems.append(
                "%s: no OPTS declared — the Q/W/E/R/T/Y mode contract "
                "is required (use standard_opts() from scenes.base)"
                % sid)
            return problems
        if not isinstance(cls.OPTS, (list, tuple)):
            problems.append("%s: OPTS is not a list" % sid)
            return problems
        if len(cls.OPTS) > 6:
            problems.append("%s: OPTS has %d entries (max 6)"
                            % (sid, len(cls.OPTS)))
        for i, o in enumerate(cls.OPTS):
            role = SLOT_ROLES[i] if i < len(SLOT_ROLES) else "?"
            if not isinstance(o, dict):
                problems.append("%s slot %d (%s): not a dict"
                                % (sid, i, role))
                continue
            for key in ("name", "labels", "values"):
                if key not in o:
                    problems.append("%s slot %d (%s): missing '%s'"
                                    % (sid, i, role, key))
            labels = o.get("labels")
            values = o.get("values")
            if isinstance(labels, list) and isinstance(values, list) \
                    and len(labels) != len(values):
                problems.append(
                    "%s slot %d (%s): labels/values length mismatch "
                    "(%d vs %d)" % (sid, i, role, len(labels),
                                    len(values)))
        return problems

# dazzle mode scene: BINARY STAR
# Concept: everything is circles. The marquee mode stages two glowing
# "speaker" stars on opposing halves of a divided background; the
# division line between the halves is literally the waveform of the
# sound, and the stereo balance of the audio pins the stars toward
# their side (mono pulls them to center, hard-panned pushes them out).
#
# Q MODE      — SPEAKERS (marquee) / INTERLOCK (interlocked ring
#               systems straining to separate) / CIRCLE GRID (full-
#               screen grid of audio-pulsing circles) / CONCENTRIC
#               (two overlapping concentric ring stacks)
# W DUOTONE   — opposite color pairs for the two halves + stars
# E BACKDROP  — BLACK / WAVEFIELD / GRID / NEBULA / BANDS / PULSE
# R SPIN      — orbital / rotation speed of the whole system
# T STARFACE  — GLOW / HARD / RINGS / PULSE rendering of the circles
# Y TRAILS    — feedback smear ladder SHORT..FOREVER
import numpy as np

from ..base import Scene, COMMON_GLSL, INTERACT_UNIFORMS

DECAYS = [0.9960, 0.9985, 0.99955, 0.99985, 1.0]

# INTERLOCK juice (a different kind: dynamic tension & collision)
INTLK_TENSION = 0.55     # beat pulse pulls the rings APART instantly
INTLK_SNAP = 0.85        # loud passages snap the rings back together
INTLK_PUMP = 0.35        # size pump on beat (both stars swell)
INTLK_CHARGE = 1.8       # brightness charge where rings OVERLAP
INTLK_TUG_FREQ = 1.9     # frequency of the per-star elastic tug
INTLK_TUG_AMT = 0.045    # amplitude of the elastic tug offset

# CONCENTRIC interior-radius breathing (steady-audio swell)
BREATHE_REST = 0.055     # ring-0 radius at silence (x half-heights)
BREATHE_MULT = 2.0       # (legacy; unused by the interior-driven path)
BREATHE_ATTAU = 1.4      # seconds to expand toward sustained rms
BREATHE_RELTAU = 2.2     # seconds to contract as energy softens
BREATHE_HOLD = 1.1       # rms above this fraction of current radius
                         # counts as rising (attack), else release
BREATHE_PUSH = 0.72      # how far rings slide toward the rim at peak
                         # (1.0 = all rings collapse onto the rim)
BREATHE_RIM = 0.46       # shared outer rim the rings crowd toward
BREATHE_BEATKICK = 0.18  # instant beat expansion per ring (decaying)
BREATHE_BEATLAG = 0.045  # per-ring lag: the wave ripples outward
BREATHE_BEAT_DECAY = 0.12# kick attenuation per ring index
BREATHE_PUNCH = 2.0      # band-level punch multiplier (instant)
# SPEAKERS v2 physics: mutual attraction vs beat repulsion,
# build-up pressure, explosion + reset
SPK_ATTRACT = 0.55        # mutual gravity (screen-units/s^2)
SPK_BEAT_PUSH = 0.85      # beat impulse velocity kick
SPK_DAMP = 0.9            # per-second velocity damping
SPK_SEP_MIN = 0.30        # min sun separation (no overlap, aspect units)
SPK_REST = 0.26           # resting separation target
SPK_CHARGE_UP = 0.28     # pressure per rising-edge beat impulse
SPK_CHARGE_DOWN = 0.35    # pressure release per second
SPK_BOOM_AT = 0.95        # pressure that fires the explosion
SPK_BOOM_VKICK = 1.9      # explosion velocity kick (outward)
SPK_BOOM_DECAY = 1.6      # boom flash decay (1/s)
SPK_BAL_GAIN = 0.18       # how much stereo balance offsets resting x

TRAIL_NAMES = ["SHORT", "MID", "LONG", "VERYLONG", "FOREVER"]

# W duotone pairs: (name, hueA, hueB, sat, val)
DUOTONES = [
    ("EMBER",   0.05, 0.58, 0.85, 0.95),
    ("OCEAN",   0.55, 0.13, 0.80, 0.95),
    ("CITRUS",  0.12, 0.80, 0.90, 1.00),
    ("ORCHID",  0.85, 0.45, 0.85, 0.95),
    ("MOSS",    0.30, 0.10, 0.70, 0.90),
    ("COPPER",  0.07, 0.52, 0.75, 0.85),
    # --- southwestern desert palettes ---
    ("CANYON",  0.045, 0.075, 0.72, 0.90),   # terracotta + dusty sage
    ("TURQUOISE", 0.52, 0.10, 0.62, 0.95),   # turquoise + adobe clay
    ("MESA",    0.065, 0.13, 0.68, 0.92),    # rust red + sand gold
    ("AGAVE",   0.38, 0.115, 0.60, 0.92),    # desert green + bone white
    ("SUNSET MESA", 0.995, 0.66, 0.78, 0.95), # crimson dusk + violet sky
]

OPTS = [
    {"name": "MODE",                       # Q
     "labels": ["SPEAKERS", "INTERLOCK", "CIRCLE GRID", "CONCENTRIC"],
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "DUOTONE",                    # W
     "labels": [p[0] for p in DUOTONES],
     "values": [float(i) for i in range(len(DUOTONES))]},
    {"name": "BACKDROP",                   # E
     "labels": ["BLACK", "WAVEFIELD", "GRID", "NEBULA", "BANDS",
                "PULSE"],
     "values": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]},
    {"name": "SPIN",                       # R
     "labels": ["STILL", "SLOW", "DRIFT", "SWIFT", "FRANTIC"],
     "values": [0.0, 0.35, 0.8, 1.6, 3.2]},
    {"name": "STARFACE",                   # T
     "labels": ["GLOW", "HARD", "RINGS", "PULSE"],
     "values": [0.0, 1.0, 2.0, 3.0]},
    {"name": "TRAILS",                     # Y
     "labels": TRAIL_NAMES,
     "values": [0.0, 1.0, 2.0, 3.0, 4.0]},
]

ACTIONS = {}

_GLSL_DEFS = """
#define N_DUO %d
#define BRE_MULT  %.3f
#define BRE_REST  %.4f
#define BRE_PUSH  %.3f
#define BRE_RIM   %.4f
#define BRE_BEATKICK %.3f
#define BRE_BEATLAG  %.3f
#define BRE_BEAT_DECAY %.3f
#define BRE_PUNCH    %.2f
#define IL_TENSION  %.3f
#define IL_SNAP     %.3f
#define IL_PUMP     %.3f
#define IL_CHARGE   %.3f
#define IL_TUGF     %.3f
#define IL_TUGA     %.4f
#define SPK_SEP_MIN %.3f
#define SPK_BOOM_DECAY %.3f
""" % (len(DUOTONES), BREATHE_REST * BREATHE_MULT, BREATHE_REST,
       BREATHE_PUSH, BREATHE_RIM,
       BREATHE_BEATKICK, BREATHE_BEATLAG, BREATHE_BEAT_DECAY,
       BREATHE_PUNCH,
       INTLK_TENSION, INTLK_SNAP, INTLK_PUMP, INTLK_CHARGE,
       INTLK_TUG_FREQ, INTLK_TUG_AMT,
       SPK_SEP_MIN, SPK_BOOM_DECAY)

FRAG_SRC = """
#version 330
""" + _GLSL_DEFS + INTERACT_UNIFORMS + """
uniform float u_aspect;
uniform vec3  u_bg1;       // duotone half colors
uniform vec3  u_bg2;
uniform vec3  u_st1;       // star colors
uniform vec3  u_st2;
uniform float u_bal;       // stereo balance -1..+1
uniform float u_cent;      // spectral centroid 0..1
uniform float u_flux;      // spectral flux 0..1
uniform float u_lrm;       // left rms
uniform float u_rrm;       // right rms
uniform float u_w1;        // wave harmonics (CPU-animated)
uniform float u_w2;
uniform float u_w3;
uniform float u_ring;      // interlock separation phase
uniform float u_breathe;   // concentric base radius (steady-audio swell)
uniform float u_env;       // normalized 0..1 swell envelope (breathing)
uniform float u_sunx;      // SPEAKERS v2: sun separation (aspect units)
uniform float u_pull;      // divider vertical pull 0..1 (build-up)
uniform float u_boom;      // explosion flash 0..1
uniform float u_mode;      // Q 0 speakers 1 interlock 2 grid 3 concentric
uniform float u_bgm;       // E backdrop 0..5
uniform float u_spin;      // R
uniform float u_face;      // T starface 0..3
uniform sampler2D u_prev;
uniform float u_decay;
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

float sdCircle(vec2 p, float r) { return length(p) - r; }

// waveform of the sound sampled across x: layered harmonics whose
// amplitude follows rms/flux — the divider IS the sound
float wavef(float x, float rms, float flux) {
    float amp = 0.06 + 0.55 * rms + 0.35 * flux;
    float w = sin(x * 9.0 + u_w1)
            + 0.55 * sin(x * 17.0 - u_w2)
            + 0.30 * sin(x * 29.0 + u_w3);
    return w / 1.85 * amp;
}

// star renderer: face selects GLOW/HARD/RINGS/PULSE
void renderStar(vec2 p, vec3 C, vec2 pos, float energy, float face,
                float t, float baseR, inout vec3 paint) {
    float r = baseR * (0.75 + 0.5 * energy);
    float d = length(p - pos) - r;
    if (face < 0.5) {
        // GLOW: soft gaussian disc
        float g = exp(-max(d - r * 0.4, 0.0)
                      * (22.0 - 8.0 * energy));
        paint = max(paint, C * g * (0.8 + 0.6 * energy));
    } else if (face < 1.5) {
        // HARD: flat disc + thin rim
        float m = 1.0 - smoothstep(r * 0.92, r, abs(d));
        float rim = exp(-abs(abs(d) - r) * 40.0) * 0.8;
        paint = max(paint, C * max(m * 0.85, rim));
    } else if (face < 2.5) {
        // RINGS: concentric speaker-cone rings
        float rr = abs(d) / max(r, 1e-4);
        float rings = exp(-abs(fract(rr * 3.0 - energy)
                               - 0.5) * 12.0);
        float disk = 1.0 - smoothstep(r, r * 1.25, abs(d));
        paint = max(paint, C * max(rings * disk,
                 exp(-abs(abs(d) - r) * 30.0) * 0.7));
    } else {
        // PULSE: breathing disc
        float pr = r * (0.7 + 0.45 * sin(t * 3.0
                                         + energy * 6.0));
        float g = exp(-max(abs(d) - pr, 0.0) * 20.0);
        paint = max(paint, C * g);
    }
}

void main() {
    vec2 p = v_uv - 0.5;
    p.x *= u_aspect;
    float mode = u_mode;
    float bgm  = u_bgm;
    float spin = u_spin;
    float face = u_face;
    float t = u_time * (0.2 + spin);
    float rms = clamp(u_rms * 2.2, 0.0, 1.0);

    vec3 acc = max(texture(u_prev, v_uv), vec4(0.0)).rgb * u_decay;

    // ---------- mode geometry ----------
    // SPEAKERS v2: sun positions come from the CPU physics sim
    // (mutual attraction vs beat repulsion) via u_sunx; a small
    // bob keeps them alive between beats. Balance adds a lean.
    float bob = 0.018 * sin(t * 1.3) * (0.4 + rms);
    vec2 cL = vec2(-u_sunx * u_aspect + 0.06 * u_bal * u_aspect,
                   bob);
    vec2 cR = vec2( u_sunx * u_aspect + 0.06 * u_bal * u_aspect,
                   -bob);
    float baseR = 0.10 + 0.10 * rms;

    // (interlock geometry is handled in its own branch below)

    // ---------- duotone half-field (SPEAKERS divider) ----------
    vec3 bg = vec3(0.0);
    if (mode < 0.5) {
        // divider = the waveform. As pressure builds (u_pull), the
        // divider flattens and rotates toward vertical centre; the
        // wave amplitude compresses too (straining line).
        float ang = 3.14159 * 0.5 * (0.5 + 0.5 * u_bal)
                  + 0.35 * sin(t * 0.21) + u_bal * 0.6;
        // blend the divider direction toward vertical (0,1):
        vec2 vert = vec2(0.0, 1.0);
        vec2 dir0 = vec2(cos(ang), sin(ang));
        // rotate dir0 toward vert proportional to pull, keeping
        // it a unit vector
        float ca = cos(u_pull * 1.5707963
                       * sign(dir0.x) * -1.0);
        float sa = sin(u_pull * 1.5707963
                       * sign(dir0.x) * -1.0);
        vec2 dir = vec2(dir0.x * ca - dir0.y * sa,
                        dir0.x * sa + dir0.y * ca);
        float ampK = 1.0 - 0.65 * u_pull + u_boom * 2.5;
        vec2 nrm = vec2(-dir.y, dir.x);
        float s = dot(p, nrm)
                - wavef(dot(p, dir), rms, u_flux) * ampK;
        float halfSel = step(0.0, s);
        bg = mix(u_bg1 * 0.30, u_bg2 * 0.30, halfSel);
        // soft luminous seam along the waveform itself; the boom
        // flashes the seam bright white-hot momentarily
        vec3 seamC = mix(mix(u_st1, u_st2, halfSel),
                         vec3(1.0), u_boom * 0.8);
        bg += seamC * exp(-abs(s) * 26.0)
            * (0.5 + 1.4 * rms + 2.2 * u_boom);
    }

    // ---------- backdrop treatments (E) ----------
    if (bgm > 0.5 && bgm < 1.5) {
        // WAVEFIELD: waveform curtains across the screen
        float w = wavef(p.x, rms, u_flux);
        float band = exp(-abs(p.y - w * 1.6) * 8.0)
                   + 0.5 * exp(-abs(p.y + w * 1.2) * 10.0);
        bg += mix(u_st1, u_st2, p.x / (2.0 * u_aspect) + 0.5)
            * band * 0.45;
    } else if (bgm > 1.5 && bgm < 2.5) {
        // GRID of circles (thin outlines); p is aspect-corrected,
        // so uniform scaling keeps circles round
        vec2 g = fract(p * 3.0) - 0.5;
        float d = abs(length(g) - 0.32);
        bg += mix(u_bg1, u_bg2, step(0.0, p.x))
            * exp(-d * 60.0) * 0.30;
    } else if (bgm > 2.5 && bgm < 3.5) {
        // NEBULA fbm wash
        float n = fbm(vec3(p * 1.6, t * 0.15));
        bg += mix(u_bg1, u_bg2, n) * n * 0.40;
    } else if (bgm > 3.5 && bgm < 4.5) {
        // BANDS: horizontal strips pulsing with channel levels
        float band = floor((p.y + 0.5) * 5.0);
        float lvl = u_ch[int(clamp(band, 0.0, 4.0))];
        float m = step(fract((p.y + 0.5) * 5.0), 0.12 + lvl * 0.8);
        bg += mix(u_bg1, u_bg2, step(0.0, p.y)) * m * (0.2 + lvl);
    } else if (bgm > 4.5) {
        // PULSE: radial rings breathing from center
        float rr = length(p);
        float pulse = exp(-abs(fract(rr * 3.0 - t * 0.5) - 0.5) * 14.0);
        bg += mix(u_bg1, u_bg2, rr) * pulse * (0.25 + rms * 0.8);
    }

    // ---------- circles / stars ----------
    vec3 paint = vec3(0.0);

    if (mode < 0.5) {
        // SPEAKERS: per-side rms energies
        renderStar(p, u_st1, cL,
                   clamp(u_lrm * 3.0 + u_beat * 0.5, 0.0, 1.0),
                   face, t, baseR, paint);
        renderStar(p, u_st2, cR,
                   clamp(u_rrm * 3.0 + u_beat * 0.5, 0.0, 1.0),
                   face, t, baseR, paint);
    } else if (mode < 1.5) {
        // INTERLOCK — juicy edition: the two stars behave like
        // charged bodies connected by an elastic tether.
        //  * Beats yank them APART (tension spikes with u_beat),
        //    loud sustained passages snap them back together (snap).
        //  * Each star tugs elastically around its anchor at its own
        //    phase (staggered), so they oscillate against each other.
        //  * Both swell (PUMP) on the beat.
        //  * The overlap lens where their glow discs intersect
        //    CHARGES bright — visual collision energy.
        float beat = clamp(u_beat, 0.0, 1.0);
        float pull = IL_TENSION * beat                 // beat fling
                   - IL_SNAP * rms * rms;              // loud = attract
        float sep = max(0.02 + 0.24 * (0.5 + 0.5 * sin(t * 0.7))
                  + 0.25 * rms + pull, 0.03);
        // elastic per-star tug, phases staggered so they oppose
        float tugL = IL_TUGA * sin(t * IL_TUGF);
        float tugR = IL_TUGA * sin(t * IL_TUGF + 3.14159);
        cL = vec2((-sep + tugL) * u_aspect, tugL * 0.6);
        cR = vec2(( sep + tugR) * u_aspect, tugR * 0.6);
        baseR = 0.13 + 0.04 * rms + IL_PUMP * beat * rms;
        float e = 0.3 + 0.7 * rms + 0.5 * beat;
        renderStar(p, u_st1, cL, e, face, t, baseR, paint);
        renderStar(p, u_st2, cR, e, face, t, baseR, paint);
        // collision lens: where both discs overlap, charge bright
        float dL = length(p - cL) - baseR * (0.75 + 0.5 * e);
        float dR = length(p - cR) - baseR * (0.75 + 0.5 * e);
        float both = max(-dL, 0.0) * max(-dR, 0.0);
        paint += mix(u_st1, u_st2, 0.5)
            * exp(-both * 60.0) * (IL_CHARGE * (0.4 + beat));
    } else if (mode < 2.5) {
        // CIRCLE GRID: aspect-corrected cell grid, round circles
        vec2 cellP = p * 6.0;
        vec2 cellId = floor(cellP);
        vec2 cellF = fract(cellP) - 0.5;
        float h = hash21(cellId + floor(t * 2.0));
        float bandIdx = mod(cellId.y, 5.0);
        float lvl = u_ch[int(bandIdx)];
        float cr = 0.22 + 0.30 * lvl + 0.10 * h;
        float d = length(cellF) - cr;
        float m = 1.0 - smoothstep(0.0, 0.02, d);
        float rim = exp(-abs(d) * 30.0) * 0.5;
        vec3 cc = mix(u_st1, u_st2, cellId.x / max(36.0, 1.0)
                      + h * 0.4);
        paint = max(paint, cc * max(m * (0.5 + lvl), rim * (0.3 + lvl)));
    } else {
        // CONCENTRIC: two overlapping ring stacks, offset centers,
        // radii climbing with band levels. The whole stack's base
        // radius also breathes with steady audio: sustained rms
        // expands the interior radius outward, quiet passages let it
        // contract back (smoothed on CPU so it swells and wilts).
        for (int side = 0; side < 2; side++) {
            vec2 cc = (side == 0) ? vec2(-0.22 * u_aspect, 0.06)
                                  : vec2( 0.22 * u_aspect, -0.06);
            for (int k = 0; k < 5; k++) {
                float lvl = u_ch[k];
                // JUICY breathing: four stacked motion layers per ring
                //  1. interior inflation (log-slide toward rim, env)
                //  2. per-ring band modulation x3 (instant, punchy)
                //  3. BEAT kick: each beat fires a pressure wave that
                //     expands outward through the stack (ring k lags
                //     by k*BRE_BEATLAG), like ripples on a pond
                //  4. wobble: slow organic radius distortion from the
                //     wave harmonics, so rings never sit perfectly
                //     still even in sustained tones
                float r0 = BRE_REST + 0.06 + 0.055 * float(k);
                float lr0 = log(max(r0, 1e-4));
                float lrim = log(BRE_RIM);
                float lr = mix(lr0, lrim, u_env * BRE_PUSH);
                float rk = exp(lr);

                // beat pressure wave rippling outward through rings
                float wavefront = u_beat * (1.0 - BRE_BEAT_DECAY
                                            * float(k));
                rk *= 1.0 + BRE_BEATKICK * wavefront;

                // instant band punch (x3 gain — was 0.3)
                rk *= 1.0 + 0.9 * lvl * BRE_PUNCH;

                // organic wobble from wave harmonics
                rk *= 1.0 + 0.06 * (sin(u_w1 + float(k) * 2.1)
                                    + 0.6 * sin(u_w2 - float(k) * 1.3));

                float d = abs(length(p - cc) - rk);
                float glow = exp(-d * 60.0) * (0.35 + 1.4 * lvl);
                vec3 cc3 = (side == 0) ? u_st1 : u_st2;
                paint = max(paint, cc3 * glow);
            }
        }
    }

    vec3 col = acc + bg + paint;
    col = col / (1.0 + 0.45 * max(max(col.r, col.g), col.b));
    frag = vec4(min(col, vec3(1.0)), 1.0);
}
"""


class BinaryStarScene(Scene):
    scene_id = "binary_star"
    display_name = "Binary Star"
    default_params = (1.0, 0.55, 0.5, 1.0)
    needs_feedback = True
    OPTS = OPTS
    ACTIONS = ACTIONS
    interactive = True
    FRAG_SRC = FRAG_SRC

    def __init__(self):
        super().__init__()
        self._wt = [0.0, 0.0, 0.0]
        self._ring = 0.0
        self._breathe = 0.0    # concentric interior radius (breathing)
        self._env = 0.0        # normalized 0..1 rms envelope feeding it
        # SPEAKERS v2 physics state
        self._sunx = SPK_REST      # half-separation (aspect units)
        self._sunv = 0.0           # separation velocity
        self._pressure = 0.0       # build-up meter 0..1
        self._boom = 0.0           # explosion flash 0..1
        self._last_beat_e = 0.0    # rising-edge detector for beats
        self._last_mode = -1

    def action_slot_label(self, slot):
        return "-"

    def update_cpu(self, app, vals, dt, now):
        try:
            bal = app.audio_balance
        except Exception:
            bal = 0.0
        try:
            rms = data_rms = app.last_rms
        except Exception:
            rms = 0.0
        try:
            flux = app.audio_flux
        except Exception:
            flux = 0.0
        spin = 0.2
        try:
            spin = 0.2 + app.mode_value(3)
        except Exception:
            pass
        # animate waveform harmonic phases (divider IS the sound)
        self._wt[0] += dt * (0.8 + 6.0 * rms) * spin
        self._wt[1] += dt * (1.3 + 9.0 * flux) * spin
        self._wt[2] += dt * (0.5 + 4.0 * bal * bal) * spin
        self._ring += dt * spin

        # ---- SPEAKERS v2 physics: mutual attraction vs beat ----
        try:
            mode_i = int(round(app.mode_value(0))) % 4
        except Exception:
            mode_i = 0
        if mode_i != self._last_mode:
            self._last_mode = mode_i
            if mode_i == 0:
                # entering SPEAKERS: reset the system to rest
                self._sunx = SPK_REST
                self._sunv = 0.0
                self._pressure = 0.0
                self._boom = 0.0
        if mode_i == 0:
            # beat energy charges pressure; decays steadily
            try:
                beat_e = max(0.0, min(1.5, float(getattr(
                    app, "last_beat", 0.0))))
            except Exception:
                beat_e = 0.0
            # beat energy charges pressure (per-event impulse);
            # pressure decays steadily, so only sustained strong
            # beating builds toward the explosion
            # per-beat charging: a beat pushes pressure up once
            # (rising edge, not every frame the beat value is high);
            # steady decay pulls it back so only sustained strong
            # beating builds toward the explosion
            if beat_e >= 0.25 and beat_e > self._last_beat_e:
                self._pressure += beat_e * SPK_CHARGE_UP
            self._last_beat_e = beat_e
            self._pressure -= SPK_CHARGE_DOWN * dt
            self._pressure = min(max(self._pressure, 0.0), 1.0)

            # physics integrate: attraction pulls separation toward
            # the min; beat impulses shove outward
            force = SPK_ATTRACT * (SPK_REST - self._sunx) * 2.0
            if beat_e > 0.25:
                self._sunv += SPK_BEAT_PUSH * beat_e
            self._sunv += force * dt
            self._sunv -= self._sunv * SPK_DAMP * dt
            self._sunx += self._sunv * dt
            # hard floor: suns can never overlap (L/R preserved)
            if self._sunx < SPK_SEP_MIN:
                self._sunx = SPK_SEP_MIN
                if self._sunv < 0.0:
                    self._sunv *= -0.35     # soft bounce apart
            # ceiling: keep them on screen
            if self._sunx > 0.48:
                self._sunx = 0.48
                if self._sunv > 0.0:
                    self._sunv *= -0.35
            # explosion: full pressure detonates, reset the system
            if self._pressure >= SPK_BOOM_AT:
                self._boom = 1.0
                self._sunv += SPK_BOOM_VKICK
                self._pressure = 0.0
            self._boom = max(0.0, self._boom
                             - SPK_BOOM_DECAY * dt)

        # CONCENTRIC breathing: a slow attack/release envelope on rms
        # (normalized 0..1). Steady audio pushes the interior radius
        # outward toward BREATHE_MAX; softening lets it contract back
        # to BREATHE_REST. Attack ~1.4 s tracks "steady" rather than
        # transients; slower release (~2.2 s) so softening reads as a
        # gentle wilt.
        if rms > self._env * BREATHE_HOLD:
            self._env += (rms - self._env) * min(dt / BREATHE_ATTAU, 1.0)
        else:
            self._env += (rms - self._env) * min(dt / BREATHE_RELTAU, 1.0)
        self._env = min(max(self._env, 0.0), 1.0)
        # u_breathe kept for compatibility with earlier uniform hookup
        # (unused by the multiplicative shader path, which scales from
        # u_env directly); u_env drives the breathing in the shader
        self._breathe = (BREATHE_REST * BREATHE_MULT
                         - BREATHE_REST) * self._env

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        app.ping.color_attachments[0].use(0)
        self._set(prog, "u_prev", 0)

        tsel = int(round(app.mode_value(5))) % 5      # Y trails
        self._set(prog, "u_decay", DECAYS[tsel])
        w, h = app.win.get_framebuffer_size()
        self._set(prog, "u_aspect", w / max(h, 1))

        duo = DUOTONES[int(round(app.mode_value(1))) % len(DUOTONES)]
        _, hA, hB, sat, val = duo
        self._set(prog, "u_bg1", _hsv(hA, sat, val * 0.55))
        self._set(prog, "u_bg2", _hsv(hB, sat, val * 0.55))
        self._set(prog, "u_st1", _hsv(hA, sat * 0.9, val))
        self._set(prog, "u_st2", _hsv(hB, sat * 0.9, val))

        def _geta(name):
            try:
                return float(getattr(app, name))
            except Exception:
                return 0.0
        self._set(prog, "u_bal", max(-1.0, min(1.0, _geta("audio_balance"))))
        self._set(prog, "u_cent", _geta("audio_centroid"))
        self._set(prog, "u_flux", _geta("audio_flux"))
        self._set(prog, "u_lrm", _geta("stereo_l"))
        self._set(prog, "u_rrm", _geta("stereo_r"))
        self._set(prog, "u_w1", self._wt[0])
        self._set(prog, "u_w2", self._wt[1])
        self._set(prog, "u_w3", self._wt[2])
        self._set(prog, "u_ring", self._ring)
        self._set(prog, "u_sunx", self._sunx)
        self._set(prog, "u_pull", self._pressure)
        self._set(prog, "u_boom", self._boom)
        self._set(prog, "u_breathe", self._breathe)
        self._set(prog, "u_env", self._env)
        # slot values passed as scalars — this moderngl build rejects
        # the array form of u_opt, so read them Python-side instead
        self._set(prog, "u_mode",
                  float(int(round(app.mode_value(0))) % 4))
        self._set(prog, "u_bgm",
                  float(int(round(app.mode_value(2))) % 6))
        self._set(prog, "u_spin", float(app.mode_value(3)))
        self._set(prog, "u_face",
                  float(int(round(app.mode_value(4))) % 4))
        try:
            self._set(prog, "u_ch", tuple(float(v) for v
                                          in app.channel_levels))
        except Exception:
            pass


def _hsv(h, s, v):
    """Match GLSL hsv() from COMMON_GLSL."""
    k = ((5.0, 3.0, 1.0)[0] + h * 6.0) % 6.0 if False else (h * 6.0) % 6.0
    import math
    kk = (math.floor(k + 3.0) % 6.0, math.floor(k + 1.0) % 6.0,
          math.floor(k - 1.0) % 6.0)
    # replicate shader: vec3 k = mod(vec3(5,3,1)+h*6, 6)
    import numpy as _np
    kv = _np.mod(_np.array([5.0, 3.0, 1.0]) + h * 6.0, 6.0)
    c = v - v * s * _np.clip(_np.minimum(kv, 4.0 - kv), 0.0, 1.0)
    return (float(c[0]), float(c[1]), float(c[2]))

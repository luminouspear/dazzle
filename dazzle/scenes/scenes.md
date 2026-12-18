# dazzle Scene Authoring Guide

Architecture, contracts, and conventions for creating and maintaining
dazzle visualizations. This is the successor to the original
`SCENES.md` ("scene creation rules") — updated for the auto-discovery
registry, the helper-builder style, and the `mode_scenes/` strategy.

---

## 1. File placement & registration

Scenes live in three places, distinguished by *generation and intent*:

| Location | What lives there | Imports |
|---|---|---|
| `dazzle/scenes/<id>.py` | Legacy generation scenes (not yet migrated) | `from .base import ...` |
| `dazzle/scenes/mode_scenes/<id>.py` | **New-generation builtins** — all new scenes go here | `from ..base import ...` |
| `user_plugins/<id>.py` | Drop-in plugins. Permanently: `blocks.py` and `strings.py`, kept as the two instructive reference scenes | `from dazzle.scenes.base import ...` (absolute — they live outside the package) |

Registration is **fully automatic** — do NOT edit `__init__.py`:

- `__init__.py` scans the `dazzle/scenes` package (top-level modules,
  the legacy generation), the `mode_scenes` subpackage, and
  `user_plugins/` (plus macOS `~/Library/Application Support/dazzle/user_plugins/`),
  importing every module and registering any `Scene` subclass with a
  `scene_id`. Duplicate ids: first definition wins, warning printed.
- Every scene passes `Scene.validate()` at registration; contract
  violations print a loud `!! SCENE MODE CONTRACT WARNING` naming the
  scene and the fix (typically: "declare OPTS via scenes.base.standard_opts").
- Modules that fail to import (bad syntax, missing dep) are skipped
  with a warning — one broken scene cannot stop the app.

To add a new scene:

1. Create `dazzle/scenes/mode_scenes/<id>.py` in the helper style (§2).
2. Append one entry to `BUILTINS` in `constants.py` — **append only,
   never insert or reorder**: JSON filenames are derived from list
   position (`builtin_filename(i, vis)` → `builtinNN_<stem>.json`) and
   renumbering existing entries would collide with users' saved files.
   Use an explicit `"stem"` if you want a stable snake_case filename.
3. Done. A builtinNN JSON is seeded on next launch; per-scene QWERTY
   state persists in `scene_settings.json` keyed by scene name.

Plugin authors (outside the repo): step 1 in `user_plugins/` with
absolute imports; a `user_<scene_id>.json` is auto-created. No
`BUILTINS` entry, obviously.

Legacy migration: converting an old top-level scene to the helper
style is done one at a time, opportunistically — see §11, the
conversion guide. The registry scans both locations indefinitely, so
there is no deadline.

## 2. Mode contract (QWERTY) — helper style

The app owns six MODE SLOTS mapped to keys Q W E R T Y with FIXED
semantics:

- **Q = MODE** — the scene's primary structural variation
- **W = COLOR** — palette/hue family cycling (W also recolors)
- **E = BACKGROUND** — background treatment selection
- **R = RESPONSIVENESS** — audio reactivity strength
- **T, Y = CONTEXTUAL** — free slots, scene-defined (may be omitted)

Declare `OPTS` with the builders from `base` — never hand-write the
list (the old hand-written dict lists and the `OPTS = OPTS` class-body
alias are the deprecated pattern, kept only in unmigrated legacy
scenes):

```python
from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, COLOR, BACKGROUND,
                    RESPONSIVENESS, contextual)

OPTS = standard_opts(
    MODE("TWIST", ["GENTLE", "FLOW", "COIL", "VORTEX"],
         [0.0, 0.4, 1.0, 2.0]),
    extra4=contextual("EDGE", ["DIM", "LINE", "HOT", "NEON"],
                      [0.2, 0.6, 1.2, 2.0]),
    extra5=contextual("TREBLE", ["OFF", "LIFT", "SHINE", "GLINT"],
                      [0.0, 0.4, 0.8, 1.4]),
)
```

- `standard_opts(mode, extra4, extra5, color, background, response)`
  assembles the slot list in contract order; omitted slots become
  single-value placeholders.
- Tunable options: `contextual(..., tunable=True, lo=0.0, hi=2.0,
  step=0.05)` — arrow keys fine-tune the last-selected option when
  tunable; LEFT/RIGHT (or SHIFT+letter backwards) cycle indices.
- Every frame the effective float of slot k arrives in the shader as
  `u_opt[k]` (padded to 8). Scene-side Python state (e.g. re-rolled
  palettes) reacts in the class methods.
- Per-slot indices persist per scene in `scene_settings.json`.
- Document each option's meaning in the scene file's header comment
  (see `user_plugins/blocks.py` for the canonical header format:
  CONTROLS block listing each slot's labels).
- **Actions** (keys that perform an action instead of cycling) use
  pyglet key symbols in an `ACTIONS` dict with `action_<name>(self,
  app)` handlers — typical: `ACTIONS = {K.W: "action_recolor"}`.
  `input.py` checks ACTIONS before MODE_KEYS.

## 3. Audio data contract

- Scene rendering receives data from `app.tap.poll()` unconditionally —
  **no idle synthesis anywhere, ever**. Silence renders as flat zero
  energy. `audio_on` flags are forbidden.
- With `INTERACT_UNIFORMS` the shader receives directly: `u_ch[5]`
  (the five frequency groups, pre-normalized, pre-smoothed), `u_rms`,
  `u_beat`, `u_s[4]`, `u_opt[8]`, `u_time`, `u_res`; fragment input
  `v_uv`.
- **Tempo (BPM)** — `data["bpm"]` / `app.audio_bpm`: beats-per-minute
  estimate from the beat detector's onsets (median inter-beat interval,
  octave-folded). `0.0` until ~4 clean beats arrive and after ~3 s of
  silence — scenes must treat 0 as "unknown", never as slow tempo.
  Access in `update_cpu` via `getattr(app, "audio_bpm", 0.0)`. Range:
  ~57..273 BPM. Use it for pacing/tempo-synced motion; per-hit
  reactivity still belongs to `vals` and `u_beat`.
- **Band 0 (group 0) is bass. The bottom element in EVERY visualization
  maps to the bass.** Report it as a bug when it doesn't move.
- Elements ordered bottom→top map low→high frequency. Every band must
  actually move on real content.
- GLSL cannot index uniform arrays dynamically — use ternary chains
  for band selection (see `strings.py`).

## 4. Shader conventions

- Shared GLSL comes from `base`: `COMMON_GLSL`, `INTERACT_UNIFORMS`.
- **`fbm()` takes a `vec3`** — pass 2D coords as `fbm(vec3(x, y, 0.0))`.
  `hash11`/`hash21` exist; use them, don't redefine.
- Compile errors surface as moderngl `GLSL Compiler failed` with line
  numbers pointing into the fragment source.
- Clamp final output: `frag = vec4(clamp(col, vec3(0.0), vec3(0.90)), 1.0);`
  Nothing may ever clip to pure white.

## 5. Anti-clipping & tone mapping (REQUIRED)

Overlapping/bright elements must never blow out into white blocks:

- **Soft shoulder** on large additive terms: `col += at / (1.0 + at);`
  (compute into a temp first). Apply to auras, glows, stacked layers;
  thin core lines may stay additive.
- **Alpha-composite** overlapping fills: `col = mix(col, fillColor, alpha)`
  so colors combine rather than saturate.
- **Clamp spatial extents** so effects stay in their lane
  (e.g. `prof = min(prof, slot * 0.85)`).
- A final global soft shoulder is allowed: `col = col / (1.0 + 0.38 * maxchannel)`.
- Prefer continuous-space rendering over grid-confined windows
  (grid windows cause blocky artifacts).

## 6. Motion & responsiveness feel

- **Continuous motion** for vortex/tunnel effects — never start-stop.
- Displacement amplitude driven purely by live band level; avoid
  phase-driven "twitch".
- Frequency shown via shape complexity + speed: low bands slow and
  rolling, high bands fast and intricate.
- Effects that should die in silence may idle; everything else keeps
  moving gently (default preference: continuous animation — a scene
  must never be fully static).
- Backgrounds/backdrops must **pulse with the main beat**
  (`pow(beat, 1.5)` envelope), not just track steady energy.
- Snares live in band 3 (~1–4 kHz); react to rise-fast signals.
- Dynamic-range discipline: shape and scale levels so audio
  differences stay visible and never saturate to flat (see
  `blocks.py` header — one of the four techniques it teaches).

## 7. Color & palette rules

- W (or an action) cycles palette/aesthetic families, re-rolling a
  fresh random seed per press so two presses in the same family give
  different picks.
- Spawned colors should be guaranteed different from colors already
  on screen.
- Bright and vibrant by default — dim/dark renders are failures.
- Hue-shift driven by loudness is a standard use of the T slot.

## 8. No magic numbers (REQUIRED)

All tunable values are **named constants at the top of the file**,
grouped under headed sections, each with a comment stating what the
knob does and which way to turn it:

```python
# ---- Q TWIST: twist strength presets ----
TWIST_PRESETS = [0.0, 0.4, 1.0, 2.0]   # GENTLE/FLOW/COIL/VORTEX
```

Applies to shaders too: hoist boost arrays, thickness scalars,
thresholds into Python constants before use.

## 9. Persistence & platform

- Per-scene QWERTY state persists in `scene_settings.json`; parsing
  must tolerate invalid entries by falling back to defaults — never
  crash at startup.
- Platform agnostic: no OS-exclusive features; OS-specific bits go
  behind shims. Efficiency first — hold dazzle to the
  classic-Winamp standard of high framerates on modest hardware.
- Flash-safe by design: brightness ceilings and capped beat responses
  are part of the contract, not suggestions (§4–§5).

## 10. Legacy scene conversion guide (mode migration)

**Whenever you touch an old builtin scene — a bug fix, a visual
tweak, anything that reopens the file — convert it in the same pass.**
Touch it = migrate it. Don't fix-and-leave.

A conversion is this checklist, in order:

1. **Move the file**: `git mv dazzle/scenes/<id>.py
   dazzle/scenes/mode_scenes/<id>.py`. Registration is automatic (§1).
2. **Fix imports**: `from .base import ...` → `from ..base import ...`.
   Add the helper names you'll need: `standard_opts, MODE, COLOR,
   BACKGROUND, RESPONSIVENESS, contextual`.
3. **Convert OPTS to builders**: replace the hand-written `OPTS`
   dict list AND delete the `OPTS = OPTS` class-body alias (the
   class body can just reference the module-level `OPTS`, or better,
   build it inline in the class with the helpers). Map the old slots
   onto the fixed semantics: primary structural variation → `MODE(...)`,
   palette cycling → `COLOR(...)` or W-action, backdrop →
   `BACKGROUND(...)`, audio strength → `RESPONSIVENESS(...)`, free
   slots → `contextual(...)`. Preserve the old labels/values so
   user-persisted slot indices keep landing on the same looks.
4. **Keep `scene_id` identical.** `scene_settings.json` keys persist
   by scene name, and the `builtinNN_<stem>.json` reference in
   `BUILTINS` must keep resolving. Renaming a scene id orphans user
   configs — don't.
5. **Remove lingering dependencies in OTHER files.** This is the step
   most often missed. Old-generation scenes have hooks scattered
   outside their module; grep for the scene_id and for the module
   name across the repo and clean up what you find. Known patterns:
   - `dazzle/constants.py` — legacy `SCENES` table entries, special
     case lists, per-scene constants or defaults that should live in
     the scene module.
   - `dazzle/shaders.py` — the legacy `SCENES` shader registry
     (numeric-id JSONs route through it via the legacy fallback in
     `app.py`); a converted scene must not depend on it.
   - `dazzle/app.py` / `dazzle/input.py` — special-case key
     handling, per-scene branches, "if scene == ..." conditionals.
   - `dazzle/scenes/__init__.py` — any hand registration (shouldn't
     exist anymore; if the scene still needs one, the conversion is
     incomplete).
   After the move, the repo should have ZERO references to the scene
   outside `mode_scenes/<id>.py` and its `BUILTINS` entry.
6. **Run the contract check**: launch and confirm no
   `!! SCENE MODE CONTRACT WARNING`, then exercise every QWERTY slot
   plus any ACTIONS on the converted scene.
7. **Header comment**: rewrite the CONTROLS block in the
   `blocks.py` header format (§2).

Validation after converting: the scene renders at defaults with no
warnings, cycles all slots, persists slot changes across restart, and
`grep -rn "<scene_id>" dazzle/` shows only `mode_scenes/<id>.py` and
`constants.py`'s `BUILTINS` entry.

## 11. Reference material

- `user_plugins/blocks.py` — canonical minimal scene: mode contract,
  EQ mapping, dynamic-range discipline, idle-life. Read this first.
- `user_plugins/strings.py` — band-spread lookup (ternary chain),
  analytic standing-wave displacement, chromatic twang, beat envelopes.
- `dazzle/scenes/mode_scenes/` — new-generation builtins; copy a small
  one as a starting skeleton.
- `dazzle/scenes/base.py` — the contract source of truth: `Scene`,
  `validate()`, the builders, `COMMON_GLSL`, `INTERACT_UNIFORMS`.

---

## 12. HUD QWERTY line — layout spec (NORMATIVE)

This is the exact rendering contract for the QWERTY row of the HUD
(built by `Overlays._hud_mode_lines` / `_mode_pair_*` in
`dazzle/overlays.py`). Any code change that affects this line must
conform to this spec.

### Line format

Selected slot (bolded, shows value counter):

    (X/Y) (Q) NAME [ PROPERTY ]

Unselected slots:

    (W) [ PROPERTY ]

Slots are separated by exactly ONE TAB, emulated as 4 SPACES (pyglet
layouts have no tab-stop machinery, so a literal tab character must
NOT be used). Single spaces only inside a pair:

- one space between the counter and the letter parenthetical,
- one space between the parenthetical and NAME (selected) / bracket
  (unselected),
- single spaces inside `[ PROPERTY ]` brackets: `[ ` and ` ]`.

Full example — slot Q selected of 4 values, slot W unselected:

    (2/4) (Q) TWIST [ COIL ]    (W) [ NEON ]

### Style & semantics

- The SELECTED slot's pair text is BOLD; unselected pairs are regular
  weight. Bold is applied per character range (FormattedDocument /
  `set_style` path), never as a whole-line or whole-HUD style change.
- Only the selected pair shows the `(X/Y)` value counter, the NAME,
  and bolding. Unselected pairs never show a counter or NAME.
- Locked slots keep the `*` prefix on their letter (e.g. `*Q`) in
  both selected and unselected pairs.
- When a full row exceeds the HUD wrap width, wrapping breaks ONLY
  between pairs (never inside `[ PROPERTY ]` or a counter), exactly
  as the existing console-style wrapping does; the tab gap is
  dropped at a break, and continuation lines start with a pair.

### Key semantics (do not change)

- UP / DOWN adjust the VALUE of the selected slot (fine-tune when
  tunable, else cycle).
- LEFT / RIGHT move the slot selection.
- Letter keys Q W E R T Y jump-select/cycle their slot (existing
  behaviour).

### Revision-pass rule (MANDATORY)

During any revision or cleanup pass over scenes or HUD code:

- If a slot's selection/adjustment keys are not wired per the
  semantics above, FIX the wiring to match this spec.
- If the rendered layout of the QWERTY line deviates from the format
  in this section (wrong separators, counters on unselected pairs,
  missing bold, literal tabs, spacing drift), FIX the layout to
  match this spec.

### Empty-slot repair rule (MANDATORY)

When a scene check or evaluation finds a QWERTY slot whose property
brackets render EMPTY — the placeholder `[ - ]` (an action-only
placeholder dict, or a label of "-" with no hook) — that is a DEFECT,
not a feature: every mapped key must show a readable PROPERTY name
and value. Repair it by giving the slot a real single- or
multi-value option (name + labels + values, e.g. W COLOR with the
scene's palette list) or, for genuine action keys, an
`action_slot_label` hook that returns a descriptive live label (e.g.
"PRESS=W" for a one-shot action). This applies to ANY slot
(Q/W/E/R/T/Y), not just W. Do not finish a scene review while any
slot still renders `[ - ]`.

### COLOR-slot richness rule (MANDATORY)

The W COLOR slot must NEVER be a single-option slot. Contract
minimum for every scene:

- W COLOR offers **at least 4 palette options**, 4-5 preferred.
- Exactly one of them is **RANDOM** (or equivalent, e.g. "CYCLE"):
  a live/rolling palette that reshuffles or continuously rotates
  hue, so the user can set-and-forget color variety without
  pressing W again.
- The other options are named, intentional palette anchors
  (e.g. EMBER / OCEAN / NEON / VIOLET / GOLD).
- If W is also an ACTION key, the action operates WITHIN the
  selected palette (shuffle inside the family), never by jumping
  outside it to an unlabeled mode.
- Any scene found with a single-value COLOR slot during a
  revision pass must be repaired to meet this contract — convert
  single-value action placeholders into a full palette list plus
  (if W is an action) a family-scoped shuffle.

Note: rendering is implemented with a 4-space tab emulation; if a
future pyglet version gains real tab-stop support, the emulator may
be replaced, but the on-screen appearance must remain one tab-stop
gap per pair separation.

---

## 13. Scene-parameter contract: speed / hue / complexity / glow (MANDATORY)

Every scene receives four persistent, user-editable parameters that
arrive in the shader as `u_s[4]` (declared in `INTERACT_UNIFORMS`):

| Index | Name | Meaning |
|---|---|---|
| `u_s[0]` | **speed** | animation clock scaling; 1.0 = scene's authored tempo |
| `u_s[1]` | **hue** | global palette rotation/offset; 0.0 = authored palette |
| `u_s[2]` | **complexity** | structural density: element count, detail level, subdivision |
| `u_s[3]` | **glow** | luminance/emission scaling; 1.0 = authored calibration |

These are wired per stem in `constants.json` (`"params": {...}`) and
packed into `u_s` by `app.py` / `scenes/base.py` — they persist with
the scene like QWERTY state.

**Rules:**

1. **Every scene MUST consume all four values.** A scene whose shader
   never reads `u_s[...]` is incomplete: the user's stem-specific
   tuning silently does nothing. Check with
   `python3 tools/scene_preflight.py <name>` plus a grep for `u_s[`.
2. **1.0 (and 0.0 for hue) must be the neutral default.** Wiring is
   written so the authored look is unchanged at the default values —
   e.g. speed multiplies the clock directly
   (`t = u_time * clamp(u_s[0], 0.1, 3.0)`), glow multiplies master
   gain (`col *= GAIN * clamp(u_s[3], 0.3, 2.0)`).
3. **Complexity must be structural, not cosmetic.** Good uses: particle
   counts, grid resolution, terrace/stripe density, layer counts,
   subdivision depth. Do not map complexity to brightness or speed —
   those slots exist.
4. **Revision passes must re-balance.** Whenever a scene is revised,
   verify the four params still produce a sensible range of looks
   (slow→fast, palette rotations, sparse→dense, dim→bright) and that
   the extremes remain within the anti-clipping and flash-safe rules
   (§4–§6). Adding new tuning surfaces (QWERTY slots, spawn systems,
   sparkle tiers) means deciding how each interacts with `u_s` in the
   same pass — e.g. R-responsiveness multipliers may scale with
   `u_s[3]` glow, or fill/spawn rates with `u_s[0]` speed.
5. **Reference implementation:** `mode_scenes/bigbismuth.py` — speed
   scales the animation clock, hue offsets every film/palette ramp,
   glow scales master output, and responsiveness-coupled effects are
   balanced against these values.

The pre-flight checker (`tools/scene_preflight.py`) validates shader
integrity but does not enforce `u_s` usage (yet); treat a missing
`u_s` read in any scene as a defect to fix on contact.

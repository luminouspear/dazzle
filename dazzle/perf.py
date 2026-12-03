# dazzle/perf.py
# Performance tiers: quality profiles tuned per device class, with an
# AUTO mode that detects the hardware at startup and picks a profile
# silently. Modes:
#   auto   — profile chosen at startup from GL_RENDERER heuristics
#   manual — the user picked a profile in settings; expose quality
#
# PROFILES (name -> knobs):
#   high   scale 1.0   u_q 1.0   fps cap None (vsync/user setting)
#   medium scale 0.66  u_q 0.66  fps cap 60
#   low    scale 0.5   u_q 0.4   fps cap 30
#
# Knob meanings:
#   scale   — internal render resolution multiplier. The ping/pong
#             feedback FBOs render at scale x framebuffer size and the
#             present blit upscales. Fragment cost drops roughly with
#             the square of the scale.
#   u_q     — quality hint uniform every scene receives (scenes.base
#             binds it as u_q). Scenes scale iteration counts / noise
#             octaves with it; scenes that ignore it still benefit
#             from the resolution scale alone.
#   fps_cap — presentation cap override. None means "no override"
#             (high tier uses the existing vsync/fps_cap settings).
#   hud_hz  — HUD text rebuild rate (the offscreen HUD texture rebuild
#             is real per-frame work on weak GPUs).
#
# Settings keys:
#   perf_mode     "auto" | "manual"        (default auto)
#   perf_quality  effective tier name, persisted for HUD display and
#                 the manual picker's initial position.

SETTINGS_KEY_MODE = "perf_mode"
SETTINGS_KEY_QUALITY = "perf_quality"

PROFILES = {
    "high":   {"scale": 1.0,  "u_q": 1.0,  "fps_cap": None, "hud_hz": 20.0},
    "medium": {"scale": 0.66, "u_q": 0.66, "fps_cap": 60,  "hud_hz": 20.0},
    "low":    {"scale": 0.5,  "u_q": 0.4,  "fps_cap": 30,  "hud_hz": 10.0},
}
TIER_ORDER = ("low", "medium", "high")


def _detect_tier(ctx):
    """Heuristic hardware class from the GL renderer string. Silent;
    defaults to medium when unrecognized."""
    try:
        r = (ctx.info.get("GL_RENDERER") or "").lower()
    except Exception:
        r = ""
    if not r:
        return "medium"
    if "llvmpipe" in r or "swiftshader" in r or "software" in r:
        return "low"
    if "intel" in r:
        # Intel iGPUs: HD/UHD/Iris are the weak ones; Arc is discrete
        if "arc" in r:
            return "high"
        return "low"
    if "nvidia" in r or "geforce" in r or "quadro" in r:
        return "high"
    if "radeon" in r or "amd" in r or "advanced micro" in r:
        return "high"
    return "medium"


class PerfManager:
    """Owns the effective quality profile and applies it to the app."""

    def __init__(self, app):
        self.app = app
        mode = app.settings.get(SETTINGS_KEY_MODE, "auto")
        self.mode = mode if mode in ("auto", "manual") else "auto"
        if self.mode == "manual":
            stored = app.settings.get(SETTINGS_KEY_QUALITY)
            tier = stored if stored in PROFILES else "medium"
        else:
            tier = _detect_tier(app.ctx)
        self.quality = tier
        self.profile = PROFILES[tier]
        # persist the effective tier (HUD/menu display + first manual
        # picker position starts where auto landed)
        app.settings[SETTINGS_KEY_QUALITY] = self.quality
        self.apply()

    # ---- API -------------------------------------------------------
    @property
    def fps_cap(self):
        """Cap override for apply_fps_limit (None = no override)."""
        return self.profile.get("fps_cap")

    @property
    def u_q(self):
        return self.profile.get("u_q", 1.0)

    def render_size(self, w, h):
        """Internal ping/pong FBO size for this tier."""
        s = self.profile.get("scale", 1.0)
        return max(1, int(round(w * s))), max(1, int(round(h * s)))

    def set_mode(self, mode):
        """auto | manual. Auto re-detects hardware immediately."""
        if mode not in ("auto", "manual"):
            return
        self.mode = mode
        app = self.app
        app.settings[SETTINGS_KEY_MODE] = mode
        if mode == "auto":
            self.set_quality(_detect_tier(app.ctx))
        else:
            # manual keeps the currently-effective tier as the starting
            # point; the menu quality control changes it explicitly
            self.apply()
        app.persist_state()

    def set_quality(self, tier):
        """Explicit tier selection (manual mode's quality control)."""
        if tier not in PROFILES:
            return
        self.quality = tier
        self.profile = PROFILES[tier]
        app = self.app
        app.settings[SETTINGS_KEY_QUALITY] = tier
        if self.mode == "manual":
            app.persist_state()
        self.apply()
        try:
            app.preset_toast("PERF: %s" % tier.upper())
        except Exception:
            pass

    def cycle_quality(self, direction=1):
        i = TIER_ORDER.index(self.quality)
        self.set_quality(TIER_ORDER[(i + direction) % len(TIER_ORDER)])

    # ---- application of the profile -------------------------------
    def apply(self):
        """Push the profile onto the live app. Cheap; safe to call
        repeatedly (tier switches, settings reload)."""
        app = self.app
        try:
            # HUD rebuild rate: instance attr shadows the class default
            app.overlays._HUD_REBUILD_INTERVAL = \
                1.0 / max(1.0, self.profile.get("hud_hz", 20.0))
        except Exception:
            pass
        try:
            app.apply_fps_limit()   # reads self.perf.fps_cap
        except Exception:
            pass

    def hud_summary(self):
        """One-line summary for the HUD/menu."""
        return "%s/%s" % (self.mode.upper(), self.quality.upper())

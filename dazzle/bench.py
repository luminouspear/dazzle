# dazzle/bench.py
# Scene benchmark mode: launched with --bench on main.py (or the
# DAZZLE_BENCH environment variable). Opens the app fullscreen,
# cycles every visualization in the library for a fixed dwell per
# scene (default 15 s, DAZZLE_BENCH_TIME to override), and writes a
# JSON report ranking scenes by measured load so fixes can be
# prioritized.
#
# Method per scene:
#   1. load_index() switches scenes through the normal pipeline
#      (same path the number keys use), which also perf_reset()s.
#   2. WARMUP_S of frames are discarded (shader compile already
#      happened in run()'s warmup; this covers FBO swaps, GC from the
#      scene switch, and per-scene state settling).
#   3. MEASURE window: every render() call records its dt. At the end
#      the app's own per-stage EMA perf stats (cpu_sim / bind / draw /
#      filter / blit) and frame spike counts are snapshotted — the
#      same numbers the ';' perf HUD shows, so bench output and HUD
#      readings stay comparable.
#
# Fairness controls:
#   - fps is UNLOCKED during the bench (settings fps_unlocked=True +
#      apply_fps_limit()); the user's value is restored on exit.
#   - the auto-randomizer is disarmed so it cannot switch scenes
#      mid-dwell; the user's mode is restored on exit.
#   - audio is whatever the machine has — the tap contract delivers
#      flat zeros in silence, so quiet-room numbers are the calm-idle
#      lower bound. Play music during a bench run for reactive-load
#      numbers; the report records which.
#
# Report: bench_report.json in the working directory + a console
# ranking. Frame budget reference: 16.67 ms (60 fps).

import json
import os
import random
import time

# hooks into app.py / windowing pulled lazily to avoid import cycles

# seed for the deterministic variation schedule (BENCH_VAR_SEED env
# overrides): every bench run walks the SAME randomized states, so
# runs are comparable and the report's variation_plan documents what
# was sampled.
BENCH_VAR_SEED = int(os.environ.get("BENCH_VAR_SEED", 20261207))

WARMUP_S = 2.0            # discarded settle time after each switch
FS_GRACE_S = 0.8          # wait before forcing fullscreen
REPORT_NAME = "bench_report.json"
FRAME_BUDGET_MS = 16.67   # 60 fps reference

# ---- variation schedule (2 s deterministic steps) ----------------
# Shader modes (QWERTY slots), the global post-filter, the HUD and
# the clock all change the render cost. Bounding only around default
# settings would misrank scenes that are cheap at defaults but heavy
# in a mode (parametric TRACE vs SPIRO are different workloads). So
# during each MEASURE phase the bench walks a fixed schedule: every
# VAR_PERIOD_S it advances to the next slot in a precomputed
# variation plan (deterministic, replayable, recorded in the report
# so numbers are interpretable later). Two scenes are compared under
# identical schedules, and every scene samples heavy + cheap states.
VAR_PERIOD_S = 2.0

# per-mode-step fraction of slots to advance (all slots every step
# would spike every scene simultaneously; staggering spreads the
# transitions). Each step advances ONE slot index (round-robin) and
# re-rolls the filter/HUD/clock schedule.
_STAGGER_SLOTS = False


def _percentile(sorted_vals, frac):
    """Nearest-rank percentile on an ascending-sorted list."""
    if not sorted_vals:
        return 0.0
    k = min(len(sorted_vals) - 1,
            max(0, int(round(frac * (len(sorted_vals) - 1)))))
    return sorted_vals[k]


class BenchRunner:
    """Drives the scene sweep. One step() call per rendered frame."""

    # phases
    P_FS = 0                 # waiting for fullscreen to settle
    P_WARMUP = 1             # settling after a scene switch
    P_MEASURE = 2            # recording frames
    P_DONE = 3

    def __init__(self, app, per_scene=15.0):
        self.app = app
        self.per_scene = per_scene
        self.t0 = time.perf_counter()
        self.phase = self.P_FS
        self.phase_t0 = self.t0
        self.index = -1          # library index currently loaded
        self.entries = []        # filled by _plan()
        self.results = []
        self.cur = None          # in-flight measurement record
        self.frames = []         # dt samples for the current scene
        self.fs_forced = False
        self.quit_requested = False

        # variation plan state
        self.var_steps = []      # [{slot_values, filter, hud, clock}]
        self.var_pos = 0

        # mode-test state (one slot cycled through all values)
        self.mode_test = mode_test()   # (slot_index, letter) or None
        self.sub_values = []           # values for the tested slot
        self.sub_value_pos = -1        # which value we're dwelling on

        # framerate target for the sweep (session-only; the user's
        # fps_cap/fps_unlocked settings are never modified). None =
        # unlocked (raw maximum, the default for honest comparisons).
        self.fps_target = bench_fps_target()
        # keep the ORIGINAL target for the report (fps_target is
        # cleared in _finish before the re-apply)
        self._orig_fps_target = self.fps_target
        if self.fps_target is not None:
            print("[bench] fps target: %d (session-only; user "
                  "settings untouched)" % self.fps_target, flush=True)

        # fairness controls: remember + override
        self._saved_unlocked = app.settings.get("fps_unlocked", False)
        if self.fps_target is not None:
            # capped target: disable the unlocked flag (session copy
            # of settings only — persisted copies are blocked by the
            # _restore below and bench never calls save with this on)
            app.settings["fps_unlocked"] = False
        else:
            app.settings["fps_unlocked"] = True
        try:
            app.apply_fps_limit()
        except Exception as e:
            print("[bench] fps config failed: %r" % (e,), flush=True)
        self._saved_auto = getattr(app, "auto_mode", "off")
        try:
            app.auto_mode = "off"
            app._disarm_auto()
        except Exception:
            pass
        # remember user overlay state; bench owns it during the sweep
        self._saved_hud = bool(app.show_hud)
        self._saved_clock = self._clock_visible(app)
        self._saved_filter = app.filter_index

        self._plan()
        print("[bench] %d visualization(s), %.1fs dwell each "
              "(+%.1fs warmup). fps unlocked, auto-randomizer off."
              % (len(self.entries), self.per_scene, WARMUP_S),
              flush=True)
        if self.mode_test:
            slot, letter = self.mode_test
            print("[bench] MODE TEST: cycling slot %s through every "
                  "value, one dwell each" % letter, flush=True)

    # ---------------- planning ----------------
    def _plan(self):
        app = self.app
        names = app.lib.names()
        pick = _scene_pick(len(names))
        for i, nm in enumerate(names):
            if pick is None or i in pick:
                self.entries.append({"index": i, "lib_name": nm})

    # ---------------- variation schedule ----------------
    @staticmethod
    def _clock_visible(app):
        """Clock visibility without touching its saved config."""
        try:
            from .clock import get_cfg
            return bool(get_cfg(app).get("visible", False))
        except Exception:
            return False

    @staticmethod
    def _set_clock_visible(app, on):
        """Set clock visibility WITHOUT persisting a toast/config to
        the user's settings (direct cfg write, save skipped)."""
        try:
            from .clock import get_cfg
            get_cfg(app)["visible"] = bool(on)
        except Exception:
            pass

    def _build_var_plan(self):
        """Deterministic variation plan for ONE measure window: a list
        of (mode_slot_snapshot, filter, hud, clock) states stepped
        every VAR_PERIOD_S.

        Step count matches the dwell: floor(per_scene / VAR_PERIOD_S)
        randomized states after a baseline step. Slot values are drawn
        uniformly with a SEEDED RNG (BENCH_VAR_SEED) so every run of
        the bench walks the same schedule — replayable and recorded in
        the report. Random coverage beats a sequential walk here
        because slot-count x value-count can exceed the dwell (a
        6-slot scene would need >30 s to walk linearly); random draws
        sample heavy AND cheap states within any dwell.
        Filter: round-robins the global filter list per step.
        HUD/clock: alternate on/off on successive steps."""
        app = self.app
        rng = random.Random(BENCH_VAR_SEED)
        n_steps = max(1, int(self.per_scene / VAR_PERIOD_S))
        try:
            opts = app._opts()
        except Exception:
            opts = []
        slot_max = [max(1, len(o.get("values", [0])) - 1)
                    for o in opts] if opts else []
        # locked slots (CTRL+QWERTY): freeze the plan at the live value
        locks = getattr(app, "mode_locks", []) or []
        frozen = {}
        for li, lk in enumerate(locks):
            if lk and li < len(slot_max):
                frozen[li] = (app.modes[li] if li < len(app.modes) else 0)
        # mode-test: the tested slot is PINNED to the value under
        # measurement for the whole window (overrides CTRL-locks —
        # pinning IS the test). Other slots stay on the random walk.
        mt_slot = None
        if self.mode_test and self.sub_value_pos >= 0:
            mt_slot = self.mode_test[0]
            # OPTS values are FLOATS (0.0, 1.0, ...) but app.modes
            # stores integer INDEXES — never assign the value itself
            frozen[mt_slot] = min(
                int(round(self.sub_values[self.sub_value_pos])),
                len(opts[mt_slot].get("values", [0.0])) - 1
                if mt_slot < len(opts) else 0)
        n_filters = len(app.filters.FILTERS)
        filt0 = self._saved_filter
        plan = [{"slots": [0] * len(slot_max),
                 "filter": filt0,
                 "hud": True, "clock": False}]
        if mt_slot is not None:
            plan[0]["slots"][mt_slot] = frozen[mt_slot]
        for k in range(1, n_steps + 1):
            slots = [frozen[i] if i in frozen
                     else rng.randint(0, m) for i, m in enumerate(slot_max)]
            plan.append({"slots": slots,
                         "filter": (filt0 + k) % n_filters,
                         "hud": (k % 2 == 0), "clock": (k % 2 == 1)})
        return plan

    def _apply_var_step(self, step):
        app = self.app
        try:
            opts = app._opts()
            for si, mi in enumerate(step["slots"]):
                if si < len(opts) and si < len(app.modes):
                    locks = getattr(app, "mode_locks", []) or []
                    if si < len(locks) and locks[si]:
                        continue    # locked: keep the live value
                    mi_clamped = min(mi, len(opts[si]["values"]) - 1)
                    app.modes[si] = mi_clamped
                    app.overrides[si] = None
            app.filter_index = step["filter"]
            app.show_hud = step["hud"]
            self._set_clock_visible(app, step["clock"])
        except Exception as e:
            print("[bench] variation step failed: %r" % (e,), flush=True)

    def _restore_overlays(self):
        app = self.app
        try:
            app.show_hud = self._saved_hud
            self._set_clock_visible(app, self._saved_clock)
            app.filter_index = self._saved_filter
            app.settings["filter"] = self._saved_filter
        except Exception:
            pass

    # ---------------- lifecycle ----------------
    def step(self, dt):
        """Called at the top of every App.render()."""
        if self.phase == self.P_DONE:
            return
        now = time.perf_counter()

        if self.phase == self.P_FS:
            if not self.fs_forced and now - self.t0 >= FS_GRACE_S:
                self.fs_forced = True
                from .windowing import fullscreen_on_current
                try:
                    fullscreen_on_current(self.app)
                except Exception as e:
                    print("[bench] fullscreen failed (%r) — continuing "
                          "windowed" % (e,), flush=True)
                # pacing must reflect post-fullscreen geometry:
                # fullscreen_on_current re-applies it internally, but
                # re-issue here in case it short-circuited (win32 entry
                # unavailable, exception, fallback path).
                try:
                    self.app.apply_fps_limit()
                except Exception:
                    pass
            if now - self.t0 >= FS_GRACE_S + 1.5:
                self._begin_scene(0)
            return

        if self.phase == self.P_WARMUP:
            if now - self.phase_t0 >= WARMUP_S:
                self._begin_measure()
            return

        if self.phase == self.P_MEASURE:
            self.frames.append(dt)
            # 2 s deterministic variation stepping (modes/filter/HUD/
            # clock). Runs BEFORE the scene switch check so the last
            # step of the window still lands inside the dwell.
            if now >= self.var_next:
                self.var_pos += 1
                if self.var_pos < len(self.var_plan):
                    self._apply_var_step(self.var_plan[self.var_pos])
                self.var_next += VAR_PERIOD_S
            if now - self.phase_t0 >= self.per_scene:
                self._finish_scene()
                if self._has_next_sub_value():
                    self._advance_sub_value()
                    return
                nxt = self.index + 1
                if nxt >= len(self.entries):
                    self._finish()
                else:
                    self._begin_scene(nxt)
            return

    # ---------------- scene switching ----------------
    def _begin_scene(self, pos):
        app = self.app
        entry = self.entries[pos]
        # read the vis identity from the library entry itself, not
        # from app.vis: load_index has ALREADY swapped app.vis by the
        # time _begin_scene runs, so recording from app.vis would
        # mislabel every scene with its predecessor's name (my test
        # harness caught exactly that). The library name is stable
        # and matches what the L menu displays.
        self.index = pos
        entry["vis_name"] = entry.get("lib_name", "?")
        entry["scene_id"] = "?"
        app.load_index(entry["index"], reseed=True)
        # mode-test: build the value list for the tested slot (live
        # OPTS values; the full walk spans the whole schedule —
        # variation still re-rolls the OTHER slots between values).
        self.sub_value_pos = -1
        self.sub_values = []
        if self.mode_test:
            slot = self.mode_test[0]
            try:
                opts = app._opts()
                vals = opts[slot].get("values", [0.0])
            except Exception:
                vals = [0.0]
            self.sub_values = list(vals)
            # land on value 0 BEFORE the first measure window so it is
            # pinned too (sub_value_pos = -1 would leave it unpinned)
            self._advance_sub_value()
            return
        self.frames = []
        self.phase = self.P_WARMUP
        self.phase_t0 = time.perf_counter()

    def _begin_measure(self):
        app = self.app
        app.perf_reset()          # blank stats: only this scene counts
        # log the actual render resolution: Retina backing scale
        # changes fragment cost per pixel enormously, so bench numbers
        # are only comparable between runs at the same buffer size.
        try:
            w, h = app.win.get_framebuffer_size()
            print("[bench] render buffer: %dx%d px" % (w, h), flush=True)
            rec_res = "%dx%d" % (w, h)
        except Exception:
            rec_res = "?"
        self._cur_resolution = rec_res
        self.frames = []
        self.var_plan = self._build_var_plan()
        self.var_pos = 0
        self.var_next = time.perf_counter() + VAR_PERIOD_S
        self._apply_var_step(self.var_plan[0])
        self.phase = self.P_MEASURE
        self.phase_t0 = time.perf_counter()

    def _has_next_sub_value(self):
        """mode-test: is there another value of the tested slot to
        dwell on?"""
        if not self.mode_test:
            return False
        return self.sub_value_pos + 1 < len(self.sub_values)

    def _advance_sub_value(self):
        """mode-test: move to the NEXT value of the tested slot and
        re-warm before measuring it."""
        self.sub_value_pos += 1
        app = self.app
        slot = self.mode_test[0]
        val = self.sub_values[self.sub_value_pos]
        try:
            opts = app._opts()
            mi = min(int(round(val)),
                     len(opts[slot].get("values", [0.0])) - 1)
            app.modes[slot] = int(mi)
            app.overrides[slot] = None
        except Exception as e:
            print("[bench] mode-test value set failed: %r" % (e,),
                  flush=True)
        self.frames = []
        self.phase = self.P_WARMUP
        self.phase_t0 = time.perf_counter()

    def _finish_scene(self):
        app = self.app
        frames = self.frames
        n = len(frames)
        ms = sorted(f * 1000.0 for f in frames)
        total_s = sum(frames)
        avg_ms = (total_s / n * 1000.0) if n else 0.0
        # row label: mode-test annotates the value under measurement,
        # with the mode's human label when OPTS has one
        label = self.entries[self.index].get("lib_name", "?")
        mt_extra = ""
        if self.mode_test and self.sub_value_pos >= 0:
            slot, letter = self.mode_test
            try:
                lbl = self.app._opts()[slot].get(
                    "labels", ["-"])[self.sub_value_pos]
            except Exception:
                lbl = "?"
            mt_extra = " [%s=%s]" % (letter, lbl)
        rec = {
            "lib_name": label + mt_extra,
            "vis_name": label + mt_extra,
            "scene_id": self.entries[self.index].get("scene_id", 0),
            "frames": n,
            "avg_frame_ms": round(avg_ms, 3),
            "p95_frame_ms": round(_percentile(ms, 0.95), 3),
            "p99_frame_ms": round(_percentile(ms, 0.99), 3),
            "max_frame_ms": round(ms[-1], 3) if ms else 0.0,
            "min_frame_ms": round(ms[0], 3) if ms else 0.0,
            "avg_fps": round(n / total_s, 1) if total_s > 0 else 0.0,
        }
        # app-level EMA stats snapshot (same numbers as the ';' HUD)
        perf = getattr(app, "_perf", {}) or {}
        for k in ("cpu_sim", "bind", "draw", "filter", "blit",
                  "frame_total"):
            if k in perf:
                rec["ema_" + k + "_ms"] = round(perf[k] * 1000.0, 3)
        spk = getattr(app, "_perf_spk", None)
        if spk:
            rec["frames_over_16ms"] = spk.get("s16", 0)
            rec["frames_over_33ms"] = spk.get("s33", 0)
        self.results.append(rec)
        print("[bench] %-28s avg %6.2fms  p95 %6.2fms  %6.1f fps "
              "(cpu %.2f bind %.2f draw %.2f filter %.2f blit %.2f "
              "frame_total %.2f)"
              % (rec["vis_name"][:28], rec["avg_frame_ms"],
                 rec["p95_frame_ms"], rec["avg_fps"],
                 rec.get("ema_cpu_sim_ms", -1.0),
                 rec.get("ema_bind_ms", -1.0),
                 rec.get("ema_draw_ms", -1.0),
                 rec.get("ema_filter_ms", -1.0),
                 rec.get("ema_blit_ms", -1.0),
                 rec.get("ema_frame_total_ms", -1.0)),
              flush=True)
        # live segment/workload count, when the scene exposes one
        # (pipes: number of capsules = the GPU's per-ray loop length).
        # The scene OBJECT (with .segs) lives on the app, not on the
        # vis JSON dict.
        scene_obj = self.app.current_scene_obj()
        segs = getattr(scene_obj, "segs", None)
        if segs is not None:
            print("[bench]     live segments: %d" % len(segs), flush=True)
        uploaded = getattr(scene_obj, "_last_uploaded", None)
        if uploaded is not None:
            print("[bench]     uploaded to GPU (u_sn): %d" % uploaded,
                  flush=True)
        rec["resolution"] = getattr(self, "_cur_resolution", "?")

    # ---------------- report ----------------
    def _finish(self):
        self.phase = self.P_DONE
        app = self.app
        # drop the bench target FIRST so _effective_fps_cap() falls
        # back to the user's settings on the re-apply below
        self.fps_target = None
        # restore user pacing + overlay state before the final flush
        app.settings["fps_unlocked"] = self._saved_unlocked
        app.auto_mode = self._saved_auto
        try:
            app.apply_fps_limit()
        except Exception:
            pass
        self._restore_overlays()

        # fastest -> slowest: healthy scenes cluster at the top,
        # problematic scenes collect at the bottom of the ranking
        ranked = sorted(self.results,
                        key=lambda r: r["avg_frame_ms"])
        try:
            w, h = app.win.get_framebuffer_size()
            res = "%dx%d" % (w, h)
        except Exception:
            res = "?"
        report = {
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "resolution": res,
            "perf_tier": getattr(getattr(app, "perf", None),
                                 "quality", "?"),
            "fps_unlocked_during_run": True,
            "dwell_s": self.per_scene,
            "warmup_s": WARMUP_S,
            "fps_target": (self._orig_fps_target if hasattr(
                self, "_orig_fps_target")
                else self.fps_target),
            "mode_test": ({ "slot_letter": self.mode_test[1],
                            "slot_index": self.mode_test[0],
                            "values": self.sub_values}
                          if self.mode_test else None),
            "variation_period_s": VAR_PERIOD_S,
            "variation_plan": [
                {"mode_slot_indexes": s["slots"],
                 "filter_index": s["filter"],
                 "hud": s["hud"], "clock": s["clock"]}
                for s in self.var_plan],
            "frame_budget_ms": FRAME_BUDGET_MS,
            "audio": ("music playing" if getattr(app, "last_rms", 0.0)
                      else "silent (idle lower bound)"),
            "note": ("avg_frame_ms is the honest comparison metric; "
                     "avg_fps saturates vsync. cpu_sim/bind/draw EMAs "
                     "come from the app's own perf HUD."),
            "results": self.results,
            "ranked_fastest_first": [
                {"vis_name": r["vis_name"],
                 "avg_frame_ms": r["avg_frame_ms"],
                 "avg_fps": r["avg_fps"]}
                for r in ranked],
        }
        try:
            with open(REPORT_NAME, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
            print("[bench] report written to %s" % REPORT_NAME,
                  flush=True)
        except OSError as e:
            print("[bench] report write FAILED: %r" % (e,), flush=True)
            print(json.dumps(report, indent=2), flush=True)

        # console ranking: fastest first; problematic scenes pile up
        # at the bottom where the eye lands
        print("", flush=True)
        print("[bench] ==== RANKED FASTEST FIRST ====", flush=True)
        for pos, r in enumerate(ranked, 1):
            budget = "OVER" if r["avg_frame_ms"] > FRAME_BUDGET_MS \
                else "ok  "
            print("[bench] %2d. %s %6.2fms avg (%5.1f fps)  %s"
                  % (pos, budget, r["avg_frame_ms"], r["avg_fps"],
                     r["vis_name"]), flush=True)
        print("", flush=True)
        print("[bench] sweep complete — exiting.", flush=True)
        self.quit_requested = True
        app._quit_requested = True


def active():
    """True when the bench environment flag is set (read at launch)."""
    return bool(os.environ.get("DAZZLE_BENCH"))


def per_scene_seconds():
    """Configured dwell per scene (DAZZLE_BENCH_TIME, default 15)."""
    try:
        v = float(os.environ.get("DAZZLE_BENCH_TIME", 15.0))
        return max(3.0, min(120.0, v))
    except (TypeError, ValueError):
        return 15.0


def bench_fps_target():
    """Benchmark framerate target from DAZZLE_BENCH_FPS (or None for
    unlocked). Session-only: applied via App._effective_fps_cap()
    priority, never written to settings.json. Range 10..360."""
    raw = os.environ.get("DAZZLE_BENCH_FPS", "").strip()
    if not raw:
        return None
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        print("[bench] DAZZLE_BENCH_FPS=%r ignored (not a number) — "
              "running unlocked" % raw, flush=True)
        return None
    if v < 10 or v > 360:
        print("[bench] DAZZLE_BENCH_FPS=%d out of range (10-360) — "
              "running unlocked" % v, flush=True)
        return None
    return v


# ---- mode-test sweep (DAZZLE_BENCH_MODE_TEST) --------------------
# "test mode": instead of one averaged row per scene, cycle ONE mode
# slot (Q/W/E/R/T/Y) through every one of its values with a dedicated
# dwell per value, producing one report row per value — e.g.
#   Pipe Dreams [Q=SPARSE] / [Q=AIRY] / ... / [Q=GARDEN]
# so per-mode cost attribution is direct instead of hidden inside a
# random mix. Requires DAZZLE_BENCH_SCENES (you must name the scene);
# without a scene the flag is ignored with a warning. The tested slot
# overrides CTRL-locks (that is the point of the test); all OTHER
# slots still follow the seeded random variation schedule.

_MODE_TEST_LETTERS = {"Q": 0, "W": 1, "E": 2, "R": 3, "T": 4, "Y": 5}


def mode_test():
    """Parse DAZZLE_BENCH_MODE_TEST ('Q'..'Y') -> (slot_index, letter),
    or None. Requires a scene filter (DAZZLE_BENCH_SCENES) to be set."""
    raw = os.environ.get("DAZZLE_BENCH_MODE_TEST", "").strip().upper()
    if not raw:
        return None
    if raw not in _MODE_TEST_LETTERS:
        print("[bench] DAZZLE_BENCH_MODE_TEST=%r ignored — use one of "
              "Q W E R T Y" % raw, flush=True)
        return None
    if not os.environ.get("DAZZLE_BENCH_SCENES", "").strip():
        print("[bench] DAZZLE_BENCH_MODE_TEST=%r ignored — it requires "
              "DAZZLE_BENCH_SCENES (a scene must be named)" % raw,
              flush=True)
        return None
    return (_MODE_TEST_LETTERS[raw], raw)


def _scene_pick(n_names):
    """Parse DAZZLE_BENCH_SCENES into a set of LIBRARY indexes to bench,
    or None for 'all'.

    Numbers are 1-BASED as shown in the L menu (row NN = index NN-1).
    Accepts commas and/or whitespace: "--bench-scenes=24,2" or
    "24 2". Out-of-range numbers are reported and ignored (all
    out-of-range -> full sweep)."""
    raw = os.environ.get("DAZZLE_BENCH_SCENES", "").strip()
    if not raw:
        return None
    picks = set()
    for tok in raw.replace(",", " ").split():
        try:
            shown = int(tok)
        except ValueError:
            print("[bench] ignoring non-number scene %r" % tok,
                  flush=True)
            continue
        if shown < 1:
            print("[bench] ignoring scene number %d (menu numbers "
                  "start at 01)" % shown, flush=True)
            continue
        idx = shown - 1
        if idx >= n_names:
            print("[bench] ignoring scene %02d — L menu only has %d "
                  "entries" % (shown, n_names), flush=True)
            continue
        picks.add(idx)
    if not picks:
        print("[bench] --bench-scenes had no valid entries — "
              "benching ALL scenes.", flush=True)
        return None
    print("[bench] scene filter: L-menu numbers %s" % sorted(
        "%02d" % (i + 1) for i in picks), flush=True)
    return picks

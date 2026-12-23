# chomper.py — RANDOMIZED DOT-EATING-MAZE
#
# Maze generated on the classic lane lattice: corridors sit on odd
# (x, y) coordinates, walls are the single-cell lines between them.
# A randomized DFS spanning tree over the lane nodes yields a genuine
# pac-style maze where WP/PW pinches and 2x2 dot blobs are impossible
# BY PARITY. Walls are uploaded as a 1-byte-per-cell TEXTURE; the
# shader derives the union outline, rounded terminal caps / elbows,
# and concave-corner fillets purely from texel neighbourhoods — so
# any maze size renders identically and sidescroll can grow forever.
#
# The maze height adapts to the WINDOW ASPECT so it fills the screen
# vertically; Y (SCALE) sets the logical width in lanes; cell size is
# window-relative. SIDESCROLL extends the lattice rightward with the
# same algorithm, stitched to the live maze at the seam.
#
# CONTROLS:
#   Q MAZE    — FEEDER / TEMPO / SIDESCROLL / DOTS ONLY / GHOST
#   W COLOR   — ARCADE / MSPAC / GALAXIAN / CENTIPEDE / MONO GRN /
#               INV ARCADE / INV GLOW / RANDOM
#   E STYLE   — VECTOR / CHUNKY / CRT / TOON
#   R RESPONSE— CHILL / NORMAL / HOT / WILD (feeder speed, trail heat)
#   T LIGHTS  — PULSE / TWINKLE / CHASE / BREATHE
#   Y SCALE   — SM / MED / LRG / HUGE (maze width 24/32/48/64 lanes)
#
from ..base import (Scene, COMMON_GLSL, INTERACT_UNIFORMS,
                    standard_opts, MODE, COLOR, BACKGROUND, RESPONSIVENESS,
                    contextual)

import math
import os
import random
import sys
import time
from collections import deque

import numpy as np

# ---- grid ------------------------------------------------------------------
NPEL_MAX = 640
NPEL_SLOTS = 320          # vec4 slots, two pellets each
NTRAIL_MAX = 96
TRAIL_GAIN = 1.7              # phosphor-wake strength (was 0.9)
EXT_BUDGET_MS = 8.0           # max world-extension work per frame
LURE_MAX = 64                 # lure BFS depth (cells)
TEMPO_SAFE = 0                # TEMPO never mutates ON an actor's cell
# swaps re-rolled per TEMPO step, scaled by board size (SCALE_LANES
# index): bigger board -> proportionally more of it rewires each step
TEMPO_PATCHES_BY_SCALE = [3, 4, 6, 9]
TEMPO_PATCHES = TEMPO_PATCHES_BY_SCALE[0]   # fallback if no scale known
TEMPO_MUTATE_S = 2.0          # wall-clock seconds between TEMPO rewires
                              # (fallback: TEMPO advances even with no
                              # beat signal — beats still count too)
TEMPO_BUDGET_MS = 3.0         # max wall-clock work per _tempo_mutate call
TEMPO_FLOOD_CAP = 4096        # cells for the local swap-connectivity flood;
                              # exceeding it counts as connected (accept)
SCALE_LANES = [24, 32, 40, 56]
INSET_FRAC = 0.10             # wall inset, fraction of a cell (0 at HUGE)

# ---- sim --------------------------------------------------------------------
FEEDER_BASE_SPEED = 2.6
FEEDER_BASS_GAIN = 4.0
SLIDE_S = 0.9
TRAIL_LIFE = 4.0
STUN_S = 1.0              # runner holds still after smashing a fearless chaser
# extra-runner limits per FIXED/TEMPO/SIDESCROLL scale (matching
# CHASERS_START + 4): 2/3/4/5 chasers -> 2/2/3/4 runners; XL caps at 6
RUNNER_LIMITS = [2, 5, 5, 8]
FRIGHT_ALL_MAX_GW = 24    # boards this narrow: a pellet frightens EVERY chaser
FRIGHT_RADIUS_FRAC = 0.5  # wider boards: fright reaches this fraction of the board
POWER_EVERY = 28          # a new power pellet appears after this many dots eaten
POWER_START_COUNT = 8     # pellets seeded when a maze is generated


RESPAWN_S = 3.0           # respawn delay after the runner is destroyed
CHASER_SPEED = 2.2
FLEE_RADIUS = 10            # runner starts dodging within this many cells of a chaser
FLEE_SAFE = 14              # flee STICKS until every chaser is past this (hysteresis)
FRIGHT_HUNT_RADIUS = 8      # frightened chasers hunt vulnerable runners within this range
PANIC_MULT = 0.55          # (retired: fright crawl is now a literal 0.75
                           # in _step_chasers; kept so old references stay valid)
CHTRAIL_MAX = 32           # ghost-wisp trail slots (must match u_chtrail[32])
CHASER_SPAWN_MIN_DIST = 12.0   # chaser spawns at least this far from runner
MERGE_ODOMETER = 200       # a cube that travels this far without eating
                           # merges into the next cube it touches
CLEANUP_OFFVIEW = 100      # cubes this far off view are deleted
CLEANUP_OFFVIEW_FREE = 1.5  # FREE: runners die right past the view edge
CHASER_OFFVIEW_S = 6.0     # a chaser off screen this long respawns
CHASER_SPAWN_S = 8.0      # periodic chaser spawn: one new chaser this often
CHASER_SPAWN_S_EMPTY = 2.0  # ... unless none are alive, then this often
CHASER_OFFVIEW_MARGIN = 6  # cells beyond the view edge = off screen
# chaser colour ids (shader palette order): behaviours differ per
# colour. RED = aggressive (seeks POWERED runners), GREEN = classic
# hunt (nearest runner, the pre-existing behaviour), YELLOW = pellet
# attractor (hovers around the nearest power pellet when no runner is
# near), PINK = evasive (flees powered runners, hunts unpowered).
CH_RED, CH_PINK, CH_GREEN, CH_YELLOW = 0, 1, 2, 3
YELLOW_HOVER_RADIUS = 3    # cells: yellow orbits within this of a pellet
YELLOW_CHASE_RADIUS = 8    # cells: yellow hunts when a runner is this near
# WARP NO-BACK: after coming out of a warp/tunnel, the exit direction
# (straight back through the gap) is barred for this many junction
# decisions — runners AND chasers. 1 = only the very next decision.
WARP_NO_BACK_STEPS = 2
DEATH_ANIM_S = 0.5         # cube death animation length (shrink out)
VICTORY_S = 3.0            # end-of-board victory wiggle + chomp loop
POWER_MIN_SEP = 4         # power pellets must be this far apart (cells)
CHOMP_BLINK_HZ = 14.0     # chomp mouth blinks on/off at this rate
FINALE_DEATH_S = 1.5      # DOT-DEATH finale: triple-fade over the dots
SPIN_S = 1.5              # chaser death-spin length before it pops
AFTERIMAGE_S = 1.5        # power-loss ghost after-image lifetime
POWER_MAX = 40            # cap on simultaneously placed power pellets (u_power slots)
POWER_LATTICE = 12        # candidate lattice spacing across the maze (cells)
CHASER_COLS = [(0.95, 0.15, 0.15), (0.95, 0.55, 0.80),
               (0.30, 0.90, 0.35), (0.98, 0.90, 0.25)]   # red pink green yellow
EAT_PULSE_S = 0.55          # seconds for the eat-pop to fade out
                            # (len: ger, dan 2026-12-22: was 0.28)
EAT_GLOW_HEAT = 2.5         # lingering afterglow stamped on the
                            # consumed cell (trail heat; the shader's
                            # trailGlow gaussian fades it over ~1.5s)
EAT_POWER_HEAT = 6.0        # POWERED eat stamp: heat > 4.0 tells the
                            # shader to draw a LARGE FILLED CIRCLE
                            # (icy, spectral-wake style) instead of
                            # the small square afterglow
EAT_RING_S = 0.65           # shockwave ring at the consumed cell: LONGER
                            # than the body pop so a pellet-tile read as
                            # "just eaten" lingers (dan, 2026-12-22)

# ---- runner personality profiles (dan, 2026-12-22) ----
# Each cube rolls one of four personalities at spawn; the profile sets
# its fear radii (flee/safe hysteresis) and pellet-drive weights.
#   flee/safe — cells: enters flee inside `flee`, sticks until every
#               chaser is beyond `safe` (hysteresis, same as before).
#   power_bonus — lure score discount for a POWER pellet (bigger =
#               harder pull). Low values make dots competitive.
#   dot_mult   — multiplier on the 3-cell lookahead dot score in the
#               graze fallback (completionist hoovers pellets).
#   power_seek_r — (POWER HUNTER) when a power pellet is within this
#               many cells its fear radius COLLAPSES (fear_reduce) and
#               it paths to the pellet at all costs, even threatened.
PERSONALITIES = ("CLASSIC", "SCARED", "COMPLETIONIST", "POWER HUNTER")
PROFILE_WEIGHTS = (4, 2, 2, 2)       # classic rolls twice as often
PROFILES = {
    0: {"flee": 10.0, "safe": 14.0, "power_bonus": 10.0,
        "dot_mult": 1.0, "power_seek_r": 0.0, "fear_reduce": 1.0},
    1: {"flee": 16.0, "safe": 22.0, "power_bonus": 10.0,
        "dot_mult": 1.0, "power_seek_r": 0.0, "fear_reduce": 1.0},
    2: {"flee": 5.0, "safe": 7.0, "power_bonus": 2.0,
        "dot_mult": 2.0, "power_seek_r": 0.0, "fear_reduce": 1.0},
    3: {"flee": 10.0, "safe": 14.0, "power_bonus": 18.0,
        "dot_mult": 1.0, "power_seek_r": 24.0, "fear_reduce": 0.3},
}
SWEEP_CELLS = 5             # horizontal run that establishes a sweep
SWEEP_STEPS = 6             # vertical decisions a committed sweep takes
TRIM_MARGIN = 12            # cells of off-screen buffer kept
TRIM_MIN_CUT = 8            # don't bother trimming fewer cells
LURE_REV_PENALTY = 4.0      # score penalty for a lure path that starts backwards
EXPLORE_HUNGER = 30.0       # cells travelled w/o eating -> anti-loop explore
FIELD_RC_DIST = 64          # chaser hunt-field depth (was 24)
LURE_FWD_BONUS = 1.5        # score bonus for a lure path that keeps heading
SPLIT_EAT_COUNT = 50        # first cube splits after eating this many
                            # dots; each new cube needs 25 more (50/75/100)
CUBE_MAX = 24               # shader array cap (u_cubes[24]); no gameplay cap

WALL_TEX_UNIT = 3         # texture unit for the wall grid (keep clear of app units)

# ---- palettes (W): (name, wall_rgb, pellet_rgb[, per-zone walls]) ------------
# The 4th element (optional) colours the 5 audio zones of wall segments
# differently — polychrome walls that light up per music band.
PALETTES = [
    ("ARCADE",     (0.16, 0.35, 0.95), (1.00, 0.92, 0.55)),
    ("MSPAC",      (0.95, 0.35, 0.60), (1.00, 0.80, 0.30)),
    ("GALAXIAN",   (0.25, 0.45, 1.00), (1.00, 0.30, 0.25)),
    ("CENTI",  (0.20, 0.85, 0.35), (1.00, 0.60, 0.15)),
    ("MONO GRN",   (0.20, 0.95, 0.40), (0.55, 1.00, 0.60)),
    ("INV ARCADE", (1.00, 0.92, 0.55), (0.16, 0.35, 0.95)),
    ("INV GLOW",   (0.90, 0.95, 1.00), (0.95, 0.30, 0.60)),
    ("SPECTRUM",   (0.20, 0.45, 1.00), (1.00, 0.90, 0.40),
     [(1.00, 0.25, 0.30), (1.00, 0.65, 0.15), (0.95, 0.95, 0.20),
      (0.25, 0.90, 0.45), (0.25, 0.55, 1.00)]),
    ("NEON MIX",   (0.85, 0.20, 0.95), (0.40, 1.00, 0.95),
     [(0.95, 0.15, 0.85), (0.55, 0.25, 1.00), (0.15, 0.75, 1.00),
      (0.15, 1.00, 0.65), (0.85, 1.00, 0.20)]),
    ("SUNSET",     (0.95, 0.45, 0.25), (1.00, 0.85, 0.55),
     [(0.55, 0.10, 0.45), (0.90, 0.20, 0.35), (1.00, 0.50, 0.20),
      (1.00, 0.75, 0.30), (1.00, 0.95, 0.55)]),
]

# EQ-band palettes (W): every connected WALL ISLAND hashes to one of the
# 5 audio bands; that band's colour (and that band's audio level) drive
# the wall. Band index is stored per wall cell in the wall texture's
# BLUE channel by the sim.
EQ_PALETTES = [
    ("EQ SPECTRUM",
     [(1.00, 0.25, 0.30), (1.00, 0.65, 0.15), (0.95, 0.95, 0.20),
      (0.25, 0.90, 0.45), (0.25, 0.55, 1.00)], (1.00, 0.90, 0.40)),
    ("EQ NEON",
     [(0.95, 0.15, 0.85), (0.55, 0.25, 1.00), (0.15, 0.75, 1.00),
      (0.15, 1.00, 0.65), (0.85, 1.00, 0.20)], (0.40, 1.00, 0.95)),
]

SHOULDER_GAIN = 0.40
OUT_CEIL = 0.90
MASTER_GAIN = 0.95

Q_FIXED, Q_TEMPO, Q_SIDE, Q_FREE = 0, 1, 2, 3

CHASERS_START = [2, 4, 6, 8]   # FIXED/TEMPO opening chasers, per scale
INVINCIBLE_S = 4.0        # runner invincible after eating a power pellet
INVINCIBLE_SM_S = 4.0     # SM scale currently matches the standard span
INVINCIBLE_M = 6.0
INVINCIBLE_L = 4.0
INVINCIBLE_XL = 9.0
# per-mode × per-scale invincibility seconds (index [SM, MED, LRG, HUGE])
# — the tunable table; all cells default to the standard span. Rows
# follow the Q_* ids (FIXED, TEMPO, SIDE, FREE). Lives after the Q_*
# definition (it keys on them).
INVINCIBLE_BY_MODE_SCALE = {
    Q_FIXED: (INVINCIBLE_SM_S, INVINCIBLE_M, INVINCIBLE_L, INVINCIBLE_XL),
    Q_TEMPO: (INVINCIBLE_SM_S, INVINCIBLE_M, INVINCIBLE_L, INVINCIBLE_XL),
    Q_SIDE: (INVINCIBLE_SM_S, INVINCIBLE_M, INVINCIBLE_L, INVINCIBLE_XL),
    Q_FREE: (INVINCIBLE_SM_S, INVINCIBLE_M, INVINCIBLE_L, INVINCIBLE_XL),
}

FRAG_SRC = """
#version 330
""" + INTERACT_UNIFORMS + """
in  vec2 v_uv;
out vec4 frag;
""" + COMMON_GLSL + """

const float SHLD = """ + str(SHOULDER_GAIN) + """;
const float CEIL = """ + str(OUT_CEIL) + """;
const int   NTRAIL = """ + str(NTRAIL_MAX) + """;
const float TRAIL_LIFE = """ + str(TRAIL_LIFE) + """;
const float TRAIL_GAIN = """ + str(TRAIL_GAIN) + """;

uniform sampler2D u_tex;        // wall grid, 1 byte per cell
uniform int   u_gw;
uniform int   u_gh;
uniform vec4  u_trail[NTRAIL];  // heat dots (x, y, birth, heat)
uniform int   u_trail_n;
uniform float u_cell;
uniform float u_inset;          // wall inset, fraction of a cell (0 = none)
uniform vec2  u_cam;
uniform vec3  u_cwall;
uniform vec3  u_cpel;
uniform vec4  u_power[40];      // power pellets (x, y, 0, 0)
uniform int   u_power_n;
uniform vec4  u_cubes[24];      // (x, y, invincible 0/1, dir angle)
uniform vec4  u_dying[8];       // death anim (x, y, age s, kind: 0=runner 1=ghost)
uniform vec3  u_itrail[48];     // invincible trail (x, y, birth)
uniform int   u_itrail_n;
uniform int   u_dying_n;
uniform float u_cubeat[24];     // per-cube eat pulse (1 -> 0)
uniform float u_cuberun[24];    // per-cube flee body-motion (0..1)
uniform float u_cubevic[24];    // per-cube victory wiggle (age s, -1 none)
uniform float u_cubemouth[24];  // per-cube chomp mouth open (0..1)
uniform vec3  u_fin;            // finale: (kind 1=dot death 2=maze vic,
                                //          age s, 0)
uniform vec3  u_spin[16];       // chaser death-spin (x, y, age s)
uniform int   u_cubes_n;
uniform int   u_cube_primary;   // index of the primary cube
uniform vec4  u_chasers[16];    // (x, y, colour idx, or 4+idx = FLEE)
uniform int   u_chasers_n;
uniform vec2  u_chdir[16];      // ghost facing unit vectors
uniform vec4  u_chtrail[32];    // ghost-wisp trail (x, y, birth, colour)
uniform vec3  u_wall5[5];       // per-zone wall colours (polychrome W)
uniform float u_poly;           // polychrome walls on/off
uniform float u_eqmode;         // 1 = EQ-band walls (island bands)
uniform float u_z[5];           // per-zone audio level (0..1)

vec3 hsv2rgb(float h, float s, float v) {
    vec3 k = mod(vec3(5.0, 3.0, 1.0) + h * 6.0, 6.0);
    return v - v * s * clamp(min(k, 4.0 - k), 0.0, 1.0);
}

bool cellWall(ivec2 c) {
    // IN GRID: wall comes from the texture.
    if (c.x >= 0 && c.y >= 0 && c.x < u_gw && c.y < u_gh)
        return texelFetch(u_tex, c, 0).r > 0.5;
    // OUTSIDE THE GRID = wall on every side (the view can be a hair
    // wider than the grid and the overshoot must read as frame wall),
    // EXCEPT the line beyond a WARP GAP: those cells carry a void
    // marker in the texture's alpha, and everything past them renders
    // as black void so the tunnel mouths read as openings leading off
    // the board, not pockets walled shut.
    ivec2 a = ivec2(clamp(c.x, 0, u_gw - 1), clamp(c.y, 0, u_gh - 1));
    return texelFetch(u_tex, a, 0).a < 0.5;
}

// ---- merged wall shape -------------------------------------------
// UNION of wall cells as an analytic signed distance (negative inside,
// positive outside, in cell units). Each cell is a rounded box; a corner
// is rounded ONLY where both orthogonal neighbours and the diagonal are
// corridor (terminal caps and free elbows round, runs / T / L junctions
// stay square and merge). Taking the MIN over the 3x3 neighbourhood is
// the union, so touching cells are one continuous shape with no seam,
// and the outline can be anti-aliased against the pixel grid (no
// shimmer at small zooms).
const float CAP_R = 0.45;       // free-corner radius, fraction of a cell

float wallCellSdf(ivec2 c, vec2 p) {
    if (!cellWall(c)) return 1.0;
    vec2 f = p - vec2(c) - 0.5;                 // cell-centred, +-0.5
    float r_ne = (!cellWall(c + ivec2(1, 0)) && !cellWall(c + ivec2(0, 1))
                  && !cellWall(c + ivec2(1, 1))) ? CAP_R : 0.0;
    float r_nw = (!cellWall(c + ivec2(-1, 0)) && !cellWall(c + ivec2(0, 1))
                  && !cellWall(c + ivec2(-1, 1))) ? CAP_R : 0.0;
    float r_se = (!cellWall(c + ivec2(1, 0)) && !cellWall(c + ivec2(0, -1))
                  && !cellWall(c + ivec2(1, -1))) ? CAP_R : 0.0;
    float r_sw = (!cellWall(c + ivec2(-1, 0)) && !cellWall(c + ivec2(0, -1))
                  && !cellWall(c + ivec2(-1, -1))) ? CAP_R : 0.0;
    float r = f.x > 0.0 ? (f.y > 0.0 ? r_ne : r_se)
                        : (f.y > 0.0 ? r_nw : r_sw);
    if (r <= 0.0) {                              // square corner
        vec2 d = abs(f) - vec2(0.5);
        return min(max(d.x, d.y), 0.0) + length(max(d, 0.0));
    }
    vec2 b = vec2(0.5 - r);
    vec2 q = abs(f) - b;
    return min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
}

// Union distance to the wall region: min over the 3x3 cells around gc.
float wallSdf(vec2 gc) {
    ivec2 c = ivec2(floor(gc));
    float best = 1.0;
    for (int dy = -1; dy <= 1; dy++)
    for (int dx = -1; dx <= 1; dx++)
        best = min(best, wallCellSdf(c + ivec2(dx, dy), gc));
    return best;
}
// EQ band of a wall cell: stored in the texture BLUE channel as
// (band + 1) * 50 (50/100/150/200/250 for bands 0..4).
int cellBand(ivec2 c) {
    if (c.x < 0 || c.y < 0 || c.x >= u_gw || c.y >= u_gh) return 0;
    float b = texelFetch(u_tex, c, 0).b;
    return clamp(int(floor(b * 255.0 / 50.0 + 0.5)) - 1, 0, 4);
}
// Band of the NEAREST wall cell (same 3x3 argmin as wallSdf).
int wallBand(vec2 gc) {
    ivec2 c = ivec2(floor(gc));
    float best = 1.0;
    int band = 0;
    for (int dy = -1; dy <= 1; dy++)
    for (int dx = -1; dx <= 1; dx++) {
        ivec2 cc = c + ivec2(dx, dy);
        float d = wallCellSdf(cc, gc);
        if (d < best) { best = d; band = cellBand(cc); }
    }
    return band;
}
// Light reaching a point from nearby runners / chasers / dots — the
// GLASS wall style only shows where this light hits it.
float nearLight(vec2 p) {
    float L = 0.0;
    for (int i = 0; i < 24; i++) {
        if (i >= u_cubes_n) break;
        vec2 q = floor(u_cubes[i].xy + 0.5) + vec2(0.5);
        vec2 d = p - q;
        L += exp(-dot(d, d) * 0.55);
    }
    for (int i = 0; i < 16; i++) {
        if (i >= u_chasers_n) break;
        if (u_chasers[i].w <= 0.5) continue;
        vec2 q = floor(u_chasers[i].xy + 0.5) + vec2(0.5);
        vec2 d = p - q;
        L += 0.7 * exp(-dot(d, d) * 0.55);
    }
    return L;
}

// Union distance from a point INSIDE a wall cell to the nearest CORRIDOR
// cell box. Seams between two wall cells do not count, so merged walls
// never get a stroke between their tiles.
float corridorDist(vec2 gc) {
    ivec2 c = ivec2(floor(gc));
    vec2 f = gc - vec2(c);
    float best = 1.0;
    for (int dy = -1; dy <= 1; dy++)
    for (int dx = -1; dx <= 1; dx++) {
        if (dx == 0 && dy == 0) continue;
        if (cellWall(c + ivec2(dx, dy))) continue;   // wall: not a boundary
        vec2 q = abs(f - vec2(float(dx) + 0.5, float(dy) + 0.5)) - vec2(0.5);
        best = min(best, length(max(q, 0.0)));
    }
    return best;
}
// Distance to the ROUNDED free-corner cut of the wall cell containing
// the point (same CAP_R rule as wallCellSdf). Positive = distance to
// the arc boundary from EITHER side — the sliver just outside the arc
// the point (same CAP_R rule as wallCellSdf). Positive = distance to
// the arc boundary from EITHER side — the sliver just outside the arc
// (still inside the cell) reports the arc distance too, so the field
// is continuous across the 45-degree diagonal (the old signed version
// fell back to corridorDist there and drew a tick on lone blocks).
// Returns -1.0 when the quadrant has no cut (square corner).
float roundDist(vec2 gc) {
    ivec2 c = ivec2(floor(gc));
    if (!cellWall(c)) return -1.0;
    vec2 f = gc - vec2(c) - 0.5;
    // Round a corner whenever the TWO ORTHOGONAL neighbours are open.
    // The old rule also demanded the DIAGONAL be open, which left the
    // WPW/PWP diamond (two wall tips touching corner-to-corner)
    // perfectly square; those tips are endpoints and should round.
    float r_ne = (!cellWall(c + ivec2(1, 0)) && !cellWall(c + ivec2(0, 1)))
                 ? CAP_R : 0.0;
    float r_nw = (!cellWall(c + ivec2(-1, 0)) && !cellWall(c + ivec2(0, 1)))
                 ? CAP_R : 0.0;
    float r_se = (!cellWall(c + ivec2(1, 0)) && !cellWall(c + ivec2(0, -1)))
                 ? CAP_R : 0.0;
    float r_sw = (!cellWall(c + ivec2(-1, 0)) && !cellWall(c + ivec2(0, -1)))
                 ? CAP_R : 0.0;
    float r = f.x > 0.0 ? (f.y > 0.0 ? r_ne : r_se)
                        : (f.y > 0.0 ? r_nw : r_sw);
    if (r <= 0.0) return -1.0;
    vec2 b = vec2(0.5 - r);
    vec2 q = abs(f) - b;
    float sd = min(max(q.x, q.y), 0.0) + length(max(q, 0.0)) - r;
    return abs(sd);
}

// Dots are procedural: one per corridor cell, until eaten. The wall
// grid texture's GREEN channel is 255 once a dot is eaten.
bool cellDot(ivec2 c) {
    if (c.x < 0 || c.y < 0 || c.x >= u_gw || c.y >= u_gh) return false;
    vec4 t = texelFetch(u_tex, c, 0);
    return t.r <= 0.5 && t.g <= 0.5;
}

float pelletDist(vec2 p) {
    ivec2 c = ivec2(floor(p));
    if (!cellDot(c)) return 1e9;
    return length(p - vec2(c) - vec2(0.5));
}

// power pellet distance: the 8-float array in u_power (x, y)
float powerDist(vec2 p) {
    float d = 1e9;
    for (int i = 0; i < 40; i++) {
        if (i >= u_power_n) break;
        d = min(d, length(p - (u_power[i].xy + vec2(0.5))));
    }
    return d;
}

vec2 trailGlow(vec2 p) {
    // Soft phosphor wake behind the runner only — NO expanding ring
    // pulse on pellet pickup (removed: it read as a busy effect
    // pattern trailing behind the character).
    float g = 0.0;
    float head = 0.0;
    for (int i = 0; i < NTRAIL; i++) {
        if (i >= u_trail_n) break;
        vec4 t = u_trail[i];
        float age = u_time - t.z;
        if (age < 0.0 || age > TRAIL_LIFE) continue;
        // trail entries are integer cell indices; pellets/cubes/ghosts
        // all draw at cell CENTRE (+0.5). Missing this put the phosphor
        // wake half a cell low-left of the cube's path.
        float d = length(p - (t.xy + vec2(0.5)));
        g += exp(-d * d * 5.0) * exp(-age * 1.6) * t.w * TRAIL_GAIN;
    }
    return vec2(g, head);
}

vec3 invTrail(vec2 p) {
    // Ghostly wake behind the cubes while the shared invincibility is
    // running — one spectral blob per cell crossed, fading out over
    // INV_TRAIL_S seconds. Colour comes from the pellet tint so it
    // reads as "the runner, gone spectral".
    vec3 g = vec3(0.0);
    for (int i = 0; i < 48; i++) {
        if (i >= u_itrail_n) break;
        vec3 t = u_itrail[i];
        float age = u_time - t.z;
        if (age < 0.0 || age > 2.6) continue;
        // trail cells are recorded as integer cell indices; draw at the
        // cell CENTRE (+0.5) like pellets/ghosts/cubes, or the wake sits
        // half a cell low-left of the cube's path (on grid lines).
        float d = length(p - (t.xy + vec2(0.5)));
        // falloff 14 -> 22 (dan, 2026-12-22): radius ~ 1/sqrt(k), so
        // k * 1.5625 = 20% SMALLER wake blobs, same peak intensity.
        g += u_cpel * exp(-d * d * 22.0) * exp(-age * 2.2) * 0.55;
    }
    return g;
}
void main() {
    // work in uv space: 0..1 over the actual render target. u_res only
    // supplies the ASPECT (same for window and perf-scaled FBO), so the
    // maze never depends on which resolution it is rendered at.
    float aspect = u_res.x / u_res.y;
    vec2 gc = vec2(v_uv.x * aspect, v_uv.y) * u_cell - u_cam;

    vec3 col = vec3(0.008, 0.008, 0.014);
    // wall segments belong to one of 5 audio zones (diagonal bands);
    // polychrome palettes give each zone its own colour.
    float zw = floor((gc.x + gc.y) / 12.0);
    int zone = int(mod(zw, 5.0));
    // EQ-band walls: the wall's band comes from the per-cell band byte
    // (wall islands hashed to one of 5 bands); otherwise the old
    // positional diagonal zones apply.
    int band = zone;
    if (u_eqmode > 0.5) band = wallBand(gc);
    vec3 wallCol = u_cwall;
    if (u_poly > 0.5) {
        if (band == 0)      wallCol = u_wall5[0];
        else if (band == 1) wallCol = u_wall5[1];
        else if (band == 2) wallCol = u_wall5[2];
        else if (band == 3) wallCol = u_wall5[3];
        else                wallCol = u_wall5[4];
    }
    float bp = pow(u_beat, 1.5);
    // subtle audio-driven lift of the void so the backdrop isn't dead
    col += wallCol * 0.022 * pow(clamp(u_beat, 0.0, 1.0), 1.6);
    col += wallCol * 0.015 * clamp(u_rms, 0.0, 1.0);
    int style = int(u_opt[2] + 0.5);
    int lights = int(u_opt[4] + 0.5);

    vec2 tg = trailGlow(gc);
    vec3 itg = invTrail(gc);
    float glow = tg.x;
    float head = tg.y;

    // MERGED walls: distance to the UNION of wall cells (rounded caps at
    // free ends, square where cells join) and the stroke measured from
    // the union boundary — a run of wall cells reads as ONE continuous
    // shape, exactly like the classic pac maze. fwidth() gives the pixel
    // footprint so the edge is anti-aliased (no shimmer).
    // Distance from a point inside the union to the TRUE boundary:
    // nearest CORRIDOR box (seams between touching wall cells do NOT
    // count) and the rounded free-corner cut (CAP_R). Using this
    // instead of the min-of-boxes SDF is what keeps a run of wall
    // cells ONE shape when the block is inset — the old SDF was 0 at
    // every cell seam, and the inset turned those seams into gaps.
    float inWall = cellWall(ivec2(floor(gc))) ? 1.0 : 0.0;
    float dmin = inWall > 0.5 ? corridorDist(gc) : 0.0;
    float drnd = inWall > 0.5 ? roundDist(gc) : -1.0;
    float dIn = (drnd >= 0.0) ? min(dmin, drnd) : dmin;
    // INSET: erode the union by a fraction of a cell supplied per
    // frame (u_inset) — constant relative gap at every Y SCALE, and
    // 0.0 at the tightest scale (no inset). Rounded corners shrink
    // along with the boundary.
    float inset = u_inset;
    float sd = inset - dIn;
    float aa = clamp(fwidth(sd) * 0.9, 1e-4, 0.5);
    float m0 = 1.0 - smoothstep(-aa, aa, sd);
    float w = max(1.5 / u_cell, aa * 1.5);
    // INSIDE stroke anchored at the inset boundary (dIn == inset).
    float edge = m0 * clamp(1.0 - max(dIn - inset, 0.0) / w, 0.0, 1.0);

    if (style == 0) {            // VECTOR
        col = mix(col, wallCol * 0.10, m0);
        col = mix(col, wallCol, edge);
    } else if (style == 1) {     // CHUNKY
        col = mix(col, wallCol * 0.42, m0);
        col = mix(col, wallCol * 1.25, edge);
    } else if (style == 2) {     // CRT
        col = mix(col, wallCol * 0.16, m0);
        col = mix(col, wallCol, edge);
        float scan = 0.85 + 0.15 * sin(v_uv.y * 900.0 * 3.14159 * 0.9);
        col *= scan;
        col += wallCol * 0.03 * bp;
    } else if (style == 3) {     // TOON
        col = mix(col, vec3(0.02), m0);
        float w2 = 3.0 / u_cell;
        float edge2 = m0 * (1.0 - smoothstep(0.0, w2, max(dIn - inset, 0.0)));
        col = mix(col, vec3(0.95), edge2);
        col = mix(col, wallCol, edge * 0.8);
    } else if (style == 4) {     // OUTLINE — hollow neon tube
        col = mix(col, wallCol * 2.0, edge);
        col += wallCol * 0.22 * edge * edge;
    } else if (style == 5) {     // WIRE — thin double stroke
        float dd = max(dIn - inset, 0.0);
        float band1 = m0 * (1.0 - smoothstep(0.0, 0.5 / u_cell, abs(dd - 0.14)))
                        * step(dd, 0.14);
        col = mix(col, wallCol * 1.15, band1);
        col = mix(col, wallCol, edge * 0.55);
    } else if (style == 6) {     // DASHED — broken runs
        float dash = step(0.5, fract((gc.x + gc.y) * 0.5));
        col = mix(col, wallCol * 0.12, m0 * dash);
        col = mix(col, wallCol, edge * dash);
    } else if (style == 7) {     // BEVEL — gradient + highlight
        vec2 f = fract(gc) - 0.5;
        float lift = 0.72 + 0.5 * (0.5 - max(f.x, f.y));
        col = mix(col, wallCol * lift, m0);
        col = mix(col, wallCol * 1.4, edge);
        col += wallCol * 0.5 * m0
             * smoothstep(0.16, 0.05, abs(max(f.x, f.y) - 0.34));
    } else if (style == 8) {     // HIDDEN — invisible walls
        m0 = 0.0;
        edge = 0.0;
    } else {                     // GLASS — shows only near entity light
        float L = nearLight(gc);
        col = mix(col, wallCol * (0.06 + 0.85 * L), m0);
        col = mix(col, wallCol * (0.25 + 1.4 * L), edge);
    }
    if (style == 8) {
        // HIDDEN is not really "style 8": nothing further multiplies
        // the (now zero) masks, and the constant wall tint below is
        // skipped via wallVis.
    }
    // ---- finale overlays --------------------------------------------
    // u_fin = (kind 1=dot death 2=maze victory, age s, 0)
    // kind 1: dots fade out THREE times (arcade game-over blink),
    //         0.5 s per fade, dark by the end of the 1.5 s.
    // kind 2: a festive light wave sweeps diagonally across the maze
    //         squares for 3 s, dimming as it goes.
    float finOn = 1.0;
    float finWave = 0.0;
    if (u_fin.x > 0.5 && u_fin.x < 1.5) {
        float fseg = fract(u_fin.y * 2.0);       // 0.5 s segments
        finOn = 1.0 - smoothstep(0.10, 0.90, fseg);
    } else if (u_fin.x > 1.5) {
        float front = u_fin.y * 34.0;            // wavefront, cells
        float ddiag = gc.x + gc.y - front;
        finWave = exp(-ddiag * ddiag * 0.18)
                * (1.0 - clamp(u_fin.y / 3.0, 0.0, 1.0));
    }

    float wallVis = (style == 8) ? 0.0 : 1.0;

    // ---- wall audio-reactivity, per zone ---------------------------
    float zl = u_z[band];
    float beatw2 = pow(clamp(u_beat, 0.0, 1.0), 1.4);
    col += wallCol * edge * (0.35 * zl + 0.22 * beatw2);
    col += wallCol * m0 * (0.10 * zl + 0.06 * beatw2);
    col += wallCol * glow * 0.8 * (m0 + edge);
    // MAZE-VICTORY wave: a travelling light band along the walls
    col += (wallCol * 2.2 + vec3(0.35)) * finWave * (m0 + edge)
         * wallVis;
    // spectral wake REMOVED: nothing additive is drawn behind
    // powered runners any more (user call).

    float pelD = pelletDist(gc);
    // ---- pellet audio-reactivity + life ----------------------------
    // Per-cell hash phase: every dot breathes on its own beat-synced
    // phase, so the field shimmers instead of pulsing as one slab.
    ivec2 pc = ivec2(floor(gc));
    float h1 = hash21(vec2(float(pc.x), float(pc.y)));
    float h2 = hash21(vec2(float(pc.x) + 17.0, float(pc.y) + 5.0));
    float beatw = pow(clamp(u_beat, 0.0, 1.0), 1.4);       // beat punch
    float rms = clamp(u_rms, 0.0, 1.0);
    // size: beat swells the dot, rms lifts it a little
    float psz = 0.14 * (1.0 + (lights == 4 ? 0.0
                                           : 0.30 * beatw + 0.22 * rms));
    // brightness: shimmer travel + beat bloom
    float tw = 1.0;
    if (lights == 1) {
        tw = 0.35 + 0.65 * pow(hash21(gc + floor(u_time * 3.0)), 2.0);
    } else if (lights == 2) {
        tw = 0.4 + 0.6 * (0.5 + 0.5 * sin(gc.x * 0.7 - u_time * 3.0));
    } else if (lights == 3) {
        tw = 0.45 + 0.55 * (0.5 + 0.5 * sin(u_time * 0.9));
    } else if (lights == 4) {
        tw = 1.0;                      // STATIC: no response at all
    } else if (lights == 5) {
        // EQ: each dot lights with the audio band of its region
        tw = 0.30 + 1.30 * u_z[zone];
    } else {
        tw = 0.75 + 0.25 * bp;         // PULSE
    }
    // each dot's own slow twinkle (staggered by its hash) — STATIC skips it
    if (lights != 4) {
        tw *= 0.80 + 0.20 * sin(u_time * (2.2 + 1.4 * h1) + h2 * 31.4);
    }
    float amp = mix(0.5, 1.0, clamp(u_amt[0] * 2.0, 0.0, 1.0));
    float lit;
    if (lights == 4) {
        lit = tw * amp;                // STATIC: audio does not touch dots
    } else if (lights == 5) {
        lit = tw * amp * (0.80 + 0.35 * rms);
    } else {
        lit = tw * amp * (0.82 + 0.55 * beatw + 0.30 * rms);
    }
    // dot visibility under the finale: DOT-DEATH blinks the whole
    // field out in three fades; MAZE-VICTORY leaves dots alone
    float finDot = 1.0;
    if (u_fin.x > 0.5 && u_fin.x < 1.5) finDot = finOn;

    col = mix(col, u_cpel * lit,
              smoothstep(psz + 0.05, psz - 0.01, pelD)
              * (1.0 - m0) * finDot);
    // rms halo: the whole pellet field glows as the music swells
    col += u_cpel * clamp(glow, 0.0, 1.0)
         * smoothstep(0.30, 0.10, pelD) * (1.0 - m0);
    col += u_cpel * (0.10 * rms + 0.22 * beatw) * smoothstep(psz + 0.10, psz, pelD) * (1.0 - m0);

    // ---- eat AFTERGLOW (dan, 2026-12-22): every consumed pellet cell
    // carries a heat stamp (u_trail, heat EAT_GLOW_HEAT); draw a soft
    // glowing SQUARE that fades over ~1.5s (age decay 1.6/s). Not
    // gated on pellet proximity — the cell is empty by definition.
    {
        float ag = 0.0;
        for (int ti = 0; ti < NTRAIL; ti++) {
            if (ti >= u_trail_n) break;
            vec4 t = u_trail[ti];
            float age = u_time - t.z;
            if (age < 0.0 || age > 1.5) continue;
            vec2 tc = t.xy + vec2(0.5);
            vec2 rp = gc - tc;
            // edges scaled by 0.8 (dan, 2026-12-22): 20% SMALLER
            // square afterglow, same fade timing.
            float am = smoothstep(0.336, 0.24,
                                  max(abs(rp.x), abs(rp.y)));
            // powered stamps (heat > 4.0) render as the large filled
            // circle below; clamp their square-term contribution so
            // the small square doesn't double on top of the disc.
            ag += am * exp(-age * 1.6) * min(t.w, 2.5);
            // POWERED eat stamp (heat > 4.0): a LARGE FILLED CIRCLE
            // around the consumed cell — the spectral-wake look
            // scaled up: soft-edged filled disc, ~0.9 cells radius,
            // fading on the same 1.5 s clock.
            if (t.w > 4.0) {
                float cd = length(gc - tc);
                col += vec3(0.55, 0.95, 1.00)
                     * smoothstep(0.90, 0.55, cd)
                     * exp(-age * 1.6) * 0.9;
            }
        }
        col += u_cpel * min(ag, 2.0);
    }

    col += mix(u_cpel, vec3(1.0), 0.4) * clamp(head * 2.2, 0.0, 2.5);
    col += u_cpel * glow * 0.35;
    col += wallCol * 0.012 * (0.3 + bp) * wallVis;

    // ---- power pellets: playful flashing, beat-swollen, rms halo ----
    // each pellet flashes in its own pattern, picked by its cell hash:
    // blink, chase-pulse, heartbeat, or strobe-on-beat.
    float pD = powerDist(gc);
    float pwsz = 0.33 + 0.06 * pow(clamp(u_beat, 0.0, 1.0), 1.4)
                      + 0.04 * clamp(u_rms, 0.0, 1.0);
    float pk = hash21(floor(gc) + 3.7);
    float phase = fract(u_time * (0.5 + 0.7 * hash21(floor(gc) + 9.1))
                        + pk * 7.0);
    float flashy;
    if (pk < 0.25) {            // blink on/off
        flashy = step(0.5, phase) * 0.55 + 0.45;
    } else if (pk < 0.5) {      // rising chase pulse
        flashy = 0.55 + 0.75 * pow(phase, 2.0);
    } else if (pk < 0.75) {     // double heartbeat
        float hb = abs(sin(phase * 6.2831));
        flashy = 0.55 + 0.65 * pow(hb, 3.0) * step(0.5, 1.0 - phase);
    } else {                    // strobe locked to the beat
        flashy = 0.5 + 0.9 * pow(clamp(u_beat, 0.0, 1.0), 1.2);
    }
    col = mix(col, mix(u_cpel, vec3(1.0), 0.35) * (1.1 * flashy),
              smoothstep(pwsz + 0.06, pwsz - 0.01, pD) * (1.0 - m0));
    col += u_cpel * (0.20 + 0.30 * flashy)
         * exp(-pD * pD * 9.0) * (1.0 - m0);

    // ---- chaser death-spins: each spins a 6-armed star fast and
    // shrinks slightly, at its frozen cell — drawn BEFORE the live
    // chasers so a live body would sit on top (they never coexist).
    for (int si = 0; si < 16; si++) {
        vec3 sp = u_spin[si];
        if (sp.z < 0.0) continue;
        float sage = sp.z;
        vec2 scp = gc - (floor(sp.xy + 0.5) + vec2(0.5));
        float sa = atan(scp.y, scp.x) - u_time * 11.0;
        float sr = (0.17 + 0.24 * pow(abs(cos(sa * 3.0)), 0.55))
                 * (1.0 - 0.25 * sage);
        float sm = 1.0 - smoothstep(sr, sr + 0.05, length(scp));
        // neutral white-grey spin: these chasers are no longer "live"
        // (fright dropped), the spin reads as their wind-down
        col = mix(col, vec3(0.92, 0.92, 0.88), sm);
        col += vec3(0.92, 0.92, 0.88) * 0.25
             * exp(-dot(scp, scp) * 24.0);
    }

    // ---- ghosts (EYE figure) with a ghostly trail ------------------
    // wisps first so bodies draw on top
    for (int i = 0; i < 32; i++) {
        if (i >= 32) break;
        vec4 tt = u_chtrail[i];
        float age = u_time - tt.z;
        if (age < 0.0 || age > 2.5) continue;
        float d = length(gc - (tt.xy + vec2(0.5)));
        int ti = int(tt.w + 0.5) % 4;
        vec3 tc = ti == 0 ? vec3(0.95, 0.15, 0.15)
                : ti == 1 ? vec3(0.95, 0.55, 0.80)
                : ti == 2 ? vec3(0.30, 0.90, 0.35)
                          : vec3(0.98, 0.90, 0.25);
        float fade = exp(-age * 1.8);
        col += tc * 0.30 * fade * exp(-d * d * 30.0);
    }
    for (int i = 0; i < 16; i++) {
        if (i >= u_chasers_n) break;
        vec4 ch = u_chasers[i];
        if (ch.w <= 0.5) continue;
        // snapped to the cell centre, same rule as the runner
        vec2 ccell = floor(ch.xy + 0.5);
        vec2 cp = gc - (ccell + vec2(0.5));
        float d = length(cp);
        float cz = ch.z;
        int ci = (cz >= 3.5) ? int(cz - 4.0) : int(cz + 0.5);
        bool flee = cz >= 3.5;
        vec3 cc = ci == 0 ? vec3(0.95, 0.15, 0.15)
                : ci == 1 ? vec3(0.95, 0.55, 0.80)
                : ci == 2 ? vec3(0.30, 0.90, 0.35)
                          : vec3(0.98, 0.90, 0.25);
        if (flee) {
            cc = vec3(0.25, 0.55, 1.00);   // FLEE: classic frightened blue
        }
        // SPIKE ghost: a rotating 6-armed star. All smoothsteps use
        // increasing edges — this driver miscompiles reversed edges
        // inside dynamic loops.
        float gsa = atan(cp.y, cp.x) - u_time * 4.0
                 * (flee ? -0.5 : 1.0);
        float gsr = 0.17 + 0.24 * pow(abs(cos(gsa * 3.0)), 0.55);
        float gm = 1.0 - smoothstep(gsr, gsr + 0.05, d);
        float gg = 0.35;
        col = mix(col, cc, gm);
        col += cc * gg * exp(-d * d * 24.0) * (1.0 - gm);
    }

    // ---- the cubes (hard SQUARE blocks that eat the dots) -----------
    // One cube at first; when a cube eats 50 pellets it splits and a
    // second cube takes its own route (u_cubes_n cubes, primary is
    // u_cube_primary). All share: body ~1.5 dots, an eat-pop
    // (u_cubeat 1->0), a travel stretch along the cube's dir angle and
    // a hot-white core.
    for (int cb_i = 0; cb_i < 24; cb_i++) {
        if (cb_i >= u_cubes_n) break;
        vec4 cb = u_cubes[cb_i];
        // cube centre: snap to the cell the sim has eaten (sim eats with
        // round(x)); pellets live at floor(c)+0.5. Drawing at the raw
        // fractional position put the cube half a cell behind its pellet.
        vec2 cbcell = floor(cb.xy + 0.5);
        vec2 cbrp = gc - (cbcell + vec2(0.5));      // cube-local
        float cbrd = length(cbrp);
        float cbinv = cb.z;
        // invincibility: the BODY shifts to a bright icy tint while the
        // shared power-pellet timer is running. Nothing else changes.
        vec3 cbrc = mix(u_cpel, vec3(1.0, 0.97, 0.90), 0.22)
                * 1.15
                * (1.0 + 0.35 * pow(clamp(u_beat, 0.0, 1.0), 1.5));
        if (cbinv > 0.5) {
            // invincible: icy body with a strong spectral bloom so it
            // reads at a glance against the normal cubes
            cbrc = mix(cbrc, vec3(0.55, 0.95, 1.00), 0.85) * 1.45;
        }
        // the primary cube gets a faint halo so it reads as "the one"
        if (cb_i == u_cube_primary) {
            cbrc *= 1.12;
        }
        float cbang = cb.w;                          // travel direction
        vec2 cbdir = vec2(cos(cbang), sin(cbang));
        vec2 cbperp = vec2(-cbdir.y, cbdir.x);
        float cbuu = dot(cbrp, cbdir);               // along travel
        float cbvv = dot(cbrp, cbperp);              // across
        float cbeat = u_cubeat[cb_i];
        float cbrun = clamp(u_cuberun[cb_i], 0.0, 1.0);
        // body motion: the eat-stretch, plus a RUN pulse while fleeing
        // (same stretch, pulsing so it reads as urgent footfall). The
        // mouth is closed while fleeing (the sim zeroes it), so the
        // stretch reads as a runner leaning into the sprint.
        float cbstretch = cbeat + 0.55 * cbrun;
        float cbescal = (1.0 + 0.55 * cbstretch) * 1.15; // along travel
        float cbecrsh = 1.0 / (1.0 + 0.45 * cbstretch);  // squash across
        // VICTORY: stay put and chomp happily left/right (no drift)
        float cbvic = u_cubevic[cb_i];
        float cbuu2 = dot(cbrp, cbdir);
        float cbvv2 = dot(cbrp, cbperp);
        vec2 cbq = vec2(cbuu2 / cbescal, cbvv2 / cbecrsh);
        float cbqd = length(cbq);
        float cbm = 0.0;                             // body mask
        // bigger, beat-pumped body; rms adds a gentle swell
        float cbR = 0.315 * (1.0 + 0.20 * pow(clamp(u_beat, 0.0, 1.0), 1.4)
                                 + 0.12 * clamp(u_rms, 0.0, 1.0));

        // SQUARE — hard block (the locked-in runner look)
        float cbsq = max(abs(cbq.x), abs(cbq.y));
        float cbsqm = smoothstep(cbR * 0.92 + 0.03, cbR * 0.92 - 0.02,
                                 cbsq);
        // CHARGED — rounded box SDF, same half-size so only the
        // corners soften (the sketch's rounded slab). Corner radius
        // is LARGE (0.38 of the half-size, per the reference) so the
        // charged form reads clearly rounder, not just chamfered.
        // Blended in by the invincible flag; blending keeps the
        // transition a dissolve rather than a pop when power runs
        // out.
        vec2 cbab = abs(cbq) - vec2(cbR * 0.92 - 0.34);
        float cbrdd = length(max(cbab, 0.0))
                    + min(max(cbab.x, cbab.y), 0.0) - 0.34;
        float cbrndm = smoothstep(0.03, -0.02, cbrdd);
        cbm = mix(cbsqm, cbrndm, clamp(cbinv, 0.0, 1.0));
        // body-interior mask WITHOUT the mouth carve: used to fill
        // the charged mouth white (painting over the carve).
        float cbinm = mix(1.0 - smoothstep(cbR * 0.92 - 0.03,
                                           cbR * 0.92 + 0.02, cbsq),
                          1.0 - smoothstep(-0.02, 0.03, cbrdd),
                          clamp(cbinv, 0.0, 1.0));
        // ---- chomp mouth -----------------------------------------
        // A square bite carved INTO the nose of the square (centre
        // just inside the body edge), driven by the sim's per-cube
        // chomp value: it opens on each pellet and CLOSES again until
        // the next pellet, so a run of pellets reads one chomp per
        // dot. Carving the mask (rather than tinting) keeps it visible
        // on the bright invincible body too.
        float open_f = clamp(u_cubemouth[cb_i], 0.0, 1.0);
        float wfill = 0.0;    // staged charged-mouth white (applied below)
        // Mouth carved in NORMALISED body space (cbq): the visible
        // edge sits at cbR*0.92 there regardless of the eat/run
        // stretch. Carving in raw coords sank the bite INSIDE the
        // stretched body — invisible whenever the runner moved fast
        // along its axis (the disappearing-mouth bug). The hot lip
        // is localized to the mouth tip (the old half-plane version
        // washed half the screen grey while powered).
        float mpush = cbR * 0.92 + 4.0 / 900.0 * u_cell;
        float mh = 0.11;        // mouth half-size (across travel)
        if (cbinv > 0.5) {
            // POWERED MOUTH: same nose-anchor as the normal mouth —
            // the bite centre rides just outside the body edge
            // (cbR*0.92), so it visibly overlaps the body whether or
            // not the runner is stretched. Kept BIGGER across travel
            // (mh 0.16 vs 0.11) so it reads through the bloom.
            mpush = cbR * 0.92 + 4.0 / 900.0 * u_cell;
            mh = 0.16;
        }
        if (cbvic >= 0.0) {
            // VICTORY: the body stays centred in its cell and the
            // mouth chomps happily, alternating LEFT and RIGHT — in
            // WORLD axes (raw cbrp), not travel axes: the travel-
            // axis version made vertically-heading runners waggle
            // up/down instead. Thresholds assume the victory pose is
            // unstretched (the runners hold their spot), so raw cell
            // coords match the normalized body space.
            float vph = cbvic * 9.5;
            float side = sin(vph) >= 0.0 ? 1.0 : -1.0;
            float open_v = abs(sin(vph));
            float vmouth = 1.0 - smoothstep(0.11, 0.15,
                                            max(abs(cbrp.x
                                                    - side * mpush),
                                                abs(cbrp.y)));
            cbm *= 1.0 - vmouth * open_v;
        } else {
            vec2 mbp = vec2(cbq.x - mpush, cbq.y);
            float mrad = max(abs(mbp.x), abs(mbp.y));
            float mouth = 1.0 - smoothstep(mh, mh + 0.03, mrad);
            cbm *= 1.0 - mouth * open_f;
            wfill = 0.0;
            if (cbinv > 0.5) {
                // WHITE MOUTH (charged): the bite is FILLED bright
                // white instead of carved dark — the sketch's pale
                // mouth block. The fill is STAGED here and applied
                // AFTER the body colour lands below (painting it
                // here was overwritten by the body mix — the reason
                // the powered mouth never showed).
                vec2 wmq = vec2(cbq.x - (mpush + 0.03), cbq.y);
                float wmrad = max(abs(wmq.x), abs(wmq.y));
                wfill = smoothstep(mh + 0.04, mh - 0.04, wmrad)
                      * open_f * cbinm;
            } else {
                // DARK THROAT (normal): tint the carve's inner floor
                // to near black so the open bite reads as a HOLE,
                // not a subtle notch. Applied via mix before the
                // body colour lands on top (the body mask now has
                // the carve cut out, so this shows through).
                col = mix(col, vec3(0.01, 0.02, 0.03),
                          mouth * open_f * 0.9);
            }
        }
        // thin live rim so the shape reads without washing to white
        // thin live rim so the shape reads without washing to white
        float cbrim = exp(-pow((cbqd - (cbR * 0.95)) / 0.09, 2.0)) * 0.35;
        // eat-pop: a quick swallow-flash on the body (no ring trail).
        col = mix(col, cbrc * (1.0 + 0.55 * cbeat), clamp(cbm, 0.0, 1.0));
        // NOTE: the charged WHITE MOUTH is applied at the END of this
        // loop iteration (after the bloom below) — every earlier
        // placement was overwritten or washed out.
        col += cbrc * cbrim * (1.0 + 0.8 * cbeat);
        col += vec3(1.0, 0.98, 0.94) * (0.30 + 0.35 * cbeat)
             * smoothstep(0.09, 0.01, cbqd) * (1.0 - 0.4 * cbinv);
        // invincible: big icy bloom around the whole cube (contrast
        // boost) — strengthened: wider soft halo + brighter ring.
        // Purely radial (gaussians), so it cannot flood the screen.
        if (cbinv > 0.5) {
            float pulse = 0.85 + 0.35 * sin(u_time * 9.0);
            // HALO ONLY: the wide outer gaussian stays, the centre
            // flood term is gone — the screenshot showed the centre
            // term washing the body to white, erasing the white
            // mouth (white on white) and desaturating the icy body.
            col += vec3(0.55, 0.95, 1.00) * pulse
                 * 1.85 * exp(-pow((cbqd - cbR) / 0.14, 2.0));
        }
        // charged WHITE MOUTH: the very last paint of the iteration —
        // after body, rim, eat-flash and bloom — screen-blended so it
        // reads as a solid white bite through any of it. Masked by
        // the body interior (cbinm) so it stays inside the body.
        col = vec3(1.0) - (vec3(1.0) - col)
            * (1.0 - clamp(wfill, 0.0, 1.0));
    }

    // ---- powered spectral wake (dan, 2026-12-22): RESTORED +
    // STRENGTHENED. The invTrail field accumulates the icy tint
    // behind every powered runner; scale it up so a powered chomper
    // leaves a clearly visible comet of spectral ice.
    col += itg * 2.2;

    // ---- deaths: the runner deflates; the ghost bursts into sparks --
    for (int di = 0; di < 8; di++) {
        if (di >= u_dying_n) break;
        vec4 dy = u_dying[di];
        if (dy.z < 0.0) continue;
        float ph = clamp(dy.z / 0.5, 0.0, 1.0);
        if (ph >= 1.0) continue;
        // snapped to the cell centre, same as living cubes
        vec2 dcell = floor(dy.xy + 0.5);
        vec2 drp = gc - (dcell + vec2(0.5));
        vec3 dc = dy.w > 0.5
            ? vec3(0.25, 0.55, 1.00)                       // ghost burst
            : mix(u_cpel, vec3(1.0, 0.97, 0.90), 0.22) * 1.3;
        if (dy.w > 1.5) {
            // IMPACT: powered runner smashes a fearless ghost — a
            // double shockwave ring + sparks in the runner colour.
            // No deflate: the runner survives.
            float rr = 0.10 + ph * 0.85;
            col += dc * exp(-pow((length(drp) - rr) / 0.10, 2.0))
                 * (1.0 - ph) * 1.5;
            float rr2 = 0.05 + ph * 1.25;
            col += dc * exp(-pow((length(drp) - rr2) / 0.14, 2.0))
                 * (1.0 - ph) * (1.0 - ph) * 0.9;
            float fa = dy.x * 0.913 + dy.y * 1.317;
            for (int sp = 0; sp < 8; sp++) {
                float a2 = fa + float(sp) * 0.785;
                vec2 sv = vec2(cos(a2), sin(a2))
                        * (0.2 + 1.0 * ph * (0.55 + 0.45
                           * fract(sin(fa * 12.9 + float(sp) * 4.7) * 91.7)));
                float sd = length(drp - sv);
                float spark = exp(-sd * sd * 130.0) * (1.0 - ph);
                col += vec3(1.0, 0.98, 0.94) * spark * 1.2;
            }
        } else if (dy.w > 0.5) {
            // GHOST: an expanding burst ring plus flying sparks that
            // each fly outward on their own hash angle and fade out —
            // NOW PLUS A COLOUR SQUARE-SHATTER (dan, 2026-12-22): the
            // ghost bursts into ~16 tumbling squares in its PALETTE
            // colour (encoded in kind's fraction: 1.0C fearless,
            // 1.5C frightened), icy FRIGHT BLUE when it died afraid.
            // Same procedural scheme as the runner shatter: hash
            // (cell)+index, no new uniforms.
            float rr = 0.15 + ph * 0.95;
            float ring = exp(-pow((length(drp) - rr) / 0.12, 2.0));
            col += dc * ring * (1.0 - ph) * 1.4;
            float fa = dy.x * 0.913 + dy.y * 1.317;
            for (int sp = 0; sp < 8; sp++) {
                float a2 = fa + float(sp) * 0.785;
                vec2 sv = vec2(cos(a2), sin(a2))
                        * (0.2 + 1.1 * ph * (0.55 + 0.45
                           * fract(sin(fa * 12.9 + float(sp) * 4.7) * 91.7)));
                float sd = length(drp - sv);
                float spark = exp(-sd * sd * 130.0) * (1.0 - ph);
                col += dc * spark * 1.5;
            }
            // decode kind: whole part 1.0 = fearless / 1.5 = afraid;
            // fraction's hundredths = palette index 0..3
            float cidx = floor((fract(dy.w) * 100.0) + 0.5);
            int ci = int(clamp(cidx, 0.0, 3.0));
            // palette order: 0 red, 1 pink, 2 green, 3 yellow
            vec3 shardc = ci == 0 ? vec3(0.95, 0.15, 0.15)
                        : ci == 1 ? vec3(0.95, 0.55, 0.80)
                        : ci == 2 ? vec3(0.30, 0.90, 0.35)
                                  : vec3(0.98, 0.90, 0.25);
            if (dy.w >= 1.45 && dy.w < 1.55)
                shardc = vec3(0.55, 0.95, 1.00);   // FRIGHT BLUE
            for (int shq = 0; shq < 16; shq++) {
                float fa2 = dy.x * 0.913 + dy.y * 1.317
                          + float(shq) * 2.399;
                float spd = 0.55 + 0.85
                          * fract(sin(fa2 * 12.9898) * 43758.5453);
                vec2 sv = vec2(cos(fa2), sin(fa2))
                        * (0.10 + spd * ph * 1.15);
                sv.y -= ph * ph * 0.18;
                vec2 sq = drp - sv;
                float ssz = 0.105 * (1.0 - 0.35 * ph);
                float ca = cos(fa2 + ph * 5.0);
                float sa2 = sin(fa2 + ph * 5.0);
                vec2 rq = vec2(sq.x * ca - sq.y * sa2,
                               sq.x * sa2 + sq.y * ca);
                float smq = smoothstep(ssz, ssz - 0.025,
                                       max(abs(rq.x), abs(rq.y)));
                col += shardc * smq * (1.0 - ph * ph) * 2.0;
            }
        } else if (dy.w > 2.5) {
            // POWER-LOSS AFTER-IMAGE (kind 3): a translucent icy
            // silhouette where the runner's power ran out. Holds for
            // ~0.5 s, then fades and shrinks over the remaining life
            // (~1.5 s total). Subtle by design — it marks the spot,
            // it doesn't light the room.
            float pha = clamp(dy.z / 1.5, 0.0, 1.0);   // 0..1 over 1.5 s
            float ftail = smoothstep(0.33, 1.0, pha);  // 0 held, 1 gone
            float fade = 1.0 - ftail;
            float sc2 = 1.0 - 0.45 * ftail;            // 1.0 -> 0.55
            vec2 aq = drp / max(sc2, 0.05);
            float am = smoothstep(0.34, 0.27, length(aq));
            col = mix(col, vec3(0.55, 0.95, 1.00),
                      am * 0.30 * fade);
            col += vec3(0.55, 0.95, 1.00) * 0.35 * fade
                 * exp(-pow((length(drp) - 0.33) / 0.05, 2.0));
        } else {
            // RUNNER: the old deflate, flashburst, shockwave ring —
            // NOW PLUS A SQUARE-SHATTER (dan, 2026-12-22): the body
            // breaks into ~18 LARGE squares that fly outward, tumble,
            // and fade. The shards are the dominant effect: the
            // flash/ring are damped so they don't bury the debris
            // (v1 lesson: 0.055-cell shards under a 1.6 flash were
            // effectively invisible).
            float sc = 1.0 - ph * ph;
            vec2 dq = vec2(drp.x / max(sc, 0.04),
                           drp.y / max(sc * sc, 0.03));
            float dm = smoothstep(0.37, 0.30, length(dq));
            col = mix(col, dc, clamp(dm, 0.0, 1.0) * (1.0 - ph * 0.4));
            col += dc * 0.5 * exp(-dot(drp, drp) * 18.0);
            float fl = (1.0 - ph) * (1.0 - ph);
            col += vec3(1.0, 0.98, 0.94) * fl * 0.7
                 * exp(-dot(drp, drp) * 5.0);
            float rw = 0.1 + ph * 1.1;
            col += dc * exp(-pow((length(drp) - rw) / 0.14, 2.0))
                 * (1.0 - ph) * 0.55;
            // square shatter: 18 big shards over DEATH_ANIM_S (0.5 s)
            for (int shq = 0; shq < 18; shq++) {
                float fa = dy.x * 0.913 + dy.y * 1.317
                         + float(shq) * 2.399;         // golden-angle
                float spd = 0.55 + 0.85
                          * fract(sin(fa * 12.9898) * 43758.5453);
                vec2 sv = vec2(cos(fa), sin(fa))
                        * (0.10 + spd * ph * 1.15);   // outward flight
                // slight downward sag: shards are debris, not sparks
                sv.y -= ph * ph * 0.18;
                vec2 sq = drp - sv;
                // tumbling: shrink with age, rotate via a skew matrix
                float ssz = 0.115 * (1.0 - 0.35 * ph);
                float ca = cos(fa + ph * 5.0);
                float sa2 = sin(fa + ph * 5.0);
                vec2 rq = vec2(sq.x * ca - sq.y * sa2,
                               sq.x * sa2 + sq.y * ca);
                float smq = smoothstep(ssz, ssz - 0.025,
                                       max(abs(rq.x), abs(rq.y)));
                col += dc * smq * (1.0 - ph * ph) * 2.0;
            }
        }
    }

    col *= MASTER_GAIN_PLACEHOLDER;
    col = col / (1.0 + SHLD * max(max(col.r, col.g), col.b));
    frag = vec4(clamp(col, vec3(0.0), vec3(CEIL)), 1.0);
}
""".replace("MASTER_GAIN_PLACEHOLDER", str(MASTER_GAIN))


def hsv(h, s, v):
    """Python-side hsv->rgb for RANDOM palette (mirrors GLSL hsv)."""
    k = [((kk + h * 6.0) % 6.0) for kk in (5.0, 3.0, 1.0)]
    clamped = [max(0.0, min(1.0, min(kk, 4.0 - kk))) for kk in k]
    return tuple(v - v * s * c for c in clamped)


def rgb_to_hsv(rgb):
    r, g, b = rgb
    mx = max(r, g, b)
    mn = min(r, g, b)
    v = mx
    d = mx - mn
    s = 0.0 if mx <= 1e-9 else d / mx
    if d <= 1e-9:
        return 0.0, s, v
    if mx == r:
        h = ((g - b) / d) % 6.0
    elif mx == g:
        h = (b - r) / d + 2.0
    else:
        h = (r - g) / d + 4.0
    return h / 6.0, s, v


def hue_shift_rgb(rgb, dh):
    """Rotate an RGB colour's hue by dh (0..1 turns); s/v unchanged."""
    if dh == 0.0:
        return tuple(rgb)
    h, s, v = rgb_to_hsv(rgb)
    return hsv((h + dh) % 1.0, s, v)


# ---- maze generation on the lane lattice ------------------------------------
#
# Corridor "lanes" occupy odd grid coords; everything else is wall.
# Node (lx, ly) -> cell (lx*2+1, ly*2+1); edges pass through the cell
# between. Randomized DFS spanning tree + loop openings = classic pac
# maze. Parity forbids pinches and 2x2 dot blobs by construction.

def _lane_grid_size(lanes_x, aspect):
    """Grid rows for a maze of lanes_x cell-columns that fills the
    screen: the screen shows aspect*gh cells across, so gh should be
    as close as possible to lanes_x / aspect. EVEN, to match the lane
    lattice parity (lanes on even world coords)."""
    best = 6
    best_err = 1e9
    for lanes_y in range(3, 40):
        gh = 2 * lanes_y
        err = abs(aspect * gh - lanes_x)
        if aspect * gh > lanes_x + 2:
            break
        if err < best_err:
            best_err = err
            best = gh
    return best


def _dfs_span(grid, gx0, gy0, gw, gh, lanes_x, lanes_y):
    """DFS spanning tree over lane nodes for a chunk whose cell
    rectangle is [gx0, gx0+gw) x [gy0, gy0+gh). Lanes sit on EVEN
    coords in the world (parity preserved across chunks): node (lx, ly)
    -> cell (gx0 + lx*2, gy0 + ly*2). Writes corridor cells into grid."""
    def node_cell(lx, ly):
        return (gx0 + lx * 2, gy0 + ly * 2)
    sx, sy = 0, 0
    grid[node_cell(sx, sy)] = 0
    stack = [(sx, sy)]
    visited = {(sx, sy)}
    while stack:
        lx, ly = stack[-1]
        nbrs = []
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = lx + dx, ly + dy
            if 0 <= nx < lanes_x and 0 <= ny < lanes_y \
                    and (nx, ny) not in visited:
                nbrs.append((nx, ny, dx, dy))
        if not nbrs:
            stack.pop()
            continue
        nx, ny, dx, dy = random.choice(nbrs)
        cx, cy = node_cell(lx, ly)
        grid[(cx + dx, cy + dy)] = 0        # edge cell
        grid[node_cell(nx, ny)] = 0         # node cell
        visited.add((nx, ny))
        stack.append((nx, ny))
    # loop openings: knock ~1 in 6 walls between adjacent nodes open
    for lx in range(lanes_x):
        for ly in range(lanes_y):
            if random.random() > 0.17:
                continue
            for dx, dy in ((1, 0), (0, 1)):
                nx, ny = lx + dx, ly + dy
                if not (0 <= nx < lanes_x and 0 <= ny < lanes_y):
                    continue
                cx, cy = node_cell(lx, ly)
                grid[(cx + dx, cy + dy)] = 0


# stitch seam helpers: for a new chunk adjacent to existing maze on a
# side, pick corridor rows/cols in the OLD region near the seam and
# open the bridging cells into the new chunk.
def _stitch_vertical(grid, gx0, gy0, gw, gh, side):
    """Chunk is to the RIGHT (side='right', old at gx0-1) or LEFT
    (side='left', old at gx0+gw) of existing maze."""
    if side == "right":
        anchor = gx0 - 2        # old chunk's last lane column
        bridge = gx0 - 1
        first = gx0             # new chunk's first lane column
    else:
        anchor = gx0 + gw + 1   # old chunk's first lane column
        bridge = gx0 + gw
        first = gx0 + gw - 1
    rows = [y for y in range(gy0, gy0 + gh, 2)
            if grid.get((anchor, y), 1) == 0]
    chosen = []
    last = -99
    for y in rows:
        if y - last >= 4:
            chosen.append(y)
            last = y
    if not chosen and rows:
        chosen = rows[:1]
    for y in chosen:
        grid[(bridge, y)] = 0
        grid[(first, y)] = 0


def _stitch_horizontal(grid, gx0, gy0, gw, gh, side):
    """Chunk is ABOVE (side='up') or BELOW (side='down') existing."""
    if side == "up":
        anchor = gy0 - 2
        bridge = gy0 - 1
        first = gy0
    else:
        anchor = gy0 + gh + 1
        bridge = gy0 + gh
        first = gy0 + gh - 1
    cols = [x for x in range(gx0, gx0 + gw, 2)
            if grid.get((x, anchor), 1) == 0]
    chosen = []
    last = -99
    for x in cols:
        if x - last >= 4:
            chosen.append(x)
            last = x
    if not chosen and cols:
        chosen = cols[:1]
    for x in chosen:
        grid[(x, bridge)] = 0
        grid[(x, first)] = 0


def _carve_region(grid, gx0, gy0, gw, gh, stitch=None):
    """Carve lanes into the cell rectangle [gx0, gx0+gw) x [gy0, gy0+gh).
    stitch: None (standalone region) or one of 'right'/'left'/'up'/
    'down' naming the side on which EXISTING maze borders this chunk."""
    lanes_y = (gh + 1) // 2
    lanes_x = (gw + 1) // 2
    if lanes_x < 1 or lanes_y < 1:
        return
    _dfs_span(grid, gx0, gy0, gw, gh, lanes_x, lanes_y)
    if stitch == "right" or stitch == "left":
        _stitch_vertical(grid, gx0, gy0, gw, gh, stitch)
    elif stitch == "up" or stitch == "down":
        _stitch_horizontal(grid, gx0, gy0, gw, gh, stitch)


def _has_pillar(grid, gx0, gy0, gw, gh):
    """True if any interior wall pillar (a lone wall cell fully enclosed
    by corridor) remains in the chunk — WPWPW / W(PPP)W configurations.
    The lane lattice guarantees these are impossible on odd coords, but
    even-column islands at chunk borders can slip through."""
    for x in range(gx0, gx0 + gw):
        for y in range(gy0, gy0 + gh):
            if grid.get((x, y), 1) != 1:
                continue
            if (grid.get((x - 1, y), 1) == 0
                    and grid.get((x + 1, y), 1) == 0
                    and grid.get((x, y - 1), 1) == 0
                    and grid.get((x, y + 1), 1) == 0):
                return True
    return False


def _remove_interior_pillars(grid, gx0, gy0, gw, gh):
    """Remove single-cell wall pillars surrounded by corridor on all
    four sides (WPWPW): they become corridor.

    NO connectivity re-check: turning a wall cell into corridor can
    only ADD path, never remove one, so it cannot split the maze.
    An earlier version ran a full-grid BFS for EVERY candidate — on a
    grown 176x128 world that was 331 x 8 ms = ~3 s inside _gen_maze,
    the 6-15 s "watchdog" stalls the app hit on TEMPO re-rolls.
    Iterate until no new pillars appear (clearing a pillar can expose
    another wall cell as a pillar); each pass is a cheap grid scan."""
    changed = True
    passes = 0
    while changed and passes < 8:
        changed = False
        passes += 1
        for x in range(gx0, gx0 + gw):
            for y in range(gy0, gy0 + gh):
                if grid.get((x, y), 1) != 1:
                    continue
                if (grid.get((x - 1, y), 1) == 0
                        and grid.get((x + 1, y), 1) == 0
                        and grid.get((x, y - 1), 1) == 0
                        and grid.get((x, y + 1), 1) == 0):
                    grid[(x, y)] = 0
                    changed = True
    return grid


def _is_bad_block(grid, x, y):
    """True when the 2x2 block with top-left (x, y) breaks the maze
    rules: 4 corridors (PP/PP) or a diagonal pinch (WP/PW)."""
    v = (grid.get((x, y), 1), grid.get((x + 1, y), 1),
         grid.get((x, y + 1), 1), grid.get((x + 1, y + 1), 1))
    n = v.count(0)
    if n == 4:
        return True
    if n == 2 and ((v[0] == 0 and v[3] == 0) or (v[1] == 0 and v[2] == 0)):
        return True
    return False


def _corridor_connected(grid):
    """True when all corridor cells form a single 4-connected region."""
    start = None
    total = 0
    for k, v in grid.items():
        if v == 0:
            total += 1
            if start is None:
                start = k
    if start is None:
        return True
    seen = {start}
    stack = [start]
    while stack:
        cx, cy = stack.pop()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            m = (cx + dx, cy + dy)
            if m not in seen and grid.get(m, 1) == 0:
                seen.add(m)
                stack.append(m)
    return len(seen) == total


def _swap_connected(grid, L, cap=TEMPO_FLOOD_CAP):
    """Cheap post-swap connectivity check for a TEMPO lane-link swap.

    Opening wall cell W never disconnects the maze (it only adds
    edges; W's lane-square neighbour is corridor-connected by
    invariant). So only the CLOSED cell L matters: L's open
    neighbours must stay mutually reachable WITHOUT passing through
    L. Floods from one neighbour looking for the others, early-
    exiting the moment the second neighbour is reached — tens of
    cells typically, versus ~22 ms for a full-grid BFS.
    """
    neigh = [(L[0] + 1, L[1]), (L[0] - 1, L[1]),
             (L[0], L[1] + 1), (L[0], L[1] - 1)]
    opens = [n for n in neigh if grid.get(n, 1) == 0]
    if len(opens) <= 1:
        # closing L removes at most one corridor cell: with 0 or 1
        # remaining neighbours it cannot join two distinct regions
        return True
    want = set(opens[1:])
    seen = {opens[0]}
    stack = [opens[0]]
    steps = 0
    while stack:
        cx, cy = stack.pop()
        for m in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1),
                  (cx, cy - 1)):
            if m not in seen and grid.get(m, 1) == 0:
                if m in want:
                    want.discard(m)
                    if not want:
                        return True
                seen.add(m)
                stack.append(m)
        steps += 1
        if steps > cap:
            # flood exceeded the cap: treat as connected rather than
            # burning the frame on a pathological case (see
            # TEMPO_FLOOD_CAP note)
            return True
    return not want


def _ring_reachable(grid, ring):
    """True when every corridor cell in `ring` is mutually reachable in
    grid. Used by _stamp_blocks instead of a full-grid BFS: a flood is
    cut off the moment the last ring cell is found, so it explores a
    local neighbourhood (tens of cells) instead of the whole world
    (20k+ cells at 224x176, ~22 ms per call)."""
    if len(ring) <= 1:
        return True
    want = set(ring)
    start = want.pop()
    seen = {start}
    q = [start]
    i = 0
    while i < len(q):
        cx, cy = q[i]
        i += 1
        for m in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if m in seen:
                continue
            if m in want:
                want.discard(m)
                if not want:
                    return True
            if grid.get(m, 1) == 0:
                seen.add(m)
                q.append(m)
    return False


def _fix_pinches(grid, gw, gh):
    """Resolve diagonal pinches (two wall cells touching corner to
    corner, WP/PW): open ONE of the two touching wall cells so the
    corner can round. Opening is safe when it neither creates a 2x2
    open block nor disconnects the corridor; if it does, open the
    OTHER cell instead; if both fail, leave the pinch (visual only).

    FRAME CELLS ARE NEVER OPENED: the sealed outer ring is wall
    by construction (warp gaps are carved deliberately, after the
    seal) — a pinch fix that popped a border cell open left a
    border corridor cell that could host a pellet (the half-tile
    pellet bug beside the warp gap in TEMPO). A border cell in the
    pinch candidate list is skipped, same as the reconnect guard."""
    for (x, y) in list(grid.keys()):
        if grid.get((x, y), 1) != 1 or x >= gw - 1 or y >= gh - 1:
            continue
        a, b = grid.get((x + 1, y), 1), grid.get((x, y + 1), 1)
        c, d = grid.get((x + 1, y + 1), 1), grid.get((x, y), 1)
        if (c, d, a, b) != (0, 1, 1, 0) and (a, b, c, d) != (0, 1, 1, 0):
            continue
        # pinch: diagonally opposite walls in this 2x2
        diag = [(x, y), (x + 1, y + 1)] if d == 1 else \
               [(x + 1, y), (x, y + 1)]

        def _frame(cell):
            cx, cy = cell
            return cx <= 0 or cy <= 0 or cx >= gw - 1 or cy >= gh - 1

        diag = [cell for cell in diag if not _frame(cell)]
        random.shuffle(diag)
        for wall in diag:
            grid[wall] = 0
            ok = True
            for jx in range(x - 1, x + 2):
                for jy in range(y - 1, y + 2):
                    if _is_bad_block(grid, jx, jy):
                        ok = False
                        break
                if not ok:
                    break
            if ok and not _corridor_connected(grid):
                ok = False
            if ok:
                break
            grid[wall] = 1


def _stamp_blocks(grid, gx0, gy0, gw, gh, tries=6):
    """With a small chance, convert a rectangle of corridors into a
    solid wall block (2x2 .. 3x3), merging with adjacent walls. The
    block is only kept when the maze still satisfies its rules: one
    connected corridor region, no 2x2 dot blob, no diagonal pinch."""
    if gw < 6 or gh < 6:
        return
    for _ in range(tries):
        bw = random.choice((2, 2, 3, 3))
        bh = random.choice((2, 2, 3, 3))
        bx = random.randrange(gx0 + 1, gx0 + gw - bw - 1)
        by = random.randrange(gy0 + 1, gy0 + gh - bh - 1)
        cells = [(bx + i, by + j)
                 for i in range(bw) for j in range(bh)]
        # the block must take out at least some corridor, or it is a no-op
        if all(grid.get(c, 1) == 1 for c in cells):
            continue
        saved = {c: grid.get(c, 1) for c in cells}
        for c in cells:
            grid[c] = 1
        ok = True
        # the block's rim (and interior) must not create a bad 2x2
        for jx in range(bx - 1, bx + bw):
            for jy in range(by - 1, by + bh):
                if _is_bad_block(grid, jx, jy):
                    ok = False
                    break
            if not ok:
                break
        if ok:
            # ring reachability instead of a full-grid BFS: walling the
            # block disconnects the maze iff the block's own corridor
            # neighbours end up in different components.
            ring = set()
            for (bx2, by2) in cells:
                for m in ((bx2 + 1, by2), (bx2 - 1, by2),
                          (bx2, by2 + 1), (bx2, by2 - 1)):
                    if grid.get(m, 1) == 0:
                        ring.add(m)
            if not _ring_reachable(grid, ring):
                ok = False
        if not ok:
            for c, v in saved.items():
                grid[c] = v


def _gen_maze(gw, gh):
    """Fresh maze of gw x gh cells (origin at 0,0) on the lane lattice."""
    grid = {(x, y): 1 for x in range(gw) for y in range(gh)}
    _carve_region(grid, 0, 0, gw, gh)
    _stamp_blocks(grid, 0, 0, gw, gh)
    _remove_interior_pillars(grid, 0, 0, gw, gh)
    return grid


def _corridor_components(grid):
    """All 4-connected corridor regions, largest first."""
    seen = set()
    comps = []
    for k, v in grid.items():
        if v != 0 or k in seen:
            continue
        comp = []
        st = [k]
        seen.add(k)
        while st:
            c = st.pop()
            comp.append(c)
            cx, cy = c
            for n in ((cx + 1, cy), (cx - 1, cy),
                      (cx, cy + 1), (cx, cy - 1)):
                if n not in seen and grid.get(n, 1) == 0:
                    seen.add(n)
                    st.append(n)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    return comps


def _reconnect_after_seal(grid, window=None):
    """Merge every corridor component into the largest one by carving
    a wall cell that touches two different components. The lane
    lattice keeps walls between corridors 1 cell thick, so one opening
    merges a pocket; a few passes cover thicker seams. window=(x0,y0,
    x1,y1) restricts the search to that rectangle (extension slices
    keep this O(chunk) instead of O(world))."""
    x0 = y0 = x1 = y1 = None
    if window is not None:
        x0, y0, x1, y1 = window
    for _pass in range(4):
        comps = _corridor_components(grid)
        if len(comps) <= 1:
            return
        mset = set(comps[0])
        merged = False
        for comp in comps[1:]:
            cset = set(comp)
            # BFS through WALL cells from the pocket outward until a
            # wall cell also touches the main component; carve the
            # whole path. (Single-carve bridging failed on 1-cell
            # pockets whose surrounding walls all touch only the
            # pocket — those need a 2-deep tunnel.)
            def interior_wall(c):
                if grid.get(c, 1) != 1:
                    return False
                x, y = c
                # frame cells never get carved: any 4-neighbour
                # outside the stored rectangle marks the border ring
                return all((x + dx, y + dy) in grid
                           for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
            prev = {}
            frontier = []
            for (cx, cy) in cset:
                for n in ((cx + 1, cy), (cx - 1, cy),
                          (cx, cy + 1), (cx, cy - 1)):
                    if n not in prev and interior_wall(n):
                        if x0 is not None and not (x0 <= n[0] <= x1
                                                   and y0 <= n[1] <= y1):
                            continue
                        prev[n] = (cx, cy)
                        frontier.append(n)
            hits = []
            while frontier and not hits:
                nxt = []
                for w in frontier:
                    adj = [(w[0] + 1, w[1]), (w[0] - 1, w[1]),
                           (w[0], w[1] + 1), (w[0], w[1] - 1)]
                    if any(n in mset and grid.get(n, 1) == 0 for n in adj):
                        hits.append(w)
                        continue
                    for n in adj:
                        if n not in prev and interior_wall(n):
                            if (x0 is not None
                                    and not (x0 <= n[0] <= x1
                                             and y0 <= n[1] <= y1)):
                                continue
                            prev[n] = w
                            nxt.append(n)
                frontier = nxt
            if hits:
                w = hits[0]
                path = [w]
                while w in prev:
                    w = prev[w]
                    path.append(w)
                for c in path:
                    grid[c] = 0
                mset |= cset
                mset.update(path)
                merged = True
        if not merged:
            return


def _seal_borders(grid, gw, gh, sides="lrtb"):
    """Solid outer frame: wall every corridor cell on the given sides
    ('l' x=0, 'r' x=gw-1, 't' y=gh-1, 'b' y=0). The odd far edges are
    already wall by lattice parity, so in practice this seals the
    near lanes. Pockets cut off by the seal are re-linked (see
    _reconnect_after_seal). Call BEFORE dots/pellets are (re)derived."""
    edge = []
    if "b" in sides:
        edge += [(x, 0) for x in range(gw)]
    if "t" in sides:
        edge += [(x, gh - 1) for x in range(gw)]
    if "l" in sides:
        edge += [(0, y) for y in range(gh)]
    if "r" in sides:
        edge += [(gw - 1, y) for y in range(gh)]
    changed = False
    for c in edge:
        if grid.get(c, 1) == 0:
            grid[c] = 1
            changed = True
    if changed:
        _reconnect_after_seal(grid)


def _seal_bottom_strip(grid, x0, x1, gh):
    """SIDESCROLL: seal the bottom frame row for columns [x0, x1)
    (a freshly extended chunk), with a LOCAL reconnect so per-slice
    cost stays O(chunk)."""
    changed = False
    for x in range(x0, x1):
        if grid.get((x, 0), 1) == 0:
            grid[(x, 0)] = 1
            changed = True
    if changed:
        _reconnect_after_seal(grid, window=(x0 - 2, 0, x1 + 1, 6))


def _extend_right(grid, gw, gh, add_cols):
    """Append add_cols cell columns at x = gw.., stitched to the
    existing corridor at the right edge. Returns (grid, new_width)."""
    ng = dict(grid)
    for x in range(gw, gw + add_cols):
        for y in range(gh):
            ng[(x, y)] = 1
    _carve_region(ng, gw, 0, add_cols, gh, stitch="right")
    _stamp_blocks(ng, gw, 0, add_cols, gh)
    _remove_interior_pillars(ng, gw, 0, add_cols, gh)
    return ng, gw + add_cols


def _extend_left(grid, gw, gh, add_cols):
    """Prepend add_cols cell columns; all x coordinates shift right by
    add_cols (the caller shifts dots/feeder/camera). Returns new grid
    and new width."""
    ng = {}
    for (x, y), v in grid.items():
        ng[(x + add_cols, y)] = v
    for x in range(add_cols):
        for y in range(gh):
            ng[(x, y)] = 1
    _carve_region(ng, 0, 0, add_cols, gh, stitch="left")
    _stamp_blocks(ng, 0, 0, add_cols, gh)
    _remove_interior_pillars(ng, 0, 0, add_cols, gh)
    return ng, gw + add_cols


def _extend_up(grid, gw, gh, add_rows):
    """Append add_rows cell rows at y = gh.. Returns (grid, new_h)."""
    ng = dict(grid)
    for y in range(gh, gh + add_rows):
        for x in range(gw):
            ng[(x, y)] = 1
    _carve_region(ng, 0, gh, gw, add_rows, stitch="up")
    _stamp_blocks(ng, 0, gh, gw, add_rows)
    _remove_interior_pillars(ng, 0, gh, gw, add_rows)
    return ng, gh + add_rows


def _extend_down(grid, gw, gh, add_rows):
    """Prepend add_rows cell rows; all y shift up by add_rows."""
    ng = {}
    for (x, y), v in grid.items():
        ng[(x, y + add_rows)] = v
    for y in range(add_rows):
        for x in range(gw):
            ng[(x, y)] = 1
    _carve_region(ng, 0, 0, gw, add_rows, stitch="down")
    _stamp_blocks(ng, 0, 0, gw, add_rows)
    _remove_interior_pillars(ng, 0, 0, gw, add_rows)
    return ng, gh + add_rows

W_N = len(PALETTES)
W_EQ0 = W_N
W_EQN = len(EQ_PALETTES)
W_LABELS = ([p[0] for p in PALETTES] + [e[0] for e in EQ_PALETTES]
            + ["RANDOM"])


# ---- victory/loss game log (dev builds only) -------------------------------

Q_NAMES = ("FIXED", "TEMPO", "SIDESCROLL", "FREE")

# Not frozen == a dev checkout / plain `python -m dazzle` run: the
# game log writes into the repo-adjacent workspace and never ships.
_GAMELOG_ON = not getattr(sys, "frozen", False)
# <repo>/dazzle/scenes/mode_scenes/chomper.py -> three dirname steps
# up is the repo root; the log lives beside the source in dev trees
# (*.log is gitignored). Frozen builds never reach the recording
# call, so no portable-data-dir handling is needed here.
GAMELOG_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "chomper_games.log")


def _gamelog_stats():
    """Tally wins/games per (scale, mode) from the log so far."""
    stats = {}
    try:
        with open(GAMELOG_PATH, "r", encoding="utf-8") as f:
            for line in f:
                if "[VICTORY]" in line or "[LOSS]" in line:
                    parts = [p for p in line.split("[") if p.strip()]
                    if len(parts) < 3:
                        continue
                    scale, mode, res = (p.split("]")[0]
                                        for p in parts[:3])
                    rec = stats.setdefault((scale, mode),
                                           {"wins": 0, "games": 0})
                    rec["games"] += 1
                    if res == "VICTORY":
                        rec["wins"] += 1
    except OSError:
        pass
    return stats


def _gamelog_record(scale, q, win, runners, chasers, sp_runners,
                    sp_chasers):
    """Append one finished game to the log + console, bump the stat.

    Line shape (user spec, extended with per-cycle spawn totals):
      [HUGE] [TEMPO] [VICTORY] [2 runners / 0 chasers]
      [SPAWNED 4 runners / 9 chasers] [23%] (15 games)
    The middle bracket counts runners/chasers ON SCREEN at game end;
    SPAWNED counts every runner/chaser created since this board's
    cycle began. Win % is recomputed from the whole log, so it
    survives restarts.
    """
    if not _GAMELOG_ON:
        return
    stats = _gamelog_stats()
    key = (scale, Q_NAMES[q])
    rec = stats.get(key, {"wins": 0, "games": 0})
    rec["games"] += 1
    if win:
        rec["wins"] += 1
    pct = round(100.0 * rec["wins"] / rec["games"])
    line = (f"[{scale}] [{Q_NAMES[q]}] "
            f"[{'VICTORY' if win else 'LOSS'}] "
            f"[{runners} runners / {chasers} chasers] "
            f"[SPAWNED {sp_runners} runners / {sp_chasers} chasers] "
            f"[{pct}%] ({rec['games']} games)")
    print(line, flush=True)
    try:
        with open(GAMELOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


class ChomperScene(Scene):
    scene_id = "chomper"
    display_name = "Chomper"
    default_params = (1.0, 0.55, 0.5, 1.0)
    FRAG_SRC = FRAG_SRC

    OPTS = standard_opts(
        MODE("MAZE", ["FIXED", "TEMPO", "SIDESCROLL", "FREE"],
             [0.0, 1.0, 2.0, 3.0]),
        color=COLOR("COLOR", W_LABELS,
                    [float(i) for i in range(len(W_LABELS))]),
        background=BACKGROUND("STYLE",
                              ["VECTOR", "CHUNKY", "CRT", "TOON",
                               "OUTLINE", "WIRE", "DASHED", "BEVEL",
                               "HIDDEN", "GLASS"],
                              [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0,
                               8.0, 9.0]),
        extra4=contextual("LIGHTS",
                          ["PULSE", "TWINKLE", "CHASE", "BREATHE",
                           "STATIC", "EQ"],
                          [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]),
        extra5=contextual("SCALE", ["SM", "MED", "LRG", "HUGE"],
                          [24.0, 32.0, 48.0, 64.0]),
    )

    def __init__(self):
        super().__init__()
        self._chaser_flip = False
        self._pal_shift = 0.0      # palette hue rotation (advances on game over)
        self.dying = []            # cubes animating out (0.5 s shrink)
        self.victory_until = -1.0  # > now while the board-clear wiggle plays
        # FINALE: (kind, t0) — 1 = DOT DEATH (1.5 s arcade triple-fade
        # over the dots, before the board resets), 2 = MAZE VICTORY
        # (3 s festive wave over the maze squares). The runner keeps
        # its victory dance through the finale; the reset happens when
        # the finale ends.
        self.finale = None
        self.spinners = []
        self._resume_chasers = None
        self._itrail = deque()     # invincible wake (spectral)
        self._zoom = 18
        self._gh = self._zoom + 12
        self._gw = SCALE_LANES[0]
        self._eaten = set()
        self._wall_buf = None      # persistent CPU mirror of the wall texture
        self._pix_edits = set()    # cells changed since last upload
        self._trim_retry_at = 0.0
        self._wall_tex = None
        self.power = set()          # power pellet cells (maze corners)
        self._warps = {}            # FIXED/TEMPO frame gaps: cell -> (twin, outward)
        self.chasers = []           # [x, y, dir, colour, alive]
        # invincibility is PER CUBE: cu["inv"] (0.0 = none)
        self.cubes = []             # cube records (see _make_cube)
        self._primary = 0           # index of the camera-followed cube
        self._respawn_at = 0.0
        self._field = {}
        self._field_t = -9.0
        self._dot_since_power = 0  # dots eaten since the last power pellet

        self.grid = _gen_maze(self._gw, self._gh)
        self._apply_frame()
        self._refresh_dots()
        self._place_power(POWER_START_COUNT)
        self.cam = [0.0, 0.0]
        self.cam_target = [0.0, 0.0]
        self.trail = deque()
        self._chtrail = deque()   # ghost wisps behind the chasers
        self._start_cycle()
        self.trans = None
        self._beat_prev = 0.0
        self._beats = 0
        self._tempo_mut_t = -9.0   # last wall-clock TEMPO rewire
        self._scale_seen = SCALE_LANES[0]
        self._scale_idx = 0
        self._now = 0.0
        self._q = Q_FIXED
        self._layout_key = None
        self._grid_ver = 0        # bumped whenever the grid topology changes
        self._bands = {}          # wall cell -> EQ band index (0..4)
        self._bands_ver = -1      # grid_ver the bands were computed for

    # ---- helpers -------------------------------------------------------
    def _bump_grid_ver(self):
        self._grid_ver += 1

    def _refresh_dots(self, region=None):
        """Dots = every corridor cell that has not been eaten. Eaten
        cells stay eaten across world extensions/regens (only cells
        that exist in the grid are considered).

        region=(x0, y0, x1, y1): INCREMENTAL extension form — only
        the new rectangle's cells are examined (the rest of the set is
        already correct); a missing region does the whole-world
        rebuild for regen / trim / init."""
        if region is None:
            corridor = {k for k, v in self.grid.items() if v == 0
                        and k not in self._warps}
            self._eaten &= corridor
            self.dots = corridor - self._eaten
        else:
            x0, y0, x1, y1 = region
            g = self.grid
            new = set()
            for x in range(x0, x1):
                for y in range(y0, y1):
                    if g.get((x, y), 1) == 0 and (x, y) not in self._eaten:
                        new.add((x, y))
            self.dots |= new
        self.dots_total = max(1, len(self.dots))

    def _make_cube(self, cx=None, cy=None):
        """A cube record: position, heading, pellets eaten and its own
        anti-oscillation visit map. Placed on a corridor cell with
        corridor neighbours when no position is given."""
        if cx is None:
            cx = int(self._gw // 4) * 2
            cy = int(self._gh // 4) * 2
            best = None
            for d in range(0, 40):
                for (dx, dy) in ((d, 0), (-d, 0), (0, d), (0, -d)):
                    c = (cx + dx, cy + dy)
                    if self.grid.get(c, 1) == 0 and self._dirs_at(*c):
                        best = c
                        break
                if best:
                    break
            if best:
                cx, cy = best
        dirs = self._dirs_at(cx, cy) or [(1, 0)]
        return {"x": float(cx), "y": float(cy), "d": dirs[0], "eat": 0,
                "eat_at": -9.0, "visit": {}, "step_i": 0,
                "hunger": 0, "odo": 0, "splits": 0,
                "inv": 0.0, "run_x": 0.0, "sweep": None,
                "inside_pellet": False, "mouth": 0.0,
                "fleeing": False, "vic_age": -1.0,
                "warp_lock": None,
                "pers": random.choices(range(len(PROFILE_WEIGHTS)),
                                       weights=PROFILE_WEIGHTS, k=1)[0]}

    def _spawn_cubes(self):
        """Start the cycle with a single cube."""
        self.cubes = [self._make_cube()]
        self._primary = 0
        # spawned-runner tally (game log): every _spawn_cubes call
        # creates one runner
        self._sp_runners = getattr(self, "_sp_runners", 0) + 1

    def _start_cycle(self, now=None):
        """Fresh level/cycle: one cube, and one ghost to worry about —
        unless a DOT-DEATH finale just played, in which case the
        surviving chasers resume hunting from where they stood
        (self._resume_chasers set by _finish_finale).

        ORDER MATTERS: the opening chaser wave is spawned FIRST, then
        the opening runner is placed — because in FIXED/TEMPO the
        runner enters from the warp pipe farthest from the chasers
        (_spawn_runner_at_safest_warp). The chasers' own placement
        call drops its runner-distance rule when no runner exists yet
        (pure random corridor cell)."""
        # per-cycle spawn tallies for the game log (reset BEFORE the
        # initial spawns so they count toward this cycle)
        self._sp_runners = 0
        self._sp_chasers = 0
        resumed = getattr(self, "_resume_chasers", None)
        self._resume_chasers = None
        self.chasers = resumed if resumed else []
        self._chtrail.clear()
        self._cycle_t0 = getattr(self, "_now", 0.0)
        self._chaser_spawn_t = None    # periodic chaser spawn: fresh clock
        if resumed:
            # the survivors ARE the wave; just refresh their LRU maps
            for ch in self.chasers:
                if len(ch) > 9:
                    ch[9] = []
        else:
            self._spawn_start_chasers()
        # opening runners (>= 2 every game): FIXED/TEMPO enter from
        # the warps farthest from the chasers; other modes / no warps
        # -> default centre spawn, then a second runner placed safely
        self.cubes = []
        self._primary = 0
        placed = False
        if self._mode_class(getattr(self, "_q", Q_FIXED)) == 0:
            placed = self._spawn_runner_at_safest_warp()
        if not placed:
            self._spawn_cubes()
        while len(self.cubes) < 2:
            before = len(self.cubes)
            self._spawn_opening_second()
            if len(self.cubes) == before:
                break

    def _primary_cube(self):
        if not self.cubes:
            return None
        self._primary = min(max(0, self._primary), len(self.cubes) - 1)
        return self.cubes[self._primary]

    # ---- solid frame ----------------------------------------------------
    def _apply_frame(self):
        """Seal corridor cells on the world's outer edges into a solid
        wall frame, per mode: FIXED/TEMPO get all four sides;
        SIDESCROLL the bottom (top/right are wall by lattice parity);
        FREE stays open (endless roaming in every direction). Call
        before _refresh_dots so the frame cells never carry dots."""
        sides = ""
        mclass = self._mode_class(getattr(self, "_q", Q_FIXED))
        if mclass == 0:
            sides = "lrtb"
        elif mclass == 1:
            sides = "b"
        if sides:
            _seal_borders(self.grid, self._gw, self._gh, sides)
        self._warps = {}
        if mclass == 0 and self._gw >= 8 and self._gh >= 8:
            # tunnel gaps through the frame: an R pair on the side
            # walls and a P pair on the top/bottom walls, at the mid
            # lane of each axis. Gap + inner shoulder cell are carved
            # so entry/exit always exists; walkers entering a gap
            # emerge from its twin, same heading (classic tunnel).
            gw, gh = self._gw, self._gh
            yr = (gh // 2) & ~1
            yr = min(max(yr, 2), gh - 3) & ~1
            xc = (gw // 2) & ~1
            xc = min(max(xc, 2), gw - 3) & ~1
            for c in ((0, yr), (1, yr), (gw - 1, yr), (gw - 2, yr),
                      (xc, 0), (xc, 1), (xc, gh - 1), (xc, gh - 2)):
                self.grid[c] = 0
            self._warps[(0, yr)] = ((gw - 1, yr), (-1, 0))
            self._warps[(gw - 1, yr)] = ((0, yr), (1, 0))
            self._warps[(xc, 0)] = ((xc, gh - 1), (0, -1))
            self._warps[(xc, gh - 1)] = ((xc, 0), (0, 1))
            # a shoulder can land in a pocket the reconnect had no
            # reason to fix BEFORE the gaps existed — re-link now
            # (frame cells are protected inside the reconnect itself)
            _reconnect_after_seal(self.grid)

    def _nearest_power(self, cx, cy):
        """Nearest power-pellet cell to (cx, cy); None if none left."""
        if not self.power:
            return None
        return min(self.power,
                   key=lambda p: (p[0] - cx) ** 2 + (p[1] - cy) ** 2)

    def _nearest_corridor(self, cx, cy):
        """Nearest corridor cell to (cx, cy); None if the grid has none."""
        for r in range(0, 24):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    c = (cx + dx, cy + dy)
                    if self.grid.get(c, 1) == 0:
                        return c
        return None

    def _rescue_cubes(self, cubes):
        """Carry cubes over a maze re-roll: snap each to the nearest
        corridor cell of the new maze (visit maps reset)."""
        kept = []
        for cu in cubes:
            c = self._nearest_corridor(int(round(cu["x"])),
                                       int(round(cu["y"])))
            if c is None:
                continue
            dirs = self._dirs_at(*c) or [(1, 0)]
            cu["x"], cu["y"] = float(c[0]), float(c[1])
            cu["d"] = dirs[0]
            cu["visit"] = {}
            kept.append(cu)
        if kept:
            self.cubes = kept
            self._primary = min(max(0, self._primary), len(kept) - 1)
        else:
            self._spawn_cubes()

    def _regen(self, now, keep_runner=False):
        old_cubes = list(self.cubes) if keep_runner else []
        self.grid = _gen_maze(self._gw, self._gh)
        self._apply_frame()
        self._bump_grid_ver()
        self._eaten.clear()
        self._tempo_moved = set()
        self._refresh_dots()
        self._mark_walls_dirty()
        self.trail.clear()
        self._itrail.clear()
        self.power = set()
        self.chasers = []
        self._chtrail.clear()
        for cu in self.cubes:
            cu["inv"] = 0.0
        self._dot_since_power = 0
        self._board_clear_latched = False
        self._cycle_t0 = getattr(self, "_now", 0.0)
        self._chaser_spawn_t = None    # periodic chaser spawn: fresh clock
        if old_cubes:
            self._rescue_cubes(old_cubes)
        else:
            self._spawn_cubes()
        if self._mode_class(self._q) == 0:
            self._place_power_corners()
        self._place_power(POWER_START_COUNT)
        self._spawn_start_chasers()

    def _place_power(self, n=1):
        """Randomly place up to n power pellets on corridor cells,
        spread out (never closer than POWER_MIN_SEP to another power
        pellet, or to the runner). In SIDESCROLL pellets land right of
        the wall edge, biased to the far right so they appear ahead of
        the runner's sweep. When nothing new fits, nothing is placed
        (no pointless scatter)."""
        for _n in range(n):
            if len(self.power) >= POWER_MAX:
                return
            corridor = [c for c, v in self.grid.items()
                        if v == 0 and c not in self.power
                        and c not in self._eaten
                        and c not in self._warps
                        and c[0] > self._wall_min_x()]
            if not corridor:
                return
            rightmost = max(c[0] for c in corridor)
            for try_i in range(3):
                # 2 of 3 tries bias toward the right half of the open
                # maze: pellets appear ahead of the runner's sweep
                lo = rightmost if (getattr(self, "_q", None) == Q_SIDE
                                   and try_i < 2) \
                    else self._wall_min_x() + 1
                cand = [c for c in corridor if c[0] >= lo]
                if not cand:
                    cand = corridor
                best = random.choice(cand)
                ok = True
                for px, py in self.power:
                    if (best[0] - px) ** 2 + (best[1] - py) ** 2 \
                            < POWER_MIN_SEP ** 2:
                        ok = False
                        break
                for pc in self.cubes:
                    if ((best[0] - pc["x"]) ** 2
                            + (best[1] - pc["y"]) ** 2) \
                            < (POWER_MIN_SEP * 2) ** 2:
                        ok = False
                        break
                if ok:
                    self.power.add(best)
                    break

    def _kill_chaser(self, ch, now):
        """A chaser pops: mark dead and queue its burst animation.
        The dying record's KIND carries the shard colour (dan,
        2026-12-22): 1.CO = fearless (CO = colour index 0..3),
        1.5CO = frightened (icy-blue shards). u_dying is vec4 so the
        fractional encoding survives the upload untouched."""
        ch[4] = 0
        col_idx = int(ch[3]) % 4
        kind = (1.5 if ch[6] > now else 1.0) + col_idx * 0.01
        self.dying.append({"x": ch[0], "y": ch[1], "t0": now,
                           "kind": kind})

    def _chaser_cap(self):
        """Maximum live chasers: runners + 1, never below the scale's
        opening quota (so the opening wave persists), except HUGE
        (hard 8)."""
        idx = getattr(self, "_scale_idx", 0)
        if self._mode_class(getattr(self, "_q", Q_FIXED)) != 2 \
                and idx == 3:
            return 8        # HUGE: limit = 8
        if self._mode_class(getattr(self, "_q", Q_FIXED)) == 0:
            return max(len(self.cubes) + 1, CHASERS_START[idx])
        return len(self.cubes) + 1

    def _runner_limit(self):
        """Maximum live runners: chaser opening count minus 1, except
        the HUGE scale where the caps are hard-coded (6 runners,
        8 chasers). FREE mode is unlimited (CUBE_MAX only)."""
        if self._mode_class(getattr(self, "_q", Q_FIXED)) == 2:
            return CUBE_MAX
        idx = getattr(self, "_scale_idx", 0)
        if idx == 3:
            return 6        # HUGE: limit = 6
        return RUNNER_LIMITS[idx]   # SMALL raised to 2 (was 1)

    def _spawn_start_chasers(self):
        """A cycle's opening ghosts: 2/3/4/5 by board scale in
        FIXED/TEMPO, just 1 in SIDESCROLL/FREE. Bypasses the N+1 cap
        on purpose — the board OPENS overstaffed; the cap re-engages
        as soon as runners multiply or die."""
        n = (CHASERS_START[getattr(self, "_scale_idx", 0)]
             if self._mode_class(getattr(self, "_q", Q_FIXED)) == 0 else 1)
        for _ in range(n):
            self._spawn_chaser()

    def _spawn_chasers(self, n=1):
        """n new chasers, capped by _chaser_cap (N+1, HUGE: 8)."""
        cap = self._chaser_cap()
        alive = sum(1 for c in self.chasers if c[4] > 0)
        for _ in range(n):
            if alive >= cap:
                break
            self._spawn_chaser()
            alive += 1

    def _view_rect(self):
        """(x0, y0, x1, y1) of the camera view in world cells."""
        vz = float(self._zoom)
        vw = getattr(self, "_vw", vz * 1.7)
        return (self.cam[0], self.cam[1],
                self.cam[0] + vw, self.cam[1] + vz)

    def _chasers_on_screen(self):
        """Chasers visible (or within the off-view margin) right now —
        the game-log's chaser count, mirroring _chaser_tick's view
        test so relocated/off-view ghosts don't inflate the tally."""
        vx0, vy0, vx1, vy1 = self._view_rect()
        m = CHASER_OFFVIEW_MARGIN
        return sum(1 for c in self.chasers
                   if c[4] > 0
                   and vx0 - m <= c[0] <= vx1 + m
                   and vy0 - m <= c[1] <= vy1 + m)

    def _chaser_tick(self, now):
        """Keep the board at (runners + 1) chasers at most: when the
        runner count drops, trim the newest excess chasers. Chasers
        that sit off screen for CHASER_OFFVIEW_S are relocated.

        PERIODIC SPAWN: every CHASER_SPAWN_S seconds one new chaser
        is added, respecting the cap. If NO chaser is alive the wait
        shortens to CHASER_SPAWN_S_EMPTY (2 s) until one spawns, then
        returns to the normal interval."""
        cap = self._chaser_cap()
        alive = [c for c in self.chasers if c[4] > 0]
        # ---- periodic spawn ---------------------------------------
        # uniform clock: next due time is stamped forward from the
        # last spawn; on the first tick of a cycle it is seeded.
        if getattr(self, "_chaser_spawn_t", None) is None:
            self._chaser_spawn_t = now + CHASER_SPAWN_S
        if now >= self._chaser_spawn_t:
            if len(alive) < cap:
                self._spawn_chaser()
                alive = [c for c in self.chasers if c[4] > 0]
            # after a spawn the normal interval resumes; only a board
            # that is STILL empty keeps the 2 s shortcut
            self._chaser_spawn_t = now + (CHASER_SPAWN_S if alive
                                          else CHASER_SPAWN_S_EMPTY)
        # board just emptied: pull the due time forward to 2 s
        if not alive and self._chaser_spawn_t - now > CHASER_SPAWN_S_EMPTY:
            self._chaser_spawn_t = now + CHASER_SPAWN_S_EMPTY
        # the opening wave legitimately exceeds the cap until the
        # runner count grows: give the cycle's first 20 s amnesty so
        # the opening chasers aren't insta-trimmed next frame
        if len(alive) > cap and self._now < getattr(self, "_cycle_t0", 0.0) + 20.0:
            cap = len(alive)
        if len(alive) > cap:
            drop = len(alive) - cap
            for c in alive[::-1]:
                if drop <= 0:
                    break
                self._kill_chaser(c, self._now)
                drop -= 1
            self.chasers = [c for c in self.chasers if c[4] > 0]
            alive = [c for c in self.chasers if c[4] > 0]
        vx0, vy0, vx1, vy1 = self._view_rect()
        m = CHASER_OFFVIEW_MARGIN
        for ch in alive:
            on = (vx0 - m <= ch[0] <= vx1 + m
                  and vy0 - m <= ch[1] <= vy1 + m)
            if on:
                ch[7] = 0.0
                continue
            if ch[7] == 0.0:
                ch[7] = now
            elif now - ch[7] >= CHASER_OFFVIEW_S:
                c = self._pick_chaser_cell(in_view=True)
                if c is not None:
                    ch[0], ch[1] = float(c[0]), float(c[1])
                    ch[2] = (0, 0)
                    ch[5] = None
                    ch[6] = 0.0
                    if len(ch) > 8:
                        ch[8] = None
                ch[7] = 0.0

    def _start_victory(self, now):
        """Board cleared: the runners start their 3 s victory wiggle
        (vic_age = 0) and loop the chomp; chasers on screen spin in
        place for 1.5 s (fright dropped to their own colour) and then
        pop; the maze squares play a festive wave (MAZE-VICTORY
        finale) for the same 3 s. Reset when victory_until passes."""
        self.spinners = [(float(c[0]), float(c[1]), now, int(c[3]) % 4)
                         for c in self.chasers if c[4] > 0]
        for ch in self.chasers:
            if len(ch) > 6:
                ch[6] = 0.0
        for cu in self.cubes:
            cu["vic_age"] = 0.0
            cu["fleeing"] = False
        self.victory_until = now + VICTORY_S
        _gamelog_record(["SM", "MED", "LRG", "HUGE"][self._scale_idx],
                        self._q, True,
                        len(self.cubes),
                        self._chasers_on_screen(),
                        getattr(self, "_sp_runners", 1),
                        getattr(self, "_sp_chasers", 0))

    def _palette_shift(self):
        """Advance the palette hue rotation (called on game over) so
        each fresh run has a visibly different colour scheme."""
        self._pal_shift = (self._pal_shift + 0.137) % 1.0

    def _game_over(self, now):
        """The runner is trapped (SIDESCROLL pocket with no pellets in
        reach) or the last runner died: start the DOT-DEATH finale —
        a 1.5 s arcade triple-fade over the dots (the chasers still on
        screen spin in place, any fright dropped) — and only then
        reset the board."""
        self._palette_shift()
        # DOT-DEATH finale: the chasers STAY ALIVE — they spin in
        # place for FINALE_DEATH_S (fright dropped to their own
        # colour), then resume hunting from where they stand on the
        # fresh board (see _finish_finale).
        self.finale = (1, now)
        self.spinners = [(float(c[0]), float(c[1]), now, int(c[3]) % 4)
                         for c in self.chasers if c[4] > 0]
        for ch in self.chasers:
            if len(ch) > 6:
                ch[6] = 0.0
        _gamelog_record(["SM", "MED", "LRG", "HUGE"][self._scale_idx],
                        self._q, False,
                        0,   # runners are removed by the reset
                        self._chasers_on_screen(),
                        getattr(self, "_sp_runners", 1),
                        getattr(self, "_sp_chasers", 0))

    def _finish_finale(self, now, keep_chasers=False):
        """The finale animation ran its course: do the actual reset —
        pellets respawned, a fresh cube after RESPAWN_S. On a death
        reset the chasers survived the spin (keep_chasers) and resume
        hunting from where they stand; on a cleared board they are
        already gone."""
        self.finale = None
        self.spinners = []
        # a LOSS (keep_chasers=True: chasers survived the death spin)
        # reseeds power pellets to a FRESH BOARD's worth — the death
        # reset refreshes dots but kept only the uneaten survivors of
        # self.power (usually zero after a long game), which read as
        # "respawns without pellets". Corners first (FIXED/TEMPO),
        # then the standard start count, matching _regen's victory
        # seeding and first launch.
        if keep_chasers:
            self.power = set()
            if self._mode_class(getattr(self, "_q", Q_FIXED)) == 0:
                self._place_power_corners()
            self._place_power(POWER_START_COUNT)
        if not keep_chasers:
            self.chasers = []
        else:
            # hand the survivors across the respawn: _respawn_runner
            # calls _start_cycle (which rebuilds the chaser wave) —
            # this flag makes it restore the spinning chasers instead
            self._resume_chasers = list(self.chasers)
        self._chtrail.clear()
        self._eaten.clear()
        self._tempo_moved = set()
        self._refresh_dots()
        self._mark_walls_dirty()
        self._board_clear_latched = False
        self._respawn_at = now + RESPAWN_S
        self._palette_shift()

    def _huntable(self, cx, cy):
        """True if any pellet (dot or power pellet) is reachable from
        corridor cell (cx, cy) through the corridor network (the
        SIDESCROLL wall edge counts as wall)."""
        if (cx, cy) in self.dots or (cx, cy) in self.power:
            return True
        seen = {(cx, cy)}
        q = deque([(cx, cy)])
        mx = self._wall_min_x()
        while q:
            px, py = q.pop()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                n = (px + dx, py + dy)
                if n in seen or n[0] < mx \
                        or (self.grid.get(n, 1) != 0 and n not in self._warps):
                    continue
                if n in self.dots or n in self.power:
                    return True
                seen.add(n)
                q.append(n)
            w = self._warps.get((px, py))
            if w is not None:
                tw = w[0]
                if tw not in seen:
                    if tw in self.dots or tw in self.power:
                        return True
                    seen.add(tw)
                    q.append(tw)
        return False

    def _trapped_check(self, now):
        """SIDESCROLL: if the runner has no reachable pellet the run is
        over. Cheap enough to check every ~0.4 s."""
        if now - getattr(self, "_trap_t", -9.0) < 0.4:
            return
        self._trap_t = now
        if not self.cubes:
            return
        for cu in self.cubes:
            c = (int(round(cu["x"])), int(round(cu["y"])))
            if not self._huntable(c[0], c[1]):
                self._game_over(now)
                return

    def _pick_chaser_cell(self, in_view=False):
        """A corridor cell for a chaser: at least CHASER_SPAWN_MIN_DIST
        from the primary runner (falling back to any corridor cell).
        in_view=True restricts the candidates to the camera view.
        NO RUNNER YET (cycle start: the wave spawns before the
        opening runner) -> no distance rule applies: pure random
        corridor cell, so the wave lands anywhere and the runner can
        then take the warp farthest from it."""
        pc = self._primary_cube()
        rx, ry = (pc["x"], pc["y"]) if pc else (None, None)
        vx0 = vy0 = vx1 = vy1 = None
        if in_view:
            vx0, vy0, vx1, vy1 = self._view_rect()
        cand = []
        for (c, v) in self.grid.items():
            if v != 0 or c in self.power or c in self._warps:
                continue
            if in_view and not (vx0 <= c[0] <= vx1 and vy0 <= c[1] <= vy1):
                continue
            if rx is None or ((c[0] - rx) ** 2
                              + (c[1] - ry) ** 2) >= CHASER_SPAWN_MIN_DIST ** 2:
                cand.append(c)
        if not cand:
            for (c, v) in self.grid.items():
                if v == 0 and (not in_view or (vx0 <= c[0] <= vx1
                                               and vy0 <= c[1] <= vy1)):
                    cand.append(c)
        if not cand:
            return None
        return random.choice(cand)

    def _spawn_chaser(self):
        """A new chaser, red/pink/green/yellow, somewhere away from
        the runner."""
        while self.dying and self._now - self.dying[0]["t0"] > DEATH_ANIM_S:
            self.dying.pop(0)
        c = self._pick_chaser_cell()
        if c is None:
            return
        # colour: RANDOM, preferring a colour no live chaser already
        # wears (distinct palette when possible). The old pick was
        # len(self.chasers) % 4 — with the roster mostly at size 1
        # that always resolved to 0 (red), so every respawn looked
        # identical.
        used = {ch[3] for ch in self.chasers if ch[4] > 0}
        fresh = [i for i in range(4) if i not in used]
        col_i = random.choice(fresh) if fresh else random.randrange(4)
        self.chasers.append([float(c[0]), float(c[1]), (0, 0), col_i, 1,
                             None, 0.0, 0.0, None,
                             deque(maxlen=16), None, 0])
        # 6 = fright, 7 = off-view since, 8 = warp lock,
        # 10 = warp-exit inward dir (no-back rule), 11 = its countdown
        # spawned-chaser tally (game log): every _spawn_chaser call
        # creates one chaser (covers opening wave + power-pellet waves)
        self._sp_chasers = getattr(self, "_sp_chasers", 0) + 1

    def _cube_destroyed(self, now, cube):
        """A cube hit a chaser while vulnerable: it plays a 0.5 s death
        animation (stands still, shrinks to nothing) and is then gone.
        If another cube is alive the camera fixes to it and play
        continues; if that was the LAST cube the level resets — ghosts
        cleared, pellets respawned, a fresh cube after RESPAWN_S."""
        try:
            idx = self.cubes.index(cube)
        except ValueError:
            return
        self.dying.append({"x": cube["x"], "y": cube["y"],
                           "t0": now})
        self.cubes.pop(idx)
        if self.cubes:
            if self._primary > idx:
                self._primary -= 1
            elif self._primary == idx:
                self._primary = min(idx, len(self.cubes) - 1)
            return
        # last cube gone: DOT-DEATH finale first (1.5 s arcade
        # triple-fade over the dots, chasers spinning in place), then
        # the real reset (see _finish_finale)
        self._game_over(now)

    def _spawn_cube_at(self, cx, cy, gen=0):
        """A new runner at the given cell, on its own route (a different
        heading from other runners' when the cell offers one). The ONLY
        caller in normal play is the power-pellet eat in _step_cube."""
        dirs = self._dirs_at(cx, cy) or [(1, 0)]
        cube = self._make_cube(cx, cy)
        cube["d"] = dirs[len(self.cubes) % len(dirs)]
        cube["splits"] = gen
        self.cubes.append(cube)
        # spawned-runner tally (game log): power-pellet spawns come
        # through here, not through _spawn_cubes
        self._sp_runners = getattr(self, "_sp_runners", 0) + 1
        return cube

    def _inv_s(self):
        """Power-pellet invincibility duration for the current mode ×
        scale — looked up in INVINCIBLE_BY_MODE_SCALE ([Q_* row][
        scale index]). Unknown ids fall back to the standard span."""
        try:
            row = INVINCIBLE_BY_MODE_SCALE.get(
                getattr(self, "_q", Q_FIXED), ())
            return row[getattr(self, "_scale_idx", 0)]
        except (IndexError, TypeError, KeyError):
            return INVINCIBLE_S

    def _warp_entry_cells(self):
        """(spawn_cell, heading) pairs for every warp gap: the spawn
        cell is one step INSIDE the maze from the gap along the inward
        heading, so a runner placed there also starts walking inward
        (out of the warp pipe). FIXED/TEMPO only in practice (only
        those modes carve warp gaps)."""
        out = []
        for cell, (twin, outward) in self._warps.items():
            head = (-outward[0], -outward[1])   # pointing INTO the maze
            spawn = (cell[0] + head[0], cell[1] + head[1])
            if self.grid.get(spawn, 1) != 0:
                continue
            out.append((spawn, head))
        return out

    def _spawn_runner_at_safest_warp(self, nth=0):
        """Cycle start (FIXED/TEMPO): the opening runner enters from
        the warp pipe FARTHEST from the chasers (max-min over every
        warp entry cell). The runner then walks inward on its own,
        away from the opening wave instead of spawning mid-board in
        the middle of it. Returns False when no warp exists (the
        caller falls back to the default centre spawn).

        nth: 0 = the farthest warp, 1 = the SECOND-farthest (a
        different warp, so opening runners don't share a pipe)."""
        entries = self._warp_entry_cells()
        if not entries or not self.chasers:
            return False
        live = [ch for ch in self.chasers if ch[4] > 0]
        if not live:
            return False
        # don't re-pick a warp an existing runner already occupies
        taken = {(int(round(cu["x"])), int(round(cu["y"])))
                 for cu in self.cubes}
        entries = [e for e in entries if e[0] not in taken]
        if not entries:
            return False

        def _min_d(entry):
            sp = entry[0]
            return min((sp[0] - ch[0]) ** 2 + (sp[1] - ch[1]) ** 2
                       for ch in live)

        entries = sorted(entries, key=_min_d, reverse=True)
        spawn, head = entries[min(nth, len(entries) - 1)]
        cube = self._make_cube(spawn[0], spawn[1])
        cube["d"] = head
        self.cubes.append(cube)
        if len(self.cubes) == 1:
            self._primary = 0
        self._sp_runners = getattr(self, "_sp_runners", 0) + 1
        return True

    def _spawn_opening_second(self):
        """Cycle start: a SECOND opening runner (>= 2 runners at the
        start of every game). FIXED/TEMPO with warps: the next-best
        warp pipe; otherwise a corridor cell that keeps distance from
        the chasers and the first runner."""
        if self._mode_class(getattr(self, "_q", Q_FIXED)) == 0:
            if self._spawn_runner_at_safest_warp(nth=1):
                return
        live = [ch for ch in self.chasers if ch[4] > 0]
        cand = [c for c, v in self.grid.items()
                if v == 0 and c not in self._warps
                and c not in self.power
                and all((c[0] - int(round(cu["x"]))) ** 2
                        + (c[1] - int(round(cu["y"]))) ** 2 > 9
                        for cu in self.cubes)]
        if not cand:
            return
        if live:
            cand.sort(key=lambda c: min(
                (c[0] - ch[0]) ** 2 + (c[1] - ch[1]) ** 2 for ch in live),
                reverse=True)
            c = random.choice(cand[:max(1, len(cand) // 8)])
        else:
            c = random.choice(cand)
        cube = self._make_cube(c[0], c[1])
        self.cubes.append(cube)
        self._sp_runners = getattr(self, "_sp_runners", 0) + 1

    def _respawn_runner(self, now):
        self._dot_since_power = 0
        self._start_cycle(now)      # fresh cycle: one cube + one ghost
        # FIXED/TEMPO: _start_cycle placed the opening runner at the
        # warp pipe farthest from the chaser wave — keep that spot
        # (the random re-roll below is for the other modes).
        if self._mode_class(getattr(self, "_q", Q_FIXED)) == 0:
            self._trap_t = -9.0
            return
        # jump somewhere random far from previous spot
        cand = [c for c, v in self.grid.items() if v == 0 and c in self.dots]
        # keep the respawn OFF any surviving chaser's cell (the DOT-
        # DEATH finale resumes chasers in place on the fresh board)
        safe_margin = 2
        if getattr(self, "chasers", None):

            def chaser_free(c):
                return all((c[0] - int(round(ch[0]))) ** 2
                           + (c[1] - int(round(ch[1]))) ** 2
                           > safe_margin ** 2
                           for ch in self.chasers if ch[4] > 0)

            near = [c for c in cand if chaser_free(c)]
            if near:
                cand = near
        if self._q == Q_SIDE:
            # SIDESCROLL: respawn ON SCREEN, as close to the view
            # centre as the maze allows (and right of the wall edge)
            mx = self._wall_min_x()
            vx0, vy0 = self.cam[0], self.cam[1]
            vw = getattr(self, "_vw", self._zoom * 1.7)
            vz = float(self._zoom)
            ccx, ccy = vx0 + vw * 0.5, vy0 + vz * 0.5
            onscreen = [c for c, v in self.grid.items()
                        if v == 0 and mx <= c[0] <= vx0 + vw
                        and vy0 <= c[1] <= vy0 + vz]
            c = (min(onscreen,
                     key=lambda c: (c[0] - ccx) ** 2 + (c[1] - ccy) ** 2)
                 if onscreen else self._nearest_corridor(int(ccx),
                                                         int(ccy)))
        elif cand:
            c = random.choice(cand)
        else:
            c = None
        if c is not None and self.cubes:
            self.cubes[0]["x"] = float(c[0])
            self.cubes[0]["y"] = float(c[1])
            self.cubes[0]["d"] = (self._dirs_at(*c) or [(1, 0)])[0]
        # the trap check must not re-fire before the runner has moved
        self._trap_t = -9.0

    def _grid_and_view(self):
        return self.grid, self.cam[0], self.cam[1], \
            getattr(self, "_vw", self._zoom * 1.7), self._zoom

    def _is_bad_block(self, grid, x, y):
        return _is_bad_block(grid, x, y)

    def _corridor_connected(self, grid):
        return _corridor_connected(grid)

    def _has_open_square(self, x0, y0, x1, y1):
        """Return the top-left cell of the first 2x2 block of open
        cells in the region (inclusive bounds), or None. Missing
        cells count as walls, so world edges are safe."""
        g = self.grid
        for y in range(y0, y1):
            for x in range(x0, x1):
                if (g.get((x, y), 1) == 0 and g.get((x + 1, y), 1) == 0
                        and g.get((x, y + 1), 1) == 0
                        and g.get((x + 1, y + 1), 1) == 0):
                    return (x, y)
        return None

    def _fix_open_squares(self, x0=None, y0=None, x1=None, y1=None,
                          passes=800):
        """Classic-maze rule: no 2x2 (therefore no 3x3) block of open
        cells anywhere. A 3x3 plaza gets its CENTRE walled; any
        remaining 2x2 loses whichever of its cells keeps the corridor
        network connected. Region-limited when x0..y1 are given
        (extension/tempo patches), whole world otherwise. Returns the
        list of cells walled."""
        gw, gh = self._gw, self._gh
        x0 = 0 if x0 is None else max(0, x0)
        y0 = 0 if y0 is None else max(0, y0)
        x1 = gw - 1 if x1 is None else min(gw - 1, x1)
        y1 = gh - 1 if y1 is None else min(gh - 1, y1)
        walled = []
        for _ in range(passes):
            hit = self._has_open_square(x0, y0, x1, y1)
            if hit is None:
                break
            bx, by = hit
            # 3x3 plaza: wall the centre, Pac-Man style
            g = self.grid
            plaza = all(g.get((bx + dx, by + dy), 1) == 0
                        for dx in range(3) for dy in range(3)
                        if bx + dx < gw and by + dy < gh)
            if plaza and bx + 1 < gw and by + 1 < gh:
                cands = [(bx + 1, by + 1)]
            else:
                cands = [(bx, by), (bx + 1, by),
                         (bx, by + 1), (bx + 1, by + 1)]
            placed = False
            for c in cands:
                if g.get(c, 1) != 0:
                    continue
                g[c] = 1
                # connectivity check: walling c disconnects the maze
                # iff c's corridor neighbours end up in different
                # components. A local ring flood replaces the old
                # whole-world BFS (it topped out at ~30k cells per
                # candidate on a grown FREE-mode world).
                ring = set()
                for m in ((c[0] + 1, c[1]), (c[0] - 1, c[1]),
                          (c[0], c[1] + 1), (c[0], c[1] - 1)):
                    if g.get(m, 1) == 0:
                        ring.add(m)
                if _ring_reachable(g, ring):
                    placed = True
                    walled.append(c)
                    break
                g[c] = 0
            if not placed:
                break           # this block can't be walled safely
        if walled:
            for c in walled:
                self.dots.discard(c)
                self.power.discard(c)
                self._eaten.add(c)
            self._mark_walls_dirty()
            self._bump_grid_ver()
        return walled

    def _has_pillar(self, grid, gx0, gy0, gw, gh):
        return _has_pillar(grid, gx0, gy0, gw, gh)

    def _remove_interior_pillars(self, grid, gx0, gy0, gw, gh):
        return _remove_interior_pillars(grid, gx0, gy0, gw, gh)

    def _wall_min_x(self):
        """SIDESCROLL: everything left of the view's left edge acts as
        a WALL for every calculation — movement, pathfinding, pellet
        placement and chaser pathing. Other modes: no limit."""
        if getattr(self, "_q", None) == Q_SIDE:
            return int(self.cam[0]) + 1
        return -(1 << 30)

    def _dirs_at(self, cx, cy):
        out = []
        mx = self._wall_min_x()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if cx + dx < mx:
                continue
            n = (cx + dx, cy + dy)
            if self.grid.get(n, 1) == 0 or n in self._warps:
                out.append((dx, dy))
        return out

    def _warped(self, px, py, x, y, locked_to=None):
        """Crossing a frame gap teleports the walker to the twin gap
        with the SAME heading plus the twin's inward nudge so it
        emerges walking INTO the maze.

        (px, py) is the position BEFORE this movement step, (x, y)
        after it. Fast walkers can overshoot the 2-cell gap cell in
        one step (the rounded key then falls OUTSIDE the grid and the
        plain lookup misses) — the crossed gap is recovered from the
        pre-step position and the crossing axis, so the border is
        never physically crossed and nobody slides along the frame.

        locked_to = a twin cell this walker just emerged on: warping
        is suppressed while it stands there (the half-cell arrival
        nudge rounds back onto the twin gap, which would otherwise
        ping-pong it between twins forever — the stuck-at-the-wall
        bug). Returns None when there is no warp at (x, y)."""
        key = (int(round(x)), int(round(y)))
        w = self._warps.get(key)
        if w is None and (x < 0.0 or x > self._gw - 1.0
                          or y < 0.0 or y > self._gh - 1.0):
            # overshoot: recover the gap that was crossed from the
            # pre-step cell + the axis of travel. The gap sits ON the
            # edge that was crossed (top edge = y 0, bottom edge =
            # y gh-1, left = x 0, right = x gw-1).
            pk = (int(round(px)), int(round(py)))
            if y < 0.0:                      # crossed the TOP edge
                cand = (pk[0], 0)
            elif y > self._gh - 1.0:         # crossed the BOTTOM edge
                cand = (pk[0], self._gh - 1)
            elif x > self._gw - 1.0:         # crossed the RIGHT edge
                cand = (self._gw - 1, pk[1])
            else:                            # crossed the LEFT edge
                cand = (0, pk[1])
            if cand != locked_to:
                w = self._warps.get(cand)
        if w is None or key == locked_to:
            return None
        tx, ty = w[0]
        ox, oy = w[1]
        return (float(tx), float(ty), ox, oy)

    def _lure_step(self, c, cx, cy, options):
        """First step toward a pellet. Two anti-dithering rules:

        ANCHOR — a cube commits to ONE pellet (lure_tgt) and keeps
        pathing to it until it is eaten or provably unreachable.
        Re-evaluating "nearest pellet" at every cell is what made
        runners flip left/right: as the target approaches, the
        nearest-other pellet keeps swapping sides.

        REVERSAL PENALTY — when picking a new target, a candidate
        whose first step is a turnaround scores worse (LURE_REV_PENALTY),
        so the runner prefers to keep its heading when the choice is
        close. Power pellets still dominate (worth -10), rightward
        pellets still win in SIDESCROLL (bias 1.5/cell).

        BFS is bounded to LURE_MAX; the per-cell answer is cached."""
        key = (cx, cy)
        tgt = c.get("lure_tgt")
        # ANCHOR: follow the stored path cell-by-cell. No re-decisions
        # while the path is valid — this is what kills the dithering.
        cells = c.get("lure_cells")
        if (tgt is not None and cells and len(cells) > 1
                and cells[0] == key
                and (tgt in self.dots or tgt in self.power)):
            step = (cells[1][0] - cx, cells[1][1] - cy)
            if step in options:
                cells.pop(0)
                return step
            # path blocked (TEMPO wall, trim): re-path to the anchor
            fresh = self._path_to(c, key, tgt, options)
            if fresh is not None:
                return fresh

        # (re)target: one bounded BFS collecting candidate pellets
        prof = PROFILES[c.get("pers", 0)]
        pb = prof["power_bonus"]
        bias_right = 1.5 if getattr(self, "_q", None) == Q_SIDE else 0.0
        back = (-c["d"][0], -c["d"][1])
        mx = self._wall_min_x()
        prev = {key: None}
        dist = {key: 0}
        qd = deque([key])
        cands = []
        while qd:
            px, py = qd.popleft()
            d0 = dist[(px, py)]
            if d0 >= LURE_MAX:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                n = (px + dx, py + dy)
                if n in dist or n[0] < mx \
                        or (self.grid.get(n, 1) != 0 and n not in self._warps):
                    continue
                dist[n] = d0 + 1
                prev[n] = (px, py)
                qd.append(n)
                is_power = n in self.power
                if (n in self.dots) or is_power:
                    node = n
                    while prev.get(node) is not None \
                            and prev[node] != key:
                        node = prev[node]
                    step = (node[0] - cx, node[1] - cy)
                    sc = (d0 + 1) - (pb if is_power else 0.0) \
                        - bias_right * (n[0] - cx)
                    if step == back:
                        sc += LURE_REV_PENALTY
                    elif step == (c["d"][0], c["d"][1]):
                        sc -= LURE_FWD_BONUS
                    cands.append((sc, n))
            w = self._warps.get((px, py))
            if w is not None:
                tw = w[0]
                if tw not in dist:
                    dist[tw] = d0 + 1
                    prev[tw] = (px, py)
                    qd.append(tw)
        if not cands:
            c["lure_cells"] = None
            c["lure_tgt"] = None
            return None
        cands.sort(key=lambda t: t[0])
        best_sc, best = cands[0]
        # ANTI-SHUTTLE HARD GUARD (dan, 2026-12-22): the reversal
        # penalty alone lost to distance — a pellet ONE cell behind
        # beat one ahead (d-1 - 4.0 < d - 1.5), producing the
        # back-and-forth horizontal shuttle. Retrace is now a LAST
        # resort: a candidate whose first step reverses the heading
        # OR re-enters a cell walked within the last 12 junctions is
        # skipped whenever ANY other candidate exists (even up to
        # 6 cells farther). Only a dead-end retrace stands alone.
        step_i = c.get("step_i", 0)
        visit_map = c.get("visit") or {}
        recent_cut = step_i - 12
        best_step = None
        if best is not None:
            node = best
            while prev.get(node) is not None and prev[node] != key:
                node = prev[node]
            best_step = (node[0] - cx, node[1] - cy)
        if best_step is not None:
            back_now = best_step == back
            adj = (cx + best_step[0], cy + best_step[1])
            retrace = visit_map.get(adj, -(1 << 30)) >= recent_cut
            if (back_now or retrace) and len(cands) > 1:
                alts = []
                for sc, n in cands:
                    if n == best:
                        continue
                    node = n
                    while prev.get(node) is not None and prev[node] != key:
                        node = prev[node]
                    st = (node[0] - cx, node[1] - cy)
                    adj2 = (cx + st[0], cy + st[1])
                    if st != back and visit_map.get(adj2, -(1 << 30)) \
                            < recent_cut and sc <= best_sc + 6.0:
                        alts.append((sc, n))
                if alts:
                    alts.sort(key=lambda t: t[0])
                    best_sc, best = alts[0]
        # store the FULL path (cells from here to the target) so the
        # anchor is followed without re-deciding at every junction
        path = [best]
        node = best
        while prev.get(node) is not None and prev[node] != key:
            node = prev[node]
            path.append(node)
        path.append(key)
        path.reverse()                       # key ... best
        c["lure_cells"] = path
        c["lure_tgt"] = best
        step = (path[1][0] - cx, path[1][1] - cy)
        return step if step in options else None

    def _path_step(self, c, key, tgt, options):
        """First step of the shortest path to an exact target cell
        (POWER HUNTER pellet pursuit). Thin wrapper over _path_to's
        BFS with the anchor fields set so the next junction follows
        the committed path. None when unreachable."""
        if tgt == key:
            return None
        step = self._path_to(c, key, tgt, options)
        if step is not None:
            c["lure_tgt"] = tgt
        return step

    def _path_to(self, c, key, tgt, options):
        """Re-BFS to the anchored target; rebuild lure_cells. Returns
        the first step, or None (target unreachable -> caller
        retargets). Node-capped so a far anchor cannot stall a frame."""
        mx = self._wall_min_x()
        prev = {key: None}
        qd = deque([key])
        seen = 0
        while qd and seen < 4000:
            seen += 1
            px, py = qd.popleft()
            if (px, py) == tgt:
                path = [tgt]
                node = tgt
                while prev.get(node) is not None and prev[node] != key:
                    node = prev[node]
                    path.append(node)
                path.append(key)
                path.reverse()
                c["lure_cells"] = path
                step = (path[1][0] - key[0], path[1][1] - key[1])
                return step if step in options else None
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                n = (px + dx, py + dy)
                if n in prev or n[0] < mx \
                        or (self.grid.get(n, 1) != 0 and n not in self._warps):
                    continue
                prev[n] = (px, py)
                qd.append(n)
            w = self._warps.get((px, py))
            if w is not None:
                tw = w[0]
                if tw not in prev:
                    prev[tw] = (px, py)
                    qd.append(tw)
        return None

    def _step_cube(self, c, speed, dt):
        """Advance one cube. Same decision logic as before (hunt when
        invincible / flee / graze), but every cube carries its own
        heading, pellet count and visit map. On its SPLIT_EAT_COUNT-th
        pellet the cube splits: a new cube appears on its cell and
        takes its own route."""
        x, y, d = c["x"], c["y"], c["d"]
        visit = c["visit"]
        # STUN: the cube exploded into a fearless chaser and is
        # holding still until stun_until passes (collisions still
        # register, nothing moves).
        if c.get("stun_until", 0.0) > self._now:
            c["x"], c["y"] = x, y
            # STUNNED = sitting in one spot after smashing a chaser:
            # keep the chomping animation running (like victory — the
            # mouth loops open/closed at the chomp rate while it eats
            # the air where the chaser used to be).
            c["mouth"] = (1.0 if (self._now * CHOMP_BLINK_HZ) % 1.0 < 0.5
                          else 0.0)
            c["fleeing"] = False
            return
        travelled = speed * dt
        while travelled > 1e-4:
            cx, cy = int(round(x)), int(round(y))
            dirs = self._dirs_at(cx, cy)
            if not dirs:
                break
            back = (-d[0], -d[1])
            options = [dd for dd in dirs if dd != back] or [back]
            # WARP NO-BACK RULE: just exited a warp — for the next
            # WARP_NO_BACK_STEPS junction decisions the outward
            # direction (-inward nudge) is removed from the options so
            # the runner cannot dive straight back through the gap
            # (the left/right shuttle on warp tiles). Lateral options
            # still stand; the countdown decrements per decision and
            # the prohibition lifts when it hits zero.
            wex = c.get("_warp_exit")
            if wex is not None:
                wout = (-wex[0], -wex[1])
                if len(options) > 1:
                    filtered = [dd for dd in options if dd != wout]
                    if filtered:
                        options = filtered
                # single-option corridors (or a dead-end gap) keep the
                # forced move; the countdown still ticks
                n = c.get("_warp_exit_n", 1) - 1
                if n <= 0:
                    c["_warp_exit"] = None
                    c.pop("_warp_exit_n", None)
                else:
                    c["_warp_exit_n"] = n
            # UNPOWERED NEVER-TOWARD-CHASERS: with no active power
            # buff, a move that lands on a cell occupied by a live
            # chaser is removed from the options outright (all modes
            # — flee, graze and lure alike). Only when EVERY option
            # is chaser-occupied (cornered) does the unfiltered list
            # stand: better to step into one than freeze in a trap.
            inv0 = c["inv"] > self._now
            if not inv0 and self.chasers:
                occ = {(int(round(ch[0])), int(round(ch[1])))
                       for ch in self.chasers if ch[4] > 0}
                if occ:
                    safe = [dd for dd in options
                            if (cx + dd[0], cy + dd[1]) not in occ]
                    if safe:
                        options = safe
            if len(options) > 1:
                c["step_i"] += 1
                inv = c["inv"] > self._now
                # ANTI-SHUTTLE SWEEP: a reversal (or an unbaited 90°
                # arm) after a long horizontal run is a sweep in the
                # making. Committed sweeps try up/down FIRST when a
                # lane exists — seeking the nearest pellet row and
                # damping the left-right pendulum.
                rev_now = d == (-c["d"][0], -c["d"][1])
                horiz = c["d"][1] == 0
                if horiz:
                    c["run_x"] = (c.get("run_x", 0.0) + abs(cx
                                  - c.get("last_cx", cx)))
                else:
                    c["run_x"] = 0.0
                c["last_cx"] = cx
                committed = (rev_now and horiz
                             and c.get("run_x", 0.0) >= SWEEP_CELLS)
                if committed:
                    c["sweep"] = "up" if cy < self._gh * 0.5 else "down"
                    c["sweep_steps"] = SWEEP_STEPS
                ud = [dd for dd in ((0, 1), (0, -1)) if dd in options]
                sweeping = c.get("sweep_steps", 0) > 0
                # THREAT BEATS SWEEP: an unpowered runner with a chaser
                # inside FLEE_RADIUS abandons any committed sweep
                # immediately — completing a column sweep is worth
                # less than not dying. Flee (below) then decides the
                # move. Powered runners keep sweeping (they hunt).
                if sweeping and not (c["inv"] > self._now) \
                        and self.chasers:
                    # cheap Chebyshev check: any live chaser within
                    # FLEE_RADIUS cancels the sweep
                    for ch in self.chasers:
                        if ch[4] > 0 and max(
                                abs(ch[0] - cx), abs(ch[1] - cy)) \
                                < FLEE_RADIUS:
                            c["sweep"] = None
                            c["sweep_steps"] = 0
                            sweeping = False
                            break
                if sweeping and ud:
                    # hold the sweep: take a vertical arm (the sweeping
                    # one if it has pellets ahead), for SWEEP_STEPS
                    # junctions — a column sweep, not a bounce-back
                    pref = (0, 1) if c.get("sweep") == "up" else (0, -1)
                    k_pref = sum(1 for kk in range(1, 4)
                                 if (cx + pref[0] * kk, cy + pref[1] * kk)
                                 in self.dots)
                    d = (pref if pref in ud and k_pref > 0
                         else next((dd for dd in ud if dd == pref), ud[0]))
                    c["sweep_steps"] = c["sweep_steps"] - 1
                    if c["sweep_steps"] <= 0:
                        c["sweep"] = None
                else:
                    if sweeping:
                        # no vertical arm here: normal choice this
                        # junction, sweep continues at the next one
                        pass
                    inv = c["inv"] > self._now
                    prof = PROFILES[c.get("pers", 0)]
                    p_flee = prof["flee"]
                    p_safe = prof["safe"]
                    fcc = getattr(self, "_field_cc", {})
                    threats = [(cx + dd[0], cy + dd[1]) for dd in options]
                    fvals = [fcc.get(t, 1 << 30) for t in threats]
                    # POWER HUNTER: a reachable power pellet nearby
                    # collapses the fear radius — it walks INTO the
                    # danger to take the pellet.
                    power_target = None
                    if prof["power_seek_r"] > 0.0:
                        pr2 = prof["power_seek_r"] ** 2
                        for pp in self.power:
                            pdx, pdy = pp[0] - cx, pp[1] - cy
                            if pdx * pdx + pdy * pdy <= pr2:
                                power_target = pp
                                break
                        if power_target is not None:
                            p_flee *= prof["fear_reduce"]
                            p_safe *= prof["fear_reduce"]
                    if inv and self.chasers:
                        # HUNT: down the chaser-distance gradient
                        cand = [(fv, dd) for dd, fv in zip(options, fvals)]
                        cand.sort(key=lambda t: t[0])
                        d = cand[0][1]
                        c["fleeing"] = False
                    elif (not inv) and self.chasers:
                        # FLEE — with HYSTERESIS: enter within the
                        # profile's flee radius, stick until every
                        # live chaser is beyond its safe radius. The
                        # sweep-cancel check above still uses the
                        # CLASSIC constant (conservative: sweeps die
                        # early for everyone).
                        fdist = [max(abs(ch[0] - cx), abs(ch[1] - cy))
                                 for ch in self.chasers if ch[4] > 0]
                        mind = min(fdist) if fdist else 1 << 30
                        was_fleeing = bool(c.get("fleeing"))
                        threat = mind < (p_safe if was_fleeing
                                         else p_flee)
                        if threat:
                            c["fleeing"] = True
                            flee_dir = None
                            if power_target is not None:
                                # all-costs pursuit of the pellet
                                # overrides any lure-away-from-danger
                                flee_dir = self._path_step(
                                    c, (cx, cy), power_target, options)
                            elif self.power:
                                flee_dir = self._lure_step(c, cx, cy,
                                                           options)
                            cand = []
                            for dd, fv, t in zip(options, fvals,
                                                 threats):
                                age = c["step_i"] \
                                    - visit.get(t, -1)
                                # a power-pellet lure step was
                                # already safety-vetted above;
                                # otherwise pure flee
                                if flee_dir is not None \
                                        and dd == flee_dir:
                                    cand.append((0,
                                                 -min(fv, 1 << 29),
                                                 -age, dd))
                                else:
                                    cand.append((1,
                                                 -min(fv, 1 << 29),
                                                 -age, dd))
                            cand.sort(key=lambda t:
                                      (t[0], t[1], t[2]))
                            d = cand[0][3]
                        else:
                            # was fleeing, now safe: drop to graze
                            c["fleeing"] = False
                            ld = self._lure_step(c, cx, cy, options)
                            if ld is not None:
                                d = ld
                            else:
                                cand = []
                                dm = prof["dot_mult"]
                                for dd in options:
                                    score = sum(
                                        1 for k in range(1, 4)
                                        if (cx + dd[0] * k,
                                            cy + dd[1] * k)
                                        in self.dots) * dm
                                    ahead = (cx + dd[0], cy + dd[1])
                                    age = (c["step_i"]
                                           - visit.get(ahead, -1))
                                    cand.append((score, age, dd))
                                cand.sort(key=lambda t:
                                          (-t[0], -t[1]))
                                d = cand[0][2]
                    else:
                        c["fleeing"] = False
                        # LURE: shortest path to the nearest pellet,
                        # with a local graze fallback when nothing is
                        # in reach. Long stretches without a pellet
                        # (pellet-scarce FREE worlds) switch to
                        # ANTI-LOOP EXPLORE: the least-recently-
                        # visited arm wins (dot arms preferred), so
                        # blind wandering becomes systematic coverage
                        # instead of a circuit.
                        if c.get("hungry_d", 0.0) >= EXPLORE_HUNGER:
                            cand = []
                            for dd in options:
                                ahead = (cx + dd[0], cy + dd[1])
                                da = 1 if ahead in self.dots else 0
                                age = c["step_i"] - visit.get(ahead, -1)
                                cand.append((-da, -age, dd))
                            cand.sort(key=lambda t: (t[0], t[1]))
                            d = cand[0][2]
                            c["hungry_d"] -= 10.0
                            c["sweep"] = None
                            c["sweep_steps"] = 0
                        else:
                            ld = self._lure_step(c, cx, cy, options)
                            if ld is not None:
                                d = ld
                            else:
                                cand = []
                                dm = prof["dot_mult"]
                                for dd in options:
                                    score = sum(
                                        1 for k in range(1, 4)
                                        if (cx + dd[0] * k,
                                            cy + dd[1] * k)
                                        in self.dots) * dm
                                    ahead = (cx + dd[0], cy + dd[1])
                                    age = (c["step_i"]
                                           - visit.get(ahead, -1))
                                    cand.append((score, age, dd))
                                cand.sort(key=lambda t:
                                          (-t[0], -t[1]))
                                d = cand[0][2]
            elif len(options) == 1:
                d = options[0]
            visit[(cx, cy)] = c["step_i"]
            # the visit map only feeds anti-shuttle tie-breaks and was
            # never pruned: it grew without bound over a long run (all
            # modes). Keep just the recent entries.
            if len(visit) > 256:
                cut = c["step_i"] - 128
                c["visit"] = visit = {k: v for k, v in visit.items()
                                      if v >= cut}
            px, py = x, y
            step = min(travelled, 1.0)
            x += d[0] * step
            y += d[1] * step
            c["hunger"] += 1
            c["hungry_d"] = c.get("hungry_d", 0.0) + step
            travelled -= step
            warp = self._warped(px, py, x, y, c.get("warp_lock"))
            if warp is not None:
                x, y, ox, oy = warp
                # nudge a FULL cell in off the twin gap: a half-cell
                # offset (x.5) straddles the shader's floor(p+0.5)
                # cell snap and draws the body on the frame row
                x += ox * 1.0
                y += oy * 1.0
                c["warp_lock"] = (int(round(x)), int(round(y)))
                # WARP NO-BACK RULE: remember the twin's inward nudge;
                # the next WARP_NO_BACK_STEPS junction decisions may
                # not send the runner straight back out through the
                # gap (-inward), which read as left-right ping-ponging
                # on the warp tiles
                c["_warp_exit"] = (ox, oy)
                c["_warp_exit_n"] = getattr(self, "_warp_no_back_n",
                                            WARP_NO_BACK_STEPS)
            x = min(max(x, 0.0), self._gw - 1.0)
            y = min(max(y, 0.0), self._gh - 1.0)
            if travelled > 0 and abs(x - round(x)) < 0.05 \
                    and abs(y - round(y)) < 0.05:
                x, y = float(round(x)), float(round(y))
            cc = (int(round(x)), int(round(y)))
            if cc in self.dots or cc in self.power:
                c["chomp_cell"] = cc         # ENTERING a pellet tile
            is_dot = cc in self.dots
            is_power = cc in self.power
            if is_dot or is_power:
                if is_dot:
                    self.dots.discard(cc)
                self._eaten.add(cc)
                self._sync_pixel(cc[0], cc[1])
                self._pix_edits.add(cc)
                c["eat_at"] = self._now
                c["eat"] += 1
                c["hunger"] = 0
                c["hungry_d"] = 0.0
                # EAT AFTERCLOSE (dan, 2026-12-22): a lingering heat
                # blob on the CONSUMED cell — a soft glowing square
                # fading out over ~1.5s (the trail shader path, one
                # uniform slot per stamp, capped at NTRAIL_MAX).
                # POWERED eats stamp heat > 4.0: the shader draws a
                # LARGE FILLED CIRCLE instead of the small square.
                self.trail.append((float(cc[0]), float(cc[1]),
                                   self._now,
                                   EAT_POWER_HEAT if c["inv"] > self._now
                                   else EAT_GLOW_HEAT))
                if len(self.trail) > NTRAIL_MAX:
                    self.trail.popleft()
                if is_power:
                    self.power.discard(cc)
                    # only THIS cube turns invincible
                    c["inv"] = self._now + self._inv_s()
                    # FRIGHT: nearby chasers turn blue and flee for the
                    # same span as the runner's invincibility. On a
                    # small board (SM scale) that is EVERY chaser; on
                    # bigger boards the radius scales with the board.
                    lanes = getattr(self, "_scale_seen", self._gw)
                    if lanes <= FRIGHT_ALL_MAX_GW:
                        rad = 1 << 30
                    else:
                        rad = FRIGHT_RADIUS_FRAC * lanes
                    r2 = rad * rad
                    for ch in self.chasers:
                        if ch[4] <= 0:
                            continue
                        dx = ch[0] - x
                        dy = ch[1] - y
                        if dx * dx + dy * dy <= r2:
                            if len(ch) > 6:
                                ch[6] = self._now + self._inv_s()
                            else:
                                ch.append(self._now + self._inv_s())
                    # POWER PELLET = the ONLY way a new runner spawns:
                    # the child appears ON the pickup cell (all modes),
                    # if under the mode's runner limit
                    if self._runner_limit() > len(self.cubes) \
                            and len(self.cubes) < CUBE_MAX:
                        self._spawn_cube_at(cc[0], cc[1])
                    # and every pellet also brings a fresh chaser
                    # (capped at N+1, or 8 on HUGE) 
                    self._spawn_chasers(1)
                c["odo"] += 1
                if c["odo"] >= MERGE_ODOMETER:
                    self._merge_check(c)
                self._dot_since_power += 1
                if self._dot_since_power >= POWER_EVERY:
                    self._dot_since_power = 0
                    self._place_power(1)
        c["x"], c["y"], c["d"] = x, y, d
        # chomp state machine keyed on TILE ENTRY/EXIT: the mouth opens
        # the frame the cube ENTERS a pellet tile and closes the frame
        # it LEAVES it. Contiguous pellet tiles hold it open (a real
        # Pac-Man chomp run); empty tiles in between close it. The
        # eat-branch sets chomp_cell; EXIT is detected by leaving it.
        cur = (int(round(x)), int(round(y)))
        if c.get("warp_lock") is not None and cur != c["warp_lock"]:
            c["warp_lock"] = None    # walked off the twin: re-arm warps
        if c.get("inside_pellet"):
            if cur != c.get("chomp_cell"):
                c["inside_pellet"] = False
                c["mouth"] = 0.0             # CLOSE on tile exit
        if cur == c.get("chomp_cell") and c.get("chomp_cell") is not None:
            c["inside_pellet"] = True
            # FAST BLINK on/off while ON the pellet tile (a held-open
            # mouth read as static): square wave, opens instantly on
            # entry because the wave starts at phase 0 -> ON
            c["mouth"] = 1.0 if (self._now * CHOMP_BLINK_HZ) % 1.0 < 0.5 \
                else 0.0
        # FLEEING: no mouth — the runner sprints lean-stretched instead
        # (the shader reads c["fleeing"] via u_cuberun). A pellet-eat
        # chomp or a collision still gets its mouth back on that frame.
        if c.get("fleeing") and c.get("eat_at", -9.0) < self._now - 0.01:
            c["mouth"] = 0.0
        # (powered runners chomp ONLY while eating, like normal: the
        # pellet state machine above blinks on pellet tiles, and the
        # STUN branch blinks through a chaser smash — no permanent
        # open-mouth hold while powered)

    def _step_cubes(self, speed, dt):
        """Every cube advances; a split may append a cube mid-loop so
        iterate a snapshot. Afterward: merge starved cubes and cull
        strays far off view."""
        for c in list(self.cubes):
            if c in self.cubes:
                self._step_cube(c, speed, dt)
        self._cleanup_cubes()
        # POWERED SPECTRAL WAKE (dan, 2026-12-22): restored and
        # STRONGER per user request — a dense icy after-trail follows
        # a powered runner. Stamps on every half-cell of travel (the
        # old removal was a cosmetics call; the flood risk it guarded
        # against was the phosphor TRAIL heat blobs, not this).
        for c in self.cubes:
            powered = c["inv"] > self._now
            if powered:
                pos = (int(math.floor(c["x"] + 0.5)),
                       int(math.floor(c["y"] + 0.5)))
                if c.get("it_last") != pos:
                    c["it_last"] = pos
                    self._itrail.append((float(pos[0]), float(pos[1]),
                                         self._now))
                    if len(self._itrail) > 48:
                        self._itrail.popleft()
            elif c.pop("_was_powered", False):
                c["it_last"] = None
            c["_was_powered"] = powered
        while self._itrail and \
                self._now - self._itrail[0][2] > 2.6 + 0.5:
            self._itrail.popleft()

    def _merge_check(self, c):
        """A starved cube (MERGE_ODOMETER cells without eating) merges
        into the nearest other cube when one comes within touching
        distance; the survivor keeps both routes."""
        if len(self.cubes) < 2 or c not in self.cubes:
            return
        cx, cy = round(c["x"]), round(c["y"])
        for other in self.cubes:
            if other is c:
                continue
            d2 = (other["x"] - c["x"]) ** 2 + (other["y"] - c["y"]) ** 2
            if d2 <= 1.0:                     # within ~1 cell
                self.cubes.remove(c)
                if self._primary > self.cubes.index(other) + 1:
                    self._primary -= 1
                return

    def _cleanup_cubes(self):
        """Delete cubes that wandered > CLEANUP_OFFVIEW cells off the
        view, or > MERGE_ODOMETER cells without eating (handled in
        _merge_check when touching another cube). Keep the level alive:
        respawn one if everything gets culled."""
        if not self.cubes:
            return
        vz = float(self._zoom)
        vx0, vy0 = self.cam[0], self.cam[1]
        vw = getattr(self, "_vw", vz * 1.7)
        m = (CLEANUP_OFFVIEW_FREE
             if self._mode_class(getattr(self, "_q", Q_FIXED)) == 2
             else CLEANUP_OFFVIEW)
        kept = []
        for c in self.cubes:
            off = (c["x"] < vx0 - m
                   or c["x"] > vx0 + vw + m
                   or c["y"] < vy0 - m
                   or c["y"] > vy0 + vz + m)
            if not off:
                kept.append(c)
        if len(kept) != len(self.cubes):
            self.cubes = kept
            if kept:
                self._primary = min(self._primary, len(kept) - 1)
            else:
                # every cube wandered away: schedule a fresh one (the
                # pellets are NOT reset — this is not a death)
                self._respawn_at = self._now + RESPAWN_S
        # FREE mode: runners have no count limit, so an off-screen
        # runner is just dead even when others survive — trim any
        # stragglers the margin pass left behind, and treat "all gone"
        # the same way (fresh runner, board not reset)
        if self._mode_class(getattr(self, "_q", Q_FIXED)) == 2:
            vr2 = self._view_rect()
            self.cubes = [c for c in self.cubes
                          if vr2[0] - CLEANUP_OFFVIEW_FREE <= c["x"]
                          <= vr2[2] + CLEANUP_OFFVIEW_FREE
                          and vr2[1] - CLEANUP_OFFVIEW_FREE <= c["y"]
                          <= vr2[3] + CLEANUP_OFFVIEW_FREE]
            if not self.cubes and self._respawn_at <= self._now:
                self._respawn_at = self._now + RESPAWN_S

    def _bfs_field(self, sources, max_dist=24, budget_ms=2.0):
        """BFS distance field over corridor cells from one or more
        sources (multi-source => distance to the NEAREST source).
        Bounded to max_dist steps: chasers spawn >= 12 cells away and
        the flee horizon is 9, so 24 covers every consumer; an
        unbounded flood over an endlessly growing world cost ~9 ms per
        refresh (the lag spikes).
        TIME-BUDGETED (dan, 2026-12-22): a 64-deep flood over a grown
        FREE-mode world visits thousands of cells in pure Python;
        when the wall-clock budget trips the PARTIAL field is returned
        and the caller keeps using it (stale-but-close beats a 100ms
        cpu_sim spike — see the hitch/watchdog log)."""
        dist = {}
        q = deque()
        for s0 in sources:
            if s0 not in dist:
                dist[s0] = 0
                q.append(s0)
        deadline = time.monotonic() + budget_ms * 0.001
        grids_get = self.grid.get
        warps_get = self._warps.get
        while q:
            cx, cy = q.popleft()
            d0 = dist[(cx, cy)]
            if d0 >= max_dist:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                m = (cx + dx, cy + dy)
                if m not in dist and grids_get(m, 1) == 0:
                    dist[m] = d0 + 1
                    q.append(m)
            w = warps_get((cx, cy))
            if w is not None:
                tw = w[0]
                if tw not in dist:
                    dist[tw] = d0 + 1
                    q.append(tw)
            # budget check every 512 pops: cheap, keeps floods from
            # ever owning a frame
            if len(dist) & 511 == 0 and time.monotonic() > deadline:
                break
        return dist

    def _refresh_fields(self, now):
        """Three fields, refreshed a few times a second:
          _field_cc  — multi-source from chasers: distance to the
                       nearest chaser (the runner hunts/flees by it).
          _field_rc  — multi-source from ALL runners: distance to the
                       nearest runner. Un-frightened chasers DESCEND
                       it to hunt.
          _field_inv — multi-source from INVINCIBLE runners only:
                       distance to the nearest powered-up runner.
                       Frightened chasers ASCEND it to flee."""
        inv_cubes = [cu for cu in self.cubes if cu.get("inv", 0.0) > now]
        vuln_cubes = [cu for cu in self.cubes
                      if cu.get("inv", 0.0) <= now]
        cs = [(int(round(c[0])), int(round(c[1])))
              for c in self.chasers if c[4] > 0]
        rs = [(int(round(cu["x"])), int(round(cu["y"])))
              for cu in self.cubes]
        inv_src = inv_cubes and [(int(round(cu["x"])), int(round(cu["y"])))
                                 for cu in inv_cubes] or []
        vuln_src = vuln_cubes and [(int(round(cu["x"])),
                                    int(round(cu["y"])))
                                   for cu in vuln_cubes] or []
        # SPREAD THE FLOODS (dan, 2026-12-22): each field now carries
        # its OWN period offset so all four BFS runs never land in the
        # same frame. Stagger: rc at t+0, vuln at +0.0625, cc at
        # +0.125, inv at +0.1875 within each 0.25s window.
        PH_RCS, PH_VULN, PH_CC, PH_INV = 0.0, 0.0625, 0.125, 0.1875
        if not cs:
            self._field_cc = {}
        elif (now + PH_CC - getattr(self, "_field_cc_t", -9.0)) >= 0.25:
            self._field_cc = self._bfs_field(cs)
            self._field_cc_t = now
        if (now + PH_RCS - getattr(self, "_field_rc_t", -9.0)) >= 0.25:
            # 64 deep (was 24): chasers beyond the old horizon saw all
            # directions as "unknown" and orbited deterministically,
            # sometimes never re-entering field coverage at all
            self._field_rc = (self._bfs_field(rs, FIELD_RC_DIST)
                              if rs else {})
            self._field_rc_t = now
        if inv_src:
            if (now + PH_INV - getattr(self, "_field_inv_t", -9.0)) >= 0.25:
                self._field_inv = self._bfs_field(inv_src)
                self._field_inv_t = now
        else:
            self._field_inv = {}
        if (now + PH_VULN - getattr(self, "_field_vuln_t", -9.0)) >= 0.25:
            # vulnerable (UNPOWERED) runners only: frightened chasers
            # hunt these when close — killing one is worth a HALF
            # power pellet (see _check_collisions half_power)
            self._field_vuln = (self._bfs_field(vuln_src)
                                if vuln_src else {})
            self._field_vuln_t = now

    def _step_chasers(self, dt, now):
        """Chasers walk the shortest path to the nearest runner.
        Frightened chasers (ch[6] = fright expiry time) crawl and
        flee the nearest INVINCIBLE runner instead; when their fright
        expires they resume hunting."""
        if not self.chasers:
            return
        self._refresh_fields(now)
        inv_any = any(cu.get("inv", 0.0) > now for cu in self.cubes)
        frc = getattr(self, "_field_rc", {})
        finv = getattr(self, "_field_inv", {})
        for ch in self.chasers:
            if ch[4] <= 0:
                continue
            if not inv_any:
                ch[6] = 0.0              # no powered runner: no fright
            fright = ch[6] > now
            x, y, d = ch[0], ch[1], ch[2]
            # FRIGHTENED: spin BACKWARDS at HALF the normal rate;
            # fright crawl is 0.75x normal speed (was 0.55)
            spd = CHASER_SPEED * (0.75 if fright else 1.0)
            travelled = spd * dt
            while travelled > 1e-4:
                cx, cy = int(round(x)), int(round(y))
                dirs = self._dirs_at(cx, cy)
                if not dirs:
                    break
                back = (-d[0], -d[1])
                options = [dd for dd in dirs if dd != back] or [back]
                # WARP NO-BACK RULE (chasers): after exiting a warp the
                # outward direction is barred for WARP_NO_BACK_STEPS
                # junction decisions, same rule as the runners.
                wex = ch[10] if len(ch) > 10 else None
                if wex is not None:
                    wout = (-wex[0], -wex[1])
                    if len(options) > 1:
                        filtered = [dd for dd in options if dd != wout]
                        if filtered:
                            options = filtered
                    n = (ch[11] if len(ch) > 11 else 1) - 1
                    if n <= 0 and len(ch) > 10:
                        ch[10] = None
                        if len(ch) > 11:
                            ch[11] = 0
                    elif len(ch) > 11:
                        ch[11] = n
                if len(options) > 1:
                    rec = ch[9] if len(ch) > 9 else None
                    def lru(dd):
                        if rec is None:
                            return 0
                        try:
                            return rec.index((cx + dd[0], cy + dd[1]))
                        except ValueError:
                            return -1
                    if fright:
                        fv = getattr(self, "_field_vuln", {})
                        near_vuln = (fv.get((cx, cy), 1 << 30)
                                     <= FRIGHT_HUNT_RADIUS)
                        if near_vuln and fv:
                            # HUNT the nearby vulnerable runner —
                            # killing one is worth half a power pellet
                            cand = [(fv.get((cx + dd[0], cy + dd[1]),
                                            1 << 30), lru(dd), dd)
                                    for dd in options]
                            cand.sort(key=lambda t: (t[0], t[1]))
                        elif finv:
                            # no vulnerable runner in range: run AWAY
                            # from the nearest invincible runner
                            cand = [(-finv.get((cx + dd[0], cy + dd[1]),
                                                1 << 30), lru(dd), dd)
                                    for dd in options]
                            cand.sort(key=lambda t: (t[0], t[1]))
                        else:
                            # PATROL FOOD: no one to hunt or flee —
                            # head for the nearest remaining dots /
                            # power pellets (greedy 3-cell lookahead,
                            # power pellets weigh 3x), LRU tie-break
                            # so they spread out
                            cand = []
                            for dd in options:
                                px_, py_ = cx, cy
                                food = 0
                                for k in range(1, 4):
                                    px_ += dd[0]
                                    py_ += dd[1]
                                    if (px_, py_) in self.dots:
                                        food += 1
                                    elif (px_, py_) in self.power:
                                        food += 3
                                cand.append((-food, lru(dd), dd))
                            cand.sort(key=lambda t: (t[0], t[1]))
                    else:
                        # FEARLESS, colour-specific behaviour:
                        #   RED    aggressive: hunts a POWERED runner
                        #          (walks right into the zap)
                        #   PINK   evasive: flees powered runners,
                        #          hunts unpowered ones
                        #   GREEN  classic: hunts the nearest runner
                        #   YELLOW pellet magnet: hunts when a runner
                        #          is within YELLOW_CHASE_RADIUS,
                        #          otherwise hovers around the nearest
                        #          power pellet
                        col = ch[3]
                        if col == CH_RED and finv:
                            # seek the nearest POWERED runner
                            cand = [(finv.get((cx + dd[0], cy + dd[1]),
                                              1 << 30), lru(dd), dd)
                                    for dd in options]
                            cand.sort(key=lambda t: (t[0], t[1]))
                        elif col == CH_PINK and finv:
                            # flee a powered runner; otherwise fall
                            # through to the unpowered hunt (frc is
                            # rebuilt without the powered ones if
                            # none are vulnerable... simplest is to
                            # ascend finv)
                            cand = [(-finv.get((cx + dd[0], cy + dd[1]),
                                               1 << 30), lru(dd), dd)
                                    for dd in options]
                            cand.sort(key=lambda t: (t[0], t[1]))
                        elif col == CH_YELLOW:
                            # hunt a nearby runner for a small radius
                            fv_ = frc.get((cx, cy), 1 << 30)
                            if fv_ <= YELLOW_CHASE_RADIUS:
                                cand = [(frc.get((cx + dd[0], cy + dd[1]),
                                                 1 << 30), lru(dd), dd)
                                        for dd in options]
                                cand.sort(key=lambda t: (t[0], t[1]))
                            else:
                                # hover around the nearest power pellet
                                tp = self._nearest_power(cx, cy)
                                if tp is not None:
                                    cand = [
                                        (abs(cx + dd[0] - tp[0])
                                         + abs(cy + dd[1] - tp[1]),
                                         lru(dd), dd)
                                        for dd in options]
                                    cand.sort(key=lambda t: (t[0], t[1]))
                                else:
                                    cand = [(frc.get((cx + dd[0],
                                                      cy + dd[1]),
                                                     1 << 30),
                                             lru(dd), dd)
                                            for dd in options]
                                    cand.sort(key=lambda t: (t[0], t[1]))
                        else:
                            # GREEN (and RED/PINK with no powered
                            # runner to react to): hunt the nearest
                            # runner; when several arms tie (outside
                            # the field horizon) the least-recently-
                            # walked arm wins, so the wander is
                            # systematic coverage, not a deterministic
                            # circuit that can orbit forever
                            cand = [(frc.get((cx + dd[0], cy + dd[1]),
                                              1 << 30), lru(dd), dd)
                                    for dd in options]
                            cand.sort(key=lambda t: (t[0], t[1]))
                    d = cand[0][2]
                else:
                    d = options[0]
                ppx, ppy = x, y
                step = min(travelled, 1.0)
                x += d[0] * step
                y += d[1] * step
                travelled -= step
                lk = ch[8] if len(ch) > 8 else None
                warp = self._warped(ppx, ppy, x, y, lk)
                if warp is not None:
                    x, y, ox, oy = warp
                    # full-cell nudge (see _step_cube: half-cell
                    # straddles the shader's floor(p+0.5) snap)
                    x += ox * 1.0
                    y += oy * 1.0
                    nlk = (int(round(x)), int(round(y)))
                    if len(ch) > 8:
                        ch[8] = nlk
                    else:
                        ch.append(nlk)
                    # WARP NO-BACK RULE (chasers): remember the twin's
                    # inward nudge + arm the countdown (indices 10/11
                    # may be absent on pre-scheme chaser records)
                    while len(ch) < 12:
                        ch.append(None)
                    ch[10] = (ox, oy)
                    ch[11] = getattr(self, "_warp_no_back_n",
                                     WARP_NO_BACK_STEPS)
                x = min(max(x, 0.0), self._gw - 1.0)
                y = min(max(y, 0.0), self._gh - 1.0)
            ch[0], ch[1], ch[2] = x, y, d
            lk = ch[8] if len(ch) > 8 else None
            if lk is not None and (int(round(x)), int(round(y))) != lk:
                ch[8] = None
            if len(ch) > 9:
                cell = (int(round(x)), int(round(y)))
                if not ch[9] or ch[9][-1] != cell:
                    ch[9].append(cell)
            # ghost trail: stamp a wisp when the chaser enters a cell
            ccx, ccy = int(round(x)), int(round(y))
            last = ch[5] if len(ch) > 5 else None
            if (ccx, ccy) != last:
                if len(ch) > 5:
                    ch[5] = (ccx, ccy)
                else:
                    ch.append((ccx, ccy))
                self._chtrail.append((float(ccx), float(ccy),
                                      now, float(ch[3])))
                if len(self._chtrail) > CHTRAIL_MAX:
                    self._chtrail.popleft()

    def _check_collisions(self, now):
        """Any runner vs a chaser whose cells TOUCH: exactly
        one of them dies. Both sprites render snapped to their cell
        centre (floor(p + 0.5)), so adjacent cells render as a
        near-touch — adjacency must count as contact or the two read
        as walking straight through each other.

        Cases:

        - FRIGHTENED chaser (ch[6] > now) vs an UNPOWERED runner: the
          chaser dies and the runner is granted a HALF-length power-up
          (_inv_s() / 2, like a half-power pellet).
        - FRIGHTENED chaser vs a POWERED runner: chaser dies, power
          kept (no impact).
        - FEARLESS chaser vs a POWERED runner: chaser dies, an impact
          explosion plays on the runner, its power-up is burned, and
          the runner is STUNNED for STUN_S seconds (holds position).
        - FEARLESS chaser vs an UNPOWERED runner: the runner dies.
        """
        if not self.cubes or not self.chasers:
            return
        inv = {id(cu): cu.get("inv", 0.0) > now for cu in self.cubes}
        impact = []            # runners to strip of power + stun
        dead = []              # runners that die
        half_power = []        # runners gaining half power from a frightened kill
        for cu in list(self.cubes):
            rx, ry = cu["x"], cu["y"]
            for ch in self.chasers:
                if ch[4] <= 0:
                    continue
                dx, dy = ch[0] - rx, ch[1] - ry
                # collide when the sprites' CELLS touch (same or
                # adjacent): with both drawn at their snapped cell
                # centres, adjacent cells render as a near-touch and
                # MUST kill, or they read as passing through
                if dx * dx + dy * dy <= 1.0:
                    if ch[6] > now:
                        self._kill_chaser(ch, now)
                        if not inv[id(cu)]:
                            half_power.append(cu)
                    elif inv[id(cu)]:
                        self._kill_chaser(ch, now)
                        impact.append(cu)
                        break
                    else:
                        dead.append(cu)
                        break
        for cu in impact:
            # impact explosion ON THE RUNNER + power-up burned +
            # stun: the runner holds still for STUN_S
            self.dying.append({"x": cu["x"], "y": cu["y"],
                               "t0": now, "kind": 2.0})
            cu["inv"] = 0.0
            cu["stun_until"] = now + STUN_S
        for cu in half_power:
            # unpowered runner killed a frightened chaser: half-length
            # power-up (like eating half a power pellet)
            cu["inv"] = max(cu.get("inv", 0.0),
                            now + self._inv_s() * 0.5)
        if any(c[4] <= 0 for c in self.chasers):
            # chasers killed are simply gone; the cap refills on the
            # next power pellet
            pass
        self.chasers = [c for c in self.chasers if c[4] > 0]
        for cu in dead:
            self._cube_destroyed(now, cu)

    def _trim_left(self, cols):
        """Drop `cols` columns off the left edge. A straight cut can
        split the corridor (a path that looped through the dropped
        area); back the cut off to the largest `c` <= cols that leaves
        the remaining maze connected. Costs a BFS, so a failed attempt
        is not retried until the camera has moved a few cells on."""
        if self.cam[0] < cols:
            return
        if self.cam[0] < self._trim_retry_at:
            return
        gw = self._gw
        cut = None
        for c in range(cols, max(0, cols - 4), -1):
            ng = {}
            for (x, y), v in self.grid.items():
                if x >= c:
                    ng[(x - c, y)] = v
            if _corridor_connected(ng):
                cut = c
                break
        if cut is None:
            self._trim_retry_at = self.cam[0] + 4.0
            return
        ng = {}
        for (x, y), v in self.grid.items():
            if x >= cut:
                ng[(x - cut, y)] = v
        self.grid = ng
        self._gw = gw - cut
        self.dots = {(x - cut, y) for (x, y) in self.dots if x >= cut}
        self._eaten = {(x - cut, y) for (x, y) in self._eaten if x >= cut}
        self.power = {(x - cut, y) for (x, y) in self.power if x >= cut}
        self.chasers = [c for c in self.chasers if c[0] >= cut]
        for c in self.chasers:
            c[0] -= cut
        self.trail = deque((x - cut, y, b, h)
                           for (x, y, b, h) in self.trail if x - cut >= 0)
        self._chtrail = deque((x - cut, y, b, ci)
                              for (x, y, b, ci) in self._chtrail
                              if x - cut >= 0)
        self._itrail = deque((x - cut, y, b)
                             for (x, y, b) in self._itrail
                             if x - cut >= 0)
        self._mark_walls_dirty()
        kept = []
        for cu in self.cubes:
            cu["x"] -= cut
            if cu["x"] >= -1.0:
                kept.append(cu)
        if kept:
            self.cubes = kept
            self._primary = min(max(0, self._primary), len(self.cubes) - 1)
        else:
            self.cubes = []
            self._spawn_cubes()
        self.cam[0] -= cut
        self.cam_target[0] -= cut

    def _trim_area(self):
        """FREE-mode analogue of _trim_left: cut rows/columns that sit
        more than TRIM_MARGIN cells outside the camera view on any of
        the four sides, so the world (and every per-frame cost keyed
        to its size) stays bounded while roaming. Left/bottom cuts
        shift coordinates like _trim_left; right/top cuts just drop
        cells. Each cut is connectivity-checked and throttled by the
        shared _trim_retry_at timer."""
        if not self.grid:
            return
        # time throttle (was a camera-advance gate: in FREE the camera
        # hovers around the runner, so trimming could starve for
        # minutes and the world grew without bound, along with every
        # per-frame cost keyed to its size)
        if self._now - getattr(self, "_trim_scan_t", -9.0) < 0.5:
            return
        self._trim_scan_t = self._now
        gw, gh = self._gw, self._gh
        vz = float(self._zoom)
        vw = getattr(self, "_vw", vz * 1.7)   # view width in cells
        m = TRIM_MARGIN
        cx0, cy0 = int(self.cam[0]), int(self.cam[1])
        cx1, cy1 = cx0 + int(vw) + 1, cy0 + int(vz) + 1

        # the grid is always a full rectangle (gen / extend / remap all
        # keep it so): bounds are known, no O(world) scan needed
        minx, miny, maxx, maxy = 0, 0, gw - 1, gh - 1

        cut_l = max(0, cx0 - m - minx)
        cut_b = max(0, cy0 - m - miny)
        cut_r = max(0, maxx - cx1 - m)
        cut_t = max(0, maxy - cy1 - m)
        total = cut_l + cut_b + cut_r + cut_t
        if total < TRIM_MIN_CUT:
            return
        # never shrink the world below the view itself
        if gw - cut_l - cut_r < int(vw) + 2 \
                or gh - cut_b - cut_t < int(vz) + 2:
            return
        if self.cam[0] < cut_l or self.cam[1] < cut_b:
            return

        def _remap(dx, dy, keep_x_max=None, keep_y_max=None,
                   drop_l=0, drop_b=0):
            ng = {}
            for (x, y), v in self.grid.items():
                nx, ny = x - dx, y - dy
                if keep_x_max is not None and nx > keep_x_max:
                    continue
                if keep_y_max is not None and ny > keep_y_max:
                    continue
                if nx >= 0 and ny >= 0:
                    ng[(nx, ny)] = v
            return ng

        # left cut (shift) — connectivity-checked
        if cut_l:
            found = None
            for c in range(cut_l, max(0, cut_l - 4), -1):
                ng = _remap(c, 0)
                if _corridor_connected(ng):
                    found = c
                    break
            if found:
                cut_l = found
                self.grid = _remap(found, 0)
            else:
                cut_l = 0
                self._trim_retry_at = self.cam[0] + 4.0
        # right cut (pure drop)
        if cut_r:
            self.grid = _remap(0, 0, keep_x_max=gw - cut_r - 1)
        # bottom cut (shift) — connectivity-checked
        if cut_b:
            found = None
            for c in range(cut_b, max(0, cut_b - 4), -1):
                ng = _remap(0, c)
                if _corridor_connected(ng):
                    found = c
                    break
            if found:
                cut_b = found
                self.grid = _remap(0, found)
            else:
                cut_b = 0
                self._trim_retry_at = self.cam[0] + 4.0
        # top cut (pure drop)
        if cut_t:
            self.grid = _remap(0, 0, keep_y_max=gh - cut_t - 1)

        if cut_l == 0 and cut_b == 0 and cut_r == 0 and cut_t == 0:
            self._trim_retry_at = self.cam[0] + 4.0
            return

        dx, dy = cut_l, cut_b
        self._gw = gw - cut_l - cut_r
        self._gh = gh - cut_b - cut_t
        self.dots = {(x - dx, y - dy) for (x, y) in self.dots
                     if dx <= x <= dx + self._gw - 1
                     and dy <= y <= dy + self._gh - 1}
        self._eaten = {(x - dx, y - dy) for (x, y) in self._eaten
                       if dx <= x <= dx + self._gw - 1
                       and dy <= y <= dy + self._gh - 1}
        self.power = {(x - dx, y - dy) for (x, y) in self.power
                      if dx <= x <= dx + self._gw - 1
                      and dy <= y <= dy + self._gh - 1}
        for ch in self.chasers:
            ch[0] -= dx
            ch[1] -= dy
        self.chasers = [ch for ch in self.chasers
                        if 0 <= ch[0] < self._gw and 0 <= ch[1] < self._gh]
        self.trail = deque((x - dx, y - dy, b, h)
                           for (x, y, b, h) in self.trail
                           if dx <= x <= dx + self._gw - 1
                           and dy <= y <= dy + self._gh - 1)
        self._chtrail = deque((x - dx, y - dy, b, ci)
                              for (x, y, b, ci) in self._chtrail
                              if dx <= x <= dx + self._gw - 1
                              and dy <= y <= dy + self._gh - 1)
        self._itrail = deque((x - dx, y - dy, b)
                             for (x, y, b) in self._itrail
                             if dx <= x <= dx + self._gw - 1
                             and dy <= y <= dy + self._gh - 1)
        for cu in self.cubes:
            cu["x"] -= dx
            cu["y"] -= dy
        self.cam[0] -= dx
        self.cam[1] -= dy
        self.cam_target[0] -= dx
        self.cam_target[1] -= dy
        self._mark_walls_dirty()
        self._bump_grid_ver()
        self._trim_retry_at = self.cam[0] + 4.0

    def _shift_all(self, dx, dy):
        """Translate dots/trail/feeder/cam when the WORLD ORIGIN moved
        (call right after _extend_left/_extend_down, which already
        re-keyed the grid themselves)."""
        if dx == 0 and dy == 0:
            return
        self.dots = {(x + dx, y + dy) for (x, y) in self.dots}
        self._eaten = {(x + dx, y + dy) for (x, y) in self._eaten}
        self._mark_walls_dirty()
        self.power = {(x + dx, y + dy) for (x, y) in self.power}
        for ch in self.chasers:
            ch[0] += dx
            ch[1] += dy
        self.trail = deque((x + dx, y + dy, b, h)
                           for (x, y, b, h) in self.trail)
        self._chtrail = deque((x + dx, y + dy, b, ci)
                              for (x, y, b, ci) in self._chtrail)
        self._itrail = deque((x + dx, y + dy, b)
                             for (x, y, b) in self._itrail)
        for cu in self.cubes:
            cu["x"] += dx
            cu["y"] += dy
        self.cam[0] += dx
        self.cam[1] += dy
        self.cam_target[0] += dx
        self.cam_target[1] += dy

    def _ensure_area(self, x0, y0, x1, y1):
        """Extend the maze any direction the viewport region needs,
        keeping a margin so generation never runs behind the camera.
        Chunk sizes are even so the lane parity stays aligned.

        TIME-SLICED: extension costs ~5-30 ms per 48-cell chunk on a
        grown world, so work is doled out in 16-cell slices within a
        per-frame wall-clock budget (EXT_BUDGET_MS). A big extension is
        finished over the following frames; the camera keeps a 6-cell
        margin so a slice or two of slack is invisible. If the budget
        is already blown by the last slice, this frame stops extending
        and tries again next frame (the stall does not compound)."""
        MARGIN = 6
        SLICE = 16          # even -> lane parity preserved
        t_budget = time.perf_counter() + EXT_BUDGET_MS / 1000.0
        regions = []
        while True:
            if x1 > self._gw - MARGIN:
                gx = self._gw
                gy = self._gh
                self.grid, self._gw = _extend_right(
                    self.grid, self._gw, self._gh, SLICE)
                regions.append((gx, 0, gx + SLICE, gy))
            elif x0 < MARGIN:
                self.grid, self._gw = _extend_left(
                    self.grid, self._gw, self._gh, SLICE)
                self._shift_all(SLICE, 0)
                regions = [(rx0 + SLICE, ry0, rx1 + SLICE, ry1)
                           for (rx0, ry0, rx1, ry1) in regions]
                regions.append((0, 0, SLICE, self._gh))
                x0 += SLICE
                x1 += SLICE
            elif y1 > self._gh - MARGIN:
                gy = self._gh
                self.grid, self._gh = _extend_up(
                    self.grid, self._gw, self._gh, SLICE)
                regions.append((0, gy, self._gw, gy + SLICE))
            elif y0 < MARGIN:
                self.grid, self._gh = _extend_down(
                    self.grid, self._gw, self._gh, SLICE)
                self._shift_all(0, SLICE)
                regions = [(rx0, ry0 + SLICE, rx1, ry1 + SLICE)
                           for (rx0, ry0, rx1, ry1) in regions]
                regions.append((0, 0, self._gw, SLICE))
                y0 += SLICE
                y1 += SLICE
            else:
                break          # everything in range
            if time.perf_counter() >= t_budget:
                # out of budget this frame — the rest waits for the
                # next one. Refresh dots so the world is consistent.
                return self._after_extend(bool(regions),
                                          complete=False, regions=regions)
        return self._after_extend(bool(regions), complete=True,
                                  regions=regions)

    def _after_extend(self, grew, complete, regions=None):
        """Bookkeeping after world extension. Power pellets are only
        placed once the requested area is FULLY covered (a sliced
        extension spans several frames; without the guard each frame
        would add another pellet). The open-square repair and dot
        refresh are scoped to the NEW cells (whole-world scans ran
        every extend frame on a grown FREE-mode world)."""
        if grew:
            if not regions:
                self._fix_open_squares()
                self._refresh_dots()
            else:
                for (rx0, ry0, rx1, ry1) in regions:
                    # open squares straddle the seam: grow by 2, the
                    # fixer clamps to the grid itself
                    self._fix_open_squares(rx0 - 2, ry0 - 2,
                                           rx1 + 1, ry1 + 1)
                    self._refresh_dots((rx0, ry0, rx1, ry1))
            if complete:
                self._place_power(1)
            self._mark_walls_dirty()

    # ---- wall texture ----------------------------------------------------
    def _mark_walls_dirty(self):
        self._walls_dirty = True

    def _sync_pixel(self, x, y):
        """Patch one cell in the persistent CPU mirror of the wall
        texture after an incremental edit (dot eaten). O(1); the
        upload itself still happens once when the frame binds."""
        buf = getattr(self, "_wall_buf", None)
        if buf is None or not (0 <= x < buf.shape[1]
                               and 0 <= y < buf.shape[0]):
            return
        if (x, y) in self._eaten:
            buf[y, x, 1] = 255            # eaten-dot flag
        if self.grid.get((x, y), 0) == 1:
            band = (self._bands.get((x, y), 0) if self._bands_ver
                    == self._grid_ver else 0)
            buf[y, x, 0] = 255
            buf[y, x, 2] = (band + 1) * 50
        else:
            buf[y, x, 0] = 0
            buf[y, x, 2] = 0

    def _ensure_bands(self):
        """Label every wall cell with the audio band of its wall
        island: each connected wall component hashes (stable on its
        min cell) to one of the 5 bands. Cached: recomputed only when
        the grid topology changed (grid_ver bumped)."""
        if self._bands_ver == self._grid_ver:
            return self._bands
        bands = {}
        seen = set()
        g = self.grid
        for key, v in g.items():
            if v != 1 or key in seen:
                continue
            comp = []
            st = [key]
            seen.add(key)
            while st:
                c = st.pop()
                comp.append(c)
                cx, cy = c
                for n in ((cx + 1, cy), (cx - 1, cy),
                          (cx, cy + 1), (cx, cy - 1)):
                    if n not in seen and g.get(n, 0) == 1:
                        seen.add(n)
                        st.append(n)
            # hash the island on its lowest cell + size: islands that
            # split or merge get fresh bands, small edits keep them
            h = (comp[0][0] * 73856093 ^ comp[0][1] * 19349663
                 ^ len(comp) * 83492791) & 0x7fffffff
            band = h % 5
            for c in comp:
                bands[c] = band
        self._bands = bands
        self._bands_ver = self._grid_ver
        return bands

    def _upload_walls(self, ctx, prog=None):
        # RGBA texture: this driver (Apple Metal) returns 0 for every
        # texelFetch on 1-component textures, so the wall grid lives in
        # the RED channel of an RGBA texture (walls 255, corridors 0).
        # RED = wall, GREEN = eaten-dot flag (255 once consumed).
        # rebuild + upload ONLY when the wall/eaten state changed since
        # the last upload — a full rebuild is ~2 ms, which was pure
        # waste every frame when nothing moved.
        gw, gh = self._gw, self._gh
        need_rebuild = (
            self._wall_tex is None
            or self._wall_tex.size != (gw, gh)
            or self._wall_buf is None
            or self._wall_buf.shape[:2] != (gh, gw)
            or getattr(self, "_walls_dirty", False))
        if need_rebuild:
            # full rebuild (resize / regen / extend): recompute all
            # cells from the grid + bands
            self._wall_buf = np.zeros((gh, gw, 4), dtype=np.uint8)
            # the band bytes are only READ by the two EQ palettes;
            # computing the whole-world island labelling for the other
            # 11 palettes was pure waste on every rebuild
            bands = (self._ensure_bands()
                     if getattr(self, "_eq_mode_prev", 0.0) > 0.5 else {})
            for (x, y), v in self.grid.items():
                if 0 <= x < gw and 0 <= y < gh and v == 1:
                    self._wall_buf[y, x, 0] = 255
                    self._wall_buf[y, x, 2] = \
                        (bands.get((x, y), 0) + 1) * 50
            for (x, y) in self._eaten:
                if 0 <= x < gw and 0 <= y < gh:
                    self._wall_buf[y, x, 1] = 255
            # warp gap cells carry no dot (and never will): bake them
            # as eaten so cellDot() is false and nothing renders there.
            # ALPHA = 255 marks them as tunnel mouths: the shader reads
            # the marker to render the space BEYOND the grid in line
            # with the gap as black void instead of frame wall, so the
            # portals look like openings, not sealed sockets.
            for (x, y) in self._warps:
                if 0 <= x < gw and 0 <= y < gh:
                    self._wall_buf[y, x, 1] = 255
                    self._wall_buf[y, x, 3] = 255
            self._wall_buf.setflags(write=True)
            data = self._wall_buf.tobytes()
            if self._wall_tex is None or self._wall_tex.size != (gw, gh):
                if self._wall_tex is not None:
                    self._wall_tex.release()
                self._wall_tex = ctx.texture((gw, gh), 4, data)
                self._wall_tex.filter = (moderngl_nearest,
                                         moderngl_nearest)
            else:
                self._wall_tex.write(data)
        elif self._pix_edits:
            # incremental: copy only the touched rows into the GPU
            ys = sorted({y for (_x, y) in self._pix_edits})
            h0, h1 = ys[0], ys[-1] + 1
            sub = self._wall_buf[h0:h1]
            self._wall_tex.write(sub.tobytes(),
                                 viewport=(0, h0, gw, h1 - h0))
        self._pix_edits = set()
        self._walls_dirty = False
        self._wall_tex.use(WALL_TEX_UNIT)
        if prog is not None:
            self._set(prog, "u_tex", WALL_TEX_UNIT)

    # ---- per-frame -----------------------------------------------------
    def on_clear_key(self, app):
        """SPACE: reset the scene — fresh maze, one runner, one chaser."""
        import time as _t
        now = _t.perf_counter() - app.t0 if hasattr(app, "t0") else 0.0
        self.trans = None
        self.dying = []
        self.trail.clear()
        self._itrail.clear()
        self.finale = None            # manual reset skips the finale
        self.spinners = []
        self._resume_chasers = None
        self._layout_key = None      # force a full re-layout next update
        self._placeholder_reset(now)
        return True

    def _placeholder_reset(self, now):
        self._trap_t = -9.0

    def _refresh_dots_once(self):
        """Latch: True only the first frame the board reads empty, so
        the board-clear game over fires exactly once per cycle."""
        if not getattr(self, "_board_clear_latched", False):
            self._board_clear_latched = True
            return True
        return False
        self._respawn_at = 0.0
        self._beats = 0

    def _mode_class(self, q):
        """0 = screen-fixed (FIXED, TEMPO), 1 = right-growing
        (SIDESCROLL), 2 = all-direction (FREE)."""
        if q in (Q_FIXED, Q_TEMPO):
            return 0
        if q == Q_SIDE:
            return 1
        return 2

    def _layout(self, q, lanes, zoom, aspect, now):
        """(Re)generate the world for the current screen geometry.
        The view shows aspect*zoom cells across and zoom cells tall
        (zoom == _lane_grid_size(lanes, aspect), so the view is the
        whole maze for the screen-fixed modes: no scrolling)."""
        mclass = self._mode_class(q)
        key = (lanes, zoom, mclass, round(aspect, 3))
        if key == self._layout_key:
            return False
        self._layout_key = key
        self._scale_seen = lanes
        self._scale_idx = SCALE_LANES.index(lanes) if lanes in SCALE_LANES else 0
        self._zoom = zoom
        # breathing pad (FIXED/TEMPO only): when the board lands in a
        # near-exact fit with the window the frame walls graze the
        # screen edge (slack ~ 0..1 cell). Pad the visible zoom so the
        # framed maze floats with >= ~1 cell of air per side. Generous
        # fits and strong clips need nothing; other modes never pad.
        self._vis_pad = 0.0
        if mclass == 0:
            slack = aspect * zoom - lanes
            if -0.8 <= slack < 1.0:
                self._vis_pad = max(0.0, 1.0 - slack)
        self._gw = lanes
        self._gh = zoom
        self.cam = [0.0, 0.0]
        self.cam_target = [0.0, 0.0]
        self.trans = None
        self._beats = 0
        self.grid = _gen_maze(self._gw, self._gh)
        self._apply_frame()
        self._fix_open_squares()
        _fix_pinches(self.grid, self._gw, self._gh)
        self._eaten.clear()
        self._tempo_moved = set()
        self._refresh_dots()
        self._mark_walls_dirty()
        self._bump_grid_ver()
        self.trail.clear()
        self._itrail.clear()
        self.power = set()
        self.chasers = []
        self._chtrail.clear()
        self._dot_since_power = 0
        self._spawn_cubes()
        if mclass == 0:
            self._place_power_corners()
        self._place_power(POWER_START_COUNT)
        self._spawn_start_chasers()
        self._trap_t = -9.0
        self._respawn_at = 0.0
        self._board_clear_latched = False
        self._cycle_t0 = getattr(self, "_now", 0.0)
        self._chaser_spawn_t = None    # periodic chaser spawn: fresh clock
        return True

    def _place_power_corners(self):
        """Seed power pellets at the four screen corners (nearest
        corridor cell to each corner)."""
        for (cx, cy) in ((2, 2), (self._gw - 3, 2),
                         (2, self._gh - 3), (self._gw - 3, self._gh - 3)):
            c = self._nearest_corridor(max(1, cx), max(1, cy))
            if (c is not None and c not in self.power
                    and c not in self._eaten and c not in self._warps):
                if all((c[0] - px) ** 2 + (c[1] - py) ** 2
                       >= POWER_MIN_SEP ** 2 for (px, py) in self.power):
                    self.power.add(c)

    # ---- TEMPO: in-place maze mutation --------------------------------
    def _tempo_mutate(self, now):
        """Rewire the maze in place, CONSERVING the game state.

        Primitive: the LANE-LINK SWAP — one corridor link between two
        lane squares is walled up while a wall cell beside another
        lane square is opened. This is the smallest change the lane
        lattice can express (single-cell granularity), so uniform
        2x2/3x3 patches (which almost never exist on a lattice maze)
        are not needed. It preserves every TEMPO requirement:

          - dots/pellets are TRANSFERRED, never created or destroyed:
            a dot on the closed link re-homes onto the opened wall
            cell (types kept), so counts are invariant;
          - every swap is verified: rim rules (no 2x2 plazas, no
            diagonal pinches) at both cells AND full corridor
            connectivity, so the maze always stays solvable;
          - flip cells (plus a 1-cell halo) are never within
            TEMPO_SAFE of any runner or chaser, and never on a warp
            gap or its shoulder;
          - the swap happens away from actors: sections with people
            in them are untouched (the connectivity guarantee means
            nobody can be trapped either way).

        TEMPO_PATCHES swaps per call; typical acceptance ~30%."""
        if not self.grid:
            return
        gw, gh = self._gw, self._gh
        # cells that must not be flipped, nor flipped right next to
        avoid = set()
        for cu in self.cubes:
            ax, ay = int(round(cu["x"])), int(round(cu["y"]))
            for dx in range(-TEMPO_SAFE, TEMPO_SAFE + 1):
                for dy in range(-TEMPO_SAFE, TEMPO_SAFE + 1):
                    avoid.add((ax + dx, ay + dy))
        for ch in self.chasers:
            if ch[4] <= 0:
                continue
            ax, ay = int(round(ch[0])), int(round(ch[1]))
            for dx in range(-TEMPO_SAFE, TEMPO_SAFE + 1):
                for dy in range(-TEMPO_SAFE, TEMPO_SAFE + 1):
                    avoid.add((ax + dx, ay + dy))

        def warp_safe(c):
            return (c not in self._warps
                    and all((c[0] + dx, c[1] + dy) not in self._warps
                            for dx, dy in ((1, 0), (-1, 0),
                                           (0, 1), (0, -1))))

        def rim_ok(c):
            return all(not _is_bad_block(self.grid, c[0] + dx,
                                         c[1] + dy)
                       for dx in (-1, 0, 1) for dy in (-1, 0, 1))

        patches = 0
        tries = 0
        moved_cells = set()   # cells a swap in THIS call placed a dot on
        t_budget = time.perf_counter() + TEMPO_BUDGET_MS / 1000.0
        want = TEMPO_PATCHES_BY_SCALE[
            getattr(self, "_scale_idx", 0) % len(TEMPO_PATCHES_BY_SCALE)]
        while patches < want and tries < want * 16 \
                and time.perf_counter() < t_budget:
            tries += 1
            # candidate link: a corridor cell adjacent to a lane square
            lx = 2 * random.randrange(1, max(1, (gw - 2) // 2))
            ly = 2 * random.randrange(1, max(1, (gh - 2) // 2))
            links = [(lx + 1, ly), (lx - 1, ly),
                     (lx, ly + 1), (lx, ly - 1)]
            open_links = [L for L in links
                          if self.grid.get(L, 1) == 0
                          and L not in avoid and warp_safe(L)
                          and rim_ok(L)
                          # never close a cell a PREVIOUS swap just
                          # placed a dot/pellet on: the dot would be
                          # stranded on a wall (this persists across
                          # calls too — see _tempo_moved)
                          and L not in moved_cells
                          and L not in getattr(self, "_tempo_moved", set())]
            if not open_links:
                continue
            L = random.choice(open_links)
            # candidate opening: a wall cell beside another lane square
            wx = 2 * random.randrange(1, max(1, (gw - 2) // 2))
            wy = 2 * random.randrange(1, max(1, (gh - 2) // 2))
            walls = [(wx + 1, wy), (wx - 1, wy),
                     (wx, wy + 1), (wx, wy - 1)]
            wall_cands = [W for W in walls
                          if self.grid.get(W, 1) == 1
                          and W not in avoid and warp_safe(W)
                          and (W not in self.dots
                               and W not in self.power)
                          # never open a ONE-CELL POCKET: a cell with a
                          # single corridor neighbour is a dead end the
                          # runner's lure skips (it ranks turning in a
                          # dead end behind any forward pellet), so a
                          # dot dropped there would never be collected
                          and sum(1 for dx2, dy2 in ((1, 0), (-1, 0),
                                                     (0, 1), (0, -1))
                                  if self.grid.get((W[0] + dx2,
                                                    W[1] + dy2), 1) == 0)
                          >= 2]
            if not wall_cands:
                continue
            W = random.choice(wall_cands)
            # trial swap
            self.grid[L] = 1
            self.grid[W] = 0
            ok = rim_ok(W) and _swap_connected(self.grid, L)
            if not ok:
                self.grid[L] = 0
                self.grid[W] = 1
                continue
            # committed: transfer dots/pellets from the closed link
            # onto the opened cell (counts invariant, types kept)
            had_dot = L in self.dots
            had_pow = L in self.power
            was_eaten = L in self._eaten
            self.dots.discard(L)
            self.power.discard(L)
            self._eaten.discard(L)
            if had_pow:
                self.power.add(W)
            elif had_dot:
                self.dots.add(W)
            elif was_eaten:
                # L's dot was already eaten: bake W eaten so the
                # shader doesn't draw a PHANTOM pellet there (a dot
                # rendered but absent from self.dots — the runner
                # would walk straight through it forever)
                self._eaten.add(W)
            else:
                # L was a bare corridor cell (no dot, never eaten):
                # W must also be dotless, or it renders a phantom
                self._eaten.add(W)
            # patch BOTH cells in the wall-texture mirror: without this
            # the shader kept drawing the opened cell as wall/dotless
            # and the moved pellet was invisible (and un-eatable-looking,
            # though the sim's dot set was right)
            self._sync_pixel(L[0], L[1])
            self._sync_pixel(W[0], W[1])
            self._pix_edits.add(L)
            self._pix_edits.add(W)
            moved_cells.add(W)
            if not hasattr(self, "_tempo_moved"):
                self._tempo_moved = set()
            if W in (self.dots | self.power):
                self._tempo_moved.add(W)
            patches += 1
        if patches:
            self._mark_walls_dirty()
            self._bump_grid_ver()

    # ---- SIDESCROLL: grow right only -----------------------------------
    def _ensure_right(self, x_need):
        """Extend the maze to the right until x_need is inside the
        margin, one 16-cell slice per pass within the frame budget."""
        t_budget = time.perf_counter() + EXT_BUDGET_MS / 1000.0
        regions = []
        while x_need > self._gw - 6:
            gx = self._gw
            gy = self._gh
            self.grid, self._gw = _extend_right(self.grid, self._gw,
                                                self._gh, 16)
            # solid bottom frame on the fresh slice (local reconnect)
            _seal_bottom_strip(self.grid, gx, gx + 16, self._gh)
            self._bump_grid_ver()
            regions.append((gx, 0, gx + 16, gy))
            if time.perf_counter() >= t_budget:
                break
        if regions:
            self._after_extend(True, complete=x_need <= self._gw - 6,
                               regions=regions)

    def update_cpu(self, app, vals, dt, now):
        # Background/occlusion gaps hand us giant dt values; clamping
        # means the scene simply loses hidden time instead of paying
        # it back in one monster frame (which read as a hitch ramp).
        dt = min(dt, 2.0 / 60.0)
        self._now = now
        # per-frame cached user setting: warp no-back steps (defaults
        # to the module constant when the setting is absent)
        try:
            self._warp_no_back_n = int(app.settings.get(
                "chomper_warp_no_back", WARP_NO_BACK_STEPS))
        except Exception:
            self._warp_no_back_n = WARP_NO_BACK_STEPS
        q = int(round(app.mode_value(0))) % 4
        self._q = q
        lanes = min(SCALE_LANES, key=lambda v: abs(v - app.mode_value(5)))

        w, h = app.win.get_framebuffer_size()
        aspect = w / max(1, h)
        zoom_want = _lane_grid_size(lanes, aspect)
        self._layout(q, lanes, zoom_want, aspect, now)

        vz = float(self._zoom)
        if q in (Q_FIXED, Q_TEMPO):
            vz += getattr(self, "_vis_pad", 0.0)
        self._vw = aspect * vz

        # ---- world growth -------------------------------------------
        if q == Q_SIDE:
            # right only: enough maze ahead of the camera's right edge
            self._ensure_right(int(self.cam[0] + aspect * vz) + 8)
        elif q == Q_FREE:
            self._ensure_area(int(self.cam[0]) - 2, int(self.cam[1]) - 2,
                              int(self.cam[0] + aspect * vz) + 2,
                              int(self.cam[1] + vz) + 2)
            self._trim_area()

        bass = vals[0] if vals else 0.0
        resp = max(0.2, float(app.mode_value(3)))
        speed = (FEEDER_BASE_SPEED + FEEDER_BASS_GAIN * bass) \
            * (0.5 + 0.5 * resp)
        if q == Q_SIDE:
            speed *= 0.8

        beat = getattr(app, "last_beat", 0.0)
        if beat > 0.6 and self._beat_prev <= 0.6:
            self._beats += 1
        self._beat_prev = beat

        if self.trans is not None:
            t0, dirv = self.trans
            ph = min(1.0, (now - t0) / SLIDE_S)
            ease = ph * ph * (3.0 - 2.0 * ph)
            self.cam[0] = self.cam_target[0] + dirv[0] * ease * 3.0
            self.cam[1] = self.cam_target[1] + dirv[1] * ease * 3.0
            if ph >= 1.0:
                self.trans = None
                self.cam = list(self.cam_target)
            return

        # ---- cube / chaser lifecycle ----

        if not self.cubes:
            # a finale owns the screen between death and reset: no
            # respawn off a stale _respawn_at mid-animation
            if self.finale is None and now >= self._respawn_at:
                self._respawn_runner(now)
        else:
            if self.trans is None:
                # during VICTORY the runners hold their spot (the
                # shader does the happy left/right chomp in place)
                # and during ANY finale the chasers are frozen —
                # spinning in place, no hunting/collisions/trims
                if not (self.victory_until > now):
                    self._step_cubes(speed, dt)
                if self.finale is None:
                    self._step_chasers(dt, now)
                    self._check_collisions(now)
                    self._chaser_tick(now)
                if q == Q_SIDE and self.finale is None:
                    self._trapped_check(now)
        while self.dying and now - self.dying[0]["t0"] > \
                self.dying[0].get("life", DEATH_ANIM_S):
            self.dying.pop(0)
        pc = self._primary_cube()

        # ---- FINALEs --------------------------------------------------
        # chaser death-spins: each spins in place for SPIN_S then pops
        # (kind 1.0 burst). They hold position and ignore the sim —
        # dead chasers.
        if self.spinners:
            for s in list(self.spinners):
                if now - s[2] >= SPIN_S:
                    # kind encodes palette colour (1.0 + idx/100):
                    # shatter shards match the spinner's colour
                    self.dying.append({"x": s[0], "y": s[1],
                                       "t0": s[2] + SPIN_S,
                                       "kind": 1.0
                                       + (s[3] if len(s) > 3
                                          else 0) * 0.01})
                    self.spinners.remove(s)
        if self.finale is not None:
            dur = FINALE_DEATH_S if self.finale[0] == 1 else VICTORY_S
            if now - self.finale[1] >= dur:
                was_death = self.finale[0] == 1
                self.finale = None
                if was_death:
                    # DOT-DEATH ran: reset the board but KEEP the
                    # chasers — they resume hunting from where they
                    # stood through the spin
                    self._finish_finale(now, keep_chasers=True)
        # board cleared: start the victory dance + MAZE-VICTORY wave
        # (latched once per cycle; never mid-finale)
        if not self.dots and self._refresh_dots_once() \
                and self.finale is None:
            self._start_victory(now)
            self.finale = (2, now)    # MAZE-VICTORY festive wall wave
        if self.victory_until > now and self.cubes:
            for cu in self.cubes:
                if cu.get("vic_age", -1.0) < 0.0:
                    cu["vic_age"] = 0.0
                else:
                    cu["vic_age"] += dt
            # loop the chomp animation while wiggling
            for cu in self.cubes:
                cu["mouth"] = 1.0 if (now * CHOMP_BLINK_HZ) % 1.0 < 0.5 \
                    else 0.0
        # board-clear victory ALSO resets when its window passes
        if self.victory_until > 0.0 and now >= self.victory_until:
            self.victory_until = -1.0
            if q in (Q_FIXED, Q_TEMPO):
                # a CLEARED board gets a brand-new maze (a death does
                # not — see _finish_finale); sidescroll/endless grow
                # forever and cannot be cleared
                self._regen(now)
            self._finish_finale(now)

        # ---- per-mode camera + level pacing --------------------------
        if q in (Q_FIXED, Q_TEMPO):
            # no scrolling: the maze IS the screen, but the view and
            # the grid rarely agree exactly (sizing slack OR an aspect
            # slightly narrower than the board). Centre the grid in the
            # view either way: slack splits evenly as margin when the
            # view is wider, and the overflow clips equally off BOTH
            # frame walls when it is narrower — never a 1-sided cut.
            self.cam[0] = (self._gw - self._vw) * 0.5
            self.cam[1] = (self._gh - vz) * 0.5
            self.cam_target = [self.cam[0], self.cam[1]]
            if q == Q_TEMPO and (self._beats >= 8
                                 or now - self._tempo_mut_t >= TEMPO_MUTATE_S):
                # TEMPO advances on 8 audio beats OR on the wall-clock
                # timer — whichever comes first — so the maze keeps
                # rewiring even when no beat signal is arriving.
                self._beats = 0
                self._tempo_mut_t = now
                self._tempo_mutate(now)
        elif q == Q_SIDE:
            # camera advances to the right only (never back), pinned in y
            self.cam[1] = 0.0
            if pc:
                want = pc["x"] - lanes * 0.30
                if want > self.cam_target[0]:
                    self.cam_target[0] = want
            self.cam[0] += (self.cam_target[0] - self.cam[0]) \
                * min(1.0, dt * 2.0)
            if self.cam[0] > 64:
                self._trim_left(48)
        else:  # Q_FREE
            if pc:
                self.cam_target[0] = pc["x"] - lanes * 0.5
                self.cam_target[1] = pc["y"] - vz * 0.5
            self.cam[0] += (self.cam_target[0] - self.cam[0]) \
                * min(1.0, dt * 3.0)
            self.cam[1] += (self.cam_target[1] - self.cam[1]) \
                * min(1.0, dt * 3.0)

        while self.trail and now - self.trail[0][2] > TRAIL_LIFE + 0.5:
            self.trail.popleft()

    def _set(self, prog, name, value):
        """Uniform setter with change-skipping: skip the GL upload
        when the value equals what was uploaded last frame. Bind's
        per-element pyglet/Cocoa glue is the dominant measured cost
        for this scene (dozens of array uniforms every frame); most
        of them (power, spinners, dying, zone colours, grid dims...)
        rarely change. Overridden from Scene._set (uncached) for
        ChomperScene only. Equality-compare on tuples of floats; any
        unhashable/odd value falls through to the normal set."""
        try:
            cache = self.__dict__.setdefault("_uset_cache", {})
            prev = cache.get(name)
            if prev is not None and prev == value:
                return
            cache[name] = value
        except TypeError:
            pass  # unhashable value: never mind, just set it
        Scene._set(prog, name, value)

    def bind_uniforms(self, prog, app, vals, data, now):
        super().bind_uniforms(prog, app, vals, data, now)
        q = int(round(app.mode_value(0))) % 4
        wi = int(round(app.mode_value(1))) % len(W_LABELS)

        # palette selection: plain palettes, then the two EQ-band
        # palettes (per-band colours + per-band audio), then RANDOM.
        eq_mode = 1.0 if W_EQ0 <= wi < W_EQ0 + W_EQN else 0.0
        if eq_mode != getattr(self, "_eq_mode_prev", -1.0):
            # EQ-band palette switch: bands only matter for the two EQ
            # palettes, so the wall texture is rebuilt with/without
            # band bytes on a switch
            self._eq_mode_prev = eq_mode
            self._walls_dirty = True
        if wi < W_N:
            wr, pr = PALETTES[wi][1], PALETTES[wi][2]
        elif eq_mode > 0.5:
            ep = EQ_PALETTES[wi - W_EQ0]
            pr = ep[2]
            wr = ep[1][0]
        else:
            seed = getattr(app, "seed", 0.5)
            wr = hsv(seed, 0.7, 1.0)
            pr = hsv((seed + 0.4) % 1.0, 0.6, 1.0)

        # game-over palette shift: rotate every palette hue by the
        # accumulated shift (0 on the first run, advances on each
        # game over). Applied to the single-colour palettes here and
        # to the 5-zone lists below.
        psh = getattr(self, "_pal_shift", 0.0)
        if psh:
            wr = hue_shift_rgb(wr, psh)
            pr = hue_shift_rgb(pr, psh)

        w, h = app.win.get_framebuffer_size()
        aspect = w / max(1, h)
        # u_cell = cells per unit of uv-y (screen height): the maze
        # always fills the screen height, width follows the aspect.
        # FIXED/TEMPO add the near-exact-fit breathing pad so the
        # framed maze floats off the window edges (see _layout).
        cells_vis_y = float(self._zoom) + (
            getattr(self, "_vis_pad", 0.0)
            if self._mode_class(getattr(self, "_q", Q_FIXED)) == 0
            else 0.0)
        cam = (self.cam[0], self.cam[1])
        # shader computes  gc = uv*cell - u_cam  so the view origin is
        # world cell (cam.x, cam.y) when u_cam = -cam.
        self._set(prog, "u_cell", float(cells_vis_y))
        # same relative inset at EVERY Y SCALE (incl. HUGE)
        self._set(prog, "u_inset", float(INSET_FRAC))
        self._set(prog, "u_cam", (float(-cam[0]), float(-cam[1])))
        self._set(prog, "u_gw", self._gw)
        self._set(prog, "u_gh", self._gh)
        self._upload_walls(app.ctx, prog)

        tr = [(x, y, b, h_) for (x, y, b, h_) in self.trail][:NTRAIL_MAX]
        tr += [(0.0, 0.0, -100.0, 0.0)] * (NTRAIL_MAX - len(tr))
        self._set(prog, "u_trail", tuple(tr))
        self._set(prog, "u_trail_n", len(tr))

        self._set(prog, "u_cwall", wr)
        self._set(prog, "u_cpel", pr)

        pw = [(float(p[0]), float(p[1]), 0.0, 0.0) for p in self.power][:40]
        pw += [(0.0, 0.0, 0.0, 0.0)] * (40 - len(pw))
        self._set(prog, "u_power", tuple(pw))
        self._set(prog, "u_power_n", len(self.power))

        cube_list = self.cubes[:CUBE_MAX]
        cb = []
        for cu in cube_list:
            d = cu["d"]
            ang = math.atan2(float(d[1]), float(d[0]))
            inv = 1.0 if cu.get("inv", 0.0) > now else 0.0
            cb.append((float(cu["x"]), float(cu["y"]), inv, ang))
        cb += [(0.0, 0.0, 0.0, 0.0)] * (CUBE_MAX - len(cb))
        self._set(prog, "u_cubes", tuple(cb))
        self._set(prog, "u_cubes_n", len(cube_list))
        self._set(prog, "u_cube_primary", int(self._primary))
        ce = []
        for cu in cube_list:
            eat = max(0.0, 1.0 - (now - cu["eat_at"]) / EAT_PULSE_S)
            ce.append(float(eat * eat))                # eased-out pulse
        ce += [0.0] * (CUBE_MAX - len(ce))
        self._set(prog, "u_cubeat", tuple(ce))
        cr = []
        for cu in cube_list:
            # flee body-motion: a pulsing stretch while the cube is
            # fleeing (mouth stays closed), 0 otherwise
            cr.append(1.0 if cu.get("fleeing") else 0.0)
        cr += [0.0] * (CUBE_MAX - len(cr))
        self._set(prog, "u_cuberun", tuple(cr))
        cv = []
        for cu in cube_list:
            va = cu.get("vic_age", -1.0)
            cv.append(float(va) if va >= 0.0 else -1.0)
        cv += [-1.0] * (CUBE_MAX - len(cv))
        self._set(prog, "u_cubevic", tuple(cv))
        cm = [float(cu.get("mouth", 0.0)) for cu in cube_list]
        cm += [0.0] * (CUBE_MAX - len(cm))
        self._set(prog, "u_cubemouth", tuple(cm))
        # finale overlay state (see __init__ / _game_over /
        # _start_victory): u_fin = (kind 1=dot death 2=maze victory,
        # age s, 0); u_spin = the chasers currently mid death-spin
        fint0 = self.finale[0] if self.finale else 0.0
        finage = (now - self.finale[1]) if self.finale else -1.0
        self._set(prog, "u_fin", (float(fint0), float(finage), 0.0))
        spin = [(float(s[0]), float(s[1]), now - s[2])
                for s in self.spinners[:16]]
        spin += [(0.0, 0.0, -1.0)] * (16 - len(spin))
        self._set(prog, "u_spin", tuple(spin))
        dying = [(d["x"], d["y"], now - d["t0"], d.get("kind", 0.0))
                 for d in self.dying]
        dn = min(len(dying), 8)
        self._set(prog, "u_dying", tuple(
            list(dying[:dn]) + [(0.0, 0.0, -1.0, 0.0)] * (8 - dn)))
        self._set(prog, "u_dying_n", dn)
        it = list(self._itrail)[:48]
        it += [(0.0, 0.0, -100.0)] * (48 - len(it))
        self._set(prog, "u_itrail", tuple(it))
        self._set(prog, "u_itrail_n", min(len(self._itrail), 48))

        alive = [c for c in self.chasers if c[4] > 0][:16]
        chs = [(c[0], c[1], float(c[3]) + (4.0 if c[6] > now else 0.0), 1.0)
               for c in alive]
        chs += [(0.0, 0.0, 0.0, 0.0)] * (16 - len(chs))
        self._set(prog, "u_chasers", tuple(chs))
        self._set(prog, "u_chasers_n", len(alive))
        # ghost pupil facing
        dirs = [(float(c[2][0]), float(c[2][1])) for c in alive]
        dirs += [(1.0, 0.0)] * (16 - len(dirs))
        self._set(prog, "u_chdir", tuple(dirs))
        # ghost-wisp trail, padded to the FULL array size explicitly
        ct = [(x, y, b, float(ci))
              for (x, y, b, ci) in self._chtrail][:CHTRAIL_MAX]
        ct += [(0.0, 0.0, -1000.0, 0.0)] * (32 - len(ct))
        self._set(prog, "u_chtrail", tuple(ct))
        self._set(prog, "u_chtrail_n", CHTRAIL_MAX)
        # per-zone / per-band wall colours + audio levels
        zc = None
        if eq_mode > 0.5:
            zc = list(EQ_PALETTES[wi - W_EQ0][1])[:5]
        elif wi < W_N and len(PALETTES[wi]) > 3 \
                and isinstance(PALETTES[wi][3], (list, tuple)):
            zc = list(PALETTES[wi][3])[:5]
        if zc is not None:
            while len(zc) < 5:
                zc.append(wr)
            if psh:
                zc = [hue_shift_rgb(c, psh) for c in zc]
            self._set(prog, "u_wall5", tuple(tuple(map(float, c))
                                             for c in zc))
            self._set(prog, "u_poly", 1.0)
        else:
            self._set(prog, "u_wall5",
                      tuple(tuple(map(float, wr)),) * 5)
            self._set(prog, "u_poly", 0.0)
        self._set(prog, "u_eqmode", eq_mode)
        self._set(prog, "u_z", tuple(
            float(v) for v in (vals[:5] if len(vals) >= 5
                               else (vals + [0.0] * 5)[:5])))


# nearest-edge sampler constant (avoids importing moderngl at module
# top; imported lazily on first texture creation)
moderngl_nearest = 0x2600          # GL_NEAREST
gl_nearest = 0x2600          # GL_NEAREST

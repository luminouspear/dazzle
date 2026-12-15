# dazzle/roles.py
#
# Role-aware bootstrap for dazzle's multiprocess display mode.
#
# Process model ("display-grid" / multi-monitor, Milestone 1):
#   supervisor : one process. Owns audio capture (via its own AudioTap),
#                the autorandom clock, settings persistence, monitor
#                enumeration, and the IPC channel. Has the Dock icon /
#                taskbar presence.
#   display    : N child processes, one per extra monitor. Stateless
#                executors: render the assigned scene, consume band data
#                from the channel, forward input commands upward,
#                heartbeat. NEVER touches settings.json, AudioTap, or
#                the autorandom clock. Self-detects via DAZZLE_ROLE.
#
# Integration points with existing machinery:
#   main.py     — checks roles.is_role_process() BEFORE its env-var
#                 argv filtering, so a display child never re-parses
#                 the parent's CLI flags. AudioTap's --multiprocessing-
#                 fork guard is untouched: in display mode the
#                 supervisor owns the tap, so children must not create
#                 one; app.App.__init__ consults roles.is_display().
#
# Design constraint honored from main.py's frozen-exe policy: role
# detection is argv/env based and must be importable WITHOUT touching
# pyglet, GL, or audio modules (module import must be side-effect
# free), so it is safe to call at the very top of main.py under both
# source and frozen (PyInstaller) launches.

import os
import sys

# Environment variable names. Written by supervisor.py when spawning
# display children; read here (and in main.py / display_child.py).
ROLE_ENV = "DAZZLE_ROLE"
DISPLAY_ENV = "DAZZLE_DISPLAY"      # 1-based monitor ordinal
CHANNEL_PORT_ENV = "DAZZLE_IPC_PORT"

ROLE_SUPERVISOR = "supervisor"
ROLE_DISPLAY = "display"


def role():
    """Current process role: ROLE_DISPLAY, ROLE_SUPERVISOR, or None
    (an ordinary launch: single-process dazzle, unchanged behavior)."""
    r = os.environ.get(ROLE_ENV, "")
    if r in (ROLE_SUPERVISOR, ROLE_DISPLAY):
        return r
    return None


def is_display():
    return role() == ROLE_DISPLAY


def is_role_process():
    """True for ANY managed child (not the supervisor itself). Used by
    main.py to skip argv filtering — a child must not treat the
    supervisor's CLI args as its own."""
    return role() == ROLE_DISPLAY


def display_ordinal():
    """1-based monitor ordinal for a display child, or None."""
    if not is_display():
        return None
    try:
        return int(os.environ.get(DISPLAY_ENV, ""))
    except (TypeError, ValueError):
        return None


def channel_port():
    """TCP port the supervisor listens on, for a display child."""
    try:
        return int(os.environ.get(CHANNEL_PORT_ENV, ""))
    except (TypeError, ValueError):
        return None


def child_env(display_ordinal, port):
    """Environment additions for spawning a display child (supervisor
    side). Returns a dict to merge into os.environ copy."""
    env = {
        ROLE_ENV: ROLE_DISPLAY,
        DISPLAY_ENV: str(int(display_ordinal)),
        CHANNEL_PORT_ENV: str(int(port)),
        # The welcome gate must never run in a display child: only the
        # supervisor shows the modal and acks it. Capture never happens
        # in children, so there is nothing to gate anyway.
        "DAZZLE_NO_WELCOME": "1",
    }
    return env


def child_argv(sys_executable, script_dir):
    """How to re-invoke dazzle as a display child.
    Source launches:  <python> <script_dir>/main.py
    Frozen launches:  the bundle executable itself, no args.
    """
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.join(script_dir, "main.py")]

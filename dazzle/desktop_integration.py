# dazzle/desktop_integration.py
#
# LINUX APPIMAGE INTEGRATION POLICY (deference model).
#
# The AppImage ecosystem's blessed way to get menu entries and taskbar
# icons is AppImageLauncher: on first launch it prompts the user
# ("Integrate and run / Run once"), moves the AppImage into
# ~/Applications, and extracts the icon + .desktop entry into the XDG
# user dirs. dazzle does NOT compete with that: when the user has
# AppImageLauncher installed, dazzle writes nothing and lets the user's
# chosen tool handle integration (this avoids the duplicate-entry
# problem where both systems register the same app).
#
# When AppImageLauncher is NOT installed, dazzle likewise writes
# nothing (the user simply runs the AppImage as-is, with the generic
# icon that entails) — but it DOES clean up any dazzle.desktop entry
# it finds pointing at an AppImage path that no longer exists, so a
# deleted or moved AppImage never leaves a dead launcher behind.
#
# TRIGGER: this module only ever acts when the APPIMAGE env var is set
# (the AppImage runtime exports it). Source checkouts, macOS bundles
# and frozen Windows builds never touch the XDG dirs.
#
# FAILURE POLICY: every operation is best-effort and caught; nothing
# here can prevent the app from running.

import os


def _appimagelauncher_present():
    """True when the user has AppImageLauncher installed. Its daemon
    (appimaged) or CLI tooling means the USER chose central integration
    management — dazzle must not compete with it by writing its own
    desktop entry (overlapping icons/entries result)."""
    import shutil
    if shutil.which("appimaged") or shutil.which("ail-cli"):
        return True
    # appimaged runs as a user service on some installs even when the
    # binaries sit outside PATH; check the unit state as a fallback.
    try:
        import subprocess
        out = subprocess.run(
            ["systemctl", "--user", "is-active", "appimaged"],
            capture_output=True, text=True, timeout=2.0)
        if out.stdout.strip() == "active":
            return True
    except Exception:
        pass
    # Convention check: an AppImages dir the tool manages.
    return os.path.isdir(os.path.expanduser("~/Applications"))


def _cleanup_stale_entry(logger):
    """Remove a previously-registered dazzle.desktop whose Exec= points
    at an AppImage that no longer exists (deleted or moved). Keeps the
    user's menu free of dead dazzle launchers regardless of which tool
    created the entry. Never raises."""
    data_home = (os.environ.get("XDG_DATA_HOME")
                 or os.path.expanduser("~/.local/share"))
    entry_path = os.path.join(data_home, "applications",
                              "dazzle.desktop")
    try:
        with open(entry_path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return                      # no entry: nothing to do
    exec_path = None
    for line in text.splitlines():
        if line.startswith("Exec="):
            exec_path = line[len("Exec="):].strip().strip("'\"")
            break
    if exec_path and os.path.isfile(exec_path):
        return                      # entry still valid
    try:
        os.unlink(entry_path)
        logger("AUDIO-DESKTOP: removed stale launcher entry "
               "(AppImage gone from %s)." % (exec_path or "?"))
    except OSError as exc:
        logger("AUDIO-DESKTOP: could not remove stale entry: %r" % exc)


def is_appimage():
    """True when running from an AppImage (the runtime sets $APPIMAGE
    to the original file's path before exec'ing the payload)."""
    return bool(os.environ.get("APPIMAGE"))


def integrate(logger=print):
    """Entry point, called once at startup under AppImage only.
    Defers to AppImageLauncher when present; otherwise just cleans up
    dead launcher entries. Never writes a desktop entry or icon
    itself. Returns True when any filesystem action was taken."""
    appimage = os.environ.get("APPIMAGE", "")
    if not appimage or not os.path.isfile(appimage):
        return False
    try:
        if _appimagelauncher_present():
            logger("AUDIO-DESKTOP: AppImageLauncher detected — "
                   "integration handled by it (choose 'Integrate and "
                   "run' on first launch for menu entry + icon).")
            _cleanup_stale_entry(logger)
            return False
        # No integration manager: user runs the AppImage as-is (generic
        # icon is the AppImage default). Still keep the menu clean of
        # entries that point at deleted copies of dazzle.
        _cleanup_stale_entry(logger)
        return True
    except Exception as exc:
        logger("AUDIO-DESKTOP: integration check skipped (%r)" % exc)
        return False

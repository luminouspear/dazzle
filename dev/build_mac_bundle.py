#!/usr/bin/env python3
# build_mac_bundle.py — dazzle macOS release build (run on the Mac).
#
# SELF-BOOTSTRAPPING LAUNCHER (2026-12-04, final): Contents/MacOS/
# dazzle is a tiny sh script that computes its own location, exports
# PYTHONPATH itself, and execs Contents/MacOS/dazzle-bin (a copy of
# the venv interpreter) on payload/main.py. Nothing depends on
# LSEnvironment — LaunchServices proved unreliable at delivering it
# (the app started as an idle REPL and exited instantly). Because the
# script EXECs (never forks/backgrounds), the interpreter inherits the
# bundle identity: exactly one Dock icon, labeled dazzle. The audio
# worker on macOS is an in-process THREAD (audio.py), so no python
# child processes exist at all — no second tile, no bouncing Python.
#
# Bundle layout produced (dist/dazzle.app):
#   Contents/Info.plist          CFBundleExecutable=dazzle (no env)
#   Contents/MacOS/dazzle        sh launcher (self-bootstrap + exec)
#   Contents/MacOS/dazzle-bin    copy of .venv python (framework binary)
#   Contents/Resources/dazzle.icns
#   Contents/Resources/site-packages/   copy of .venv site-packages
#   Contents/Resources/payload/  dazzle/ package + main.py (+ Swift
#                                audio helper source; the helper itself
#                                is compiled on first run by the payload
#                                as before)
#
# Dependencies are frozen INTO the bundle at build time (like every
# other app): no first-run pip, no CLT requirement at user launch.
#
# RELOCATABILITY (2026-12-12, final): the vendored mini-framework made
# dazzle-bin itself relocatable, but the stdlib's extension modules
# (_ssl/_hashlib -> OpenSSL, _decimal -> mpdecimal, _lzma -> xz,
# _sqlite3 -> sqlite, _zstd -> zstd) still carried ABSOLUTE
# /opt/homebrew install names, so the app only ran on machines with
# the identical Homebrew install. vendor_dylibs() (called during
# build_app) now scans every Mach-O under Contents/, copies any
# third-party dylib into Contents/Frameworks/, and rewrites the
# references to @rpath — the bundle ends up with zero non-system
# absolute dependencies and runs on a clean Mac.
#
# Signing: ad-hoc (`codesign -s -`, no dev account). TCC consequence:
# each rebuild changes the cdhash, so Screen Recording grants must be
# re-approved after updates — audio.py's backoff (one probe, minutes
# between) keeps that to a single prompt.
#
# USAGE:
#   python3 build_mac_bundle.py            # .app + smoke test + zip
#   python3 build_mac_bundle.py --app-only # skip zip
#   python3 build_mac_bundle.py --clean    # remove dist/ first
#   python3 build_mac_bundle.py --skip-smoke

import argparse
import glob
import json
import urllib.request
import os
import platform
import re
import shutil
import subprocess
import sys
import zipfile

APP_NAME = "dazzle"
BUNDLE_NAME = "dazzle.app"
BUNDLE_ID = "net.dazzle.visualizer"
VERSION = "1.0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTITLEMENTS = os.path.join(ROOT, "mac_entitlements.plist")
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")
# Filled in by build_python_framework() (the interpreter-copy step):
# ORIG_FW_ROOT = framework root on the BUILD machine (e.g.
# /opt/homebrew/opt/python@3.13/Frameworks/Python.framework or
# /Library/Frameworks/Python.framework). Stdlib dylibs copied verbatim
# into Resources/Python.framework carry ABSOLUTE deps rooted there,
# and on CI that path does not exist — vendor_dylibs() maps them onto
# the bundled copies via this pair instead of exiting.
ORIG_FW_ROOT = None
BUNDLED_FW_ROOT = None
PKG = os.path.join(ROOT, "dazzle")
DIST = os.path.join(ROOT, "dist")
APP_STAGING = os.path.join(DIST, "dazzle.staging")
# Built under a non-.app staging name and renamed LAST: macOS App
# Management TCC denies writes into *.app paths from terminals, but a
# rename is always permitted. APP is only materialized post-build.
APP = os.path.join(DIST, BUNDLE_NAME)
# Construction paths point at STAGING; APP (final) is used for the
# rename target, smoke test, and zip only.
CONTENTS = os.path.join(APP_STAGING, "Contents")
MACOS_DIR = os.path.join(CONTENTS, "MacOS")
RES_DIR = os.path.join(CONTENTS, "Resources")
STAGE = os.path.join(RES_DIR, "payload")

ICON_PNG = os.path.join(PKG, "assets", "dazzle_icon.png")
# MAC ICON OVERRIDE (2026-12-13): macOS ships dazzle_icon_mac.png — a
# dedicated full-square master the user maintains separately; other
# platforms keep dazzle_icon.png. Both are full-bleed art, so the
# masked-master pipeline (tools/make_app_icon.swift) treats them
# identically: inset to 82.4%, squircle-clip, transparent margins.
MAC_ICON_PNG = os.path.join(PKG, "assets", "dazzle_icon_mac.png")
ICON_PNG_BUILD = MAC_ICON_PNG if sys.platform.startswith("darwin") \
    else ICON_PNG
ICONSET = os.path.join(DIST, "dazzle.iconset")
ICNS = os.path.join(RES_DIR, "dazzle.icns")
# Finder "grey box" fix: the raw icon is edge-to-edge artwork, which
# the Dock draws fine but Finder composites onto a generic grey tile
# in grid views (Applications etc.). tools/make_app_icon.swift pads it
# onto a 1024 transparent canvas at Apple's 82.4% icon-grid inset and
# clips to the squircle mask; the full multi-size iconset is then cut
# from that master (legacy single-size sips path kept as fallback).
APP_ICON_TOOL = os.path.join(ROOT, "tools", "make_app_icon.swift")
MASTER_ICON = os.path.join(DIST, "dazzle_master_icon.png")

INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>              <string>dazzle</string>
    <key>CFBundleDisplayName</key>       <string>dazzle</string>
    <key>CFBundleIdentifier</key>        <string>%s</string>
    <key>CFBundleVersion</key>           <string>%s</string>
    <key>CFBundleShortVersionString</key><string>%s</string>
    <key>CFBundleExecutable</key>        <string>dazzle</string>
    <key>CFBundlePackageType</key>       <string>APPL</string>
    <key>CFBundleIconFile</key>          <string>dazzle</string>
    <key>LSMinimumSystemVersion</key>    <string>13.0</string>
    <key>NSHighResolutionCapable</key>   <true/>
    <key>NSPrincipalClass</key>          <string>NSApplication</string>
    <!-- Required for TCC to prompt/allow microphone capture (soundcard
         input mode). Without this key macOS SILENTLY denies mic access
         on 12.3+ — no dialog, no Settings entry, no audio. -->
    <key>NSMicrophoneUsageDescription</key>
    <string>dazzle reacts to the music you play — allow microphone access so the visualizer can hear audio when system-loopback capture is unavailable.</string>
</dict>
</plist>
"""

# SELF-BOOTSTRAPPING LAUNCHER (2026-12-04, final): LSEnvironment proved
# unreliable on the build machine (LS did not deliver PYTHONPATH — the
# app started as an idle REPL and exited instantly, `Dazzle=0`). The
# bundle executable is now a tiny sh script that computes its own
# location, exports PYTHONPATH itself, and EXECs a copy of the venv
# interpreter stored INSIDE the bundle. exec keeps the same PID in
# the foreground, and the exec'd binary lives inside the .app, so
# LaunchServices binds the Dock icon to dazzle. The entry hook
# (sitecustomize) is gone with it: main.py is run directly, so no
# child-discriminator logic is needed at all.
# COMPILED LAUNCHER (2026-12-04, option B): same self-bootstrap idea
# as the sh script, but as a REAL compiled binary — robust where a
# script-as-bundle-executable is flaky (Gatekeeper/codesign on other
# Macs). It locates its own bundle, exports PYTHONPATH itself (no
# LSEnvironment dependency — LS proved unreliable at delivering it),
# then EXECs the bundled interpreter copy on payload/main.py. execve
# keeps it a single process; the exec'd binary lives inside the .app,
# so LaunchServices binds the Dock icon to dazzle. The entry hook
# (sitecustomize) is gone with it: main.py is run directly.
SWIFT_LAUNCHER = r'''
import Foundation
import Darwin

// ---- locate our own bundle (robust to empty argv[0] from LS) ----
var bundleURL = Bundle.main.bundleURL
if !FileManager.default.fileExists(
        atPath: bundleURL.appendingPathComponent(
            "Contents/Info.plist").path) {
    var buf = [CChar](repeating: 0, count: 4096)
    if _NSGetExecutablePath(&buf, nil) == 0 {
        let exe = URL(fileURLWithPath: String(cString: buf))
            .resolvingSymlinksInPath()
        bundleURL = exe.deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
    }
}
let contentsDir = bundleURL.appendingPathComponent("Contents")
let macosDir = contentsDir.appendingPathComponent("MacOS")
let resDir = contentsDir.appendingPathComponent("Resources")
let interp = macosDir.appendingPathComponent("dazzle-bin").path
let mainPy = resDir.appendingPathComponent("payload/main.py").path

guard FileManager.default.isExecutableFile(atPath: interp) else {
    FileHandle.standardError.write(
        "dazzle: bundled interpreter missing at \(interp)\n"
            .data(using: .utf8)!)
    exit(1)
}
guard FileManager.default.fileExists(atPath: mainPy) else {
    FileHandle.standardError.write(
        "dazzle: payload missing at \(mainPy)\n".data(using: .utf8)!)
    exit(1)
}

// ---- environment: set BY US, not by LaunchServices ----
// PYTHONPATH: bundled deps + payload.
let pyPath = [
    resDir.appendingPathComponent("site-packages").path,
    resDir.appendingPathComponent("payload").path,
].joined(separator: ":")
// PYTHONHOME: the bundled interpreter is a copy of the FRAMEWORK
// binary (Python.app/Contents/MacOS/Python — see build_app step 1b),
// NOT the venv stub: the stub re-execs Homebrew's Python.app, whose
// embedded identity is org.python.python ("Python" in the menu bar —
// the 2026-12-04 16:59 crash report proved the running procPath was
// Python.app). A relocated framework binary needs PYTHONHOME to find
// its stdlib + base prefix.
let fwHome = resDir.appendingPathComponent("Python.framework"
    + "/Versions/%s").path
var env = ProcessInfo.processInfo.environment
env["PYTHONHOME"] = fwHome
env["PYTHONPATH"] = pyPath
env["PYTHONEXECUTABLE"] = interp
// Never write __pycache__ into the bundle: the app ships without
// .pyc files, and Python byte-compiling on first run adds files
// INSIDE the signed bundle, breaking the codesign seal. macOS then
// treats the app as modified and TCC refuses to attach Screen
// Recording grants to it (helper runs -> silent denial -> no audio
// when launched from Finder; terminal launch attributed to Terminal
// masked this). Site-packages/dist-info caches are the app's data
// dirs' problem, not the bundle's.
env["PYTHONDONTWRITEBYTECODE"] = "1"

// ---- exec: single process, identity stays inside the bundle ----
var argv = [interp, mainPy] + Array(CommandLine.arguments.dropFirst())

func _envp(_ env: [String: String]) -> [UnsafeMutablePointer<CChar>?] {
    var out: [UnsafeMutablePointer<CChar>?] = []
    for (k, v) in env {
        out.append(strdup("\(k)=\(v)"))
    }
    out.append(nil)
    return out
}
func _argvp(_ args: [String]) -> [UnsafeMutablePointer<CChar>?] {
    var out: [UnsafeMutablePointer<CChar>?] = []
    for a in args {
        out.append(strdup(a))
    }
    out.append(nil)
    return out
}
var envp = _envp(env)
var argvp = _argvp(argv)
let rc = execve(interp, &argvp, &envp)
perror("dazzle: exec failed")
exit(1)
'''


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, **kw)


def clean():
    if os.path.isdir(DIST):
        print("removing %s" % DIST)
        shutil.rmtree(DIST, ignore_errors=True)


# --------------------------------------------------------------------
# Stage payload (dazzle package + main.py + Swift helper source)
# --------------------------------------------------------------------

def stage_payload():
    if os.path.isdir(STAGE):
        shutil.rmtree(STAGE, ignore_errors=True)
    os.makedirs(STAGE)
    shutil.copytree(PKG, os.path.join(STAGE, "dazzle"),
                    ignore=shutil.ignore_patterns("__pycache__",
                                                  "*.pyc"))
    shutil.copy2(os.path.join(ROOT, "main.py"), STAGE)
    swift = os.path.join(PKG, "audio-macos.swift")
    if os.path.isfile(swift):
        shutil.copy2(swift, STAGE)

    # PRE-BUILD the audio helper INTO the payload (signed bundles must
    # never change after codesign). Context: ensure_mac_helper_built()
    # (audio.py) compiles the helper on first RUN when the sha256
    # stamp mismatches the source. A helper compiled post-signing
    # modifies the sealed bundle -> "a sealed resource is missing or
    # invalid" -> `open` treats the app as unverified: endless Dock
    # bounce + spurious TCC permission prompts. Compiling here (with
    # the stamp written beside it) means the runtime builder sees a
    # matching hash and stays out of the way.
    helper_dir = os.path.join(STAGE, "dazzle", "native", "bin")
    if os.path.isfile(swift):
        if shutil.which("swiftc") is None:
            raise SystemExit(
                "swiftc not found — install Command Line Tools; the "
                "audio helper must be compiled INTO the bundle at "
                "build time (post-sign compilation breaks the seal).")
        os.makedirs(helper_dir, exist_ok=True)
        helper = os.path.join(helper_dir, "dazzle_audio")
        # Universal 12.3-floored build: swiftc accepts ONE -target per
        # invocation and env-var MACOSX_DEPLOYMENT_TARGET is unreliable
        # on the Xcode 26 toolchain (it left minos=26.0 stamped, which
        # macOS enforced as "You can't use this version of the
        # application with this version of macOS" on Ventura). Compile
        # each arch with an explicit -target, then lipo them together.
        rc_arm = run(["swiftc", "-O",
                      "-target", "arm64-apple-macos13.0",
                      "-o", helper + ".arm64", swift]).returncode
        rc_x86 = run(["swiftc", "-O",
                      "-target", "x86_64-apple-macos13.0",
                      "-o", helper + ".x86_64", swift]).returncode
        if rc_arm != 0 or rc_x86 != 0:
            raise SystemExit(
                "audio helper compile failed (arm=%d x86=%d)"
                % (rc_arm, rc_x86))
        run(["lipo", "-create", helper + ".arm64", helper + ".x86_64",
             "-output", helper])
        os.remove(helper + ".arm64")
        os.remove(helper + ".x86_64")
        # Sign the helper with the SAME stable identity as the bundle:
        # swiftc output is linker-signed ad-hoc (fresh cdhash per
        # compile), which re-keys TCC grants on every rebuild for
        # standalone (non-bundle) helper runs. Inside a signed bundle
        # the responsible-process attribution already protects us;
        # this covers the standalone case.
        ident = _find_signing_identity() or "-"
        rc = run(["codesign", "--force", "--options", "runtime",
                  "-s", ident, helper]).returncode
        if rc != 0:
            print("note: helper codesign failed (rc=%d) — ad-hoc "
                  "linker signature kept" % rc)
        import hashlib
        with open(helper + ".sha256", "w") as f:
            f.write(hashlib.sha256(open(swift, "rb").read()).hexdigest()
                    + "\n")
        os.chmod(helper, 0o755)
        print("audio helper pre-built -> %s (signed: %s)"
              % (helper, ident))

    for extra in ("install.sh", "README.md", "requirements.txt"):
        p = os.path.join(ROOT, extra)
        if os.path.isfile(p):
            shutil.copy2(p, STAGE)
    # Ship bundled example plugins: scenes/__init__.py scans
    # <parent-of-package>/user_plugins, which inside the bundle is
    # payload/user_plugins. Without this the .app ships zero plugins.
    plugins_src = os.path.join(ROOT, "user_plugins")
    if os.path.isdir(plugins_src):
        shutil.copytree(plugins_src, os.path.join(STAGE, "user_plugins"),
                        ignore=shutil.ignore_patterns("__pycache__",
                                                      "*.pyc"))
    print("payload staged: %s" % STAGE)


# --------------------------------------------------------------------
# Icon: dazzle_icon.png -> icns (sips direct conversion, iconset
# fallback; no Pillow)
# --------------------------------------------------------------------

def make_icns():
    if not os.path.isfile(ICON_PNG_BUILD):
        print("note: %s not found — building without icon" % ICON_PNG_BUILD)
        return False
    os.makedirs(RES_DIR, exist_ok=True)

    # ---- preferred path: Swift squircle master + full iconset ----
    # Produces 16..1024 @1x/@2x from a padded, masked 1024 master, so
    # Finder renders the icon full-frame (no grey system tile) and the
    # Dock/About show properly antialiased art at every size.
    if os.path.isfile(APP_ICON_TOOL):
        try:
            res = run(["swift", APP_ICON_TOOL, ICON_PNG_BUILD, MASTER_ICON])
        except Exception as exc:
            print("note: app-icon tool errored (%r) — falling back to "
                  "sips" % exc)
            res = None
        if res is not None and res.returncode == 0 \
                and os.path.isfile(MASTER_ICON):
            if _make_iconset(master=MASTER_ICON):
                if os.path.isdir(ICONSET):
                    ok = run(["iconutil", "-c", "icns", ICONSET,
                              "-o", ICNS]).returncode == 0
                    shutil.rmtree(ICONSET, ignore_errors=True)
                    if ok:
                        print("icon written: %s (masked master, "
                              "full iconset)" % ICNS)
                        return True
            print("note: iconset path failed — trying legacy sips")
        elif res is not None:
            print("note: make_app_icon rc=%d — trying legacy sips path"
                  % res.returncode)

    # ---- legacy fallback: single 512 direct sips conversion ----
    rc = run(["sips", "-s", "format", "icns", ICON_PNG_BUILD,
              "--out", ICNS]).returncode
    if rc == 0:
        print("icon written: %s" % ICNS)
        return True
    print("note: direct sips icns conversion failed (rc=%d) — "
          "trying multi-size iconset path" % rc)
    if _make_iconset(master=None):
        if os.path.isdir(ICONSET):
            ok = run(["iconutil", "-c", "icns", ICONSET,
                      "-o", ICNS]).returncode == 0
            shutil.rmtree(ICONSET, ignore_errors=True)
            if ok:
                print("icon written (iconset path): %s" % ICNS)
                return True
    shutil.rmtree(ICONSET, ignore_errors=True)
    print("note: icon generation failed — building without icon")
    return False


def _make_iconset(master=None):
    """Cut a complete dazzle.iconset from `master` (masked 1024 PNG) or
    — when master is None — from the raw build icon (legacy behavior:
    plain square downscales, no @2x files)."""
    if os.path.isdir(ICONSET):
        shutil.rmtree(ICONSET)
    os.makedirs(ICONSET)
    src = master or ICON_PNG_BUILD
    # (size, suffix): every required @1x plus its @2x companion.
    entries = [
        (16, ""), (32, "@2x"),
        (32, ""), (64, "@2x"),
        (128, ""), (256, "@2x"),
        (256, ""), (512, "@2x"),
        (512, ""),
        (1024, "@2x"),        # represented as icon_512@2x.png
    ]
    if master is None:
        # legacy: keep the exact pre-existing flat set (no @2x names)
        entries = [(s, "") for s, suff in entries if suff == ""]
    ok = True
    for s, suff in entries:
        out = os.path.join(ICONSET,
                           "icon_%dx%d%s.png" % (s, s, suff))
        # 512@2x == 1024: cut it from the master directly (no upscale
        # of a smaller render), matching Apple's iconset expectations.
        target = 1024 if (s, suff) == (512, "@2x") else s
        if run(["sips", "-z", str(target), str(target), src,
                "--out", out]).returncode != 0:
            ok = False
            break
    return ok


# --------------------------------------------------------------------
# Bundle assembly: interpreter copy + frozen deps + entry hook
# --------------------------------------------------------------------

NOTARY_ENV_VARS = ("APPLE_ID", "APPLE_PASSWORD", "APPLE_TEAM_ID")

# Old ad-hoc identity: preserved as a fallback so local dev builds
# without a Developer ID cert keep working exactly as before.


def _find_signing_identity():
    """Best identity for codesign. Ad-hoc ("-") is deliberately
    excluded: its cdhash churns every build and TCC re-prompts.

    Preference order for notarizable distribution:
      1. "Developer ID Application" (the only kind Apple's notary
         accepts for third-party distribution);
      2. Apple Development / Apple Distribution (notarization will
         still reject these, but they sign stably);
      3. any self-signed codesigning cert (TCC-stable locally, but
         NOT notarizable — a loud warning is printed).
    Returns the SHA-1 hash of the best identity found."""
    # NOTE: invoked WITHOUT -p codesigning — the policy filter
    # requires an extendedKeyUsage=codeSigning extension, which
    # Apple-rooted chains sometimes fail to match even when valid;
    # the unfiltered listing works for all cert kinds.
    out = subprocess.run(["security", "find-identity", "-v"],
                         capture_output=True, text=True).stdout or ""
    dev_id = apple_cert = self_signed = None
    for line in out.splitlines():
        if "CSSMERR" in line:            # invalid/untrusted identity
            continue
        # Lines look like: '  1) B385A809... "dazzle-codesign"'
        m = re.search(r"\b([0-9A-Fa-f]{40})\b\s+\"(.*)\"", line)
        if not m:
            continue
        sha1, name = m.group(1), m.group(2)
        if "Developer ID Application" in name:
            dev_id = dev_id or sha1
        elif "Apple Development" in name or "Apple Distribution" in name:
            apple_cert = apple_cert or sha1
        elif self_signed is None:
            self_signed = sha1        # any self-signed codesigning cert
    if dev_id:
        return dev_id
    if apple_cert:
        return apple_cert
    if self_signed:
        print("warning: signing with a SELF-SIGNED identity — TCC-stable "
              "locally but NOT notarizable. Install a Developer ID "
              "Application certificate for distribution (see "
              "MACPUBLISH.md).")
    return self_signed


def _team_id_from_signed_binary(path):
    """Read the Team ID Apple stamped into a signed binary. macOS 12+
    `codesign -dvvv` prints 'TeamIdentifier=<10 chars>' for any binary
    signed with a real (non-ad-hoc) identity. Ad-hoc seals report
    'adhoc', which we treat as 'no team'."""
    d = subprocess.run(["codesign", "-dvvv", path],
                       capture_output=True, text=True)
    out = (d.stdout or "") + (d.stderr or "")
    m = re.search(r"TeamIdentifier=(\S+)", out)
    tid = m.group(1) if m else None
    if tid in (None, "adhoc", "unknown"):
        return None
    return tid


# --------------------------------------------------------------------
# Bundle assembly
# --------------------------------------------------------------------

def build_app():
    if platform.system() != "Darwin":
        raise SystemExit("build_mac_bundle.py runs on macOS.")
    if not os.path.isfile(ENTITLEMENTS):
        raise SystemExit("entitlements file missing: %s — is it committed?"
                         % ENTITLEMENTS)
    if not os.access(VENV_PY, os.X_OK):
        raise SystemExit("repo .venv missing — create it first")
    venv_root = os.path.dirname(os.path.dirname(VENV_PY))
    maj_min = ".".join(platform.python_version_tuple()[:2])
    venv_site = os.path.join(venv_root, "lib",
                             "python%s" % maj_min, "site-packages")
    if not os.path.isdir(venv_site):
        raise SystemExit("venv site-packages not found: %s" % venv_site)

    stage_payload()
    os.makedirs(MACOS_DIR, exist_ok=True)
    os.makedirs(RES_DIR, exist_ok=True)

    # 1. Launcher binary (option B) + interpreter copy.
    exe = os.path.join(MACOS_DIR, "dazzle")
    src = os.path.join(DIST, "launcher.swift")
    with open(src, "w", newline="\n") as f:
        f.write(SWIFT_LAUNCHER
                % ".".join(platform.python_version_tuple()[:2]))
    if shutil.which("swiftc") is None:
        raise SystemExit(
            "swiftc not found — install Command Line Tools: "
            "xcode-select --install")
    # Universal 12.3-floored launcher (same rationale and method as
    # the audio helper compile above: explicit per-arch -target + lipo;
    # env-var deployment targets proved unreliable on Xcode 26).
    rc_arm = run(["swiftc", "-O",
                  "-target", "arm64-apple-macos13.0",
                  "-o", exe + ".arm64", src]).returncode
    rc_x86 = run(["swiftc", "-O",
                  "-target", "x86_64-apple-macos13.0",
                  "-o", exe + ".x86_64", src]).returncode
    if rc_arm != 0 or rc_x86 != 0:
        raise SystemExit("launcher compile failed (arm=%d x86=%d)"
                         % (rc_arm, rc_x86))
    run(["lipo", "-create", exe + ".arm64", exe + ".x86_64",
         "-output", exe])
    os.remove(exe + ".arm64")
    os.remove(exe + ".x86_64")
    os.chmod(exe, 0o755)
    print("launcher binary compiled -> %s" % exe)

    # 1b. Bundled interpreter = the REAL framework binary (resolved
    #     from the venv's symlink), NOT the venv stub. The stub
    #     re-execs Homebrew's Python.app, whose embedded identity
    #     (org.python.python / "Python") is what showed up in the
    #     menu bar. With the framework binary in-process, the
    #     executing image lives in our bundle and the app keeps the
    #     bundle identity. The venv's pyvenv.cfg `home` names the
    #     framework prefix; we vendor a MINI-FRAMEWORK (lib dylib +
    #     stdlib) because the framework binary resolves libpython via
    #     @loader_path relative install names.
    venv_real = os.path.realpath(VENV_PY)
    fw_bin_candidates = []
    probe = venv_real
    while probe != "/" and len(fw_bin_candidates) < 6:
        fw_bin_candidates.append(probe)
        probe = os.path.dirname(probe)
    # resolve the framework root: .../Python.framework/Versions/X.Y
    fw_root = None
    for cand in fw_bin_candidates:
        if "Python.framework/Versions/" in cand:
            i = cand.index("Python.framework/Versions/")
            fw_root = cand[:i + len("Python.framework")]
            break
    if fw_root is None:
        raise SystemExit(
            "could not locate Python.framework from %s" % VENV_PY)
    fw_ver = os.path.join(fw_root, "Versions",
                          platform.python_version_tuple()[0] + "." +
                          platform.python_version_tuple()[1])
    fw_fwbin = os.path.join(fw_ver, "Resources", "Python.app",
                            "Contents", "MacOS", "Python")
    if not os.path.isfile(fw_fwbin):
        raise SystemExit("framework GUI binary not found: %s"
                         % fw_fwbin)
    fw_lib = os.path.join(fw_ver, "Python")
    if not os.path.isfile(fw_lib):
        raise SystemExit("framework libpython not found: %s" % fw_lib)
    # remember build-machine framework root + where it lands in the
    # bundle, so vendor_dylibs() can redirect stdlib dylibs' absolute
    # deps (missing on CI) onto the bundled copies
    global ORIG_FW_ROOT, BUNDLED_FW_ROOT
    ORIG_FW_ROOT = fw_root
    BUNDLED_FW_ROOT = os.path.join(
        "@executable_path", "..", "Resources", "Python.framework")
    exe_bin = os.path.join(MACOS_DIR, "dazzle-bin")
    shutil.copy2(fw_fwbin, exe_bin)
    os.chmod(exe_bin, 0o755)
    # Make the copied interpreter RELOCATABLE: by default it carries the
    # ABSOLUTE install name of the original framework libpython
    # (/Library/Frameworks/... or /opt/homebrew/...), so the app only
    # runs on machines that have that exact framework installed (CI
    # artifact failed with: dyld Library not loaded:
    # /Library/Frameworks/Python.framework/.../Python). Rewrite the
    # dependency to the BUNDLED framework via @executable_path —
    # dazzle-bin sits in Contents/MacOS/, the mini-framework's lib in
    # Contents/Resources/Python.framework/Versions/<ver>/Python.
    bundled_lib = os.path.join("@executable_path", "..", "Resources",
                               "Python.framework", "Versions",
                               platform.python_version_tuple()[0] + "." +
                               platform.python_version_tuple()[1], "Python")
    rc_it = run(["install_name_tool", "-change",
                 os.path.join(fw_root, "Versions",
                              platform.python_version_tuple()[0] + "." +
                              platform.python_version_tuple()[1],
                              "Python"),
                 bundled_lib, exe_bin]).returncode
    if rc_it != 0:
        raise SystemExit("install_name_tool -change failed (rc=%d)" % rc_it)
    # the rewrite invalidates the (copied) signature; re-sign now so the
    # final signature seals the RELOCATABLE binary. ENTITLEMENTS MATTER
    # HERE: dazzle-bin is the process that RUNS PYTHON and therefore
    # makes the microphone TCC request — tccd checks the REQUESTING
    # binary's entitlements, and under hardened runtime kTCCService-
    # Microphone requires com.apple.security.device.audio-input on
    # THIS binary or the prompt is silently disallowed (observed
    # 2026-12-14: "Policy disallows prompt" with entitlements only
    # on other binaries).
    rc_cs = run(["codesign", "--force", "--options", "runtime",
                 "--entitlements", ENTITLEMENTS,
                 "--sign", _find_signing_identity() or "-", exe_bin]
                ).returncode
    if rc_cs != 0:
        raise SystemExit("codesign dazzle-bin failed (rc=%d)" % rc_cs)
    print("dazzle-bin libpython dependency -> %s" % bundled_lib)
    # mini-framework inside Resources (lib + stdlib, bin + cats
    # skipped): the copied GUI binary resolves libpython via
    # @loader_path/../Python and the stdlib via PYTHONHOME.
    fw_dst = os.path.join(RES_DIR, "Python.framework")
    ver_dst = os.path.join(fw_dst, "Versions",
                           platform.python_version_tuple()[0] + "." +
                           platform.python_version_tuple()[1])
    if os.path.isdir(fw_dst):
        shutil.rmtree(fw_dst)
    os.makedirs(ver_dst, exist_ok=True)
    shutil.copy2(fw_lib, os.path.join(ver_dst, "Python"))
    shutil.copytree(os.path.join(fw_ver, "lib"),
                    os.path.join(ver_dst, "lib"),
                    ignore=shutil.ignore_patterns("__pycache__",
                                                  "*.pyc",
                                                  "*.o",
                                                  "*.dist-info"))
    os.symlink(os.path.basename(ver_dst),
               os.path.join(fw_dst, "Versions", "Current"))
    print("framework interpreter copied -> %s (libpython + stdlib "
          "-> %s)" % (exe_bin, ver_dst))

    # 2. Frozen dependencies.
    site_dst = os.path.join(RES_DIR, "site-packages")
    if os.path.isdir(site_dst):
        shutil.rmtree(site_dst)
    shutil.copytree(venv_site, site_dst,
                    ignore=shutil.ignore_patterns("__pycache__",
                                                  "*.pyc",
                                                  "*.dist-info"))
    print("site-packages frozen -> %s" % site_dst)

    # 3. Info.plist (no LSEnvironment: the launcher self-bootstraps).
    with open(os.path.join(CONTENTS, "Info.plist"), "w",
              newline="\n") as f:
        f.write(INFO_PLIST % (BUNDLE_ID, VERSION, VERSION))

    make_icns()

    with open(os.path.join(CONTENTS, "PkgInfo"), "w") as f:
        f.write("APPL????")

    # 4. Rename staging -> final .app (AFTER all content writes: macOS
    #    App Management TCC denies writes into *.app paths from a
    #    terminal, but a rename is permitted).
    if os.path.exists(APP):
        shutil.rmtree(APP, ignore_errors=True)
    os.rename(APP_STAGING, APP)

    # 4b. Vendor third-party dylibs + make every Mach-O relocatable.
    #     MUST run before codesign (install_name_tool breaks seals).
    vendor_dylibs()

    # 4c. Sweep-sign EVERY Mach-O with the FINAL identity + the
    #     hardened-runtime flag, deepest paths first (nested binaries
    #     must be signed before their containers). Do NOT rely on
    #     codesign --deep for nested code: --deep demonstrably leaves
    #     nested frameworks ad-hoc-signed, and under a hardened-
    #     runtime seal dyld's library validation kills the process
    #     when nested libs don't match the main executable's identity
    #     ("different Team IDs"). Uniform per-binary signing with the
    #     same identity avoids the mismatch entirely.
    sign_identity = _find_signing_identity()
    machos = []
    for dirpath, _d, filenames in os.walk(BUNDLE_CONTENTS):
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            if _is_mach_o(p):
                machos.append(p)
    # sort deepest-first so nested code signs before containers
    machos.sort(key=lambda p: p.count(os.sep), reverse=True)
    for p in machos:
        run(["codesign", "--force", "--options", "runtime",
             "--entitlements", ENTITLEMENTS,
             "--timestamp",          # notary requires a secure timestamp
             "--sign", sign_identity or "-", p])

    # 5. Seal the outer bundle. Nested code was already signed in 4c
    #    with the same identity + hardened runtime; only the outer
    #    container needs a seal here (no --deep: it would re-sign
    #    nested code in a way that broke library validation).
    if sign_identity:
        print("sealing outer bundle with identity: %s" % sign_identity)
        rc = run(["codesign", "--force", "--options", "runtime",
                  "--entitlements", ENTITLEMENTS,
                  "--timestamp",
                  "-s", sign_identity, APP]).returncode
    else:
        print("no stable codesigning identity found — ad-hoc signing "
              "(TCC Screen Recording will need re-approval after every "
              "rebuild; create a self-signed cert to fix, see "
              "MACPYTHONAPP.md)")
        rc = run(["codesign", "--force", "--options", "runtime",
                  "--deep", "-s", "-", APP]).returncode
    if rc != 0:
        print("warning: codesign failed (rc=%d) — see header notes" % rc)

    # 6. RE-REGISTER with LaunchServices: LS caches bundle metadata per
    #    bundle path; a rebuilt bundle at the same path would otherwise
    #    be launched with STALE metadata. lsregister -f forces a re-read
    #    of the fresh Info.plist.
    LSREG = ("/System/Library/Frameworks/CoreServices.framework/"
             "Frameworks/LaunchServices.framework/Support/lsregister")
    if os.path.exists(LSREG):
        run([LSREG, "-f", APP])
    else:
        print("note: lsregister not found — bundle metadata may be stale")

    print("OK: %s" % APP)
    return APP


# --------------------------------------------------------------------
# Dylib vendoring: make EVERY Mach-O in the bundle relocatable.
#
# Why: the vendored Python stdlib's extension modules were built by
# Homebrew against its own libs by ABSOLUTE path (/opt/homebrew/opt/...).
# The app therefore only ran on machines with the identical Homebrew
# install (the CI-artifact failure that motivated the mini-framework,
# but one level deeper). site-packages turned out clean; only the
# stdlib's lib-dynload needed fixing.
#
# How: walk every Mach-O under Contents/, read otool -L, and for each
# dependency that is an absolute path OUTSIDE the system (/usr/lib,
# /System) copy the dylib into Contents/Frameworks/ (preserving its
# Cellar-resolved real path if it's an /opt/homebrew/opt symlink),
# rewrite the dependency to @rpath/<basename>, and add an LC_RPATH to
# the referencing binary pointing at Frameworks. Transitive deps
# (libssl -> libcrypto in the Cellar) are chased recursively.
#
# Location in the pipeline: called from build_app AFTER the .app is
# assembled and BEFORE codesign (install_name_tool invalidates
# signatures, so signing must stay last).
# --------------------------------------------------------------------

SYSTEM_PREFIXES = ("/usr/lib/", "/System/")
FW_DIR = os.path.join(APP, "Contents", "Frameworks")
BUNDLE_CONTENTS = os.path.join(APP, "Contents")  # scanned at run time,
# NOT the staging CONTENTS constant (vendor_dylibs runs after the
# staging -> .app rename; the staging tree no longer exists then).


def _is_mach_o(path):
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
    except OSError:
        return False
    return magic in (
        b"\xcf\xfa\xed\xfe",  # MH_MAGIC_64 (little-endian)
        b"\xfe\xed\xfa\xcf",  # MH_MAGIC_64 (big-endian)
        b"\xca\xfe\xba\xbe",  # fat binary
    )


def _deps_of(binary):
    """Absolute install names a Mach-O links against.

    otool -L line 1 after the header is the binary's OWN install name
    (LC_ID_DYLIB) — for copied dylibs that stays absolute and is not a
    dependency, so skip it.
    """
    out = set()
    r = subprocess.run(["otool", "-L", binary],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return out
    # own LC_ID_DYLIB: fat/universal binaries repeat it once per arch
    # in `otool -L`, and only the first occurrence is skipped by the
    # line-1 rule — filter every occurrence explicitly
    d = subprocess.run(["otool", "-D", binary],
                       capture_output=True, text=True)
    own_id = ""
    if d.returncode == 0:
        dl = d.stdout.strip().splitlines()
        if dl:
            own_id = dl[-1].strip()
    for line in r.stdout.splitlines()[2:]:
        name = line.strip().split(" ")[0]
        if name.startswith("/") and not name.endswith(":") \
                and name != own_id:
            out.add(name)
    return out


def _realpath_if_symlink(path):
    # /opt/homebrew/opt/openssl@3/lib/libssl.3.dylib is a symlink into
    # the Cellar; copy the REAL file but keep the opt-path name as the
    # lookup key (that's what the .so files reference).
    return os.path.realpath(path)


def _remap_fw_dep(dep, ref_path=None):
    """Map a build-machine Python.framework dependency onto the copy
    bundled at Contents/Resources/Python.framework.

    Stdlib dylibs (e.g. _curses -> libncurses, _ssl -> libssl) and the
    dylibs inside the vendored framework's lib/ keep ABSOLUTE install
    names rooted at the build machine's framework (e.g.
    /Library/Frameworks/Python.framework/...). That path does not
    exist on CI runners or user Macs. When the dep lies under the
    original framework root AND the same relative path exists inside
    the bundle, rewrite it to a RELATIVE loader/exec name — relative
    names need no rpath entries (zero load-command growth) and, being
    shorter than the original absolute path, always fit.

    Candidates (shortest wins):
      * @loader_path/<relpath from the referencing file's dir>  — only
        when the referencing file is itself inside the bundle;
      * @executable_path/../Resources/Python.framework/<rel>.

    Returns the new name, or None if this dep isn't a framework dep.
    """
    if not (ORIG_FW_ROOT and BUNDLED_FW_ROOT):
        return None
    if not dep.startswith(ORIG_FW_ROOT + os.sep):
        return None
    rel = dep[len(ORIG_FW_ROOT) + 1:]
    bundled_target = os.path.join(BUNDLE_CONTENTS, "Resources",
                                  "Python.framework", rel)
    if not os.path.isfile(bundled_target):
        print("warning: framework dep %s has no bundled counterpart "
              "(%s missing)" % (dep, bundled_target))
        return None
    cands = []
    if ref_path and os.path.dirname(ref_path):
        r = os.path.relpath(bundled_target, os.path.dirname(ref_path))
        cands.append("@loader_path/" + r.replace(os.sep, "/"))
    cands.append(BUNDLED_FW_ROOT + "/" + rel.replace(os.sep, "/"))
    return min(cands, key=len)


def _own_id_is_abs(p):
    """True if p's LC_ID_DYLIB (otool -D) is an absolute non-system,
    non-bundle path. Fat/universal binaries repeat their own id per
    architecture in `otool -L`, so the vendoring sanity check sees it
    as a lingering dependency unless the id itself is rewritten."""
    d = subprocess.run(["otool", "-D", p],
                       capture_output=True, text=True)
    if d.returncode != 0:
        return False
    lines = d.stdout.strip().splitlines()
    if not lines:
        return False
    oid = lines[-1].strip()
    return (oid.startswith("/")
            and not oid.startswith(SYSTEM_PREFIXES)
            and not oid.startswith(BUNDLE_CONTENTS))


def vendor_dylibs():
    # what we've already vendored, keyed by the ABSOLUTE path as seen
    # by whoever references it (symlink vs Cellar path both map to the
    # same real file)
    vendored = {}   # real_src_path -> @rpath basename
    renamed = {}    # old_abs_dep -> new @rpath dep (per-dep)
    rewrites = []   # (path, [(old,new)...], rpaths_needed) for COPIED
                    # dylibs: their own absolute deps must also be
                    # rewritten, but step 1's walk skips Contents/
                    # Frameworks/, so record them here for step 2.

    def ensure_vendored(dep):
        """Copy dep (and transitively its deps) into Frameworks.
        Returns the @rpath replacement string, or None if not needed."""
        real = _realpath_if_symlink(dep)
        if real in vendored:
            return vendored[real]
        if not os.path.isfile(real):
            print("warning: dependency %s missing on build machine" % dep)
            return None
        base = os.path.basename(dep)
        os.makedirs(FW_DIR, exist_ok=True)
        dst = os.path.join(FW_DIR, base)
        if not os.path.exists(dst):
            shutil.copy2(real, dst)
            os.chmod(dst, 0o755)
            print("vendored dylib: %s -> %s" % (real, dst))
            # chase transitive deps of the freshly copied dylib AND
            # record fixes for the copy itself (it keeps the same
            # absolute deps as the original)
            dst_fixes = []
            for sub in sorted(_deps_of(dst)):
                if (sub.startswith(SYSTEM_PREFIXES)
                        or sub.startswith("@")):
                    continue
                if os.path.isfile(sub):
                    new_sub = ensure_vendored(sub)
                    vendored.setdefault(_realpath_if_symlink(sub),
                                        "@rpath/" + os.path.basename(sub))
                    if new_sub and new_sub != sub:
                        dst_fixes.append((sub, new_sub))
            rewrites.append((dst, dst_fixes, True))
        vendored[real] = "@rpath/" + base
        return "@rpath/" + base

    # 1. copy + collect
    changed = []
    for dirpath, _dirnames, filenames in os.walk(BUNDLE_CONTENTS):
        if os.path.abspath(dirpath).startswith(os.path.abspath(FW_DIR)):
            continue  # don't rescan what we're producing
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            if not _is_mach_o(p):
                continue
            fixes = []          # (old_install_name, new_name)
            rpaths_needed = False
            for dep in sorted(_deps_of(p)):
                if (dep.startswith(SYSTEM_PREFIXES)
                        or dep.startswith("@")
                        or dep.startswith(BUNDLE_CONTENTS)):
                    continue
                if not os.path.isfile(dep):
                    # not on this machine (CI: python.org framework
                    # paths) — but if it lives in the build framework,
                    # a bundled copy already exists; rewrite in place
                    remapped = _remap_fw_dep(dep, ref_path=p)
                    if remapped:
                        fixes.append((dep, remapped))
                        rpaths_needed = False
                    continue
                new = ensure_vendored(dep)
                if new and new != dep:
                    fixes.append((dep, new))
                    rpaths_needed = True
            if fixes:
                changed.append((p, fixes, rpaths_needed))

    changed.extend(rewrites)  # copied dylibs' own deps get patched too

    if not changed:
        print("dylib vendoring: nothing to fix — bundle already "
              "relocatable")
        return

    # 2. rewrite install names + rpaths (before any signing)
    for p, fixes, rpaths_needed in changed:
        # Homebrew linker-signed binaries BLOCK install_name_tool
        # changes silently (rc=0, no effect). Strip the embedded
        # signature first — the final bundle codesign re-signs.
        subprocess.run(["codesign", "--remove-signature", p],
                       capture_output=True)
        for old, new in fixes:
            # -change shrinks the LC_LOAD_DYLIB in place (no growth);
            # skip the no-op rewrite of a dylib's own identity
            if old == new:
                continue
            run(["install_name_tool", "-change", old, new, p])
        # fat/universal binaries: -change only patches the arches whose
        # load command matches; if any dep fix shrank a load command,
        # the OTHER architecture can carry a stale copy — -change per
        # arch handles this automatically, but the own-id rewrite needs
        # an explicit pass so the sanity check sees the bundled name
        if _own_id_is_abs(p):
            d = subprocess.run(["otool", "-D", p],
                               capture_output=True, text=True).stdout
            oid = d.strip().splitlines()[-1].strip()
            if oid.startswith(ORIG_FW_ROOT + os.sep):
                new_id = _remap_fw_dep(oid, ref_path=p) or oid
                if new_id != oid:
                    run(["install_name_tool", "-id", new_id, p])
        if rpaths_needed:
            # add an rpath pointing at Frameworks relative to THIS
            # binary's location; skip if already present
            info = subprocess.run(["otool", "-l", p],
                                  capture_output=True, text=True).stdout
            rel_rpath = None
            if "/Contents/MacOS/" in p:
                rel_rpath = "@executable_path/../Frameworks"
            elif "/Contents/Frameworks/" in p:
                rel_rpath = "@loader_path/../Frameworks"
            elif "/Contents/Resources/" in p:
                rel_rpath = ("@executable_path/../Frameworks;"
                             "@loader_path/../../Frameworks")
            elif "/site-packages/" in p or "/lib-dynload/" in p:
                rel_rpath = "@executable_path/../Frameworks"
            if rel_rpath:
                have = []
                for l in info.splitlines():
                    if "LC_RPATH" not in l and " path " not in l:
                        continue
                    if "path " in l:
                        rest = l.split("path ", 1)[1].split(" ")[0]
                        if rest:  # skip empty/truncated rpath entries
                            have.append(rest)
                for rp in rel_rpath.split(";"):
                    if rp not in have:
                        run(["install_name_tool", "-add_rpath", rp, p])
        # invalidate stale signatures from install_name_tool; re-sign
        # ad-hoc WITH the hardened-runtime flag. Under the final
        # hardened-runtime seal, dyld enforces library validation:
        # any nested binary still carrying a bare linker ad-hoc
        # signature (different "team") gets killed at load
        # ("non-platform binary ... different Team IDs").
        subprocess.run(["codesign", "--force", "--options", "runtime",
                        "--sign", "-", p],
                       capture_output=True)

    # 3. sanity check: no absolute non-system deps left in the bundle
    check_no_absolute_deps()


def check_no_absolute_deps():
    """Abort if any Mach-O under BUNDLE_CONTENTS references a dylib by
    an absolute path outside the system prefixes. Shared by the normal
    vendoring pass and the Intel cross-assembly path."""
    bad = []
    for dirpath, _d, filenames in os.walk(BUNDLE_CONTENTS):
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            if not _is_mach_o(p):
                continue
            for dep in _deps_of(p):
                if (dep.startswith("/")
                        and not dep.startswith(SYSTEM_PREFIXES)
                        and not dep.startswith(BUNDLE_CONTENTS)):
                    bad.append("%s -> %s" % (p.replace(BUNDLE_CONTENTS + "/", ""),
                                             dep))
    if bad:
        raise SystemExit(
            "vendoring incomplete — absolute deps remain:\n  "
            + "\n  ".join(sorted(bad)))
    print("dylib vendoring complete")


# --------------------------------------------------------------------
# Smoke test: LS-launched, registry-asserted, always cleaned up.
# Ground truth: `lsappinfo list` — exactly ONE foreground Dazzle app,
# ZERO foreground Python apps. This is the gate that would have caught
# every failure in this saga; it runs on every build.
# --------------------------------------------------------------------

SMOKE_WAIT_S = 15.0


def _foreground_apps():
    out = subprocess.run(["lsappinfo", "list"],
                         capture_output=True, text=True).stdout or ""
    blocks = re.split(r"\n\s*\d+\) ", out)
    visible = []
    for b in blocks:
        m = re.match(r'"([^"]+)"\s+ASN:', b)
        if not m:
            continue
        tm = re.search(r'\btype="([^"]+)"', b)
        pm = re.search(r'\bpid = (\d+)\b', b)
        if tm and tm.group(1) == "Foreground" and pm:
            visible.append((m.group(1), int(pm.group(1))))
    return visible


def smoke_test():
    import time
    # SMOKE-TEST SUPPRESSION (2026-12-04): the app is launched with
    # DAZZLE_NO_AUDIO=1 so its audio pipeline (and the ScreenCaptureKit
    # helper it would spawn) never runs — the smoke test verifies app
    # registration without raising a TCC Screen Recording prompt.
    # 'open' passes env vars to the launched app via --env (Apple
    # removed that on newer macOS; use launchctl-compatible form via
    # direct exec instead: spawn the bundle executable ourselves).
    env = dict(os.environ)
    env["DAZZLE_NO_AUDIO"] = "1"
    # PYC SEAL GUARD: python writes __pycache__/*.pyc into the bundle
    # at import time, breaking the post-sign code seal ("a sealed
    # resource is missing or invalid" -> `open` treats the app as
    # unverified: endless Dock bounce). Disable bytecode writing for
    # the smoke run. Real users don't hit this: their FIRST run also
    # writes pycs — but they launch via `open` AFTER the first smoke
    # test already did... actually everyone hits this. The durable fix
    # is PYTHONDONTWRITEBYTECODE for the smoke test PLUS a final
    # re-sign after cleanup in the build script (see build()).
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.Popen(
        [os.path.join(APP, "Contents", "MacOS", "dazzle")],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("smoke test: launched pid=%d (DAZZLE_NO_AUDIO=1)"
          % proc.pid, flush=True)
    time.sleep(SMOKE_WAIT_S)
    apps = _foreground_apps()
    dazzle = [(n, p) for (n, p) in apps if n.lower().startswith("dazzle")]
    pythons = [(n, p) for (n, p) in apps
               if n == "Python" or n.lower().startswith("python")]
    print("smoke test: foreground Dazzle=%d %s | Python=%d %s"
          % (len(dazzle), dazzle, len(pythons), pythons), flush=True)
    pids = [p for (_, p) in dazzle] + [p for (_, p) in pythons]
    try:
        if not dazzle:
            raise SystemExit(
                "smoke test FAILED: no Dazzle app registered — "
                "run %s/Contents/MacOS/dazzle manually for the "
                "traceback" % APP)
        if pythons:
            raise SystemExit(
                "smoke test FAILED: %d Python app(s) registered — "
                "the bundle identity was hijacked. PIDs: %s"
                % (len(pythons), pythons))
        print("smoke test: PASS (one app, no Python tile)")
    finally:
        # A build command never leaves processes behind. Kill by the
        # exact pids the registry reported (name-based quit/pkill missed
        # them in earlier runs and piled up windows), then scoped
        # pattern fallbacks.
        for pid in pids:
            subprocess.run(["kill", "-TERM", str(pid)],
                           capture_output=True)
        time.sleep(2.0)
        for pid in pids:
            subprocess.run(["kill", "-KILL", str(pid)],
                           capture_output=True)
        # Ensure OUR smoke-test child is gone even if the registry
        # missed it (direct Popen, not 'open').
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        # SEAL RESTORE: despite PYTHONDONTWRITEBYTECODE=1, any pyc /
        # cache that appeared during the smoke run (import hooks,
        # lazy writers) invalidates the seal. Purge caches and re-sign
        # so the bundle on disk is valid after this build.
        pycs = subprocess.run(
            ["find", APP, "-name", "__pycache__", "-o", "-name", "*.pyc"],
            capture_output=True, text=True).stdout.split()
        if pycs:
            print("smoke test: purging %d pyc artifacts written inside "
                  "the sealed bundle" % len(pycs), flush=True)
            for p in pycs:
                if p.endswith(".pyc"):
                    os.remove(p)
                elif os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
        rc = run(["codesign", "--force", "--options", "runtime",
                  "--entitlements", ENTITLEMENTS,
                  "--deep", "-s", _find_signing_identity() or "-", APP])
        vrc = subprocess.run(["codesign", "-v", "--deep", APP],
                             capture_output=True, text=True)
        if vrc.returncode == 0:
            print("smoke test: code seal VERIFIED post-cleanup")
        else:
            raise SystemExit(
                "smoke test: code seal INVALID after cleanup: %s"
                % (vrc.stderr or vrc.stdout).strip())
        for pat in ("dazzle_audio --rate", "multiprocessing"):
            subprocess.run(["pkill", "-f", pat], capture_output=True)


# --------------------------------------------------------------------
# DMG for distribution (compressed disk image; preserves symlinks and
# resource forks inside the filesystem, immune to unzip mangling)
# --------------------------------------------------------------------

def make_dmg():
    """Package the .app as a compressed DMG via hdiutil.

    Replaces the ditto zip. Rationale: a zip is an *archive* format —
    expansion (Finder, Archive Utility, non-macOS extractors) can drop
    or flatten the symlinks that the codesigned seal depends on (the
    Versions/Current incident on 2026-12-06). A DMG is a filesystem
    *image*: the bundle is mounted verbatim, symlinks and xattrs
    intact, so the seal cannot be broken by extraction. hdiutil is
    stock macOS; no extra tooling.

    v17: the image now also carries an /Applications SYMLINK so
    Finder shows the standard drag-to-Install layout (dazzle.app ->
    Applications). hdiutil preserves symlinks in UDZO images; mounting
    or copying the app out never follows/breaks them, and the app's
    own codesign seal is untouched by a sibling symlink.
    """
    dpath = os.path.join(DIST, "dazzle-macos.dmg")
    if os.path.exists(dpath):
        os.remove(dpath)
    # staging dir: REAL app copy + Applications symlink. v17.1: the
    # app must be COPIED into the image, not symlinked — hdiutil
    # preserves a symlink as a symlink, giving a dangling absolute
    # path to the build machine (and a ~17 KB empty image).
    # copytree(symlinks=True) keeps the bundle's INTERNAL symlinks
    # (Versions/Current etc.) intact, which the codesign seal needs.
    stage = os.path.join(DIST, "_dmg_stage")
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    os.makedirs(stage)
    app_name = os.path.basename(APP)
    shutil.copytree(APP, os.path.join(stage, app_name),
                    symlinks=True)
    os.symlink("/Applications", os.path.join(stage, "Applications"))
    rc = subprocess.run(
        ["hdiutil", "create", "-volname", "Dazzle", "-srcfolder",
         stage, "-ov", "-format", "UDZO", dpath],
        capture_output=True, text=True)
    if rc.returncode != 0:
        raise RuntimeError("hdiutil create failed: %s%s"
                           % (rc.stdout, rc.stderr))
    shutil.rmtree(stage, ignore_errors=True)
    print("OK: %s (app + Applications symlink)" % dpath)
    return dpath


# --------------------------------------------------------------------
# Notarization: submit the DMG to Apple's notary service and staple
# the approval ticket onto it. This is what removes the "Apple could
# not verify 'dazzle.app'" Gatekeeper alert for downloaded copies.
#
# Requirements (all three env vars, or notarization is skipped):
#   APPLE_ID          — Apple ID email of the developer account
#   APPLE_PASSWORD    — app-specific password (appleid.apple.com ->
#                       Sign-In and Security -> App-Specific
#                       Passwords; NOT the account password)
#   APPLE_TEAM_ID     — 10-char Team ID (auto-detected from the seal
#                       if unset)
#
# The DMG must ALREADY be Developer ID-signed (build_app does this
# via _find_signing_identity). Submission is async: `xcrun notarytool
# submit --wait` polls until Apple returns Accepted/Rejected. Rejected
# submissions print Apple's log URL, whose JSON names the exact rule
# (usually a missed hardened-runtime flag or unsigned nested binary).
# Stapling embeds the ticket so end users never need to phone home.
# --------------------------------------------------------------------

def notarize_dmg(dpath):
    """Submit dpath to Apple notary; staple the ticket on success.
    Returns True if notarized+stapled, False if skipped/failed
    (skipping is a WARNING, not an error: local builds without creds
    must keep working)."""
    if platform.system() != "Darwin":
        return False
    creds = {k: os.environ.get(k) for k in NOTARY_ENV_VARS}
    missing = [k for k, v in creds.items() if not v]
    team = creds["APPLE_TEAM_ID"]
    if not team:
        team = _team_id_from_signed_binary(APP)
    if missing or not team:
        if any(creds.values()):
            # partial creds: user intended to notarize — be loud
            print("NOTARIZATION SKIPPED: missing %s (Team ID %s)"
                  % (", ".join(missing) or "",
                     "auto-detected" if team else "could not be detected"))
        else:
            print("notarization skipped: APPLE_ID / APPLE_PASSWORD / "
                  "APPLE_TEAM_ID not set (local dev build)")
        return False
    print("==> notarizing %s (team %s, apple-id %s)"
          % (dpath, team, creds["APPLE_ID"]))
    auth = ["--apple-id", creds["APPLE_ID"],
            "--password", creds["APPLE_PASSWORD"],
            "--team-id", team]
    rc = subprocess.run(["xcrun", "notarytool", "submit", dpath] + auth
                        + ["--wait"], capture_output=True, text=True)
    print(rc.stdout.strip())
    if rc.returncode != 0 or "Accepted" not in rc.stdout:
        print("NOTARIZATION FAILED (rc=%d):" % rc.returncode)
        print((rc.stderr or "").strip())
        # fetch the human-readable rejection log when we got an id
        m = re.search(r"id:\s*([0-9a-f-]{36})", rc.stdout, re.I)
        if m:
            log = subprocess.run(["xcrun", "notarytool", "log",
                                  m.group(1)] + auth,
                                 capture_output=True, text=True)
            print(log.stdout.strip()[:4000])
        print("continuing WITHOUT a stapled ticket — users will see a "
              "Gatekeeper warning")
        return False
    st = subprocess.run(["xcrun", "stapler", "staple", dpath],
                        capture_output=True, text=True)
    if st.returncode != 0:
        print("warning: stapler failed (rc=%d): %s"
              % (st.returncode, (st.stderr or "").strip()))
        return False
    v = subprocess.run(["xcrun", "stapler", "validate", dpath],
                       capture_output=True, text=True)
    print("notarized + stapled OK" if v.returncode == 0
          else "warning: stapled but validation failed (rc=%d)"
          % v.returncode)
    return True


def reset_tcc_entries(bundle_ids=("net.dazzle.visualizer",
                                  "com.dazzle.visualizer")):
    """Wipe stale TCC (privacy-permission) rows for dazzle bundle ids.

    WHY THIS EXISTS: an identity is only a permission magnet if the
    rows it produces are trustworthy; old ad-hoc builds left orphaned
    or duplicated 'dazzle' entries in System Settings > Privacy >
    Screen & System Audio Recording, which caused cyclical prompts and
    Settings-panel confusion. `tccutil reset <service> <bundle-id>` is
    the sanctioned, non-destructive-to-others interface.

    NOT run on every build (deliberately): once the bundle is signed
    with the stable cert identity, TCC rows accumulate nothing new —
    resetting would WIPE the user's saved grant and force one more
    approval. Only run when you are switching identity (first cert
    build) or want a clean slate.
    """
    for bid in bundle_ids:
        rc = subprocess.run(["tccutil", "reset", "ScreenCapture", bid],
                            capture_output=True, text=True)
        if rc.returncode == 0:
            print("tccutil: reset ScreenCapture for %s" % bid)
        else:
            err = (rc.stderr or "").strip().splitlines()
            msg = err[0] if err else "unknown error"
            if "no such bundle identifier" in msg.lower():
                print("tccutil: no existing grant for %s (nothing to "
                      "reset)" % bid)
            else:
                print("tccutil: could not reset %s (%s)" % (bid, msg))


# --------------------------------------------------------------------
# Intel (x86_64) DMG, built on an arm64 machine. Rationale: GitHub
# retired the macos-13 (x86_64) runner image, so an Intel DMG can no
# longer be produced on a native Intel runner. This mode instead
# ASSEMBLES an x86_64 app on the arm64 runner:
#   - Python: python-build-standalone x86_64 tarball (downloaded,
#     never executed) provides dazzle-bin + mini-framework lib
#   - site-packages: pip --platform macosx_14_0_x86_64 --only-binary
#     cross-downloads genuine x86_64 wheels, unpacked directly
#   - launcher + helper: already universal (per-arch swiftc + lipo)
# Nothing x86_64 is EXECUTED on the build machine — compilation,
# packaging and signing are all arch-neutral operations.
# --------------------------------------------------------------------

PBS_TAG_URL = ("https://api.github.com/repos/astral-sh/"
               "python-build-standalone/releases/latest")


def _pbs_latest_asset():
    """Find the newest cpython-3.13 x86_64 install_only asset."""
    req = urllib.request.Request(PBS_TAG_URL, headers={
        "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    for a in data.get("assets", []):
        n = a["name"]
        if ("cpython-3.13" in n and "x86_64-apple-darwin" in n
                and "install_only.tar.gz" in n and "stripped" not in n
                and "pgo+lto" not in n and "freethreaded" not in n):
            return a["browser_download_url"], n
    raise SystemExit("no python-build-standalone 3.13 x86_64 asset found")


def fetch_intel_python(workdir):
    """Download + unpack PBS x86_64 cpython; return its install root."""
    url, name = _pbs_latest_asset()
    tgz = os.path.join(workdir, name)
    print("downloading Intel Python: %s" % name)
    urllib.request.urlretrieve(url, tgz)
    extract_to = os.path.join(workdir, "x")
    os.makedirs(extract_to, exist_ok=True)
    subprocess.run(["tar", "xzf", tgz, "-C", extract_to], check=True)
    root = os.path.join(extract_to, "python")
    bin_py = os.path.join(root, "bin", "python3.13")
    if not os.path.isfile(bin_py):
        raise SystemExit("PBS unpack incomplete: %s missing" % bin_py)
    return root


def build_intel_dmg():
    """Assemble an x86_64 dazzle.app + DMG (arm64 build machine OK)."""
    global APP, CONTENTS, MACOS_DIR, RES_DIR, BUNDLE_CONTENTS
    global ORIG_FW_ROOT, BUNDLED_FW_ROOT
    if platform.machine() == "x86_64":
        # native intel runner: plain path already produces x86_64; a
        # DMG from make_dmg() is correct without any cross machinery.
        return make_dmg()
    workdir = os.path.join(DIST, "_intel_build")
    shutil.rmtree(workdir, ignore_errors=True)
    os.makedirs(workdir, exist_ok=True)
    py_root = fetch_intel_python(workdir)

    # 1. cross-download x86_64 wheels into a pip cache dir
    wheel_dir = os.path.join(workdir, "wheels")
    os.makedirs(wheel_dir, exist_ok=True)
    req = os.path.join(ROOT, "requirements.txt")
    rc = subprocess.run(
        [sys.executable, "-m", "pip", "download",
         "--platform", "macosx_14_0_x86_64", "--only-binary=:all:",
         "--implementation", "cp", "--python-version", "3.13",
         "-d", wheel_dir, "-r", req],
        text=True)
    if rc.returncode != 0:
        raise SystemExit("pip --platform download failed (rc=%d) — a "
                         "dependency may have no x86_64 wheel" % rc.returncode)

    # 2. unpack wheels into a pristine x86_64 site-packages
    intel_site = os.path.join(workdir, "site-packages")
    os.makedirs(intel_site, exist_ok=True)
    import zipfile
    for whl in sorted(glob.glob(os.path.join(wheel_dir, "*.whl"))):
        with zipfile.ZipFile(whl) as z:
            z.extractall(intel_site)
    for junk in glob.glob(os.path.join(intel_site, "**", "*.dist-info"),
                          recursive=True):
        shutil.rmtree(junk, ignore_errors=True)

    # 3. assemble the app: temporarily repoint DIST so all the standard
    #    build_app() machinery writes into an intel staging dir. The
    #    stock build_app() uses .venv (arm64) for the interpreter, so we
    #    do a compact dedicated assembly here instead of perturbing it.
    intel_dist = os.path.join(workdir, "dist")
    app = os.path.join(intel_dist, BUNDLE_NAME)
    contents = os.path.join(app, "Contents")
    macos_dir = os.path.join(contents, "MacOS")
    res_dir = os.path.join(contents, "Resources")
    fw_dst = os.path.join(res_dir, "Python.framework")
    ver_src = os.path.join(py_root)
    maj_min = "3.13"
    ver_dst = os.path.join(fw_dst, "Versions", maj_min)
    os.makedirs(macos_dir, exist_ok=True)
    os.makedirs(ver_dst, exist_ok=True)

    # dazzle-bin: the PBS binary links only /System libs, so no
    # framework rewrite is needed (verified via otool). Rewrite its
    # own id-style @loader_path deps: lib-dynload extensions reference
    # libpython via ../lib — relative paths that already match the
    # layout we reproduce (lib/ + lib-dynload/).
    shutil.copy2(os.path.join(ver_src, "bin", "python3.13"),
                 os.path.join(macos_dir, "dazzle-bin"))
    os.chmod(os.path.join(macos_dir, "dazzle-bin"), 0o755)
    # mini-framework lib: libpython + tcl/tk dylibs + stdlib
    shutil.copytree(os.path.join(ver_src, "lib"),
                    os.path.join(ver_dst, "lib"),
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(
                        "__pycache__", "*.pyc", "*.o", "*.dist-info",
                        "pkgconfig", "tcl9*", "itcl*", "thread3.0*"))
    os.symlink(maj_min, os.path.join(fw_dst, "Versions", "Current"))
    # stdlib .dylibs live in lib/ already (libpython3.13.dylib etc.)
    # — exactly where @rpath/@loader_path refs expect them.
    # GUARD: ignore_patterns apply recursively, and an over-broad
    # pattern once shipped without threading.py (the "thread*"
    # exclusion meant for lib/thread3.0* matched lib/python3.13/
    # threading.py too — ModuleNotFoundError on every Intel user).
    # Assert core pure-Python stdlib modules survived the copy.
    stdlib_dst = os.path.join(ver_dst, "lib", "python" + maj_min)
    for required in ("threading.py", "multiprocessing", "encodings",
                     "collections", "importlib", "os.py"):
        if not os.path.exists(os.path.join(stdlib_dst, required)):
            raise SystemExit(
                "intel assembly lost stdlib entry %r — check the "
                "copytree ignore_patterns" % required)

    # site-packages into Resources
    shutil.copytree(intel_site, os.path.join(res_dir, "site-packages"))

    # payload (dazzle pkg + main.py + prebuilt universal helper)
    stage_intel = os.path.join(intel_dist, "_payload")
    os.makedirs(stage_intel)
    shutil.copytree(PKG, os.path.join(stage_intel, "dazzle"),
                    ignore=shutil.ignore_patterns("__pycache__",
                                                  "*.pyc"))
    shutil.copy2(os.path.join(ROOT, "main.py"), stage_intel)
    shutil.copytree(stage_intel, os.path.join(res_dir, "payload"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.rmtree(stage_intel, ignore_errors=True)

    # 3b. REBUILD the audio helper fresh + universal. The repo copy
    #     (dazzle/native/bin) may hold a stale SINGLE-ARCH artifact
    #     from a local arm64 build — shipping it would fail on Intel
    #     at first audio capture. Compile both arches here (same
    #     method as stage_payload) and write a matching sha stamp so
    #     ensure_mac_helper_built() never recompiles at runtime.
    swift = os.path.join(PKG, "audio-macos.swift")
    if os.path.isfile(swift):
        if shutil.which("swiftc") is None:
            raise SystemExit(
                "swiftc not found — the intel helper must be "
                "compiled at build time")
        helper_dir = os.path.join(res_dir, "payload", "dazzle",
                                  "native", "bin")
        os.makedirs(helper_dir, exist_ok=True)
        helper = os.path.join(helper_dir, "dazzle_audio")
        rc_arm = run(["swiftc", "-O",
                      "-target", "arm64-apple-macos13.0",
                      "-o", helper + ".arm64", swift]).returncode
        rc_x86 = run(["swiftc", "-O",
                      "-target", "x86_64-apple-macos13.0",
                      "-o", helper + ".x86_64", swift]).returncode
        if rc_arm != 0 or rc_x86 != 0:
            raise SystemExit(
                "intel helper compile failed (arm=%d x86=%d)"
                % (rc_arm, rc_x86))
        run(["lipo", "-create", helper + ".arm64", helper + ".x86_64",
             "-output", helper])
        os.remove(helper + ".arm64")
        os.remove(helper + ".x86_64")
        os.chmod(helper, 0o755)
        import hashlib
        with open(helper + ".sha256", "w") as f:
            f.write(hashlib.sha256(
                open(swift, "rb").read()).hexdigest() + "\n")

    # 3c. Launcher: NEVER reuse dist/launcher.swift — the arm64 build
    #     wrote it with ITS Python's version interpolated (e.g. 3.14
    #     from a local Homebrew venv), which would point the intel
    #     app's 3.13 interpreter at Versions/3.14 → the same
    #     "Failed to import encodings" DOA that hardcoded versions
    #     caused on CI (2026-12-14). Regenerate from the template
    #     with the INTEL python's version (maj/min), always.
    exe = os.path.join(macos_dir, "dazzle")
    launch_src = os.path.join(intel_dist, "launcher_intel.swift")
    with open(launch_src, "w", newline="\n") as f:
        f.write(SWIFT_LAUNCHER % maj_min)
    if shutil.which("swiftc") is None:
        raise SystemExit("swiftc not found — install Command Line "
                         "Tools: xcode-select --install")
    rc_a = run(["swiftc", "-O",
                "-target", "arm64-apple-macos13.0",
                "-o", exe + ".arm64", launch_src]).returncode
    rc_x = run(["swiftc", "-O",
                "-target", "x86_64-apple-macos13.0",
                "-o", exe + ".x86_64", launch_src]).returncode
    if rc_a != 0 or rc_x != 0:
        raise SystemExit("intel launcher compile failed (arm=%d x86=%d)"
                         % (rc_a, rc_x))
    run(["lipo", "-create", exe + ".arm64", exe + ".x86_64",
         "-output", exe])
    os.remove(exe + ".arm64")
    os.remove(exe + ".x86_64")

    # Info.plist + PkgInfo + icns
    with open(os.path.join(contents, "Info.plist"), "w",
              newline="\n") as f:
        f.write(INFO_PLIST % (BUNDLE_ID, VERSION, VERSION))
    with open(os.path.join(contents, "PkgInfo"), "w") as f:
        f.write("APPL????")
    arm_app = os.path.join(DIST, BUNDLE_NAME)
    icon_src = os.path.join(arm_app, "Contents", "Resources",
                            "dazzle.icns")
    if os.path.isfile(icon_src):
        shutil.copy2(icon_src, res_dir)

    # 4. vendor the stdlib dylibs that use absolute paths? PBS dylibs
    #    use @rpath/@loader_path exclusively (verified via otool) —
    #    no vendoring pass needed. BUT run the sanity sweep anyway to
    #    catch surprises, then sign everything. Globals are swapped
    #    BEFORE any check so the absolute-dep scanner sees the intel
    #    bundle, not the arm64 one.
    APP_SAVE = APP
    APP = app
    CONTENTS = contents
    MACOS_DIR = macos_dir
    RES_DIR = res_dir
    BUNDLE_CONTENTS_ORIG = BUNDLE_CONTENTS
    BUNDLE_CONTENTS = contents
    ORIG_FW_ROOT_SAVE = ORIG_FW_ROOT
    BUNDLED_FW_ROOT_SAVE = BUNDLED_FW_ROOT
    ORIG_FW_ROOT = None
    BUNDLED_FW_ROOT = os.path.join(
        "@executable_path", "..", "Resources", "Python.framework")

    try:
        # sanity check: any absolute dep that isn't /usr/lib or /System?
        check_no_absolute_deps()
        # sweep-sign every Mach-O, deepest first, entitled
        sign_identity = _find_signing_identity()
        machos = []
        for dirpath, _d, filenames in os.walk(contents):
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                if _is_mach_o(p):
                    machos.append(p)
        machos.sort(key=lambda p: p.count(os.sep), reverse=True)
        for p in machos:
            run(["codesign", "--force", "--options", "runtime",
                 "--entitlements", ENTITLEMENTS,
                 "--timestamp",
                 "--sign", sign_identity or "-", p])
        if sign_identity:
            rc = run(["codesign", "--force", "--options", "runtime",
                      "--entitlements", ENTITLEMENTS,
                      "--timestamp",
                      "-s", sign_identity, app]).returncode
        else:
            rc = run(["codesign", "--force", "--options", "runtime",
                      "--entitlements", ENTITLEMENTS, "-s", "-",
                      app]).returncode
        if rc != 0:
            raise SystemExit("intel outer seal failed (rc=%d)" % rc)

        # DMG
        dpath = os.path.join(DIST, "dazzle-macos-intel.dmg")
        if os.path.exists(dpath):
            os.remove(dpath)
        stage = os.path.join(DIST, "_dmg_stage_intel")
        if os.path.isdir(stage):
            shutil.rmtree(stage)
        os.makedirs(stage)
        shutil.copytree(app, os.path.join(stage, BUNDLE_NAME),
                        symlinks=True)
        os.symlink("/Applications", os.path.join(stage, "Applications"))
        rc = subprocess.run(
            ["hdiutil", "create", "-volname", "Dazzle", "-srcfolder",
             stage, "-ov", "-format", "UDZO", dpath],
            capture_output=True, text=True)
        if rc.returncode != 0:
            raise RuntimeError("hdiutil create failed: %s%s"
                               % (rc.stdout, rc.stderr))
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(workdir, ignore_errors=True)
        print("OK: %s (x86_64, built on %s)" % (dpath,
                                                platform.machine()))
        return dpath
    finally:
        # restore globals so a subsequent arm64 build in the same
        # process sees pristine state
        APP = APP_SAVE
        CONTENTS = os.path.join(APP, "Contents")
        MACOS_DIR = os.path.join(CONTENTS, "MacOS")
        RES_DIR = os.path.join(CONTENTS, "Resources")
        BUNDLE_CONTENTS = BUNDLE_CONTENTS_ORIG
        ORIG_FW_ROOT = ORIG_FW_ROOT_SAVE
        BUNDLED_FW_ROOT = BUNDLED_FW_ROOT_SAVE


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-only", action="store_true")
    ap.add_argument("--clean", action="store_true")
    ap.add_argument("--skip-smoke", action="store_true",
                    help="skip launch + registry assert after building")
    ap.add_argument("--reset-tcc", action="store_true",
                    help="wipe dazzle's Screen Recording TCC grants "
                         "(use when switching signing identity or "
                         "clearing stale Settings entries; wipes your "
                         "current approval too)")
    ap.add_argument("--intel", action="store_true",
                    help="assemble an x86_64 dazzle.app + DMG (arm64 "
                         "machine OK: wheels cross-downloaded via pip "
                         "--platform, Python from python-build-"
                         "standalone; nothing Intel is executed)")
    ns = ap.parse_args()
    if ns.intel:
        dpath = build_intel_dmg()
        notarize_dmg(dpath)
        print("done.")
        return
    if ns.reset_tcc:
        reset_tcc_entries()
    if ns.clean:
        clean()
    build_app()
    if not ns.skip_smoke:
        smoke_test()
    if not ns.app_only:
        dpath = make_dmg()
        notarize_dmg(dpath)
    print("done.")


if __name__ == "__main__":
    main()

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
# NOTE (distribution): the copied interpreter still resolves its dylibs/
# stdlib via the build machine's Homebrew Python framework. For zips
# distributed to other Macs, Contents/Frameworks/Python.framework must
# be vendored and PYTHONHOME pointed at it (follow-up; tracked in the
# smoke-test notes). On the build machine everything runs as-is.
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
ROOT = os.path.dirname(os.path.abspath(__file__))
VENV_PY = os.path.join(ROOT, ".venv", "bin", "python")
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
ICONSET = os.path.join(DIST, "dazzle.iconset")
ICNS = os.path.join(RES_DIR, "dazzle.icns")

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
    <key>NSHighResolutionCapable</key>   <true/>
    <key>NSPrincipalClass</key>          <string>NSApplication</string>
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
    + "/Versions/3.14").path
var env = ProcessInfo.processInfo.environment
env["PYTHONHOME"] = fwHome
env["PYTHONPATH"] = pyPath
env["PYTHONEXECUTABLE"] = interp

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
        rc = run(["swiftc", "-O", "-o", helper, swift]).returncode
        if rc != 0:
            raise SystemExit("audio helper compile failed (rc=%d)" % rc)
        # Sign the helper with the SAME stable identity as the bundle:
        # swiftc output is linker-signed ad-hoc (fresh cdhash per
        # compile), which re-keys TCC grants on every rebuild for
        # standalone (non-bundle) helper runs. Inside a signed bundle
        # the responsible-process attribution already protects us;
        # this covers the standalone case.
        ident = _find_signing_identity() or "-"
        rc = run(["codesign", "--force", "-s", ident, helper]).returncode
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
    if not os.path.isfile(ICON_PNG):
        print("note: %s not found — building without icon" % ICON_PNG)
        return False
    os.makedirs(RES_DIR, exist_ok=True)
    rc = run(["sips", "-s", "format", "icns", ICON_PNG,
              "--out", ICNS]).returncode
    if rc == 0:
        print("icon written: %s" % ICNS)
        return True
    print("note: direct sips icns conversion failed (rc=%d) — "
          "trying multi-size iconset path" % rc)
    if os.path.isdir(ICONSET):
        shutil.rmtree(ICONSET)
    os.makedirs(ICONSET)
    ok = True
    for s in (16, 32, 64, 128, 256, 512):
        out = os.path.join(ICONSET, "icon_%dx%d.png" % (s, s))
        if run(["sips", "-z", str(s), str(s), ICON_PNG,
                "--out", out]).returncode != 0:
            ok = False
            break
    if ok:
        ok = run(["iconutil", "-c", "icns", ICONSET,
                  "-o", ICNS]).returncode == 0
    shutil.rmtree(ICONSET, ignore_errors=True)
    if ok:
        print("icon written (iconset path): %s" % ICNS)
    else:
        print("note: icon generation failed — building without icon")
    return ok


# --------------------------------------------------------------------
# Bundle assembly: interpreter copy + frozen deps + entry hook
# --------------------------------------------------------------------

def _find_signing_identity():
    """First usable stable identity for codesign. Ad-hoc ("-") is
    deliberately excluded: its cdhash churns every build and TCC
    re-prompts. Returns the SHA-1 hash of the best identity found."""
    # NOTE: invoked WITHOUT -p codesigning — the policy filter
    # requires an extendedKeyUsage=codeSigning extension, which
    # Apple-rooted chains sometimes fail to match even when valid;
    # the unfiltered listing works for both cert kinds.
    out = subprocess.run(["security", "find-identity", "-v"],
                         capture_output=True, text=True).stdout or ""
    best = None
    for line in out.splitlines():
        if "CSSMERR" in line:            # invalid/untrusted identity
            continue
        # Lines look like: '  1) B385A809... "dazzle-codesign"'
        m = re.search(r"\b([0-9A-Fa-f]{40})\b\s+\"(.*)\"", line)
        if not m:
            continue
        sha1, name = m.group(1), m.group(2)
        # Apple Development/Distribution need a paid account's team;
        # self-signed certs carry no team id and are ideal here.
        if "Apple Development" in name or "Apple Distribution" in name:
            best = best or sha1
            continue
        return sha1        # any self-signed codesigning cert wins
    return best


# --------------------------------------------------------------------
# Bundle assembly
# --------------------------------------------------------------------

def build_app():
    if platform.system() != "Darwin":
        raise SystemExit("build_mac_bundle.py runs on macOS.")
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
        f.write(SWIFT_LAUNCHER)
    if shutil.which("swiftc") is None:
        raise SystemExit(
            "swiftc not found — install Command Line Tools: "
            "xcode-select --install")
    rc = run(["swiftc", "-O", "-o", exe, src]).returncode
    if rc != 0:
        raise SystemExit("launcher compile failed (rc=%d)" % rc)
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
    # final ad-hoc signature seals the RELOCATABLE binary
    rc_cs = run(["codesign", "--force", "--deep", "--sign", "-", exe_bin]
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

    # 5. Sign. Prefer a STABLE code-signing identity (self-signed
    #    cert in the keychain — see MACPYTHONAPP.md "Stable signing");
    #    ad-hoc fallback changes cdhash every build, forcing a TCC
    #    Screen Recording re-approval per rebuild.
    sign_identity = _find_signing_identity()
    if sign_identity:
        print("signing with stable identity: %s" % sign_identity)
        rc = run(["codesign", "--force", "--deep", "-s", sign_identity,
                  APP]).returncode
    else:
        print("no stable codesigning identity found — ad-hoc signing "
              "(TCC Screen Recording will need re-approval after every "
              "rebuild; create a self-signed cert to fix, see "
              "MACPYTHONAPP.md)")
        rc = run(["codesign", "--force", "--deep", "-s", "-",
                  APP]).returncode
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
        rc = run(["codesign", "--force", "--deep",
                  "-s", _find_signing_identity() or "-", APP])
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
    """
    dpath = os.path.join(DIST, "dazzle-macos.dmg")
    if os.path.exists(dpath):
        os.remove(dpath)
    rc = subprocess.run(
        ["hdiutil", "create", "-volname", "Dazzle", "-srcfolder", APP,
         "-ov", "-format", "UDZO", dpath],
        capture_output=True, text=True)
    if rc.returncode != 0:
        raise RuntimeError("hdiutil create failed: %s%s"
                           % (rc.stdout, rc.stderr))
    print("OK: %s" % dpath)
    return dpath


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
    ns = ap.parse_args()
    if ns.reset_tcc:
        reset_tcc_entries()
    if ns.clean:
        clean()
    build_app()
    if not ns.skip_smoke:
        smoke_test()
    if not ns.app_only:
        make_dmg()
    print("done.")


if __name__ == "__main__":
    main()

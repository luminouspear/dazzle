# MACPYTHONAPP.md — how dazzle became a "real" macOS app

How we got from "python main.py shows a bouncing Python rocket and two
dock icons with no working menu" to "dazzle.app launches with one dock
icon, a proper app identity, and a working menu bar". Read this before
touching `build_mac_bundle.py`, `main.py`, `dazzle/app.py` (macOS
blocks), or anything that changes how the app is launched.

## Final architecture (what works)

```
dazzle.app/
  Contents/Info.plist           CFBundleIdentifier=net.dazzle.visualizer
                                CFBundleExecutable=dazzle
  Contents/MacOS/dazzle         COMPILED Swift stub (SWIFT_LAUNCHER in
                                build_mac_bundle.py) — this binary IS
                                the bundle identity
  Contents/MacOS/dazzle-bin     copy of the framework GUI binary
                                (Python.app/.../MacOS/Python) — exec'd
  Contents/Resources/Python.framework/   mini-framework (libpython +
                                stdlib), PYTHONHOME target
  Contents/Resources/site-packages/      frozen .venv deps
  Contents/Resources/payload/   dazzle/ package + main.py (+ Swift
                                audio helper source)
```

Flow: LaunchServices launches the compiled stub → stub computes its own
bundle path (no reliance on argv[0] or LSEnvironment), sets
`PYTHONHOME`/`PYTHONPATH`/`PYTHONEXECUTABLE` itself, and `execve`s
`dazzle-bin` on `payload/main.py`. **exec (not fork)** keeps one
process: the executing image lives inside the bundle, so the Dock icon
and app identity bind to dazzle.app — no shell, no python identity in
the launch chain.

Build: `python3 build_mac_bundle.py` (+ `--clean`, `--app-only`,
`--skip-smoke`). Build into a `.staging` dir and rename to `.app` LAST:
macOS App Management TCC denies writes into `*.app` paths from a
terminal, but a rename is permitted.

## The identity problem, stated precisely

macOS gives a Dock tile + menu-bar name to the process that opens a
window, identified by (in order of precedence) the bundle the process
was launched from, then the executing binary's embedded `__info_plist`,
then the process name. Our chain historically failed because:

1. **Homebrew/CLT framework python carries an embedded `__info_plist`**
   saying `CFBundleName: Python`, bundle id `org.python.python`, and an
   embedded path to `.../Python.app/Contents/MacOS/Python`. Any process
   whose executing image is (or execs through) that binary claims
   "Python" as its identity → rocket icon, "Python" menu bar.
2. **The venv `python` stub re-execs** the framework's `Python.app`
   binary — so even "run venv python inside our bundle" didn't help;
   the executing image still ended up in Python.app.
3. **Calling `NSApplication.sharedApplication()` from python**
   registers the python process as its OWN GUI app → a SECOND dock
   icon next to the bundle icon.

## What fixed each piece (do these, only these)

* **Compiled Swift stub as `CFBundleExecutable`** (the "option B"
  launcher, SWIFT_LAUNCHER in build_mac_bundle.py). A real binary —
  robust where a shell script as bundle executable is flaky
  (Gatekeeper/codesign on other Macs). Sets the environment itself:
  LaunchServices proved UNRELIABLE at delivering `LSEnvironment`
  (app launched as an idle REPL and exited instantly — this was the
  failure that killed the LSEnvironment approach for good).
* **`dazzle-bin` is a copy of the framework GUI binary** (resolved via
  `os.path.realpath(.venv/bin/python)` up to `Python.framework`),
  plus a vendored mini-framework (`Resources/Python.framework/Versions/
  X.Y/` with libpython + stdlib) because the framework binary resolves
  libpython via `@loader_path` and the stdlib via `PYTHONHOME`.
  With the executing image inside OUR bundle, the bundle identity wins.
* **Interpreter environment set by the stub, not by LaunchServices**:
  `PYTHONHOME=<bundle>/Resources/Python.framework/Versions/3.14`,
  `PYTHONPATH=site-packages:payload`. Do NOT use `-E` on the
  interpreter: it strips `PYTHON*` variables including `PYTHONPATH`
  (this produced "numpy missing" from a fully-populated site-packages).
* **Ad-hoc sign AFTER the rename** (`codesign --force --deep -s -`).
  TCC consequence: every rebuild changes the cdhash → Screen Recording
  re-approval needed after updates (see MACAUDIO.md). Stable signing
  (self-signed cert) is the known cure if re-prompts become a problem.

## In-process behaviors that matter

* **Single-process guarantee on macOS**: the audio capture pipeline is
  a THREAD (`dazzle/audio.py` `_thread_mode`), not a child process —
  so no python child can ever register a second dock tile. `_spawn_worker`
  enforces it; do not reintroduce mp.Process on darwin.
* **No `NSApplication` from `main.py` in bundle runs** (the old fix
  iteration): today the Cocoa lifecycle is owned by app.py's event
  plumbing — `CocoaPlatformEventLoop.start()` is attached to the manual
  pump (`finishLaunching` + activate) WITHOUT it, NSApplication is not
  "running": menu clicks and Dock-terminate are queued but never
  dispatched (verified empirically: click reached the menu, nothing
  fired, process survived). Keep that attach; the manual pump
  (`win.dispatch_events()` + `pyglet.clock.tick()`) is by design.
* Window title/app name: `APP_TITLE = "dazzle"` (dazzle/windowing.py);
  pyglet's cocoa app menu takes the process name, which — with the
  executing image inside the bundle — is `dazzle`, so no menu-bar
  patching was needed beyond that.
* Stub logging goes to `/tmp/dazzle-launch.log`; missing interpreter or
  payload → stderr + exit 1.

## Things tried and definitively rejected (do not retry)

* **`LSEnvironment` in Info.plist to set PYTHONPATH/PYTHONHOME** —
  LaunchServices does not reliably deliver it (idle-REPL launch).
* **Shell script as `Contents/MacOS/dazzle`** — works on the build
  machine but flaky under Gatekeeper/codesign on other Macs; replaced
  by the compiled stub.
* **`exec` of the venv python stub** — the stub re-execs the
  framework's `Python.app` binary, dragging `org.python.python`
  identity back in. Always exec the resolved framework GUI binary.
* **Setting the icon via `NSApplication.setApplicationIconImage_` from
  python** — registers a second dock app. In-bundle runs must not touch
  `NSApplication.sharedApplication()` for icon purposes.
* **Patching the framework binary's `__info_plist` bytes in place**
  ("Python"→"dazzle" fits the same length) — considered, not needed:
  moving the executing image into the bundle was sufficient and
  doesn't rely on binary surgery. If identity regressions return, the
  patch is a known last resort.
* **`sitecustomize`-based entry hook** — removed; main.py runs
  directly, no child-discriminator logic needed.
* **Writing into `*.app` bundles from a terminal during build** —
  blocked by App Management TCC; stage-and-rename is the pattern.

## Verification checklist (run after any launch-chain change)

1. `python3 build_mac_bundle.py` (uses staging + rename + ad-hoc sign).
2. `open dist/dazzle.app` (NOT `python3 main.py` — that's terminal
   identity, grant lands on Terminal, second-icon risk returns).
3. Exactly ONE dock icon, labelled dazzle; no rocket at any point
   (startup, scene changes, worker respawns).
4. Menu bar shows "dazzle"; menu clicks actually fire (Cocoa event
   loop attach intact).
5. `pgrep -fl payload/main.py` empty after quitting from the Dock.
6. Audio capture works end-to-end (see MACAUDIO.md) and the TCC
   prompt, if any, names dazzle.app.

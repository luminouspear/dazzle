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

## OPEN PROBLEM: Dock right-click Quit does not work (paused 2026-12-05)

State at pause: **menu-bar Quit works end-to-end** (verified via
System Events click: process exits, "Settings saved." in log). Audio,
signing, TCC stickiness, permissions — all good. Only the Dock-quit /
external Apple Event quit path fails.

### Symptom

`osascript -e 'tell application id "net.dazzle.visualizer" to quit'`
hangs (-1712 timeout, 10-60 s), app keeps running. Dock right-click →
Quit does nothing. Same from `open`-launched and direct-executed
runs. SIGTERM kills the process in ~1 s with NO shutdown output
(even pyglet's own `term_received` handler, which should call
`NSApp.terminate_()`, produces nothing) — effective disposition at
signal time is DEFAULT, meaning our handler AND pyglet's are both
gone/reset by signal delivery.

### Verified-good components (proven, not suspect)

* Common-modes CFRunLoop poll IS running (`[pump] CFRunLoop
  common-modes poll active (first rc=1)` in the app log every run).
* Menu-item quit (selector `quitDazzle:` on retained
  `_DazzleMenuTarget`) → `_quit_requested` → pump exits → clean
  shutdown. Works.
* Selector naming: cocoapy `@method` converts trailing underscore →
  colon; items must use colon-full names. Fixed and verified.
* Stock pyglet app (`pyglet.app.run()`) ACCEPTS the same osascript
  quit AE instantly — AE delivery to pyglet apps works generally.

### Bisect results (each tested against the real AE quit path)

| Variant | Result |
|---|---|
| pgpump: manual pump + `CocoaPlatformEventLoop.step(0.0)` + NSRunLoop default-mode poll | **FAILS** — default-mode poll does not service quit AEs |
| pgpump2: same but `CFRunLoopRunInMode(kCFRunLoopCommonModes, 0.005, True)` | **EXITS on AE quit** — common-modes pumping is the correct technique |
| pgpump3: pgpump2 + continuous GL window | **EXITS** — GL rendering not the blocker |
| pgbisect: pgpump2 + dazzle's custom NSAppleEventManager `'quit'` handler | **FAILS** — custom AE handler registration CONSUMES the quit AE under manual pumping; handler body never dispatched; no reply; default terminate path also skipped |
| pgbisect2: pgpump2 + `applicationShouldTerminate:` hook only (menu-click quit) | EXITED via menu click; NOT re-tested via raw AE (gap — see below) |
| dazzle with custom AE handler removed + common-modes pump | **STILL FAILS** (-1712) |
| dazzle with custom AE handler removed + term-hook disabled | **STILL FAILS** |
| dazzle with custom menubar disabled entirely | **STILL FAILS** |

### The unsolved gap

pgpump2/3 (minimal harness) quits fine via AE; dazzle (same pump
technique, no custom AE handler) does not. Remaining structural
deltas between them, untested individually via the raw AE path:

1. **`applicationShouldTerminate:` runtime patch on `_AppDelegate`**
   — tested only via menu-click quit, never via raw `osascript quit`.
   RE-TEST FIRST: pgpump4 attempted this but had an API bug
   (`runtime.get_selector` doesn't exist — use
   `pyglet.libs.darwin.cocoapy.get_selector`); the variant crashed at
   import, result void. Note the hook uses CFUNCTYPE returning
   c_uint; NSTerminateReply is NSUInteger ('L' encoding — already
   fixed from 'I').
2. **pgpump2/3 ran with pyglet's own `app.run()`-absent but ALSO
   without `dazzle.app`'s LS identity** (targeted as
   `org.python.python`). Verify AE quit against a bundle-identitied
   minimal app (e.g. build a minimal .app with build_mac_bundle
   machinery minus payload, or re-register pgpump2 under
   net.dazzle.visualizer).
3. **dazzle's pump position**: CFRunLoop poll runs AFTER
   `win.dispatch_events() + clock.tick() + _cocoa_loop.step(0.0)`
   inside a pacer-controlled 60 fps loop; pgpump2 ran it in a tight
   `time.sleep(0.001)` loop. If pacer pacing delays the pump
   >10 s cumulative... unlikely but measurable via the `[pump]` diag
   line timestamps.
4. **`dazzle-bin` launcher exec chain**: pgpump ran as the framework
   python directly; dazzle runs `dazzle-bin` (relocated interpreter
   copy) exec'd from `dazzle`. `finishLaunching`/AE port registration
   might differ in this context (ApplePersistenceIgnoreState line
   appears — AppKit IS initialized).

### Diagnostic assets ready to reuse

* `tools/diagnostics/quit-diag.sh` — end-to-end verdict: launches
  app, SIGTERMs it, greps for `SIGTERM received` / `Settings saved` /
  `quit Apple Event received`. Clean-shutdown = both counts > 0.
* `tools/diagnostics/sigtrace.sh` — in-app sampler (needs
  `DAZZLE_DIAG_SIG=1` env) printing `signal.getsignal(SIGTERM)`
  identity at t+2/4/6/8 s. Proved pyglet's `term_received` OWNS
  SIGTERM by t+2 s (our earlier handler is overwritten — expected);
  note pyglet's handler exists but still dies silently, which is the
  weird part pointing back at terminate-chain misfunction.
* Env toggles still in `macos_menu.py`: `DAZZLE_DISABLE_AE_HANDLER`
  (currently moot — handler block deleted), `DAZZLE_DISABLE_TERM_HOOK`,
  `DAZZLE_DISABLE_CUSTOM_MENU`.
* Handler block for the custom AE handler is preserved verbatim in
  git history (2026-12-05, `macos_menu.py` "quit Apple Event
  interception") if a hybrid approach is ever warranted.

### Recommended resume sequence

1. Fix pgpump4's import bug; rerun. If hook breaks AE quit in the
   minimal harness → replace hook approach (e.g. override
   `applicationWillTerminate_` in pyglet's delegate subclass in
   `pyglet/app/cocoa.py` upstream, or swizzle).
2. If hook is innocent in isolation → binary-search dazzle-specific
   subsystems (audio thread? now-playing GSMTC? GL pacer?) by
   disabling each via env var, one per build, testing `osascript
   quit` each time. `quit-diag.sh` gives the verdict per run.
3. Consider the pragmatic fallback if the AppKit path proves
   unfixable: keep the AE timeout but make the Dock experience work
   by shipping a tiny embedded `lsappinfo`/AppleScript helper — NOT
   tried yet, last resort.
4. SIGTERM silent-death mystery (both handlers bypassed) deserves a
   look with `dtruss`/`sample` on a SIGTERMed process — maybe the
   stub's execve leaves signals unmasked-but-unhandled in a state
   CPython can't service.

### Related fixes that DID land during this hunt (keep)

* `app.py`: common-modes `CFRunLoopRunInMode` poll each frame (rc
  logged once as `[pump]` line) — correct technique, verified active.
* `app.py`: SIGTERM → `_quit_requested` handler (overwritten by
  pyglet's, harmless; revisit if pyglet's ever fires).
* `macos_menu.py`: `'L@:@'` encoding for the terminate hook (was
  `'I@:@'` — wrong ABI size).
* `macos_menu.py`: selector naming colon-convention enforced
  everywhere (was the greyed-Quit menu bug — separate, fixed).
* `tools/diagnostics/quit-diag.sh`, `sigtrace.sh` committed.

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

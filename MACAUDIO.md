# MACAUDIO.md — how macOS system-audio capture was made to work

Everything below was learned the hard way between 2026-12-02 and
2026-12-04. Read this before touching `dazzle/audio-macos.swift`,
`dazzle/audio.py` (macOS paths), or `install.sh`, so we never spend a
day rediscovering it.

## Final architecture (what works)

```
dazzle python (worker thread, in-process)
  └─ spawns: dazzle/native/bin/dazzle_audio   (Swift, SCK helper)
       writes raw PCM (int16 LE, stereo, 48 kHz) to stdout
  └─ python pumps the pipe — same wire format as parec/pw-record on
     Linux, so one pipeline serves both platforms
```

* Helper contract: exit 0 clean shutdown, 2 = TCC Screen Recording
  missing, 3 = macOS too old, 4 = stream setup failure.
* Rebuild path: `install.sh` (or `ensure_mac_helper_built()` at
  runtime, hash-gated against `dazzle_audio.sha256`).

## The two bugs that cost the most (both fixed 2026-12-04)

### 1. Missing audio output registration — THE root cause of "no capture"

`SCStreamConfiguration.capturesAudio = true` only ENABLES SCK's audio
tap. You must ALSO register an audio output on the stream:

```swift
try await stream.addStreamOutput(delegate, type: .screen,
    sampleHandlerQueue: queue)   // video
try await stream.addStreamOutput(delegate, type: .audio,
    sampleHandlerQueue: queue)   // REQUIRED, separate subscription
```

Symptom without it: video buffers flow (hundreds per 10 s), audio
buffers = 0, no error, in EVERY configuration (display-wide,
window-filtered, forced format, negotiated format). Zero audio with
valid video ALWAYS meant this — permission, device routing, and macOS
version were all red herrings we chased for hours.

### 2. Nested-Task setup structure silently killed audio delivery

Even with the registration above, audio trickled to ~2 buffers per run
when stream setup ran inside a `Task {}` whose completion spawned
ANOTHER `Task` (the old permission-probe-then-setup chain), with
`SCStream` constructed via `DispatchQueue.main.sync` from a background
thread. Screen video kept flowing fine, which made it look like an
audio-specific failure.

Fix: `run()` in audio-macos.swift is now strictly LINEAR:
1. `Thread.sleep(2)` (TCC prompt must draw over dazzle's window)
2. ONE `SCShareableContent` probe awaited by pumping the run loop
   (never block the main thread on a bare semaphore — SCK/TCC deliver
   via the main queue; blocking it hangs the probe forever)
3. ONE more content query for the display filter
4. `SCStream` constructed ON THE MAIN THREAD
5. both `addStreamOutput` registrations, then `startCapture`
6. park by pumping `RunLoop.main.run(mode:.default, before:)` in a
   loop — NOT `dispatchMain()` (see below)

Result: ~500 audio buffers / 10 s, continuous. Verified with
`tools/diagnostics/minimal-audio-helper.swift`, which reproduces the
working flow in isolation — use it as the reference when debugging.

## Definitive things that DON'T work (do not retry)

* **`dispatchMain()` as the park loop** — SCK audio delivery starved
  (~2 buffers/run); GCD timers also never fired inside the
  SCK-serving process (verified with a minimal repro that DID fire in
  a plain program). Pump `RunLoop.main` instead.
* **Constructing `SCStream` off the main thread** — with display
  filters it "works" but the audio tap never delivers; with
  window-based filters it aborts outright in `CGS_REQUIRE_INIT`.
* **1x1 pixel capture surfaces** — startCapture fails with
  CoreGraphicsErrorDomain 1003 "The stream is nil". Use ≥ 160x120
  (160x120 verified fine; video payload is simply discarded).
* **Window-based filters (`SCContentFilter(desktopIndependentWindow:)`)
  for audio** — in our tests zero video AND zero audio buffers
  arrived. Not pursued further; display filters + audio registration
  work.
* **Chasing SoundSource/Rogue Amoeba/arkaudiod or virtual devices as
  the cause of silent capture** — this machine HAS a heavily modified
  audio stack (SoundSource, AudioSwitcher MultiOutput, Jump Desktop
  virtual devices as default output at one point, Hue Sync, Zoom). We
  quit SoundSource and switched the default output to built-in
  speakers during debugging; capture STILL delivered zero audio until
  the registration bug was fixed. Device routing was never the cause.
  (Diagnosis tool: `tools/diagnostics/list-audio-sources.swift
  --json` enumerates processes with audio running via CoreAudio
  process objects, macOS 14.4+. Useful sanity check, but it cannot
  make SCK deliver.)

## TCC / permission behavior (verified)

* ScreenCaptureKit audio triggers the **Screen Recording** prompt.
  Until granted, the shareable-content query throws; the helper exits
  2 and audio.py backs off politely.
* Grants attach to the **requesting bundle's code signature (cdhash)**.
  Ad-hoc rebuilds change the cdhash → re-prompt after every rebuild.
  audio.py's one-probe-then-backoff keeps this to one prompt.
* NEVER probe in a loop: each `SCShareableContent` call can raise a
  fresh prompt (the "prompt storm": ~18 dialogs per spawn, 2026-12-04).
  Probe once, exit 2, let Python own the retry cadence.
* **Smoke tests must not run the helper.** install.sh now does a
  compile-only artifact check; build_mac_bundle.py's smoke test runs
  the app with `DAZZLE_NO_AUDIO=1` (see audio.py: disables the whole
  capture pipeline incl. the stall-guard respawner).
* Standalone runs of the bare helper (terminal/install script) get
  their prompts attributed to the launching app (Terminal), producing
  confusing Settings rows. Only the .app should ever launch the helper.
* Reset stale entries with
  `tccutil reset ScreenCapture net.dazzle.visualizer`.
  Direct TCC.db reads/deletes need Full Disk Access (SIP-protected);
  deleting rows for dead apps via the Settings UI hover-“−” is the
  no-FDA path.

## Wire format & conversion details

* SCK delivers 32-bit float (flags 0x29 on this build), ch=2,
  48 kHz when requested — convert to int16 LE stereo on stdout.
* This macOS build (26.6.2) sometimes tags audio buffers `.screen`;
  the delegate classifies by `formatDescription.mediaType` (audio vs
  video), NOT by the output tag. Drop non-audio-ASBD buffers early —
  running 60 fps video through the float conversion starves delivery.
* EPIPE guard: writing to stdout after the parent dies must `exit(0)`
  immediately — otherwise orphaned helpers linger (seen in the wild).

## Diagnostics toolbox (tools/diagnostics/, all verified working)

| Tool | Use |
|---|---|
| `list-audio-sources.swift` | Who is playing audio right now (CoreAudio process objects; `--json` for machines). Needs macOS 14.4+. |
| `minimal-audio-helper.swift` | Reference SCK flow that provably streams ~500 buffers/10 s. Start here when helper audio misbehaves. |
| `diag-audio.swift` | Multi-config trial harness (display filters, format negotiation), verbose buffer counts. |
| `diag-audio-window.swift` | Window-filter experiment (currently a dead end, kept for the record). |
| `default-out.swift` | Print the current default system OUTPUT device name/rate/id. |

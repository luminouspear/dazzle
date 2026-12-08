# dazzle

A music visualizer for Windows, macOS, and Linux, inspired by the classic Winamp-era visualizers. Forever free, open source, no gimmicks, no telemetry, no data mining.

dazzle listens to whatever is currently playing on your machine via audio loopback and renders a set of fully customizable, GPU-accelerated visualizations in sync with the music.

![dazzle](docs/screenshot.png)

## Features

- **Over 30 built-in visualizations** — a synthwave drive, an oscilloscope sound wave, tunnels, a hypertube and a black hole, plasma fields (swirl, warp, tide), comets and nebula ribbons, a fractal flight, pipe dreams, starfields, an aurora, a laser rave, a vortex storm, etch-a-sketch, the matrix, digital fire, the storm, color bars, dots, parametric beats, the signature Dazzle effect, kaleidoscope, big brother, and more
- **Real-time audio reactivity** — captures system loopback audio, splits it into five frequency groups (sub/bass → treble), and drives every scene from smoothed band levels, RMS, and beat detection; running-average normalization keeps scenes lively at any volume
- **Customizable** — Use `Q W E R T Y` to select six per-scene option slots (each scene decides what they mean: look, density, arm count, sun intensity, hue-shift…); arrows adjust and cycle; fine-tunable slots accept continuous values; selections persist per scene
- **Full-frame post-filters** — a global filter chain (cycled with `F`/`D`, cleared with `S`) applied over any scene, with the rendered frame kept out of feedback history so feedback scenes stay clean
- **Config presets & favorites** — ten numbered save/load slots per visualization (long-press to save), `-`/`+` ring through saved configs, plus global favorites (`Alt`+`-`/`+`) and a one-key random config roll
- **Auto-randomizer** — a music-reactive DJ mode: it hops to new scenes or re-rolls configs on surges, onsets, and silence, and any manual tweak takes over instantly
- **Per-visualization customization** — every visualization is a small JSON file with speed/hue/complexity/glow parameters, plus a parts system (cores, rings, spirals, streaks, plasma, sparks, petals, shells) and warp/kaleidoscope transforms for layered compositions
- **Built-in editor panel** — opens on `TAB`; edits write straight to the vis JSON, with hot reload of user-created JSONs the moment you save them; can create new visualizations from a template
- **Keybind editor** — remap almost every action in a Setup tab (digits `1`–`0` stay reserved for the ten preset slots); bindings persist in `settings.json`
- **Desktop clock support** — Customizable clock feature, runs with your ttf/otf fonts as well.
- **Screenshots** — capture the current frame to an image file
- **Multiple Power Profiles** — Low/Medium/High settings to tune your experience
- **Zero-telemetry, local-only** — everything runs on your machine
- **Flash-safe by design** — brightness ceilings and capped beat responses across all scenes, so nothing strobes toward white.

⚠️ Note that while all attempts have been made to make the reactions in the application safe, if you have epilepsy or are sensitive to flashes or sudden changes in light, please do not use dazzle.

## Requirements

- Python 3.10–3.14 if self-installing (not needed for a downloaded release). **Do not use Python 3.15+** — some dependencies have no wheels for it yet, and the new Python install manager (`py`) defaults to the newest release, which will fail the dependency install. Create the venv with an explicit version: `py -3.14 -m venv .venv`.
- A GPU with OpenGL 3.3 support
- **Windows** — full experience: system loopback capture and now-playing metadata via Windows APIs
- **macOS 13+** — full system-audio capture via ScreenCaptureKit (compiled on your machine by the install script; auto-rebuilt at startup only when its source changes).
- **Linux** — full system-audio capture via PulseAudio/PipeWire monitor devices (built into the desktop audio stack, nothing extra to install on most distros)

All platforms render identically; only the audio-capture backend differs per OS.

## Download

Prebuilt releases are on the [GitHub Releases page](https://github.com/luminouspear/dazzle/releases) — no Python needed:

- **Windows** — two options: `dazzle-setup.exe` (installs to your user folder, adds Start Menu/desktop shortcuts; per-user, no admin) or the `.zip` (portable, unzip and run `dazzle.exe`).
- **macOS** — `dazzle-vX.Y.Z-macos.dmg`: open the DMG and drag `dazzle.app` to Applications. See the first-launch note below about allowing the app.
- **Linux** — `dazzle-vX.Y.Z-x86_64.AppImage`: `chmod +x` it and run. No install, works on any recent distro.

The AppImage, Windows zip/installer, and macOS zip all bundle Python — nothing to install beforehand.

Prefer to run from source? The per-platform instructions below set up a Python environment on your machine (on macOS this also compiles the audio helper locally — the release binary ships it precompiled; on Linux nothing extra is compiled — capture uses PulseAudio/PipeWire directly).

## Installation

### Windows (release)

Download and run `dazzle-setup.exe` from the Releases page — it installs per-user to `%LOCALAPPDATA%\Programs\dazzle` (no admin prompt) and creates Start Menu and optional desktop shortcuts. Uninstall any time via Windows Settings → Apps.

The installer's uninstall does **not** keep your saved visualizations or settings: they live next to the app (`settings.json`, `visualizations/`, `screenshots/`, `exported_settings/`). Copy them out first if you plan to reinstall. Upgrades keep everything — only a full uninstall removes them.

Portable alternative: grab the `.zip` from Releases, unzip anywhere, run `dazzle.exe`. Delete the folder to remove it. Same file layout — your settings/visualizations/screenshots live beside the exe.

### Windows (from source)

Requires Python 3.10–3.14 (see the Requirements note above — avoid 3.15+). The one-step path:

```bat
git clone https://github.com/luminouspear/dazzle.git
cd dazzle
install.bat
run.bat
```

`install.bat` finds the newest supported Python on your machine (3.13 down to 3.10 — it prefers an explicit `py -3.13` and refuses unsupported interpreters), creates `.venv`, and installs the dependencies; `run.bat` starts dazzle. Re-run `install.bat` after pulling updates if requirements.txt changed.

Manual equivalent (if you'd rather do it by hand):

```bat
git clone https://github.com/luminouspear/dazzle.git
cd dazzle
py -3.14 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

### macOS (release)

Grab `dazzle-vX.Y.Z-macos.dmg` from the Releases page — no Python, no command-line tools, no install script needed.

1. Unzip it.
2. Drag `dazzle.app` to `/Applications` (or anywhere you like).
3. **First launch — allow the app:** because dazzle isn't notarized (no paid Apple developer account), macOS will block it the first time. Double-click, get told it "cannot be verified", then open **System Settings → Privacy & Security** and click **Open Anyway** next to dazzle, then **Open** in the follow-up dialog. This is a one-time approval per app version. (Terminal alternative: `xattr -cr /Applications/dazzle.app` before first launch.)
4. **First launch — screen recording permission:** macOS will also ask for Screen Recording; approve under _System Settings → Privacy & Security → Screen Recording_, then restart dazzle. Details in the from-source section below.

**Plugins on macOS:** the example plugins are bundled inside the app, but the `.app` bundle itself is read-only (adding files inside it breaks macOS's code signature). To add your own plugins on macOS, put `.py` files in:

```
~/Library/Application Support/dazzle/user_plugins/
```

That folder is created automatically on first launch; anything in it is loaded after the bundled examples, with the same rules (absolute imports, see the Plugins section).

### macOS

Requires Xcode command-line tools (free from Apple — no paid developer account needed; the installer offers them automatically if missing) and Python 3.10+. If the helper build fails for any reason (e.g. no Swift toolchain), dazzle still runs and falls back to microphone input (startup prints a clear `SYSTEM AUDIO: OFF` banner when this happens).

**Important — clone, don't download a zip.** The audio helper is compiled on your machine; macOS attaches a quarantine marker to anything extracted from a downloaded zip and may block the compiled helper. `install.sh` detects this and clears the marker automatically, but the reliable path is cloning with git:

```bash
git clone https://github.com/luminouspear/dazzle.git
cd dazzle
chmod +x install.sh 
./install.sh        # creates .venv, installs deps, compiles the audio helper
chmod +x run.sh
./run.sh            # starts dazzle
```

**About the Command Line Tools step:** if no Swift compiler is present, `install.sh` offers to install Apple's Command Line Tools (~1 GB download, one time; sudo may ask for your password). After you confirm, a macOS dialog appears — click **Install** and accept the license (choose Command Line Tools, not full Xcode, if offered both). The script waits up to **5 minutes** and reports progress while waiting. If the install takes longer than that, let it finish, then re-run `./install.sh` — everything already completed is kept.

**First-run permission (important):** macOS is special. 🙃 It will ask to approve **Screen Recording** for dazzle under _System Settings → Privacy & Security → Screen Recording_. This is Apple's only sanctioned route to capturing system audio — until you approve, dazzle will not hear your music. After approving, **restart dazzle** (the grant applies on next launch). Nothing is captured before you approve, and dazzle never records video. The installer's smoke test recognizes "permission not granted yet" as an expected outcome, not an error.

**Rebuilds & the permission.** The helper binary is compiled **unsigned** on purpose: macOS ties the Screen Recording grant to a signature's cdhash, so unsigned builds at the same path keep the grant intact across rebuilds. dazzle auto-rebuilds the helper at startup whenever `audio-macos.swift` has changed since the last build (hash-checked — normal launches pay no compile time). If you ever need to force a rebuild by hand, run `./refresh-mac-audio.sh`. After any rebuild, if macOS shows the Screen Recording prompt again, approve it and restart dazzle.

Because the app isn't notarized (no paid Apple developer account), macOS may show an _"Apple could not verify…"_ dialog on first open of the audio helper. Right-click → **Open** once (or run `xattr -cr` on the helper) to allow it. This prompt happens at most once per compiled helper.

### Linux (release)

Grab `dazzle-vX.Y.Z-x86_64.AppImage` from the Releases page — no Python, nothing to install:

```bash
chmod +x dazzle-vX.Y.Z-x86_64.AppImage
./dazzle-vX.Y.Z-x86_64.AppImage
```

Runs on any distro with glibc from ~2021 onward (Debian 11+, Ubuntu 20.04+, Fedora 34+, Arch, etc.). Audio capture uses your desktop's PulseAudio/PipeWire monitor, as described in Requirements.

Notes:
- Some file managers can run it by double-click right away; if yours refuses, the `chmod +x` above is the fix.
- No menu entry is created — the AppImage is standalone. If you'd like one, AppImageLauncher (widely packaged) integrates AppImages into the app menu automatically.
- Uninstall = delete the file.

### Linux (from source)

Requires Python 3.10+; audio capture uses `pw-record` (PipeWire) or `parec` (PulseAudio), present on virtually every desktop distro:

```bash
git clone https://github.com/luminouspear/dazzle.git
cd dazzle
chmod +x install.sh 
./install.sh
chmod +x run.sh 
./run.sh
```

If neither `pw-record` nor `parec` exists: `sudo apt install pipewire-utils` (or `pulseaudio-utils` on older setups).

## Dependencies & reproducibility

Installers prefer `requirements.lock.txt` — a fully pinned, transitive-resolved snapshot (generated with [pip-tools](https://github.com/jazzband/pip-tools)) — so every machine installs the same package versions. To change dependencies:

1. Edit `requirements.in` (the human-readable list).
2. Regenerate the lock: `.venv\Scripts\pip-compile requirements.in -o requirements.lock.txt` (POSIX: `.venv/bin/pip-compile ...`).
3. Test, commit both files.

Installers fall back to loose `requirements.txt` when the lock is absent.

## Plugins

dazzle supports drop-in scene plugins — single `.py` files that add new visualizations without touching the source:

- **From source**: put them in `user_plugins/` in the repository root.
- **Windows release**: put them in `user_plugins/` next to `dazzle.exe` (the folder is included in the zip with a few example plugins).
- **macOS release (.app)**: the bundled examples are inside the app, but the bundle is read-only — put your own `.py` files in `~/Library/Application Support/dazzle/user_plugins/` (created automatically on first launch).
- **AppImage / Linux packages**: the bundled examples are included; user-added plugins go next to `AppRun` (extract the AppImage first) or in `/opt/dazzle/user_plugins/` for the Arch package.

Each plugin registers every `Scene` subclass it defines, and a visualization entry is auto-created for it, appearing in the list after the built-ins. Plugins must use absolute imports (`from dazzle.scenes.base import ...`) — relative imports aren't supported. Broken plugins are reported on the console at startup and skipped; they can't stop dazzle from running.

## Usage & controls

Almost every binding below can be remapped in the Setup tab (persistent in `settings.json`). Digits `1`–`0` are always reserved for preset slots. Defaults shown.

### Navigation & playback

| Key                     | Action                                       |
| ----------------------- | -------------------------------------------- |
| `N`                     | Next visualization (`B` [back] for previous) |
| `1`–`9`, `0`            | Load visualization by number                 |
| `L`                     | Visualization list (UP/DOWN + ENTER)         |
| `F11` (or double-click) | Fullscreen (the monitor the window is on)    |
| `H`                     | Hide/show HUD                                |
| `SPACE`                 | Clear the canvas (feedback scenes)           |

### QWERTY mode system

| Key                | Action                                                      |
| ------------------ | ----------------------------------------------------------- |
| `Q W E R T Y`      | Select option slot 1–6 (per-scene meaning shown in the HUD) |
| `Shift`+letter     | Cycle the slot backwards                                    |
| `Q` (scene mode)   | Changes scene mode/tone/major viewing options               |
| `W` (scene color)  | Recolor: cycle palette family with a fresh random pick      |
| `E` (background)   | Generally cycles background choices                         |
| `R` (response)     | Tunes responsiveness to audio                               |
| `T` (option 1)     | Sets per-scene parameters                                   |
| `Y` (option 2)     | Sets per-scene parameters                                   |

### Config & presets

| Key                                          | Action                                                                       |
| -------------------------------------------- | ---------------------------------------------------------------------------- |
| `` ` ``                                      | Random config for the current scene (random preset per slot + random filter) |
| `Shift`+`` ` ``                              | Random **new scene** + fully random config + random filter                   |
| `Ctrl`+`` ` ``                               | Random **new scene** + fully random config, filter forced to NONE            |
| `-` / `+`                                    | Previous / next saved config for this scene (ring)                           |
| `Alt`+`-` / `Alt`+`+`                        | Previous / next global favorite                                              |
| `1`–`9`, `0` (tap)                           | Load that config slot (empty slot loads scene defaults)                      |
| Digit held ≥ 0.5 s (or `Shift`/`Ctrl`+digit) | Save current QWERTY config + filter to that slot                             |

Slot selections persist per scene across launches (`mode_config` in `settings.json`).

### Filters & auto-randomizer

| Key         | Action                                                                                             |
| ----------- | -------------------------------------------------------------------------------------------------- |
| `F` / `D`   | Cycle the global full-frame filter forward / back                                                  |
| `S`         | Clear the filter (back to NONE)                                                                    |
| `A`         | Auto-randomizer: variation cycling (re-roll configs in the current scene); press again to turn OFF |
| `Shift`+`A` | Auto-randomizer: new-scene hopping (jump to random scenes); press again to turn OFF                |

Nearly every play-mode action interrupts the auto-randomizer — QWERTY tweaks, digits, filters, config and scene changes, including `Shift`/`Ctrl`+`` ` ``. Exempt: `A`/`Shift+A` themselves, `ESC`, `F11`, `H`, `L`, and long-press digit saves.

### Clock controls

| Key        | Action                                                      |
| ---------- | ----------------------------------------------------------- |
| `C`        | Toggle clock visibility                                     |
| `Shift`+`C`| Cycle clock location                                        |


### Editing & extras

| Key       | Action                                                      |
| --------- | ----------------------------------------------------------- |
| `TAB`     | Toggle the parameter editor (changes write to the vis JSON) |
| `ESC`     | Close overlay → leave fullscreen → quit (with confirmation) |

## AI Disclosure

This application was made with the assistance of Lumo Lite, which helped in the generation of code, but not any imagery attached to the project.

# EXPORTINGAPPSTRATEGY.md
## Distributing a Python desktop app: the dazzle playbook (Dec 2026)

Decisions and hard-won lessons from standing up the dazzle release pipeline.
Read this before building the next app's CI. Everything in §2 was learned by
a real CI failure — don't re-earn them.

---

## 0. Pipeline shape (what stood up)

```
                         ┌─ job: windows ─ PyInstaller exe → smoke → zip
tag push (vX.Y.Z) ──────►│─ job: macos   ─ build_mac_bundle.py → .app zip
        │                └─ job: linux   ─ AppDir → linuxdeploy → AppImage
        │                          (all three run in parallel)
        ▼
   job: release ─ downloads artifacts, attaches to GitHub Release
                  (publishes partial successes — a failed platform
                   contributes no artifacts but doesn't block others)
```

- One workflow file, three platform jobs, one shared release job.
- Dispatch trigger has a `platforms:` input for cheap single-platform
  iteration (no tag, no release, version stamped `X.Y.Z.dev`).
- Tags trigger all three jobs; the tag is the ONLY release mechanism.

## 1. Format decisions (with rejected alternatives)

| Platform | Chosen | Why / why not the alternatives |
|---|---|---|
| Windows | Inno Setup per-user installer + portable zip | MSI/WiX needs admin-friendly layout and GUID bookkeeping for a one-exe app; Inno gives Start Menu + uninstaller with a ~100-line script. Per-user install (`%LOCALAPPDATA%\Programs\dazzle`) keeps the install dir user-writable, so data-beside-exe works unchanged. |
| macOS | Hand-rolled `.app` via `build_mac_bundle.py` (mini Python.framework + compiled Swift launcher/helper) | PyInstaller on Mac fights the audio/AVFoundation stack; the script bundles a real interpreter. Ad-hoc codesign (no cert) → users click through Gatekeeper "Open Anyway" once per version. Notarization needs the $99/yr dev account — the only way to remove that friction. |
| Linux | AppImage built in an old-distro container | deb/rpm = two ecosystems; Flatpak sandbox fights audio loopback capture. AppImage: any distro, zero install. Built inside `ubuntu:22.04` so the glibc floor stays low (~2022 distros run it). |

## 2. The traps — each one cost a real CI round

### 2.1 .gitignore eats the pipeline's own files
- `build_*` ignore rule swallowed `build_mac_bundle.py`; `visualizations/*.json`
  rule swallowed all builtin scene JSONs. CI checkouts lacked them; builds
  failed with "No such file". **Lesson:** before first tag-release, run
  `git archive <tag> \| tar -t` (or browse the tag on GitHub) and verify every
  path the pipeline references EXISTS IN THE TAGGED SNAPSHOT. Files work
  locally and still not be in git — ignore rules suppress tracking, not presence.

### 2.2 Dynamic scene loading vs PyInstaller's static analysis
- dazzle discovers scenes at runtime: `pkgutil.iter_modules` +
  `importlib.import_module("." + name)`. PyInstaller packs ONLY what its
  static graph can trace, so any scene module nothing imports statically was
  silently absent from the exe. Symptom: scene JSONs quarantined at startup
  as "unknown scene" — the DATA side was blamed for a CODE-shipping gap.
- **`collect_submodules()` silently returned EMPTY at spec-parse time** (it
  imports the package to walk it — executing the registry scan — in a
  context where that fails quietly). Silent empty = silent wrong build.
- **Fix that works:** spec computes the list with `os.listdir` (no imports,
  no side effects) and passes every module as a `hiddenimports` entry. Each
  one then appears as its own `Analyzing hidden import 'dazzle.scenes.X'`
  build-log line — presence PROVABLE in the log, absence undeniable.
- **Generalize:** any runtime plugin/module discovery needs explicit
  spec-side enumeration. If your loader enumerates dynamically, your
  packager must enumerate statically. Check the build log for one
  "Analyzing hidden import" line PER module.

### 2.3 Runtime-seedable data must not ship
- Builtins JSONs are regenerated from the BUILTINS table on every startup
  (`VisLibrary.refresh()` seeds missing ones). Shipping them in the bundle
  created a second, drift-prone copy (and `_orphaned/` churn). Datas now
  ships only real inputs (assets, user_plugins — the latter is loaded from
  DISK via spec_from_file_location, so it must be real files).
- **Generalize:** anything derivable at runtime doesn't belong in the
  artifact. One source of truth.

### 2.4 GUI-subsystem exes don't block PowerShell
- Inno's `setup.exe` is a GUI-subsystem binary: direct invocation
  (`.\setup.exe /VERYSILENT`) returns INSTANTLY. Any subsequent check
  ("did the exe appear?") races the install and fails randomly.
- **Fix:** `$p = Start-Process -FilePath ... -ArgumentList ... -Wait -PassThru`,
  check `$p.ExitCode`, and pass an ABSOLUTE `/LOG=` path (installer cwd is
  not guaranteed). The orphaned-process cleanup line in the job log (a live
  dazzle.exe getting killed at cleanup) was the proof the install had
  actually worked.

### 2.5 Headless runners can't run GUI smoke tests naively
- No GPU: OpenGL apps may exit in seconds — distinguish PACKAGING errors
  (ModuleNotFoundError / ImportError / FileNotFoundError in the app log =
  FAIL) from environment exits (no GPU = PASS with log dump).
- macOS: the bundle smoke test's LaunchServices-registry assertion is
  unreliable on headless runners even though the app launches fine —
  `build_mac_bundle.py --skip-smoke` skips just that assertion (the code-seal
  verification still runs inside the build).

### 2.6 venvs and linuxdeploy
- `python -m venv` creates SYMLINKED python binaries; linuxdeploy copies the
  binary it deploys and dereferences symlinks out from under itself →
  `cannot copy file: No such file or directory`. Fix: `python3 -m venv --copies`.
- Never pre-create `AppDir/usr/bin/<exe>` as a symlink before linuxdeploy
  deploys `-e` — the dangling link becomes the copy destination and ENOENTs.
  linuxdeploy does that job itself.
- Linux job details that paid off: `shell: bash` on every inline script
  (container default `sh` lacks `[[ ]]`); icon conversion runs under the
  BUILD-VENV python (pillow installed there, not system-wide); post-deploy
  `test -f AppDir/usr/bin/python3` guard so a silent no-deploy fails loudly.
- python-venv deps for the app go in via `pip install --target AppDir/usr/share/dazzle/lib`,
  and AppRun must `export PYTHONPATH="$HERE/usr/share/dazzle/lib"` — python
  only puts the SCRIPT's dir on sys.path, so deps shipped next to it are
  otherwise unimportable (ModuleNotFoundError: numpy).

### 2.7 Platform-correct user data dirs (the DATA_DIR policy)
- Portable beside-exe layout is right for WINDOWS (per-user install dir is
  writable) but wrong for a SEALED, CODESIGNED macOS .app (writes break the
  seal → Gatekeeper "damaged"; contents wiped on every update) and wrong for
  AppImages (extraction dir is a tmpfs that evaporates).
- Fix: `constants.DATA_DIR` — Windows frozen: beside exe; macOS:
  `~/Library/Application Support/dazzle`; Linux + source: `~/.local/share/dazzle`
  (XDG_DATA_HOME honored). ALL user-writable files anchor there (settings,
  visualizations, screenshots, exports, user plugins). One source of truth;
  consumers import DATA_DIR, never derive from `__file__`.
- macOS-specific: user-added plugins must go to the writable DATA_DIR; the
  bundled examples ship inside the (sealed) .app.

### 2.8 Two-machine development is a packaging failure generator
- The fix existed on one machine's working tree while the other machine
  rebuilt with the old spec — TWICE. **Lesson:** a fix that matters for CI
  gets committed and pushed IMMEDIATELY; the working tree of the machine
  that doesn't build is invisible to the machine that does.
- Also: `commit -a` habits miss UNTRACKED files (`??` in git status) — a new
  scene file never rode along and the rebuilt exe was broken the same way as
  the old one.

### 2.9 Version stamping: tag is the single source of truth
- `dazzle/_version.py` generated at CI build time from the tag (manual runs
  get `X.Y.Z.dev`; source checkouts fall back to `X.Y.Z.alpha` via
  try/except in constants.py). Stamp step runs BEFORE pyinstaller so the
  module exists at analysis time.
- Inno receives `/DAppVersion=` from PowerShell (strip the `v` there — ISPP
  string handling is minimal; do not invent preprocessor functions, check
  the ISPP docs: real builtins are CopyFile/FindFirst/etc. `DirCopy` and
  `RemoveQuotes` DO NOT EXIST).
- The installer `AppId` GUID must be a REAL GUID and must never change
  after the first release (it is the upgrade-identity anchor).

### 2.10 Dependency wheels and CI speed
- `winsdk==1.0.0b10` has no wheel for newer Pythons → pip compiles it from
  source EVERY CI run (~19 min). Fix: `actions/cache@v4` on the pip cache
  keyed by requirements hash; the built wheel persists and installs in
  seconds. Cache evicts after 7 days idle — expect one slow run per idle week.
- winsdk is ABANDONED and caps Windows source installs at Python ≤3.14 — a
  fresh clone on 3.15 fails with "Could not find a version that satisfies
  the requirement winsdk>=1.0" and NOTHING installs (pip aborts the whole
  install). README/`install.bat` should pin Python 3.13/3.14 explicitly.
  Long-term: migrate off winsdk.

### 2.11 Partial-success releases
- The release job runs `if: always()` and attaches whatever artifacts exist,
  so a single platform's failure doesn't block shipping the others. Solo
  dev iterating on alpha quality: this was the difference between shipping
  weekly and shipping never.

## 3. Release mechanics (commands the maintainer runs)

```bash
# Full release (all platforms):
git tag -d vX.Y.Z                      # if re-cutting
git push origin :refs/tags/vX.Y.Z
git tag vX.Y.Z && git push origin vX.Y.Z

# Cheap single-platform test (NO release):
#   Actions → build-all-platforms → Run workflow → platforms: <one>,
#   make_release unchecked. Checks out CURRENT main, not any tag.
```

Remember: re-running an OLD run replays the OLD commit. Changed code = new
run (dispatch or tag), never "re-run".

## 4. Pre-release checklist

1. `git archive vX.Y.Z \| tar -t` — every pipeline-referenced path present?
2. AppId is a real GUID (never change it after first real release)
3. In-app version string matches the tag (stamp step ran before pyinstaller)
4. Windows-only dispatch green; smoke-test claims "alive after Ns"
5. Human checks CI can't do: run setup.exe over an EXISTING install and
   confirm settings survive (exercise the Inno backup/restore hooks); check
   Gatekeeper "Open Anyway" flow on a fresh Mac; run the AppImage on an
   old-ish distro.

## 5. Failure-cause lookup table (symptom → cause → fix)

| Symptom | Cause | Fix |
|---|---|---|
| "No such file build_mac_bundle.py" in CI | gitignore ate the file | negate the rule; verify with git archive |
| "Unable to find '...visualizations'" (PyInstaller datas) | same, for JSONs | negate rule or stop shipping (seed at runtime) |
| Scene JSONs "Quarantined (unknown scene)" in frozen app | scene modules not in PYZ (dynamic discovery invisible to static analysis) | explicit hiddenimports via os.listdir; verify "Analyzing hidden import" lines |
| Installer smoke test fails in seconds; orphan dazzle in cleanup | PowerShell didn't wait on GUI-subsystem installer | Start-Process -Wait -PassThru + absolute /LOG= |
| macos runner "configuration not supported" | pinned runner retired | use macos-latest |
| linux exit 100 in container apt | old distro's repos rotted | ubuntu:22.04 base |
| "Failed to copy build-venv/bin/python3" (linuxdeploy) | venv symlinks | venv --copies; no pre-made AppDir symlinks |
| AppImage: ModuleNotFoundError numpy | deps shipped but not on sys.path | AppRun exports PYTHONPATH to the deps dir |
| mac bundle smoke: "no Dazzle app registered" | LaunchServices on headless runner | --skip-smoke (LS assertion only) |
| CI wheel build stalls 19 min on winsdk | no wheel for runner Python | pip cache keyed on requirements hash |
| Fresh Windows clone: winsdk unpurchasable, nothing installs | winsdk has no Python 3.15 wheels | pin 3.13/3.14 in install docs |
| Dispatch run stamps version X.Y.Z.dev | no tag on manual runs | expected; tag for release builds |
| Inno "Unknown identifier 'DirCopy'/'RemoveQuotes'" | invented ISPP functions | use only documented ISPP builtins |

## 6. Cost accounting (free tier, public repo)

- Standard runners on public repos: free, unmetered (Linux/Windows/macOS).
  20 concurrent jobs (5 macOS). Per-job cap 6h.
- Cache 10 GB/repo, 7-day idle eviction. Artifacts 90 days; release assets
  permanent.
- Real money starts with: private repos (~2,000 Linux-min/mo on Free,
  macOS burns ~10x rate), larger/GPU runners, code-signing certs (Windows
  EV ~$$/yr; Apple $99/yr removes Gatekeeper friction).
- Free-tier friction users WILL hit: SmartScreen on unsigned exes
  (documented click-through), Gatekeeper "Open Anyway" per version, macOS
  screen-recording permission prompt.

## 7. Files to copy forward vs regenerate

**Copy as-is:** `.github/workflows/build-windows.yml` (three-job skeleton +
partial-success release job), `dazzle_win.spec` (scene-enumeration pattern),
`dazzle_setup.iss` (per-user installer, data-preservation hooks).

**Regenerate per app:** version-stamp plumbing, the scene-module
enumeration block (point it at YOUR dynamically-loaded package), the
installer's data-preservation hooks (must match YOUR data layout), the
platform runner/container choices (check what's current — runners retire).

---

*Lessons current as of 2026-12-05. Each §2 entry maps to at least one real
CI failure on luminouspear/dazzle — verify assumptions before reusing.*

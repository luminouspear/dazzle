#!/usr/bin/env python3
# tools/diagnostics/diag-mic.py
# Microphone-input diagnostic for dazzle's capture-source feature.
#
# Question it answers: "CAN dazzle capture from a microphone on this
# machine, and which one would it pick?"
#
# Mirrors the contract of dazzle/audio.py's mic backend:
#   - enumerates microphones via soundcard (the same library the app
#     uses on Windows/macOS/Linux);
#   - auto-picks the system default mic (same _resolve_mic policy);
#   - records ~3 s at dazzle's SAMPLE_RATE/BLOCK and reports RMS +
#     coarse band shape, so you can see whether speech reaches the
#     pipeline.
#
# RUN:
#   python3 tools/diagnostics/diag-mic.py          # enumerate + test
#   python3 tools/diagnostics/diag-mic.py --list   # enumeration only
#
# Exit codes: 0 = capture OK, 1 = no mic found/open failed,
#             2 = (reserved, matches macOS TCC-denied convention)

import sys
import time
import argparse

sys.path.insert(0, ".")  # repo root, so dazzle.constants resolves


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true",
                    help="only list microphones; do not record")
    ap.add_argument("--seconds", type=float, default=3.0,
                    help="record duration for the capture test")
    ap.add_argument("--mic", type=int, default=None, metavar="INDEX",
                    help="test this enumerated mic instead of the "
                         "system default")
    ap.add_argument("--all", action="store_true",
                    help="test every mic briefly (2 s each)")
    args = ap.parse_args()

    try:
        import soundcard as sc
    except ImportError:
        print("FAIL: soundcard is not installed in this environment "
              "(pip install soundcard)")
        return 1

    try:
        from dazzle.constants import SAMPLE_RATE, BLOCK
    except Exception:
        SAMPLE_RATE, BLOCK = 48000, 1024

    print("== microphone enumeration (soundcard) ==")
    try:
        mics = list(sc.all_microphones(include_loopback=False))
    except Exception as exc:
        print("FAIL: microphone enumeration raised %r" % exc)
        return 1
    for i, m in enumerate(mics):
        tag = ""
        try:
            dflt = sc.default_microphone()
            if dflt is not None and m.name == dflt.name:
                tag = "  <-- system default (dazzle auto-pick)"
        except Exception:
            pass
        chans = getattr(m, "channels", "?")
        print("  [%d] %r  channels=%s%s"
              % (i, m.name, chans, tag))
    if not mics:
        print("FAIL: no microphone devices found (or enumeration "
              "denied). On macOS the mic prompt is attributed to the "
              "app that launched this script (Terminal/iTerm) — "
              "approve that app under System Settings > Privacy & "
              "Security > Microphone.")
        return 1

    if args.list:
        return 0

    # ---- capture test: same policy as _resolve_mic in audio.py ----
    import numpy as np

    def test_one(mic, seconds, label):
        print("\n-- testing %s: %r --" % (label, mic.name))
        try:
            with mic.recorder(samplerate=SAMPLE_RATE) as rec:
                frames = int(SAMPLE_RATE * seconds)
                done = 0
                peak = 0.0
                last = None
                while done < frames:
                    data = rec.record(numframes=BLOCK)
                    done += len(data)
                    mono = np.asarray(data, dtype="float32")
                    if mono.ndim == 2:
                        mono = np.sqrt((mono.astype("float64") ** 2)
                                       .mean(axis=1)).astype("float32")
                    rms = float(np.sqrt((mono ** 2).mean()))
                    peak = max(peak, rms)
                    last = mono
        except Exception as exc:
            print("   FAIL: recorder open/stream raised %r" % exc)
            print("   - macOS: approve the LAUNCHING app (Terminal/"
                  "iTerm) under Privacy & Security > Microphone, "
                  "then rerun — the prompt is attributed to that "
                  "app, not dazzle. A 'connect failed'/'-67809' "
                  "error is the classic TCC-denial signature.")
            print("   - Windows: another app (Discord/OBS) may hold "
                  "the device in exclusive mode")
            print("   - Linux: check `pactl list short sources` and "
                  "PipeWire wireplumber permissions")
            return 1
        # coarse 8-bucket spectrum of the final block, like
        # DEBUG_BANDS in the worker
        buck = None
        if last is not None:
            spec = np.abs(np.fft.rfft(
                last[:2048] * np.hanning(min(len(last), 2048))))
            edges = np.geomspace(70, 16000, 9)
            freqs = np.fft.rfftfreq(len(last[:2048]), 1.0 / SAMPLE_RATE)
            buck = []
            for a, b in zip(edges[:-1], edges[1:]):
                idx = (freqs >= a) & (freqs < b)
                buck.append(float(spec[idx].max()) if idx.any()
                            else 0.0)
            m = max(buck) + 1e-9
            buck = [v / m for v in buck]
        if buck is not None:
            print("   band shape (norm): [%s]"
                  % " ".join("%.2f" % v for v in buck))
        verdict = "OK" if peak >= 0.001 else "SILENT"
        print("   %s: peak RMS %.4f, final-block RMS %.4f"
              % (verdict, peak,
                 float(last.std()) if last is not None else 0.0))
        if verdict == "SILENT":
            print("   (essentially silent — speak or play sound at "
                  "the mic while testing; check the device's input "
                  "level meter in System Settings > Sound > Input)")
        return 0

    if args.all:
        bad = 0
        for i, m in enumerate(mics):
            if test_one(m, min(args.seconds, 2.0), "[%d]" % i):
                bad += 1
        print("\n== sweep done: %d/%d devices failed to open =="
              % (bad, len(mics)))
        return 0 if bad == 0 else 1

    if args.mic is not None:
        if not (0 <= args.mic < len(mics)):
            print("FAIL: --mic %d out of range (0..%d)"
                  % (args.mic, len(mics) - 1))
            return 1
        rc = test_one(mics[args.mic], args.seconds,
                      "[%d]" % args.mic)
        return rc

    # default: the system default mic (matches app auto-pick)
    print("\n== capture test (%.1f s at %d Hz, block=%d) =="
          % (args.seconds, SAMPLE_RATE, BLOCK))
    try:
        mic = sc.default_microphone()
    except Exception:
        mic = mics[0]
    print("opening %r ..." % mic.name)
    return test_one(mic, args.seconds, "system default")


if __name__ == "__main__":
    sys.exit(main())

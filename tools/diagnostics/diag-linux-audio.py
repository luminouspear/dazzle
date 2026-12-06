#!/usr/bin/env python3
# tools/diagnostics/diag-linux-audio.py  (v3)
#
# Standalone Linux audio-capture diagnostic for dazzle.
#
# v3 CHANGES (after CachyOS runs 1 and 2):
#   - CLOSED-LOOP TEST SIGNAL: each probe now records WHILE dazzle's
#     own diagnostic plays a synthesized 440 Hz tone through the
#     default sink. A probe that captures the tone is PROVEN working
#     end-to-end — independent of whether the user had music playing.
#     Prior runs were ambiguous: parec attached (rc 0) but delivered
#     0 bytes, which is either a broken monitor OR a silent sink.
#   - PROBE H: pw-cat --record --raw (native PipeWire CLI alternative
#     to pw-record, different client code path on 1.6.x).
#   - PROBE I: pw-record --list-targets (shows what pw-record can even
#     resolve on this build).
#   - Per-probe timeline: reports bytes in the FIRST and SECOND half
#     separately, so a late-starting stream isn't missed.
#
# RUN ON THE LINUX BOX. No music needed — the script supplies its own.
#   python3 diag-linux-audio.py            # full run, ~60 s
#   python3 diag-linux-audio.py --fast     # skip service checks
#
# Exit code 0 = at least one probe heard the test tone.

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

READ_SECONDS = 4.0        # how long each closed-loop probe runs
TONE_SECONDS = READ_SECONDS + 1.0
RMS_SILENCE = 0.001       # below this the capture is effectively silent
TONE_FREQ = 440.0


def which(name):
    return shutil.which(name)


def run(cmd, timeout=5.0):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout)
        return p.returncode, p.stdout or "", p.stderr or ""
    except FileNotFoundError:
        return 127, "", "command not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except Exception as exc:
        return 125, "", repr(exc)


def section(title):
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def make_tone_wav(path, seconds=TONE_SECONDS, rate=48000):
    """Write a 440 Hz sine WAV (s16le stereo) to `path`."""
    n = int(seconds * rate)
    frames = bytearray()
    for i in range(n):
        v = int(0.4 * 32767 * math.sin(2 * math.pi * TONE_FREQ
                                       * i / rate))
        frames += struct.pack("<hh", v, v)
    with open(path, "wb") as f:
        f.write(b"RIFF")
        f.write(struct.pack("<I", 36 + len(frames)))
        f.write(b"WAVEfmt ")
        f.write(struct.pack("<IHHIIHH", 16, 1, 2, rate, rate * 4,
                            4, 16))
        f.write(b"data")
        f.write(struct.pack("<I", len(frames)))
        f.write(bytes(frames))
    return path


def play_tone(wav_path):
    """Play the tone WAV to the DEFAULT sink, in a background thread.
    Uses pw-play (native) then paplay (pulse) whichever exists.
    Returns the player process handle (or None)."""
    for player in ("pw-play", "paplay"):
        if not which(player):
            continue
        try:
            proc = subprocess.Popen(
                [player, wav_path],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("  [tone] playing via %s (pid %d) for %.1fs"
                  % (player, proc.pid, TONE_SECONDS))
            return proc
        except Exception:
            continue
    print("  [tone] ERROR: no player available (install pipewire-audio)")
    return None


def stop_player(proc):
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=2.0)
    except Exception:
        pass


def record_probe(argv, seconds=READ_SECONDS):
    """Record a raw-PCM capture child for `seconds`. Returns dict with
    status/bytes/rms plus first-half vs second-half byte counts:
      ok / silent / exited / never_started"""
    result = {"status": "never_started", "bytes": 0, "rms": 0.0,
              "peak": 0, "rc": None, "stderr_tail": "", "elapsed": 0.0,
              "half1": 0, "half2": 0}
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, bufsize=0)
    except Exception as exc:
        result["stderr_tail"] = repr(exc)
        return result

    total = 0
    sum_sq = 0
    peak = 0
    samples = 0
    err_chunks = []
    deadline = time.monotonic() + seconds
    t0 = time.monotonic()
    midpoint = t0 + seconds / 2.0

    def drain_err():
        try:
            import fcntl
            fd = proc.stderr.fileno()
            fcntl.fcntl(fd, fcntl.F_SETFL, os.O_NONBLOCK)
            data = proc.stderr.read()
            if data:
                err_chunks.append(data.decode("utf-8", "replace"))
        except Exception:
            pass

    try:
        import fcntl
        fd = proc.stdout.fileno()
        fcntl.fcntl(fd, fcntl.F_SETFL, os.O_NONBLOCK)
    except Exception:
        pass

    while time.monotonic() < deadline:
        drain_err()
        try:
            chunk = proc.stdout.read(65536)
        except Exception:
            chunk = None
        if chunk:
            total += len(chunk)
            if time.monotonic() < midpoint:
                result["half1"] += len(chunk)
            else:
                result["half2"] += len(chunk)
            n = len(chunk) // 2          # int16 LE pairs (stereo assumed)
            if n:
                ints = struct.unpack("<%dh" % n, chunk[:n * 2])
                sum_sq += sum(v * v for v in ints)
                samples += n
                m = max(abs(min(ints)), abs(max(ints)))
                if m > peak:
                    peak = m
        elif proc.poll() is not None:
            break
        else:
            time.sleep(0.02)

    drain_err()
    result["bytes"] = total
    result["elapsed"] = time.monotonic() - t0
    result["peak"] = peak
    if samples:
        result["rms"] = (sum_sq / samples) ** 0.5 / 32768.0
    result["stderr_tail"] = "".join(err_chunks)[-800:]

    try:
        proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=1.0)
    except Exception:
        pass
    result["rc"] = proc.poll()

    if total > 1024 and result["rms"] > RMS_SILENCE:
        result["status"] = "ok"
    elif total > 1024:
        result["status"] = "silent"
    else:
        result["status"] = "exited"
    return result


def report(tag, r):
    print("\n--- %s" % tag)
    print("    status   : %s" % r["status"])
    print("    bytes    : %d in %.1fs  (first half %d / second half %d)"
          % (r["bytes"], r["elapsed"], r["half1"], r["half2"]))
    print("    rms      : %.5f   peak: %d" % (r["rms"], r["peak"]))
    print("    exit code: %s" % r["rc"])
    tail = r["stderr_tail"].strip()
    if tail:
        for line in tail.splitlines()[-6:]:
            print("    stderr> %s" % line)


# ---------------------------------------------------------------------------
# pw-dump node enumeration
# ---------------------------------------------------------------------------

def pw_nodes():
    rc, out, err = run(["pw-dump"], 8.0)
    if rc != 0 or not out.strip():
        print("  pw-dump failed (rc=%d): %s" % (rc, err.strip()[:120]))
        return [], None
    try:
        objs = json.loads(out)
    except Exception as exc:
        print("  pw-dump JSON parse failed: %r" % exc)
        return [], None
    nodes = []
    default_sink_name = ""
    for obj in objs:
        if obj.get("type") == "PipeWire:Interface:Metadata":
            for entry in obj.get("metadata") or []:
                if "default.audio.sink" in (entry.get("key") or ""):
                    val = entry.get("value")
                    if isinstance(val, dict):
                        default_sink_name = val.get("name") or ""
                    elif isinstance(val, str):
                        default_sink_name = val
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        media = props.get("media.class") or ""
        if not media.startswith(("Audio/", "Stream/Input/Audio")):
            continue
        nodes.append({
            "id": obj.get("id"),
            "name": props.get("node.name") or "",
            "media_class": media,
            "desc": props.get("node.description") or "",
        })
    sink_id = None
    for n in nodes:
        if n["media_class"] == "Audio/Sink" \
                and n["name"] == default_sink_name:
            sink_id = n["id"]
            break
    return nodes, sink_id


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

def check_tools():
    section("1. CAPTURE TOOLS ON PATH")
    found = {}
    for tool in ("pw-record", "parec", "pactl", "pw-cli", "pw-dump",
                 "pw-cat", "pw-play", "paplay", "wpctl"):
        p = which(tool)
        found[tool] = p
        print("  %-10s %s" % (tool, p or "MISSING"))
    return found


def check_server():
    section("2. SOUND SERVER / SESSION SERVICES")
    rc, out, err = run(["pactl", "info"])
    if rc == 0:
        for line in out.splitlines():
            if line.startswith(("Server Name", "Default Sink",
                                "Server Version")):
                print("  %s" % line.strip())
    else:
        print("  pactl failed: %s %s" % (err.strip(), out.strip()))
    for svc in ("pipewire", "pipewire-pulse", "wireplumber"):
        rc, out, err = run(["systemctl", "--user", "is-active", svc], 3.0)
        state = out.strip() or err.strip()
        flag = "" if state == "active" else "   <-- NOT ACTIVE"
        print("  %-14s %s%s" % (svc, state, flag))


def check_devices(found):
    section("3. SINKS / SOURCES / NODES")
    rc, out, err = run(["pactl", "get-default-sink"])
    default_sink = out.strip() if rc == 0 and out.strip() else ""
    print("  default sink (pactl): %s" % (default_sink or "(none)"))

    nodes, sink_id = pw_nodes()
    print("\n  PipeWire nodes with NUMERIC ids (pw-dump):")
    print("  %-8s %-24s %-22s %s" % ("ID", "MEDIA.CLASS", "NODE.NAME",
                                    "DESCRIPTION"))
    for n in nodes:
        print("  %-8s %-24s %-22s %s"
              % (n["id"], n["media_class"], n["name"], n["desc"]))
    print("\n  => default sink node id: %s" % (sink_id or "NOT FOUND"))

    if found.get("pw-record"):
        rc, out, err = run(["pw-record", "--list-targets"], 5.0)
        print("\n  pw-record --list-targets (rc=%d):" % rc)
        for line in (out or "").splitlines()[:20]:
            print("    %s" % line)
        if err.strip():
            print("    stderr> %s" % err.strip().splitlines()[-1])
    return default_sink, sink_id


def check_captures(found, default_sink, sink_id, tone_wav):
    section("4. CLOSED-LOOP CAPTURE PROBES (diagnostic plays its own tone)")
    results = {}

    def probe(tag, argv):
        player = play_tone(tone_wav)
        time.sleep(0.4)          # let the tone start
        r = record_probe(argv)
        stop_player(player)
        results[tag] = r
        report(tag, r)
        time.sleep(0.3)

    if found.get("pw-record"):
        tgt = ["--format", "s16", "--channels", "2", "--rate", "48000"]
        if sink_id is not None:
            probe("PROBE F: pw-record --target %s (sink node id)"
                  % sink_id,
                  ["pw-record"] + tgt + ["--target", str(sink_id), "-"])
        if default_sink:
            probe("PROBE A: pw-record --target %s.monitor"
                  % default_sink,
                  ["pw-record"] + tgt +
                  ["--target", default_sink + ".monitor", "-"])
        probe("PROBE B: pw-record --target @DEFAULT_MONITOR@",
              ["pw-record"] + tgt + ["--target", "@DEFAULT_MONITOR@", "-"])
        probe("PROBE C: pw-record (no target)",
              ["pw-record"] + tgt + ["-"])

    if found.get("pw-cat"):
        probe("PROBE H: pw-cat --record --raw (default target)",
              ["pw-cat", "--record", "--raw",
               "--format", "s16", "--channels", "2",
               "--rate", "48000", "-"])

    if found.get("parec"):
        if default_sink:
            probe("PROBE D: parec -d %s.monitor" % default_sink,
                  ["parec", "-d", default_sink + ".monitor",
                   "--format=s16le", "--rate=48000", "--channels=2", "-"])
            probe("PROBE G: parec --raw -d %s.monitor" % default_sink,
                  ["parec", "--raw", "-d", default_sink + ".monitor",
                   "--format=s16le", "--rate=48000", "--channels=2", "-"])
        # sanity: capture the analog MIC — proves the parec client works
        rc, out, err = run(["pactl", "get-default-source"])
        mic = out.strip() if rc == 0 else ""
        if mic:
            probe("PROBE I: parec -d %s (MIC — client sanity check)"
                  % mic,
                  ["parec", "-d", mic,
                   "--format=s16le", "--rate=48000", "--channels=2", "-"])
    return results


def verdict(results, found):
    section("5. VERDICT")
    ok = [tag for tag, r in results.items() if r["status"] == "ok"]
    silent = [tag for tag, r in results.items() if r["status"] == "silent"]
    dead = [tag for tag, r in results.items() if r["status"] == "exited"]

    if ok:
        print("  PROVEN WORKING (heard the diagnostic's own tone):")
        for tag in ok:
            print("    + %s (rms %.5f)" % (tag, results[tag]["rms"]))
    else:
        print("  NO probe heard the test tone.")

    mic_ok = any("MIC" in tag for tag in ok)
    mon_ok = any("MIC" not in tag for tag in ok)
    if mic_ok and not mon_ok:
        print("\n  -> The MIC probe worked but no monitor probe did: the")
        print("     parec client is fine, so the problem is MONITOR-SPECIFIC.")
        print("     Most likely: audio routes through the Sunshine virtual")
        print("     sink whose monitor doesn't forward, OR the tone played")
        print("     to a different sink than the probed monitor. Check:")
        print("       pactl get-default-sink     (tone went here)")
        print("       wpctl status               (who consumes the tone)")
    elif mon_ok:
        print("\n  -> Monitor capture works: dazzle should capture using")
        print("     the equivalent backend config. If the app still shows")
        print("     zeros, compare its 'AUDIO-LINUX: starting' line with")
        print("     the working probe above.")

    if silent:
        print("\n  Silent-but-attached probes (bytes, no signal):")
        for tag in silent:
            print("    ~ %s" % tag)
        print("  -> Attaches but hears nothing even with a known-good")
        print("     tone playing: wrong node or a routing/monitor bug.")

    if dead and not ok:
        print("\n  Probes that exited/produced nothing:")
        for tag in dead:
            print("    x %s (rc=%s)" % (tag, results[tag]["rc"]))

    print("\n  Exit code: %d (0 means a probe heard the tone)"
          % (0 if ok else 1))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser(
        description="dazzle Linux audio capture diagnostic")
    ap.add_argument("--fast", action="store_true",
                    help="skip slow checks (services/device dumps)")
    args = ap.parse_args()

    print("dazzle linux audio diagnostic — %s" %
          time.strftime("%Y-%m-%d %H:%M:%S"))
    found = check_tools()
    if not args.fast:
        check_server()
    default_sink, sink_id = check_devices(found)

    tmp = tempfile.mktemp(suffix=".wav", prefix="dazzle-diag-")
    make_tone_wav(tmp)
    print("\n  [tone] test signal: %s (%.1fs, %d Hz)"
          % (tmp, TONE_SECONDS, TONE_FREQ))
    try:
        results = check_captures(found, default_sink, sink_id, tmp)
    finally:
        try:
            os.unlink(tmp)
        except Exception:
            pass
    sys.exit(verdict(results, found))


if __name__ == "__main__":
    main()

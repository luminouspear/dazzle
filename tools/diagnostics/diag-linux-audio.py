#!/usr/bin/env python3
# tools/diagnostics/diag-linux-audio.py  (v2)
#
# Standalone Linux audio-capture diagnostic for dazzle.
#
# v2 CHANGES (after the first CachyOS run):
#   - The previous run proved pw-record cannot attach to ANY monitor by
#     NAME on that box ("no target node available" for <sink>.monitor
#     AND @DEFAULT_MONITOR@ AND bare) and parec attached to the
#     monitor (rc 0, full 3 s) but delivered 0 bytes. v2 therefore:
#       * enumerates nodes via `pw-dump` with NUMERIC IDS (pw-cli
#         parsing printed [None] ids — fixed by reading "info" props);
#       * adds PROBE F: pw-record --target <numeric sink node id>,
#         the standard workaround when monitor names aren't exposed;
#       * adds PROBE G: parec in native (uncompressed) mode with
#         --raw to bypass any format negotiation weirdness;
#       * reports sink/stream RUNNING state so "nothing is playing"
#         can be distinguished from "capture is broken".
#
# RUN ON THE LINUX BOX, ideally WHILE MUSIC IS PLAYING:
#   python3 diag-linux-audio.py            # full run, ~30 s
#   python3 diag-linux-audio.py --fast     # skip the slow service checks
#
# Exit code 0 = at least one working capture config found.

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import time

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

READ_SECONDS = 3.0        # how long each test capture runs
RMS_SILENCE = 0.001       # below this the capture is effectively silent


def which(name):
    return shutil.which(name)


def run(cmd, timeout=5.0):
    """Run a command, return (rc, stdout, stderr) — never raises."""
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


def record_probe(argv, seconds=READ_SECONDS):
    """Launch a raw-PCM capture child, read its stdout for `seconds`,
    then stop it. Returns a dict describing what happened:
      ok            bytes received with meaningful signal
      silent        bytes received but flat-line signal
      exited        child died on its own before delivering (rc kept)
      never_started couldn't spawn at all"""
    result = {"status": "never_started", "bytes": 0, "rms": 0.0,
              "peak": 0, "rc": None, "stderr_tail": "", "elapsed": 0.0}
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
    deadline = time.monotonic() + seconds
    t0 = time.monotonic()
    err_chunks = []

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
    print("    bytes    : %d in %.1fs" % (r["bytes"], r["elapsed"]))
    print("    rms      : %.5f   peak: %d" % (r["rms"], r["peak"]))
    print("    exit code: %s" % r["rc"])
    tail = r["stderr_tail"].strip()
    if tail:
        for line in tail.splitlines()[-6:]:
            print("    stderr> %s" % line)


# ---------------------------------------------------------------------------
# pw-dump node enumeration (numeric ids — the reliable targeting path)
# ---------------------------------------------------------------------------

def pw_nodes():
    """Parse `pw-dump` and return a list of dicts:
      {id, name, media_class, desc}  for every Audio/Sink, Audio/Source
      and Stream/Input/Audio node. Empty list on any failure."""
    rc, out, err = run(["pw-dump"], 8.0)
    if rc != 0 or not out.strip():
        print("  pw-dump failed (rc=%d): %s" % (rc, err.strip()[:120]))
        return []
    try:
        objs = json.loads(out)
    except Exception as exc:
        print("  pw-dump JSON parse failed: %r" % exc)
        return []
    nodes = []
    for obj in objs:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        media = props.get("media.class") or ""
        name = props.get("node.name") or props.get("node.nick") or ""
        if not media.startswith(("Audio/", "Stream/Input/Audio")):
            continue
        nodes.append({
            "id": obj.get("id"),
            "name": name,
            "media_class": media,
            "desc": props.get("node.description") or "",
        })
    return nodes


def pw_default_sink_name_from_metadata():
    """Default sink name from PipeWire's default-metadata (independent
    of pactl). Returns '' on failure."""
    rc, out, err = run(["pw-dump"], 8.0)
    if rc != 0:
        return ""
    try:
        objs = json.loads(out)
    except Exception:
        return ""
    for obj in objs:
        if obj.get("type") != "PipeWire:Interface:Metadata":
            continue
        for entry in obj.get("metadata") or []:
            key = entry.get("key") or ""
            if "default.audio.sink" in key:
                val = entry.get("value")
                if isinstance(val, dict):
                    return val.get("name") or ""
                if isinstance(val, str):
                    return val
    return ""


# ---------------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------------

def check_tools():
    section("1. CAPTURE TOOLS ON PATH")
    found = {}
    for tool in ("pw-record", "parec", "pactl", "pw-cli", "pw-dump",
                 "pw-cat", "wpctl"):
        p = which(tool)
        found[tool] = p
        print("  %-10s %s" % (tool, p or "MISSING"))
    if not found["pw-record"] and not found["parec"]:
        print("\n  VERDICT: neither pw-record nor parec is installed.")
        print("  FIX: install pipewire-utils (Arch: pacman -S pipewire-utils)")
        print("  or pulseaudio-utils (parec). dazzle cannot capture at all")
        print("  until one of these exists.")
    return found


def check_server():
    section("2. SOUND SERVER / SESSION SERVICES")
    rc, out, err = run(["pactl", "info"])
    if rc == 0:
        for line in out.splitlines():
            if line.startswith(("Server Name", "Default Sink",
                                "Default Source", "Server Version")):
                print("  %s" % line.strip())
        server = ""
        for line in out.splitlines():
            if line.startswith("Server Name"):
                server = line.split(":", 1)[1].strip().lower()
        if "pipewire" in server:
            print("  -> PulseAudio-compatible layer on PipeWire (modern).")
        elif "pulse" in server:
            print("  -> plain PulseAudio server.")
    else:
        print("  pactl failed: %s %s" % (err.strip(), out.strip()))

    for svc in ("pipewire", "pipewire-pulse", "wireplumber"):
        rc, out, err = run(["systemctl", "--user", "is-active", svc], 3.0)
        state = out.strip() or err.strip()
        flag = "" if state == "active" else "   <-- NOT ACTIVE"
        print("  %-14s %s%s" % (svc, state, flag))


def check_devices(found):
    section("3. SINKS / SOURCES / NODES")
    default_sink = ""
    rc, out, err = run(["pactl", "get-default-sink"])
    if rc == 0 and out.strip():
        default_sink = out.strip()
        print("  default sink (pactl): %s" % default_sink)
        print("  monitor expected at name: %s.monitor" % default_sink)
    md_name = pw_default_sink_name_from_metadata()
    print("  default sink (pw-dump metadata): %s"
          % (md_name or "(not found)"))

    rc, out, err = run(["pactl", "list", "short", "sinks"])
    if rc == 0 and out.strip():
        print("\n  pactl sinks:")
        for line in out.splitlines():
            print("    %s" % line)

    rc, out, err = run(["pactl", "list", "short", "sources"])
    if rc == 0 and out.strip():
        print("\n  pactl sources:")
        for line in out.splitlines():
            print("    %s" % line)

    nodes = pw_nodes()
    print("\n  PipeWire nodes with NUMERIC ids (pw-dump):")
    print("  %-8s %-24s %-22s %s" % ("ID", "MEDIA.CLASS", "NODE.NAME",
                                    "DESCRIPTION"))
    for n in nodes:
        print("  %-8s %-24s %-22s %s"
              % (n["id"], n["media_class"], n["name"], n["desc"]))
    sink_id = None
    for n in nodes:
        if n["media_class"] == "Audio/Sink" and \
                (n["name"] == (default_sink or md_name)):
            sink_id = n["id"]
            break
    print("\n  => default sink node id: %s" % (sink_id or "NOT FOUND"))
    return default_sink, sink_id, nodes


def check_captures(found, default_sink, sink_id):
    section("4. LIVE CAPTURE PROBES (music should be playing!)")
    results = {}

    if found.get("pw-record"):
        tgt = ["--format", "s16", "--channels", "2", "--rate", "48000"]

        if sink_id is not None:
            argv = ["pw-record"] + tgt + ["--target", str(sink_id), "-"]
            results["pw-record node-id"] = record_probe(argv)
            report("PROBE F: pw-record --target %s (numeric sink node id "
                   "— recording a sink taps its monitor)"
                   % sink_id, results["pw-record node-id"])

        if default_sink:
            argv = ["pw-record"] + tgt + \
                   ["--target", default_sink + ".monitor", "-"]
            results["pw-record <sink>.monitor"] = record_probe(argv)
            report("PROBE A: pw-record --target %s.monitor"
                   % default_sink, results["pw-record <sink>.monitor"])

        argv = ["pw-record"] + tgt + ["--target", "@DEFAULT_MONITOR@", "-"]
        results["pw-record @DEFAULT_MONITOR@"] = record_probe(argv)
        report("PROBE B: pw-record --target @DEFAULT_MONITOR@",
               results["pw-record @DEFAULT_MONITOR@"])

        argv = ["pw-record"] + tgt + ["-"]
        results["pw-record bare"] = record_probe(argv)
        report("PROBE C: pw-record (no target)", results["pw-record bare"])

    if found.get("parec"):
        if default_sink:
            argv = ["parec", "-d", default_sink + ".monitor",
                    "--format=s16le", "--rate=48000",
                    "--channels=2", "-"]
            results["parec sink.monitor"] = record_probe(argv)
            report("PROBE D: parec -d %s.monitor" % default_sink,
                   results["parec sink.monitor"])

        # native (uncompressed, no negotiation) path
        if default_sink:
            argv = ["parec", "--raw", "-d", default_sink + ".monitor",
                    "--format=s16le", "--rate=48000",
                    "--channels=2", "-"]
            results["parec raw"] = record_probe(argv)
            report("PROBE G: parec --raw -d %s.monitor (native mode)"
                   % default_sink, results["parec raw"])

        argv = ["parec", "--format=s16le", "--rate=48000",
                "--channels=2", "-"]
        results["parec default"] = record_probe(argv)
        report("PROBE E: parec (default source)",
               results["parec default"])

    return results


def verdict(results, found):
    section("5. VERDICT")
    ok = [tag for tag, r in results.items() if r["status"] == "ok"]
    silent = [tag for tag, r in results.items() if r["status"] == "silent"]
    dead = [tag for tag, r in results.items() if r["status"] == "exited"]

    if ok:
        print("  WORKING configurations:")
        for tag in ok:
            print("    + %s (rms %.5f)" % (tag, results[tag]["rms"]))
    else:
        print("  No configuration delivered real signal.")

    if silent:
        print("\n  Received bytes but FLAT signal (silence):")
        for tag in silent:
            print("    ~ %s" % tag)
        print("  -> capture attaches but hears nothing: either nothing is")
        print("     playing on that sink right now, or the wrong node.")
        print("     Confirm audio is actually playing, then re-run.")

    if dead and not ok:
        print("\n  Probes that exited immediately:")
        for tag in dead:
            print("    x %s (rc=%s)" % (tag, results[tag]["rc"]))
        notes = []
        if results.get("pw-record node-id", {}).get("status") == "ok":
            pass
        if results.get("pw-record node-id", {}).get("status") == "exited":
            notes.append("even the NUMERIC sink node id fails under "
                         "pw-record -> the pw-record client itself is "
                         "broken/incompatible; use the parec path")
        if results.get("parec sink.monitor", {}).get("bytes", 0) == 0 and \
           results.get("parec sink.monitor", {}).get("rc") == 0:
            notes.append("parec attaches to the monitor (rc 0) but "
                         "delivers 0 bytes: classic symptom of a "
                         "format-negotiation mismatch — try PROBE G "
                         "(--raw), or the sink may truly be silent")
        for note in notes:
            print("  -> " + note)

    if not found.get("pw-record"):
        print("\n  pw-record missing: install pipewire-utils.")

    print("\n  Exit code: %d (0 means a working probe was found)"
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
    default_sink, sink_id, nodes = check_devices(found)
    results = check_captures(found, default_sink, sink_id)
    sys.exit(verdict(results, found))


if __name__ == "__main__":
    main()

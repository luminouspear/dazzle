#!/usr/bin/env python3
# tools/diagnostics/diag-linux-audio.py  (v5 — TARGET LADDER)
#
# Tests the exact ladder dazzle would use, in order, and reports which
# rung carries signal:
#
#   RUNG 1  pw-record --target <default sink's NUMERIC node id>
#           (works when ids are fresh; the proven-good form locally)
#   RUNG 2  pw-record --target <default sink>.monitor  (name form)
#   RUNG 3  pw-record --target <EVERY OTHER sink's numeric id>
#           (hardware sinks BEFORE virtual ones — under Sunshine the
#            audio may still be flowing through the real device)
#   RUNG 4  parec -d <default sink>.monitor
#   RUNG 5  parec -d <EVERY OTHER monitor source name>
#           (again hardware before virtual)
#   RUNG 6  parec -d <default source>  (mic; capture-path sanity)
#
# Each rung records while the diagnostic plays its own 440 Hz tone, so
# "nothing was playing" is ruled out. A rung is a WIN when it hears the
# tone — then dazzle should walk the same ladder. Note: the tone plays
# to the DEFAULT sink, so rungs 3/5 only win if audio ALSO reaches the
# other sinks (duplicate/eCHO routing). If NO rung wins while the tone
# audibly plays, nothing in the graph carries capturable audio and the
# fix is routing, not code.
#
# Usage:  python3 diag-linux-audio.py [--fast] [--no-tone]

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time

READ_SECONDS = 3.0
TONE_SECONDS = READ_SECONDS + 1.0
RMS_SILENCE = 0.001
TONE_FREQ = 440.0


def which(name):
    return shutil.which(name)


def run(cmd, timeout=6.0):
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


# ------------------------------------------------------------------ tone
def make_tone_wav(path, seconds=TONE_SECONDS, rate=48000):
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
    for player in ("pw-play", "paplay"):
        if not which(player):
            continue
        try:
            proc = subprocess.Popen(
                [player, wav_path], stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            print("  [tone] %s (pid %d)" % (player, proc.pid))
            return proc
        except Exception:
            continue
    print("  [tone] ERROR: no player available")
    return None


def stop_player(proc):
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            pass


# ----------------------------------------------------------------- graph
def pw_graph():
    """Return (nodes, default_sink_name) from pw-dump.
    nodes: [{id, name, media_class, desc}]."""
    rc, out, err = run(["pw-dump"], 8.0)
    nodes = []
    default_sink = ""
    if rc == 0 and out.strip():
        try:
            objs = json.loads(out)
            for obj in objs:
                if obj.get("type") == "PipeWire:Interface:Metadata":
                    for entry in obj.get("metadata") or []:
                        if "default.audio.sink" in \
                                (entry.get("key") or ""):
                            val = entry.get("value")
                            if isinstance(val, dict):
                                default_sink = val.get("name") or ""
                            elif isinstance(val, str):
                                default_sink = val
                if obj.get("type") != "PipeWire:Interface:Node":
                    continue
                props = (obj.get("info") or {}).get("props") or {}
                media = props.get("media.class") or ""
                if not media.startswith("Audio/"):
                    continue
                nodes.append({
                    "id": obj.get("id"),
                    "name": props.get("node.name") or "",
                    "media_class": media,
                    "desc": props.get("node.description") or "",
                })
        except Exception as exc:
            print("  pw-dump parse failed: %r" % exc)
    if not default_sink:
        rc, out, _ = run(["pactl", "get-default-sink"])
        if rc == 0:
            default_sink = out.strip()
    return nodes, default_sink


def pa_monitor_sources():
    """All monitor SOURCE names from pactl, order preserved."""
    rc, out, _ = run(["pactl", "list", "short", "sources"])
    names = []
    for line in (out or "").splitlines():
        cols = line.split("\t")
        if len(cols) >= 2 and cols[1].endswith(".monitor"):
            names.append(cols[1])
    return names


def sort_hardware_first(names):
    """Virtual sinks (sunshine/null/loopback/virtual) go last."""
    VIRTUAL = ("sunshine", "null", "virtual", "loopback", "combined")
    def key(n):
        low = n.lower()
        return (1 if any(v in low for v in VIRTUAL) else 0, n)
    return sorted(names, key=key)


# ---------------------------------------------------------------- probes
def record_probe(argv, seconds=READ_SECONDS):
    """Pipe probe with handshake-debris filtering (first 0.2 s)."""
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
    err_chunks = []
    deadline = time.monotonic() + seconds
    t0 = time.monotonic()
    grace_end = t0 + 0.2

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
            if time.monotonic() < grace_end:
                continue
            total += len(chunk)
            n = len(chunk) // 2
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
    result["stderr_tail"] = "".join(err_chunks)[-500:]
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
    tail = r.get("stderr_tail", "").strip()
    if tail:
        for line in tail.splitlines()[-4:]:
            print("    stderr> %s" % line)


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--no-tone", action="store_true",
                    help="do not play the test tone (external audio)")
    args = ap.parse_args()

    print("dazzle linux audio diagnostic (target ladder) — %s"
          % time.strftime("%Y-%m-%d %H:%M:%S"))
    if args.fast:
        section("SERVICES SKIPPED (--fast)")
    else:
        section("SERVICES")
        for svc in ("pipewire", "pipewire-pulse", "wireplumber"):
            rc, out, _ = run(["systemctl", "--user", "is-active", svc],
                             3.0)
            print("  %-14s %s" % (svc, out.strip()))

    section("GRAPH")
    nodes, default_sink = pw_graph()
    print("  default sink: %s" % (default_sink or "(unknown)"))
    for n in nodes:
        marker = " <== default" if n["name"] == default_sink else ""
        print("  %-6s %-22s %-30s %s%s"
              % (n["id"], n["media_class"], n["name"], n["desc"],
                 marker))

    section("TARGET LADDER PROBES")
    tmp = tempfile.mktemp(suffix=".wav", prefix="dazzle-diag-")
    make_tone_wav(tmp)
    if args.no_tone:
        print("  [tone] disabled (--no-tone) — rely on external audio")
    results = {}

    def probe(tag, argv):
        player = None if args.no_tone else play_tone(tmp)
        time.sleep(0.4)
        r = record_probe(argv)
        stop_player(player)
        results[tag] = r
        report(tag, r)
        time.sleep(0.3)

    tgt = ["--format", "s16", "--channels", "2", "--rate", "48000"]
    has_pw = which("pw-record")
    has_pa = which("parec")
    ds_node = next((n for n in nodes
                    if n["name"] == default_sink
                    and n["media_class"] == "Audio/Sink"), None)

    if has_pw:
        # RUNG 1: default sink numeric id
        if ds_node is not None:
            probe("RUNG 1: pw-record --target %s (default sink id)"
                  % ds_node["id"],
                  ["pw-record"] + tgt + ["--target", str(ds_node["id"]),
                                         "-"])
        # RUNG 2: default sink monitor name
        if default_sink:
            probe("RUNG 2: pw-record --target %s.monitor"
                  % default_sink,
                  ["pw-record"] + tgt +
                  ["--target", default_sink + ".monitor", "-"])
        # RUNG 3: every OTHER sink id, hardware first
        others = [n for n in nodes
                  if n["media_class"] == "Audio/Sink"
                  and n["id"] != (ds_node or {}).get("id")]
        for n in sort_hardware_first([n["name"] for n in others]):
            node = next(x for x in others if x["name"] == n)
            probe("RUNG 3: pw-record --target %s (other sink %s)"
                  % (node["id"], node["name"]),
                  ["pw-record"] + tgt +
                  ["--target", str(node["id"]), "-"])

    if has_pa:
        # RUNG 4: default monitor via parec
        if default_sink:
            probe("RUNG 4: parec -d %s.monitor" % default_sink,
                  ["parec", "-d", default_sink + ".monitor",
                   "--format=s16le", "--rate=48000", "--channels=2",
                   "-"])
        # RUNG 5: every other monitor source, hardware first
        for src in sort_hardware_first(pa_monitor_sources()):
            if src == (default_sink or "") + ".monitor":
                continue
            probe("RUNG 5: parec -d %s" % src,
                  ["parec", "-d", src, "--format=s16le",
                   "--rate=48000", "--channels=2", "-"])
        # RUNG 6: mic sanity
        rc, out, _ = run(["pactl", "get-default-source"])
        mic = out.strip() if rc == 0 else ""
        if mic:
            probe("RUNG 6: parec -d %s (mic sanity)" % mic,
                  ["parec", "-d", mic, "--format=s16le",
                   "--rate=48000", "--channels=2", "-"])

    section("VERDICT")
    ok = [t for t, r in results.items() if r["status"] == "ok"]
    silent = [t for t, r in results.items() if r["status"] == "silent"]
    if ok:
        print("  LADDER WINNERS (heard the tone):")
        for t in ok:
            print("    + %s (rms %.5f)" % (t, results[t]["rms"]))
        print("\n  => port these rungs (in this order) into "
              "audio_linux._resolve_pw_target / _build_capture_argv.")
    else:
        print("  No rung heard the tone.")
        if silent:
            print("\n  Attached-but-silent rungs:")
            for t in silent:
                print("    ~ %s" % t)
        print("  If the tone was audibly playing during the run, then")
        print("  NOTHING in this graph carries capturable audio while")
        print("  in this state — the fix is routing (e.g. Sunshine")
        print("  config), not capture code. If the tone was NOT audibly")
        print("  playing, re-run with speakers live to confirm.")

    try:
        os.unlink(tmp)
    except Exception:
        pass
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

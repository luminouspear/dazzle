// list-audio-sources.swift — step-zero discovery utility for the
// dazzle out-of-process audio capture refactor.
//
// Question it answers: "WHO on this Mac is producing audio right now?"
//
// Source 1 — CoreAudio process objects (macOS 14.4+):
//   kAudioHardwarePropertyProcessObjectList + per-process properties
//   (pid, bundle id, is running input/output). This is the authoritative
//   "which process has audio running" enumeration.
//
// Source 2 — ScreenCaptureKit shareable content:
//   Lists applications + windows visible to SCK, the same pool our
//   capture helper filters from. TCC-denied is reported, not fatal.
//
// BUILD:
//   swiftc -O -o /tmp/list-audio-sources list-audio-sources.swift
// RUN:
//   /tmp/list-audio-sources            (while the video is playing!)
//   /tmp/list-audio-sources --json     machine-readable output

import Foundation
import CoreAudio
import ScreenCaptureKit

// ---------------------------------------------------------------- helpers

func say(_ s: String) {
    FileHandle.standardError.write(Data((s + "\n").utf8))
}

var jsonMode = CommandLine.arguments.contains("--json")

// One entry per process discovered by CoreAudio.
struct AudioProcess {
    var pid: pid_t
    var bundleID: String
    var name: String
    var isRunning: Bool
    var isRunningInput: Bool
    var isRunningOutput: Bool
}

func osstatus(_ s: String, _ status: OSStatus) -> Bool {
    if status != noErr && !jsonMode { say("  (OSStatus \(status) on \(s))") }
    return status == noErr
}

// ---------------------------------------------------------------- source 1

func enumAudioProcesses() -> [AudioProcess] {
    var result: [AudioProcess] = []
    var addr = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyProcessObjectList,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)

    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(
        AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size) == noErr,
        size > 0
    else {
        say("FAIL: ProcessObjectList query failed (needs macOS 14.4+)")
        return result
    }

    let count = Int(size) / MemoryLayout<AudioObjectID>.stride
    var ids = Array(repeating: AudioObjectID(0), count: count)
    guard AudioObjectGetPropertyData(
        AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &ids) == noErr
    else {
        say("FAIL: ProcessObjectList fetch failed")
        return result
    }

    for id in ids {
        func prop(_ sel: AudioObjectPropertySelector, _ out: UnsafeMutableRawPointer,
                  _ outSize: UInt32) -> Bool {
            var a = AudioObjectPropertyAddress(
                mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal,
                mElement: kAudioObjectPropertyElementMain)
            var s = outSize
            return AudioObjectGetPropertyData(id, &a, 0, nil, &s, out) == noErr
        }

        var pidV: pid_t = 0
        guard prop(kAudioProcessPropertyPID, &pidV, UInt32(MemoryLayout<pid_t>.size)) else { continue }

        var running: UInt32 = 0
        var runningIn: UInt32 = 0
        var runningOut: UInt32 = 0
        _ = prop(kAudioProcessPropertyIsRunning, &running, UInt32(MemoryLayout<UInt32>.size))
        _ = prop(kAudioProcessPropertyIsRunningInput, &runningIn, UInt32(MemoryLayout<UInt32>.size))
        _ = prop(kAudioProcessPropertyIsRunningOutput, &runningOut, UInt32(MemoryLayout<UInt32>.size))

        var bundle: CFString = "" as CFString
        _ = prop(kAudioProcessPropertyBundleID, &bundle, UInt32(MemoryLayout<CFString>.size))
        // Human-readable name: CoreAudio exposes only the bundle ID;
        // resolve via NSRunningApplication with the pid.
        let appName = NSRunningApplication(processIdentifier: pidV)?.localizedName ?? ""

        result.append(AudioProcess(
            pid: pidV,
            bundleID: bundle as String,
            name: appName,
            isRunning: running != 0,
            isRunningInput: runningIn != 0,
            isRunningOutput: runningOut != 0))
    }
    return result
}

// ---------------------------------------------------------------- source 2

func enumSCKApps() -> (apps: [String], tccDenied: Bool) {
    var tccDenied = false
    var lines: [String] = []
    let sema = DispatchSemaphore(value: 0)
    Task { @MainActor in
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(
                true, onScreenWindowsOnly: false)
            for app in content.applications {
                let wins = content.windows.filter { $0.owningApplication == app }
                let titles = wins.prefix(3).compactMap(\.title)
                lines.append("SCK app: pid=\(app.processID) bundleID=\(app.bundleIdentifier) "
                    + "windows=\(wins.count)"
                    + (titles.isEmpty ? "" : " titles=\(titles.joined(separator: " | "))"))
            }
        } catch {
            tccDenied = true
            lines.append("SCK shareable-content FAILED: \(error)")
            lines.append("(Screen Recording TCC not granted to the launching app)")
        }
        sema.signal()
    }
    // The async Task delivers its completion on the main queue; we must
    // pump the main run loop or it never runs and we deadlock forever.
    while sema.wait(timeout: .now() + 0.2) == .timedOut {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
    }
    return (lines, tccDenied)
}

// ---------------------------------------------------------------- main

let procs = enumAudioProcesses()

if jsonMode {
    let items = procs.map { p in
        "{\"pid\":\(p.pid),\"bundle\":\"\(p.bundleID.replacingOccurrences(of: "\"", with: "'"))\","
        + "\"name\":\"\(p.name.replacingOccurrences(of: "\"", with: "'"))\","
        + "\"running\":\(p.isRunning),\"in\":\(p.isRunningInput),\"out\":\(p.isRunningOutput)}"
    }.joined(separator: ",")
    print("[\(items)]")
    exit(0)
}

say("==== dazzle audio-source discovery ====")
say("macOS \(ProcessInfo.processInfo.operatingSystemVersionString)")
say("")
say("--- CoreAudio process objects (\(procs.count)) ---")
say("PLAYERS = isRunning OUTPUT=true (actually producing audio now):")
say("")
for p in procs.sorted(by: { $0.isRunningOutput && !$1.isRunningOutput }) {
    let flags = [p.isRunning ? "running" : nil,
                 p.isRunningInput ? "input" : nil,
                 p.isRunningOutput ? "OUTPUT" : nil].compactMap { $0 }.joined(separator: ",")
    let star = p.isRunningOutput ? ">>>" : "   "
    say("\(star) pid=\(p.pid) [\(flags)] \(p.name)  (\(p.bundleID))")
}
say("")
say("--- ScreenCaptureKit shareable content ---")
let sck = enumSCKApps() // sync; the enumSCKApps body already blocks on a semaphore
for l in sck.apps { say(l) }
if sck.tccDenied { exit(2) }
exit(0)

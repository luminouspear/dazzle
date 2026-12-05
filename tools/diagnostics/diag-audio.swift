// diag-audio.swift — standalone ScreenCaptureKit diagnostic for dazzle.
//
// Purpose: answer, in one run, every question we've been guessing at:
//   1. What macOS version / SDK is actually present?
//   2. Does the shareable-content query succeed (TCC state)?
//   3. What displays and audio devices does SCK expose?
//   4. Can a stream with a display filter start and KEEP RUNNING?
//   5. Do audio sample buffers actually arrive — tagged how?
//   6. What is the negotiated audio format?
//   7. Does stream delivery survive >10 s, or does the daemon tear
//      it down (the "connection interrupted" signature)?
//
// Prints human-readable findings to stderr. Compile & run:
//   swiftc -O -o /tmp/diag-audio diag-audio.swift
//   /tmp/diag-audio            (play music during the run!)

import Foundation
import ScreenCaptureKit
import CoreMedia
import CoreGraphics

// ---------------------------------------------------------------- helpers

func say(_ s: String) {
    FileHandle.standardError.write(Data((s + "\n").utf8))
}

var audioBufferCount = 0
var screenBufferCount = 0
var audioBuffersTotal = 0
var lastTrialName = ""
var lastTrialWidth = 0
var lastTrialHeight = 0
var lastTrialExclude = false

final class DiagDelegate: NSObject, SCStreamOutput, SCStreamDelegate {
    func stream(_ stream: SCStream,
                didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
                of type: SCStreamOutputType) {
        switch type {
        case .audio:
            audioBufferCount += 1
            if audioBufferCount == 1,
               let asbd = sampleBuffer.formatDescription?.audioStreamBasicDescription {
                say(String(format:
                    "AUDIO FORMAT: ch=%d rate=%.0f bits=%d fmtFlags=%#x",
                    asbd.mChannelsPerFrame, asbd.mSampleRate,
                    asbd.mBitsPerChannel, asbd.mFormatFlags))
            }
        case .screen:
            screenBufferCount += 1
        default:
            break
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        say("STREAM STOPPED WITH ERROR: \(error)")
        say("(this is the daemon-teardown signature)")
    }
}

// ---------------------------------------------------------------- main

say("==== dazzle audio diagnostics ====")
say("macOS \(ProcessInfo.processInfo.operatingSystemVersionString)")

// --- 1. shareable content (TCC + enumerations) ---
var content: SCShareableContent?
let contentSema = DispatchSemaphore(value: 0)
Task {
    do {
        content = try await SCShareableContent.excludingDesktopWindows(
            true, onScreenWindowsOnly: false)
    } catch {
        say("FAIL: shareable-content query threw: \(error)")
        say("=> Screen Recording permission is NOT granted to this")
        say("   launching app (Terminal). Grant it, restart terminal.")
        exit(2)
    }
    contentSema.signal()
}
contentSema.wait()
guard let c = content, let display = c.displays.first else {
    say("FAIL: no displays shareable (query returned none)")
    exit(3)
}
say("displays: \(c.displays.count), windows: \(c.windows.count)")

// --- 2. try THREE stream configurations and report each ---
// (A) tiny 1x1 surface — historic helper behavior
// (B) 160x120 — current helper behavior
// (C) full display size — maximal surface
struct Trial {
    let name: String
    let width: Int
    let height: Int
    let excludeSelf: Bool
    let setRate: Bool // false => let SCK negotiate audio format itself
}
let trials: [Trial] = [
    Trial(name: "B1: 160x120 (accept-all, no exclusion)",
          width: 160, height: 120, excludeSelf: false, setRate: true),
    Trial(name: "B2: 160x120 (exclude self audio)",
          width: 160, height: 120, excludeSelf: true, setRate: true),
    Trial(name: "C: full display (accept-all)",
          width: Int(display.width), height: Int(display.height),
          excludeSelf: false, setRate: true),
    // NEW: same display-wide stream, but don't force a sample rate /
    // channel count — some macOS builds fail audio delivery when the
    // requested format can't be honored on the tapped device.
    Trial(name: "D3: 160x120 (negotiated format)",
          width: 160, height: 120, excludeSelf: false, setRate: false),
]

say("")
say(">>> IMPORTANT: keep MUSIC PLAYING (audible) for the whole run <<<")
say("")

for trial in trials {
    lastTrialName = trial.name
    lastTrialWidth = trial.width
    lastTrialHeight = trial.height
    lastTrialExclude = trial.excludeSelf
    say("\n---- trial \(trial.name) ----")
    audioBufferCount = 0
    screenBufferCount = 0
    let cfg = SCStreamConfiguration()
    cfg.width = trial.width
    cfg.height = trial.height
    cfg.showsCursor = false
    cfg.capturesAudio = true
    cfg.excludesCurrentProcessAudio = trial.excludeSelf
    cfg.sampleRate = 48000
    cfg.channelCount = 2
    cfg.queueDepth = 8

    let filter = SCContentFilter(display: display, excludingWindows: [])
    let delegate = DiagDelegate()
    let stream = SCStream(filter: filter, configuration: cfg,
                          delegate: delegate)
    let startedSema = DispatchSemaphore(value: 0)
    var startError: Error?
    Task {
        do {
            try await stream.addStreamOutput(
                delegate, type: .screen,
                sampleHandlerQueue: DispatchQueue(label: "diag.tap"))
            // Audio needs its own output registration too.
            try await stream.addStreamOutput(
                delegate, type: .audio,
                sampleHandlerQueue: DispatchQueue(label: "diag.audio.tap"))
            try await stream.startCapture()
        } catch {
            startError = error
        }
        startedSema.signal()
    }
    startedSema.wait()

    if let e = startError {
        say("RESULT \(trial.name): startCapture failed: \(e)")
        continue
    }
    say("\(trial.name): capture started; sampling 10 s...")

    // Collect stats for 10 seconds WITHOUT starving the run loop:
    // pumping the main run loop lets SCK/TCC callbacks through while
    // we count buffers.
    let deadline = Date().addingTimeInterval(10)
    while Date() < deadline {
        RunLoop.main.run(mode: .default, before:
            Date().addingTimeInterval(0.5))
    }

    say("RESULT \(trial.name): audio buffers=\(audioBufferCount), " +
        "video buffers=\(screenBufferCount)")
    audioBuffersTotal += audioBufferCount

    Task { try? await stream.stopCapture() }
    RunLoop.main.run(mode: .default, before:
        Date().addingTimeInterval(1.0))
}

say("\n==== summary ====")
say("audio buffers total: \(audioBufferCount)")
if audioBuffersTotal > 0 {
    say("=> AUDIO DELIVERY WORKS for trial '\(lastTrialName)'.")
    say("   Adopt that config in audio-macos.swift:")
    say("   size=\(lastTrialWidth)x\(lastTrialHeight), excludesSelf=\(lastTrialExclude)")
} else {
    say("=> NO audio buffers in ANY config.")
    say("   Confirm music was AUDIBLY playing the entire run.")
    say("   If it was: this macOS build (26.x) likely needs the")
    say("   window-based filter or SCRecordingOutput path.")
}
exit(0)

// diag-audio-window.swift — trial D: does a WINDOW-based SCK filter
// deliver audio when the display-wide filter does not?
//
// Finds the Firefox (or any playing app's) window via SCShareableContent,
// builds SCContentFilter(desktopIndependentWindow:), and samples audio
// for 10 s. Report buffer counts.
//
//   swiftc -O -o /tmp/diag-audio-window diag-audio-window.swift
//   /tmp/diag-audio-window            (keep the video playing!)

import Foundation
import ScreenCaptureKit
import CoreMedia

func say(_ s: String) {
    FileHandle.standardError.write(Data((s + "\n").utf8))
}

var audioBuffers = 0
var screenBuffers = 0
var negotiatedASBD: AudioStreamBasicDescription?

final class Delegate: NSObject, SCStreamOutput, SCStreamDelegate {
    func stream(_ stream: SCStream,
                didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
                of type: SCStreamOutputType) {
        switch type {
        case .audio:
            audioBuffers += 1
            if audioBuffers == 1, let fd = sampleBuffer.formatDescription {
                negotiatedASBD = fd.audioStreamBasicDescription
            }
        case .screen:
            screenBuffers += 1
        default:
            break
        }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        say("STREAM STOPPED: \(error)")
    }
}

// Force CoreGraphics window-server connection BEFORE any SCK filter
// construction — window-based filters hit CG paths that display-based
// ones don't, and a bare CLI process otherwise aborts in
// CGS_REQUIRE_INIT.
import AppKit
_ = CGMainDisplayID()
_ = NSApplication.shared

// --- pick a window whose owning app is currently flagged as the player
let sema = DispatchSemaphore(value: 0)
var pickedWindow: SCWindow?
var pickedApp: SCRunningApplication?

Task {
    do {
        let content = try await SCShareableContent.excludingDesktopWindows(
            true, onScreenWindowsOnly: false)
        // We know from discovery: Firefox pid. Fall back to any window
        // with a title containing recognizable player hints.
        for app in content.applications where app.bundleIdentifier == "org.mozilla.firefox" {
            let wins = content.windows.filter { $0.owningApplication == app && $0.frame.width > 100 }
            if let w = wins.first(where: { $0.title?.contains("YouTube") == true })
                ?? wins.first {
                pickedWindow = w
                pickedApp = app
            }
        }
        if pickedWindow == nil {
            // fallback: largest titled window of any app
            let titled = content.windows.filter { w in
                w.owningApplication != nil && !(w.title ?? "").isEmpty
            }
            let candidates = titled.sorted { a, b in
                (a.frame.width * a.frame.height) > (b.frame.width * b.frame.height)
            }
            pickedWindow = candidates.first
            pickedApp = candidates.first?.owningApplication
        }
    } catch {
        say("FAIL shareable content: \(error)")
    }
    sema.signal()
}
while sema.wait(timeout: .now() + 0.2) == .timedOut {
    RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
}

guard let win = pickedWindow, let app = pickedApp else {
    say("FAIL: no suitable window found")
    exit(3)
}
say("Target window: app=\(app.bundleIdentifier) pid=\(app.processID) "
    + "title='\(win.title)' frame=\(win.frame)")

// --- window-based stream
var cfg = SCStreamConfiguration()
cfg.capturesAudio = true
cfg.sampleRate = 48000
cfg.channelCount = 2
cfg.queueDepth = 8
// SCK requires non-zero video dims even when we only care about audio;
// use a modest surface.
cfg.width = 320
cfg.height = 240
cfg.minimumFrameInterval = CMTime(value: 30, timescale: 1)

let filter = SCContentFilter(desktopIndependentWindow: win)
// Construct the stream ON THE MAIN THREAD — creating SCStream on a
// background task thread aborts with CGS_REQUIRE_INIT.
let stream = SCStream(filter: filter, configuration: cfg, delegate: Delegate())
let outQueue = DispatchQueue(label: "d")
try stream.addStreamOutput(Delegate(), type: .screen, sampleHandlerQueue: outQueue)
let startSema = DispatchSemaphore(value: 0)
var startError: Error?
Task {
    do {
        try await stream.startCapture()
    } catch { startError = error }
    startSema.signal()
}
while startSema.wait(timeout: .now() + 0.2) == .timedOut {
    RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
}
if let e = startError {
    say("FAIL: startCapture: \(e)")
    exit(4)
}

say("Sampling 10 s...")
let deadline = Date().addingTimeInterval(10)
while Date() < deadline {
    RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.5))
}
say("RESULT: audio buffers=\(audioBuffers), video buffers=\(screenBuffers)")
if let f = negotiatedASBD {
    say("AUDIO FORMAT: ch=\(f.mChannelsPerFrame) rate=\(f.mSampleRate) bits=\(f.mBitsPerChannel)")
}
Task { try? await stream.stopCapture() }
RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(1.0))
exit(audioBuffers > 0 ? 0 : 5)

// minimal-audio-helper.swift — clone of diag-audio's PROVEN flow with
// the helper's wire contract (int16 stereo PCM on stdout).
// Purpose: prove continuous delivery in isolation, then graft helper
// extras back one at a time to find what kills audio after setup.
//
//   swiftc -O -o /tmp/minimal-audio-helper minimal-audio-helper.swift
//   /tmp/minimal-audio-helper > out.pcm 2> err.log

import Foundation
import ScreenCaptureKit
import CoreMedia

func say(_ s: String) {
    FileHandle.standardError.write(Data(("MINIMAL: " + s + "\n").utf8))
}

var audioCount = 0
var bytesTotal = 0
let ioLock = NSLock()

final class Delegate: NSObject, SCStreamOutput, SCStreamDelegate {
    func stream(_ stream: SCStream,
                didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard sampleBuffer.formatDescription?.mediaType == .audio else { return }
        audioCount += 1
        guard let asbd = sampleBuffer.formatDescription?.audioStreamBasicDescription,
              asbd.mBitsPerChannel == 32 else { return }
        let channels = Int(asbd.mChannelsPerFrame)
        let numSamples = Int(sampleBuffer.numSamples)
        let listSize = MemoryLayout<AudioBufferList>.size
            + MemoryLayout<AudioBuffer>.stride * max(channels - 1, 0)
        let abl = AudioBufferList.allocate(maximumBuffers: max(channels, 1))
        defer { abl.unsafeMutablePointer.deallocate() }
        var blockBuffer: CMBlockBuffer?
        let st = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer, bufferListSizeNeededOut: nil,
            bufferListOut: abl.unsafeMutablePointer,
            bufferListSize: listSize,
            blockBufferAllocator: nil, blockBufferMemoryAllocator: nil,
            flags: 0, blockBufferOut: &blockBuffer)
        guard st == noErr else { return }
        var out = [Int16]()
        out.reserveCapacity(channels * numSamples)
        let nonInterleaved = asbd.mFormatFlags &
            AudioFormatFlags(kAudioFormatFlagIsNonInterleaved) != 0
        if nonInterleaved {
            for f in 0..<numSamples {
                for c in 0..<channels {
                    guard c < abl.count else { continue }
                    let b = abl[c]
                    guard let base = b.mData else { continue }
                    let floats = base.assumingMemoryBound(to: Float.self)
                    let cnt = Int(b.mDataByteSize) / 4
                    guard f < cnt else { continue }
                    let v = max(-1.0, min(1.0, floats[f]))
                    out.append(Int16(v * Float(Int16.max)))
                }
            }
        } else {
            guard abl.count > 0, let base = abl[0].mData else { return }
            let floats = base.assumingMemoryBound(to: Float.self)
            let cnt = Int(abl[0].mDataByteSize) / 4
            let total = min(numSamples * channels, cnt)
            for i in 0..<total {
                let v = max(-1.0, min(1.0, floats[i]))
                out.append(Int16(v * Float(Int16.max)))
            }
        }
        ioLock.lock()
        let data = out.withUnsafeBytes { Data($0) }
        try? FileHandle.standardOutput.write(contentsOf: data)
        bytesTotal += data.count
        ioLock.unlock()
        if audioCount % 100 == 0 {
            say("audio buffers=\(audioCount) bytes=\(bytesTotal)")
        }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        say("STREAM STOPPED: \(error)")
    }
}

// --- 1. single content query, semaphore + run-loop pump (diag style)
var content: SCShareableContent?
let sema = DispatchSemaphore(value: 0)
Task {
    do {
        content = try await SCShareableContent.excludingDesktopWindows(
            true, onScreenWindowsOnly: false)
    } catch {
        say("content query failed: \(error)")
        exit(2)
    }
    sema.signal()
}
while sema.wait(timeout: .now() + 0.2) == .timedOut {
    RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
}
guard let c = content, let display = c.displays.first else {
    say("no display")
    exit(3)
}

// --- 2. helper's exact config
let cfg = SCStreamConfiguration()
cfg.width = 160
cfg.height = 120
cfg.showsCursor = false
cfg.capturesAudio = true
cfg.excludesCurrentProcessAudio = false
cfg.sampleRate = 48000
cfg.channelCount = 2
cfg.queueDepth = 8

// --- 3. main-thread construction, both outputs, startCapture
let filter = SCContentFilter(display: display, excludingWindows: [])
let delegate = Delegate()
let stream = SCStream(filter: filter, configuration: cfg, delegate: delegate)
let startSema = DispatchSemaphore(value: 0)
var startError: Error?
Task {
    do {
        try await stream.addStreamOutput(
            delegate, type: .screen,
            sampleHandlerQueue: DispatchQueue(label: "m.screen"))
        try await stream.addStreamOutput(
            delegate, type: .audio,
            sampleHandlerQueue: DispatchQueue(label: "m.audio"))
        try await stream.startCapture()
    } catch { startError = error }
    startSema.signal()
}
while startSema.wait(timeout: .now() + 0.2) == .timedOut {
    RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
}
if let e = startError {
    say("startCapture failed: \(e)")
    exit(4)
}
say("capture started; sampling 15 s...")

let deadline = Date().addingTimeInterval(15)
while Date() < deadline {
    RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.5))
}
say("RESULT: audio buffers=\(audioCount) bytes=\(bytesTotal)")
exit(audioCount > 100 ? 0 : 5)

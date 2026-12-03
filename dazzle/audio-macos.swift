// dazzle/audio-macos.swift
// ScreenCaptureKit audio-capture helper for dazzle.
//
// Captures SYSTEM audio (not microphone) via ScreenCaptureKit — the
// only Apple-sanctioned route to loopback-style capture on macOS —
// and writes raw PCM int16 stereo little-endian frames to stdout,
// the same wire format dazzle's Linux backend (parec/pw-record)
// produces, so the Python side can share one pipe-pumping pipeline.
//
// USAGE:
//   dazzle_audio [--rate N] [--app-only] [--verbose]
//     --rate N     Requested sample rate (default 48000)
//     --app-only   Capture audio EXCEPT this process's own output
//                  (set by dazzle to avoid self-feedback)
//     --verbose    Log device/stream events to stderr
//
// EXIT CODES (contract with audio.py):
//   0  clean shutdown (SIGTERM/SIGINT/EOF on stdout)
//   2  Screen Recording permission NOT granted — the Python side
//      should tell the user to approve it in System Settings ->
//      Privacy & Security -> Screen Recording and RESTART dazzle.
//   3  macOS version too old (ScreenCaptureKit requires 13.0+)
//   4  other fatal error (stream creation/publishing failed)
//
// PERMISSION NOTES:
//   - ScreenCaptureKit audio capture triggers the Screen Recording
//     TCC prompt. Until granted, SCGetShareableContent errors with
//     "the operation couldn't be completed" / kActivityDenied.
//   - TCC grants apply on NEXT LAUNCH for unsigned/ad-hoc binaries:
//     after approving, the user must restart dazzle. Exit code 2
//     makes this diagnosable from the Python side.
//
// BUILD (universal binary for bundling):
//   swiftc -O -o dazzle_audio dazzle_audio.swift
//   lipo -create -output dazzle_audio \
//     dazzle_audio.arm64 dazzle_audio.x86_64
//   (build each arch slice with -target arm64-apple-macos13 /
//    -target x86_64-apple-macos13)

import Foundation
import ScreenCaptureKit

// ---- wire-format constants (must match dazzle's audio.py) ----
let CHANNELS: Int = 2
let BYTES_PER_SAMPLE: Int = 2          // Int16 little-endian
let DEFAULT_SAMPLE_RATE: Int = 48000

// ---- behavior toggles (module-level so the stream delegate sees
//      them without threading config through closures) ----
var verboseLogging = false
var excludeSelfAudio = false

// -----------------------------------------------------------------------------
// Stream delegate: receives audio buffers, converts to int16, writes stdout.
// -----------------------------------------------------------------------------

final class AudioTapDelegate: NSObject, SCStreamOutput, SCStreamDelegate {

    // Serialize writes so concurrent CMSampleBuffer deliveries can't
    // interleave partial frames on stdout.
    private let ioLock = NSLock()
    private var wroteHeader = false
    private var isRunning = true

    func stream(_ stream: SCStream,
                didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard type == .screen else { return }
        guard isRunning else { return }

        // First buffer: announce the negotiated format so the Python
        // side can validate (or resample) if it differs from the request.
        if !wroteHeader {
            wroteHeader = true
            if let asbd = sampleBuffer.formatDescription?.audioStreamBasicDescription {
                let msg = String(format: "AUDIOMACOS: format ch=%d rate=%.0f bits=%d\n",
                                 asbd.mChannelsPerFrame,
                                 asbd.mSampleRate,
                                 asbd.mBitsPerChannel)
                FileHandle.standardError.write(msg.data(using: .utf8)!)
            }
        }

        guard let samples = AudioSamples.int16(from: sampleBuffer) else {
            return        // malformed/empty buffer: skip silently
        }
        ioLock.lock()
        defer { ioLock.unlock() }
        guard isRunning else { return }

        // Blocking write: if the Python side stops reading (app frozen
        // mid-quit) the 64 KiB pipe buffer fills and this thread parks
        // instead of leaking a runaway writer.
        let data = samples.withUnsafeBytes { Data($0) }
        _ = try? FileHandle.standardOutput.write(data)
    }

    func stop() {
        ioLock.lock()
        isRunning = false
        ioLock.unlock()
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        // Stream died (route change, sleep/wake...). Log and let the
        // main loop decide: it exits 4 so Python's retry logic rebuilds.
        if verboseLogging {
            FileHandle.standardError.write(
                Data("AUDIOMACOS: stream stopped: \(error.localizedDescription)\n".utf8))
        }
        exit(4)
    }
}

// -----------------------------------------------------------------------------
// PCM conversion: CMFormatDescription/CMSampleBuffer -> interleaved int16.
// -----------------------------------------------------------------------------

enum AudioSamples {

    /// Convert a CMSampleBuffer of Float32 (non-interleaved or
    /// interleaved) audio into interleaved little-endian int16 stereo.
    /// Returns nil for buffers we can't interpret (rare; skipped).
    static func int16(from sampleBuffer: CMSampleBuffer) -> [Int16]? {
        guard let formatDesc = sampleBuffer.formatDescription,
              let asbd = formatDesc.audioStreamBasicDescription,
              let numSamples = sampleBuffer.numSamples,
              numSamples > 0,
              let bufList = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
                  sampleBuffer,
                  bufferListSizeNeededOut: nil,
                  bufferListOut: nil,
                  bufferListSize: 0,
                  blockBufferAlloction: nil,
                  blockBuffer: nil,
                  blockBufferSizeOut: nil)
        else { return nil }
        // The simple path: ScreenCaptureKit delivers native-endian
        // Float32. De-interleave manually — avoids AVAudioEngine
        // machinery entirely.
        return int16(from: sampleBuffer, asbd: asbd, numSamples: Int(numSamples))
    }

    static func int16(from sampleBuffer: CMSampleBuffer,
                      asbd: AudioStreamBasicDescription,
                      numSamples: Int) -> [Int16]? {
        var blockBuffer: CMBlockBuffer?
        var status = noErr
        var list = AudioBufferList(
            mNumberBuffers: 1,
            mBuffers: AudioBuffer(mNumberChannels: 0, mDataByteSize: 0, mData: nil))

        status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: &list,
            bufferListSize: MemoryLayout<AudioBufferList>.size,
            blockBufferAlloction: nil,
            blockBuffer: &blockBuffer,
            blockBufferSizeOut: nil)
        guard status == noErr else { return nil }

        let channels = Int(asbd.mChannelsPerFrame)
        let nonInterleaved = asbd.mFormatFlags &
            AudioFormatFlags(kAudioFormatFlagIsNonInterleaved) != 0

        // Build one flat interleaved [Int16] of channel* frames.
        var out = [Int16]()
        out.reserveCapacity(channels * numSamples)

        if nonInterleaved {
            // Buffer i holds ALL frames of channel i.
            for f in 0..<numSamples {
                for c in 0..<channels {
                    guard c < Int(list.mNumberBuffers) else { continue }
                    let b = list.mBuffers[c]
                    guard let base = b.mData else { continue }
                    let floats = base.bindMemory(to: Float.self, capacity: Int(b.mDataByteSize) / 4)
                    let idx = f    // stride 1 within a channel plane
                    guard idx < floats.count else { continue }
                    out.append(int16FromFloat(floats[idx]))
                }
            }
        } else {
            // Interleaved: one buffer, channels values per frame.
            let b = list.mBuffers[0]
            guard let base = b.mData else { return nil }
            let floats = base.bindMemory(to: Float.self, capacity: Int(b.mDataByteSize) / 4)
            let total = min(numSamples * channels, floats.count)
            for i in 0..<total {
                out.append(int16FromFloat(floats[i]))
            }
        }
        return out
    }

    /// Clamp to [-1,1] and scale to int16 range.
    private static func int16FromFloat(_ f: Float) -> Int16 {
        let clamped = max(-1.0, min(1.0, f))
        return Int16(clamped * Float(Int16.max))
    }
}

// -----------------------------------------------------------------------------
// Stream construction and main loop.
// -----------------------------------------------------------------------------

func buildStreamConfiguration(sampleRate: Int) -> SCStreamConfiguration {
    let cfg = SCStreamConfiguration()
    // Audio-only capture: width/height minimum required by API.
    cfg.width = 2
    cfg.height = 2
    cfg.capturesAudio = true
    cfg.excludesCurrentProcessAudio = excludeSelfAudio
    cfg.sampleRate = sampleRate
    cfg.channelCount = CHANNELS
    // Signal silenced rather than dribbling sparse buffers.
    cfg.minimumInterval = CMTime(value: 0, timescale: 0)  // default pacing
    return cfg
}

func checkPermissionOrExit() {
    // SCGetShareableContent is the canary: without Screen Recording
    // permission it fails; with it, the system content list is populated.
    SCGetShareableContent(excludeDesktopWindows: true,
                          onScreenWindowsOnly: false) { content, error in
        if error != nil || content == nil {
            if verboseLogging {
                FileHandle.standardError.write(
                    Data("AUDIOMACOS: permission probe failed: \(String(describing: error))\n".utf8))
            }
            exit(2)
        }
    }
    // The probe is async: wait briefly for the callback to resolve.
    // If it completes without exiting, permission is (probably) fine.
    Thread.sleep(forTimeInterval: 1.5)
}

func run(sampleRate: Int) -> Int32 {
    // 1. Permission gate.
    checkPermissionOrExit()

    // 2. Find a capturable display (SCK requires a display filter even
    //    for audio-only streams — a hardcoded display id via CGGetOnlineDisplayList).
    var onlineDisplays = [CGDisplay]()
    guard let displayList = CGGetOnlineDisplayList(16, nil, nil) else {
        return 4
    }
    onlineDisplays = displayList
    guard let firstDisplay = onlineDisplays.first else {
        FileHandle.standardError.write(
            Data("AUDIOMACOS: no display found\n".utf8))
        return 4
    }
    let filter = SCContentFilter(display: firstDisplay, excludingWindows: [])

    // 3. Build and start the stream.
    let cfg = buildStreamConfiguration(sampleRate: sampleRate)
    let delegate = AudioTapDelegate()
    let sema = DispatchSemaphore(value: 0)
    var createError: Error?

    SCGetShareableContent(excludeDesktopWindows: true,
                          onScreenWindowsOnly: false) { content, error in
        if error != nil || content == nil {
            createError = error ?? NSError(domain: "dazzle_audio",
                                           code: 2,
                                           userInfo: [NSLocalizedDescriptionKey: "no shareable content"])
            sema.signal()
            return
        }
        guard let display = content.displays.first(where: { $0.displayID == firstDisplay }) else {
            createError = NSError(domain: "dazzle_audio", code: 4,
                                  userInfo: [NSLocalizedDescriptionKey: "display not shareable"])
            sema.signal()
            return
        }
        let filter2 = SCContentFilter(display: display, excludingWindows: [])
        let stream = SCStream(filter: filter2, configuration: cfg, delegate: delegate)
        stream.addStreamOutput(delegate, type: .screen,
                               sampleHandlerQueue: DispatchQueue(label: "dazzle.audio.tap")) { err in
            if err == nil {
                stream.startCapture { err2 in
                    if verboseLogging && err2 != nil {
                        FileHandle.standardError.write(
                            Data("AUDIOMACOS: startCapture error: \(String(describing: err2))\n".utf8))
                    }
                }
            } else if verboseLogging {
                FileHandle.standardError.write(
                    Data("AUDIOMACOS: addStreamOutput error: \(String(describing: err))\n".utf8))
            }
            sema.signal()
        }
    }
    sema.wait()
    if let e = createError {
        if verboseLogging {
            FileHandle.standardError.write(
                Data("AUDIOMACOS: setup failed: \(e)\n".utf8))
        }
        return 4
    }

    // 4. Park until signaled.
    dispatchMain()
    return 0
}

// -----------------------------------------------------------------------------
// Entry point + signal handling.
// -----------------------------------------------------------------------------

var gSampleRate = DEFAULT_SAMPLE_RATE

func parseArgs() {
    var args = Array(CommandLine.arguments.dropFirst())
    var i = 0
    while i < args.count {
        switch args[i] {
        case "--rate":
            if i + 1 < args.count {
                gSampleRate = Int(args[i + 1]) ?? DEFAULT_SAMPLE_RATE
            }
            i += 1
        case "--app-only":
            excludeSelfAudio = true
        case "--verbose":
            verboseLogging = true
        default:
            break
        }
        i += 1
    }
}

// SIGTERM: exit cleanly (code 0) so the Python parent knows it was a
// deliberate shutdown, not a crash.
signal(SIGTERM) { _ in
    // stdio may be mid-write; force a quick, clean death.
    fflush(stdout)
    exit(0)
}
signal(SIGINT) { _ in exit(0) }

parseArgs()

// macOS version gate: ScreenCaptureKit needs 13.0+.
if ProcessInfo.processInfo.operatingSystemVersion.majorVersion < 13 {
    FileHandle.standardError.write(
        Data("AUDIOMACOS: requires macOS 13+\n".utf8))
    exit(3)
}

exit(run(sampleRate: gSampleRate))

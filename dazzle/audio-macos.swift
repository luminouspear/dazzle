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
//     TCC prompt. Until granted, the shareable-content query errors
//     with "the operation couldn't be completed" / kActivityDenied.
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
import CoreGraphics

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
        // Audio arrives tagged .audio on modern SDKs; early SCK
        // delivered everything tagged .screen. Accept both so the
        // helper works across macOS versions. (Video frames tagged
        // .screen are simply discarded by the conversion below.)
        guard type == .audio || type == .screen else { return }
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
        FileHandle.standardOutput.write(data)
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
              let asbd = formatDesc.audioStreamBasicDescription
        else { return nil }
        let numSamples = Int(sampleBuffer.numSamples)
        guard numSamples > 0 else { return nil }
        // The simple path: ScreenCaptureKit delivers native-endian
        // Float32. De-interleave manually — avoids AVAudioEngine
        // machinery entirely.
        return int16(from: sampleBuffer, asbd: asbd, numSamples: numSamples)
    }

    static func int16(from sampleBuffer: CMSampleBuffer,
                      asbd: AudioStreamBasicDescription,
                      numSamples: Int) -> [Int16]? {
        let channels = Int(asbd.mChannelsPerFrame)
        guard channels > 0 else { return nil }

        var blockBuffer: CMBlockBuffer?
        var status = noErr
        // Allocate an AudioBufferList with room for one buffer per
        // channel plane (non-interleaved delivery needs that much).
        let maxBuffers = max(channels, 1)
        let listSize = MemoryLayout<AudioBufferList>.size
            + MemoryLayout<AudioBuffer>.stride * (maxBuffers - 1)
        let abl = AudioBufferList.allocate(maximumBuffers: maxBuffers)
        defer { abl.unsafeMutablePointer.deallocate() }

        status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: abl.unsafeMutablePointer,
            bufferListSize: listSize,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: 0,
            blockBufferOut: &blockBuffer)
        guard status == noErr else { return nil }

        let nonInterleaved = asbd.mFormatFlags &
            AudioFormatFlags(kAudioFormatFlagIsNonInterleaved) != 0

        // Build one flat interleaved [Int16] of channel* frames.
        var out = [Int16]()
        out.reserveCapacity(channels * numSamples)

        if nonInterleaved {
            // Buffer i holds ALL frames of channel i.
            for f in 0..<numSamples {
                for c in 0..<channels {
                    guard c < abl.count else { continue }
                    let b = abl[c]
                    guard let base = b.mData else { continue }
                    let floats = base.assumingMemoryBound(to: Float.self)
                    let floatCount = Int(b.mDataByteSize) / 4
                    let idx = f    // stride 1 within a channel plane
                    guard idx < floatCount else { continue }
                    out.append(int16FromFloat(floats[idx]))
                }
            }
        } else {
            // Interleaved: one buffer, channels values per frame.
            guard abl.count > 0, let base = abl[0].mData else { return nil }
            let floats = base.assumingMemoryBound(to: Float.self)
            let floatCount = Int(abl[0].mDataByteSize) / 4
            let total = min(numSamples * channels, floatCount)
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
    // Audio-only capture, but SCK still requires a coherent capture
    // surface: a 2x2 pixel filter gets the stream connection torn
    // down ("application connection being interrupted") on newer
    // macOS. width/height must be a valid rect; the (tiny) video
    // payload is simply discarded by our delegate — we consume only
    // the audio tap.
    cfg.width = 160
    cfg.height = 120
    cfg.showsCursor = false
    cfg.capturesAudio = true
    cfg.excludesCurrentProcessAudio = excludeSelfAudio
    cfg.sampleRate = sampleRate
    cfg.channelCount = CHANNELS
    // Deliver audio promptly instead of batching sparse buffers.
    cfg.queueDepth = 8
    return cfg
}

func logStderr(_ msg: String) {
    if verboseLogging {
        FileHandle.standardError.write(Data(("AUDIOMACOS: " + msg + "\n").utf8))
    }
}

func checkPermissionOrExit(completion: @escaping (Error?) -> Void) {
    // The shareable-content query is the canary: without Screen
    // Recording permission it throws; with it, the content list is
    // populated. (Newer SDKs expose only the async/throws form.)
    //
    // Robustness notes:
    //  - The query can fail TRANSIENTLY (launchd registration lag,
    //    system under load) even when permission is granted.
    //  - Error -3801 ("user declined TCC") ALSO fires when the user
    //    clicks "Open System Preferences" on the prompt — macOS tears
    //    down the dialog and SCK reports a decline even though the
    //    user is mid-approval. So on failure we re-probe patiently
    //    for up to ~90 s before concluding the grant is absent.
    //
    // CRITICAL: this never blocks the main thread. SCK/TCC deliver
    // their async results via the main queue/run loop; blocking the
    // main thread on a semaphore starves that queue and the probe
    // never completes (observed as a silent hang). The result is
    // delivered via `completion` instead.
    Task {
        var lastError: Error? = nil
        var attempt = 0
        while attempt < 18 {
            do {
                _ = try await SCShareableContent.excludingDesktopWindows(
                    true, onScreenWindowsOnly: false)
                lastError = nil
                break
            } catch {
                lastError = error
                attempt += 1
                // Sleep between attempts. Using Task.sleep keeps the
                // cooperative pool unblocked; the main thread is never
                // held, so the main queue keeps servicing callbacks.
                try? await Task.sleep(nanoseconds: 5_000_000_000)
            }
        }
        completion(lastError)
    }
}

func run(sampleRate: Int) -> Never {
    // Everything (permission probe, stream setup) runs inside one
    // async chain; the main thread goes straight to dispatchMain()
    // so the main run loop can deliver SCK/TCC callbacks.

    // 1. Permission gate (async; exits 2 on standing denial).
    checkPermissionOrExit { probeError in
        if let err = probeError {
            logStderr("permission probe failed: \(err)")
            exit(2)
        }
        logStderr("permission OK")

        // 2. Build and start the stream. SCK requires a display
        //    filter even for audio-only streams, so we take the first
        //    shareable display from the content query.
        let cfg = buildStreamConfiguration(sampleRate: sampleRate)
        let delegate = AudioTapDelegate()
        Task {
            do {
                let content = try await SCShareableContent.excludingDesktopWindows(
                    true, onScreenWindowsOnly: false)
                guard let display = content.displays.first else {
                    logStderr("no shareable display")
                    exit(4)
                }
                let filter = SCContentFilter(display: display,
                                             excludingWindows: [])
                let stream = SCStream(filter: filter,
                                      configuration: cfg,
                                      delegate: delegate)
                try await stream.addStreamOutput(
                    delegate, type: .screen,
                    sampleHandlerQueue: DispatchQueue(
                        label: "dazzle.audio.tap"))
                try await stream.startCapture()
                logStderr("capture started")
            } catch {
                logStderr("setup failed: \(error)")
                exit(4)
            }
        }
    }

    // 3. Park; the main run loop services SCK/TCC callbacks.
    dispatchMain()
}

// -----------------------------------------------------------------------------
// Entry point + signal handling.
// -----------------------------------------------------------------------------

var gSampleRate = DEFAULT_SAMPLE_RATE

func parseArgs() {
    let args = Array(CommandLine.arguments.dropFirst())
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

run(sampleRate: gSampleRate)   // never returns
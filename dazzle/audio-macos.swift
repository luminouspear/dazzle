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
import AVFoundation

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
    // Diagnostics: count arrivals by tag and writes, reported once
    // per second from the main loop.
    static var audioArrivals = 0
    static var screenArrivals = 0
    static var otherArrivals = 0
    static var bytesWritten = 0
    static var diagLogged = 0
    static var failLogged = 0

    static func snapshotLine() -> String {
        return String(format: "AUDIOMACOS: stats arrivals audio=%d screen=%d other=%d bytes=%d\n",
                      audioArrivals, screenArrivals, otherArrivals, bytesWritten)
    }

    func stream(_ stream: SCStream,
                didOutputSampleBuffer sampleBuffer: CMSampleBuffer,
                of type: SCStreamOutputType) {
        switch type {
        case .audio: AudioTapDelegate.audioArrivals += 1
        case .screen: AudioTapDelegate.screenArrivals += 1
        default: AudioTapDelegate.otherArrivals += 1
        }
        // Per-second-ish progress line (verbose): emitted from the
        // delegate itself every 50 arrivals — GCD timers proved
        // unreliable inside the SCK-serving process.
        if verboseLogging, (AudioTapDelegate.audioArrivals
                + AudioTapDelegate.screenArrivals) % 50 == 0 {
            FileHandle.standardError.write(
                Data(AudioTapDelegate.snapshotLine().utf8))
        }
        // Diagnostic: log first 5 audio-ASBD buffers seen (tag &
        // sample count) to understand trickle throughput.
        if verboseLogging, AudioTapDelegate.diagLogged < 5,
           sampleBuffer.formatDescription?.mediaType == .audio {
            AudioTapDelegate.diagLogged += 1
            let ns = sampleBuffer.numSamples
            let sz = CMSampleBufferGetTotalSampleSize(sampleBuffer)
            let line = String(
                "AUDIOMACOS: audio buffer #\(AudioTapDelegate.diagLogged): "
                + "tag=\(type == .audio ? "audio" : "screen") "
                + "numSamples=\(ns) totalBytes=\(sz)\n")
            FileHandle.standardError.write(Data(line.utf8))
        }
        // Modern SCK tags audio .audio and video .screen; only very
        // old SDKs delivered everything tagged .screen. Converting
        // video buffers through the audio path starves the audio
        // delivery queue (observed: 60fps of 160x120 frames hogging
        // the sample handler). So: video is counted and dropped, and
        // audio is accepted whichever tag it carries.
        if type == .screen {
            // Legacy macOS (< ~12.3) delivered audio tagged .screen
            // and never .audio; on those, audio samples have an audio
            // ASBD while video buffers don't — use that to tell them
            // apart instead of the tag.
            guard sampleBuffer.formatDescription?.mediaType == .audio else {
                return
            }
        }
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
            // Diagnostic: why did conversion fail? Log the buffer's
            // geometry for the first several failures.
            if verboseLogging, AudioTapDelegate.diagLogged < 10 {
                AudioTapDelegate.failLogged += 1
                let asbd = sampleBuffer.formatDescription?.audioStreamBasicDescription
                let n = sampleBuffer.numSamples
                let tb = CMSampleBufferGetTotalSampleSize(sampleBuffer)
                let ch = asbd?.mChannelsPerFrame ?? 0
                let bits = asbd?.mBitsPerChannel ?? 0
                let fmt = asbd?.mFormatFlags ?? 0
                let line = "AUDIOMACOS: convert FAIL #\(AudioTapDelegate.failLogged): "
                    + "numSamples=\(n) totalBytes=\(tb) ch=\(ch) bits=\(bits) fmt=\(fmt)\n"
                FileHandle.standardError.write(Data(line.utf8))
            }
            return        // malformed/empty buffer: skip silently
        }
        ioLock.lock()
        defer { ioLock.unlock() }
        guard isRunning else { return }

        /// PCM delivery from ScreenCaptureKit (sample handler queue).
        /// ORPHAN GUARD: if our parent (dazzle's capture worker) dies,
        /// stdout's write end breaks. Writing to a dead pipe raises
        /// EPIPE; catch it and exit immediately instead of blocking
        /// forever on a full pipe nobody drains (observed as orphaned
        /// dazzle_audio processes surviving app quit — the user-visible
        /// "lingering python/helper process" failure).
        do {
            let data = samples.withUnsafeBytes { Data($0) }
            try FileHandle.standardOutput.write(contentsOf: data)
            AudioTapDelegate.bytesWritten += data.count
        } catch {
            exit(0)   // parent gone (or pipe broken): die with the app
        }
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

        // FORMAT-AWARE CONVERSION (2026-12-18): AVCaptureAudioDataOutput
        // delivers whatever native format the device gives it — the
        // audioSettings dict is only a hint. ScreenCaptureKit always
        // hands us Float32, but MIC buffers arrive as int16 (or
        // float32) with the format described in the ASBD. Converting
        // by reinterpreting int16 bytes as Float produced the
        // measured 3-value square wave (rms 0.707) and the
        // "burst then dead" mic fizzle. Branch on the real ASBD.
        let isFloat = (asbd.mFormatFlags
                       & AudioFormatFlags(kAudioFormatFlagIsFloat)) != 0
        let bitsPerChannel = Int(asbd.mBitsPerChannel)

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

        if !isFloat && bitsPerChannel == 16 {
            // INT16 delivery (the mic path): copy samples through.
            // Interleaved buffer: channels values per frame; a
            // non-interleaved one holds a frame run per channel.
            if nonInterleaved {
                for f in 0..<numSamples {
                    for c in 0..<channels {
                        guard c < abl.count else { continue }
                        let b = abl[c]
                        guard let base = b.mData else { continue }
                        let ints = base.assumingMemoryBound(to: Int16.self)
                        let ic = Int(b.mDataByteSize) / 2
                        guard f < ic else { continue }
                        out.append(ints[f])
                    }
                }
            } else {
                guard abl.count > 0, let base = abl[0].mData else {
                    return nil
                }
                let ints = base.assumingMemoryBound(to: Int16.self)
                let ic = Int(abl[0].mDataByteSize) / 2
                let total = min(numSamples * channels, ic)
                for i in 0..<total {
                    out.append(ints[i])
                }
            }
            return out
        }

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
    // macOS 13+: silence our own process's audio contribution. On
    // macOS 12.3–12.x this property doesn't exist; self-audio is not
    // excluded there (SCK had no such capability yet), which only
    // matters when dazzle itself is playing through the captured
    // output — acceptable degradation on those systems.
    if #available(macOS 13.0, *) {
        cfg.excludesCurrentProcessAudio = excludeSelfAudio
    }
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
    //
    // PROMPT-STORM FIX (2026-12-04): the old loop re-probed every 5 s
    // for ~90 s. Every probe makes tccd re-evaluate Screen Capture —
    // and for a freshly re-signed bundle (each rebuild produces a new
    // ad-hoc cdhash) there is never a matching prior grant, so EACH
    // probe raised a FRESH permission dialog: ~18 prompts per spawn,
    // and audio.py respawned every 30 s. Now: probe ONCE. On failure
    // exit 2 immediately; the Python side owns the retry cadence, so
    // the user sees at most one prompt per backoff window. A transient
    // probe failure costs one extra backoff cycle — acceptable.
    Task {
        do {
            _ = try await SCShareableContent.excludingDesktopWindows(
                true, onScreenWindowsOnly: false)
            completion(nil)
        } catch {
            completion(error)
        }
    }
}

func run(sampleRate: Int) -> Never {
    // LINEAR FLOW (2026-12-04 rewrite): the previous structure — probe
    // in a Task whose completion spawned ANOTHER Task for stream setup
    // with DispatchQueue.main.sync inside — silently killed audio
    // delivery after ~2 buffers while screen video kept flowing. The
    // diagnostics (linear flow, run-loop pumping) always received
    // ~500 audio buffers/10 s. This version mirrors the proven
    // minimal-audio-helper.swift flow exactly, keeping the wire
    // contract (int16 stereo PCM on stdout) and exit codes.

    // WINDOW-FIRST DELAY: let dazzle's window appear before TCC draws
    // its prompt (see history note in checkPermissionOrExit).
    Thread.sleep(forTimeInterval: 2.0)

    // 1. Permission gate: ONE shareable-content query as the TCC
    //    canary, awaited by pumping the run loop (never blocking it).
    var probeError: Error?
    let probeSema = DispatchSemaphore(value: 0)
    Task {
        do {
            _ = try await SCShareableContent.excludingDesktopWindows(
                true, onScreenWindowsOnly: false)
        } catch {
            probeError = error
        }
        probeSema.signal()
    }
    while probeSema.wait(timeout: .now() + 0.2) == .timedOut {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
    }
    if let err = probeError {
        logStderr("permission probe failed: \(err)")
        exit(2)
    }
    logStderr("permission OK")

    // 2. Fetch shareable content and build/start the stream. SCK
    //    requires a display filter even for audio-only streams.
    var content: SCShareableContent?
    let contentSema = DispatchSemaphore(value: 0)
    Task {
        do {
            content = try await SCShareableContent.excludingDesktopWindows(
                true, onScreenWindowsOnly: false)
        } catch {
            logStderr("content query failed: \(error)")
            exit(4)
        }
        contentSema.signal()
    }
    while contentSema.wait(timeout: .now() + 0.2) == .timedOut {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
    }
    guard let display = content?.displays.first else {
        logStderr("no shareable display")
        exit(4)
    }

    let cfg = buildStreamConfiguration(sampleRate: sampleRate)
    let delegate = AudioTapDelegate()
    // Construct SCStream ON THE MAIN THREAD — we ARE the main thread
    // here, exactly like the working diagnostics. Building it on a
    // Task's background thread broke the audio tap.
    let filter = SCContentFilter(display: display, excludingWindows: [])
    let stream = SCStream(filter: filter, configuration: cfg,
                          delegate: delegate)

    let startSema = DispatchSemaphore(value: 0)
    var startError: Error?
    Task {
        do {
            try await stream.addStreamOutput(
                delegate, type: .screen,
                sampleHandlerQueue: DispatchQueue(
                    label: "dazzle.audio.screen"))
            // Audio requires its OWN output registration —
            // capturesAudio in the config only enables SCK's audio
            // tap; without this subscription no audio buffers are
            // ever delivered. The .audio output TYPE is macOS 13.0+;
            // on 12.3 audio buffers arrive tagged .screen (the
            // delegate already handles that legacy tagging), so the
            // screen subscription alone is sufficient there.
            if #available(macOS 13.0, *) {
                try await stream.addStreamOutput(
                    delegate, type: .audio,
                    sampleHandlerQueue: DispatchQueue(
                        label: "dazzle.audio.tap"))
            }
            try await stream.startCapture()
        } catch {
            startError = error
        }
        startSema.signal()
    }
    while startSema.wait(timeout: .now() + 0.2) == .timedOut {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
    }
    if let e = startError {
        logStderr("setup failed: \(e)")
        exit(4)
    }
    logStderr("capture started")

    // 3. Park; pump the main run loop so SCK keeps delivering.
    while true {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.5))
    }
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
        case "--mic-probe":
            micProbe()   // never returns
        case "--mic":
            micCapture(sampleRate: gSampleRate)   // never returns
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

// --mic-probe: request microphone permission via AVFoundation and
// exit. Purpose: TCC attaches mic grants to the RESPONSIBLE process.
// When dazzle is Finder/open-launched, the responsible process is the
// app itself; soundcard's AURemoteIO open from a Python worker thread
// never surfaces the TCC prompt in that configuration, so macOS
// silently denies and feeds zeros. Requesting through AVFoundation
// here — from the same bundle-identified process — reliably triggers
// the standard prompt; the grant then covers the app identity and the
// later soundcard open succeeds in every launch mode.
func micProbe() -> Never {
    // AVFoundation import is at file scope below (avf marker).
    AVCaptureDevice.requestAccess(for: .audio) { granted in
        // Always exit 0 with a terse result line; a DENIAL is not an
        // error for the caller (capture will surface it properly).
        FileHandle.standardError.write(
            Data("AUDIOMACOS: mic-probe granted=\(granted)\n".utf8))
        fflush(stderr)
        exit(0)
    }
    // keep the runloop alive until the callback fires (first-run
    // prompt waits for user interaction; long timeout = user reading)
    Thread.sleep(forTimeInterval: 300)
    exit(0)
}

// -----------------------------------------------------------------------------
// Microphone capture (--mic): AVCaptureSession -> int16 PCM on stdout.
//
// WHY THIS EXISTS: soundcard's AURemoteIO mic open, run from a Python
// worker thread inside an `open`/Finder-launched bundle, is silently
// TCC-denied — no prompt, no error, pure zeros (terminal-launched
// inherits the launching terminal's grant and works). AVFoundation's
// request path from this bundle child DOES surface the prompt and,
// once granted, delivers real samples in every launch mode. Wire
// contract mirrors the SCK path exactly: int16 stereo PCM on stdout,
// human diagnostics on stderr, exit 0 on SIGTERM/SIGINT, exit 4 on
// setup failure. Mono devices deliver the same frame on both channels
// (Python side RMS-mixes identical channels harmlessly).
// -----------------------------------------------------------------------------

final class MicDelegate: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    private let ioLock = NSLock()
    private var wroteHeader = false

    func captureOutput(_ output: AVCaptureOutput,
                       didOutput sampleBuffer: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        guard let samples = AudioSamples.int16(from: sampleBuffer) else {
            return
        }
        if !wroteHeader {
            wroteHeader = true
            if let asbd = sampleBuffer.formatDescription?.audioStreamBasicDescription {
                let msg = String(format: "AUDIOMACOS: mic format ch=%d rate=%.0f bits=%d\n",
                                 asbd.mChannelsPerFrame,
                                 asbd.mSampleRate,
                                 asbd.mBitsPerChannel)
                FileHandle.standardError.write(msg.data(using: .utf8)!)
            }
        }
        ioLock.lock()
        defer { ioLock.unlock() }
        do {
            try samples.withUnsafeBytes { buf in
                try FileHandle.standardOutput.write(contentsOf: Data(buf))
            }
        } catch {
            exit(0)   // parent gone: die with the app (orphan guard)
        }
    }
}

func micCapture(sampleRate: Int) -> Never {
    // 1. Permission gate: requestAccess first (surfaces the prompt on
    //    first run; returns immediately when already granted/denied).
    let sema = DispatchSemaphore(value: 0)
    var granted = false
    AVCaptureDevice.requestAccess(for: .audio) { g in
        granted = g
        sema.signal()
    }
    // Pump the main run loop while waiting: the TCC prompt is drawn
    // over the app and needs the loop alive (same pattern as the SCK
    // permission probe — never block the main thread).
    while sema.wait(timeout: .now() + 0.2) == .timedOut {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.2))
    }
    guard granted else {
        logStderr("AUDIOMACOS: microphone permission not granted")
        exit(2)
    }
    logStderr("AUDIOMACOS: microphone permission OK")

    // 2. Device: the default mic (dazzle's auto-pick policy).
    guard let device = AVCaptureDevice.default(for: .audio) else {
        logStderr("AUDIOMACOS: no microphone device found")
        exit(4)
    }
    let input: AVCaptureDeviceInput
    do {
        input = try AVCaptureDeviceInput(device: device)
    } catch {
        logStderr("AUDIOMACOS: cannot open mic: \(error.localizedDescription)")
        exit(4)
    }

    // 3. Session: audio output at the requested rate, mono.
    let session = AVCaptureSession()
    session.beginConfiguration()
    session.sessionPreset = .high
    if session.canAddInput(input) {
        session.addInput(input)
    } else {
        logStderr("AUDIOMACOS: cannot add mic input to session")
        exit(4)
    }
    let output = AVCaptureAudioDataOutput()
    output.audioSettings = [
        AVFormatIDKey: kAudioFormatLinearPCM,
        AVSampleRateKey: Double(sampleRate),
        AVNumberOfChannelsKey: 1,
        AVLinearPCMBitDepthKey: 16,
        AVLinearPCMIsFloatKey: false,
        AVLinearPCMIsBigEndianKey: false,
    ]
    let delegate = MicDelegate()
    let queue = DispatchQueue(label: "dazzle.mic.tap")
    output.setSampleBufferDelegate(delegate, queue: queue)
    if session.canAddOutput(output) {
        session.addOutput(output)
    } else {
        logStderr("AUDIOMACOS: cannot add output to session")
        exit(4)
    }
    session.commitConfiguration()

    // 4. Run until killed (SIGTERM/SIGINT handlers already exit 0).
    session.startRunning()
    logStderr("AUDIOMACOS: mic capture running (%d Hz)".replacingOccurrences(
        of: "%d", with: String(sampleRate)))
    while true {
        RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(0.5))
    }
}

parseArgs()

// macOS version gate: ScreenCaptureKit's AUDIO API (capturesAudio,
// .audio output, sampleRate, channelCount) is macOS 13.0+. Verified
// by compiling at 12.3: four unavailable-symbol errors. 13.0 is the
// helper's true floor.
if #available(macOS 13.0, *) {
    // fine
} else {
    FileHandle.standardError.write(
        Data("AUDIOMACOS: requires macOS 13+\n".utf8))
    exit(3)
}

run(sampleRate: gSampleRate)   // never returns
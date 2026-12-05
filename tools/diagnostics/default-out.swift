// default-out.swift — print the current default system OUTPUT device
//   swiftc -O -o /tmp/default-out default-out.swift && /tmp/default-out
import Foundation
import CoreAudio

var deviceID = AudioDeviceID(0)
var size = UInt32(MemoryLayout<AudioDeviceID>.size)
var addr = AudioObjectPropertyAddress(
    mSelector: kAudioHardwarePropertyDefaultSystemOutputDevice,
    mScope: kAudioObjectPropertyScopeGlobal,
    mElement: kAudioObjectPropertyElementMain)
let st = AudioObjectGetPropertyData(
    AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &deviceID)
if st != noErr { print("ERROR \(st)"); exit(1) }

func getStr(_ sel: AudioObjectPropertySelector, _ id: AudioObjectID) -> String {
    var s: CFString = "" as CFString
    var sz = UInt32(MemoryLayout<CFString>.size)
    var a = AudioObjectPropertyAddress(mSelector: sel,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain)
    guard AudioObjectGetPropertyData(id, &a, 0, nil, &sz, &s) == noErr else { return "?" }
    return s as String
}

var rate: Float64 = 0
var rSize = UInt32(MemoryLayout<Float64>.size)
var rAddr = AudioObjectPropertyAddress(
    mSelector: kAudioDevicePropertyNominalSampleRate,
    mScope: kAudioObjectPropertyScopeGlobal,
    mElement: kAudioObjectPropertyElementMain)
AudioObjectGetPropertyData(deviceID, &rAddr, 0, nil, &rSize, &rate)

print("default output device: \(getStr(kAudioObjectPropertyName, deviceID))")
print("device id: \(deviceID)  nominal rate: \(rate)")

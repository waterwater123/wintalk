import Foundation
import CoreAudio
import AudioToolbox

func log(_ s: String) { FileHandle.standardOutput.write((s + "\n").data(using: .utf8)!) }
func fourCC(_ v: UInt32) -> String {
    let b = [UInt8((v>>24)&0xff), UInt8((v>>16)&0xff), UInt8((v>>8)&0xff), UInt8(v&0xff)]
    return String(bytes: b, encoding: .ascii) ?? "?"
}
func getUID(_ id: AudioObjectID) -> String {
    var a = AudioObjectPropertyAddress(mSelector: kAudioObjectPropertyName, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var cf: Unmanaged<CFString>?; var s = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    let st = withUnsafeMutablePointer(to: &cf) { AudioObjectGetPropertyData(id, &a, 0, nil, &s, $0) }
    if st == noErr, let v = cf { return v.takeRetainedValue() as String }
    return "?"
}
// default output
var outID = AudioObjectID(0)
var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
var s = UInt32(MemoryLayout<AudioObjectID>.size)
AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &s, &outID)

let desc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
desc.uuid = UUID(); desc.name = "DiagTap"; desc.isPrivate = true
log("desc uuid = \(desc.uuid.uuidString)")
var tapID = AudioObjectID(0)
let st1 = AudioHardwareCreateProcessTap(desc, &tapID)
log("tap create st=\(st1) tapID=\(tapID)")

// read back tap UID
var ua = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyUID, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
var cf: Unmanaged<CFString>?; var us = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
let stu = withUnsafeMutablePointer(to: &cf) { AudioObjectGetPropertyData(tapID, &ua, 0, nil, &us, $0) }
log("tap read-back UID st=\(stu) -> \(cf.map { $0.takeRetainedValue() as String } ?? "nil")")

let aggUID = "com.mh.diag.\(UUID().uuidString)"
let dict: [String: Any] = [
    kAudioAggregateDeviceNameKey: "DiagAgg",
    kAudioAggregateDeviceUIDKey: aggUID,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceMainSubDeviceKey: "BuiltInSpeakerDevice",
    kAudioAggregateDeviceSubDeviceListKey: [["uid": "BuiltInSpeakerDevice"]],
    kAudioAggregateDeviceTapListKey: [["uid": desc.uuid.uuidString, "drift": true]],
]
var agg = AudioObjectID(0)
let st2 = AudioHardwareCreateAggregateDevice(dict as CFDictionary, &agg)
log("create agg st=\(st2) id=\(agg)")

// query streams of aggregate
var sa = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioDevicePropertyScopeInput, mElement: kAudioObjectPropertyElementMain)
var ss: UInt32 = 0
let sts = AudioObjectGetPropertyDataSize(agg, &sa, 0, nil, &ss)
log("agg input streams size st=\(sts) bytes=\(ss) count=\(Int(ss)/MemoryLayout<AudioStreamID>.size)")
var sa2 = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioDevicePropertyScopeOutput, mElement: kAudioObjectPropertyElementMain)
var ss2: UInt32 = 0
let sts2 = AudioObjectGetPropertyDataSize(agg, &sa2, 0, nil, &ss2)
log("agg output streams size st=\(sts2) bytes=\(ss2) count=\(Int(ss2)/MemoryLayout<AudioStreamID>.size)")

// aggregate device format
var cf2: Unmanaged<CFString>?; var s2 = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
var na = AudioObjectPropertyAddress(mSelector: kAudioObjectPropertyName, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
let stn = withUnsafeMutablePointer(to: &cf2) { AudioObjectGetPropertyData(agg, &na, 0, nil, &s2, $0) }
log("agg name st=\(stn) -> \(cf2.map { $0.takeRetainedValue() as String } ?? "nil")")

// now try create IOProc with timeout logging by fork
log("will call AudioDeviceCreateIOProcIDWithBlock (if you see no next line, it hangs here)")
var procID: AudioDeviceIOProcID?
let st3 = AudioDeviceCreateIOProcIDWithBlock(&procID, agg, nil) { _,_,_,_,_ in }
log("IOProc st=\(st3)")

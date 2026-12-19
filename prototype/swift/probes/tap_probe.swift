import Foundation
import CoreAudio
import AudioToolbox

setbuf(stdout, nil)
let sem = DispatchSemaphore(value: 0)

func fourCC(_ v: UInt32) -> String {
    let bytes = [UInt8((v >> 24) & 0xff), UInt8((v >> 16) & 0xff), UInt8((v >> 8) & 0xff), UInt8(v & 0xff)]
    return String(bytes: bytes, encoding: .ascii) ?? "?"
}

// list processes (AudioObjectID of processes)
var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyProcessObjectList,
    mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
var size: UInt32 = 0
AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size)
let n = Int(size) / MemoryLayout<AudioObjectID>.size
var pids = [AudioObjectID](repeating: 0, count: n)
AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &pids)
print("processes:", n)

// build tap: global, exclude ourselves
let myPID = ProcessInfo.processInfo.processIdentifier
var selfObj: AudioObjectID = 0
do {
    var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var pid = pid_t(myPID)
    var s = UInt32(MemoryLayout<AudioObjectID>.size)
    let st = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, UInt32(MemoryLayout<pid_t>.size), &pid, &s, &selfObj)
    print("self process obj:", selfObj, "status", st)
}

let desc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
desc.uuid = UUID()
desc.name = "MHProbeTap"
desc.isPrivate = true
desc.isProcessRestoreEnabled = true

var tapID = AudioObjectID(0)
let st1 = AudioHardwareCreateProcessTap(desc, &tapID)
print("AudioHardwareCreateProcessTap status=\(st1) tapID=\(tapID)")
if st1 != noErr { exit(1) }

// format of tap
var fmt = AudioStreamBasicDescription()
var fmtAddr = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyFormat,
    mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
var fmtSize = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
let stf = AudioObjectGetPropertyData(tapID, &fmtAddr, 0, nil, &fmtSize, &fmt)
print("tap format status=\(stf) rate=\(fmt.mSampleRate) ch=\(fmt.mChannelsPerFrame) fmt=\(fourCC(fmt.mFormatID)) bits=\(fmt.mBitsPerChannel) flags=\(fmt.mFormatFlags)")

// default output device UID
func deviceUID(_ id: AudioObjectID) -> String {
    var addr = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyDeviceUID,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var cf: Unmanaged<CFString>?
    var s = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    let st = withUnsafeMutablePointer(to: &cf) { p in
        AudioObjectGetPropertyData(id, &addr, 0, nil, &s, p)
    }
    guard st == noErr, let v = cf else { return "" }
    return v.takeRetainedValue() as String
}
var outID = AudioObjectID(0)
do {
    var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var s = UInt32(MemoryLayout<AudioObjectID>.size)
    AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &s, &outID)
}
let outUID = deviceUID(outID)
print("default output:", outID, outUID)

// aggregate device including tap
let aggUID = "com.wintalk.tap.\(UUID().uuidString)"
let dict: [String: Any] = [
    kAudioAggregateDeviceNameKey: "MHProbeAgg",
    kAudioAggregateDeviceUIDKey: aggUID,
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceMainSubDeviceKey: outUID,
    kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outUID]],
    kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: desc.uuid.uuidString, kAudioSubTapDriftCompensationKey: true]],
    kAudioAggregateDeviceTapAutoStartKey: false,
    kAudioAggregateDeviceClockDeviceKey: outUID,
]
var aggID = AudioObjectID(0)
let st2 = AudioHardwareCreateAggregateDevice(dict as CFDictionary, &aggID)
print("CreateAggregateDevice status=\(st2) aggID=\(aggID)")
if st2 != noErr { exit(1) }

var counter = 0
var gotBytes = 0
var maxAbs: Int16 = 0
var running = true
var procID: AudioDeviceIOProcID?
let queue = DispatchQueue(label: "tap.queue")

print("about to CreateIOProc")
let st3 = AudioDeviceCreateIOProcIDWithBlock(&procID, aggID, nil) { inNow, inInputData, inInputTime, outOutputData, inOutputTime in
    let abl = inInputData
    let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: abl))
    var bytes = 0
    for buf in list {
        bytes += Int(buf.mDataByteSize)
        if let p = buf.mData {
            let n = Int(buf.mDataByteSize) / MemoryLayout<Int16>.size
            let samples = p.assumingMemoryBound(to: Int16.self)
            for i in 0..<n {
                let v = samples[i]
                if v > maxAbs || v == Int16.min { maxAbs = max(maxAbs, v == Int16.min ? 32767 : v) }
            }
        }
    }
    counter += 1
    gotBytes += bytes
    if counter <= 5 || counter % 500 == 0 {
        print("iocb #\(counter) bytes=\(bytes) total=\(gotBytes) maxAbs=\(maxAbs)")
    }
}
print("CreateIOProc status=\(st3)")
let st4 = AudioDeviceStart(aggID, procID)
print("AudioDeviceStart status=\(st4)")

// run for a few seconds
DispatchQueue.global().asyncAfter(deadline: .now() + 8) {
    running = false
    AudioDeviceStop(aggID, procID)
    print("stopped: callbacks=\(counter) bytes=\(gotBytes) maxAbs=\(maxAbs)")
    sem.signal()
}
sem.wait()
AudioHardwareDestroyAggregateDevice(aggID)
AudioHardwareDestroyProcessTap(tapID)
print("cleanup done")

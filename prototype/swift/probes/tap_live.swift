import Foundation
import CoreAudio
import AudioToolbox

func log(_ s: String) { FileHandle.standardOutput.write((s + "\n").data(using: .utf8)!) }
setbuf(stdout, nil)

let desc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
desc.uuid = UUID(); desc.name = "LiveTap"; desc.isPrivate = true
var tapID = AudioObjectID(0)
let st1 = AudioHardwareCreateProcessTap(desc, &tapID)
log("tap st=\(st1) id=\(tapID)")

let dict: [String: Any] = [
    kAudioAggregateDeviceNameKey: "LiveAgg",
    kAudioAggregateDeviceUIDKey: "com.mh.live.\(UUID().uuidString)",
    kAudioAggregateDeviceIsPrivateKey: true,
    kAudioAggregateDeviceMainSubDeviceKey: "BuiltInSpeakerDevice",
    kAudioAggregateDeviceSubDeviceListKey: [["uid": "BuiltInSpeakerDevice"]],
    kAudioAggregateDeviceTapListKey: [["uid": desc.uuid.uuidString]],
]
var agg = AudioObjectID(0)
let st2 = AudioHardwareCreateAggregateDevice(dict as CFDictionary, &agg)
log("agg st=\(st2) id=\(agg)")

// format of the tap
var fmt = AudioStreamBasicDescription()
var fa = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyFormat, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
var fs = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
AudioObjectGetPropertyData(tapID, &fa, 0, nil, &fs, &fmt)
log("tap fmt \(fmt.mSampleRate)Hz ch=\(fmt.mChannelsPerFrame) bits=\(fmt.mBitsPerChannel) flags=\(fmt.mFormatFlags)")

var counter = 0
var bytes = 0
var peak: Float = 0
var nonzero = 0
var procID: AudioDeviceIOProcID?
let st3 = AudioDeviceCreateIOProcIDWithBlock(&procID, agg, nil) { _, inInputData, _, _, _ in
    let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inInputData))
    for b in list {
        bytes += Int(b.mDataByteSize)
        if let p = b.mData, fmt.mBitsPerChannel == 32 {
            let n = Int(b.mDataByteSize) / 4
            let f = p.assumingMemoryBound(to: Float32.self)
            for i in 0..<n {
                let v = abs(f[i])
                if v > peak { peak = v }
                if v > 1e-4 { nonzero += 1 }
            }
        }
    }
    counter += 1
    if counter % 100 == 0 { log("iocb \(counter) bytes=\(bytes) peak=\(peak) nonzero=\(nonzero)") }
}
log("ioproc st=\(st3)")
let st4 = AudioDeviceStart(agg, procID)
log("start st=\(st4)")

DispatchQueue.global().asyncAfter(deadline: .now() + 12) {
    log("FINAL callbacks=\(counter) bytes=\(bytes) peak=\(peak) nonzero=\(nonzero)")
    AudioDeviceStop(agg, procID)
    AudioHardwareDestroyAggregateDevice(agg)
    AudioHardwareDestroyProcessTap(tapID)
    exit(0)
}
RunLoop.main.run()

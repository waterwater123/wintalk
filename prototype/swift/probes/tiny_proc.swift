import Foundation
import CoreAudio

var outID = AudioObjectID(0)
var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
    mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
var s = UInt32(MemoryLayout<AudioObjectID>.size)
AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &s, &outID)
FileHandle.standardOutput.write("outID \(outID)\n".data(using: .utf8)!)

var procID: AudioDeviceIOProcID?
let q = DispatchQueue(label: "t")
FileHandle.standardOutput.write("calling...\n".data(using: .utf8)!)
let st = AudioDeviceCreateIOProcIDWithBlock(&procID, outID, q) { _, _, _, _, _ in }
FileHandle.standardOutput.write("status \(st)\n".data(using: .utf8)!)
if let p = procID { AudioDeviceDestroyIOProcID(outID, p) }
FileHandle.standardOutput.write("done\n".data(using: .utf8)!)

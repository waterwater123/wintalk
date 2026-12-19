// wintalk 原型 · Swift 采集助手
// 两路音源：系统音频（CoreAudio Process Tap）+ 麦克风（AVAudioEngine）
// 输出：stdout 每 100ms 一行 NDJSON：{"src":"sys|mic","ms":<相对启动毫秒>,"sr":16000,"b64":"<int16le pcm>"}
import AVFoundation
import AudioToolbox
import CoreAudio
import Foundation

let kOutRate = 16000
let kChunk = 1600  // 100 ms @ 16k


func logErr(_ s: String) {
    FileHandle.standardError.write((s + "\n").data(using: .utf8)!)
}
let t0 = Date()
let outLock = NSLock()

func emitChunk(src: String, samples: ArraySlice<Int16>) {
    let data = samples.withUnsafeBufferPointer { Data(buffer: $0) }
    let ms = Int(Date().timeIntervalSince(t0) * 1000)
    // 电平（RMS，0..1）：给 UI 的电平条用；预检时靠它判断"哪一轨有声音"
    var acc: Double = 0
    for s in samples { let v = Double(s) / 32768.0; acc += v * v }
    let rms = samples.isEmpty ? 0 : (acc / Double(samples.count)).squareRoot()
    let line = "{\"src\":\"\(src)\",\"ms\":\(ms),\"sr\":\(kOutRate),\"rms\":\(rms),\"b64\":\"\(data.base64EncodedString())\"}\n"
    outLock.lock()
    FileHandle.standardOutput.write(line.data(using: .utf8)!)
    outLock.unlock()
}

final class Chunker {
    let src: String
    var pending: [Int16] = []
    init(_ src: String) { self.src = src; pending.reserveCapacity(kChunk * 2) }
    func push(_ s: Int16) {
        pending.append(s)
        if pending.count >= kChunk {
            emitChunk(src: src, samples: pending[0..<kChunk])
            pending.removeFirst(kChunk)
        }
    }
}

/// 48k -> 16k：每 3 个样本取均值（盒式低通，原型够用）
final class Avg3 {
    var acc: Float = 0
    var n = 0
    func feed(_ x: Float) -> Int16? {
        acc += x
        n += 1
        if n == 3 {
            let v = max(-1.0, min(1.0, acc / 3.0))
            acc = 0
            n = 0
            return Int16(v * 32767.0)
        }
        return nil
    }
}

func defaultOutputDevice() -> AudioObjectID {
    var id = AudioObjectID(0)
    var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
                                       mScope: kAudioObjectPropertyScopeGlobal,
                                       mElement: kAudioObjectPropertyElementMain)
    var s = UInt32(MemoryLayout<AudioObjectID>.size)
    AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &a, 0, nil, &s, &id)
    return id
}

func deviceUID(_ id: AudioObjectID) -> String {
    var a = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyDeviceUID,
                                       mScope: kAudioObjectPropertyScopeGlobal,
                                       mElement: kAudioObjectPropertyElementMain)
    var cf: Unmanaged<CFString>?
    var s = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    let st = withUnsafeMutablePointer(to: &cf) { p in
        AudioObjectGetPropertyData(id, &a, 0, nil, &s, p)
    }
    guard st == noErr, let v = cf else { return "" }
    return v.takeRetainedValue() as String
}

let sysChunk = Chunker("sys")
let micChunk = Chunker("mic")
let sysAvg = Avg3()

// ---------------- 系统音频（Process Tap） ----------------
var aggID = AudioObjectID(0)
var tapID = AudioObjectID(0)
var procID: AudioDeviceIOProcID?
var tapOK = false

do {
    let outID = defaultOutputDevice()
    let outUID = deviceUID(outID)
    logErr("default output: \(outID) \(outUID)")

    let desc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
    desc.uuid = UUID()
    desc.name = "wintalk.tap"
    desc.isPrivate = true

    var st = AudioHardwareCreateProcessTap(desc, &tapID)
    if st == noErr {
        // 注意：不要加 kAudioAggregateDeviceTapAutoStartKey / kAudioSubTapDriftCompensationKey，
        // 实测这两个键会让 AudioDeviceCreateIOProcIDWithBlock 永久挂起。
        let dict: [String: Any] = [
            kAudioAggregateDeviceNameKey: "wintalk.aggregate",
            kAudioAggregateDeviceUIDKey: "com.wintalk.aggregate." + UUID().uuidString,
            kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceMainSubDeviceKey: outUID,
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outUID]],
            kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: desc.uuid.uuidString]],
        ]
        st = AudioHardwareCreateAggregateDevice(dict as CFDictionary, &aggID)
        if st == noErr {
            st = AudioDeviceCreateIOProcIDWithBlock(&procID, aggID, nil) { _, inData, _, _, _ in
                let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inData))
                if list.count >= 2 {
                    let n = min(Int(list[0].mDataByteSize), Int(list[1].mDataByteSize)) / 4
                    guard let pl = list[0].mData?.assumingMemoryBound(to: Float32.self),
                          let pr = list[1].mData?.assumingMemoryBound(to: Float32.self) else { return }
                    for i in 0..<n {
                        if let s = sysAvg.feed((pl[i] + pr[i]) * 0.5) { sysChunk.push(s) }
                    }
                } else if list.count == 1 {
                    let n = Int(list[0].mDataByteSize) / 4
                    guard let p = list[0].mData?.assumingMemoryBound(to: Float32.self) else { return }
                    let ch = Int(list[0].mNumberChannels)
                    if ch == 2 {
                        for i in 0..<(n / 2) {
                            if let s = sysAvg.feed((p[2 * i] + p[2 * i + 1]) * 0.5) { sysChunk.push(s) }
                        }
                    } else {
                        for i in 0..<n {
                            if let s = sysAvg.feed(p[i]) { sysChunk.push(s) }
                        }
                    }
                }
            }
            if st == noErr { st = AudioDeviceStart(aggID, procID) }
            if st == noErr { tapOK = true }
        }
    }
    logErr("tap setup: ok=\(tapOK) st=\(st) tapID=\(tapID) aggID=\(aggID)")
}

// ---------------- 麦克风（AVAudioEngine） ----------------
var engine: AVAudioEngine?
do {
    let e = AVAudioEngine()
    let inp = e.inputNode
    let fmt = inp.inputFormat(forBus: 0)
    logErr("mic fmt: sr=\(fmt.sampleRate) ch=\(fmt.channelCount)")
    let outFmt = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Double(kOutRate),
                              channels: 1, interleaved: true)!
    let conv = AVAudioConverter(from: fmt, to: outFmt)
    let outBuf = AVAudioPCMBuffer(pcmFormat: outFmt, frameCapacity: 8192)!
    inp.installTap(onBus: 0, bufferSize: 1024, format: fmt) { buf, _ in
        guard let conv = conv else { return }
        outBuf.frameLength = 0
        var consumed = false
        let inBlock: AVAudioConverterInputBlock = { _, status in
            if consumed { status.pointee = .noDataNow; return nil }
            consumed = true
            status.pointee = .haveData
            return buf
        }
        var err: NSError?
        conv.convert(to: outBuf, error: &err, withInputFrom: inBlock)
        if let p = outBuf.int16ChannelData?[0], outBuf.frameLength > 0 {
            for i in 0..<Int(outBuf.frameLength) { micChunk.push(p[i]) }
        }
    }
    try e.start()
    engine = e
    logErr("mic engine started")
} catch {
    logErr("mic start failed: \(error)")
}

// ---------------- 退出 ----------------
let sig1 = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
sig1.setEventHandler {
    logErr("SIGINT -> shutdown")
    if let e = engine { e.stop() }
    if tapOK, let p = procID {
        AudioDeviceStop(aggID, p)
        AudioDeviceDestroyIOProcID(aggID, p)
        AudioHardwareDestroyAggregateDevice(aggID)
        AudioHardwareDestroyProcessTap(tapID)
    }
    exit(0)
}
sig1.resume()
signal(SIGINT, SIG_IGN)
let sig2 = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
sig2.setEventHandler { logErr("SIGTERM -> shutdown"); exit(0) }
sig2.resume()
signal(SIGTERM, SIG_IGN)

logErr("capture ready")
dispatchMain()

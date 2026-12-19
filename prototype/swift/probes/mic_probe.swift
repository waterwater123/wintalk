import Foundation
import AVFoundation

func log(_ s: String) { FileHandle.standardOutput.write((s + "\n").data(using: .utf8)!) }
setbuf(stdout, nil)

log("mic auth before: \(AVCaptureDevice.authorizationStatus(for: .audio).rawValue)")
let engine = AVAudioEngine()
let input = engine.inputNode
let fmt = input.inputFormat(forBus: 0)
log("input fmt: \(fmt)")
var frames = 0
var peak: Float = 0
input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { buf, when in
    frames += Int(buf.frameLength)
    if let cd = buf.floatChannelData {
        let n = Int(buf.frameLength)
        for c in 0..<Int(buf.format.channelCount) {
            for i in 0..<n { let v = abs(cd[c][i]); if v > peak { peak = v } }
        }
    }
    if frames % 48000 < 1024 { log("mic frames=\(frames) peak=\(peak)") }
}
do { try engine.start(); log("engine started") } catch { log("start failed \(error)"); exit(1) }

DispatchQueue.global().asyncAfter(deadline: .now() + 8) {
    log("MIC FINAL frames=\(frames) peak=\(peak)")
    engine.stop(); exit(0)
}
RunLoop.main.run()

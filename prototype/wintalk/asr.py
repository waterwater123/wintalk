"""VAD + 流式 ASR（sherpa-onnx），全部本地。"""
import numpy as np
import sherpa_onnx

SR = 16000
VAD_WIN = 512

# VAD 参数：threshold 0.5 / min_silence 0.35 太激进，会在自然停顿处切段，
# 把"项目"切成"项"+"目"（实测丢字）。改 0.35 / 0.6s 后完整。
VAD_THRESHOLD = 0.35
VAD_MIN_SILENCE = 0.6
VAD_MIN_SPEECH = 0.25
VAD_MAX_SPEECH = 20.0
# 流式 paraformer 有 ~0.5s 右看：段末补静音，否则句尾最后几个字被吞。
TAIL_SILENCE = 0.5


def build_recognizer(models_dir):
    d = models_dir / "sherpa-onnx-streaming-paraformer-bilingual-zh-en"
    return sherpa_onnx.OnlineRecognizer.from_paraformer(
        tokens=str(d / "tokens.txt"),
        encoder=str(d / "encoder.int8.onnx"),
        decoder=str(d / "decoder.int8.onnx"),
        num_threads=6, sample_rate=SR, feature_dim=80)


class TrackASR:
    """单轨的 VAD + ASR。track 名即身份来源：sys=对方（系统音轨），mic=我（麦克风轨）。"""

    def __init__(self, name, rec, vad_model, on_utterance, on_silence=None, post=None,
                 sink=None):
        self.name = name
        self.rec = rec
        self.on_utterance = on_utterance
        self.on_silence = on_silence
        self.post = post          # 后处理钩子：术语纠错（terms.correct）
        self.sink = sink          # 原始 PCM 落盘（recorder.write）
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(vad_model)
        cfg.silero_vad.threshold = VAD_THRESHOLD
        cfg.silero_vad.min_silence_duration = VAD_MIN_SILENCE
        cfg.silero_vad.min_speech_duration = VAD_MIN_SPEECH
        cfg.silero_vad.max_speech_duration = VAD_MAX_SPEECH
        cfg.silero_vad.window_size = VAD_WIN
        cfg.sample_rate = SR
        cfg.validate()
        self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=120)
        self.pending = np.zeros(0, dtype=np.float32)
        self.last_voice = 0.0

    def feed(self, x: np.ndarray):
        if self.sink is not None:
            self.sink(self.name, x)
        self.pending = np.concatenate([self.pending, x])
        while len(self.pending) >= VAD_WIN:
            w = self.pending[:VAD_WIN]
            self.pending = self.pending[VAD_WIN:]
            self.vad.accept_waveform(w)
            while not self.vad.empty():
                seg = self.vad.front
                samples = np.asarray(seg.samples, dtype=np.float32)
                st = seg.start / SR
                en = st + len(samples) / SR
                self.vad.pop()
                text = self._transcribe(samples)
                if self.post:
                    text = self.post(text)
                if text.strip():
                    self.on_utterance(self.name, st, en, text.strip(), samples)
                elif self.on_silence:
                    self.on_silence(self.name, st, en)

    def _transcribe(self, x: np.ndarray) -> str:
        st = self.rec.create_stream()
        for i in range(0, len(x), 4800):
            st.accept_waveform(SR, x[i:i + 4800])
            while self.rec.is_ready(st):
                self.rec.decode_stream(st)
        st.accept_waveform(SR, np.zeros(int(TAIL_SILENCE * SR), dtype=np.float32))
        while self.rec.is_ready(st):
            self.rec.decode_stream(st)
        st.input_finished()
        while self.rec.is_ready(st):
            self.rec.decode_stream(st)
        return self.rec.get_result(st)

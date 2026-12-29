"""VAD + 流式 ASR（sherpa-onnx），全部本地。"""
import time
from pathlib import Path

import numpy as np
import sherpa_onnx

from .cues import question_complete
from .terms import pick_final

SR = 16000
VAD_WIN = 512

# VAD 参数：threshold 0.5 / min_silence 0.35 太激进，会在自然停顿处切段，
# 把"项目"切成"项"+"目"（实测丢字）。改 0.35 / 0.6s 后完整。
# 2026-12-29 实测（一场多人外放会议 mic 录音，手机转写为真值）：
#   对方外放拾音差，threshold=0.35 把远端人声当噪声挡掉 → 误差 88% 是「漏识」。
#   只调 threshold（不换模型/不改拾音）：0.35→0.10 CER 42.7%→31.5%，0.05→27.6%，
#   救回约 44% 漏识，且「多识别/幻觉」仅 ~100 字（多收进来的基本是真话）。
#   默认降到 0.10（折中：字准率 +11pp，错字仍只 19%）；可用 --vad-threshold 覆盖。
VAD_THRESHOLD = 0.10
VAD_MIN_SILENCE = 0.6
VAD_MIN_SPEECH = 0.25
VAD_MAX_SPEECH = 5.0
# 2026-12-20 实测（新录音24，36.2 分钟，同一音频跑两遍对比）：
#   20.0 → 104 段，段长中位 18.4s，63% 的段超过 10 秒，字符一致率 84.0%
#    5.0 → 250 段，段长中位  5.7s， 3% 的段超过 10 秒，字符一致率 82.7%
# 只花 1.3 个百分点字准率，换掉 60 个百分点的巨型段。
# 为什么必须换：18 秒的段里两个人都在说话，这正是 §8.5「53% 段内混两人」的真实来源，
# 也是 §8.4 测出「2.5–4.0s 归属一致率 91.6%」却拿不到的原因——段根本没切到那个尺度。
# 注意：threshold / min_silence 仍是 0.35 / 0.6（防"项目"被切成"项"+"目"），没动。
# 流式 paraformer 有 ~0.5s 右看：段末补静音，否则句尾最后几个字被吞。
TAIL_SILENCE = 0.5
# 增量文本（partial）：每隔多久把"目前听到的"推给界面一次
PARTIAL_INTERVAL = 0.25
# 提前断句：partial 已是完整问句时，静音等待 0.6s → 0.3s（出卡省 ~300ms）。
FAST_Q_SILENCE = 0.3
SENSEVOICE_DIR = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"


def build_recognizer(models_dir):
    d = models_dir / "sherpa-onnx-streaming-paraformer-bilingual-zh-en"
    return sherpa_onnx.OnlineRecognizer.from_paraformer(
        tokens=str(d / "tokens.txt"),
        encoder=str(d / "encoder.int8.onnx"),
        decoder=str(d / "decoder.int8.onnx"),
        num_threads=6, sample_rate=SR, feature_dim=80)


def build_final_recognizer(models_dir):
    """SenseVoice 终稿复认器：流式 paraformer 出增量（快），闭段后整段重认（准，带标点/ITN）。
    模型不存在 → 返回 None，链路自动退回单引擎。"""
    d = Path(models_dir) / SENSEVOICE_DIR
    model, tokens = d / "model.int8.onnx", d / "tokens.txt"
    if not (model.exists() and tokens.exists()):
        return None
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(model), tokens=str(tokens), num_threads=4,
        sample_rate=SR, feature_dim=80, use_itn=True)


class TrackASR:
    """单轨的 VAD + ASR。track 名即身份来源：sys=对方（系统音轨），mic=我（麦克风轨）。"""

    def __init__(self, name, rec, vad_model, on_utterance, on_silence=None, post=None,
                 sink=None, on_partial=None, on_speech_start=None,
                 final_rec=None, fast_question=True, vad_threshold=None):
        self.name = name
        self.vad_threshold = VAD_THRESHOLD if vad_threshold is None else float(vad_threshold)
        self.rec = rec
        self.on_utterance = on_utterance
        self.on_silence = on_silence
        self.post = post          # 后处理钩子：术语纠错（terms.correct）
        self.on_partial = on_partial        # 增量文本回调（仅显示用）
        self.on_speech_start = on_speech_start  # 语音开始 → 分配 id（让增量与最终同 id）
        self._pv = None            # 预览流（与分段转写并行，互不干扰）
        self._pv_uid = None        # 预览段的 id，等最终结果来了复用
        self._pv_text = ""
        self._pv_since = 0.0
        self._pv_t0 = 0.0
        self._pos = 0.0        # 已喂进去的音频时长（秒）
        self.sink = sink          # 原始 PCM 落盘（recorder.write）
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(vad_model)
        cfg.silero_vad.threshold = self.vad_threshold
        cfg.silero_vad.min_silence_duration = VAD_MIN_SILENCE
        cfg.silero_vad.min_speech_duration = VAD_MIN_SPEECH
        cfg.silero_vad.max_speech_duration = VAD_MAX_SPEECH
        cfg.silero_vad.window_size = VAD_WIN
        cfg.sample_rate = SR
        cfg.validate()
        self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=120)
        self.pending = np.zeros(0, dtype=np.float32)
        self.last_voice = 0.0
        self.final_rec = final_rec      # SenseVoice 终稿复认（可选）
        self.fast_question = fast_question
        self._silence_since = None      # 静音起点（提前断句用）
        self._was_speech = False
        self.fast_flushes = 0           # 提前收段次数（诊断）
        self._eq = None                 # 端点判定流（独立于显示预览）
        self._fast_pending = False      # 快 VAD 已给出候选收段点，等文本判定
        self._fast_vad = None
        if fast_question:
            fcfg = sherpa_onnx.VadModelConfig()
            fcfg.silero_vad.model = str(vad_model)
            fcfg.silero_vad.threshold = self.vad_threshold
            fcfg.silero_vad.min_silence_duration = FAST_Q_SILENCE
            fcfg.silero_vad.min_speech_duration = VAD_MIN_SPEECH
            fcfg.silero_vad.max_speech_duration = VAD_MAX_SPEECH
            fcfg.silero_vad.window_size = VAD_WIN
            fcfg.sample_rate = SR
            fcfg.validate()
            self._fast_vad = sherpa_onnx.VoiceActivityDetector(fcfg, buffer_size_in_seconds=120)
        self.final_ms = 0.0             # 最近一次终稿复认耗时

    def feed(self, x: np.ndarray):
        if self.sink is not None:
            self.sink(self.name, x)
        self.pending = np.concatenate([self.pending, x])
        while len(self.pending) >= VAD_WIN:
            w = self.pending[:VAD_WIN]
            self.pending = self.pending[VAD_WIN:]
            self._pos += len(w) / SR
            self.vad.accept_waveform(w)
            if self._fast_vad is not None:
                self._fast_vad.accept_waveform(w)
            self._preview(w)
            self._maybe_fast_flush(w)
            while not self.vad.empty():
                seg = self.vad.front
                samples = np.asarray(seg.samples, dtype=np.float32)
                st = seg.start / SR
                en = st + len(samples) / SR
                self.vad.pop()
                text = self._transcribe(samples)
                if self.final_rec is not None:
                    text = pick_final(text, self._transcribe_final(samples), en - st)
                if self.post:
                    text = self.post(text)
                uid = self._pv_uid
                self._pv_uid = None
                # 段结束就重建预览流：VAD 的 max_speech 会在连续说话时强制切段
                # （中间没有静音），若等到静音才重建，后续增量会带着已消费掉的
                # uid=None 发出去，界面上就会多出一行没有归属的野行。
                self._pv = None
                self._pv_text = ""
                self._pv_since = 0.0
                self._eq = None
                self._fast_pending = False
                if text.strip():
                    # 强切判定：段尾紧贴当前喂入位置（间隙<0.25s）= max_speech 硬切，
                    # 话没说完；静音收段的段尾必然落后 ~min_silence(0.6s)。
                    # 不能用 is_speech_detected()：段弹出瞬间 VAD 状态已复位，实测漏判。
                    forced = (self._pos - en) < 0.25
                    self.on_utterance(self.name, st, en, text.strip(), samples, uid, forced=forced)
                elif self.on_silence:
                    self.on_silence(self.name, st, en, uid)
                elif uid is not None and self.on_partial:
                    self.on_partial(self.name, uid, None, 0.0)   # 最终没出文本 → 撤掉预览行

    def _maybe_fast_flush(self, w):
        """完整问句 + 0.3s 静音 → 提前收段（不等 0.6s）。只加速问完的句子。

        双 VAD：快 VAD（min_silence=0.3s）只产生"候选收段点"，端点流文本判定
        问句完整才真正 flush 主 VAD；不完整就忽略，主 VAD 仍按 0.6s 常规收段。
        端点流在静音期继续喂——流式 ASR 有 ~0.5s 右看，不喂静音尾字出不来。
        独立于显示预览，--no-partial 时也生效。
        """
        if self._fast_vad is None:
            return
        while not self._fast_vad.empty():
            self._fast_vad.pop()
            self._fast_pending = True
        if self.vad.is_speech_detected() and self._eq is None:
            self._eq = self.rec.create_stream()
        if self._eq is not None:
            self._eq.accept_waveform(SR, w)
            while self.rec.is_ready(self._eq):
                self.rec.decode_stream(self._eq)
        if (self._fast_pending and self._eq is not None
                and not self._fast_vad.is_speech_detected()):
            if question_complete(self.rec.get_result(self._eq)):
                self.vad.flush()
                self.fast_flushes += 1
                self._fast_pending = False
                self._eq = None
                self._fast_vad.reset()

    def _transcribe_final(self, samples):
        """SenseVoice 整段复认。失败/空结果 → 返回空串，调用方退回流式文本。"""
        try:
            t0 = time.perf_counter()
            s = self.final_rec.create_stream()
            s.accept_waveform(SR, samples)
            self.final_rec.decode_stream(s)
            self.final_ms = (time.perf_counter() - t0) * 1000
            return s.result.text.strip()
        except Exception:
            return ""

    def _preview(self, w: np.ndarray):
        """把"目前听到的"增量文本推给界面。

        **最终转写不受影响**：这里用的是一条独立的预览流，段结束时仍由
        `_transcribe()` 按原来的分段路径出最终文本（字准率按那条路径标定）。
        代价是同一段音频被解码两遍（RTF 约 0.021 → 0.042，仍远快于实时）。
        """
        if self.on_partial is None:
            return
        if not self.vad.is_speech_detected():
            self._pv = None
            self._pv_text = ""
            self._pv_since = 0.0
            return
        if self._pv is None:
            self._pv = self.rec.create_stream()
            self._pv_since = 0.0
            self._pv_t0 = self._pos
            if self._pv_uid is None and self.on_speech_start:
                self._pv_uid = self.on_speech_start(self.name)
        self._pv.accept_waveform(SR, w)
        while self.rec.is_ready(self._pv):
            self.rec.decode_stream(self._pv)
        self._pv_since += len(w) / SR
        if self._pv_since < PARTIAL_INTERVAL:
            return
        self._pv_since = 0.0
        txt = self.rec.get_result(self._pv)
        if not txt or txt == self._pv_text:
            return
        self._pv_text = txt
        if self.post:
            txt = self.post(txt)
        self.on_partial(self.name, self._pv_uid, txt, self._pv_t0)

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

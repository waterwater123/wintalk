"""增量文本（partial）的契约测试。

背景：流式 ASR 之前，文字要等整段结束才出现（段长中位 5.7s）。增量文本让左栏
在对方还在说的时候就出字。实测（2026-12-20，36.2 分钟真实会议）：
  · 首次增量比最终结果早，中位 4.8s / 最大 13.1s
  · **最终文本与加增量之前逐字一致（250/250）** —— 增量流是并行的，不碰最终结果
  · 末次增量 vs 最终文本相似度中位 0.84（流式中间态会改写，属正常）

跑法：
  cd prototype && python3 -m unittest discover -s tests
  # 想跑真实音频的集成检查：
  WINTALK_TEST_AUDIO=/path/to.wav python3 -m unittest discover -s tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wintalk.hub import Hub
from wintalk.session import Session


class TestPartialContract(unittest.TestCase):
    """不依赖 sherpa 的契约检查（任何环境都能跑）。"""

    def test_session_exposes_partial_hooks(self):
        s = Session(Hub(), "", "/tmp", enable_llm=False)
        self.assertTrue(callable(s.on_partial))
        self.assertTrue(callable(s.on_speech_start))

    def test_speech_start_allocates_increasing_ids(self):
        s = Session(Hub(), "", "/tmp", enable_llm=False)
        a = s.on_speech_start("sys")
        b = s.on_speech_start("sys")
        self.assertIsNotNone(a)
        self.assertGreater(b, a)

    def test_ui_handles_partial_events(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(root, "ui", "index.html"), encoding="utf-8").read()
        self.assertIn("utterance_partial", html)
        self.assertIn("utterance_drop", html)
        self.assertIn("addPartial", html)

    def test_ui_reuses_same_row_for_partial_and_final(self):
        """增量行与最终行必须用同一个 id，否则左栏会出现重复行。"""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(root, "ui", "index.html"), encoding="utf-8").read()
        self.assertIn("getElementById('u'+ev.id)", html)


class TestPartialIntegration(unittest.TestCase):
    """真实音频的集成检查：需要 sherpa_onnx，且要指定一段音频。"""

    AUDIO = os.environ.get("WINTALK_TEST_AUDIO")

    def setUp(self):
        try:
            import sherpa_onnx  # noqa: F401
        except ImportError:
            self.skipTest("没有 sherpa_onnx，跳过")
        if not self.AUDIO or not os.path.exists(self.AUDIO):
            self.skipTest("未设置 WINTALK_TEST_AUDIO 或文件不存在")

    def test_partial_arrives_before_final_and_ids_match(self):
        import numpy as np
        import subprocess
        from wintalk.asr import SR, TrackASR, build_recognizer
        import pathlib
        models = pathlib.Path(os.environ.get("WINTALK_TEST_MODELS",
                                              "/tmp/wintalk-test/models"))
        vad = pathlib.Path(os.environ.get("WINTALK_TEST_VAD",
                                           "models/silero_vad_v5.onnx"))
        if not (models / "sherpa-onnx-streaming-paraformer-bilingual-zh-en").exists():
            self.skipTest("没有 ASR 模型")
        rec = build_recognizer(models)

        events = []
        uids = []

        def on_speech_start(track):
            uids.append(1)
            return len(uids)

        def on_partial(track, uid, text, t0=0.0):
            events.append(("partial", uid, text))

        def on_utk(track, t0, t1, text, samples=None, uid=None):
            events.append(("final", uid, text))

        tr = TrackASR("sys", rec, vad, on_utk,
                      on_partial=on_partial, on_speech_start=on_speech_start)
        p = subprocess.Popen(
            # 取 100s 起的一段：会议录音的开头常是静音（前 1–2 分钟），从中间取更稳
            ["ffmpeg", "-v", "error", "-ss", "100", "-t", "300", "-i", self.AUDIO,
             "-ar", str(SR), "-ac", "1", "-f", "f32le", "-"],
            stdout=subprocess.PIPE, bufsize=1 << 20)
        try:
            while True:
                raw = p.stdout.read(SR // 10 * 4)
                if not raw:
                    break
                tr.feed(np.frombuffer(raw, dtype=np.float32).copy())
        finally:
            try:
                p.stdout.close()
            except Exception:
                pass
            p.wait(timeout=10)

        partials = [e for e in events if e[0] == "partial"]
        finals = [e for e in events if e[0] == "final"]
        if not finals:
            self.skipTest("这段音频里没有识别到语音（换个素材或窗口）")
        self.assertTrue(partials, "有最终段但没有任何增量事件")
        # 增量不能带 uid=None（否则界面上会出现没有归属的野行）
        self.assertTrue(all(e[1] is not None for e in partials),
                        "有增量带 uid=None")
        # 每个最终段的 id 必须是某个增量用过的 id（增量先于最终、id 复用）
        pids = {e[1] for e in partials}
        fids = {e[1] for e in finals}
        self.assertTrue(pids & fids, "增量的 id 与最终段的 id 没有交集")
        # 增量必须出现在最终之前。
        # 注意：**不是每一段都该有增量**——比 ASR 出字还短的段来不及产生中间态
        # （36 分钟实测 250 段里有 5 段没有增量），所以只要求"至少有一段有"。
        idx_final = [i for i, e in enumerate(events) if e[0] == "final"]
        idx_part = [i for i, e in enumerate(events) if e[0] == "partial"]
        self.assertTrue(min(idx_part) < max(idx_final),
                        "所有增量都排在所有最终之后")
        covered = sum(1 for i in idx_final if any(j < i for j in idx_part))
        self.assertGreater(covered, 0, "没有任何最终段之前出现过增量")


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""第一档优化的契约测试（纯标准库，不需要模型/网络）。

覆盖：
  · 提前断句触发条件 question_complete（宁慢勿碎）
  · obvious-T3 本地预过滤 _local_t3（附和跳过，问题下半句不许跳过）
  · 提示词稳定前缀重排（术语表在对话之前 → 前缀缓存可命中）
  · 开口句字段契约（CARD_SYS 要求 + 解析兜底）
  · 代际取消的异常类型存在（llm.Cancelled）

跑法：cd prototype && python3 -m unittest discover -s tests
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wintalk import llm
from wintalk.cues import question_complete
from wintalk.session import _local_t3


class TestQuestionComplete(unittest.TestCase):
    def test_complete_questions_trigger(self):
        for t in ("G1 和 CMS 的区别是什么", "你觉得这个方案行不行",
                  "你觉得这样做好吗", "这个预算大概是多少"):
            self.assertTrue(question_complete(t), t)

    def test_short_text_never_triggers(self):
        self.assertFalse(question_complete("好吗"))
        self.assertFalse(question_complete(""))
        self.assertFalse(question_complete(None))

    def test_continuation_tail_never_triggers(self):
        # 续讲词结尾 = 话没说完，不许快切
        self.assertFalse(question_complete("我们先说一下背景然后"))
        self.assertFalse(question_complete("这个方案的好处和"))

    def test_question_without_tail_marker_is_conservative(self):
        # 无疑问尾词的真问句不触发快切，退回 0.6s 常规等待（宁慢勿碎）
        self.assertFalse(question_complete("这个方案多久能落地"))

    def test_statement_does_not_trigger(self):
        self.assertFalse(question_complete("我觉得这个方案挺好的"))


class TestLocalT3(unittest.TestCase):
    def test_backchannel_skipped(self):
        for t in ("嗯嗯好的", "好的好的", "对对对对", "是的没错"):
            self.assertTrue(_local_t3(t, ["对方：我们继续"]), t)

    def test_question_fragment_not_skipped(self):
        # 问题的下半句 / 追问：绝不能本地跳过
        self.assertFalse(_local_t3("还有分页这块", ["对方：批量写入怎么优化"]))
        self.assertFalse(_local_t3("那第三问呢", ["对方：先说第一问"]))

    def test_after_my_question_not_skipped(self):
        # 上一轮是我在问 → 这句很可能是回答，必须出卡
        self.assertFalse(_local_t3("好的好的", ["我：你觉得这个方案怎么样"]))

    def test_long_text_not_skipped(self):
        self.assertFalse(_local_t3("这个方案我觉得还是有点问题的", ["对方：继续"]))

    def test_too_short_not_skipped(self):
        # <4 字由 MIN_LEN_FOR_CARD 规则处理，不归 local_t3
        self.assertFalse(_local_t3("嗯", ["对方：继续"]))


class TestPromptPrefix(unittest.TestCase):
    def test_stable_glossary_before_rolling_context(self):
        p = llm._card_prompt(["对方：上一句"], "这一句", glossary="术语表：G1、CMS",
                             prep_ctx="背景材料", prev_question="上一问")
        self.assertLess(p.index("【术语表】"), p.index("【最近对话】"))
        self.assertLess(p.index("【会前背景"), p.index("【最近对话】"))
        self.assertTrue(p.rstrip().endswith("这一句"))

    def test_no_glossary_still_works(self):
        p = llm._card_prompt(["对方：上一句"], "这一句")
        self.assertIn("【最近对话】", p)
        self.assertIn("【对方刚说】", p)


class TestOpenerContract(unittest.TestCase):
    def test_card_sys_requires_opener(self):
        self.assertIn('"opener"', llm.CARD_SYS)
        self.assertIn("可直接说出口", llm.CARD_SYS)

    def test_t3_leaves_opener_empty(self):
        self.assertIn("opener 留空", llm.CARD_SYS)

    def test_cancelled_exception_exists(self):
        self.assertTrue(issubclass(llm.Cancelled, Exception))


if __name__ == "__main__":
    unittest.main()


class TestGenerationalCancel(unittest.TestCase):
    """代际取消：新话轮入队 → 在途生成被作废，不再出旧卡。"""

    def test_superseded_card_is_dropped(self):
        import threading
        import time as _time
        from wintalk.hub import Hub
        from wintalk.session import Session

        started = threading.Event()

        def slow_card(ctx, text, key, **kw):
            started.set()
            cancel = kw.get("cancel")
            for _ in range(50):
                if cancel is not None and cancel.is_set():
                    raise llm.Cancelled()
                _time.sleep(0.02)
            return {"tier": "T1a", "q": text, "a": "答", "opener": "开口",
                    "sources": [], "flaw": "", "script": "", "merge": False,
                    "needs_verify": False}, 10.0, 20.0

        import tempfile
        from pathlib import Path
        orig = llm.make_card
        orig_summary = llm.make_summary
        llm.make_card = slow_card
        llm.make_summary = lambda *a, **kw: {}
        try:
            hub = Hub()
            s = Session(hub, "fake-key", Path(tempfile.mkdtemp()), enable_llm=True)
            s.start()
            try:
                s.on_utterance("sys", 0.0, 1.0, "第一个问题是什么")
                self.assertTrue(started.wait(2))
                s.on_utterance("sys", 1.0, 2.0, "第二个问题是什么")
                _time.sleep(1.5)   # 第二张卡 fake 生成需 1s，等它出完再断言
                cards = [e for e in hub.history if e.get("type") == "card"]
                self.assertEqual(len(cards), 1)
                self.assertEqual(cards[0]["q"], "第二个问题是什么")
                self.assertEqual(cards[0].get("opener"), "开口")
            finally:
                s.stop()
        finally:
            llm.make_card = orig
            llm.make_summary = orig_summary


class TestPickFinal(unittest.TestCase):
    """SenseVoice 终稿采纳闸：长段采纳纠错，短段严重分歧保留流式（防幻觉）。"""

    def test_long_segment_adopts_correction(self):
        from wintalk.terms import pick_final
        self.assertEqual(pick_final("my bat is 亮写", "MyBatis批量写入", 5.0), "MyBatis批量写入")

    def test_short_divergent_keeps_stream(self):
        from wintalk.terms import pick_final
        self.assertEqual(pick_final("这不就", "这合教去。", 0.72), "这不就")

    def test_short_similar_adopts(self):
        from wintalk.terms import pick_final
        self.assertEqual(pick_final("这个方案多久落地", "这个方案多久落地？", 1.2), "这个方案多久落地？")

    def test_empty_final_falls_back(self):
        from wintalk.terms import pick_final
        self.assertEqual(pick_final("流式文本", "", 3.0), "流式文本")

    def test_empty_stream_needs_duration(self):
        from wintalk.terms import pick_final
        self.assertEqual(pick_final("", "离线文本", 2.0), "离线文本")
        self.assertEqual(pick_final("", "离线文本", 0.5), "")


class TestTermDomain(unittest.TestCase):
    """领域锚：G1|JVM 垃圾回收器 → 术语表带领域注，防跨域瞎猜。"""

    def test_glossary_carries_domain(self):
        from wintalk.terms import TermStore
        st = TermStore(terms=["G1|JVM 垃圾回收器", "CMS"])
        g = st.glossary()
        self.assertIn("G1（JVM 垃圾回收器）", g)
        self.assertIn("CMS", g)

    def test_alias_with_domain_still_corrects(self):
        from wintalk.terms import TermStore
        st = TermStore(terms=["dnq=G1|JVM 垃圾回收器"])
        self.assertEqual(st.correct("dnq 怎么调"), "G1 怎么调")

    def test_save_load_roundtrip(self):
        import tempfile
        from wintalk.terms import TermStore
        path = os.path.join(tempfile.mkdtemp(), "terms.json")
        TermStore(path=path, terms=["G1|JVM 垃圾回收器"]).save()
        st2 = TermStore(path=path)
        self.assertIn("G1（JVM 垃圾回收器）", st2.glossary())

    def test_card_sys_requires_domain_anchor(self):
        self.assertIn("本场专名", llm.CARD_SYS)  # 通用化后锚定本场材料词表，替代固定领域注
        self.assertIn("不静默跨域猜测", llm.CARD_SYS)


class TestForcedCutWait(unittest.TestCase):
    """强切段缓出卡：续讲在等待期内到达 → 半问卡作废、整问一起答；没人接 → 照常出卡。"""

    def _run(self, wait_s, second_text):
        import tempfile
        import threading
        import time as _time
        from pathlib import Path
        from wintalk import session as sess_mod
        from wintalk.hub import Hub
        from wintalk.session import Session

        calls = []

        def fake_card(ctx, text, key, **kw):
            calls.append((list(ctx), text))
            return {"tier": "T1a", "q": text, "a": "答", "opener": "开口",
                    "sources": [], "flaw": "", "script": "", "merge": False,
                    "needs_verify": False}, 10.0, 20.0

        orig, orig_sum = llm.make_card, llm.make_summary
        orig_wait = sess_mod.FORCED_CUT_WAIT
        llm.make_card = fake_card
        llm.make_summary = lambda *a, **kw: {}
        sess_mod.FORCED_CUT_WAIT = wait_s
        try:
            hub = Hub()
            s = Session(hub, "fake-key", Path(tempfile.mkdtemp()), enable_llm=True)
            s.start()
            try:
                s.on_utterance("sys", 0.0, 5.0, "前半句问题是什么", forced=True)
                if second_text:
                    _time.sleep(wait_s * 0.3)
                    s.on_utterance("sys", 5.0, 6.0, second_text)
                _time.sleep(wait_s + 0.4)
                cards = [e for e in hub.history if e.get("type") == "card"]
                return calls, cards
            finally:
                s.stop()
        finally:
            llm.make_card, llm.make_summary = orig, orig_sum
            sess_mod.FORCED_CUT_WAIT = orig_wait

    def test_continuation_supersedes_half_question(self):
        calls, cards = self._run(0.4, "后半句怎么调")
        self.assertEqual(len(calls), 1)                 # 半问卡没烧 token
        self.assertEqual(calls[0][1], "后半句怎么调")
        self.assertTrue(any("前半句" in c for c in calls[0][0]))  # 上下文带前半句
        self.assertEqual(len(cards), 1)

    def test_no_continuation_still_cards(self):
        calls, cards = self._run(0.3, None)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], "前半句问题是什么")
        self.assertEqual(len(cards), 1)


class TestEchoDedup(unittest.TestCase):
    """混合会议去重：麦克风这句若是近期系统音的回声 → 不重复出卡。"""

    def test_identical_is_echo(self):
        from wintalk.session import _is_echo
        self.assertTrue(_is_echo("LoRA 和全参数的区别是什么", [(100.0, "LoRA 和全参数的区别是什么")], 101.0))

    def test_containment_is_echo(self):
        from wintalk.session import _is_echo
        self.assertTrue(_is_echo("区别是什么", [(100.0, "LoRA 和全参数的区别是什么")], 101.0))

    def test_degraded_echo_is_echo(self):
        from wintalk.session import _is_echo
        self.assertTrue(_is_echo("LoRA 和全参数的区别是什", [(100.0, "LoRA 和全参数的区别是什么")], 101.0))

    def test_different_question_not_echo(self):
        from wintalk.session import _is_echo
        self.assertFalse(_is_echo("那显存占用大概差多少", [(100.0, "LoRA 和全参数的区别是什么")], 101.0))

    def test_old_sys_not_echo(self):
        from wintalk.session import _is_echo
        self.assertFalse(_is_echo("LoRA 和全参数的区别是什么", [(100.0, "LoRA 和全参数的区别是什么")], 200.0))


class TestHybridCards(unittest.TestCase):
    """混合场景：双轨模式下麦克风里的别人也出卡（同屋的人），回声除外。"""

    def _session(self):
        import tempfile
        import time as _time
        from pathlib import Path
        from wintalk.hub import Hub
        from wintalk.session import Session
        from wintalk.metrics import Metrics

        calls = []

        def fake_card(ctx, text, key, **kw):
            calls.append(text)
            return {"tier": "T1a", "q": text, "a": "答", "opener": "开口",
                    "sources": [], "flaw": "", "script": "", "merge": False,
                    "needs_verify": False}, 10.0, 20.0

        tmp = Path(tempfile.mkdtemp())
        s = Session(Hub(), "fake-key", tmp, enable_llm=True)
        s.active = True
        s.metrics = Metrics(tmp, "t")
        s.last_sys_voice = _time.time()
        s._attribute_mic = lambda samples, uid=None, emb=None: (1, "other", 0.9, "对方 A")

        class FakeVP:
            enrolling = False
            def embed(self, samples):
                return None

        s.vp = FakeVP()   # 触发麦克风归属分支（_attribute_mic 已被替换）

        from wintalk.attribution import OTHER

        class FakeCluster:
            identity = OTHER
            def reliable(self):
                return True

        s.attributor.get = lambda cid: FakeCluster()
        s._cluster_emit = lambda cid: (True, None)
        orig = llm.make_card
        llm.make_card = fake_card
        self.addCleanup(lambda: setattr(llm, "make_card", orig))
        return s, calls

    def test_local_person_cards_in_dual_mode(self):
        s, calls = self._session()
        s.on_utterance("mic", 0.0, 2.0, "那显存占用大概差多少", samples=[0.0] * 1600)
        self.assertEqual(calls, ["那显存占用大概差多少"])

    def test_echo_of_sys_suppressed(self):
        import time as _time
        s, calls = self._session()
        s._recent_sys = [(_time.time(), "LoRA 和全参数的区别是什么")]
        s.on_utterance("mic", 0.0, 2.0, "LoRA 和全参数的区别是什么", samples=[0.0] * 1600)
        self.assertEqual(calls, [])


class TestConfirmLabel(unittest.TestCase):
    """✓ 确认 = 正样本校准：回灌声纹 + confirm 埋点。"""

    def test_confirm_feeds_voiceprint_and_metrics(self):
        import tempfile
        from pathlib import Path
        from wintalk.hub import Hub
        from wintalk.session import Session
        from wintalk.metrics import Metrics

        calls = []

        class FakeVP:
            def add_ref(self, audio, label):
                calls.append(label)
                return True

        tmp = Path(tempfile.mkdtemp())
        s = Session(Hub(), "", tmp, enable_llm=False)
        s.history = [{"uid": 1, "speaker": "我"}]
        s.segments = {1: [0.0] * 1600}
        s.vp = FakeVP()
        s.metrics = Metrics(tmp, "t")
        self.assertTrue(s.confirm_label(1))
        self.assertEqual(calls, ["me"])
        kinds = [json.loads(l).get("kind") for l in open(tmp / "metrics-t.jsonl", encoding="utf-8")]
        self.assertIn("confirm", kinds)

    def test_confirm_other_label_feeds_negative(self):
        import tempfile
        from pathlib import Path
        from wintalk.hub import Hub
        from wintalk.session import Session

        calls = []

        class FakeVP:
            def add_ref(self, audio, label):
                calls.append(label)
                return True

        s = Session(Hub(), "", Path(tempfile.mkdtemp()), enable_llm=False)
        s.history = [{"uid": 2, "speaker": "对方 A"}]
        s.segments = {2: [0.0] * 1600}
        s.vp = FakeVP()
        s.confirm_label(2)
        self.assertEqual(calls, ["other"])


class TestPersonalization(unittest.TestCase):
    """结合本人背景：模型规则 + 缺背景时卡片提示 + UI ✓/✗ 契约。"""

    def test_card_sys_requires_personal_context(self):
        self.assertIn("结合本人背景", llm.CARD_SYS)
        self.assertIn("禁止只给通用定义", llm.CARD_SYS)

    def test_ui_has_confirm_buttons_and_hint(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(root, "ui", "index.html"), encoding="utf-8").read()
        self.assertIn("/utterance/confirm", html)
        self.assertIn('abtn ok', html)
        self.assertIn('abtn bad', html)
        self.assertIn("ev.hint", html)
        self.assertIn("label_confirmed", html)


class TestEnrollOther(unittest.TestCase):
    """常用的人：主动录入 → 存进 KnownVoices → 跨会议 match 认得。"""

    def _session(self):
        import tempfile
        from pathlib import Path
        from wintalk.hub import Hub
        from wintalk.session import Session
        from wintalk.speaker import KnownVoices

        class FakeVP:
            enrolling = False
            def embed(self, samples):
                return [1.0, 0.0, 0.0]

        tmp = Path(tempfile.mkdtemp())
        s = Session(Hub(), "", tmp, enable_llm=False)
        s.vp = FakeVP()
        s.known = KnownVoices(tmp / "voices.json")
        return s

    def test_enroll_stores_and_matches(self):
        s = self._session()
        self.assertTrue(s.start_enroll_other("王工", seconds=1.0))
        s._feed_enroll_other([0.0] * 16000)   # 1 秒麦克风音频
        self.assertIn("王工", [v["name"] for v in s.known.list()])
        self.assertIsNone(s._enroll_other)
        name, sim = s.known.match([1.0, 0.0, 0.0])
        self.assertEqual(name, "王工")

    def test_requires_name(self):
        s = self._session()
        self.assertFalse(s.start_enroll_other(""))

    def test_cancel(self):
        s = self._session()
        s.start_enroll_other("临时")
        s.cancel_enroll_other()
        self.assertIsNone(s._enroll_other)
        self.assertEqual(s.known.list(), [])


class TestScriptAlways(unittest.TestCase):
    """话术不再只在有漏洞时给：每张非 T3 卡都要有一句可念的下一句。"""
    def test_script_not_conditional_on_flaw(self):
        self.assertNotIn("若 flaw 非空", llm.CARD_SYS)
        self.assertIn("一句可直接说的下一句", llm.CARD_SYS)


class TestPrepVault(unittest.TestCase):
    """知识库选择要能持久化：set_vault 只存路径不索引，重开仍在。"""
    def test_set_vault_persists_without_index(self):
        import tempfile
        from pathlib import Path
        from wintalk.prep import Prep
        d = Path(tempfile.mkdtemp())
        p = Prep(store_dir=d)
        p.set_vault("/some/vault")
        self.assertEqual(p.vault, "/some/vault")
        self.assertEqual(p.vault_docs, [])          # 未索引
        p2 = Prep(store_dir=d)
        self.assertEqual(p2.vault, "/some/vault")   # 重开仍在


class TestSetupStatus(unittest.TestCase):
    """设置状态总览：必需/可选区分，状态正确。"""
    def test_setup_status_items(self):
        import tempfile
        from pathlib import Path
        from wintalk.hub import Hub
        from wintalk.session import Session

        class FakeVP:
            me_refs = [1, 2, 3]
        tmp = Path(tempfile.mkdtemp())
        (tmp / "silero_vad_v5.onnx").write_text("x")
        pf = tmp / "sherpa-onnx-streaming-paraformer-bilingual-zh-en"
        pf.mkdir(); (pf / "encoder.int8.onnx").write_text("x")
        s = Session(Hub(), "key", tmp, enable_llm=True)
        s.vp = FakeVP()
        items = s.setup_status(tmp, tmp / "capture")
        by = {i["label"]: i for i in items}
        self.assertTrue(by["ASR 模型"]["ok"])
        self.assertFalse(by["SenseVoice 终稿"]["ok"])
        self.assertTrue(by["SenseVoice 终稿"]["optional"])
        self.assertFalse(by["采集助手"]["ok"])      # capture 文件不存在
        self.assertTrue(by["答案模型 Key"]["ok"])
        self.assertTrue(by["我的声纹"]["ok"])
        self.assertIn("3 段", by["我的声纹"]["detail"])

"""簇级说话人归属的回归测试。

背景（2026-12-21 实测，这是本项目最关键的一次教训）：
    旧做法是**逐句**拿短句比声纹阈值。短句相似度天然低
    （同一人 1 秒只有 0.238、2 秒 0.468），阈值再准也判不准；
    判不准就落进"待确认"，而"待确认"在左栏显示成「我」，
    于是 363 段里 258 段被标成"我" —— 而屋里其实坐着 4 个人。

    新做法：每段算一个 192 维向量 → 聚成"说话人簇" → 拿**簇中心**比模板。
    簇中心是几十上百段的平均，稳定得多（同一人的簇 ~0.66，不同人的 ~0.25）。

这些断言锁住新行为，防止它退回逐句判。
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wintalk.attribution import Attributor, ME, OTHER, UNKNOWN


def _vec(seed, dim=192):
    """造一个确定性的伪声纹向量（同 seed → 同向量）。"""
    rng = np.random.RandomState(seed)
    v = rng.randn(dim).astype(np.float32)
    return v / np.linalg.norm(v)


class TestClusterLevelAttribution(unittest.TestCase):
    def setUp(self):
        self.me = _vec(1)
        self.other = _vec(2)
        self.third = _vec(3)

    def test_same_speaker_forms_one_cluster(self):
        att = Attributor()
        for i in range(12):
            att.add(self.me, 2.0, uid=i)
        self.assertEqual(len(att.clusters), 1)
        self.assertEqual(att.clusters[0].parts, 12)

    def test_different_speakers_form_separate_clusters(self):
        att = Attributor()
        for i in range(6):
            att.add(self.me, 2.0, uid=i)
        for i in range(6, 12):
            att.add(self.other, 2.0, uid=i)
        self.assertEqual(len(att.clusters), 2)

    def test_three_people_are_counted(self):
        att = Attributor()
        for i in range(6):
            att.add(self.me, 2.0, uid=i)
        for i in range(6, 12):
            att.add(self.other, 2.0, uid=i)
        for i in range(12, 18):
            att.add(self.third, 2.0, uid=i)
        att.set_me_refs([self.me])
        # 我 + 2 个对方 = 屋里 3 个人
        self.assertEqual(att.other_count(), 2)
        self.assertEqual(att.people_summary()["total_people"], 3)

    def test_cluster_center_matches_template_but_short_segments_do_not(self):
        """核心区别：簇中心像模板，短句不像。

        这正是"逐句判会全错、簇级判才对"的机制依据。
        """
        att = Attributor()
        att.set_me_refs([self.me])
        # 一段短的、偏移过的"我"的声音（相似度只有 0.3 左右）
        noisy = _vec(4) * 0.7 + self.me * 0.3
        noisy = noisy / np.linalg.norm(noisy)
        att.add(noisy, 1.0, uid=0)
        # 判不准 → 不能硬说成"我"
        c = att.clusters[0]
        self.assertFalse(c.reliable())
        self.assertEqual(c.identity, UNKNOWN)
        self.assertIn("疑似", att.label_of(c.id))

        # 同一个人的更多样本进来 → 簇中心稳了 → 判成"我"
        for i in range(1, 8):
            att.add(self.me * 0.85 + noisy * 0.15, 2.0, uid=i)
        att.resolve()
        self.assertEqual(att.clusters[0].identity, ME)
        self.assertEqual(att.label_of(att.clusters[0].id), "我")

    def test_other_person_is_not_labeled_me(self):
        att = Attributor()
        att.set_me_refs([self.me])
        for i in range(8):
            att.add(self.other, 2.0, uid=i)
        att.resolve()
        self.assertEqual(att.clusters[0].identity, OTHER)
        self.assertEqual(att.label_of(att.clusters[0].id), "对方 A")
        self.assertEqual(att.other_count(), 1)

    def test_unsure_never_becomes_me(self):
        """回归：旧逻辑里 unsure 会显示成「我」，导致整片贴错。"""
        att = Attributor()
        att.set_me_refs([self.me])
        # 一个跟谁都不像的簇
        for i in range(8):
            att.add(_vec(9), 2.0, uid=i)
        att.resolve()
        for c in att.clusters:
            self.assertNotEqual(c.identity, ME)

    def test_manual_override_wins(self):
        """人工点一下"这是我" → 整簇改标签（点一次修一个人）。"""
        att = Attributor()
        att.set_me_refs([self.me])
        for i in range(8):
            att.add(self.other, 2.0, uid=i)
        att.resolve()
        self.assertEqual(att.clusters[0].identity, OTHER)
        att.set_identity(att.clusters[0].id, ME)
        self.assertEqual(att.clusters[0].identity, ME)
        self.assertEqual(att.label_of(att.clusters[0].id), "我")
        # 再加样本也不该被声纹判定推翻（override 优先）
        for i in range(8, 12):
            att.add(self.other, 2.0, uid=i)
        att.resolve()
        self.assertEqual(att.clusters[0].identity, ME)

    def test_marking_one_as_me_demotes_wrongly_detected_me(self):
        """模板录成了别人的声音时，声纹会误判出两个"我"。

        人工把正确的那簇标成"我" → 误判的那簇必须自动降为"对方"，
        否则左栏会同时出现两个"我"。
        """
        att = Attributor()
        # 模板其实是"别人"的向量（这就是真实发生过的事：模板录成了 mo 的声音）
        att.set_me_refs([self.other])
        for i in range(6):
            att.add(self.other, 2.0, uid=i)     # 声纹会认为这是我
        for i in range(6, 12):
            att.add(self.me, 2.0, uid=i)        # 其实这才是我
        att.resolve()
        self.assertEqual(len(att.clusters), 2)
        # 用户点一下"这是我"
        me_cluster = next(c for c in att.clusters if c.parts == 6 and c.id != 0) \
            if len(att.clusters[0].uids) == 6 else att.clusters[1]
        att.set_identity(me_cluster.id, ME)
        # 现在只能有一个人是"我"
        mes = [c for c in att.clusters if c.identity == ME]
        self.assertEqual(len(mes), 1)
        self.assertEqual(mes[0].id, me_cluster.id)
        # 另一个降成了"对方"
        others = [c for c in att.clusters if c.identity == OTHER]
        self.assertEqual(len(others), 1)

    def test_letters_skip_me_cluster(self):
        """我占 0 号簇时，"对方"应该叫 A 而不是 B。"""
        att = Attributor()
        att.set_me_refs([self.me])
        for i in range(6):
            att.add(self.me, 2.0, uid=i)
        for i in range(6, 12):
            att.add(self.other, 2.0, uid=i)
        att.resolve()
        labels = [att.label_of(c.id) for c in att.clusters]
        self.assertIn("我", labels)
        self.assertIn("对方 A", labels)


if __name__ == "__main__":
    unittest.main()


class TestRecognitionDiagnostics(unittest.TestCase):
    """识别条件诊断：为什么字认不准 → 让界面看得见串音和双轨可用性。

    依据（2026-12-21 同源对照实测）：
        流式 paraformer 77.4% vs Whisper large-v3-turbo 78.4%
    ⇒ 换模型没用（30 倍大的模型只 +1%），瓶颈是**音频**。
    所以产品必须让人看见"我录到的音频条件"，而不是让人以为换模型就能准。
    """

    def _session(self):
        from wintalk.session import Session

        class Hub:
            def __init__(self):
                self.events = []

            def publish(self, ev):
                self.events.append(ev)

        s = Session(Hub(), "", "/tmp/wintalk-test-out", enable_llm=False)
        return s

    def test_diag_reports_crosstalk_and_missing_sys_audio(self):
        s = self._session()
        s.diag["mic_total"] = 100.0
        s.diag["mic_me"] = 60.0
        s.diag["mic_other"] = 40.0
        s.diag["sys_voice"] = 0.0
        d = s._publish_diag(force=True)
        self.assertAlmostEqual(d["cross_ratio"], 0.4, places=2)
        # 系统音轨没有对方 → 必须提示"只能靠麦克风录整个房间"
        self.assertTrue(any("系统音轨" in a for a in d["advice"]))
        # 串音 40% > 25% → 必须提示串音 + 耳机
        self.assertTrue(any("串音" in a for a in d["advice"]))
        self.assertTrue(any("耳机" in a for a in d["advice"]))

    def test_diag_says_sys_track_is_clean_when_available(self):
        s = self._session()
        s.diag["mic_total"] = 100.0
        s.diag["mic_me"] = 95.0
        s.diag["mic_other"] = 5.0
        s.diag["sys_voice"] = 30.0
        d = s._publish_diag(force=True)
        self.assertTrue(any("干净音频" in a for a in d["advice"]))
        # 串音很低 → 不该再抱怨串音
        self.assertFalse(any("耳机" in a for a in d["advice"]))

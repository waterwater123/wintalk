"""术语纠错的回归测试。

注意：`correct()` 是通过 `cli.py` 里 `post=terms.correct` 挂在 `TrackASR` 上的
（ASR 出口，正是 ADR-0027 §1 要求的位置），不是在 `session.on_utterance` 里调。

跑法（零依赖，纯标准库）：

    cd prototype && python3 -m unittest discover -s tests -v

为什么专门钉它：`docs/benchmarks/2026-12-19-answer-quality-and-voiceprint.md` 记录的
失败案例「CMS 被答成内容管理系统」，根因是术语被 ASR 切碎后模型自行补全。
这些断言把已修复的案例和**已知未覆盖的缺口**一起钉住，改动时不会悄悄退化。
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wintalk.hub import Hub
from wintalk.metrics import Metrics
from wintalk.session import Session
from wintalk.terms import TermStore


class TestCorrect(unittest.TestCase):
    def setUp(self):
        self.t = TermStore(terms=["G1", "CMS", "JVM", "GC", "慢 SQL",
                                  "dnq=G1", "batti=batch"])

    def test_split_ascii_is_restored(self):
        """实测失败案例：'c ms' 必须还原成 CMS，否则模型会答成「内容管理系统」。"""
        self.assertIn("CMS", self.t.correct("这里 g 一和 c ms 的区别是什么"))

    def test_explicit_alias_is_restored(self):
        self.assertIn("G1", self.t.correct("dnq 是默认收集器吗"))

    def test_alias_entry_from_benchmark(self):
        self.assertIn("batch", self.t.correct("batti 批量写入怎么用"))

    def test_case_fix_inside_cjk(self):
        self.assertIn("慢 SQL", self.t.correct("慢 sql 先看哪几个字段"))

    def test_no_damage_when_letters_are_not_adjacent(self):
        """'c 站' 和 'ms 键盘' 之间隔着中文，不该被拼成 CMS。"""
        src = "我在 c 站买了个 ms 键盘"
        self.assertEqual(self.t.correct(src), src)

    def test_no_damage_on_unrelated_ascii(self):
        src = "这个 API 的 QPS 很高"
        self.assertEqual(self.t.correct(src), src)

    def test_empty_and_none(self):
        self.assertEqual(self.t.correct(""), "")
        self.assertIsNone(self.t.correct(None))

    def test_hits_counter_moves(self):
        """ADR-0027 §29 说 hits 用来看纠错是否真的在发生。"""
        before = self.t.hits
        self.t.correct("c ms 和 dnq")
        self.assertGreater(self.t.hits, before)

    def test_known_gap_short_term_not_fuzzy_matched(self):
        """已记录的限制：'g 一' 不会还原成 G1——短词条 _max_dist=0，且中文会断开 ASCII 片段。
        这条断言钉住现状；将来若要覆盖它，改这里的同时必须同步 ADR-0027 §32。"""
        self.assertNotIn("G1", self.t.correct("g 一 是垃圾回收器吗"))


class TestPostHookContract(unittest.TestCase):
    """`asr.TrackASR` 是用 `post=terms.correct` 以函数引用的方式挂上去的
    （cli.py:140-142，两条轨都挂；capture 与 replay 共用同一个 tracks 字典）。
    所以它必须满足：入 str 出 str、可当纯函数反复调用、且**幂等**。
    不幂等的话，同一段文本被二次处理就会走样。"""

    def setUp(self):
        self.t = TermStore(terms=["CMS", "G1", "dnq=G1", "batti=batch"])

    def test_idempotent(self):
        for src in ["这里 c ms 和 dnq 的区别", "batti 批量写入与慢 sql"]:
            once = self.t.correct(src)
            self.assertEqual(self.t.correct(once), once, f"不幂等：{src}")

    def test_returns_str_for_str(self):
        self.assertIsInstance(self.t.correct("c ms"), str)

    def test_does_not_mutate_input_list(self):
        terms = TermStore(terms=["CMS"])
        before = list(terms.entries)
        terms.correct("c ms")
        self.assertEqual([e["term"] for e in before], [e["term"] for e in terms.entries])


if __name__ == "__main__":
    unittest.main(verbosity=2)

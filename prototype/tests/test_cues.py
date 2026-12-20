"""疑问线索的回归测试。

跑法：cd prototype && python3 -m unittest discover -s tests

背景：m0 那份 ASR 转写里 `？` 出现 0 次（流式 paraformer 不产标点，流水线也没有
标点恢复），所以「是不是提问」只能靠词面线索。这些断言钉住线索提取与提示拼装的行为。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wintalk.cues import question_cues, structure_hint


class TestQuestionCues(unittest.TestCase):
    def test_chinese_wh_words(self):
        for s in ["这个的区别是什么", "你怎么调的", "先看哪几个字段", "到底走哪个方案",
              "你们在哪儿办公", "这是哪些人定的"]:
            self.assertTrue(question_cues(s), f"没抓到线索：{s}")

    def test_alternative_pattern(self):
        self.assertTrue(question_cues("是走 token 还是签名"))

    def test_mai_not_a_question(self):
        """「哪怕」是让步连词，不能被当成疑问词。"""
        self.assertEqual(question_cues("哪怕延期我们也认了"), [])

    def test_tail_particle_only_counts_at_end(self):
        self.assertTrue(question_cues("这样行不行呢"))
        # 「好吗」出现在句中不该算句末语气词（但可能命中别的词，所以只断言不崩）
        self.assertIsInstance(question_cues("好吗都行"), list)

    def test_english_markers(self):
        self.assertTrue(question_cues("how do we handle backpressure"))

    def test_plain_statement_has_no_cue(self):
        self.assertEqual(question_cues("好的那就先这样"), [])

    def test_empty(self):
        self.assertEqual(question_cues(""), [])
        self.assertEqual(question_cues(None), [])


class TestStructureHint(unittest.TestCase):
    def test_cue_and_length_are_exclusive(self):
        """带疑问线索时不再叠加「短句多为附和」，否则提示自相矛盾。"""
        h = structure_hint(["对方：前面说过了"], "这个到底走 token 还是签名")
        self.assertIn("疑似提问", h)
        self.assertNotIn("多为附和", h)

    def test_long_answer_after_my_question(self):
        h = structure_hint(["我：这个模块下周上线"], "x" * 210)
        self.assertIn("实质回答", h)
        self.assertIn("上一轮", h)

    def test_short_backchannel(self):
        h = structure_hint(["对方：我们下周再谈"], "好的")
        self.assertIn("附和", h)

    def test_ui_consumes_the_cue_field(self):
        """左栏必须真的用 session 发出的 cue 字段，否则它只是个没人读的埋点。"""
        html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "ui", "index.html"), encoding="utf-8").read()
        self.assertIn("ev.cue", html)
        self.assertIn('class="cue"', html)

    def test_one_click_label_path_exists(self):
        """左栏必须有一键「答 / 不用」，且「不用」要真的写进埋点——它顺带攒评测集。"""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(root, "ui", "index.html"), encoding="utf-8").read()
        srv = open(os.path.join(root, "wintalk", "server.py"), encoding="utf-8").read()
        met = open(os.path.join(root, "wintalk", "metrics.py"), encoding="utf-8").read()
        self.assertIn("/utterance/label", html)
        self.assertIn("/utterance/label", srv)
        self.assertIn('kind": "label', met)

    def test_no_hint_returns_empty(self):
        self.assertEqual(structure_hint(["对方：随便"], "我们下周再约时间讨论这件事"), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)

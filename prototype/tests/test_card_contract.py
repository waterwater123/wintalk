"""应答卡判定契约的回归测试。

产品要求（2026-12-20 明确）：对方说话时分两条路——
  1. 是提问 → 给答案；
  2. **不是提问**但观点有漏洞 → 也要出卡，给漏洞与反驳话术。

曾经 `CARD_SYS` 里写着「T3 时 answer/flaw/script 留空」，等于主动丢掉第 2 条。
这些断言防止它退回单分支。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wintalk import llm


class TestResolveTier(unittest.TestCase):
    def test_flawed_statement_is_promoted_to_t1b(self):
        """模型误判 T3 但写出了 flaw → 按 T1b 出卡。"""
        self.assertEqual(llm.resolve_tier({"tier": "T3", "flaw": "把时延问题等同于整体不可维护"}), "T1b")

    def test_genuine_t3_stays_t3(self):
        self.assertEqual(llm.resolve_tier({"tier": "T3", "flaw": ""}), "T3")

    def test_whitespace_only_flaw_is_not_a_flaw(self):
        self.assertEqual(llm.resolve_tier({"tier": "T3", "flaw": "   "}), "T3")

    def test_real_tiers_pass_through(self):
        for t in ("T1a", "T1b", "T2"):
            self.assertEqual(llm.resolve_tier({"tier": t, "flaw": "有"}), t)

    def test_missing_tier(self):
        self.assertEqual(llm.resolve_tier({}), "")


class TestPromptContract(unittest.TestCase):
    def test_prompt_has_two_branch_judgement(self):
        self.assertIn("不是提问", llm.CARD_SYS)

    def test_prompt_says_flawed_statement_needs_a_card(self):
        self.assertIn("有漏洞就照样出卡", llm.CARD_SYS)

    def test_t1b_definition_covers_statements_with_flaws(self):
        i = llm.CARD_SYS.index("T1b=")
        self.assertIn("陈述", llm.CARD_SYS[i:i + 60])

    def test_t3_requires_no_flaw_found(self):
        self.assertIn("挑不出漏洞", llm.CARD_SYS)

    def test_stance_is_required_first(self):
        """卡片第一优先级是给判断/倾向，不是逐字稿——使用者要的是"该往哪边走"。"""
        self.assertIn('"stance"', llm.CARD_SYS)
        self.assertIn("必须先给", llm.CARD_SYS)

    def test_answer_targets_points_not_a_verbatim_script(self):
        """卡片是建议：使用者会自己换词，所以 answer 的目标是"要点"而不是"逐字稿"。
        注意：这只约束通用应答字段；ADR-0015/0017 的「自述档案」仍然要求可照读，
        那是刻意设计，不受本条约束。"""
        self.assertNotIn("可直接照读", llm.CARD_SYS)
        self.assertIn("使用者会自己换说法", llm.CARD_SYS)


class TestLabelRecord(unittest.TestCase):
    """左栏一键标注必须真的落盘——它是评测集的唯一来源。"""

    def test_label_is_written(self):
        import json, pathlib, tempfile
        from wintalk.metrics import Metrics
        d = pathlib.Path(tempfile.mkdtemp())
        m = Metrics(d, "t-label")
        m.label(7, False, cue="什么", text="这个到底什么时候能好")
        m.label(9, True)
        stats = m.finish()
        rows = [json.loads(x) for x in (d / "metrics-t-label.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        lab = [r for r in rows if r["kind"] == "label"]
        self.assertEqual(len(lab), 2)
        self.assertFalse(lab[0]["needs_response"])
        self.assertEqual(lab[0]["cue"], "什么")
        self.assertTrue(lab[1]["needs_response"])
        self.assertEqual(stats["labeled"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

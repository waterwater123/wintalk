# -*- coding: utf-8 -*-
"""沟通排期：下一场防重复 / 第N场序号 / 状态流转 的契约测试。

背景：用户连点「下一场」曾平铺出十几条一模一样的「·下一场·下一场」，且开完的会
永远停在 planned、跟没开的混在一起。这里钉住修复后的行为：
  · 一个线程同时只保留一条“待开的下一场”，连点不重复建；
  · 下一场标题用“第N场”序号，不再无限拼「·下一场」；
  · mark_status 能把某场标 running/done（开完留在线程历史里，不删）。

跑法：cd prototype && python3 -m unittest discover -s tests
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from wintalk.comms import CommStore


class CommNextTests(unittest.TestCase):
    def setUp(self):
        self.cm = CommStore(tempfile.mkdtemp())
        self.root = self.cm.upsert({"title": "范围对齐", "role": "对齐方"})

    def test_next_dedup_no_spam(self):
        ids = [self.cm.next_comm(self.root["id"])["id"] for _ in range(6)]
        kids = [c for c in self.cm.comms if c.get("parent_id") == self.root["id"]]
        self.assertEqual(len(self.cm.comms), 2)      # root + 唯一一条下一场
        self.assertEqual(len(set(ids)), 1)           # 连点返回同一条
        self.assertEqual(len(kids), 1)

    def test_next_title_uses_ordinal(self):
        child = self.cm.next_comm(self.root["id"])
        self.assertEqual(child["title"], "第2场")
        self.assertNotIn("·下一场", child["title"])

    def test_next_after_done_creates_new(self):
        child = self.cm.next_comm(self.root["id"])
        self.cm.mark_status(child["id"], "done")
        third = self.cm.next_comm(self.root["id"])
        self.assertEqual(third["title"], "第3场")
        self.assertEqual(len(self.cm.comms), 3)
        self.assertNotEqual(third["id"], child["id"])

    def test_inherits_context(self):
        self.cm.upsert({"id": self.root["id"], "boundary": "只对齐不评价",
                        "materials": ["m1"], "open_items": ["未决A"]})
        child = self.cm.next_comm(self.root["id"])
        self.assertEqual(child["role"], "对齐方")
        self.assertEqual(child["boundary"], "只对齐不评价")
        self.assertEqual(child["inherited_open"], ["未决A"])
        self.assertEqual(child["thread_id"], self.root["thread_id"])

    def test_status_transitions(self):
        self.assertEqual(self.root["status"], "planned")
        self.assertTrue(self.cm.mark_status(self.root["id"], "running"))
        self.assertEqual(self.cm.get(self.root["id"])["status"], "running")
        self.assertTrue(self.cm.mark_status(self.root["id"], "done"))
        self.assertEqual(self.cm.get(self.root["id"])["status"], "done")
        self.assertFalse(self.cm.mark_status("nope", "done"))

    def test_id_unique_same_millisecond(self):
        # 同一毫秒内新建多条不应碰撞覆盖（旧实现用毫秒时间戳做 id 会撞）
        a = self.cm.upsert({"title": "A"})
        b = self.cm.upsert({"title": "B"})
        self.assertNotEqual(a["id"], b["id"])
        self.assertIsNotNone(self.cm.get(a["id"]))
        self.assertIsNotNone(self.cm.get(b["id"]))


if __name__ == "__main__":
    unittest.main()

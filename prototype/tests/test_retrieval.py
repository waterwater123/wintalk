# -*- coding: utf-8 -*-
"""知识库混合召回契约：分词器、关键词兜底、向量召回（有模型才跑）。
跑法：cd prototype && python3 -m unittest discover -s tests
"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from wintalk.prep import Prep
from wintalk.embed import BertTokenizer, get_embedder

MODELS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")
VOCAB = os.path.join(MODELS, "bge-small-zh-v1.5", "vocab.txt")


def _prep(models):
    p = Prep(store_dir=tempfile.mkdtemp()); p.models_dir = models
    p.add_doc("cap.md", "本服务日活约120万，峰值QPS约8000，做了限流与容量规划。")
    p.add_doc("price.md", "供应商报价不含运维，按年付。")
    return p


class TokenizerTests(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(VOCAB), "no vocab")
    def test_encode(self):
        tok = BertTokenizer(VOCAB)
        ids = tok.encode("你好 ABC 123")
        self.assertEqual(ids[0], tok.cls); self.assertEqual(ids[-1], tok.sep)
        self.assertTrue(all(isinstance(i, int) for i in ids))
        self.assertGreater(len(ids), 4)


class RetrievalTests(unittest.TestCase):
    def test_keyword_fallback(self):
        p = _prep(None)  # 无模型 → 纯关键词
        hit = [x["source"] for x in p.search("运维怎么算")]
        self.assertIn("price.md", hit)               # 词面重合命中
        self.assertEqual(p.search("吞吐能力"), [])    # 无词面重合 → 关键词召不回（证明兜底行为）

    @unittest.skipUnless(get_embedder(MODELS) is not None, "no embedding model")
    def test_hybrid_recall(self):
        q = "业务规模有多大"   # 与 日活/QPS 零词面重合
        self.assertEqual(_prep(None).search(q), [])  # 关键词召不回
        r = _prep(MODELS).search(q)
        self.assertIn("cap.md", [x["source"] for x in r])  # 向量把它召回进 top-k
        self.assertEqual(r[0]["source"], "cap.md")          # 该清晰案例排第一


if __name__ == "__main__":
    unittest.main()

"""模型自动下载的跳过/缺失判定（纯标准库，不联网）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from wintalk import fetch_models


class TestFetchModels(unittest.TestCase):
    def test_skips_when_all_present(self):
        d = Path(tempfile.mkdtemp())
        for _k, (_url, _arc, files) in fetch_models.MODELS.items():
            for f in files:
                p = d / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
        got = fetch_models.ensure_models(d, log=lambda m: None)
        self.assertEqual(got, [])

    def test_missing_detection(self):
        d = Path(tempfile.mkdtemp())
        self.assertEqual(fetch_models._missing(d, ["a/b.onnx"]), ["a/b.onnx"])
        (d / "a").mkdir()
        (d / "a" / "b.onnx").write_text("x")
        self.assertEqual(fetch_models._missing(d, ["a/b.onnx"]), [])

    def test_sensevoice_optional(self):
        d = Path(tempfile.mkdtemp())
        for k in ("silero", "paraformer"):
            for f in fetch_models.MODELS[k][2]:
                p = d / f
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
        got = fetch_models.ensure_models(d, include_sensevoice=False, log=lambda m: None)
        self.assertEqual(got, [])  # sensevoice 缺失但被排除，不下载

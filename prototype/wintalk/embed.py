# -*- coding: utf-8 -*-
"""本地文本嵌入（bge-small-zh-v1.5，int8 ONNX）：用于知识库向量/混合召回。
全本机运行，不联网；缺模型/缺 onnxruntime 时返回 None，调用方退回关键词检索。
BERT 分词用纯 Python 实现（vocab.txt），不依赖 transformers/tokenizers。
"""
import unicodedata
from pathlib import Path
import numpy as np

QUERY_INSTR = "为这个句子生成表示以用于检索相关文章："


class BertTokenizer:
    def __init__(self, vocab_path):
        lines = Path(vocab_path).read_text(encoding="utf-8").splitlines()
        self.vocab = {t: i for i, t in enumerate(lines)}
        self.unk = self.vocab["[UNK]"]; self.cls = self.vocab["[CLS]"]; self.sep = self.vocab["[SEP]"]

    @staticmethod
    def _is_cjk(c):
        o = ord(c)
        return (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0x20000 <= o <= 0x2A6DF
                or 0x2A700 <= o <= 0x2B73F or 0x2B740 <= o <= 0x2B81F or 0x2B820 <= o <= 0x2CEAF
                or 0xF900 <= o <= 0xFAFF or 0x2F800 <= o <= 0x2FA1F)

    @staticmethod
    def _is_punct(c):
        o = ord(c)
        if 33 <= o <= 47 or 58 <= o <= 64 or 91 <= o <= 96 or 123 <= o <= 126:
            return True
        return unicodedata.category(c).startswith("P")

    def _basic(self, text):
        text = "".join(c for c in text if c == "\t" or c == "\n" or c == "\r"
                       or (c != "\ufffd" and unicodedata.category(c)[0] != "C"))
        text = "".join((" " + c + " ") if self._is_cjk(c) else c for c in text)
        text = text.lower()
        text = "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
        toks, cur = [], ""
        for ch in text:
            if ch.isspace():
                if cur: toks.append(cur); cur = ""
            elif self._is_punct(ch):
                if cur: toks.append(cur); cur = ""
                toks.append(ch)
            else:
                cur += ch
        if cur: toks.append(cur)
        return toks

    def _wordpiece(self, token):
        if len(token) > 100:
            return [self.unk]
        subs, start = [], 0
        while start < len(token):
            end, cur = len(token), None
            while start < end:
                sub = token[start:end]
                if start > 0: sub = "##" + sub
                if sub in self.vocab:
                    cur = sub; break
                end -= 1
            if cur is None:
                return [self.unk]
            subs.append(self.vocab[cur]); start = end
        return subs

    def encode(self, text, max_len=512):
        ids = [self.cls]
        for tok in self._basic(text):
            ids += self._wordpiece(tok)
            if len(ids) >= max_len - 1:
                break
        return ids[:max_len - 1] + [self.sep]


class Embedder:
    def __init__(self, model_dir):
        import onnxruntime as ort
        md = Path(model_dir)
        self.tok = BertTokenizer(md / "vocab.txt")
        so = ort.SessionOptions(); so.log_severity_level = 3
        self.sess = ort.InferenceSession(str(md / "onnx" / "model_int8.onnx"),
                                         sess_options=so, providers=["CPUExecutionProvider"])

    def embed(self, texts, is_query=False, max_len=512, batch=32):
        if isinstance(texts, str):
            texts = [texts]
        if not texts:
            return np.zeros((0, 512), dtype=np.float32)
        prefix = QUERY_INSTR if is_query else ""
        vecs = []
        for i in range(0, len(texts), batch):
            chunk = texts[i:i + batch]
            enc = [self.tok.encode(prefix + t, max_len) for t in chunk]
            L = max(len(x) for x in enc)
            ii = np.zeros((len(enc), L), dtype=np.int64)
            am = np.zeros_like(ii); tt = np.zeros_like(ii)
            for j, ids in enumerate(enc):
                ii[j, :len(ids)] = ids; am[j, :len(ids)] = 1
            out = self.sess.run(["last_hidden_state"],
                                {"input_ids": ii, "attention_mask": am, "token_type_ids": tt})[0]
            v = out[:, 0, :]  # CLS 池化（bge 约定）
            v = v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)
            vecs.append(v.astype(np.float32))
        return np.concatenate(vecs, axis=0)


_CACHE = {}


def get_embedder(models_dir):
    """按 models_dir 缓存单例；缺模型/onnxruntime → None（调用方退回关键词）。"""
    key = str(models_dir)
    if key in _CACHE:
        return _CACHE[key]
    md = Path(models_dir) / "bge-small-zh-v1.5"
    emb = None
    if (md / "onnx" / "model_int8.onnx").exists() and (md / "vocab.txt").exists():
        try:
            emb = Embedder(md)
        except Exception:
            emb = None
    _CACHE[key] = emb
    return emb

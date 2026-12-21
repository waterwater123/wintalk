"""会前准备（ADR-0014 的落地）：主题 + 背景材料 + Obsidian vault + 热词。

会前把"背景"喂给答案模型，卡片才会答得准：
  · 会议主题/目标   → 答案的立场基准（ADR-0012 §12.5 导航模型的"目的地"）
  · 背景材料（粘贴/上传）→ 事实来源，卡片的 sources 里要标出来
  · Obsidian vault  → 本地知识库，可选；只在本机索引，**不联网**
  · 热词表          → 见 terms.py（ASR 纠错 + 术语注入）

检索是**关键词打分**（BM25 简化版），不是向量检索：
    原型阶段先要"能引用到正确的那一段"，不追求召回。
"""
import json
import os
import re
import time
from pathlib import Path

CJK = re.compile(r"[一-鿿]")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9_+#.\-]*")
MAX_DOC_CHARS = 8000          # 单篇最多索引这么多字
def discover_vaults():
    """从 Obsidian 配置发现本机库（只读 obsidian.json，不联网）。返回 [{name,path}]。"""
    import os
    p = os.path.expanduser("~/Library/Application Support/obsidian/obsidian.json")
    out = []
    try:
        data = json.loads(Path(p).read_text(encoding="utf-8"))
        for _vid, v in (data.get("vaults") or {}).items():
            path = v.get("path")
            if path and os.path.isdir(path):
                out.append({"name": os.path.basename(path.rstrip("/")) or path, "path": path})
    except Exception:
        pass
    return out


MAX_VAULT_FILES = 2000        # vault 最多索引多少篇
MAX_VAULT_CHARS = 4_000_000   # vault 索引总量上限（字符）
MAX_CTX_CHARS = 2400          # 单次注入提示词的背景上限
SNIP_CHARS = 700


def default_dir(write=False):
    from .paths import data_path
    return data_path(write=write)


def tokenize(text: str):
    """中文按 2-gram、英文按词 —— 够用且不需要额外依赖。"""
    text = (text or "").lower()
    toks = []
    for w in WORD.findall(text):
        toks.append(w)
    cjk = CJK.sub(lambda m: m.group(0), "".join(re.findall(r"[一-鿿]+", text)))
    for run in re.findall(r"[一-鿿]+", text):
        if len(run) == 1:
            toks.append(run)
        else:
            for i in range(len(run) - 1):
                toks.append(run[i:i + 2])
    return toks


def strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            return parts[2].lstrip("\n")
    return text


class Prep:
    """会前准备状态（可持久化）。"""

    def __init__(self, store_dir=None, terms=None):
        self.dir = Path(store_dir) if store_dir else default_dir()
        self._explicit_dir = bool(store_dir)   # 显式指定过目录 → 不被兼容层改写
        self.terms = terms
        self.topic = ""
        self.notes = ""            # 手写/粘贴的补充材料
        self.docs = []             # [{source, text, added}]
        self.vault = ""            # Obsidian vault 路径
        self.vault_docs = []       # [{path, title, text}]
        self.vault_indexed_at = 0
        self.load()

    # ---------- 持久化 ----------
    @property
    def _file(self):
        return self.dir / "prep.json"

    def load(self):
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
        except Exception:
            return
        self.topic = raw.get("topic", "")
        self.notes = raw.get("notes", "")
        self.docs = raw.get("docs", [])
        self.vault = raw.get("vault", "")
        self.vault_docs = raw.get("vault_docs", [])
        self.vault_indexed_at = raw.get("vault_indexed_at", 0)

    def save(self):
        try:
            if not self._explicit_dir:
                self.dir = default_dir(write=True)  # 首次写入时触发目录迁移
            self.dir.mkdir(parents=True, exist_ok=True)
            self._file.write_text(json.dumps({
                "topic": self.topic, "notes": self.notes, "docs": self.docs,
                "vault": self.vault, "vault_docs": self.vault_docs,
                "vault_indexed_at": self.vault_indexed_at,
            }, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    # ---------- 设置 ----------
    def set_topic(self, topic):
        self.topic = (topic or "").strip()
        self.save()
        return self.topic

    def set_notes(self, text):
        self.notes = (text or "").strip()
        self.save()
        return self.notes

    def set_vault(self, path):
        """只记住知识库路径（不索引）；检索索引由 index_vault 单独建立。"""
        self.vault = (path or "").strip()
        self.save()
        return self.vault

    def add_doc(self, source, text):
        text = (text or "").strip()
        if not text:
            return False
        for d in self.docs:
            if d["source"] == source:
                d["text"] = text
                self.save()
                return True
        self.docs.append({"source": source, "text": text, "added": time.strftime("%H:%M")})
        self.save()
        return True

    def remove_doc(self, source):
        n = len(self.docs)
        self.docs = [d for d in self.docs if d["source"] != source]
        if len(self.docs) != n:
            self.save()
            return True
        return False

    def add_terms(self, raw):
        """会前补充热词（与术语表同一个存储）。"""
        if not self.terms:
            return False
        ok = self.terms.add(raw)
        if ok:
            self.save()
        return ok

    # ---------- Obsidian ----------
    def index_vault(self, path):
        """扫描 Obsidian vault（只读 .md），返回 (数量, 错误信息)。"""
        p = Path(path).expanduser()
        if not p.is_dir():
            return 0, f"目录不存在：{p}"
        docs = []
        total = 0
        try:
            for f in sorted(p.rglob("*.md")):
                if ".obsidian" in f.parts or ".trash" in f.parts:
                    continue
                try:
                    if f.stat().st_size > 400_000:
                        continue
                    raw = f.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                body = strip_frontmatter(raw).strip()
                if not body:
                    continue
                title = f.stem
                m = re.search(r"^#\s+(.+)$", body, re.M)
                if m:
                    title = m.group(1).strip()
                body = body[:MAX_DOC_CHARS]
                docs.append({"path": str(f), "title": title, "text": body})
                total += len(body)
                if len(docs) >= MAX_VAULT_FILES or total >= MAX_VAULT_CHARS:
                    break
        except Exception as e:
            return 0, f"扫描失败：{e}"
        self.vault = str(p)
        self.vault_docs = docs
        self.vault_indexed_at = int(time.time())
        self.save()
        return len(docs), ""

    # ---------- 检索 ----------
    def _pool(self):
        pool = [{"source": d["source"], "text": d["text"]} for d in self.docs]
        pool += [{"source": "obsidian:" + d["path"], "text": d["title"] + "\n" + d["text"]}
                 for d in self.vault_docs]
        return pool

    def search(self, query, topk=5):
        """关键词打分检索：返回 [{source, snippet, score}]。"""
        pool = self._pool()
        if not pool:
            return []
        toks = tokenize(query)
        if not toks:
            return []
        scored = []
        ql = query.lower()
        for doc in pool:
            low = doc["text"].lower()
            title = doc["text"].split("\n", 1)[0].lower()
            score = 0.0
            for t in set(toks):
                if len(t) < 2:
                    continue
                c = low.count(t)
                if c:
                    score += (1.0 + len(t) * 0.1) * min(c, 5)
                if t in title:
                    score += 1.5
            if ql and ql in low:
                score += 4.0
            if score > 0:
                scored.append((score, doc))
        scored.sort(key=lambda x: -x[0])
        out = []
        for score, doc in scored[:topk]:
            out.append({"source": doc["source"], "snippet": self._snippet(doc["text"], toks),
                        "score": round(score, 2)})
        return out

    @staticmethod
    def _snippet(text, toks, width=SNIP_CHARS):
        low = text.lower()
        pos = -1
        for t in sorted(set(toks), key=len, reverse=True):
            if len(t) < 2:
                continue
            i = low.find(t)
            if i >= 0:
                pos = i
                break
        if pos < 0:
            return text[:width]
        start = max(0, pos - width // 3)
        return text[start:start + width]

    # ---------- 给答案模型用 ----------
    def context(self, question, topic=True, topk=5):
        """返回 (上下文文本, 来源列表)。"""
        parts = []
        sources = []
        if topic and self.topic:
            parts.append("【会议主题/目标】\n" + self.topic)
        if self.notes:
            parts.append("【我提供的背景说明】\n" + self.notes[:1200])
            sources.append("会前说明")
        hits = self.search(question, topk=topk) if question else []
        if hits:
            block = []
            for h in hits:
                block.append(f"— {h['source']}：\n{h['snippet']}")
                sources.append(h["source"])
            parts.append("【从我的资料里检索到的相关片段】\n" + "\n".join(block))
        return ("\n\n".join(parts) if parts else ""), sources

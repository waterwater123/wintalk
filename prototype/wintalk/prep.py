"""会前准备（ADR-0014 的落地）：主题 + 背景材料 + Obsidian vault + 热词。

会前把"背景"喂给答案模型，卡片才会答得准：
  · 会议主题/目标   → 答案的立场基准（ADR-0012 §12.5 导航模型的"目的地"）
  · 背景材料（粘贴/上传）→ 事实来源，卡片的 sources 里要标出来
  · Obsidian vault  → 本地知识库（.md 笔记 + .txt 附件原文），可选；只在本机索引，**不联网**
  · 热词表          → 见 terms.py（ASR 纠错 + 术语注入）

检索是**关键词打分**（BM25 简化版），不是向量检索：
    原型阶段先要"能引用到正确的那一段"，不追求召回。
"""
import json
import math
import os
import re
import time
from pathlib import Path

CJK = re.compile(r"[一-鿿]")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9_+#.\-]*")
MAX_DOC_CHARS = 40000         # 单篇索引安全阀（正常卡片全文入索引，不再 8000 腰斩）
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
MAX_CTX_CHARS = 9000          # 单次注入提示词的背景总量上限
SNIP_CHARS = 900
ENTITY_MAX = 2                # 问题点名系统时，最多优先调取几张系统卡
ENTITY_SNIP = 1800            # 每张系统卡注入的片段上限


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
        self.goal = ""             # 本场目标：我想要什么（决定建议方向）
        self.role = ""             # 我的角色（对齐方/防守方/谈判方…）
        self.boundary = ""         # 边界（如：对方负责的项目，只对齐不评价）
        self.thread_id = ""        # 所属沟通线程
        self.comm_id = ""          # 当前选中的排期沟通
        self.memory = ""           # 线程长期记忆（Obsidian 笔记文本）
        self.notes = ""            # 手写/粘贴的补充材料
        self.docs = []             # [{source, text, added}]
        self.vault = ""            # Obsidian vault 路径
        self.vault_docs = []       # [{path, title, text}]
        self.vault_indexed_at = 0
        self.models_dir = None     # 设了才启用向量召回（bge-small-zh，本地）
        self._emb = None; self._emb_tried = False; self._vec = {}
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
        self.goal = raw.get("goal", "")
        self.role = raw.get("role", "")
        self.boundary = raw.get("boundary", "")
        self.thread_id = raw.get("thread_id", "")
        self.comm_id = raw.get("comm_id", "")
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
                "topic": self.topic, "goal": self.goal, "role": self.role, "boundary": self.boundary,
                "thread_id": self.thread_id, "comm_id": self.comm_id, "notes": self.notes, "docs": self.docs,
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

    def set_goal(self, goal):
        self.goal = (goal or "").strip()
        self.save()
        return self.goal

    def set_role(self, role):
        self.role = (role or "").strip(); self.save(); return self.role

    def set_boundary(self, boundary):
        self.boundary = (boundary or "").strip(); self.save(); return self.boundary

    def load_comm(self, comm, memory=""):
        """从排期沟通加载准备（互不覆盖：每条 comm 独立）。"""
        self.comm_id = comm.get("id", "")
        self.thread_id = comm.get("thread_id", "")
        self.topic = comm.get("title", "") or self.topic
        self.goal = comm.get("goal", "")
        self.role = comm.get("role", "")
        self.boundary = comm.get("boundary", "")
        self.memory = memory or ""
        self.save()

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
        """扫描 Obsidian vault（.md 笔记 + .txt 附件原文），返回 (数量, 错误信息)。"""
        p = Path(path).expanduser()
        if not p.is_dir():
            return 0, f"目录不存在：{p}"
        docs = []
        total = 0
        try:
            files = sorted(f for f in p.rglob("*")
                           if f.is_file() and f.suffix.lower() in (".md", ".txt"))
            for f in files:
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
                if f.suffix.lower() == ".md":
                    m = re.search(r"^#\s+(.+)$", body, re.M)
                    if m:
                        title = m.group(1).strip()
                else:
                    # .txt 附件：取首个非空行作标题（过长则退回文件名）
                    first = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
                    if first and len(first) <= 60:
                        title = first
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
        try:
            if self._embedder() is not None:
                self._doc_vecs(self._pool())   # 预热向量缓存，避免首查卡顿
        except Exception:
            pass
        return len(docs), ""

    # ---------- 检索 ----------
    def _pool(self):
        pool = [{"source": d["source"], "text": d["text"]} for d in self.docs]
        pool += [{"source": "obsidian:" + d["path"], "text": d["title"] + "\n" + d["text"]}
                 for d in self.vault_docs]
        return pool

    def _embedder(self):
        if self._emb_tried:
            return self._emb
        self._emb_tried = True
        if self.models_dir:
            try:
                from .embed import get_embedder
                self._emb = get_embedder(self.models_dir)
            except Exception:
                self._emb = None
        return self._emb

    def _doc_vecs(self, pool):
        """按内容哈希缓存文档向量；只嵌入新增/变化的文档。"""
        import hashlib
        import numpy as np
        emb = self._embedder()
        keys = [hashlib.md5(d["text"].encode("utf-8")).hexdigest() for d in pool]
        missing = [i for i, k in enumerate(keys) if k not in self._vec]
        if missing:
            vecs = emb.embed([pool[i]["text"] for i in missing])
            for j, i in enumerate(missing):
                self._vec[keys[i]] = vecs[j]
        return np.array([self._vec[k] for k in keys], dtype=np.float32)

    def search(self, query, topk=8):
        """混合召回：关键词(BM25+IDF) ⊕ 本地向量(bge)，RRF 融合；无模型退回纯关键词。"""
        pool = self._pool()
        if not pool:
            return []
        toks = tokenize(query)
        emb = self._embedder()
        if not toks and emb is None:
            return []
        tset = {t for t in set(toks) if len(t) >= 2}
        lows = [(doc, doc["text"].lower()) for doc in pool]
        n = len(pool)
        avglen = sum(len(low) for _, low in lows) / max(n, 1)
        idf = {t: math.log(1 + n / (1 + sum(1 for _, low in lows if t in low))) for t in tset}
        ql = query.lower()
        scored = []
        for doc, low in lows:
            title = doc["text"].split("\n", 1)[0].lower()
            name = re.sub(r"\.(md|txt)$", "", doc["source"].split("/")[-1].lower())
            score = 0.0
            for t in tset:
                w = idf[t]; c = low.count(t)
                if c:
                    score += w * (1.0 + len(t) * 0.1) * min(c, 5)
                if t in title:
                    score += w * 1.5
                if t in name:
                    score += w * 2.0
            if ql and ql in low:
                score += 4.0
            score *= avglen / (avglen + 0.5 * max(0, len(low) - avglen))
            if score > 0:
                scored.append((score, doc))
        scored.sort(key=lambda x: -x[0])
        bysrc = {d["source"]: d for d in pool}
        snip = lambda d: self._snippet(d["text"], toks)
        # 向量召回（top20 进融合，避免不相关文档也拿名次分）
        vrank = {}
        if emb is not None and query.strip():
            try:
                vecs = self._doc_vecs(pool)
                qv = emb.embed([query], is_query=True)[0]
                cos = vecs @ qv
                order = sorted(range(len(pool)), key=lambda i: -float(cos[i]))[:20]
                vrank = {pool[i]["source"]: r for r, i in enumerate(order)}
            except Exception:
                vrank = {}
        if not vrank:   # 无模型/向量失败 → 纯关键词（行为不回退）
            return [{"source": d["source"], "snippet": snip(d), "score": round(sc, 2)} for sc, d in scored[:topk]]
        krank = {d["source"]: r for r, (sc, d) in enumerate(scored)}
        fused = {}
        for src, r in krank.items():
            fused[src] = fused.get(src, 0.0) + 1.0 / (60 + r)
        for src, r in vrank.items():
            fused[src] = fused.get(src, 0.0) + 1.0 / (60 + r)
        order = sorted(fused, key=lambda x: -fused[x])[:topk]
        return [{"source": src, "snippet": snip(bysrc[src]), "score": round(fused[src], 4)} for src in order]

    @staticmethod
    def _sections(text):
        """按 markdown 标题切段（含标题前的引子段），返回 [(heading, body)]。"""
        parts = re.split(r"(?m)^(#{1,6}\s+.*)$", text)
        secs = []
        pre = parts[0].strip()
        if pre:
            secs.append(("", pre))
        for i in range(1, len(parts), 2):
            head = parts[i].strip()
            body = parts[i + 1] if i + 1 < len(parts) else ""
            secs.append((head, (head + "\n" + body).strip()))
        return secs or [("", text)]

    @classmethod
    def _snippet(cls, text, toks, width=SNIP_CHARS):
        """多窗口：取最相关的至多 2 个章节，各定位命中词窗口后拼接（覆盖一篇里的多处相关）。"""
        tset = {t for t in set(toks) if len(t) >= 2}
        scored = []
        for head, body in cls._sections(text):
            low = body.lower()
            sc = sum(low.count(t) for t in tset)
            if head and any(t in head.lower() for t in tset):
                sc += 3
            if sc > 0:
                scored.append((sc, body))
        scored.sort(key=lambda x: -x[0])
        if not scored:
            return text[:width]
        per = width // 2 if len(scored) >= 2 else width
        outs = []
        for sc, body in scored[:2]:
            low = body.lower()
            pos = -1
            for t in sorted(tset, key=len, reverse=True):
                i = low.find(t)
                if i >= 0:
                    pos = i
                    break
            if pos < 0:
                outs.append(body[:per])
            else:
                start = max(0, pos - per // 3)
                outs.append(body[start:start + per])
        return "\n…\n".join(outs)

    def vault_status(self):
        """索引新鲜度：比索引新的文件 / 新增未索引 / 已删仍留索引（轻量 stat 扫描）。"""
        if not self.vault or not self.vault_indexed_at:
            return {"indexed": False, "stale": False}
        p = Path(self.vault)
        if not p.is_dir():
            return {"indexed": True, "stale": True, "missing_dir": True,
                    "indexed_at": self.vault_indexed_at}
        indexed = {d["path"] for d in self.vault_docs}
        newer = missing = 0
        seen = set()
        try:
            for f in p.rglob("*"):
                if not f.is_file() or f.suffix.lower() not in (".md", ".txt"):
                    continue
                if ".obsidian" in f.parts or ".trash" in f.parts:
                    continue
                fp = str(f)
                seen.add(fp)
                try:
                    mt = f.stat().st_mtime
                except OSError:
                    continue
                if fp not in indexed:
                    missing += 1
                elif mt > self.vault_indexed_at:
                    newer += 1
        except OSError:
            pass
        removed = len(indexed - seen)
        return {"indexed": True, "newer": newer, "missing": missing, "removed": removed,
                "stale": bool(newer or missing or removed),
                "indexed_at": self.vault_indexed_at}

    # 通用词停用表：卡名里含这些词不算"系统名"，避免把清单/盘点类文档当系统卡强塞
    _NAME_STOP = {"系统", "平台", "文档", "要点", "清单", "对照", "盘点", "全景", "首页",
                  "基线", "架构", "知识库", "术语", "层级", "业务", "规模", "历史", "当前",
                  "现状", "理解", "完整性", "风险", "决策", "记录", "修正", "判断", "应用",
                  "领域", "索引", "未答", "待确认", "已确认", "事实", "连线", "台账",
                  "接入", "深度", "分层", "供应商", "全景图"}

    @classmethod
    def _name_keys(cls, doc):
        """从文件名/标题提取系统名候选：全名 + ASCII 缩写。"""
        stem = Path(doc["path"]).stem
        lead = re.split(r"[（(，,：:·]", doc.get("title", ""))[0].strip()
        keys = {stem, lead}
        for src in (stem, lead):
            for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.]{1,9}", re.sub(r"[-_]", " ", src)):
                keys.add(w)
        return {k.strip() for k in keys if len(k.strip()) >= 2 and k.strip() not in cls._NAME_STOP}

    def entity_cards(self, question):
        """问题里点名的系统卡（按文件名/标题的系统名匹配），不受关键词排名限制。"""
        if not question:
            return []
        ql = question.lower()
        matched = []
        for doc in self.vault_docs:
            best = 0
            for k in self._name_keys(doc):
                kl = k.lower()
                if re.fullmatch(r"[a-z0-9+#.]+", kl):
                    ok = re.search(r"(?<![a-z0-9])" + re.escape(kl) + r"(?![a-z0-9])", ql)
                else:
                    ok = kl in ql
                if ok:
                    best = max(best, len(k))
            if best:
                matched.append((best, doc))
        # 同名匹配时，文件名更短者视为系统正卡（系统正卡优先于其衍生要点文档）
        matched.sort(key=lambda x: (-x[0], len(Path(x[1]["path"]).stem)))
        return [d for _, d in matched[:ENTITY_MAX]]

    def _entity_snip(self, doc, toks, width=ENTITY_SNIP):
        """系统卡注入：首段（定位/边界/对接摘要）必取，其余章节按查询相关度补足。"""
        tset = {t for t in set(toks) if len(t) >= 2}
        secs = self._sections(doc["text"])
        first = secs[0][1] if secs else doc["text"]
        out = [first[:1100]]
        n = len(out[0])
        scored = []
        for head, body in secs[1:]:
            low = body.lower()
            sc = sum(low.count(t) for t in tset)
            if head and any(t in head.lower() for t in tset):
                sc += 3
            scored.append((sc, body))
        scored.sort(key=lambda x: -x[0])
        for sc, body in scored:
            if n >= width or (sc <= 0 and n >= 1100):
                break
            piece = body[:width - n]
            out.append(piece)
            n += len(piece)
        return "\n".join(out)[:width]

    # ---------- 给答案模型用 ----------
    def meeting_vocab(self, limit=60):
        """从本场材料（主题 + vault 标题/文件名/正文）动态抽专名清单，供术语还原锚定。
        不写死任何词——每场会议用自己的材料生成，会议结束即弃。"""
        key = (self.vault_indexed_at, self.topic)
        if getattr(self, "_vocab_key", None) == key and getattr(self, "_vocab_cache", None):
            return self._vocab_cache
        from collections import Counter
        cnt = Counter()
        texts = [self.topic or ""]
        for d in self.vault_docs:
            texts.append(d.get("title", "") + " " + Path(d["path"]).stem)
            texts.append(d["text"][:1500])
        for t in texts:
            for w in re.findall(r"[A-Z][A-Za-z0-9+#]{1,11}", t):   # ASCII 专名/缩写
                cnt[w] += 1
            for w in re.findall(r"[「【]([^」】]{2,12})[」】]", t):  # 括号内专名
                cnt[w] += 1
        common = {"The","This","That","These","Those","And","For","With","From","Into",
                  "What","When","Where","Which","How","Why","All","Any","Not","But",
                  "Can","Will","Would","Should","Sheet","SHEET","OK","TODO"}
        vocab = [w for w, _ in cnt.most_common(limit * 2) if w not in common][:limit]
        self._vocab_key, self._vocab_cache = key, vocab
        return vocab

    def context(self, question, topic=True, topk=8):
        """返回 (上下文文本, 来源列表)。系统卡优先 + 多窗口检索，按优先级装配不超预算。"""
        blocks = []  # (文本, [来源])，按优先级排序
        if self.goal:
            blocks.append(("【本场目标（我想要的，建议方向须服务它）】\n" + self.goal, []))
        if self.role or self.boundary:
            st = "【我的角色/边界（决定该不该接、用什么方向）】\n"
            if self.role: st += "角色：" + self.role + "\n"
            if self.boundary: st += "边界：" + self.boundary + "\n"
            st += ("据此选方向：对方负责的事+我方对齐→倾听/确认/问清，不评价不对抗；"
                   "我的事被挑战→拿证据防守；判不准→默认倾听/确认（保守），不默认对抗。")
            blocks.append((st, []))
        if self.memory:
            blocks.append(("【沟通记忆（上次到哪了/决议/未决项/对方立场，须衔接）】\n" + self.memory[:1500], ["沟通记忆"]))
        if topic and self.topic:
            blocks.append(("【会议主题/目标】\n" + self.topic, []))
        vocab = self.meeting_vocab()
        if vocab:
            blocks.append(("【本场专名（转写专名优先按此还原）】\n" + "、".join(vocab), []))
        if self.notes:
            blocks.append(("【我提供的背景说明】\n" + self.notes[:1200], ["会前说明"]))
        toks = tokenize(question) if question else []
        used = set()
        # ① 问题点名的系统卡优先调取（不受关键词排名限制）
        entities = self.entity_cards(question) if question else []
        if entities:
            b = []
            for d in entities:
                src = "obsidian:" + d["path"]
                used.add(src)
                b.append(f"— {d['title']}（{src}）：\n{self._entity_snip(d, toks)}")
            blocks.append(("【问题点名的系统卡（优先调取，务必据此作答）】\n" + "\n".join(b),
                           ["obsidian:" + d["path"] for d in entities]))
        # ② 关键词检索补充（每篇多窗口，跳过已优先调取的卡）
        hits = self.search(question, topk=topk) if question else []
        first = True
        for h in hits:
            if h["source"] in used:
                continue
            used.add(h["source"])
            head = "【从我的资料里检索到的相关片段】\n" if first else ""
            first = False
            blocks.append((head + f"— {h['source']}：\n{h['snippet']}", [h["source"]]))
        # 按优先级装配，总量不超预算（避免硬截断切断片段）
        parts, sources, n = [], [], 0
        for text, srcs in blocks:
            room = MAX_CTX_CHARS - n
            if room < 200:
                break
            if len(text) > room:
                text = text[:room]
            parts.append(text)
            sources.extend(srcs)
            n += len(text) + 2
        return "\n\n".join(parts), sources

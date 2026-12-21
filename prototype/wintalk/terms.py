"""术语表（热词）与本地纠错。

为什么不用 ASR 的热词偏置（2026-12-19 实测）：
    sherpa-onnx 的 contextual biasing **只支持 transducer**；我们用的
    streaming-paraformer-bilingual 会直接忽略 hotwords
    （库内日志："Only transducer models support contextual biasing."）。
⇒ 改走两条路：
    ① 本地纠错：ASR 之后用术语表把 "c ms"→CMS、"batti"→batch 这类切碎的写法改回来；
    ② 术语注入：术语表一并交给答案模型，让它先还原术语再作答
       （ADR-0019：术语表完整度排在"区分我 vs 对方"之后，但对付技术词是有效的）。

术语条目写法：
    "CMS"            → 普通词条：识别成 c ms / C M S / cms 时自动改回 CMS
    "dnq=G1"         → 显式别名：ASR 常写成 dnq，改回 G1
    "误写=正确写法"      → 同上（中文误写也支持）
"""
import json
import os
import difflib
import re

# 从给的 8 道面试题里抽出的种子术语
DEFAULT_TERMS = [
    "G1", "CMS", "JVM", "GC", "Spring", "MyBatis", "Redis", "MySQL", "Kafka",
    "RAG", "AI 服务", "分页", "慢 SQL", "索引下推", "覆盖索引", "幂等键", "熔断", "OKR",
    "Token 计费", "模型网关", "批量写入", "循环依赖", "配置动态刷新", "执行计划",
    "文档切块", "召回过滤", "重平衡", "分布式锁",
]

# 候选 ASCII 片段（词 + 词间空格/点/下划线/连字符）
_ASCII_RUN = re.compile(r"[A-Za-z0-9]+(?:[ ._\-][A-Za-z0-9]+)*")
_CJK = re.compile(r"[一-鿿]+")


def _skeleton(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _max_dist(key: str) -> int:
    """允许的近似距离：短词更严，长词放宽。"""
    n = len(key)
    if n <= 2:
        return 0
    if n <= 4:
        return 1
    return 2


class TermStore:
    """术语表 + 纠错。可持久化到 JSON。"""

    def __init__(self, path=None, terms=None):
        self.path = path
        self.entries = []
        self.hits = 0
        if terms is None and path and os.path.exists(path):
            try:
                raw = json.load(open(path, encoding="utf-8"))
                terms = raw.get("terms", [])
            except Exception:
                terms = []
        for t in (terms if terms is not None else DEFAULT_TERMS):
            self.add(t, save=False)

    # ---------- 管理 ----------
    def add(self, raw: str, save=True):
        raw = (raw or "").strip()
        if not raw:
            return False
        if raw in [e["raw"] for e in self.entries]:
            return False
        if "=" in raw:
            alias, term = raw.split("=", 1)
        elif "→" in raw:
            alias, term = raw.split("→", 1)
        else:
            alias, term = None, raw
        alias = (alias or "").strip() or None
        term = term.strip()
        # 领域锚："G1|JVM 垃圾回收器" → 术语 G1，领域注 JVM 垃圾回收器。
        # 注入答案模型时带上领域，防跨域瞎猜（CMS≠内容管理系统）。
        domain = None
        if "|" in term:
            term, domain = term.split("|", 1)
            term, domain = term.strip(), domain.strip() or None
        if not term:
            return False
        self.entries.append({"raw": raw, "alias": alias, "term": term, "domain": domain})
        if save:
            self.save()
        return True

    def remove(self, raw: str):
        n = len(self.entries)
        self.entries = [e for e in self.entries if e["raw"] != raw]
        if len(self.entries) != n:
            self.save()
            return True
        return False

    def list(self):
        return [e["raw"] for e in self.entries]

    def save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"terms": self.list()}, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    # ---------- 纠错 ----------
    def correct(self, text: str) -> str:
        """把 ASR 切碎/错写的术语改回来。"""
        if not text:
            return text
        out = text
        for e in self.entries:
            out = self._correct_one(out, e)
        return out

    def _correct_one(self, text: str, e):
        alias, term = e["alias"], e["term"]
        if alias:
            # 显式别名：精确替换（ASCII 不区分大小写），短别名允许 1 个字的偏差
            pat = re.compile(re.escape(alias), re.IGNORECASE if alias.isascii() else 0)
            if pat.search(text):
                text = pat.sub(term, text)
                self.hits += 1
                return text
            if alias.isascii() and len(alias) >= 4:
                text = self._fuzzy_sub(text, alias, term, maxd=1)
            return text
        # 普通词条：只对 ASCII 部分做替换（"AI 服务" → 校正 AI，前提是"服务"也在句中）
        cjk = "".join(_CJK.findall(term))   # 词条里的中文部分（"AI 服务" → "服务"）
        for part in re.findall(r"[A-Za-z][A-Za-z0-9]*", term):
            if cjk and cjk not in text:
                continue
            text = self._sub_word(text, part, part)
        return text

    def _sub_word(self, text: str, want: str, repl: str):
        key = _skeleton(want)
        if not key:
            return text
        out = text
        for m in list(_ASCII_RUN.finditer(text)):
            span = m.group(0)
            sk = _skeleton(span)
            if not sk:
                continue
            if sk == key:
                out = out.replace(span, repl, 1)
                self.hits += 1
            elif len(sk) >= 3 and _levenshtein(sk, key) <= _max_dist(key):
                out = out.replace(span, repl, 1)
                self.hits += 1
        return out

    def _fuzzy_sub(self, text: str, alias: str, repl: str, maxd=1):
        key = _skeleton(alias)
        out = text
        for m in list(_ASCII_RUN.finditer(text)):
            span = m.group(0)
            sk = _skeleton(span)
            if len(sk) >= 3 and _levenshtein(sk, key) <= maxd:
                out = out.replace(span, repl, 1)
                self.hits += 1
        return out

    # ---------- 给答案模型用 ----------
    def glossary(self, limit=40):
        """术语表文本，注入答案模型的提示词。"""
        terms = [(e["term"] + "（" + e["domain"] + "）" if e.get("domain") else e["term"])
                 for e in self.entries][:limit]
        aliases = [f"{e['alias']}→{e['term']}" for e in self.entries if e["alias"]][:20]
        lines = []
        if terms:
            lines.append("术语表：" + "、".join(terms))
        if aliases:
            lines.append("已知误写：" + "、".join(aliases))
        return "\n".join(lines)


def pick_final(stream_text: str, final_text: str, dur: float) -> str:
    """SenseVoice 终稿采纳闸（新录音24 A/B 实测后加）。

    长段（≥1.5s）：离线整段重认显著更准（碎片词 -79%、补回吞字），分歧多为真纠错 → 采纳。
    短段（<1.5s）且与流式文本严重分歧（相似率<0.35）：多半是嘈杂/串音段，
    离线模型会 hallucinate 出流畅错句（实测 2 例，含粤语漂移）→ 保留流式的诚实碎片。
    """
    if not final_text:
        return stream_text
    if not stream_text:
        return final_text if dur >= 1.0 else stream_text
    if dur >= 1.5:
        return final_text
    r = difflib.SequenceMatcher(None, stream_text, final_text).ratio()
    return final_text if r >= 0.35 else stream_text

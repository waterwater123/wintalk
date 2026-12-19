"""说话人聚类（单麦模式）：把"非我"的片段分成 A/B/C…，并支持"攒够再认人"。

设计来源（2026-12-19）：
  · 使用者提出"不是我的声音按声纹差别分成 a、b、c"——即 ADR-0007 的 L2（开放集，只给簇标签）；
  · 参考 Auday 的做法：**不要求提前录别人的声纹**，系统发现"同一个人反复出现"后再建议命名，
    命名可改可删，声纹档案只在本机。

实测依据（使用者真实会议录音 189 段，人工标注 我95/对方94）：
  · 只用我的声纹判"我 vs 非我"：阈值 0.40 时 我 95/95、非我 75/94 → 总准确率 89.9%
  · 离线聚类 k=2：89.9%
  · **在线增量聚类（簇上限 2）：只有 57.7%**——早期簇没成型，大量"我"被当对方
  ⇒ 所以：实时出卡不等"认人"；认人（命名 A/B/C）后台攒够再建议（Auday 的 5 分钟思路）。
"""
import json
import time
from pathlib import Path

# 分层原则（："最开始的关键是识别我和其他人，然后是其他几个人"）：
#   第一层（硬关键）= 我 vs 其他 → 由「我的声纹」负责，出卡精确率实测 100%、覆盖 97.3%
#   第二层（次要）  = 其他几个人之间的区分 → 只有"新出现的第 2、3 个人"才需要攒够
#   ⇒ 所以**最早出现的那个簇默认就是对方，不用攒**，第一句话就能出卡（实测零额外延迟）。
ASSIGN_SIM = 0.40        # 与簇中心相似度 ≥ 此值 → 归入该簇
NOISE_SIM = 0.30         # 最高的簇中心相似度仍 < 此值 → 噪声（咳嗽/环境音），不出卡
MERGE_SIM = 0.72         # 两个簇中心相似度 ≥ 此值 → 合并（同一人因信道变化被拆开）
MAX_CLUSTERS = 4
MIN_CLUSTER_SECONDS = 10.0   # 非首个簇：攒够 10 秒才出卡（防噪声冒充"第三个人"）
MIN_CLUSTER_PARTS = 2
SUGGEST_SECONDS = 180.0      # 攒够 3 分钟 → 建议命名（Auday 用 5 分钟，我们更短些）
SUGGEST_MIN_PARTS = 6


class Clusterer:
    """在线增量聚类。只在"非我"的片段上运行。"""

    def __init__(self):
        self.clusters = []     # [{id, center(np), seconds, parts, label, suggested}]
        self._next = 0
        self.first_id = None   # 最早出现的簇 = 默认"对方"

    def reset(self):
        self.clusters = []
        self._next = 0
        self.first_id = None

    def add(self, emb, dur):
        """返回 (cluster_id, state)；state ∈ known/new/merged/noise。"""
        if emb is None:
            return None, "noise"
        if not self.clusters:
            return self._new(emb, dur), "new"
        sims = [(float(emb @ c["center"]), c) for c in self.clusters]
        best, bc = max(sims, key=lambda x: x[0])
        if best >= ASSIGN_SIM:
            self._absorb(bc, emb, dur)
            merged = self._maybe_merge()
            return (bc["id"], "merged" if merged else "known")
        if len(self.clusters) < MAX_CLUSTERS:
            return self._new(emb, dur), "new"
        if best >= NOISE_SIM:
            self._absorb(bc, emb, dur)
            return bc["id"], "known"
        return None, "noise"

    def _new(self, emb, dur):
        c = {"id": self._next, "center": emb.copy(), "seconds": float(dur),
             "parts": 1, "label": _name(self._next), "suggested": False}
        self._next += 1
        self.clusters.append(c)
        if self.first_id is None:
            self.first_id = c["id"]
        return c["id"]

    def _absorb(self, c, emb, dur):
        w = min(0.25, 1.0 / max(c["parts"], 1))
        nc = c["center"] * (1 - w) + emb * w
        n = float((nc ** 2).sum() ** 0.5)
        c["center"] = nc / n if n > 0 else c["center"]
        c["seconds"] += float(dur)
        c["parts"] += 1

    def _maybe_merge(self):
        for i in range(len(self.clusters)):
            for j in range(i + 1, len(self.clusters)):
                a, b = self.clusters[i], self.clusters[j]
                if float(a["center"] @ b["center"]) >= MERGE_SIM:
                    tot = max(a["seconds"] + b["seconds"], 1e-6)
                    nc = (a["center"] * a["seconds"] + b["center"] * b["seconds"]) / tot
                    n = float((nc ** 2).sum() ** 0.5)
                    a["center"] = nc / n if n > 0 else a["center"]
                    a["seconds"] += b["seconds"]
                    a["parts"] += b["parts"]
                    self.clusters.remove(b)
                    return True
        return False

    def can_emit(self, cid):
        """该簇能否当作"对方的话"出卡。

        分层规则（见文件头）：最早那个簇 = 默认对方，**第一句就出**；
        后来才出现的人（第 2、3 个簇）需要攒够，避免咳嗽/环境音冒充"另一个人"。
        """
        c = self.get(cid)
        if not c:
            return False
        if self.first_id is not None and c["id"] == self.first_id:
            return True
        return c["seconds"] >= MIN_CLUSTER_SECONDS and c["parts"] >= MIN_CLUSTER_PARTS

    def due_suggestions(self):
        """到该建议命名的簇（攒够时长且没建议过）。"""
        out = []
        for c in self.clusters:
            if not c["suggested"] and c["seconds"] >= SUGGEST_SECONDS and c["parts"] >= SUGGEST_MIN_PARTS:
                c["suggested"] = True
                out.append(c)
        return out

    def get(self, cid):
        for c in self.clusters:
            if c["id"] == cid:
                return c
        return None

    def rename(self, cid, label):
        c = self.get(cid)
        if c:
            c["label"] = (label or c["label"]).strip()[:12]
        return c

    def snapshot(self):
        return [{"id": c["id"], "label": c["label"], "seconds": round(c["seconds"], 1),
                 "parts": c["parts"]} for c in self.clusters]


def _name(i):
    return "对方 " + chr(ord("A") + i)


class KnownVoices:
    """已命名的声音档案（本机保存）。命名过的簇下次遇到能直接叫出名字。"""

    def __init__(self, path):
        self.path = Path(path)
        self.items = []
        self.load()

    def load(self):
        try:
            self.items = json.loads(self.path.read_text(encoding="utf-8")).get("voices", [])
        except Exception:
            self.items = []

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"voices": self.items}, ensure_ascii=False),
                                 encoding="utf-8")
        except OSError:
            pass

    def match(self, emb, thr=0.62):
        best, name = None, None
        for v in self.items:
            c = v.get("center")
            if not c:
                continue
            s = float(emb @ _unit(c))
            if best is None or s > best:
                best, name = s, v["name"]
        return (name, best) if (best is not None and best >= thr) else (None, best)

    def add(self, name, emb):
        self.items = [v for v in self.items if v["name"] != name]
        self.items.append({"name": (name or "").strip()[:12],
                           "center": [float(x) for x in emb],
                           "added": time.strftime("%Y-%m-%d %H:%M")})
        self.items = self.items[-10:]      # 上限 10（与 Auday 同量级）
        self.save()
        return True

    def remove(self, name):
        n = len(self.items)
        self.items = [v for v in self.items if v["name"] != name]
        if len(self.items) != n:
            self.save()
            return True
        return False

    def list(self):
        return [{"name": v["name"], "added": v.get("added", "")} for v in self.items]


def _unit(v):
    import numpy as np
    a = np.asarray(v, dtype="float32")
    n = float(np.linalg.norm(a))
    return a / n if n > 0 else a

"""说话人归属：**先聚类，再判身份**（簇级判定）。

为什么不能逐句判（2026-12-21 实测，这是本项目的关键教训）：
    逐句拿短句去比声纹模板，**短句的相似度天然低**：
        同一人 3s=0.694 / 2s=0.468 / 1.5s=0.349 / 1s=0.238
    阈值再准也救不了 —— 1 秒的句子只有 0.238，判不准就落进"待确认"，
    而"待确认"在左栏显示成「我」，于是**整场会看起来全是自己说的**。
    实测：363 段里 258 段被判成"我"，而屋里其实坐着 4 个人。

簇级判定（正确做法）：
    1. 每段话算一个 192 维声纹向量
    2. 把整场的话按音色聚成若干**说话人簇**（每个人一个簇）
    3. 拿**簇中心**（几十秒、上百段的平均）去比"我的模板"
       → 簇中心比单句稳得多：同一人的簇中心 ~0.66，不同人的 ~0.25
    4. 判定结果挂在**簇**上，不是挂在句上 ⇒ 同一簇里所有句标签一致

于是"区分我 vs 别人"和"区分其他有几个人"**用同一套机制**同时解决：
    · 簇中心像我的模板 → 这个簇是"我"
    · 其余簇 → 对方 A / B / C（几个人就是几个簇）
"""
import json
import time

import numpy as np

SR = 16000

# ---------- 聚类参数（按簇中心距离，不是按单句距离） ----------
# 簇间合并门槛：两个簇中心相似度 ≥ 此值 → 认为是同一个人
MERGE_SIM = 0.62
# 新片段归入某簇的门槛
ASSIGN_SIM = 0.42
# 一个簇至少要攒够这么多秒，说话人身份才可信（否则只是"某人说了两句"）
MIN_CLUSTER_SECONDS = 4.0
MIN_CLUSTER_PARTS = 2
# 簇中心判"是我"的门槛
ME_CLUSTER_SIM = 0.45
# 低于此值 → 确定不是"我"
# 标定（2026-12-21，真实会议 + 干净模板，app 自己的流水线 356 段）：
#   我的簇 0.604 ／ 第三个人 0.353 ／ 第二个人 0.220
#   ⇒ 0.40 能把三个人都分清，且不会把"我"误判出去（我的簇离 0.40 还有 0.2 的余量）。
#   早先用 0.34 时第三个人卡在"疑似"，明明不是我还不敢下结论 —— 阈值偏保守。
NOT_ME_CLUSTER_SIM = 0.40

ME = "me"
OTHER = "other"
UNKNOWN = "unknown"


def _unit(v):
    a = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(a))
    return a / n if n > 0 else a


class Cluster:
    """一个说话人簇。"""

    def __init__(self, cid, emb, uid=None):
        self.id = cid
        self.center = _unit(emb)
        self.parts = 1
        self.seconds = 0.0
        self.uids = [uid] if uid is not None else []
        self.label = ""          # 用户起的名字（空 = 用默认「对方 X」）
        self.identity = UNKNOWN  # me / other / unknown
        self.identity_sim = None
        self.override = None     # 人工指定（"这是我"/"这不是我"）→ 优先于声纹判定
        self.created = time.time()
        self.last_seen = time.time()

    def absorb(self, emb, dur, uid=None):
        w = min(0.3, 1.0 / max(self.parts, 1))
        nc = self.center * (1 - w) + _unit(emb) * w
        self.center = _unit(nc)
        self.parts += 1
        self.seconds += float(dur)
        if uid is not None:
            self.uids.append(uid)
        self.last_seen = time.time()

    def reliable(self):
        return self.seconds >= MIN_CLUSTER_SECONDS and self.parts >= MIN_CLUSTER_PARTS

    def default_label(self, index):
        return "对方 " + chr(ord("A") + index)

    def snapshot(self, letter=None):
        return {"id": self.id, "label": self.label or ("对方 " + (letter or chr(ord("A") + self.id))),
                "seconds": round(self.seconds, 1), "parts": self.parts,
                "identity": self.identity,
                "identity_sim": (round(self.identity_sim, 3)
                                 if self.identity_sim is not None else None),
                "reliable": self.reliable()}


class Attributor:
    """麦克风轨的说话人归属：聚类 → 判身份 → 给标签。

    用法：
        att = Attributor()
        cid = att.add(emb, dur, uid=uid)       # 每段话喂一次
        att.set_me_refs([vec, ...])             # 设置"我的模板"
        att.resolve()                           # 重新判定各簇身份
        label = att.label_of(cid)              # 「我」/「对方 A」/「待确认」
    """

    def __init__(self, max_clusters=8):
        self.clusters = []
        self.next_id = 0
        self.me_refs = []
        self.max_clusters = max_clusters
        self._last_resolve = 0.0

    # ---------- 模板 ----------
    def set_me_refs(self, refs):
        self.me_refs = [_unit(r) for r in refs if r is not None]
        self.resolve()

    # ---------- 聚类 ----------
    def add(self, emb, dur, uid=None):
        if emb is None:
            return None
        v = _unit(emb)
        best, best_sim = None, -1.0
        for c in self.clusters:
            s = float(v @ c.center)
            if s > best_sim:
                best, best_sim = c, s
        if best is not None and best_sim >= ASSIGN_SIM:
            best.absorb(v, dur, uid)
            self._maybe_merge()
            return best.id
        if len(self.clusters) >= self.max_clusters:
            # 已有太多簇：塞进最像的那个（宁可混，不可乱 proliferate）
            if best is not None:
                best.absorb(v, dur, uid)
                return best.id
            return None
        c = Cluster(self.next_id, v, uid)
        self.next_id += 1
        c.seconds = float(dur)
        self.clusters.append(c)
        return c.id

    def _maybe_merge(self):
        """两个簇中心太像 → 合并（同一个人换了信道/情绪时被拆开）。"""
        for i in range(len(self.clusters)):
            for j in range(i + 1, len(self.clusters)):
                a, b = self.clusters[i], self.clusters[j]
                if float(a.center @ b.center) >= MERGE_SIM:
                    tot = max(a.seconds + b.seconds, 1e-6)
                    nc = (a.center * a.seconds + b.center * b.seconds) / tot
                    a.center = _unit(nc)
                    a.seconds += b.seconds
                    a.parts += b.parts
                    a.uids.extend(b.uids)
                    self.clusters.pop(j)
                    return True
        return False

    def get(self, cid):
        for c in self.clusters:
            if c.id == cid:
                return c
        return None

    # ---------- 身份判定（簇级） ----------
    def resolve(self):
        """拿簇中心比"我的模板" → 决定每个簇是"我"还是"对方"。"""
        for c in self.clusters:
            if c.override is not None:
                c.identity = c.override
                continue
            if not self.me_refs:
                c.identity = UNKNOWN
                c.identity_sim = None
                continue
            sim = max(float(c.center @ r) for r in self.me_refs)
            c.identity_sim = sim
            if not c.reliable():
                # 还没攒够：不下结论，但也不能说成"我"
                c.identity = UNKNOWN
                continue
            if sim >= ME_CLUSTER_SIM:
                c.identity = ME
            elif sim <= NOT_ME_CLUSTER_SIM:
                c.identity = OTHER
            else:
                c.identity = UNKNOWN
        self._last_resolve = time.time()
        return [c.snapshot() for c in self.clusters]

    def other_letters(self):
        """给"对方"簇按出场顺序分配 A/B/C（"我"不占字母）。"""
        out = {}
        k = 0
        for c in sorted(self.clusters, key=lambda x: x.created):
            if c.identity == ME:
                continue
            out[c.id] = chr(ord("A") + k)
            k += 1
        return out

    def label_of(self, cid):
        c = self.get(cid)
        if c is None:
            return "待确认"
        if c.label:
            return c.label
        if c.identity == ME:
            return "我"
        letters = self.other_letters()
        letter = letters.get(c.id, chr(ord("A") + c.id))
        if c.identity == OTHER:
            return "对方 " + letter
        # 不可靠 / 介于中间 → 老实说"疑似"，不硬说成"我"
        return "疑似对方 " + letter

    def is_me(self, cid):
        c = self.get(cid)
        return bool(c is not None and c.identity == ME)

    def other_count(self):
        """有几个"对方"（簇级可靠判定）。"""
        return sum(1 for c in self.clusters if c.identity == OTHER and c.reliable())

    def people_summary(self):
        """界面上显示用：屋里一共几个人、分别是谁。"""
        me = [c for c in self.clusters if c.identity == ME]
        other = [c for c in self.clusters if c.identity == OTHER and c.reliable()]
        unsure = [c for c in self.clusters if c.identity == UNKNOWN and c.reliable()]
        return {
            "me_clusters": len(me),
            "other_clusters": len(other),
            "unsure_clusters": len(unsure),
            "total_people": len(me) + len(other),
            "clusters": [c.snapshot() for c in self.clusters],
        }

    def set_identity(self, cid, identity):
        """人工指定某个簇的身份（"我" / "对方"）。**优先于声纹判定**。

        这是"点一次修一个人"的入口：屋里 4 个人时，模板再准也难免错一个，
        用户点一下"这是我"，整簇（这个人说的所有话）立刻改标签。

        连带效果：把某个簇标成"我"时，**其他被声纹误判成"我"的簇自动降为"对方"**
        —— 一个人只能是我；模板录错时（如录成了对方的声音）不降级会同时出现两个"我"。
        """
        c = self.get(cid)
        if c is None:
            return False
        if identity not in (ME, OTHER):
            c.override = None
        else:
            c.override = identity
            if identity == ME:
                for other in self.clusters:
                    if other.id != c.id and other.identity == ME and other.override is None:
                        other.override = OTHER      # 误判成"我"的 → 降为"对方"
        self.resolve()
        return True

    def rename(self, cid, name):
        c = self.get(cid)
        if c is None:
            return False
        c.label = (name or "").strip()[:12]
        return True

    def reset(self):
        self.clusters = []
        self.next_id = 0

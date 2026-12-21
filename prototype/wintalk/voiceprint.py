"""声纹（3D-Speaker CAM++）：麦克风轨门控 + **声纹档案库**（最多 3 个，开会选一个）。

为什么需要门控（反馈）：麦克风轨并不只收我 —— 扬声器外放的对方声音、
广播/环境音都会进来。若把 mic 轨一律当"我"，左栏就会出现"我没说过的话"。

问题1 的根因与修法（2026-12-19 实测）：
    同一人相似度**随段长衰减**（本机 CAM++ 余弦）：
        3s=0.694 / 2s=0.468 / 1.5s=0.349 / 1.0s=0.238 / 0.7s=0.304
        不同人=0.099   真人 vs TTS=-0.090
    ⇒ 固定阈值 0.45 会**误杀本人的短句**（需求描述："识别成环境的也是我"）。
修法四条：
    ① 阈值随段长自适应（THRESHOLD_CURVE，标定值见上）；
    ② 二态改**三态**：我 / 待确认 / 环境声 —— 低置信度不再直接判"环境声"；
    ③ 使用者可在左栏点一下纠正归属，纠正结果回灌成模板（我的样本）或负样本（不是我的）；
    ④ **声纹档案库**：最多 3 个档案（如"会议室麦克风"/"办公室笔记本"），固定存盘，
       开会选一个当模板（要求），换设备/换场地不用重录。

约束（ADR-0018 §18.3）：注册样本必须用**会中发声状态**录，别念稿。
"""
import json
import os
import time
import uuid
from pathlib import Path

import numpy as np

SR = 16000
DEFAULT_THRESHOLD = 0.45   # 3s 以上的判定阈值（保留旧字段，UI 仍显示）

# 段长自适应阈值：(最短满足时长, 判"我"的阈值 hi, 判"非我"的阈值 lo)
#   sim >= hi → 我；sim < lo → 环境声；lo <= sim < hi → 待确认（不硬判）
THRESHOLD_CURVE = [
    (3.0, 0.55, 0.32),
    (2.0, 0.38, 0.22),
    (1.2, 0.26, 0.16),
    (0.8, 0.18, 0.12),
    (0.0, 0.15, 0.11),
]
MIN_DECIDE_DUR = 1.5        # 短于此长度的片段不足以判身份 → 待确认
# 2026-12-20 实测（同一段已知说话人的音频切成不同长度，两窗互比）：
#   1.0s → 0.440   1.5s → 0.567   2.0s → 0.663   3.0s → 0.781   5.0s → 0.897
# 段长掉到 1–2 秒时 embedding 里装的主要是语调而不是音色，判身份在原理上就不可靠。
# 原值 0.6 秒太短：0.6–1.5s 的段（约占 5.6%）会被硬判身份，而它们的相似度接近噪声。
MAX_ME_REFS = 16            # 我的参考向量上限（单个档案）
MAX_OTHER_REFS = 8          # 负样本（人工纠正过的"不是我"）上限
MAX_PROFILES = 3            # 声纹档案上限（定）
MIN_ENROLL_CHUNK = 1.5      # 短于 1.5s 的片段天生不稳，不进模板
CONSISTENCY_SIM = 0.55      # 注册片段之间的一致度门槛（同一个人不同句子）

# 注册提示词：覆盖不同"说话状态"（句数不重要，状态覆盖才重要）
ENROLL_PROMPTS = [
    "这个方案我们内部已经讨论过几轮了，主要的风险在交付节奏上。",
    "如果需要压到四周交付，前提是需求范围在项目启动前冻结。",
    "报价这块，那个数那版是不含运维的，运维另算。",
    "我觉得可以先确认口径，再往下谈具体的排期。",
    "你说的这个数字我回去核对一下，明天给你准确回复。",
    "等一下，这个我先确认一下：你要的是按周交付，还是按里程碑验收？",
    "慢点说，我分三步讲：第一，先看数据；第二，再看代码；第三，最后才动配置。",
    "这个结论我不能替项目组决策，但我可以把两个方案的代价列出来给你选。",
]
CUSTOM_PROMPT_HINT = "也可以自己写一句你常说的话（会同时记入你的提示词表，用于后续识别）。"

# 归属三态
ME = "me"
UNSURE = "unsure"
OTHER = "other"


def thresholds(dur: float):
    """按段长取 (hi, lo)。"""
    for min_dur, hi, lo in THRESHOLD_CURVE:
        if dur >= min_dur:
            return hi, lo
    return THRESHOLD_CURVE[-1][1], THRESHOLD_CURVE[-1][2]


def default_store_dir(write=False):
    """声纹档案默认存放位置（本机固定存盘，旧目录自动兼容）。"""
    from .paths import data_path
    return data_path("voiceprints", write=write)


def default_cache_dir():
    from .paths import data_path
    return str(data_path("models/cache"))


def load_campplus(model_id="iic/speech_campplus_sv_zh_en_16k-common_advanced", cache=None):
    """加载 CAM++ 声纹模型，返回一个 forward(wav_np) -> [N,192] 的对象。

    modelscope 1.40.3 **删掉了** speaker_verification_pipeline（Registry 里没有该 task），
    `pipeline(task=Tasks.speaker_verification)` 会 KeyError ⇒ 直接实例化模型类。
    """
    os.environ.setdefault("MODELSCOPE_CACHE", cache or default_cache_dir())
    try:                                   # ① 老版本 modelscope：官方 pipeline
        from modelscope.pipelines import pipeline
        from modelscope.utils.constant import Tasks
        pipe = pipeline(task=Tasks.speaker_verification, model=model_id)
        return pipe.model
    except Exception:
        pass
    from modelscope.hub.snapshot_download import snapshot_download   # ② 直接用模型类
    from modelscope.models.audio.sv.DTDNN import SpeakerVerificationCAMPPlus
    d = snapshot_download(model_id, cache_dir=cache)
    return SpeakerVerificationCAMPPlus(
        model_dir=d,
        model_config={"fbank_dim": 80, "emb_size": 192},
        pretrained_model="campplus_cn_en_common.pt",
        device="cpu",
    )


class Voiceprint:
    MAX_PROFILES = MAX_PROFILES

    def __init__(self, model_id="iic/speech_campplus_sv_zh_en_16k-common_advanced",
                 cache=None, store_dir=None):
        self.custom_prompts = []
        self.model = load_campplus(model_id, cache)
        self.threshold = DEFAULT_THRESHOLD
        self.store_dir = Path(store_dir) if store_dir else default_store_dir()
        self._explicit_dir = bool(store_dir)   # 显式指定过目录 → 不被兼容层改写
        self.profiles = []          # [{id,name,created,refs:[np.ndarray]}]
        self.active_id = None
        self.other_refs = []        # 负样本（人工纠正过的"不是我"）—— 全局，不分档案
        self.enroll_chunks = []
        self.enrolling = False
        self.enroll_profile = None
        self.enroll_append = True
        self.last_sim = None
        self.stats = {"me": 0, "unsure": 0, "other": 0, "fixed": 0}
        self.load_profiles()

    # ---------- 档案库（持久化） ----------
    @property
    def _store_file(self):
        return self.store_dir / "profiles.json"

    def load_profiles(self):
        self.profiles = []
        self.active_id = None
        try:
            raw = json.loads(self._store_file.read_text(encoding="utf-8"))
        except Exception:
            return
        for p in raw.get("profiles", []):
            try:
                refs = [np.asarray(r, dtype=np.float32) for r in p.get("refs", [])]
                refs = [r for r in refs if r.ndim == 1 and r.size > 0]
            except Exception:
                refs = []
            self.profiles.append({
                "id": p.get("id") or uuid.uuid4().hex[:8],
                "name": p.get("name") or "未命名",
                "created": p.get("created") or time.strftime("%Y-%m-%d %H:%M"),
                "refs": refs,
                "quality": p.get("quality", {}),
            })
        act = raw.get("active_id")
        if act and any(p["id"] == act for p in self.profiles):
            self.active_id = act
        elif self.profiles:
            self.active_id = self.profiles[0]["id"]

    def save_profiles(self):
        try:
            if not self._explicit_dir:
                self.store_dir = default_store_dir(write=True)   # 首次写入时触发目录迁移
            self.store_dir.mkdir(parents=True, exist_ok=True)
            data = {
                "active_id": self.active_id,
                "profiles": [{
                    "id": p["id"], "name": p["name"], "created": p["created"],
                    "quality": p.get("quality", {}),
                    "refs": [np.asarray(r, dtype=np.float32).tolist() for r in p["refs"]],
                } for p in self.profiles],
            }
            self._store_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def list_profiles(self):
        return [{"id": p["id"], "name": p["name"], "created": p["created"],
                 "refs": len(p["refs"]), "active": p["id"] == self.active_id,
                 "quality": p.get("quality", {})}
                for p in self.profiles]

    def create_profile(self, name):
        if len(self.profiles) >= MAX_PROFILES:
            return None
        p = {"id": uuid.uuid4().hex[:8], "name": (name or "新声纹").strip()[:20],
             "created": time.strftime("%Y-%m-%d %H:%M"), "refs": []}
        self.profiles.append(p)
        self.save_profiles()
        return p["id"]

    def delete_profile(self, pid):
        before = len(self.profiles)
        self.profiles = [p for p in self.profiles if p["id"] != pid]
        if len(self.profiles) == before:
            return False
        if self.active_id == pid:
            self.active_id = self.profiles[0]["id"] if self.profiles else None
        self.save_profiles()
        return True

    def rename_profile(self, pid, name):
        for p in self.profiles:
            if p["id"] == pid:
                p["name"] = (name or p["name"]).strip()[:20]
                self.save_profiles()
                return True
        return False

    def select_profile(self, pid):
        if any(p["id"] == pid for p in self.profiles):
            self.active_id = pid
            self.save_profiles()
            return True
        return False

    def get_profile(self, pid):
        for p in self.profiles:
            if p["id"] == pid:
                return p
        return None

    # ---------- embedding ----------
    def embed(self, audio: np.ndarray):
        import torch
        a = np.asarray(audio, dtype=np.float32)
        if a.ndim > 1:
            a = a.mean(axis=1)
        if len(a) < SR // 2:
            return None
        with torch.no_grad():
            v = self.model(a)[0].numpy()
        n = np.linalg.norm(v)
        return v / n if n > 0 else None

    # ---------- 当前模板（所选档案的参考向量） ----------
    @property
    def me_refs(self):
        p = self.get_profile(self.active_id) if self.active_id else None
        return p["refs"] if p else []

    @me_refs.setter
    def me_refs(self, refs):
        p = self.get_profile(self.active_id) if self.active_id else None
        if p is not None:
            p["refs"] = refs
            self.save_profiles()

    @property
    def template(self):
        refs = self.me_refs
        if not refs:
            return None
        t = np.mean(refs, axis=0)
        n = np.linalg.norm(t)
        return t / n if n > 0 else None

    # ---------- 注册 ----------
    def enroll_start(self, profile_id=None, append=True):
        """开始录音。profile_id=None → 用当前所选档案；append=True → 追加进已有档案。"""
        self.enroll_chunks = []
        self.enrolling = True
        self.enroll_append = append
        if profile_id:
            self.enroll_profile = profile_id
            self.active_id = profile_id
        else:
            self.enroll_profile = self.active_id
        if self.enroll_profile is None:
            pid = self.create_profile("我的声纹")
            self.enroll_profile = pid
            self.active_id = pid
            self.enroll_append = False
        self.save_profiles()

    def enroll_feed(self, audio: np.ndarray, dur_needed: float):
        if not self.enrolling:
            return None
        self.enroll_chunks.append(np.asarray(audio, dtype=np.float32))
        total = sum(len(c) for c in self.enroll_chunks) / SR
        if total >= dur_needed:
            return self.enroll_finish()
        return None

    @staticmethod
    def _consistent_subset(embs):
        """挑出"互相像"的一簇片段（最大一致子集），其余判为录进了背景/他人。

        动机（实测）：在使用者那场真实录音里，用 6 段建模板后，
        "我"的测试段相似度 0.641、"对方"的 0.610 —— 模板被对方的声音污染了。
        ⇒ 注册时必须自检：只保留彼此一致的片段。
        返回 (保留的片段, 质量信息)。
        """
        n = len(embs)
        if n == 0:
            return [], {"kept": 0, "total": 0, "mean_sim": 0.0, "verdict": "bad"}
        sim = np.eye(n)
        for i in range(n):
            for j in range(i + 1, n):
                v = float(np.dot(embs[i], embs[j]))
                sim[i, j] = sim[j, i] = v
        # 贪心最大一致簇：从平均相似度最高的片段起，吸收与簇内均值相似度 ≥ 门槛的片段
        order = sorted(range(n), key=lambda i: -sim[i].sum())
        cluster = [order[0]]
        for i in order[1:]:
            if all(sim[i, j] >= CONSISTENCY_SIM for j in cluster):
                cluster.append(i)
        cluster.sort()
        kept = [embs[i] for i in cluster]
        vals = [sim[i, j] for a, i in enumerate(cluster) for j in cluster[a + 1:]]
        mean_sim = float(np.mean(vals)) if vals else 1.0
        quality = {
            "kept": len(kept), "total": n, "mean_sim": round(mean_sim, 3),
            "verdict": ("good" if (len(kept) >= 2 and mean_sim >= 0.60)
                        else ("warn" if len(kept) >= 2 else "bad")),
        }
        return kept, quality

    def enroll_finish(self):
        if not self.enroll_chunks:
            self.enrolling = False
            return None
        pairs = [(c, self.embed(c)) for c in self.enroll_chunks]
        pairs = [(c, e) for c, e in pairs if e is not None]
        self.enrolling = False
        self.enroll_chunks = []
        if not pairs:
            return None
        long_pairs = [(c, e) for c, e in pairs if len(c) / SR >= MIN_ENROLL_CHUNK]
        if not long_pairs:
            long_pairs = pairs
        new = [e for _, e in long_pairs]
        # 一致性自检：只留"互相像"的一簇，录进背景/他人声音的片段自动剔除
        new, quality = self._consistent_subset(new)
        p = self.get_profile(self.enroll_profile)
        if p is None:
            return None
        existing = p["refs"]
        if self.enroll_append and existing:
            for e in new:                      # 与已有参考太像的跳过，避免重复句灌满
                if max(float(np.dot(e, r)) for r in existing) > 0.92:
                    continue
                existing.append(e)
        else:
            existing = new
        p["refs"] = existing[-MAX_ME_REFS:]
        p["quality"] = quality
        self.active_id = p["id"]
        self.save_profiles()
        return self.template

    # ---------- 判定 ----------
    def similarity(self, audio: np.ndarray):
        """兼容旧接口：返回 (是不是我, 相似度)。三态请用 judge()。"""
        state, sim = self.judge(audio)
        return state == ME, sim

    def judge(self, audio: np.ndarray):
        """返回 (状态, 相似度)；状态 ∈ {me, unsure, other}。"""
        refs = self.me_refs
        if not refs:
            return ME, None                    # 未选/未录 → 不做过滤
        v = self.embed(audio)
        if v is None:
            return UNSURE, None
        s_me = float(np.max([np.dot(v, r) for r in refs]))
        s_other = None
        if self.other_refs:
            s_other = float(np.max([np.dot(v, r) for r in self.other_refs]))
        self.last_sim = s_me
        dur = len(audio) / SR
        hi, lo = thresholds(dur)
        if s_other is not None and s_other > s_me + 0.03:
            self.stats["other"] += 1
            return OTHER, s_me
        if dur < MIN_DECIDE_DUR:
            self.stats["unsure"] += 1
            return UNSURE, s_me
        if s_me >= hi:
            self.stats["me"] += 1
            if dur >= 2.5 and len(refs) < MAX_ME_REFS:
                refs.append(v)                 # 高置信度长句回灌，适应会中状态
            return ME, s_me
        if s_me < lo:
            self.stats["other"] += 1
            return OTHER, s_me
        self.stats["unsure"] += 1
        return UNSURE, s_me

    def add_ref_center(self, center, label: str):
        """把一个**簇中心**（已归一化的 192 维向量）加进模板或负样本。

        比逐句 add_ref 更稳：簇中心是几十上百段的平均，音色特征干净得多。
        用于"人工点一次修一个人"后的回灌（见 session.label_cluster）。
        """
        if center is None:
            return False
        v = np.asarray(center, dtype=np.float32)
        n = float(np.linalg.norm(v))
        if n <= 0:
            return False
        v = v / n
        if label == "me":
            p = self.get_profile(self.active_id)
            if p is None:
                pid = self.create_profile("我的声纹")
                p = self.get_profile(pid)
            if p is not None:
                if max([float(np.dot(v, r)) for r in p["refs"]] or [0.0]) > 0.95:
                    return False
                p["refs"].append(v)
                p["refs"] = p["refs"][-MAX_ME_REFS:]
                self.save_profiles()
        else:
            if max([float(np.dot(v, r)) for r in self.other_refs] or [0.0]) > 0.95:
                return False
            self.other_refs.append(v)
            if len(self.other_refs) > MAX_OTHER_REFS:
                self.other_refs = self.other_refs[-MAX_OTHER_REFS:]
        self.stats["fixed"] += 1
        return True

    # ---------- 人工纠正 ----------
    def add_ref(self, audio: np.ndarray, label: str):
        """人工纠正归属：label='me' → 加进当前档案；'other' → 加进负样本。"""
        v = self.embed(audio)
        if v is None:
            return False
        if label == "me":
            p = self.get_profile(self.active_id)
            if p is None:
                pid = self.create_profile("我的声纹")
                p = self.get_profile(pid)
            if p is not None:
                p["refs"].append(v)
                p["refs"] = p["refs"][-MAX_ME_REFS:]
                self.save_profiles()
        else:
            self.other_refs.append(v)
            if len(self.other_refs) > MAX_OTHER_REFS:
                self.other_refs = self.other_refs[-MAX_OTHER_REFS:]
        self.stats["fixed"] += 1
        return True

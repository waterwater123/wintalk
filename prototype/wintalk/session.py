"""会话状态机 + 话轮 → 卡片。

生命周期（可反复启停；停止即真停）：
    服务常驻，会话可反复开：
      idle ──开始──> running ──停止──> stopped ──开始──> running …
    预检模式：preflight（只测声音，不出卡、不写正式纪要）

失败可见性（ADR-0020 §20.5）：麦克风/采集/云端失败都必须明确报错，不静默降级。
"""
import difflib
import queue
import re
import threading
import time
import uuid

from . import llm
from .metrics import Metrics
from .attribution import Attributor, ME, OTHER, UNKNOWN
from .speaker import Clusterer
from .cues import question_cues
from .voiceprint import Voiceprint, ENROLL_PROMPTS, CUSTOM_PROMPT_HINT

MIN_LEN_FOR_CARD = 4
SKIP_PREFIX = ("转写", "谢谢", "再见")

# obvious-T3 本地预过滤（structure_hint 实测：≤8 字短句多为附和）。
# 续讲/转折词开头的短句是问题的下半句（"还有分页这块"），不许跳过。
# 强切段（max_speech 硬切、话没说完）缓出卡：等续讲进来一起答，防"半问卡"跨域瞎猜。
# 等待期内新话轮到达 → 代际取消直接作废（不烧 token）；超时没人接 → 照常出卡。
# 6s > max_speech(5s)：连续长问的每个强切半段都会被下一段取代，
# 直到静音收段（话轮结束）才出整问卡——半问单独判档容易误判 T3 丢卡。
FORCED_CUT_WAIT = 6.0
LOCAL_T3_MAXLEN = 8
_LOCAL_T3_KEEP = ("还有", "另外", "但是", "不过", "所以", "如果", "而且", "并且",
                  "以及", "对了", "补充", "那", "然后", "因为")


def _norm_text(t):
    return re.sub(r"[\s，。？！、；：,.!?;:]+", "", (t or "").lower())


def _is_echo(mic_text, recent_sys, now, window=6.0):
    """麦克风这句是不是系统音的回声（外放/混合会议时同一句话两路都收到）。
    近 window 秒内的系统音文本，归一化后互相包含或相似率≥0.55 → 判回声，不重复出卡。
    混合场景（同屋有人 + 线上有人）靠它去重，而不是靠模式抑制。"""
    a = _norm_text(mic_text)
    if len(a) < 4:
        return False
    for t, s in recent_sys:
        if now - t > window:
            continue
        b = _norm_text(s)
        if len(b) < 4:
            continue
        if a in b or b in a:
            return True
        if difflib.SequenceMatcher(None, a, b).ratio() >= 0.55:
            return True
    return False


def _local_t3(text, ctx):
    """≤8 字、无疑问线索、无续讲词、上一轮不是我在问 → 本地判 T3，省一次 LLM 往返。"""
    t = (text or "").strip()
    if not (MIN_LEN_FOR_CARD <= len(t) <= LOCAL_T3_MAXLEN):
        return False
    if question_cues(t):
        return False
    if any(k in t for k in _LOCAL_T3_KEEP):
        return False
    if ((ctx or [""])[-1]).startswith("我"):
        return False
    return True

# 「口头更正」识别：我说"你刚才的问题是不是 X" → 用 X 重新出卡（要求）
CORRECTION_PATS = [
    # 你(刚才)问/说/提(的)(那个)(问题)(是不是|是|对不对|对吧)X
    re.compile(r"(?:你|您)(?:刚才|刚刚|方才|前面|先前|上次)?(?:问|说|提|讲)的?"
               r"(?:那个|这个|此)?(?:问题)?\s*"
               r"(?:是不是|是|对不对|对吧|有没有|等于)\s*(.{2,80})"),
    # 你(刚才)的(问题|意思)(是不是|是|就是|应该是)X
    re.compile(r"(?:你|您)(?:刚才|刚刚|方才|前面|先前|上次)?的?"
               r"(?:问题|意思|说法)(?:应该)?\s*"
               r"(?:是不是|是|就是|应该是)\s*(.{2,80})"),
]
CORRECTION_VAGUE = ("不是这个意思", "你理解错了", "答非所问", "不对")
_TAIL_JUNK = re.compile(r"[的地了吧呢啊呀嘛哦喔嗯。？！?!，,、；;：:\s]+$")
_TAIL_PAT = re.compile(r"(对不对|对吧|是不是|是吗|吗|对|是)$")


def _clean_correction(c: str) -> str:
    c = _TAIL_JUNK.sub("", (c or "").strip())
    c = _TAIL_PAT.sub("", c).strip()
    return c


def detect_correction(text):
    """返回 (更正内容, 是否明确)。内容为空表示"你听错了"但没说正确内容。"""
    t = (text or "").strip()
    for pat in CORRECTION_PATS:
        m = pat.search(t)
        if m:
            c = _clean_correction(m.group(1))
            c = re.sub(r"^(就是|其实)", "", c).strip()
            if len(c) >= 2:
                return c, True
    for kw in CORRECTION_VAGUE:
        if kw in t:
            return "", False
    return None, None

# 麦克风轨归属三态 → 显示名（ADR-0026 §26.2）
SPEAKER = {"me": "我", "unsure": "我（待确认）", "other": "环境声"}


class Session:
    def __init__(self, hub, api_key, out_dir, enable_llm=True, voiceprint=None,
                 gate_mode="off"):
        self.hub = hub
        self.api_key = api_key
        self.enable_llm = enable_llm and bool(api_key)
        # off=不启用；shadow=只记录不拦截（采集对照数据用）；on=真正跳过整卡生成
        self.gate_mode = gate_mode
        self.vp = voiceprint
        self.out_dir = out_dir
        self.lock = threading.RLock()

        self.state = "idle"
        self.preflight = False
        self.active = False
        self.utt_id = 0
        self.card_id = 0
        self.gated_uids = set()   # 被门控判 T3 跳过的句子，用于统计人工救回
        self._active_card = None  # 在途卡（代际取消用）
        self.card_gen = 0
        self.history = []
        self.lines = []
        self.llm_q = queue.Queue()
        self.worker = None
        self.metrics = None
        self.sid = None
        self.levels = {"sys": 0.0, "mic": 0.0}
        self.minimal = False        # 最小形态（右栏收窄）
        # 采集钩子（由 cli 注入）：开会时拉起采集，停止时收回
        self.on_capture_toggle = None
        self.on_capture_stop = None
        self.enroll_seconds = 0.0
        self._enroll_gen = 0      # 声纹录音看门狗代际（防旧看门狗误杀新录音）
        self.session_seq = 0
        self.terms = None          # 术语表（热词）
        self.prep = None           # 会前准备（主题/材料/Obsidian）
        self.recorder = None       # 录音留存（只保留最近一次）
        self.on_record_start = None
        self.on_record_stop = None
        self.segments = {}         # uid → 该话轮音频（人工纠正归属时回灌用）
        self.seg_order = []
        self.last_card = None      # 上一张卡（"同一个问题"的合并判定用）
        self.card_for = {}         # uid → 已出卡的卡片 id
        # 单麦模式（声音不经过这台 Mac）：非我的片段聚类成 对方 A/B/C
        self.mode = "dual"         # dual=双轨（默认）/ single=单麦
        self.clusterer = Clusterer()
        # 簇级归属（2026-12-21）：麦克风轨的每一段都按音色聚成"说话人簇"，
        # 再拿**簇中心**比我的模板 ⇒ 同一簇里所有句标签一致。
        # 旧做法是逐句比阈值，短句相似度天然低（1s 同一人只有 0.238），
        # 判不准就落进 unsure，而 unsure 显示成「我」⇒ 实测 363 段里 258 段
        # 被标成"我"，而屋里其实坐着 4 个人。详见 attribution.py。
        self.attributor = Attributor()
        self.utt_cid = {}          # uid → 簇 id
        self._me_refs_snapshot = 0
        self.known = None          # 已命名的声音档案（KnownVoices）
        self._enroll_other = None  # 主动录"常用的人"的临时状态
        self.last_other_card = 0.0 # 单麦自动出卡的节流
        self.cluster_card = {}     # 簇 id → (card_id, ts)：同一人连续几段合成一张卡
        # 模式漏切检测（选甲：只提示，不自动切）
        self.last_sys_voice = 0.0  # 系统音轨最后一次有语音
        self.other_recent = []     # 最近 60 秒内"非我"语音的时间戳
        self.last_mode_hint = 0.0
        self.utt_cluster = {}      # uid → 簇标签
        self.pending_other = []    # 麦克风轨里"疑似对方（未出卡）"的话轮
        self.infer_times = []      # 隐式推断的节流时间戳
        self._line_uids = {}       # uid → lines 下标（纠正归属时同步纪要）
        self._alert_seen = {}      # code → {t, count}：同类告警去重（别刷屏）
        self._suggest_seen = {}    # (kind, cid) → ts：命名建议的节流
        self._last_suggest_ts = 0.0  # 全局命名建议冷却
        self._suggest_emitted = 0    # 本场已发命名建议次数
        self._cluster_identity = {}   # cid → (identity, label)：标签变化时回改旧句
        # 识别条件诊断（为什么字会认不准）：系统音轨有没有对方 + 麦克风轨串进多少别人
        self.diag = {"sys_voice": 0.0, "mic_me": 0.0, "mic_other": 0.0,
                     "mic_total": 0.0, "clusters": 0}
        self._sys_voice_s = 0.0
        self._recent_sys = []
        self._diag_published = 0.0

    # ---------- 状态 ----------
    def _set_state(self, s, **extra):
        self.state = s
        ev = {"type": "status", "state": s}
        ev.update(extra)
        self.hub.publish(ev)

    # 同类告警去重：30 秒内同一条只提示一次，并显示"已合并 N 次"
    ALERT_DEDUP_WINDOW = 30.0

    def alert(self, level, code, text):
        self.metrics.alert(level, code, text) if self.metrics else None
        now = time.time()
        prev = self._alert_seen.get(code)
        if prev and now - prev["t"] < self.ALERT_DEDUP_WINDOW:
            prev["count"] += 1
            prev["t"] = now
            # 只更新已显示的那条，不再新弹一条
            self.hub.publish({"type": "alert_update", "code": code,
                              "count": prev["count"], "text": text})
            return
        self._alert_seen[code] = {"t": now, "count": 1}
        self.hub.publish({"type": "alert", "level": level, "code": code, "text": text,
                          "count": 1})

    SYS_SILENT_HINT_AFTER = 60.0    # 系统音轨静默多久后提示
    HINT_COOLDOWN = 300.0           # 同一条提示至少隔 5 分钟再提

    def _maybe_hint_single_mic(self, now):
        """双轨模式下：麦克风听到有人说话，但系统音轨长时间全空
        ⇒ 对方声音很可能不在这台 Mac 上（手机外放），提示切单麦。**只提示，不自动切**。"""
        if self.mode != "dual" or not self.active:
            return False
        if now - self.last_sys_voice < self.SYS_SILENT_HINT_AFTER:
            return False
        if now - self.last_mode_hint < self.HINT_COOLDOWN:
            return False
        if len(self.other_recent) < 2:      # 单次咳嗽/键盘声不算
            return False
        self.last_mode_hint = now
        self.hub.publish({
            "type": "alert", "level": "warn", "code": "maybe_single_mic",
            "text": "麦克风连续听到有人说话，但系统音轨已经 %.0f 秒没声音——"
                    "对方可能是用手机外放开会。这种情况出卡需要切到「单麦」模式。"
                    "（也可能对方只是安静了一会儿）" % (now - self.last_sys_voice),
            "action": {"kind": "mode", "value": "single", "label": "切到单麦"}})
        return True

    def calibration(self):
        """校准度：越用越准的可见指标（："如果会议时间长可以持续校准"）。"""
        refs = len(self.vp.me_refs) if self.vp else 0
        neg = len(self.vp.other_refs) if self.vp else 0
        cl = self.clusterer.snapshot() if self.clusterer else []
        return {"my_refs": refs, "neg_refs": neg,
                "clusters": len(cl),
                "other_seconds": round(sum(c["seconds"] for c in cl), 1),
                "utterances": len(self.history)}

    def set_mode(self, mode: str):
        mode = "single" if mode == "single" else "dual"
        self.mode = mode
        self.clusterer.reset()
        self.last_other_card = 0.0
        self.hub.publish({"type": "mode", "mode": self.mode,
                          "clusters": self.clusterer.snapshot()})
        return self.mode

    def set_minimal(self, on: bool):
        self.minimal = bool(on)
        self.hub.publish({"type": "minimal", "on": self.minimal})

    def set_level(self, src, rms):
        self.levels[src] = rms
        self.hub.publish({"type": "level", "src": src, "rms": round(rms, 5),
                          "db": (round(20 * (rms ** 0.4342944819), 1) if rms > 0 else -99)})

    # ---------- 会话生命周期 ----------
    def start(self):
        """开一场新会话。已结束 → 可再次开始。"""
        with self.lock:
            if self.state in ("running", "starting"):
                return False
            if self.active:
                self._finish_locked()
            self.session_seq += 1
            self.sid = (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4])
            self.metrics = Metrics(self.out_dir, self.sid)
            self.utt_id = 0
            self.card_id = 0
            self.clusterer.reset()
            self._suggest_seen = {}
            self._last_suggest_ts = 0.0
            self._suggest_emitted = 0
            self.card_for = {}
            self.utt_cluster = {}
            self.cluster_card = {}
            self.last_sys_voice = time.time()
            self.other_recent = []
            self.last_mode_hint = 0.0
            self.history = []
            self.lines = []
            self.diag = {"sys_voice": 0.0, "mic_me": 0.0, "mic_other": 0.0,
                         "mic_total": 0.0, "clusters": 0}
            self._sys_voice_s = 0.0
            self._recent_sys = []
            self.llm_q = queue.Queue()
            self.active = True
            self.preflight = False
            self.worker = threading.Thread(target=self._llm_worker, daemon=True)
            self.worker.start()
            sid = self.sid
        if self.on_record_start:
            try:
                self.on_record_start(sid)
            except Exception as e:
                self.alert("error", "record_start_failed", f"录音启动失败：{e}")
        if self.on_capture_toggle:
            try:
                self.on_capture_toggle()
            except Exception as e:
                self.alert("error", "capture_start_failed", f"采集启动失败：{e}")
        self._set_state("running", sid=sid)
        try:
            cm = getattr(self, "comms", None); pr = self.prep
            if cm and pr and pr.comm_id:
                cm.mark_status(pr.comm_id, "running")
        except Exception:
            pass
        self.hub.publish({"type": "session_start", "sid": sid})
        return True

    def stop(self):
        """停止要"立刻"：先释放麦克风、置 stopping，/stop 立即返回；
        纪要 LLM、worker 收尾、录音落盘这些重活放后台，完成后经 stopped 事件推给界面。
        （旧实现把 make_summary+join(10s)+落盘全压在 /stop 里，按钮要等好几秒。）"""
        with self.lock:
            if not self.active:
                return False
            self.active = False
            if self._active_card is not None:
                self._active_card["cancel"].set()
            self.llm_q.put(None)
            worker = self.worker
            self.worker = None
            # 捕获快照，避免快速重开时与后台收尾相互踩
            metrics, history, lines = self.metrics, list(self.history), list(self.lines)
            sid, rec = self.sid, self.recorder
        self._set_state("stopping")
        if self.on_capture_stop:
            try:
                self.on_capture_stop()
            except Exception:
                pass
        threading.Thread(target=self._finish_bg,
                         args=(worker, metrics, history, lines, sid, rec), daemon=True).start()
        return True

    def setup_status(self, models_dir, capture_path):
        """设置状态总览：每项 ok/optional/detail，供界面一眼看清哪些配好了。"""
        from pathlib import Path
        m = Path(models_dir)
        sv = m / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
        pf = m / "sherpa-onnx-streaming-paraformer-bilingual-zh-en"
        # 网页采集版用 SenseVoice 终稿识别；流式 paraformer 或 SenseVoice 任一在即算 ASR 就绪
        asr_ok = (m / "silero_vad_v5.onnx").exists() and (
            (pf / "encoder.int8.onnx").exists() or (sv / "model.int8.onnx").exists())
        sv_ok = (sv / "model.int8.onnx").exists()
        cap_ok = Path(capture_path).exists()
        refs = len(self.vp.me_refs) if self.vp else 0
        known = self.known.list() if self.known else []
        prep = self.prep
        terms = self.terms.list() if self.terms else []
        vault_docs = len(prep.vault_docs) if prep else 0
        vault = prep.vault if prep else ""
        topic = prep.topic if prep else ""
        return [
            {"label": "ASR 模型", "ok": asr_ok, "detail": "已就绪" if asr_ok else "缺失，运行 install.sh"},
            {"label": "SenseVoice 终稿", "ok": sv_ok, "optional": True,
             "detail": "已就绪" if sv_ok else "未装（可选，提升术语还原）"},
            {"label": "采集助手", "ok": cap_ok, "detail": "已就绪" if cap_ok else "缺失，运行 install.sh"},
            {"label": "答案模型 Key", "ok": bool(self.api_key),
             "detail": "已配置" if self.api_key else "未配置（prototype/keys.env）"},
            {"label": "我的声纹", "ok": refs > 0, "detail": f"已录 {refs} 段" if refs else "未录（「声纹」面板录制）"},
            {"label": "常用的人", "ok": len(known) > 0, "optional": True,
             "detail": f"{len(known)} 个" if known else "未录（可选）"},
            {"label": "知识库", "ok": vault_docs > 0, "optional": True,
             "detail": f"已索引 {vault_docs} 篇" if vault_docs else ("已选未索引" if vault else "未设置（可选）")},
            {"label": "术语表", "ok": len(terms) > 0, "detail": f"{len(terms)} 条" if terms else "空"},
            {"label": "会前主题", "ok": bool(topic), "optional": True, "detail": "已设" if topic else "未设（可选）"},
        ]

    def generate_summary(self):
        """按需生成纪要（与停止解耦）。返回 {minutes,todos,pending}；无内容/失败给空。"""
        if not (self.enable_llm and self.lines):
            return {"minutes": [], "todos": [], "pending": []}
        try:
            return llm.make_summary(self.lines, self.api_key)
        except Exception as e:
            self.alert("error", "summary_failed", f"纪要生成失败：{e}")
            return {"minutes": [], "todos": [], "pending": []}

    def _finish_bg(self, worker, metrics, history, lines, sid, rec):
        if worker:
            worker.join(timeout=10)
        # 停止只停止：不在这里调纪要 LLM。纪要由 /summary 按需生成（停止≠纪要）。
        summary = None
        stats = metrics.finish({"summary": summary, "utterances": len(history)}) if metrics else None
        rec_path = None
        if self.on_record_stop:
            try:
                meta = self.on_record_stop(transcript=history,
                                           cards=(metrics.cards if metrics else []),
                                           stats=stats)
                if meta and rec:
                    rec_path = str(rec.dir)
            except Exception as e:
                self.alert("error", "record_stop_failed", f"录音保存失败：{e}")
        # 长期记忆：会后蒸馏摘要写入 Obsidian 专用文件夹（仅当选了排期沟通+设了vault）
        try:
            cm = getattr(self, "comms", None); pr = self.prep
            if cm and pr and pr.comm_id and pr.vault and self.enable_llm and lines:
                summ = llm.make_summary(lines, self.api_key)
                comm = cm.get(pr.comm_id)
                if comm:
                    cm.write_memory(pr.vault, comm, {
                        "decisions": summ.get("minutes", []),
                        "open_items": (summ.get("pending", []) or []) + (summ.get("todos", []) or []),
                        "owners": [], "counterpart_stance": ""})
                    self.hub.publish({"type": "memory_saved", "thread": comm.get("thread_id")})
        except Exception as e:
            self.alert("warn", "memory_save_failed", f"记忆保存失败：{e}")
        # 会议结束：把本场排期标记为已完成（留在线程历史里，不删）
        try:
            cm = getattr(self, "comms", None); pr = self.prep
            if cm and pr and pr.comm_id:
                cm.mark_status(pr.comm_id, "done")
        except Exception:
            pass
        self.hub.publish({"type": "stopped", "summary": summary, "stats": stats,
                          "recording": rec_path})
        self._set_state("stopped")

    def _finish_locked(self):
        """结束当前会话：落盘 summary + metrics，服务继续存活。"""
        with self.lock:
            if not self.active:
                return
            self.active = False
            if self._active_card is not None:
                self._active_card["cancel"].set()   # 散会：在途卡立即作废
            sid = self.sid
            summary = None
            if self.enable_llm and self.lines:
                try:
                    summary = llm.make_summary(self.lines, self.api_key)
                except Exception as e:
                    self.alert("error", "summary_failed", f"会后总结生成失败：{e}")
            stats = self.metrics.finish({"summary": summary, "utterances": len(self.history)})
            self.llm_q.put(None)
            worker = self.worker
            self.worker = None
        # join 必须在锁外：worker 的收尾要拿 self.lock，锁内 join 会互相等到超时。
        if worker:
            worker.join(timeout=10)
        if self.on_capture_stop:
            try:
                self.on_capture_stop()
            except Exception:
                pass
        rec_path = None
        if self.on_record_stop:
            try:
                meta = self.on_record_stop(transcript=self.history,
                                           cards=(self.metrics.cards if self.metrics else []),
                                           stats=stats)
                if meta:
                    rec_path = str(self.recorder.dir) if self.recorder else None
            except Exception as e:
                self.alert("error", "record_stop_failed", f"录音保存失败：{e}")
        self.hub.publish({"type": "stopped", "summary": summary, "stats": stats,
                          "recording": rec_path})
        self._set_state("stopped")

    # ---------- 预检 ----------
    def start_preflight(self):
        self.preflight = True
        self.state = "preflight"
        self.diag = {"sys_voice": 0.0, "mic_me": 0.0, "mic_other": 0.0,
                     "mic_total": 0.0, "clusters": 0}
        self._sys_voice_s = 0.0
        self._recent_sys = []
        self._publish_diag()
        if self.on_capture_toggle:
            try:
                self.on_capture_toggle()
            except Exception as e:
                self.alert("error", "capture_start_failed", f"采集启动失败：{e}")
        self.hub.publish({"type": "status", "state": "preflight"})

    def end_preflight(self):
        self.preflight = False
        if not self.active and self.on_capture_stop:
            try:
                self.on_capture_stop()
            except Exception:
                pass
        if not self.active:
            self._set_state("idle")

    def enroll_prompts(self):
        base = list(ENROLL_PROMPTS)
        if self.vp is not None:
            base += list(self.vp.custom_prompts)
        return {"prompts": base, "hint": CUSTOM_PROMPT_HINT,
                "seconds": self.enroll_seconds or 15.0}

    def add_custom_prompt(self, text):
        text = (text or "").strip()
        if not text:
            return False
        if self.vp is not None:
            self.vp.custom_prompts.append(text)
        self.hub.publish({"type": "prompt_added", "text": text})
        return True

    def start_enroll(self, seconds=30.0, profile_id=None, name=None, append=True):
        """录声纹。profile_id=None → 录进当前档案；没有档案则新建一个（name）。"""
        if self.vp is None:
            self.alert("warn", "no_voiceprint", "声纹模型不可用，无法录制我的声音")
            return False
        self.enroll_seconds = seconds
        if profile_id is None and not self.vp.active_id:
            pid = self.vp.create_profile(name or "我的声纹")
            if pid is None:
                self.alert("warn", "too_many_profiles",
                          f"最多只能存 {self.vp.MAX_PROFILES} 个声纹，先删一个再录")
                return False
            self.vp.select_profile(pid)
            append = False
        self.vp.enroll_start(profile_id=profile_id or self.vp.active_id, append=append)
        self.hub.publish({"type": "enrolling", "seconds": seconds,
                          "profile": self._vp_profile_info(),
                          "append": bool(append)})
        self._enroll_gen += 1
        threading.Thread(target=self._enroll_watchdog,
                         args=(self._enroll_gen, float(seconds)), daemon=True).start()
        return True

    def _enroll_watchdog(self, gen, seconds):
        """没有麦克风音频时，别让“正在录音”假提示一直挂着。
        grace 内一段音频都没收到 → 取消并告知；有音频但迟迟录不满 → 兜底超时。"""
        time.sleep(8.0)
        vp = self.vp
        if gen != self._enroll_gen or vp is None or not vp.enrolling:
            return
        if not vp.enroll_chunks:
            vp.enrolling = False
            self.hub.publish({"type": "enroll_cancelled", "reason": "no_audio"})
            return
        time.sleep(max(seconds, 5.0) + 12.0)
        if gen == self._enroll_gen and vp is not None and vp.enrolling:
            vp.enrolling = False
            vp.enroll_chunks = []
            self.hub.publish({"type": "enroll_cancelled", "reason": "timeout"})

    def cancel_enroll(self):
        """用户手动取消录声纹。"""
        self._enroll_gen += 1
        if self.vp is not None:
            self.vp.enrolling = False
            self.vp.enroll_chunks = []
        self.hub.publish({"type": "enroll_cancelled", "reason": "user"})
        return True

    def _vp_profile_info(self):
        if self.vp is None:
            return None
        ps = self.vp.list_profiles()
        act = next((p for p in ps if p["active"]), None)
        return act

    # ---------- 声纹档案库（最多 3 个，开会选一个） ----------
    def list_profiles(self):
        if self.vp is None:
            return {"profiles": [], "max": 3, "active": None, "ready": False}
        return {"profiles": self.vp.list_profiles(), "max": self.vp.MAX_PROFILES,
                "active": self.vp.active_id, "ready": True}

    def new_profile(self, name):
        if self.vp is None:
            return None
        pid = self.vp.create_profile(name)
        if pid:
            self.vp.select_profile(pid)
            self.hub.publish({"type": "profile", "profiles": self.vp.list_profiles(),
                              "active": self.vp.active_id})
        return pid

    def select_profile(self, pid):
        if self.vp is None:
            return False
        ok = self.vp.select_profile(pid)
        self.hub.publish({"type": "profile", "profiles": self.vp.list_profiles(),
                          "active": self.vp.active_id})
        return ok

    def delete_profile(self, pid):
        if self.vp is None:
            return False
        ok = self.vp.delete_profile(pid)
        self.hub.publish({"type": "profile", "profiles": self.vp.list_profiles(),
                          "active": self.vp.active_id})
        return ok

    def rename_profile(self, pid, name):
        if self.vp is None:
            return False
        ok = self.vp.rename_profile(pid, name)
        self.hub.publish({"type": "profile", "profiles": self.vp.list_profiles(),
                          "active": self.vp.active_id})
        return ok

    # ---------- 簇级人工纠正（"点一次修一个人"） ----------
    def label_cluster(self, cid, is_me):
        """把某个说话人簇整体标成"我"或"对方"。

        为什么是"簇"不是"句"：
            屋里 4 个人共用一支麦时，逐句纠正要点几十次；点一次改整簇，
            这个人说的所有话立刻一起改对。判定不准时这是最快的兜底。

        纠正会**记住**（attributor 里的 override），不受后续聚类影响；
        同时把这个簇的中心回灌进声纹模板/负样本，让后面的判定也更准。
        """
        if not self.attributor.set_identity(cid, ME if is_me else OTHER):
            return False
        c = self.attributor.get(cid)
        if c is not None and self.vp is not None:
            # 回灌：判成"我"→ 加进模板；判成"对方"→ 加进负样本
            try:
                self.vp.add_ref_center(c.center, "me" if is_me else "other")
            except Exception:
                pass
        # 把这个簇里已经显示出来的每一句都改成新标签
        for uid in list(c.uids) if c is not None else []:
            label = self.attributor.label_of(cid)
            self.hub.publish({"type": "utterance_fix", "id": int(uid), "speaker": label})
            # 纪要正文里的说话人也要跟着改
            with self.lock:
                for h in self.history:
                    if h.get("uid") == uid:
                        h["speaker"] = label
                        break
        self.hub.publish({"type": "people", "people": self.people()})
        return True

    # ---------- 片段留存 & 人工纠正（问题1 的兜底） ----------
    def _keep_segment(self, uid, samples):
        """留存麦克风轨片段，人工点一下纠正归属时可回灌声纹模板。"""
        import numpy as np
        self.segments[uid] = np.asarray(samples, dtype=np.float32)
        self.seg_order.append(uid)
        while len(self.seg_order) > 60:          # 最多留 60 段（约 3 分钟）
            old = self.seg_order.pop(0)
            self.segments.pop(old, None)

    def fix_attribution(self, uid, is_me):
        """人工纠正某句麦克风话轮的归属：True=这是我，False=不是我。

        纠正结果回灌声纹（我的样本 → 模板；不是我的 → 负样本），后续判定更准。
        """
        samples = self.segments.get(int(uid))
        ok = False
        if samples is not None and self.vp is not None:
            ok = self.vp.add_ref(samples, "me" if is_me else "other")
        label = "我" if is_me else "环境声"
        # 同步修正纪要正文里的说话人
        with self.lock:
            for h in self.history:
                if h.get("uid") == int(uid):
                    h["speaker"] = label
            idx = self._line_uids.get(int(uid))
            if idx is not None and 0 <= idx < len(self.lines):
                body = self.lines[idx].split("：", 1)[-1]
                if label == "环境声":
                    self.lines.pop(idx)
                    self._line_uids = {k: (v - 1 if v > idx else v)
                                       for k, v in self._line_uids.items()}
                else:
                    self.lines[idx] = f"{label}：{body}"
        self.hub.publish({"type": "utterance_fix", "id": int(uid), "speaker": label,
                          "applied": bool(ok)})
        return ok

    # ---------- 单麦：非我片段的聚类归属 ----------
    OTHER_CARD_GAP = 6.0        # 单麦自动出卡的最小间隔（秒）
    CLUSTER_MERGE_WINDOW = 20.0 # 同一簇 20 秒内的连续片段合成一张卡

    def _cluster_emit(self, cid):
        """某个"对方"簇要不要出卡 + 合并到哪张卡。返回 (emit, merge_id)。"""
        now = time.time()
        if not (self.active and self.enable_llm):
            return False, None
        if now - self.last_other_card < self.OTHER_CARD_GAP:
            return False, None
        self.last_other_card = now
        prev = self.cluster_card.get(cid)
        merge_id = None
        if prev and now - prev[1] < self.CLUSTER_MERGE_WINDOW:
            merge_id = prev[0]      # 同一人刚出过卡 → 更新那张，而不是刷屏
        return True, merge_id

    def _cluster_owner(self, uid, samples):
        """把麦克风轨里"不是我"的片段归到某个说话人簇。返回 (标签, 是否出卡)。

        分层（："最开始的关键是识别我和其他人，然后是其他几个人"）：
          · 最早出现的那个簇 = 默认对方，**第一句就出卡**（实测零额外延迟）；
          · 后来才出现的人要攒够（≥10s / ≥2 段）才出，避免咳嗽/环境音冒充"第三个人"；
          · 攒够 3 分钟 → 建议命名（不需要提前录任何人的声纹）。
        """
        if self.vp is None:
            return "", False, None
        emb = self.vp.embed(samples)
        if emb is None:            # 音频太短（<0.5s）算不出声纹
            return "", False, None
        cid, state = self.clusterer.add(emb, len(samples) / 16000.0)
        name, _ = (self.known.match(emb) if self.known else (None, None))
        c = self.clusterer.get(cid) if cid is not None else None
        sure = bool(c is not None and self.clusterer.can_emit(cid))
        # 没攒够的簇**不许谎报"有这个人"**：叫「疑似对方」，也不自动出卡
        # （咳嗽/键盘声连来几段也会成簇，早期分不清是人还是噪声）
        label = (name or (c["label"] if c else "")) if sure else "疑似对方"
        if c is not None:
            self.utt_cluster[uid] = c["id"]
        if not sure:
            with self.lock:
                self.pending_other.append({"uid": uid, "t0": time.time(), "text": "",
                                           "wall": time.time()})
                self.pending_other = self.pending_other[-8:]
        self.hub.publish({"type": "cluster", "clusters": self.clusterer.snapshot(),
                          "calibration": self.calibration()})
        for sc in self.clusterer.due_suggestions():
            if not self._suggest_allowed():
                continue
            self._mark_suggested()
            self.hub.publish({"type": "suggest_voice", "id": sc["id"], "label": sc["label"],
                              "seconds": round(sc["seconds"], 0), "parts": sc["parts"]})
        now = time.time()
        emit = bool(cid is not None and self.active and self.enable_llm
                    and self.clusterer.can_emit(cid)
                    and now - self.last_other_card >= self.OTHER_CARD_GAP)
        merge_id = None
        if emit:
            self.last_other_card = now
            prev = self.cluster_card.get(cid)
            if prev and now - prev[1] < self.CLUSTER_MERGE_WINDOW:
                merge_id = prev[0]      # 同一人刚出过卡 → 更新那张，而不是刷屏
        return (label, emit, merge_id)

    # ---------- 隐式提炼：对方（残缺/被判噪声）+ 我的回答 → 重建问题 ----------
    INFER_WINDOW = 12.0     # 我的回答必须在对方话轮之后 12 秒内
    INFER_MAX_PER_MIN = 2   # 每分钟最多推断 2 次，防止刷屏

    def _maybe_infer(self, my_text, my_uid=None):
        """我说的话紧跟在一条"未出卡的对方/疑似对方"话轮后面 → 用它重建对方的问题。"""
        now = time.time()
        my_uid = int(my_uid or 0)
        self.infer_times = [t for t in self.infer_times if now - t < 60]
        if len(self.infer_times) >= self.INFER_MAX_PER_MIN:
            return False
        target = None
        for item in reversed(self.pending_other):
            if item["uid"] in self.card_for or item["uid"] >= my_uid:
                continue          # 不能用自己或更新的片段当"对方的问题"
            if 0 <= (now - item.get("wall", now)) <= self.INFER_WINDOW:
                target = item
                break
        if target is None:
            return False
        self.infer_times.append(now)
        self._make_inferred_card(target, my_text)
        return True

    def _make_inferred_card(self, target, my_text):
        """把「对方那句（可能残缺）+ 我的回答」交给模型重建问题并出卡。"""
        with self.lock:
            ctx = [f"{h['speaker']}：{h['text']}" for h in self.history[-8:]]
        question = target["text"]
        extra = ("对方刚才那句话可能没记全。我随后说了：" + my_text +
                 "。请据此重建对方真正想问的问题（把我这句话当作线索），"
                 "并给出针对这个问题的建议回答。")
        glossary = self.terms.glossary() if self.terms else ""
        prep_ctx, prep_sources = ("", [])
        if self.prep is not None:
            prep_ctx, prep_sources = self.prep.context(question)
        try:
            card, ttfc, total = llm.make_card(ctx, question, self.api_key, glossary=glossary,
                                              extra=extra, prep_ctx=prep_ctx,
                                              forced_sources=prep_sources)
        except Exception as e:
            self.alert("error", "infer_failed", f"推断问题失败：{e}")
            return False
        tier = llm.resolve_tier(card)
        q = (card.get("q") or question).strip()
        if tier not in ("T1a", "T1b", "T2") or not q:
            return False   # T3/碎片不出卡，与主路径一致（治推断碎片卡泄漏）
        with self.lock:
            self.card_id += 1
            cid = self.card_id
            self.card_for[target["uid"]] = cid
        self._metric_card(cid, target["uid"], tier, ttfc, total, q,
                          sources=card.get("sources"),
                          needs_verify=card.get("needs_verify"),
                          flaw=card.get("flaw", ""), answer=card.get("a", ""), opener=card.get("opener", ""), script=card.get("script", ""), stance=card.get("stance", ""))
        self.hub.publish({"type": "card", "id": cid, "for": target["uid"], "tier": tier, "stance": card.get("stance", ""),
                          "q": q, "a": card.get("a", ""), "opener": card.get("opener", ""), "move": card.get("move", ""), "alts": card.get("alts", []),
                          "sources": card.get("sources", []),
                          "needs_verify": card.get("needs_verify", False),
                          "flaw": card.get("flaw", ""), "script": card.get("script", ""),
                          "ttfc_ms": int(ttfc), "total_ms": int(total),
                          "inferred": True})
        self.hub.publish({"type": "utterance_fix", "id": target["uid"],
                          "speaker": "对方（据你的回答推断）"})
        self.last_card = {"id": cid, "q": q, "ts": time.time()}
        return True

    # ---------- 出卡：手动点一下 / 单麦聚类自动 共用 ----------
    def _emit_card(self, uid, label="对方", source="", extra="", text=None, merge_id=None):
        uid = int(uid)
        with self.lock:
            item = next((x for x in self.pending_other if x["uid"] == uid), None)
            history_text = next((h["text"] for h in self.history if h.get("uid") == uid), None)
            ctx = [f"{h['speaker']}：{h['text']}" for h in self.history[-8:]]
        question = (text or history_text or (item or {}).get("text") or "").strip()
        if not question:
            return False
        glossary = self.terms.glossary() if self.terms else ""
        prep_ctx, prep_sources = ("", [])
        if self.prep is not None:
            prep_ctx, prep_sources = self.prep.context(question)
        try:
            card, ttfc, total = llm.make_card(ctx, question, self.api_key, glossary=glossary,
                                              extra=extra, prep_ctx=prep_ctx,
                                              forced_sources=prep_sources)
        except Exception as e:
            self.alert("error", "card_failed", f"出卡失败：{e}")
            return False
        tier = card.get("tier") or "T2"
        q = card.get("q") or question
        if tier == "T3":
            self.metrics.missed(uid, 0, question, "t3_not_need_me") if self.metrics else None
            return False
        with self.lock:
            cid = merge_id or 0
            if not cid:
                self.card_id += 1
                cid = self.card_id
            self.card_for[uid] = cid
            c_id = self.utt_cluster.get(uid)
            if c_id is not None:
                self.cluster_card[c_id] = (cid, time.time())
        self._metric_card(cid, uid, tier, ttfc, total, q,
                          sources=card.get("sources"),
                          needs_verify=card.get("needs_verify"),
                          flaw=card.get("flaw", ""), answer=card.get("a", ""), opener=card.get("opener", ""), script=card.get("script", ""), stance=card.get("stance", ""))
        etype = "card_update" if merge_id else "card"
        self.hub.publish({"type": etype, "id": cid, "for": uid, "tier": tier, "stance": card.get("stance", ""),
                          "q": q, "a": card.get("a", ""), "opener": card.get("opener", ""), "move": card.get("move", ""), "alts": card.get("alts", []),
                          "sources": card.get("sources", []),
                          "needs_verify": card.get("needs_verify", False),
                          "flaw": card.get("flaw", ""), "script": card.get("script", ""),
                          "ttfc_ms": int(ttfc), "total_ms": int(total),
                          "owner": label, "owner_src": source,
                          "merged": bool(merge_id)})
        if source == "已确认":
            self.hub.publish({"type": "utterance_fix", "id": uid, "speaker": "对方（你已确认）"})
            if self.metrics:
                self.metrics.rescue(int(uid), int(uid) in self.gated_uids, tier)
        self.last_card = {"id": cid, "q": q, "ts": time.time()}
        return True

    def make_card_from_utterance(self, uid, text=None):
        """人工点一下麦克风轨里"疑似对方"的片段 → 用它出卡。"""
        return self._emit_card(uid, label="对方（你已确认）", source="已确认", text=text,
                               extra="注意：这句话由已确认是对方说的。")

    # ---------- 命名一个声音（"攒够再认人"） ----------
    def cluster_samples(self, cid, limit=3):
        """这个簇最近说了哪几句话 —— 命名时必须给人看，否则不知道在给谁起名。"""
        c = self.attributor.get(int(cid))
        if c is None:
            return []
        out = []
        for uid in reversed(c.uids):
            h = next((x for x in self.history if x.get("uid") == uid), None)
            if h and h.get("text"):
                out.append({"uid": uid, "text": h["text"][:60],
                            "speaker": h.get("speaker", "")})
            if len(out) >= limit:
                break
        return out

    def name_voice(self, cid, name):
        """给一个说话人簇起名字（"对方 A" → "Zhao, Mo"）。

        簇 id 既可能是新归属器的，也可能是旧的单麦聚类器（兼容）。
        """
        name = (name or "").strip()[:12]
        if not name:
            return False
        c = self.attributor.get(int(cid))
        if c is not None:
            self.attributor.rename(c["id"], name)
            if self.known is not None:
                self.known.add(name, c.center)
            # 已经显示出来的每一句都换成新名字
            for uid in list(c.uids):
                self.hub.publish({"type": "utterance_fix", "id": int(uid), "speaker": name})
            self.hub.publish({"type": "voice_named", "id": c.id, "name": name,
                              "voices": self.known.list() if self.known else [],
                              "people": self.people()})
            return True
        # 兼容旧的单麦聚类器
        old = self.clusterer.get(int(cid))
        if not old:
            return False
        self.clusterer.rename(old["id"], name)
        if self.known is not None:
            self.known.add(name, old["center"])
        self.hub.publish({"type": "voice_named", "id": old["id"], "name": name,
                          "voices": self.known.list() if self.known else [],
                          "clusters": self.clusterer.snapshot()})
        return True

    def list_voices(self):
        return {"voices": self.known.list() if self.known else [],
                "clusters": self.clusterer.snapshot(), "mode": self.mode}

    def forget_voice(self, name):
        ok = self.known.remove(name) if self.known else False
        self.hub.publish({"type": "voice_named", "voices": self.known.list() if self.known else []})
        return ok

    # ---------- 常用的人：主动录入声纹，跨会议自动认得 ----------
    def start_enroll_other(self, name, seconds=15.0):
        """录一个"常用的人"（面试官/同事/客户）：让他对麦克风说 seconds 秒，
        存进 KnownVoices，下次他开口自动叫出名字。与"我的声纹"互不影响。"""
        name = (name or "").strip()[:12]
        if not name:
            return False
        if self.vp is None:
            self.alert("error", "enroll_other_failed", "声纹模型未加载，无法录别人的声音")
            return False
        self._enroll_other = {"name": name, "need": float(seconds), "got": 0.0, "embs": []}
        self.hub.publish({"type": "enrolling_other", "name": name, "seconds": seconds})
        return True

    def cancel_enroll_other(self):
        self._enroll_other = None
        self.hub.publish({"type": "enroll_other_cancelled"})
        return True

    def _feed_enroll_other(self, samples):
        import numpy as np
        eo = self._enroll_other
        if eo is None or self.vp is None:
            return
        emb = self.vp.embed(samples)
        if emb is None:
            return
        eo["embs"].append(np.asarray(emb, dtype=np.float32))
        eo["got"] += len(samples) / 16000.0
        if eo["got"] >= eo["need"] and eo["embs"]:
            center = np.mean(eo["embs"], axis=0)
            n = float(np.linalg.norm(center))
            center = center / n if n > 0 else center
            name = eo["name"]
            self._enroll_other = None
            if self.known is not None:
                self.known.add(name, center)
            self.hub.publish({"type": "enrolled_other", "name": name,
                              "voices": self.known.list() if self.known else []})

    # ---------- 口头更正（"你刚才的问题是不是 X"） ----------
    def _apply_correction(self, corr, sure, raw_text):
        """我说"你刚才的问题是不是 X" → 用 X 重新出卡（更新上一张卡）。"""
        if not sure:
            self.hub.publish({"type": "need_repeat", "text": raw_text})
            self.alert("info", "need_repeat",
                      "听到你说对方的问题记错了，但没听清正确内容 —— 请直接说一遍问题")
            return False
        with self.lock:
            ctx = [f"{h['speaker']}：{h['text']}" for h in self.history[-8:]]
            last_id = self.last_card["id"] if self.last_card else None
        glossary = self.terms.glossary() if self.terms else ""
        prep_ctx, prep_sources = ("", [])
        if self.prep is not None:
            prep_ctx, prep_sources = self.prep.context(corr)
        try:
            card, ttfc, total = llm.make_card(ctx, corr, self.api_key, glossary=glossary,
                                              extra="注意：对方刚才的问题已被更正为：" + corr,
                                              prep_ctx=prep_ctx, forced_sources=prep_sources)
        except Exception as e:
            self.alert("error", "correct_failed", f"按更正重新出卡失败：{e}")
            return False
        tier = card.get("tier") or "T2"
        q = card.get("q") or corr
        with self.lock:
            if last_id:
                cid = last_id
            else:
                self.card_id += 1
                cid = self.card_id
        self._metric_card(cid, 0, tier, ttfc, total, q,
                          sources=card.get("sources"),
                          needs_verify=card.get("needs_verify"),
                          flaw=card.get("flaw", ""), answer=card.get("a", ""), opener=card.get("opener", ""), script=card.get("script", ""), stance=card.get("stance", ""))
        self.hub.publish({"type": "corrected", "text": corr})
        # 左栏里那条"疑似对方"一并改成"你已确认"的版本
        with self.lock:
            pend = [x for x in self.pending_other if x["uid"] not in self.card_for]
        if pend:
            last = pend[-1]
            self.hub.publish({"type": "utterance_fix", "id": last["uid"],
                              "speaker": "对方（你已确认）", "text": corr})
            self.pending_other = [x for x in self.pending_other if x["uid"] != last["uid"]]
        self.hub.publish({"type": "card_update", "id": cid, "for": 0, "tier": tier, "stance": card.get("stance", ""),
                          "q": q, "a": card.get("a", ""), "opener": card.get("opener", ""), "move": card.get("move", ""), "alts": card.get("alts", []),
                          "sources": card.get("sources", []),
                          "needs_verify": card.get("needs_verify", False),
                          "flaw": card.get("flaw", ""), "script": card.get("script", ""),
                          "ttfc_ms": int(ttfc), "total_ms": int(total),
                          "corrected": True})
        self.last_card = {"id": cid, "q": q, "ts": time.time()}
        return True

    # ---------- 改对方那句话（手动更正） ----------
    def fix_utterance_text(self, uid, text):
        """左栏点对方的话 → 改文字 → 重新出卡。"""
        text = (text or "").strip()
        if not text:
            return False
        with self.lock:
            for h in self.history:
                if h.get("uid") == int(uid):
                    h["text"] = text
                    break
            ctx = [f"{h['speaker']}：{h['text']}" for h in self.history[-8:]]
        self.hub.publish({"type": "utterance_text", "id": int(uid), "text": text})
        glossary = self.terms.glossary() if self.terms else ""
        try:
            card, ttfc, total = llm.make_card(ctx, text, self.api_key, glossary=glossary,
                                              extra="注意：这句话的转写刚被手动更正过。")
        except Exception as e:
            self.alert("error", "refix_failed", f"重新出卡失败：{e}")
            return False
        tier = card.get("tier") or "T2"
        q = card.get("q") or text
        with self.lock:
            self.card_id += 1
            cid = self.card_id
        self._metric_card(cid, int(uid), tier, ttfc, total, q,
                          sources=card.get("sources"),
                          needs_verify=card.get("needs_verify"),
                          flaw=card.get("flaw", ""), answer=card.get("a", ""), opener=card.get("opener", ""), script=card.get("script", ""), stance=card.get("stance", ""))
        self.hub.publish({"type": "card", "id": cid, "for": int(uid), "tier": tier, "stance": card.get("stance", ""),
                          "q": q, "a": card.get("a", ""), "opener": card.get("opener", ""), "move": card.get("move", ""), "alts": card.get("alts", []),
                          "sources": card.get("sources", []),
                          "needs_verify": card.get("needs_verify", False),
                          "flaw": card.get("flaw", ""), "script": card.get("script", ""),
                          "ttfc_ms": int(ttfc), "total_ms": int(total)})
        self.last_card = {"id": cid, "q": q, "ts": time.time()}
        return True

    # ---------- 选区重答（问题4） ----------
    # ---------- 试问（会前验证材料效果） ----------
    def try_ask(self, text, use_prep=True):
        """走与会议相同的检索+出卡链路回答一个假设问题；不进会话、不发 SSE。

        返回检索命中明细 + 材料概况，便于核对「材料是否被用上、引了哪段」。
        use_prep=False 时跳过全部会前背景（裸答对照）。
        """
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "问题为空"}
        if not self.enable_llm:
            return {"ok": False, "error": "答案模型未配置（prototype/keys.env）"}
        pr = self.prep
        stats = {
            "topic": bool(pr and pr.topic),
            "notes_chars": len(pr.notes) if pr else 0,
            "docs": len(pr.docs) if pr else 0,
            "vault_docs": len(pr.vault_docs) if pr else 0,
            "vault": pr.vault if pr else "",
            "stale": bool(pr.vault_status().get("stale")) if pr else False,
        }
        prep_ctx, prep_sources, hits, entities = "", [], [], []
        if use_prep and pr is not None:
            prep_ctx, prep_sources = pr.context(text)
            hits = pr.search(text)
            entities = pr.entity_cards(text)
        glossary = self.terms.glossary() if self.terms else ""
        extra = ("这是会前试问（没有会议上下文）：请直接针对这个问题出卡，"
                 "用于验证会前材料是否足以支撑回答。")
        try:
            card, ttfc, total = llm.make_card([], text, self.api_key, glossary=glossary,
                                              extra=extra, prep_ctx=prep_ctx,
                                              forced_sources=prep_sources, timeout=30)
        except Exception as e:
            return {"ok": False, "error": f"出卡失败：{e}", "hits": hits, "prep": stats}
        return {"ok": True, "card": card, "hits": hits, "prep": stats,
                "entity_cards": [d["path"] for d in entities],
                "prep_used": bool(prep_ctx), "ttfc_ms": int(ttfc), "total_ms": int(total)}

    def regenerate(self, text, note=""):
        """按选中内容重新回答一张卡。返回 (card_dict, ok)。"""
        text = (text or "").strip()
        if not text:
            return None, False
        if not self.enable_llm:
            self.alert("warn", "llm_disabled", "未配置答案模型，无法重新回答")
            return None, False
        with self.lock:
            ctx = [f"{h['speaker']}：{h['text']}" for h in self.history[-8:]]
        glossary = self.terms.glossary() if self.terms else ""
        prep_ctx, prep_sources = ("", [])
        if self.prep is not None:
            prep_ctx, prep_sources = self.prep.context(text)
        try:
            card, ttfc, total = llm.regenerate(ctx, text, self.api_key,
                                               glossary=glossary, extra=note or "",
                                               prep_ctx=prep_ctx)
        except Exception as e:
            self.alert("error", "regen_failed", f"重新回答失败：{e}")
            return None, False
        tier = card.get("tier") or "T2"
        q = card.get("q") or text
        with self.lock:
            self.card_id += 1
            cid = self.card_id
        self._metric_card(cid, 0, tier, ttfc, total, q,
                          sources=card.get("sources"),
                          needs_verify=card.get("needs_verify"),
                          flaw=card.get("flaw", ""), answer=card.get("a", ""), opener=card.get("opener", ""), script=card.get("script", ""), stance=card.get("stance", ""))
        card = dict(card)
        card.update({"id": cid, "for": 0, "ttfc_ms": int(ttfc), "total_ms": int(total),
                     "regenerated": True, "from_text": text, "note": note or ""})
        self.hub.publish({"type": "card", "id": cid, "for": 0, "tier": tier, "stance": card.get("stance", ""),
                          "q": q, "a": card.get("a", ""), "opener": card.get("opener", ""), "move": card.get("move", ""), "alts": card.get("alts", []),
                          "sources": card.get("sources", []),
                          "needs_verify": card.get("needs_verify", False),
                          "flaw": card.get("flaw", ""), "script": card.get("script", ""),
                          "ttfc_ms": int(ttfc), "total_ms": int(total),
                          "regenerated": True})
        return card, True

    def _metric_card(self, *a, **kw):
        if self.metrics is None:
            return
        try:
            self.metrics.card(*a, **kw)
        except Exception:
            pass

    def on_speech_start(self, track):
        """语音开始就先分配 id：增量文本与最终文本用同一个 id，界面才能原地替换。"""
        with self.lock:
            self.utt_id += 1
            return self.utt_id

    def on_partial(self, track, uid, text, t0=0.0):
        """增量文本（仅显示）。text=None 表示这一段最终没出文本，撤掉预览行。"""
        if not self.active and not self.preflight:
            return
        if text is None:
            self.hub.publish({"type": "utterance_drop", "id": uid})
        else:
            self.hub.publish({"type": "utterance_partial", "id": uid,
                              "track": track, "text": text, "t0": round(t0, 2)})

    def mark_label(self, uid, needs_response, text="", cue=""):
        """左栏一键标注：这句需不需要我回应。"""
        if self.metrics:
            self.metrics.label(int(uid), bool(needs_response), text=text, cue=cue)
            return True
        return False

    def confirm_label(self, uid):
        """✓ 确认当前归属正确：回灌声纹正样本 + 记一条确认埋点，后续判定更准。"""
        uid = int(uid)
        label = ""
        for h in self.history:
            if h.get("uid") == uid:
                label = h.get("speaker", "")
                break
        ok = False
        samples = self.segments.get(uid)
        if samples is not None and self.vp is not None and label:
            ok = self.vp.add_ref(samples, "me" if label == "我" else "other")
        if self.metrics:
            self.metrics.confirm(uid, label)
        self.hub.publish({"type": "label_confirmed", "id": uid, "applied": bool(ok)})
        return True

    def mark_clicked(self, card_id):
        hit = self.metrics.card_clicked(card_id) if self.metrics else False
        self.hub.publish({"type": "clicked", "card_id": card_id, "known": hit})
        return hit

    # ---------- 簇级归属 ----------
    def _sync_me_refs(self):
        """把当前声纹档案的参考向量同步给归属器（换档案/录完声纹后调用）。"""
        if self.vp is None:
            self.attributor.set_me_refs([])
            return
        refs = list(self.vp.me_refs)
        if len(refs) != self._me_refs_snapshot:
            self._me_refs_snapshot = len(refs)
            self.attributor.set_me_refs(refs)

    def _embed_mic(self, samples):
        """算一段的声纹向量（**放在锁外**做：CPU 上 40–70ms，别卡住出卡）。"""
        if self.vp is None:
            return None
        return self.vp.embed(samples)

    def _attribute_mic(self, samples, uid=None, emb=None):
        """麦克风轨一段话 → (簇id, 三态, 相似度, 显示名)。

        簇级判定（详见 attribution.py）：
          · 每段算 192 维声纹向量，喂给增量聚类器
          · 簇攒够 4 秒/2 段才算"可信"，此时用**簇中心**比我的模板
          · 簇中心像模板 → 整个簇标「我」；不像 → 标「对方 X」
          · 攒不够 → 「疑似对方 X」（不硬说成「我」）

        好处：屋里 4 个人时，左栏能同时给出「我」和「对方 A/B/C」，
        不会出现"整场会都是我说的"这种整片贴错。
        """
        self._sync_me_refs()
        if self.vp is None:
            return None, "me", None, "我"
        if emb is None:
            emb = self.vp.embed(samples)
        if emb is None:                       # 音频太短（<0.5s）算不出声纹
            return None, "unsure", None, "待确认"
        dur = len(samples) / 16000.0
        cid = self.attributor.add(emb, dur, uid=uid)
        if cid is None:
            return None, "unsure", None, "待确认"
        # 每次都重判（簇中心会随新样本变好），代价很小
        self.attributor.resolve()
        c = self.attributor.get(cid)
        self._sync_cluster_labels()
        self._maybe_suggest_name(cid)
        label = self.attributor.label_of(cid)
        sim = c.identity_sim if c is not None else None
        if c is None:
            conf = "unsure"
        elif c.identity == ME:
            conf = "me"
        elif c.identity == OTHER:
            conf = "other"
        else:
            # 不可信/中间地带：既不硬判"我"也不硬判"环境声"
            conf = "unsure"
        return cid, conf, sim, label

    SUGGEST_SECONDS = 60.0     # 对方某人出现 60 秒 → 建议起名
    SUGGEST_MIN_PARTS = 4
    SUGGEST_GLOBAL_GAP = 180.0   # 跨簇全局冷却：任意两次命名建议至少隔 3 分钟
    SUGGEST_MAX = 3              # 每场最多 3 次（两人会议 1 次足矣，治「只有两人却反复弹」）

    def _suggest_allowed(self):
        now = time.time()
        return (self._suggest_emitted < self.SUGGEST_MAX
                and now - self._last_suggest_ts >= self.SUGGEST_GLOBAL_GAP)

    def _mark_suggested(self):
        self._last_suggest_ts = time.time()
        self._suggest_emitted += 1

    def _maybe_suggest_name(self, cid):
        """某个"对方"簇出现够多 → 建议给**这个人**起个名字。

        必须带上他最近说的原话，否则用户根本不知道在给谁起名（这是实测反馈）。
        """
        c = self.attributor.get(cid)
        if c is None or c.identity != "other" or c.label:
            return
        if c.seconds < self.SUGGEST_SECONDS or c.parts < self.SUGGEST_MIN_PARTS:
            return
        key = ("suggest", cid)
        if time.time() - self._suggest_seen.get(key, 0) < 300.0:
            return
        if not self._suggest_allowed():
            return
        self._suggest_seen[key] = time.time()
        self._mark_suggested()
        self.hub.publish({"type": "suggest_voice", "id": cid,
                          "label": self.attributor.label_of(cid),
                          "seconds": round(c.seconds, 0), "parts": c.parts,
                          "samples": self.cluster_samples(cid, 3)})

    def _sync_cluster_labels(self):
        """簇的身份变化时，把这个簇**已经显示出来的每一句**一起改标签。

        例：开头几句只够"疑似对方 A"，攒够后判定出"这是我" ⇒
        前面的句子也要跟着改成「我」，否则左栏前后不一致。
        """
        changed = []
        for c in self.attributor.clusters:
            prev = self._cluster_identity.get(c.id)
            label = self.attributor.label_of(c.id)
            cur = (c.identity, label)
            if prev is not None and prev != cur:
                changed.append((c, label))
            self._cluster_identity[c.id] = cur
        for c, label in changed:
            for uid in list(c.uids):
                self.hub.publish({"type": "utterance_fix", "id": int(uid), "speaker": label})
            with self.lock:
                for h in self.history:
                    if h.get("uid") in c.uids:
                        h["speaker"] = label
        if changed:
            self.hub.publish({"type": "people", "people": self.people()})

    def _publish_diag(self, force=False):
        """把"识别条件"诊断结果推给界面。

        为什么要有这个：**实测（2026-12-21，同源对照）表明换 ASR 模型没用**
        （流式 paraformer 77.4% vs Whisper large-v3-turbo 78.4%），
        字准率的瓶颈是**音频**——麦克风把整个房间都收进去了。
        所以界面必须让人看见"我现在录到的音频条件"，并给出可执行建议，
        而不是让人以为换个模型就能准。
        """
        d = self.diag
        total = max(d["mic_total"], 1e-6)
        cross = d["mic_other"] / total
        d["clusters"] = self.attributor.other_count()
        advice = []
        if d["sys_voice"] < 0.5 and d["mic_total"] > 3:
            advice.append("系统音轨没有对方的声音 → 对方不在你这台 Mac 上出声，"
                          "你只能靠麦克风录整个房间（串音，识别会打折）。")
            advice.append("让对方用自己的电脑/手机参会并共享音频，或改用耳机，"
                          "能明显提高准确率。")
        elif d["sys_voice"] >= 0.5:
            advice.append("系统音轨收到对方的声音 → 对方的话是干净音频，识别质量最好。")
        if cross > 0.25:
            advice.append("麦克风轨里 %.0f%% 是别人的声音（串音）。" % (cross * 100))
            advice.append("头戴耳机可以让你自己的声音干净、不与别人混在一起。")
        # 节流：每 2 秒最多推一次，别刷屏
        now = time.time()
        if not force and self._diag_published and now - self._diag_published < 2.0:
            return None
        self._diag_published = now
        payload = {"type": "diag",
                   "sys_voice": round(d["sys_voice"], 1),
                   "mic_total": round(d["mic_total"], 1),
                   "mic_me": round(d["mic_me"], 1),
                   "mic_other": round(d["mic_other"], 1),
                   "cross_ratio": round(cross, 3),
                   "other_people": d["clusters"],
                   "advice": advice}
        self.hub.publish(payload)
        return payload

    def people(self):
        """界面上显示：屋里一共几个人、分别是谁。"""
        self.attributor.resolve()
        return self.attributor.people_summary()

    # ---------- 话轮 ----------
    def on_utterance(self, track, t0, t1, text, samples=None, uid=None, forced=False):
        # 没在开会、也没在预检 → 这段音频不属于任何会话，直接丢弃
        if not self.active and not self.preflight:
            return
        # ---- 归属判定（2026-12-21 改成簇级）----
        # 旧做法：逐句拿短句比声纹阈值。短句相似度天然低（1s 同一人只有 0.238），
        #   判不准就落进 unsure，而 unsure 在左栏显示成「我」⇒ 整场会看起来全是自己说的。
        # 新做法：每一段都算一个声纹向量 → 聚成"说话人簇" → 拿**簇中心**比我的模板。
        #   同一簇里所有句标签一致；"我 vs 别人"和"别人有几个人"用同一套机制解决。
        conf = "me"
        sim = None
        cid = None
        owner = ""
        emit = False        # 这个片段是否该按"对方的提问"出卡
        merge_id = None     # 出卡时更新哪张已有卡（同一人连续片段合成一张）
        # 声纹向量在锁外算（CPU 上 40–70ms），别把出卡卡住
        mic_emb = self._embed_mic(samples) if (
            track == "mic" and self.vp is not None and samples is not None
            and not getattr(self, "force_mic_me", False)) else None
        with self.lock:
            if uid is None:
                self.utt_id += 1
                uid = self.utt_id
            # 归属判定要在拿到 uid 之后做（归属器要记住每句属于哪个簇）
            if track == "mic" and getattr(self, "force_mic_me", False):
                # 网页双轨采集：麦克风就是「我」本人（按源分离，AEC 已开），不靠声纹（换通道会失配）
                conf, owner, cid, sim = "me", "我", None, None
            elif track == "mic" and self.vp is not None and samples is not None:
                cid, conf, sim, owner = self._attribute_mic(samples, uid, emb=mic_emb)
                if cid is not None:
                    self.utt_cid[uid] = cid
                    self.utt_cluster[uid] = cid
            if track == "sys":
                speaker, norm = "对方", "对方"
            elif conf == "me":
                speaker, norm = owner or "我", "我"
            elif conf == "other":
                speaker, norm = owner or "对方", owner or "对方"
            else:
                # 判不准的：**不硬说成"我"**，也不当环境音丢掉 → 标"待确认"
                speaker, norm = owner or "待确认", "待确认"
            # 麦克风轨里"不是我"的片段（单麦模式：屋里几个人共用一支麦）：
            # 簇级判定已经给出"对方 A/B/C"，这里只决定要不要出卡。
            # 规则：只有**攒够的**簇才出卡（避免咳嗽/键盘声冒充一个人）。
            # 混合场景（同屋有人 + 线上有人）：系统音和麦克风里的"别人"都出卡，
            # 靠内容去重防回声重复，而不是靠模式抑制（旧双轨规则会漏掉同屋的人）。
            if track == "mic" and conf == "other" and cid is not None:
                c = self.attributor.get(cid)
                if c is not None and c.reliable() and not _is_echo(text, self._recent_sys, time.time()):
                    emit, merge_id = self._cluster_emit(cid)
                    speaker = owner
                    norm = owner
            # 疑问线索：让左栏能把"这句大概在问人"标出来，使用者不必逐行肉眼扫。
            # 只做提示，不自动出卡——实测自动门控漏判 34.4%，而人工选择零漏判。
            cue = ""
            try:
                from .cues import question_cues
                if track == "sys":
                    cs = question_cues(text)
                    cue = "、".join(cs[:3]) if cs else ""
            except Exception:
                cue = ""
            self.hub.publish({"type": "utterance", "id": uid, "track": track,
                              "speaker": speaker, "is_me": bool(conf == "me"),
                              "conf": conf, "owner": owner, "cue": cue, "cid": cid,
                              "sim": (round(sim, 3) if sim is not None else None),
                              "t0": round(t0, 2), "t1": round(t1, 2), "text": text})
            ctx = [f"{h['speaker']}：{h['text']}" for h in self.history[-8:]]
            self.history.append({"speaker": norm, "text": text, "t": round(t0, 2), "uid": uid})
            if track == "sys":
                self._recent_sys.append((time.time(), text))
                self._recent_sys = self._recent_sys[-12:]
            # 环境声不进纪要正文（它不是会议内容）；待确认按「我」计入
            if norm != "环境声":
                self.lines.append(f"{norm}：{text}")
                self._line_uids[uid] = len(self.lines) - 1
            if track == "mic" and samples is not None:
                self._keep_segment(uid, samples)
                # 串音统计：麦克风轨里"不是我"的声音占多少（识别不准的主因）
                self.diag["mic_total"] += max(t1 - t0, 0.0)
                if cid is not None:
                    c = self.attributor.get(cid)
                    if c is not None and c.identity == ME:
                        self.diag["mic_me"] += max(t1 - t0, 0.0)
                    elif c is not None and c.identity == OTHER:
                        self.diag["mic_other"] += max(t1 - t0, 0.0)
                self._publish_diag()
            if track == "mic" and conf == "other" and self.mode != "single":
                # 双轨模式下这些片段留给"隐式提炼"；单麦模式已由聚类直接处理
                self.pending_other.append({"uid": uid, "t0": t0, "text": text,
                                           "wall": time.time()})
                self.pending_other = self.pending_other[-8:]

        if emit:
            self._emit_card(uid, label=owner or "对方", source="单麦·声纹聚类",
                            merge_id=merge_id,
                            extra="注意：这句话由声纹判定为对方说的（麦克风聚类，可能有误判）。"
                                  "同一人连续说的几段请合并成一张卡回答。")

        # 记录"哪条耳朵在听"（用于漏切模式检测）
        now = time.time()
        if track == "sys":
            self.last_sys_voice = now
            self._sys_voice_s += max(t1 - t0, 0.0)
        elif track == "mic" and conf == "other":
            self.other_recent = [t for t in self.other_recent if now - t <= 60] + [now]
            self._maybe_hint_single_mic(now)

        # 我说的话：① 口头更正（"你刚才的问题是不是 X"）② 隐式提炼对方的问题
        #            ③ 记到最近卡片（"你实际说"）
        if track == "mic":
            # 只有**确实是我说的**才触发更正/推断 —— 簇级判定现在能可靠地区分，
            # 别人的"你刚才说的对不对"不该被当成我在更正。
            if conf == "me":
                corr, sure = detect_correction(text)
                if corr is not None:
                    self._apply_correction(corr, sure, text)
                else:
                    # 隐式提炼只在双轨模式触发（线索是「我的回答」，不是另一段别人的话）
                    if self.mode != "single":
                        self._maybe_infer(text, uid)
                    if self.last_card:
                        self.hub.publish({"type": "mine", "card_id": self.last_card["id"],
                                          "text": text})

        # 注册中：累积我的声音做模板
        if self.vp is not None and self.vp.enrolling and track == "mic" and samples is not None:
            if self.vp.enroll_feed(samples, self.enroll_seconds) is not None:
                self.hub.publish({"type": "enrolled", "ok": True,
                                  "threshold": self.vp.threshold,
                                  "profile": self._vp_profile_info(),
                                  "profiles": self.vp.list_profiles(),
                                  "quality": (self.vp.get_profile(self.vp.active_id) or {}).get("quality", {})})
        if self._enroll_other is not None and track == "mic" and samples is not None:
            self._feed_enroll_other(samples)

        if self.preflight or not self.active:
            return
        # 只有「对方」的话需要出卡
        if track != "sys":
            return
        if len(text) < MIN_LEN_FOR_CARD or any(text.startswith(p) for p in SKIP_PREFIX):
            self.metrics.missed(uid, t0, text, "too_short_or_noise")
            return
        if not self.enable_llm:
            self.metrics.missed(uid, t0, text, "llm_disabled")
            return
        if _local_t3(text, ctx):
            self.metrics.missed(uid, t0, text, "local_t3")
            return
        # 代际取消：新话轮入队即作废在途生成（旧卡不再浪费 token，也不再闪烁）。
        self.card_gen += 1
        item = {"uid": uid, "text": text, "ctx": ctx, "t0": round(t0, 2),
                "gen": self.card_gen, "cancel": threading.Event(),
                "delay_until": (time.time() + FORCED_CUT_WAIT) if forced else 0.0}
        with self.lock:
            if self._active_card is not None:
                self._active_card["cancel"].set()
        self.llm_q.put(item)

    # ---------- LLM worker ----------
    def _llm_worker(self):
        while True:
            item = self.llm_q.get()
            try:
                if item is None:
                    return
                with self.lock:
                    self._active_card = item
                if item["cancel"].is_set():
                    self.metrics.missed(item["uid"], item.get("t0", 0), item["text"], "superseded")
                    continue
                # 强切段缓出卡：等待期内被新话轮取代 → wait 返回 True，直接作废。
                delay = item.get("delay_until", 0.0) - time.time()
                if delay > 0 and item["cancel"].wait(delay):
                    self.metrics.missed(item["uid"], item.get("t0", 0), item["text"], "superseded")
                    continue
                glossary = self.terms.glossary() if self.terms else ""
                prev_q = self.last_card.get("q") if self.last_card else ""
                prep_ctx, prep_sources = ("", [])
                if self.prep is not None:
                    prep_ctx, prep_sources = self.prep.context(item["text"])
                # 门控（ADR-0013）：先花一次极短的调用判档位，T3 就不必生成整张卡再丢掉。
                # 任何失败一律放行——门控是省时间的优化，不许它决定丢卡。
                if self.gate_mode != "off":
                    g_tier, g_ttfc, g_total = None, 0.0, 0.0
                    try:
                        g_tier, g_ttfc, g_total = llm.judge_tier(
                            item["ctx"], item["text"], self.api_key)
                    except Exception as e:
                        self.alert("warn", "gate_failed", f"门控判定失败，本句照常出卡：{e}")
                    if self.metrics:
                        self.metrics.gate(item["uid"], g_tier, g_ttfc, g_total,
                                          skipped=(self.gate_mode == "on" and g_tier == "T3"))
                    if g_tier == "T3" and self.gate_mode == "on":
                        self.gated_uids.add(int(item["uid"]))
                        if self.metrics:
                            self.metrics.missed(item["uid"], item.get("t0", 0),
                                                item["text"], "gate_t3", "T3")
                        continue
                card, ttfc, total = llm.make_card(item["ctx"], item["text"], self.api_key,
                                                  glossary=glossary, prev_question=prev_q,
                                                  prep_ctx=prep_ctx,
                                                  forced_sources=prep_sources,
                                                  cancel=item["cancel"])
                tier = card.get("tier") or ""
                q = card.get("q") or ""
                # 兜底：有漏洞的陈述即使被误判成 T3 也要出卡（见 resolve_tier）
                if item["cancel"].is_set():
                    self.metrics.missed(item["uid"], item.get("t0", 0), item["text"], "superseded")
                    continue
                tier = llm.resolve_tier(card)
                # 问题要求结合本人项目/经验、但会前背景为空 → 卡片上提示去补背景，
                # 否则模型只能给通用定义（实测痛点）。
                hint = ""
                if re.search(r"结合.{0,8}(项目|经验|落地|简历|实际)", item["text"]) and (
                        self.prep is None or not (self.prep.topic or self.prep.notes)):
                    hint = "这题要结合你的项目/经验：到「会前准备」粘贴项目要点或简历，再选区重答，答案会按你的项目说。"
                if tier in ("T1a", "T1b", "T2") and q:
                    with self.lock:
                        self.card_id += 1
                        cid = self.card_id
                    # 合并：与上一张卡是同一个问题的两半 → 更新上一张卡，不新开半截卡
                    merge_into = None
                    if card.get("merge") and self.last_card:
                        age = time.time() - self.last_card.get("ts", 0)
                        if age < 45:
                            merge_into = self.last_card["id"]
                    if merge_into:
                        cid = merge_into
                        self.metrics.card(cid, item["uid"], tier, ttfc, total, q,
                                         sources=card.get("sources"),
                                         needs_verify=card.get("needs_verify"),
                                         flaw=card.get("flaw", ""), answer=card.get("a", ""), opener=card.get("opener", ""), script=card.get("script", ""), stance=card.get("stance", ""))
                        self.hub.publish({
                            "type": "card_update", "id": cid, "for": item["uid"], "tier": tier, "stance": card.get("stance", ""),
                            "q": q, "a": card.get("a", ""), "opener": card.get("opener", ""), "move": card.get("move", ""), "alts": card.get("alts", []),
                            "hint": hint,
                            "sources": card.get("sources", []),
                            "needs_verify": card.get("needs_verify", False),
                            "flaw": card.get("flaw", ""), "script": card.get("script", ""),
                            "ttfc_ms": int(ttfc), "total_ms": int(total),
                            "merged": True,
                        })
                    else:
                        self.metrics.card(cid, item["uid"], tier, ttfc, total, q,
                                         sources=card.get("sources"),
                                         needs_verify=card.get("needs_verify"),
                                         flaw=card.get("flaw", ""), answer=card.get("a", ""), opener=card.get("opener", ""), script=card.get("script", ""), stance=card.get("stance", ""))
                        self.hub.publish({
                            "type": "card", "id": cid, "for": item["uid"], "tier": tier, "stance": card.get("stance", ""),
                            "q": q, "a": card.get("a", ""), "opener": card.get("opener", ""), "move": card.get("move", ""), "alts": card.get("alts", []),
                            "hint": hint,
                            "sources": card.get("sources", []),
                            "needs_verify": card.get("needs_verify", False),
                            "flaw": card.get("flaw", ""), "script": card.get("script", ""),
                            "ttfc_ms": int(ttfc), "total_ms": int(total),
                        })
                    self.last_card = {"id": cid, "q": q, "ts": time.time()}
                    self.card_for[item["uid"]] = cid
                else:
                    reason = "t3_not_need_me" if tier == "T3" else "llm_no_question"
                    self.metrics.missed(item["uid"], item.get("t0", 0), item["text"], reason, tier)
            except llm.Cancelled:
                self.metrics.missed(item.get("uid", 0), item.get("t0", 0), item.get("text", ""), "superseded")
            except Exception as e:
                self.metrics.missed(item.get("uid", 0), item.get("t0", 0), item.get("text", ""), "llm_error")
                self.alert("error", "card_failed", f"应答卡生成失败：{e}")
            finally:
                with self.lock:
                    if self._active_card is item:
                        self._active_card = None
                self.llm_q.task_done()

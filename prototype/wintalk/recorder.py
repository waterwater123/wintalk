"""会议录音留存：**只保留最近一次**（要求：目前阶段要拿录音分析问题）。

与 ADR-0020 §20.2 的关系：原文是"音频不落盘"，现在**修订**为
  · 录音**只在本机**写盘，不上传、不外发；
  · **只保留最近一次会议**（新的一场开始就替换旧的）；
  · 停止后落盘：双轨 WAV（系统音=对方 / 麦克风=我）+ meta.json（转写、卡片、统计）；
  · 会话面板里显示路径，可直接删。

写入位置：~/.wintalk/last_session/<sid>/
"""
import json
import time
import wave
from pathlib import Path

import numpy as np

SR = 16000
TRACKS = ("sys", "mic")


def default_dir():
    from .paths import store_root
    return store_root()


class Recorder:
    def __init__(self, store_dir=None):
        self.dir = Path(store_dir) if store_dir else default_dir() / "last_session"
        self._use_explicit_dir = bool(store_dir)
        self.sid = None
        self.files = {}
        self.waves = {}
        self.started_at = 0
        self.seconds = {"sys": 0.0, "mic": 0.0}
        self.active = False

    # ---------- 生命周期 ----------
    def _resolve_dir(self):
        """开录即写入：走兼容层（旧目录存在时先复制再切新目录）。"""
        if self._use_explicit_dir:
            return self.dir
        from .paths import writable_root
        return writable_root() / "last_session"

    def start(self, sid):
        self.stop_files()
        self.dir = self._resolve_dir()
        self.sid = sid
        self.started_at = time.time()
        self.seconds = {"sys": 0.0, "mic": 0.0}
        self.active = True
        self.dir.mkdir(parents=True, exist_ok=True)
        for t in TRACKS:
            p = self.dir / f"{sid}.{t}.wav"
            w = wave.open(str(p), "wb")
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            self.waves[t] = w
            self.files[t] = p

    def write(self, track, pcm):
        if not self.active or track not in self.waves:
            return
        a = np.asarray(pcm, dtype=np.float32)
        if a.ndim > 1:
            a = a.mean(axis=1)
        clipped = np.clip(a, -1.0, 1.0)
        self.waves[track].writeframes((clipped * 32767).astype("<i2").tobytes())
        self.seconds[track] = self.seconds.get(track, 0.0) + len(a) / SR

    def stop_files(self):
        for t, w in list(self.waves.items()):
            try:
                w.close()
            except Exception:
                pass
        self.waves = {}
        self.active = False

    def stop(self, transcript=None, cards=None, stats=None):
        """结束录音并写 meta.json；清掉更早的会话（只留最近一次）。"""
        if not self.sid:
            return None
        self.stop_files()
        meta = {
            "sid": self.sid,
            "started_at": self.started_at,
            "ended_at": time.time(),
            "duration_s": round(time.time() - self.started_at, 1),
            "tracks": {t: {"file": self.files[t].name if t in self.files else None,
                           "seconds": round(self.seconds.get(t, 0.0), 1)}
                       for t in TRACKS},
            "utterances": transcript or [],
            "cards": cards or [],
            "stats": stats or {},
            "note": "仅保留最近一次会议录音；音频只在本机。",
        }
        try:
            (self.dir / f"{self.sid}.meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
        # 只保留最近一次
        try:
            for f in self.dir.glob("*.wav"):
                if f.name not in {v.name for v in self.files.values()}:
                    f.unlink()
            for f in self.dir.glob("*.meta.json"):
                if f.name != f"{self.sid}.meta.json":
                    f.unlink()
        except OSError:
            pass
        return meta

    def latest(self):
        try:
            metas = sorted(self.dir.glob("*.meta.json"), key=lambda p: p.stat().st_mtime)
            return metas[-1] if metas else None
        except OSError:
            return None

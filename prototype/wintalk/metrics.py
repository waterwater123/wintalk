"""埋点：每场会落两份纯文本（ADR-0022 §22.3）。

  metrics-<sid>.jsonl  逐条追加
  summary-<sid>.json    会话结束时的统计

不落音频（ADR-0020 §20.2）。
"""
import json
import time
from pathlib import Path


class Metrics:
    def __init__(self, out_dir: Path, session_id: str):
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.sid = session_id
        self.path = out_dir / f"metrics-{session_id}.jsonl"
        self._fh = open(self.path, "a", encoding="utf-8")
        self.t0 = time.time()
        self.cards = []          # 每张卡
        self.missed_recs = []    # 每句没出卡（方法名是 missed()，别撞名）
        self.alerts = []         # 失败可见性事件
        self.counters = {"frames_dropped": 0, "disconnects": 0, "track_restarts": 0}

    def _w(self, rec: dict):
        rec["t"] = round(time.time() - self.t0, 3)
        try:
            if self._fh.closed:      # 会话已结束又来了埋点（点卡片等）→ 重新打开追加
                self._fh = open(self.path, "a", encoding="utf-8")
            self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._fh.flush()
        except (OSError, ValueError):
            pass

    def card(self, card_id, utt_id, tier, ttfc_ms, total_ms, question="", sources=None,
             needs_verify=False, flaw=""):
        rec = {"kind": "card", "card_id": card_id, "utt_id": utt_id, "tier": tier,
               "ttfc_ms": int(ttfc_ms), "total_ms": int(total_ms),
               "question": question[:200], "sources": sources or [],
               "needs_verify": bool(needs_verify), "has_flaw": bool(flaw),
               "clicked": False}
        self.cards.append(rec)
        self._w(rec)

    def card_clicked(self, card_id):
        for c in self.cards:
            if c["card_id"] == card_id:
                c["clicked"] = True
                self._w({"kind": "card_click", "card_id": card_id})
                return True
        return False

    def missed(self, utt_id, t0, text, reason, tier=""):
        rec = {"kind": "missed", "utt_id": utt_id, "t0": round(t0, 2),
               "text": text[:200], "reason": reason, "tier": tier}
        self.missed_recs.append(rec)
        self._w(rec)

    def alert(self, level, code, text):
        rec = {"kind": "alert", "level": level, "code": code, "text": text[:300]}
        self.alerts.append(rec)
        self._w(rec)

    def counter(self, name, delta=1):
        if name in self.counters:
            self.counters[name] += delta
            self._w({"kind": "counter", "name": name, "delta": delta})

    def session_stats(self):
        ttfc = sorted(c["ttfc_ms"] for c in self.cards)
        def pct(v, p):
            return v[min(len(v) - 1, int(len(v) * p))] if v else 0
        return {
            "session_id": self.sid,
            "duration_s": round(time.time() - self.t0, 1),
            "cards": len(self.cards),
            "cards_clicked": sum(1 for c in self.cards if c["clicked"]),
            "by_tier": {t: sum(1 for c in self.cards if c["tier"] == t)
                        for t in sorted({c["tier"] for c in self.cards})},
            "ttfc_ms": {"p50": pct(ttfc, 0.5), "p95": pct(ttfc, 0.95), "max": ttfc[-1] if ttfc else 0},
            "missed": len(self.missed_recs),
            "missed_by_reason": {r: sum(1 for m in self.missed_recs if m["reason"] == r)
                                 for r in sorted({m["reason"] for m in self.missed_recs})},
            "missed_list": [{"utt_id": m["utt_id"], "t0": m["t0"], "text": m["text"],
                             "reason": m["reason"], "tier": m.get("tier", "")}
                            for m in self.missed_recs],
            "alerts": [{"level": a["level"], "code": a["code"]} for a in self.alerts],
            "counters": dict(self.counters),
        }

    def finish(self, extra=None):
        stats = self.session_stats()
        if extra:
            stats.update(extra)
        self._w({"kind": "session", "stats": stats})
        p = self.out_dir / f"summary-{self.sid}.json"
        p.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            self._fh.close()
        except Exception:
            pass
        return stats

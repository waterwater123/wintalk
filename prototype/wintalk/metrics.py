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
        self.gate_recs = []      # 每次门控判定
        self.rescues = []        # 人工救回（含被门控跳过后又救回的）
        self.labels = []         # 左栏一键标注的真值（对输入本身的判定，不是卡片采纳度）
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
             needs_verify=False, flaw="", answer="", opener="", script="", stance=""):
        rec = {"kind": "card", "card_id": card_id, "utt_id": utt_id, "tier": tier,
               "ttfc_ms": int(ttfc_ms), "total_ms": int(total_ms),
               "question": question[:200], "sources": sources or [],
               "needs_verify": bool(needs_verify), "has_flaw": bool(flaw),
               "answer": answer, "opener": opener, "script": script, "stance": stance,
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

    def gate(self, utt_id, tier, ttfc_ms, total_ms, skipped):
        """记一次门控判定。skipped=True 表示这次判定直接省掉了整卡生成。"""
        rec = {"kind": "gate", "utt_id": utt_id, "tier": tier or "",
               "ttfc_ms": int(ttfc_ms), "total_ms": int(total_ms), "skipped": bool(skipped)}
        self.gate_recs.append(rec)
        self._w(rec)

    def confirm(self, utt_id, label=""):
        """✓ 确认当前判断正确 = 一条正样本校准（与 label/fix 的负样本纠正配对）。"""
        self._w({"kind": "confirm", "utt_id": int(utt_id), "label": label})

    def rescue(self, utt_id, was_gated, tier=""):
        """人工点「是对方问的 → 出卡」救回一句。was_gated=True 说明这句曾被门控判为 T3
        跳过——那才是门控真正的净漏卡，是决定能不能开 on 的唯一依据。"""
        rec = {"kind": "rescue", "utt_id": utt_id, "was_gated": bool(was_gated), "tier": tier}
        self.rescues.append(rec)
        self._w(rec)

    def label(self, utt_id, needs_response, cue="", text=""):
        """人工在左栏点「答 / 不是问题」= 一条真值标注。

        这不是"卡片有没有被采纳"（ADR-0011 明令不测那个），而是**对输入本身的判定**：
        这句到底需不需要你回应。开会时顺手点一下就攒下评测集，不用事后补标。
        """
        rec = {"kind": "label", "utt_id": int(utt_id), "needs_response": bool(needs_response),
               "cue": cue, "text": (text or "")[:200]}
        self.labels.append(rec)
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
            "labeled": len(self.labels),
            "rescued": len(self.rescues),
            "rescued_after_gate": sum(1 for r in self.rescues if r["was_gated"]),
            "gate": {"calls": len(self.gate_recs),
                     "t3": sum(1 for g in self.gate_recs if g["tier"] == "T3"),
                     "skipped": sum(1 for g in self.gate_recs if g["skipped"]),
                     "unknown": sum(1 for g in self.gate_recs if not g["tier"])},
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

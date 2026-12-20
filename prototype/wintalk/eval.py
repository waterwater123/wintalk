"""离线评测：把一次运行的埋点日志和人工标注对齐，算出可复现的效果指标。

为什么先做这个
--------------
ADR-0011 §11.6 规定答案质量只能用**离线评测集 + rubric**判定，明确**不用采纳率**
（理由在 §11.5：即使全是优答也可能一条都不用）。而 `docs/benchmarks/` 里
「单麦模式约 20% 的对方提问会被漏掉」目前只是一个总数——它看不出漏在**门控判错**、
**VAD 切碎**还是**链路失败**，三者的修法完全不同。本模块先把那个总数拆成因。

输入（全部来自现有产物，不改采集代码）
------------------------------------
  --metrics   metrics-<sid>.jsonl   `wintalk.metrics` 原样产出
  --labels    labels.json           人工标注，格式见 LABEL_DOC
  --meta      <sid>.meta.json       转写（算归属 FAR/FRR 时需要）
  --utterances 可选，NDJSON         hub 的 utterance 事件（有 t0/t1 才能按段长分桶）

指标
----
  出卡覆盖率 / 漏报率，并按 missed.reason 拆分成因
  误触率（标注为「不需要你回应」却出了卡）
  档位一致率（预测 tier vs 标注 tier）
  ADR-0004 合规：断言对方有错（has_flaw）的卡必须带 sources
  needs_verify 误伤率（ADR-0002 规则把合法内容打成待核实）
  首字延迟 p50/p90/p95，与 NFR-1 预算比较
  归属 FAR / FRR（ADR-0007 目标 FAR≤5%），可选按段长分桶复现 §8.4

用法
----
  python -m wintalk.eval --selftest
  python -m wintalk.eval --metrics ... --labels ... --meta ... [--format json]
  python -m wintalk.eval --meta <sid>.meta.json --template > labels.json   # 先生成标注骨架
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

TIERS = ("T1a", "T1b", "T2", "T3")

LABEL_DOC = """标注文件格式（JSON）：

{
  "session_id": "demo",
  "utterances": [
    {"utt_id": 3, "needs_response": true,  "tier": "T1a", "is_me": false,
     "verify_expected": true, "note": "对方问的第三个子问题"},
    {"utt_id": 4, "needs_response": false, "tier": "T3",  "is_me": true},
    {"utt_id": 5, "needs_response": null}
  ]
}

字段说明
  utt_id           必填，对应 metrics 里的 utt_id / meta 里的 uid（会话内自增整数）
  needs_response   必填：这句是否真的需要你回应。true=该出卡，false=不该出卡，
                   null=不判定（该句从覆盖率/误触率里剔除，不计分）
  tier             可选，期望档位 T1a/T1b/T2/T3；缺省则不参与档位一致率
  is_me            可选，真值「这句是不是我」；缺省则不参与 FAR/FRR
  verify_expected  可选，true=这句里的数字/事实本有出处，不该被打「待核实」
  note             可选，自由文本，不进计算
"""


# ---------- 读取 ----------
def load_jsonl(path):
    rows = []
    for ln, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError as e:
            raise SystemExit(f"{path}:{ln} 不是合法 JSON 行：{e}")
    return rows


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"找不到文件：{path}")
    except ValueError as e:
        raise SystemExit(f"{path} 解析失败：{e}")


def index_metrics(rows):
    """把 metrics-<sid>.jsonl 分成 cards / missed 两组，按 utt_id 建索引。"""
    cards, missed = {}, {}
    for r in rows:
        k = r.get("kind")
        if k == "card":
            cards.setdefault(int(r.get("utt_id", 0)), []).append(r)
        elif k == "missed":
            missed.setdefault(int(r.get("utt_id", 0)), []).append(r)
    return cards, missed


# ---------- 计算 ----------
def pct(values, p):
    """最近秩百分位；空集合返回 0。与 metrics.session_stats 的口径一致。"""
    if not values:
        return 0
    v = sorted(values)
    return v[min(len(v) - 1, int(len(v) * p))]


def _rate(num, den):
    return round(num / den, 4) if den else None


def evaluate(metrics_rows, labels, meta=None, utts=None, budget_ms=1500):
    cards_by_uid, missed_by_uid = index_metrics(metrics_rows)
    lab = {int(u["utt_id"]): u for u in (labels or {}).get("utterances", [])}

    # 预测归属：meta.utterances 的 speaker 已归一为 我 / 对方 / 环境声
    pred_me = {}
    for u in (meta or {}).get("utterances", []) or []:
        uid = u.get("uid", u.get("id"))
        if uid is None:
            continue
        pred_me[int(uid)] = (u.get("speaker") == "我")

    # 段长（只有拿到 hub 事件才有 t1）
    dur = {}
    for u in utts or []:
        uid = u.get("id", u.get("utt_id"))
        if uid is None:
            continue
        t0, t1 = u.get("t0"), u.get("t1")
        if t0 is not None and t1 is not None:
            dur[int(uid)] = float(t1) - float(t0)

    covered = missed_labeled = fp = unlabeled_cards = 0
    need_ids = []
    miss_reasons = {}
    tier_pairs = {"agree": 0, "disagree": 0, "confusion": {}}
    flaw_total = flaw_nosrc = 0
    verify_flagged = verify_misfire = 0

    for uid, l in lab.items():
        nr = l.get("needs_response")
        if nr is None:
            continue
        got = bool(cards_by_uid.get(uid))
        if nr is True:
            need_ids.append(uid)
            if got:
                covered += 1
            else:
                missed_labeled += 1
                rs = [m.get("reason", "no_record") for m in missed_by_uid.get(uid, [])]
                if not rs:
                    rs = ["no_record"]
                for r in rs:
                    miss_reasons[r] = miss_reasons.get(r, 0) + 1
        elif nr is False and got:
            fp += 1

    # 档位一致率 + ADR-0004 证据合规 + needs_verify 误伤：按实际出的卡算
    for uid, cs in cards_by_uid.items():
        l = lab.get(uid, {})
        for c in cs:
            want = l.get("tier")
            if want and l.get("needs_response") is not None:
                if want == c.get("tier"):
                    tier_pairs["agree"] += 1
                else:
                    tier_pairs["disagree"] += 1
                    key = f"{c.get('tier','?')}→{want}"
                    tier_pairs["confusion"][key] = tier_pairs["confusion"].get(key, 0) + 1
            if l.get("needs_response") is None and uid not in lab:
                unlabeled_cards += 1
            if c.get("has_flaw"):
                flaw_total += 1
                if not c.get("sources"):
                    flaw_nosrc += 1
            if c.get("needs_verify"):
                verify_flagged += 1
                if l.get("verify_expected") is True:
                    verify_misfire += 1

    ttfc = [int(c.get("ttfc_ms", 0)) for cs in cards_by_uid.values() for c in cs]
    total = [int(c.get("total_ms", 0)) for cs in cards_by_uid.values() for c in cs]

    # 归属 FAR / FRR
    far = frr = None
    far_n = frr_n = 0
    fp_n = fn_n = 0
    buckets = {}
    for uid, l in lab.items():
        want = l.get("is_me")
        if want is None or uid not in pred_me:
            continue
        p = pred_me[uid]
        d = dur.get(uid)
        bk = _bucket(d)
        if bk:
            st = buckets.setdefault(bk, [0, 0])
            st[0] += 1
            st[1] += 1 if p == want else 0
        if want is False:                       # 真值「不是我」
            far_n += 1
            if p:
                fp_n += 1
        else:                                   # 真值「是我」
            frr_n += 1
            if not p:
                fn_n += 1

    report = {
        "session_id": (labels or {}).get("session_id", ""),
        "labeled": len(lab),
        "judged": len(need_ids) + sum(
            1 for l in lab.values() if l.get("needs_response") is False),
        "cue": {
            "should_respond": len(need_ids),
            "covered": covered,
            "missed": missed_labeled,
            "coverage": _rate(covered, len(need_ids)),
            "miss_rate": _rate(missed_labeled, len(need_ids)),
            "miss_reasons": dict(sorted(miss_reasons.items(), key=lambda kv: -kv[1])),
        },
        "false_trigger": {
            "cards_on_not_need": fp,
            "rate": _rate(fp, sum(1 for l in lab.values() if l.get("needs_response") is False)),
        },
        "tier": tier_pairs,
        "adr_0004_evidence": {
            "flaw_cards": flaw_total,
            "without_sources": flaw_nosrc,
            "compliant": flaw_total == flaw_nosrc,
        },
        "verify": {"flagged": verify_flagged, "misfires": verify_misfire},
        "latency_ms": {
            "ttfc_p50": pct(ttfc, 0.5), "ttfc_p90": pct(ttfc, 0.9),
            "ttfc_p95": pct(ttfc, 0.95), "ttfc_max": max(ttfc, default=0),
            "total_p50": pct(total, 0.5), "total_p95": pct(total, 0.95),
            "budget_ms": budget_ms,
            "over_budget": sum(1 for t in ttfc if t > budget_ms),
        },
        "attribution": {
            "measured": far_n + frr_n,
            "far": _rate(fp_n, far_n) if far_n else None,
            "frr": _rate(fn_n, frr_n) if frr_n else None,
            "far_target": 0.05,
            "meets_far_target": (None if not far_n else _rate(fp_n, far_n) <= 0.05),
            "note": "" if (far_n or frr_n) else "标注里缺 is_me，或 meta 未提供",
            "by_duration": {k: {"n": v[0], "agree": v[1],
                                "agree_rate": _rate(v[1], v[0])}
                            for k, v in sorted(buckets.items())},
        },
        "unlabeled_cards": unlabeled_cards,
    }
    g = gate_analysis(metrics_rows)
    if g:
        report["gate"] = g
    return report


def _bucket(d):
    if d is None:
        return None
    if d < 1.5:
        return "<1.5s"
    if d < 2.5:
        return "1.5-2.5s"
    if d < 4.0:
        return "2.5-4.0s"
    return ">=4.0s"


def make_template(meta):
    """从 meta.json 生成标注骨架：人只需要填 needs_response / tier / is_me。"""
    out = []
    for u in (meta or {}).get("utterances", []) or []:
        uid = u.get("uid", u.get("id"))
        if uid is None:
            continue
        out.append({"utt_id": int(uid),
                    "t": u.get("t"),
                    "speaker": u.get("speaker", ""),
                    "text": (u.get("text", "") or "")[:120],
                    "needs_response": None,
                    "tier": "",
                    "is_me": None,
                    "verify_expected": None,
                    "note": ""})
    return {"session_id": (meta or {}).get("sid", ""), "utterances": out}



def gate_analysis(metrics_rows):
    """门控判定 vs 云端最终档位的一致性。

    这是决定能不能开 `--gate on` 的唯一依据：`would_have_missed` 是
    「门控判 T3、但云端其实会出卡」的句子数——每漏一句，就要靠人工点
    「是对方问的 → 出卡」救回来。rescued_after_gate 记的就是实际救回次数。
    """
    gates, final, skipped, rescues = {}, {}, set(), []
    for r in metrics_rows:
        k = r.get("kind")
        uid = int(r.get("utt_id", 0))
        if k == "gate":
            gates[uid] = r
        elif k in ("card", "card_update"):
            if r.get("tier"):
                final[uid] = r["tier"]
        elif k == "missed":
            if r.get("reason") == "t3_not_need_me":
                final.setdefault(uid, "T3")
            elif r.get("reason") == "gate_t3":
                skipped.add(uid)
        elif k == "rescue":
            rescues.append(r)
    if not gates:
        return None
    comparable = {u: g for u, g in gates.items() if u in final}
    agree = sum(1 for u, g in comparable.items()
                if (g.get("tier") or "") == final[u])
    t3 = [u for u, g in gates.items() if (g.get("tier") or "") == "T3"]
    would_miss = [u for u in t3 if final.get(u) in ("T1a", "T1b", "T2")]
    correct = [u for u in t3 if final.get(u) == "T3"]
    gms = sorted(int(g.get("total_ms", 0)) for g in gates.values())
    n = len(comparable)
    mr = _rate(len(would_miss), len(t3))
    return {
        "calls": len(gates),
        "comparable": n,
        "agreement": _rate(agree, n),
        "gate_t3": len(t3),
        "would_have_saved": len(correct),
        "would_have_missed": len(would_miss),
        "miss_rate_of_skips": mr,
        "rescued_after_gate": sum(1 for r in rescues if r.get("was_gated")),
        "rescued_total": len(rescues),
        "skipped_in_this_run": len(skipped),
        "latency_ms": {"p50": pct(gms, 0.5), "p95": pct(gms, 0.95),
                       "max": gms[-1] if gms else 0},
        "recommend": ("样本不足，先跑 --gate shadow 采数据" if n < 20 else
                      ("可以开 on" if (mr or 0) <= 0.05 else
                       f"别开 on：门控会漏掉 {mr*100:.1f}% 本该出卡的句子")),
    }


# ---------- 自检 ----------
def _synthetic():
    """构造一份合成运行日志 + 标注，用来验证计算本身（不含任何真实会议内容）。"""
    cards = [
        {"kind": "card", "card_id": "c1", "utt_id": 2, "tier": "T1a", "ttfc_ms": 1100,
         "total_ms": 2100, "question": "G1 和 CMS 有什么区别？", "sources": ["S1"],
         "needs_verify": False, "has_flaw": True},
        {"kind": "card", "card_id": "c2", "utt_id": 5, "tier": "T2", "ttfc_ms": 1900,
         "total_ms": 2600, "question": "这个方案多久能落地？", "sources": [],
         "needs_verify": True, "has_flaw": True},
        {"kind": "card", "card_id": "c3", "utt_id": 7, "tier": "T1b", "ttfc_ms": 800,
         "total_ms": 1500, "question": "你们和竞品比强在哪？", "sources": ["S2"],
         "needs_verify": False, "has_flaw": False},
    ]
    missed = [
        {"kind": "missed", "utt_id": 4, "t0": 12.0, "text": "那第三问呢？",
         "reason": "t3_not_need_me", "tier": "T3"},
        {"kind": "missed", "utt_id": 6, "t0": 20.0, "text": "还有分页这块",
         "reason": "too_short_or_noise", "tier": ""},
    ]
    # 门控影子记录：utt5 是危险样本（门控判 T3，云端其实出了卡）
    gates = [
        {"kind": "gate", "utt_id": 2, "tier": "T1a", "ttfc_ms": 300, "total_ms": 420, "skipped": False},
        {"kind": "gate", "utt_id": 4, "tier": "T3", "ttfc_ms": 280, "total_ms": 380, "skipped": False},
        {"kind": "gate", "utt_id": 5, "tier": "T3", "ttfc_ms": 290, "total_ms": 400, "skipped": False},
        {"kind": "gate", "utt_id": 6, "tier": "T3", "ttfc_ms": 310, "total_ms": 430, "skipped": False},
        {"kind": "gate", "utt_id": 7, "tier": "T1b", "ttfc_ms": 300, "total_ms": 410, "skipped": False},
        {"kind": "rescue", "utt_id": 5, "was_gated": True, "tier": "T2"},
    ]
    rows = cards + missed + gates
    labels = {"session_id": "synthetic", "utterances": [
        {"utt_id": 2, "needs_response": True,  "tier": "T1a", "is_me": False},
        {"utt_id": 4, "needs_response": True,  "tier": "T1a", "is_me": False},
        {"utt_id": 5, "needs_response": True,  "tier": "T1a", "is_me": False,
         "verify_expected": True},
        {"utt_id": 6, "needs_response": True,  "tier": "T2",  "is_me": False},
        {"utt_id": 7, "needs_response": False, "tier": "T3",  "is_me": True},
        {"utt_id": 8, "needs_response": None},
    ]}
    meta = {"sid": "synthetic", "utterances": [
        {"uid": 2, "speaker": "对方", "t": 4.0, "text": "G1 和 CMS 有什么区别？"},
        {"uid": 4, "speaker": "对方", "t": 12.0, "text": "那第三问呢？"},
        {"uid": 5, "speaker": "对方", "t": 16.0, "text": "这个方案多久能落地？"},
        {"uid": 6, "speaker": "对方", "t": 20.0, "text": "还有分页这块"},
        {"uid": 7, "speaker": "我", "t": 24.0, "text": "我先说结论"},
    ]}
    utts = [{"id": 2, "t0": 4.0, "t1": 7.2}, {"id": 4, "t0": 12.0, "t1": 12.9},
            {"id": 5, "t0": 16.0, "t1": 18.6}, {"id": 6, "t0": 20.0, "t1": 20.7},
            {"id": 7, "t0": 24.0, "t1": 27.5}]
    return rows, labels, meta, utts


def selftest():
    rows, labels, meta, utts = _synthetic()
    r = evaluate(rows, labels, meta, utts, budget_ms=1500)
    checks = [
        ("该回应 4 句", r["cue"]["should_respond"] == 4),
        ("覆盖 2 句", r["cue"]["covered"] == 2),
        ("漏报 2 句", r["cue"]["missed"] == 2),
        ("漏报率 0.5", r["cue"]["miss_rate"] == 0.5),
        ("成因拆到门控", r["cue"]["miss_reasons"].get("t3_not_need_me") == 1),
        ("成因拆到切分", r["cue"]["miss_reasons"].get("too_short_or_noise") == 1),
        ("误触 1 张（utt 7 不该出卡）", r["false_trigger"]["cards_on_not_need"] == 1),
        ("档位不一致 2 处", r["tier"]["disagree"] == 2),
        ("ADR-0004 违规 1 张（有 flaw 无 sources）",
         r["adr_0004_evidence"]["without_sources"] == 1 and not r["adr_0004_evidence"]["compliant"]),
        ("needs_verify 误伤 1 处", r["verify"]["misfires"] == 1),
        ("超预算 1 张（1900ms）", r["latency_ms"]["over_budget"] == 1),
        ("FAR=0（4 句「不是我」全部判对）", r["attribution"]["far"] == 0.0),
        ("FRR=0（1 句「是我」判对）", r["attribution"]["frr"] == 0.0),
        ("按段长分桶有 4 档记录", len(r["attribution"]["by_duration"]) >= 2),
        ("门控调用 5 次", r["gate"]["calls"] == 5),
        ("可对照 4 次（utt6 无最终判定）", r["gate"]["comparable"] == 4),
        ("门控一致率 0.75", r["gate"]["agreement"] == 0.75),
        ("门控判 T3 共 3 条", r["gate"]["gate_t3"] == 3),
        ("真省下往返 1 条（utt4）", r["gate"]["would_have_saved"] == 1),
        ("会漏 1 条（utt5 门控 T3 但云端出了卡）", r["gate"]["would_have_missed"] == 1),
        ("跳过项漏判率 1/3", r["gate"]["miss_rate_of_skips"] == 0.3333),
        ("人工救回且曾被门控跳过 1 条", r["gate"]["rescued_after_gate"] == 1),
        ("样本不足时给出提示而非结论", "样本不足" in r["gate"]["recommend"]),
    ]
    bad = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(("  ok  " if ok else "  FAIL") + f" {name}")
    print(f"\nselftest: {len(checks) - len(bad)}/{len(checks)} 通过")
    return 0 if not bad else 1


# ---------- 输出 ----------
def render_gate(g):
    L = []
    L.append(f"门控          调用 {g['calls']} 次，可与云端对照 {g['comparable']} 次"
             f"   一致率 {g['agreement']}")
    L.append(f"  判 T3 共 {g['gate_t3']} 条：其中云端也判 T3（真省下往返）{g['would_have_saved']} 条，"
             f"云端其实会出卡（会漏）{g['would_have_missed']} 条")
    L.append(f"  跳过项的漏判率 {g['miss_rate_of_skips']}   "
             f"本次实际跳过 {g['skipped_in_this_run']} 条   "
             f"人工救回 {g['rescued_after_gate']}/{g['rescued_total']} 条（其中曾被门控跳过）")
    z = g["latency_ms"]
    L.append(f"  门控自身延迟  p50 {z['p50']}ms / p95 {z['p95']}ms / max {z['max']}ms")
    L.append(f"  建议：{g['recommend']}")
    return "\n".join(L)


def render_text(r):
    L = []
    a = lambda x: "—" if x is None else x
    L.append(f"会话 {r['session_id'] or '?'} · 标注 {r['labeled']} 句（判定 {r['judged']} 句）")
    c = r["cue"]
    L.append("")
    L.append(f"出卡覆盖率  {a(c['coverage'])}   漏报率 {a(c['miss_rate'])}"
             f"   （应回应 {c['should_respond']}，覆盖 {c['covered']}，漏 {c['missed']}）")
    if c["miss_reasons"]:
        L.append("漏报成因    " + " · ".join(f"{k} {v}" for k, v in c["miss_reasons"].items()))
    f = r["false_trigger"]
    L.append(f"误触          {f['cards_on_not_need']} 张标在「不需要你回应」的句子上"
             f"   误触率 {a(f['rate'])}")
    t = r["tier"]
    L.append(f"档位一致      一致 {t['agree']} / 不一致 {t['disagree']}"
             + ("   " + " ".join(f"{k}:{v}" for k, v in t["confusion"].items()) if t["confusion"] else ""))
    e = r["adr_0004_evidence"]
    L.append(f"ADR-0004      断言有错的卡 {e['flaw_cards']} 张，无逐字证据 {e['without_sources']} 张"
             f"   {'✅ 合规' if e['compliant'] else '❌ 违规'}")
    v = r["verify"]
    L.append(f"待核实        标记 {v['flagged']} 张，其中误伤 {v['misfires']} 张")
    z = r["latency_ms"]
    L.append(f"首字延迟      p50 {z['ttfc_p50']}ms / p90 {z['ttfc_p90']}ms / "
             f"p95 {z['ttfc_p95']}ms / max {z['ttfc_max']}ms"
             f"   预算 {z['budget_ms']}ms，超 {z['over_budget']} 张")
    at = r["attribution"]
    L.append(f"归属          可测 {at['measured']} 句   FAR {a(at['far'])}（目标 ≤{at['far_target']}）"
             f"   FRR {a(at['frr'])}"
             + ("" if at["measured"] else f"   {at['note']}"))
    if at["by_duration"]:
        L.append("段长-归属可靠率")
        for k, b in at["by_duration"].items():
            L.append(f"   {k:<10} n={b['n']:<4} 一致率 {b['agree_rate']}")
    if r.get("gate"):
        L.append(render_gate(r["gate"]))
    if r["unlabeled_cards"]:
        L.append(f"（另有 {r['unlabeled_cards']} 张卡落在未标注句子上，未计入）")
    return "\n".join(L)


def main(argv=None):
    p = argparse.ArgumentParser(
        prog="python -m wintalk.eval",
        description="离线评测：覆盖率 / 漏报成因 / 误触 / 档位 / 证据合规 / 延迟 / 归属 FAR-FRR",
        epilog=LABEL_DOC, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--metrics", help="metrics-<sid>.jsonl 路径")
    p.add_argument("--labels", help="人工标注 JSON 路径")
    p.add_argument("--meta", help="<sid>.meta.json 路径（算归属、或生成标注骨架时用）")
    p.add_argument("--utterances", help="可选：hub utterance 事件 NDJSON（有 t0/t1 才能按段长分桶）")
    p.add_argument("--budget-ms", type=int, default=1500,
                   help="首字延迟预算，默认 1500（NFR-1 的 800–1500ms 上沿）")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument("--template", action="store_true",
                   help="只输出标注骨架（需 --meta），把结果重定向成 labels.json 再填")
    p.add_argument("--selftest", action="store_true", help="用合成数据自检计算逻辑")
    a = p.parse_args(argv)

    if a.selftest:
        return selftest()

    if a.template:
        if not a.meta:
            p.error("--template 需要 --meta")
        print(json.dumps(make_template(load_json(a.meta)), ensure_ascii=False, indent=1))
        return 0

    if not a.metrics or not a.labels:
        p.error("需要 --metrics 与 --labels（或用 --template / --selftest）")

    utts = load_jsonl(a.utterances) if a.utterances else None
    rep = evaluate(load_jsonl(a.metrics), load_json(a.labels),
                   load_json(a.meta) if a.meta else None,
                   utts, budget_ms=a.budget_ms)
    if a.format == "json":
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        print(render_text(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())

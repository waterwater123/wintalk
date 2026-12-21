"""把一场会议录音按**说话人**重新分析一遍。

用法：
  python tools/analyze_meeting.py <会议录音.wav|m4a> [--template 我的声音.wav] [--truth 转写.md]

输出：
  1) 聚出几个说话人（簇），每个簇：时长、占比、代表句子
  2) 用你的声纹模板判定哪个簇是"我"
  3) 若给了 --truth（带说话人标签的转写，如 "mo 00:00:12 ..."），
     自动对齐文字，算出每个簇对应谁、以及"区分我 vs 别人"的准确率

为什么按簇判、而不是按句判：
    短句（1–2 秒）的声纹相似度天然低（同一人 1 秒只有 0.238），
    逐句比阈值必然误判；簇中心（几十秒上百秒平均）稳定得多。
"""
import argparse
import difflib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wintalk.voiceprint import SR, load_campplus  # noqa: E402

CLUSTER_THRESHOLDS = (0.18, 0.22, 0.26)


# ---------------- 音频 ----------------
def read_audio(path):
    p = Path(path)
    if p.suffix.lower() in (".wav", ".wave"):
        import wave
        w = wave.open(str(p), "rb")
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        if w.getnchannels() > 1:
            x = x.reshape(-1, w.getnchannels()).mean(axis=1)
    else:
        out = Path("/tmp/_analyze_tmp.wav")
        subprocess.run(["ffmpeg", "-y", "-i", str(p), "-ac", "1", "-ar", str(SR), str(out)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import wave
        w = wave.open(str(out), "rb")
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if sr != SR:
        step = max(1, sr // SR)
        x = x[: len(x) // step * step].reshape(-1, step).mean(axis=1)
    return x


def segment(x, min_len=0.8, max_len=12.0, sil=0.30):
    win = int(SR * 0.02)
    n = len(x) // win
    if n < 5:
        return []
    env = np.sqrt((x[: n * win].reshape(n, win) ** 2).mean(axis=1))
    thr = max(float(np.percentile(env, 40)) * 2.2, 0.006)
    voiced = env > thr
    segs = []
    i = 0
    while i < n:
        if voiced[i]:
            j = i
            gap = 0
            while j < n:
                if voiced[j]:
                    gap = 0
                else:
                    gap += 1
                    if gap * 0.02 >= sil:
                        break
                j += 1
            a, b = i * win, min(j * win, len(x))
            if (b - a) / SR >= min_len:
                segs.append((a / SR, b / SR, x[a:b][: int(max_len * SR)]))
            i = j + 1
        else:
            i += 1
    return segs


# ---------------- 聚类（复用产品的归属引擎，保证离线和在线一致） ----------------
def cluster(E, thr, refs=None):
    """用产品里的 Attributor（增量聚类 + 簇中心判身份）。返回 (labels, members, att)。"""
    from wintalk.attribution import Attributor
    att = Attributor()
    if refs:
        att.set_me_refs(refs)
    for i, v in enumerate(E):
        att.add(v, 1.0, uid=i)
    att.resolve()
    lab = np.zeros(len(E), dtype=int)
    for c in att.clusters:
        for u in c.uids:
            lab[u] = c.id
    members = {c.id: list(c.uids) for c in att.clusters}
    return lab, members, att


# ---------------- 本地 ASR ----------------
def asr_transcribe(segs, models_dir):
    """用本地 sherpa paraformer 转写每段（只在需要跟真值对齐时跑）。"""
    try:
        from wintalk.asr import build_recognizer
    except Exception as e:
        print("ASR 不可用：%s" % e)
        return [""] * len(segs)
    m = Path(models_dir)
    if not (m / "sherpa-onnx-streaming-paraformer-bilingual-zh-en").exists():
        print("找不到 ASR 模型：%s" % m)
        return [""] * len(segs)
    rec = build_recognizer(m)
    out = []
    for i, (a, b, seg) in enumerate(segs):
        try:
            st = rec.create_stream()
            for j in range(0, len(seg), 4800):
                st.accept_waveform(SR, seg[j:j + 4800])
                while rec.is_ready(st):
                    rec.decode_stream(st)
            st.accept_waveform(SR, np.zeros(int(0.6 * SR), dtype=np.float32))
            while rec.is_ready(st):
                rec.decode_stream(st)
            st.input_finished()
            while rec.is_ready(st):
                rec.decode_stream(st)
            out.append(rec.get_result(st))
        except Exception as e:
            out.append("")
        if i % 50 == 0:
            print("  ASR %d/%d" % (i, len(segs)), flush=True)
    return out


# ---------------- 真值转写 ----------------
def parse_truth(path):
    """解析 "mo 00:00:12 / 文本" 形式的转写 → [{spk,t,text}]"""
    items = []
    cur = None
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        m = re.match(r"^(\S+)\s+(\d+:\d\d:\d\d)\s*$", line.strip())
        if m:
            if cur:
                items.append(cur)
            cur = {"spk": m.group(1), "t": m.group(2), "parts": []}
            continue
        if cur is not None and line.strip():
            cur["parts"].append(line.strip())
    if cur:
        items.append(cur)

    def sec(t):
        h, m, s = t.split(":")
        return int(h) * 3600 + int(m) * 60 + int(s)

    for it in items:
        it["sec"] = sec(it["t"])
        it["text"] = "".join(it["parts"])
        it["norm"] = re.sub(r"[^一-鿿a-zA-Z0-9]", "", it["text"].lower())
    items.sort(key=lambda x: x["sec"])
    for i, it in enumerate(items):
        it["e"] = items[i + 1]["sec"] if i + 1 < len(items) else 10 ** 9
    return items


def align_truth_to_audio(truth, seg_texts, seg_times):
    """把真值说话人对齐到音频段。

    做法：**整篇文本流对齐**（不是逐段模糊匹配）。
    把"所有段拼成一条文本"和"真值所有条拼成一条文本"，做一次 difflib 全局比对，
    再把匹配上的字符块映射回 (段号, 真值条号)。
    逐段匹配会漏掉大部分（ASR 的分段和人工转写的分段根本对不上），
    全局对齐才能把同一句话的两边接上。
    """
    def norm(s):
        return re.sub(r"[^一-鿿a-zA-Z0-9]", "", (s or "").lower())

    # 段 → 拼接文本 + 字符→段号 的映射
    seg_chars = []
    seg_map = []
    for i, t in enumerate(seg_texts):
        c = norm(t)
        seg_chars.append(c)
        seg_map.extend([i] * len(c))
    A = "".join(seg_chars)
    # 真值 → 拼接文本 + 字符→条号 的映射
    tru_chars = []
    tru_map = []
    for j, it in enumerate(truth):
        c = it["norm"]
        tru_chars.append(c)
        tru_map.extend([j] * len(c))
    B = "".join(tru_chars)

    out = [None] * len(seg_texts)
    if not A or not B:
        return out
    sm = difflib.SequenceMatcher(None, A, B, autojunk=False)
    hits = {}
    for a0, b0, n in sm.get_matching_blocks():
        if n < 4:            # 太短的对齐不可信
            continue
        for k in range(n):
            si = seg_map[a0 + k]
            ti = tru_map[b0 + k]
            hits.setdefault(si, {})
            hits[si][ti] = hits[si].get(ti, 0) + 1
    for si, votes in hits.items():
        ti = max(votes, key=votes.get)
        # 至少 4 个字符对上才算数
        if votes[ti] >= 4:
            out[si] = truth[ti]["spk"]
    return out


# ---------------- 主流程 ----------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio", help="会议录音（wav/m4a/mp3）")
    ap.add_argument("--template", help="我的声音模板录音（wav/m4a/mp3）")
    ap.add_argument("--truth", help="带说话人标签的转写（md/txt）")
    ap.add_argument("--asr", action="store_true", help="同时用本地 ASR 转写（需要模型）")
    ap.add_argument("--models", default="./models", help="模型目录（--asr 时需要）")
    ap.add_argument("--out", default=None, help="输出 json 路径")
    args = ap.parse_args()

    x = read_audio(args.audio)
    print("音频 %.1fs" % (len(x) / SR))

    segs = segment(x)
    print("切出 %d 段" % len(segs))
    if not segs:
        return

    cache = str(Path.home() / ".wintalk/models/cache")
    vp_model = load_campplus(cache=cache)
    import torch

    def embed(a):
        with torch.no_grad():
            v = vp_model(a)[0].numpy()
        n_ = np.linalg.norm(v)
        return v / n_ if n_ > 0 else None

    E, keep = [], []
    for i, (a, b, s) in enumerate(segs):
        v = embed(s)
        if v is not None:
            E.append(v)
            keep.append(i)
        if i % 100 == 0:
            print("  嵌入 %d/%d" % (i, len(segs)), flush=True)
    E = np.array(E)
    segs = [segs[i] for i in keep]
    print("嵌入完成 %d 段" % len(E))

    refs = []
    if args.template:
        tx = read_audio(args.template)
        tsegs = segment(tx, min_len=1.2)
        for (a, b, s) in tsegs:
            v = embed(s)
            if v is not None:
                refs.append(v)
        print("模板（来自 %s）：%d 段" % (args.template, len(refs)))
    else:
        # 没给模板就用当前选中的声纹档案
        try:
            from wintalk.paths import data_path
            pf = data_path("voiceprints/profiles.json", write=False)
            if Path(pf).exists():
                data = json.loads(Path(pf).read_text(encoding="utf-8"))
                act = data.get("active_id")
                prof = next((x for x in data.get("profiles", []) if x["id"] == act), None)
                if prof:
                    refs = [np.asarray(r, dtype=np.float32) for r in prof.get("refs", [])]
                    print("模板（当前档案「%s」）：%d 段参考，质量 %s"
                          % (prof.get("name", "?"), len(refs), prof.get("quality")))
        except Exception as e:
            print("读当前声纹档案失败：%s" % e)

    # 用产品的簇级引擎（和线上完全一致）
    lab, members, att = cluster(E, None, refs)
    print("\n聚出 %d 个说话人簇" % len(members))

    result = {"clusters": []}
    for c in sorted(att.clusters, key=lambda x: -x.seconds):
        if c.seconds < 5:
            continue
        entry = {"id": int(c.id), "segments": int(c.parts), "seconds": round(c.seconds, 1),
                 "share": round(c.seconds / (len(x) / SR) * 100, 1),
                 "label": att.label_of(c.id),
                 "identity": c.identity,
                 "template_sim": (round(c.identity_sim, 3)
                                  if c.identity_sim is not None else None)}
        result["clusters"].append(entry)

    if args.truth:
        truth = parse_truth(args.truth)
        seg_texts = asr_transcribe(segs, args.models) if args.asr else [""] * len(segs)
        spk = align_truth_to_audio(truth, seg_texts, [s[0] for s in segs])
        byc = defaultdict(Counter)
        for i, s in enumerate(spk):
            if s:
                byc[int(lab[i])][s] += 1
        print("\n簇 → 真值说话人:")
        for c in sorted(byc, key=lambda k: -sum(byc[k].values())):
            tot = sum(byc[c].values())
            top = byc[c].most_common(1)[0]
            print("  %-10s %s   （纯度 %.0f%%）"
                  % (att.label_of(c), dict(byc[c].most_common()), 100.0 * top[1] / tot))
        result["cluster_truth"] = {str(k): dict(v) for k, v in byc.items()}
        # 纯度 = 簇内真值一致的比例（衡量"分人"分得准不准）
        tot = sum(sum(v.values()) for v in byc.values())
        cor = sum(max(v.values()) for v in byc.values())
        if tot:
            print("\n说话人聚类纯度：%.0f%%（%d/%d 条对齐样本）" % (100.0 * cor / tot, cor, tot))
            result["cluster_purity"] = round(100.0 * cor / tot, 1)

    print("\n=== 结果 ===")
    for e in result["clusters"]:
        print("  %-10s %6.1fs  %5.1f%%  %3d段  模板相似度 %s"
              % (e["label"], e["seconds"], e["share"], e["segments"],
                 e["template_sim"] if e["template_sim"] is not None else "—"))
    ps = att.people_summary()
    print("\n屋里识别出 %d 个说话人：其中判定为「我」的 %d 个，其余 %d 个"
          % (ps["total_people"] + ps["unsure_clusters"],
             ps["me_clusters"], ps["other_clusters"] + ps["unsure_clusters"]))
    if ps["me_clusters"] == 0 and refs:
        print("⚠️  没有一个簇像你的模板 —— 模板可能录成了别人的声音，或通道不一致。"
              "请用 tools/enroll_template.py 重录一份干净模板再跑。")

    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
        print("\n已写 %s" % args.out)


if __name__ == "__main__":
    main()

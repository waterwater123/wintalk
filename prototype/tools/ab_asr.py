# -*- coding: utf-8 -*-
"""ASR 链路 A/B：旧(纯流式 paraformer) vs 新(快切+SenseVoice 终稿+采纳闸)。

用法：.venv/bin/python tools/ab_asr.py <16k单声道wav> [输出json]
全本地、无云端调用。明细（含转写内容）只落 out/（不入库），stdout 只出聚合数。
指标：段数/段长分布、ASCII 碎片词、标点、疑问线索、F0 混段率、聚类↔F0 纯度、字符一致率。
"""
import sys, json, time, wave, re, difflib
from pathlib import Path
sys.path.insert(0, '/Users/arslan/work/wintalk/prototype')
import numpy as np
import sherpa_onnx
from wintalk.asr import build_recognizer, build_final_recognizer, TrackASR, SR
from wintalk.cues import question_cues
from wintalk.speaker import Clusterer

MODELS = Path('/Users/arslan/work/wintalk/prototype/models')
OUT = Path('/Users/arslan/work/wintalk/prototype/out/ab-rec24.json')

AUDIO = sys.argv[1] if len(sys.argv) > 1 else '/tmp/rec24-16k.wav'
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else OUT
w = wave.open(AUDIO)
X = np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').astype(np.float32) / 32768
print(f'audio: {len(X)/SR:.1f}s', flush=True)

# ---- F0（自相关，40ms 帧 / 20ms 步）----
def f0_frames(x):
    fl, hop = 640, 320
    out = []
    for i in range(0, len(x) - fl, hop):
        f = x[i:i+fl]
        if np.sqrt(np.mean(f*f)) < 0.01:
            continue
        f = f - f.mean()
        ac = np.correlate(f, f, 'full')[fl-1:]
        if ac[0] <= 0:
            continue
        lo, hi = int(SR/400), int(SR/70)
        seg = ac[lo:hi]
        k = int(np.argmax(seg)) + lo
        if ac[k] / ac[0] > 0.35:
            out.append(SR / k)
    return out

# ---- 声纹（sherpa campplus，与生产 CAM++ 同源 onnx）----
spk = sherpa_onnx.SpeakerEmbeddingExtractor(
    sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODELS/'campplus.onnx'), num_threads=4))
def embed(x):
    if len(x) < SR * 0.5:
        return None
    s = spk.create_stream()
    s.accept_waveform(SR, x)
    if not spk.is_ready(s):
        return None
    e = np.asarray(spk.compute(s), dtype=np.float32)
    n = np.linalg.norm(e)
    return e / n if n > 0 else None

rec = build_recognizer(MODELS)
fin = build_final_recognizer(MODELS)

def run(name, final_rec, fast):
    segs = []
    def on_utt(track, t0, t1, text, samples, uid):
        f0s = f0_frames(samples)
        segs.append({'t0': round(t0,2), 't1': round(t1,2), 'text': text,
                     'f0': [round(v,1) for v in f0s], 'emb': embed(samples)})
    t = TrackASR('sys', rec, MODELS/'silero_vad_v5.onnx', on_utt,
                 final_rec=final_rec, fast_question=fast)
    t0 = time.perf_counter()
    for i in range(0, len(X), 1600):
        t.feed(X[i:i+1600])
    wall = time.perf_counter() - t0
    print(f'{name}: {len(segs)} segs, wall {wall:.1f}s (RTF {wall/(len(X)/SR):.3f}), fast_flushes={t.fast_flushes}', flush=True)
    return segs, wall, t.fast_flushes

old, wall_old, _ = run('OLD', None, False)
new, wall_new, ff = run('NEW', fin, True)

# ---- F0 双峰定标 ----
allf0 = [v for s in new for v in s['f0']]
hist, edges = np.histogram(allf0, bins=60, range=(70, 350))
peaks = sorted(np.argsort(hist)[-6:])
print('F0 top bins:', [(round(edges[i]), int(hist[i])) for i in peaks], flush=True)
LOW_HI, HIGH_LO = 150, 165   # 与 benchmark §4.2 一致（男 p90=145 / 女 p10=160）

def f0_label(s):
    f = s['f0']
    lo = sum(1 for v in f if 70 <= v <= LOW_HI)
    hi = sum(1 for v in f if v >= HIGH_LO)
    n = lo + hi
    if n < 4:
        return 'short', lo, hi
    if lo >= 3 and hi >= 3 and min(lo, hi) / n >= 0.15:
        return 'mixed', lo, hi
    if lo / n >= 0.85:
        return 'low', lo, hi
    if hi / n >= 0.85:
        return 'high', lo, hi
    return 'ambig', lo, hi

def stats(segs, name):
    lens = [s['t1'] - s['t0'] for s in segs]
    txt = ''.join(s['text'] for s in segs)
    toks = re.findall(r'[A-Za-z]+', txt)
    frag = sum(1 for t in toks if len(t) <= 2)
    labels = [f0_label(s) for s in segs]
    mixed = sum(1 for l in labels if l[0] == 'mixed')
    judged = [l for l in labels if l[0] in ('low','high','mixed')]
    cues = sum(1 for s in segs if question_cues(s['text']))
    punct = sum(txt.count(c) for c in '，。？！、；：')
    # 聚类 ↔ F0 一致率（仅 low/high 明确段）
    cl = Clusterer()
    for s in segs:
        s['cid'] = cl.add(s['emb'], s['t1']-s['t0']) if s['emb'] is not None else None
    from collections import Counter, defaultdict
    votes = defaultdict(Counter)
    for s, l in zip(segs, labels):
        if l[0] in ('low','high') and s['cid'] is not None:
            votes[s['cid']][l[0]] += 1
    cmap = {c: v.most_common(1)[0][0] for c, v in votes.items()}
    ok = tot = 0
    for s, l in zip(segs, labels):
        if l[0] in ('low','high') and s['cid'] is not None and s['cid'] in cmap:
            tot += 1
            ok += (cmap[s['cid']] == l[0])
    r = {'name': name, 'segs': len(segs), 'len_median': round(float(np.median(lens)),2),
         'len_p90': round(float(np.percentile(lens,90)),2),
         'over10s_pct': round(100*sum(1 for l in lens if l>10)/len(segs),1),
         'forced_cut_like': sum(1 for l in lens if l >= 4.9),
         'chars': len(txt), 'ascii_tokens': len(toks), 'frag_tokens_le2': frag,
         'punct': punct, 'cue_segs': cues,
         'mixed_pct': round(100*mixed/max(1,len(judged)),1),
         'f0_judged': len(judged), 'cluster_f0_agree_pct': round(100*ok/max(1,tot),1),
         'cluster_agree_n': tot, 'clusters': len(cmap)}
    print(json.dumps(r, ensure_ascii=False), flush=True)
    return r

ro, rn = stats(old, 'OLD'), stats(new, 'NEW')
agree = difflib.SequenceMatcher(None, ''.join(s['text'] for s in old), ''.join(s['text'] for s in new)).ratio()
print(f'char_agreement OLD vs NEW: {agree*100:.1f}%', flush=True)

# 明细（含真实内容）只落本机 out/，不入库
detail = {'audio': AUDIO, 'old': [{k:v for k,v in s.items() if k!='emb'} for s in old],
          'new': [{k:v for k,v in s.items() if k!='emb'} for s in new],
          'stats': [ro, rn], 'char_agreement': agree, 'fast_flushes': ff,
          'wall': {'old': wall_old, 'new': wall_new}}
OUT.write_text(json.dumps(detail, ensure_ascii=False, indent=1), encoding='utf-8')
print('detail ->', OUT, flush=True)

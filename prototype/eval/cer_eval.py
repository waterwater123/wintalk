"""ASR 字错率(CER)评测：以参考转写为标准答案，算 WinTalk 识别的 CER。
用法: python cer_eval.py <参考转写.md> <会话.meta.json> [--cut HH:MM:SS]
参考转写格式: 'speaker  HH:MM:SS\\n文本' 块（speaker 名）。--cut 截到某时间点（去掉无关后段）。
注: 参考若干本身是 ASR，结果为近似差异率；聚合未逐句对齐，分段差异会略抬高。
"""
import re, json, sys, argparse
import Levenshtein

def norm(s):
    return ''.join(re.findall(r'[一-鿿a-z0-9]', s.lower()))

def parse_ref(path, cut):
    t = open(path).read()
    blocks = re.split(r'\n(?=(?:[A-Za-z一-鿿]+\d?|发言人\s*\d)\s+\d\d:\d\d:\d\d)', t)
    parts = []
    for b in blocks:
        m = re.match(r'(\S+)\s+(\d\d:\d\d:\d\d)\s*\n?(.*)', b, re.S)
        if not m: continue
        sp, ts, txt = m.group(1), m.group(2), m.group(3)
        if cut and ts >= cut: break
        txt = re.sub(r'发言人\s*\d\s+\d\d:\d\d:\d\d', '', txt)
        parts.append(txt)
    return norm(''.join(parts))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('ref'); ap.add_argument('meta'); ap.add_argument('--cut', default='')
    a = ap.parse_args()
    ref = parse_ref(a.ref, a.cut)
    d = json.load(open(a.meta))
    hyp = norm(''.join(u['text'] for u in d['utterances']))
    dist = Levenshtein.distance(hyp, ref)
    print(f'参考字数 {len(ref)} | 识别字数 {len(hyp)} | 编辑距离 {dist}')
    print(f'CER = {dist/max(len(ref),1):.1%}  (相似度 {1-dist/max(len(ref),1):.1%})')

if __name__ == '__main__':
    main()

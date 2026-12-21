"""录一段**干净**的"我的声音"模板（单独录音，不开会、不用会议室的麦）。

为什么需要单独录：
    之前在会议室录模板时，别人插了一句话，那句混进模板里 →
    模板变成了"半个我 + 半个对方" → 后面每一句都判错
    （实测：363 段里 258 段被判成"我"，实际上屋里 4 个人）。
    声纹模板必须是**只有你一个人**、**只有你的声音**的样本。

用法（三选一）：
  1) 用系统自带录音机录一段 m4a/wav（≥30 秒，只你一人说话），然后：
       python tools/enroll_template.py <录音文件>
  2) 直接在本脚本里录（需要麦克风权限）：
       python tools/enroll_template.py --record
  3) 只想要提示语句：
       python tools/enroll_template.py --prompts

录的时候请照着提示句念（脚本会一句一句给，念完一句按回车）：
  · 安静房间，**只有你一个人**，别人不要插话
  · 用**开会时实际用的那只麦**（同一支麦/同一个滤波器，模板和会议音频才可比）
  · 不要戴耳机（耳机的麦和桌麦是两条完全不同的通道，声纹会失配）
  · 语速、语气按平时开会的样子，不要念稿腔
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wintalk.paths import data_path                   # noqa: E402
from wintalk.voiceprint import SR, Voiceprint, load_campplus  # noqa: E402

# 提示句：覆盖不同语速/语调/音高，长短句交替（声纹模型靠这些抓音色稳定性）
TEMPLATE_PROMPTS = [
    "这个方案我们内部已经讨论过几轮了，主要的风险在交付节奏上。",
    "如果需要压到四周交付，前提是需求范围在项目启动前冻结。",
    "我觉得可以先确认口径，再往下谈具体的排期。",
    "这个数字我回去核对一下，明天给你准确回复。",
    "慢点说，我分三步讲：第一，先看数据；第二，再看代码；第三，最后才动配置。",
    "等一下，我先确认一下：你要的是按周交付，还是按里程碑验收？",
    "这个结论我不能替项目组决策，但我可以把两个方案的代价列出来给你选。",
    "我们先不谈细节，原则上有两条不能动，你看一下能不能接受。",
    "对，这个我理解你的意思了，剩下的是时间问题，不是技术问题。",
    "行，那我们就按刚才说的办，我今天下午把材料整理出来发你。",
]


def read_wav(path):
    """读 wav/m4a/mp3 → (float32 mono, 16k)。m4a/mp3 走 ffmpeg。"""
    p = Path(path)
    if p.suffix.lower() in (".wav", ".wave"):
        import wave
        w = wave.open(str(p), "rb")
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
        if w.getnchannels() > 1:
            x = x.reshape(-1, w.getnchannels()).mean(axis=1)
    else:
        out = Path("/tmp/_enroll_tmp.wav")
        subprocess.run(["ffmpeg", "-y", "-i", str(p), "-ac", "1", "-ar", str(SR), str(out)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        import wave
        w = wave.open(str(out), "rb")
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if sr != SR:
        step = max(1, sr // SR)
        x = x[: len(x) // step * step].reshape(-1, step).mean(axis=1)
    return x


def segment(x, min_len=1.2, max_len=12.0, sil=0.35):
    """按静音切段（够长才有稳定声纹）。"""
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
            d = (b - a) / SR
            if d >= min_len:
                segs.append(x[a:b][: int(max_len * SR)])
            i = j + 1
        else:
            i += 1
    return segs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio", nargs="?", help="录音文件（wav/m4a/mp3）")
    ap.add_argument("--record", action="store_true", help="用本脚本现场录")
    ap.add_argument("--prompts", action="store_true", help="只打印提示句")
    ap.add_argument("--name", default="我的声音", help="声纹档案名")
    ap.add_argument("--replace", action="store_true", help="覆盖当前档案（而不是新建）")
    args = ap.parse_args()

    if args.prompts or not args.audio:
        print("照着念，每句念完按回车（Enter）：\n")
        for i, t in enumerate(TEMPLATE_PROMPTS, 1):
            print("%2d. %s" % (i, t))
            if not args.prompts:
                input()
        if args.prompts:
            return

    if args.record:
        print("\n录音中：照着上面的句子念，念完按 Ctrl-C 停止。")
        import sounddevice as sd  # 可选依赖
        rec = []
        sr = SR

        def cb(indata, frames, t, status):
            rec.append(indata[:, 0].copy())

        with sd.InputStream(samplerate=sr, channels=1, callback=cb):
            try:
                while True:
                    time.sleep(0.1)
            except KeyboardInterrupt:
                pass
        x = np.concatenate(rec) if rec else np.zeros(0)
    else:
        x = read_wav(args.audio)

    if len(x) < SR * 5:
        print("音频太短（%.1fs），至少要 5 秒" % (len(x) / SR))
        return

    segs = segment(x)
    print("\n切出 %d 段（%.1fs 总时长）" % (len(segs), sum(len(s) / SR for s in segs)))
    if not segs:
        print("没切到有效语音段 —— 可能是环境太安静或全是噪声。")
        return

    cache = str(data_path("models/cache", write=True))
    embedder = Voiceprint.__new__(Voiceprint)
    embedder.model = load_campplus(cache=cache)
    embs = []
    for s in segs:
        v = embedder.embed(s)
        if v is not None:
            embs.append((s, v))
    if not embs:
        print("没能算出声纹向量。")
        return

    # 一致性自检：只保留彼此像的一簇（别人插话/咳嗽会被剔除）
    kept, quality = embedder._consistent_subset([v for _, v in embs])
    print("一致性自检：保留 %d/%d 段，平均相似度 %.3f → %s"
          % (quality["kept"], quality["total"], quality["mean_sim"], quality["verdict"]))
    if quality["verdict"] != "good":
        print("  ⚠️  录音里混进了不一致的声音（可能是别人插话或噪声）。请重录。")
        return

    # 存进声纹档案库（用正式 API，别自己拼路径）
    vp = Voiceprint(store_dir=str(data_path("voiceprints", write=True)))
    vp.load_profiles()
    pid = vp.active_id
    if args.replace and pid:
        p = vp.get_profile(pid)
        p["refs"] = [v.tolist() for v in kept]
        p["quality"] = quality
        vp.save_profiles()
        label = "已覆盖当前档案「%s」" % p["name"]
    else:
        pid = vp.create_profile(args.name)
        vp.select_profile(pid)
        p = vp.get_profile(pid)
        p["refs"] = [v.tolist() for v in kept]
        p["quality"] = quality
        vp.save_profiles()
        label = "已保存新档案「%s」（%d 段参考）" % (args.name, len(kept))

    # **一定要验一下真的落盘了**：save_profiles() 会把 OSError 静默吞掉，
    # 目录不可写时它照样"成功"，但下次启动就没这个模板了（实测踩过）。
    store = Path(vp._store_file)
    try:
        check = json.loads(store.read_text(encoding="utf-8"))
        names = [x["name"] for x in check.get("profiles", [])]
        if args.name not in names and not (args.replace and pid):
            raise RuntimeError("档案没出现在 %s 里" % store)
        print(label)
        print("已落盘：%s" % store)
    except Exception as e:
        print("⚠️  %s 没能写进磁盘（%s）——目录可能不可写。" % (label, e))
        print("   档案在内存里，但下次启动就没了。请检查 %s 的写权限。" % store.parent)
        return
    print("\n下一步：开会前在界面上选这个档案。现在可以开始测试了。")


if __name__ == "__main__":
    main()

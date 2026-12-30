"""命令行入口。

  # 实时采集（需要麦克风权限）
  python -m wintalk.cli --source capture

  # 回放（不需要权限）
  python -m wintalk.cli --source replay --file sample.wav --speed 20
"""
import argparse
import base64
import json
import signal
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np

from . import llm
from .asr import SR, VAD_THRESHOLD, TrackASR, build_recognizer, build_final_recognizer
from .capture import Capture
from .voiceprint import Voiceprint
from .hub import Hub
from .server import serve
from .session import Session
from .prep import Prep, default_dir
from .recorder import Recorder
from .speaker import KnownVoices
from .terms import TermStore
from .comms import CommStore

ROOT = Path(__file__).resolve().parent.parent


def replay_lines(wav_path: Path, speed: float, max_seconds: float, stop_flag, track="sys"):
    w = wave.open(str(wav_path), "rb")
    sr = w.getframerate()
    x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    if w.getnchannels() > 1:
        x = x.reshape(-1, w.getnchannels()).mean(axis=1)
    if sr != SR:
        step = sr // SR
        x = x[: len(x) // step * step].reshape(-1, step).mean(axis=1)
    limit = min(int(max_seconds * SR), len(x)) if max_seconds else len(x)
    chunk = 1600
    t0 = time.time()
    i = 0
    while i < limit and not stop_flag.is_set():
        seg = x[i:i + chunk]
        b64 = base64.b64encode((seg * 32767).astype("<i2").tobytes()).decode()
        yield (json.dumps({"src": track, "ms": int(i / SR * 1000), "sr": SR, "b64": b64}) + "\n").encode()
        i += chunk
        d = t0 + i / SR / speed - time.time()
        if d > 0:
            time.sleep(min(d, 0.5))


def main():
    ap = argparse.ArgumentParser(
        prog="python -m wintalk.cli",
        description="WinTalk 实时谈话副驾驶：本地转写 + 说话人归属 + 应答卡 + 会后纪要。",
    )
    ap.add_argument("--port", type=int, default=8765, help="界面端口（默认 8765）")
    ap.add_argument("--source", choices=["capture", "replay"], default="capture",
                    help="capture=实时采集（系统音频+麦克风）；replay=回放本地音频文件")
    ap.add_argument("--file", default="", help="replay 模式的音频文件（16k 单声道 wav 最稳）")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="replay 播放倍速（默认 1.0；调大更快出结果，但会压缩实时节奏）")
    ap.add_argument("--max-seconds", type=float, default=0.0,
                    help="replay 最多处理多少秒（0 = 全部）")
    ap.add_argument("--replay-track", choices=["sys", "mic"], default="sys",
                    help="replay 时把音频当作哪条轨：sys=对方系统音；mic=麦克风（走说话人归属，验证多人/出卡）")
    ap.add_argument("--vad-threshold", type=float, default=VAD_THRESHOLD,
                    help=f"VAD 灵敏度阈值（默认 {VAD_THRESHOLD}；调低更灵敏、少漏识远端小声，调高更严、少噪声）")
    ap.add_argument("--models", default="./models",
                    help="模型目录（相对当前目录）：ASR 模型文件夹与 silero_vad_v5.onnx 所在位置")
    ap.add_argument("--keys", default="keys.env",
                    help="API key 文件（读 WIN_TALK_API_KEY，兼容旧名 KEY_DS）")
    ap.add_argument("--no-partial", action="store_true",
                    help="关闭增量文本（左栏不等段结束才出字；关掉可省约一半 CPU）")
    ap.add_argument("--gate", choices=["off", "shadow", "on"], default="off",
                    help="档位门控：off=不启用；shadow=只记录不拦截（用来量门控准不准）；"
                         "on=T3 直接跳过整卡生成，省下约 2 秒/句的往返")
    ap.add_argument("--no-llm", action="store_true",
                    help="不调用答案模型：只做转写与归属，不出应答卡与纪要")
    ap.add_argument("--store-dir", default="", help="固定存盘目录（声纹/术语/会前准备/录音），默认 ~/.wintalk")
    ap.add_argument("--no-record", action="store_true",
                    help="不落盘任何音频（默认只保留最近一次会议的双轨录音）")
    ap.add_argument("--no-voiceprint", action="store_true",
                    help="不加载声纹模型（麦克风轨不做「我 vs 环境声」门控）")
    ap.add_argument("--no-final-asr", action="store_true",
                    help="关闭 SenseVoice 终稿复认（只用流式 paraformer 的最终结果）")
    ap.add_argument("--no-download", action="store_true",
                    help="关闭首次运行自动下载缺失模型（默认自动补齐）")
    args = ap.parse_args()

    models = Path(args.models)
    if not args.no_download:
        from .fetch_models import ensure_models
        try:
            ensure_models(models, include_sensevoice=not args.no_final_asr,
                          log=lambda m: print(m, flush=True))
        except Exception as e:
            print(f"[proto] 模型自动下载失败：{e}（可手动下载，见 README）", flush=True)
    out_dir = ROOT / "out"
    out_dir.mkdir(exist_ok=True)

    hub = Hub()
    stop_flag = threading.Event()
    api_key = "" if args.no_llm else llm.load_key(args.keys)
    if not args.no_llm and not api_key:
        print("[proto] 警告：未找到 DeepSeek key，应答卡将关闭（--keys 指定路径）", flush=True)

    vp = None
    if not args.no_voiceprint:
        try:
            vp = Voiceprint()
            print("[proto] 声纹模型已加载（麦克风轨可区分「我」与「环境声」）", flush=True)
        except Exception as e:
            print(f"[proto] 声纹模型加载失败（麦克风轨不做门控）：{e}", flush=True)
            vp = None
    # 术语表（热词）：ASR 后本地纠错 + 注入答案模型；固定存在本机数据目录
    store_dir = Path(args.store_dir) if args.store_dir else default_dir()
    terms = TermStore(path=str(store_dir / "terms.json"))
    print(f"[proto] 术语表已载入 {len(terms.list())} 条（{store_dir}）", flush=True)

    # 会前准备：主题 / 背景材料 / Obsidian vault
    prep = Prep(store_dir=store_dir, terms=terms)
    prep.models_dir = str(args.models)   # 启用本地向量召回（缺模型自动退回关键词）

    session = Session(hub, api_key, out_dir, enable_llm=not args.no_llm, voiceprint=vp,
                    gate_mode=args.gate)
    session.terms = terms
    session.prep = prep
    session.known = KnownVoices(store_dir / "voices.json")   # 已命名的声音（本机）
    session.comms = CommStore(store_dir)   # 沟通排期 + 线程记忆
    rec = build_recognizer(models)
    final_rec = None if args.no_final_asr else build_final_recognizer(models)
    if final_rec is not None:
        print("[proto] SenseVoice 终稿复认已加载（闭段后整段重认，术语更准、带标点）", flush=True)
    elif not args.no_final_asr:
        print("[proto] 未找到 SenseVoice 模型，终稿复认关闭（下载方法见 README）", flush=True)

    srv = serve(hub, session, stop_flag, args.port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"[proto] UI: http://127.0.0.1:{args.port}/", flush=True)

    vad_model = models / "silero_vad_v5.onnx"
    # 录音留存：默认只保留最近一次会议（ADR-0030）；--no-record 时完全不落盘音频
    recorder = None
    if args.no_record:
        print("[proto] 录音留存已关闭（--no-record）：本场不落盘任何音频", flush=True)
    else:
        recorder = Recorder(store_dir=store_dir / "last_session")
    session.recorder = recorder
    if recorder is not None:
        session.on_record_start = lambda sid: recorder.start(sid)
        session.on_record_stop = lambda transcript=None, cards=None, stats=None: recorder.stop(
            transcript=transcript, cards=cards, stats=stats)
    sink = recorder.write if recorder is not None else None

    # 增量文本：把"目前听到的"实时推到左栏。--no-partial 可关掉（省一半 CPU）。
    partial = None if args.no_partial else session.on_partial
    tracks = {
        "sys": TrackASR("sys", rec, vad_model, session.on_utterance, post=terms.correct,
                        sink=sink, on_partial=partial,
                        on_speech_start=session.on_speech_start, final_rec=final_rec,
                        vad_threshold=args.vad_threshold),
        "mic": TrackASR("mic", rec, vad_model, session.on_utterance, post=terms.correct,
                        sink=sink, on_partial=partial,
                        on_speech_start=session.on_speech_start, final_rec=final_rec,
                        vad_threshold=args.vad_threshold),
    }

    # 注意：**不自动开会话**。服务起来后处于 idle，需先「测试声音」再「开始会议」
    # （否则会出现"状态=running 但采集还没起"的空窗）。

    # 优雅退出：Ctrl-C 或被 kill 时也要落盘 summary（否则这场的埋点就白记了）
    def _graceful(signum, frame):
        print(f"[proto] signal {signum} -> graceful stop", flush=True)
        session.stop()
        stop_flag.set()
        raise SystemExit(0)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _graceful)
        except (ValueError, OSError):
            pass

    # 采集：随会话/预检启停（真正停止 = 麦克风释放、tap 撤销）
    cap = None
    if args.source == "capture":
        cap_bin = ROOT / "swift" / "capture"
        if not cap_bin.exists():
            session.alert("error", "capture_missing",
                         f"找不到采集助手 {cap_bin}，请先编译：swiftc -O swift/capture.swift -o swift/capture")
        else:
            def _on_line(raw):
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except Exception:
                    return
                src = msg.get("src")
                if src not in tracks:
                    return
                if "rms" in msg:
                    session.set_level(src, float(msg["rms"]))
                pcm = np.frombuffer(base64.b64decode(msg["b64"]), dtype="<i2").astype(np.float32) / 32768.0
                tracks[src].feed(pcm)

            cap = Capture(cap_bin, out_dir / "capture.stderr.log", _on_line)
            # 会话开始 → 拉起采集；会话/预检结束 → 收回
            session.on_capture_toggle = cap.start
            session.on_capture_stop = cap.stop

    if args.source == "replay":
        # 回放：自动开一场，喂完即结束
        session.start()
        for raw in replay_lines(Path(args.file), args.speed, args.max_seconds, stop_flag, args.replay_track):
            if stop_flag.is_set():
                break
            try:
                msg = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                continue
            src = msg.get("src")
            if src not in tracks:
                continue
            pcm = np.frombuffer(base64.b64decode(msg["b64"]), dtype="<i2").astype(np.float32) / 32768.0
            tracks[src].feed(pcm)
        session.stop()
        # 等后台收尾（_finish_bg 是 daemon 线程）写完 meta 再退出，否则 replay 会丢 meta.json
        for _ in range(300):
            if session.state == "stopped":
                break
            time.sleep(0.1)
        stop_flag.set()
        print(f"[proto] replay done, session={session.sid}", flush=True)
        return

    # 采集模式：服务常驻，等使用者开始/停止
    if recorder is not None:
        print(f"[proto] 录音留存目录（只保留最近一次）：{recorder.dir}", flush=True)
    print("[proto] 服务已就绪：点「测试声音」先自检，或点「开始会议」", flush=True)
    while not stop_flag.is_set():
        time.sleep(0.2)
    session.stop()
    if cap:
        cap.stop()
    print(f"[proto] service exited", flush=True)


if __name__ == "__main__":
    main()

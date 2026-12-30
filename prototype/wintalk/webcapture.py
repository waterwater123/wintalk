# -*- coding: utf-8 -*-
"""局域网网页采集端（MVP）：Mac 起 HTTPS，会议机浏览器 getDisplayMedia 系统音频
→ POST /ingest(16k 单声道 PCM) → 喂现有 ASR 管线 → 助手页(/)看转写/应答卡。
零安装、零管理员；媒体不出内网。运行：python -m wintalk.webcapture --keys keys.env
"""
import argparse, socket, ssl, subprocess, threading, signal, sys, secrets
from pathlib import Path
import numpy as np
from . import llm
from .asr import build_final_recognizer, SR, VAD_THRESHOLD
import sherpa_onnx
from .hub import Hub
from .server import make_handler
from .session import Session
from .prep import Prep, default_dir
from .terms import TermStore
from .speaker import KnownVoices
from .comms import CommStore
from .voiceprint import Voiceprint
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent.parent


class WebSenseVoice:
    """网页 PCM → VAD 切段 → SenseVoice 离线整段识别 → on_utterance('sys')。
    只用 silero + SenseVoice（均持久存在），不依赖可能被 /tmp 清理的流式 paraformer。"""
    def __init__(self, vad_model, final_rec, on_utterance, post=None, track="sys"):
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(vad_model)
        cfg.silero_vad.threshold = VAD_THRESHOLD
        cfg.silero_vad.min_silence_duration = 0.6
        cfg.silero_vad.min_speech_duration = 0.25
        cfg.silero_vad.max_speech_duration = 8.0
        cfg.silero_vad.window_size = 512
        cfg.sample_rate = SR; cfg.validate()
        self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=120)
        self.rec = final_rec; self.on_ut = on_utterance; self.post = post
        self.track = track; self.lock = threading.Lock()
        self.pending = np.zeros(0, dtype=np.float32); self.pos = 0.0

    def feed(self, x):
        with self.lock:
            self.pending = np.concatenate([self.pending, x])
            while len(self.pending) >= 512:
                w = self.pending[:512]; self.pending = self.pending[512:]
                self.pos += len(w) / SR
                self.vad.accept_waveform(w)
                self._drain()

    def _drain(self):
        while not self.vad.empty():
            seg = np.array(self.vad.front.samples, dtype=np.float32); self.vad.pop()
            if self.rec is None or len(seg) < 1600:
                continue
            st = self.rec.create_stream(); st.accept_waveform(SR, seg); self.rec.decode_stream(st)
            text = (st.result.text or "").strip()
            if self.post: text = self.post(text)
            if text:
                t1 = self.pos; t0 = max(0.0, t1 - len(seg) / SR)
                if self.track == "mic":
                    self.on_ut("mic", t0, t1, text, samples=seg)  # 走声纹归属：我 vs 对方
                else:
                    self.on_ut("sys", t0, t1, text)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80)); return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def ensure_cert(store_dir, ip):
    cert = store_dir / "capture-cert.pem"; key = store_dir / "capture-key.pem"
    if cert.exists() and key.exists():
        return cert, key
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
                    "-keyout", str(key), "-out", str(cert), "-days", "365", "-nodes",
                    "-subj", "/CN=wintalk-capture",
                    "-addext", f"subjectAltName=IP:{ip},DNS:localhost"],
                   check=True, capture_output=True)
    return cert, key


def main():
    ap = argparse.ArgumentParser(prog="python -m wintalk.webcapture")
    ap.add_argument("--port", type=int, default=9443, help="HTTPS 采集端口（会议机）")
    ap.add_argument("--http-port", type=int, default=8765, help="HTTP 端口（Mac Tauri 客户端代理到此）")
    ap.add_argument("--models", default="./models")
    ap.add_argument("--keys", default="keys.env")
    ap.add_argument("--store-dir", default="")
    ap.add_argument("--no-llm", action="store_true")
    args = ap.parse_args()
    models = Path(args.models)
    store_dir = Path(args.store_dir) if args.store_dir else default_dir()
    store_dir.mkdir(parents=True, exist_ok=True)
    out_dir = ROOT / "out"; out_dir.mkdir(exist_ok=True)
    api_key = "" if args.no_llm else llm.load_key(args.keys)
    hub = Hub(); stop_flag = threading.Event()
    terms = TermStore(path=str(store_dir / "terms.json"))
    prep = Prep(store_dir=store_dir, terms=terms)
    prep.models_dir = str(args.models)   # 启用本地向量召回（缺模型自动退回关键词）
    vp = None
    try:
        vp = Voiceprint()  # 载入声纹档案，客户端「声纹」面板才显示（网页采集走 sys 轨，不用声纹判定）
    except Exception as e:
        print(f"[webcapture] 声纹模型加载失败（面板不显示档案）：{e}", flush=True)
    session = Session(hub, api_key, out_dir, enable_llm=not args.no_llm, voiceprint=vp)
    session.terms = terms; session.prep = prep
    session.known = KnownVoices(store_dir / "voices.json")
    session.comms = CommStore(store_dir)
    final_rec = build_final_recognizer(models)
    vad_model = models / "silero_vad_v5.onnx"
    if final_rec is None:
        print("[webcapture] 缺 SenseVoice 模型，无法转写", flush=True); sys.exit(1)
    # 双轨：系统音频=对方(sys)，麦克风=我(mic，走声纹归属)。SenseVoice-only。
    session.web_track_sys = WebSenseVoice(vad_model, final_rec, session.on_utterance, post=terms.correct, track="sys")
    session.web_track_mic = WebSenseVoice(vad_model, final_rec, session.on_utterance, post=terms.correct, track="mic")
    session.force_mic_me = True  # 网页麦克风轨=我（按源分离）
    # 不自动开会：后端起来是「未开始」，用户在客户端点「开始会议」才激活录音出卡。
    # idle 时 on_utterance 直接丢弃网页音频，不会误录/误出卡（与设置里的提示一致）。
    ip = lan_ip()
    cert, key = ensure_cert(store_dir, ip)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(str(cert), str(key))
    pair_code = f"{secrets.randbelow(1000000):06d}"
    # 局域网 HTTPS 只暴露 /capture + /ingest（且需配对码）；完整助手 API 仅绑 127.0.0.1
    cap_handler = make_handler(hub, session, stop_flag, capture_only=True, pair_code=pair_code)
    handler = make_handler(hub, session, stop_flag)
    srv = ThreadingHTTPServer(("0.0.0.0", args.port), cap_handler)
    srv.daemon_threads = True
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # 同一会话再开一个 HTTP 服务，供 Mac Tauri 客户端（代理到 127.0.0.1:http_port）查看
    http_srv = ThreadingHTTPServer(("127.0.0.1", args.http_port), handler)
    http_srv.daemon_threads = True
    threading.Thread(target=http_srv.serve_forever, daemon=True).start()
    print(f"[webcapture] Mac 客户端后端(HTTP)： 127.0.0.1:{args.http_port}（Tauri 客户端代理到此）", flush=True)
    print("[webcapture] 后端就绪（未开始）——在客户端点「开始会议」才开始录音出卡。", flush=True)
    print(f"\n[webcapture] 配对码： {pair_code}  （只给要采集的会议机；局域网其他设备无此码无法采集/读取）", flush=True)
    print(f"[webcapture] 会议机采集页： https://{ip}:{args.port}/capture?code={pair_code}", flush=True)
    print(f"[webcapture] 自签证书：首次访问点「高级→继续访问」。会议机需与 Mac 同一局域网。", flush=True)
    print(f"[webcapture] 助手/客户端只在本机 127.0.0.1:{args.http_port}（局域网不暴露转写/卡片/准备/控制）。", flush=True)
    print(f"[webcapture] Windows 整屏共享 + 勾选「共享系统音频」才有声音。Ctrl-C 退出。", flush=True)

    def _graceful(signum, frame):
        session.stop(); stop_flag.set(); srv.shutdown(); sys.exit(0)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try: signal.signal(sig, _graceful)
        except Exception: pass
    while not stop_flag.is_set():
        threading.Event().wait(0.5)


if __name__ == "__main__":
    main()

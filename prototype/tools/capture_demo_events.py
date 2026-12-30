#!/usr/bin/env python3
"""把一段 replay 录音跑成「前端事件流」JSON（供 build_demo.py 做免安装演示页）。

做法：启动 `python -m wintalk.cli --source replay --file <wav>`，订阅 /events，
把 SSE 事件按到达时间记下来，过滤掉控制类/瞬态噪声，输出 [{t, ev}, ...]。

用法：
  python prototype/tools/capture_demo_events.py --wav /path/to/demo.wav --out docs/demo/events.json
然后：
  python prototype/tools/build_demo.py

注意：wav 应为 16k 单声道；内容请用合成对话（不要用真实会议录音）。
需要本机有模型与 keys.env（与正常启动 replay 模式相同）。
"""
import argparse
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROTO = ROOT / "prototype"

# 回放页只保留「界面可见」的事件；status/stopped 等会弹会后抽屉或改状态，剔掉。
KEEP = {"session_start", "utterance_partial", "utterance", "card", "card_update",
        "mine", "utterance_text", "label_confirmed"}


def wait_ready(port, proc, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            raise SystemExit("后端提前退出，请直接跑 cli 看报错")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/state", timeout=1).read()
            return
        except Exception:
            time.sleep(0.1)
    raise SystemExit("等待后端就绪超时")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav", required=True, help="16k 单声道演示录音")
    ap.add_argument("--out", default=str(ROOT / "docs" / "demo" / "events.json"))
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--timeout", type=float, default=120.0, help="最长录制秒数")
    args = ap.parse_args()

    wav = Path(args.wav).expanduser().resolve()
    if not wav.is_file():
        raise SystemExit(f"找不到 wav：{wav}")

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)  # 避免外部 PYTHONPATH shim 干扰
    store = tempfile.mkdtemp(prefix="wintalk-demo-store-")
    log = open(os.path.join(store, "cli.log"), "w")
    proc = subprocess.Popen(
        [sys.executable, "-m", "wintalk.cli",
         "--source", "replay", "--file", str(wav), "--speed", str(args.speed),
         "--port", str(args.port), "--store-dir", store, "--no-record", "--no-voiceprint"],
        cwd=str(PROTO), env=env, stdout=log, stderr=subprocess.STDOUT)

    wait_ready(args.port, proc)
    t_ready = time.time()
    raw = []
    try:
        conn = http.client.HTTPConnection("127.0.0.1", args.port, timeout=args.timeout + 10)
        conn.request("GET", "/events")
        resp = conn.getresponse()
        buf = b""
        while time.time() - t_ready < args.timeout:
            chunk = resp.read(1)
            if not chunk:
                break
            buf += chunk
            while b"\n\n" in buf:
                msg, buf = buf.split(b"\n\n", 1)
                line = msg.decode("utf-8", "ignore")
                if line.startswith("data: "):
                    ev = json.loads(line[6:])
                    raw.append({"t": round(time.time() - t_ready, 3), "ev": ev})
                    print(f"{raw[-1]['t']:6.2f} {ev.get('type', '?'):18} {str(ev.get('text', '') or ev.get('q', ''))[:48]}",
                          flush=True)
                if proc.poll() is not None:
                    break
            if proc.poll() is not None and time.time() - t_ready > 2:
                break
    finally:
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()

    if not raw:
        raise SystemExit("没有抓到任何事件，检查 wav 与后端日志：" + os.path.join(store, "cli.log"))

    t0 = raw[0]["t"]
    out = []
    for e in raw:
        if e["ev"].get("type") in KEEP:
            out.append({"t": round(max(0.0, e["t"] - t0), 2), "ev": e["ev"]})
    if not out or out[0]["ev"].get("type") != "session_start":
        # 最早事件若是半句转写，补一条 session_start 放在 0 秒
        out.insert(0, {"t": 0.0, "ev": {"type": "session_start", "sid": "demo"}})
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    span = out[-1]["t"] if out else 0
    print(f"\nwrote {args.out}  events={len(out)}  span={span:.1f}s")


if __name__ == "__main__":
    main()

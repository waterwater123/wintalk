"""模型自动下载：一键安装 / 首次运行时补齐缺失模型。

只从 k2-fsa/sherpa-onnx 的公开 release 拉取，不联网其它服务。
已就绪的模型直接跳过（按关键文件是否存在判断），可反复调用。
"""
import tarfile
import urllib.request
from pathlib import Path

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models"

# name → (url, 是否压缩包, 就绪判据文件)
MODELS = {
    "silero": (f"{BASE}/silero_vad_v5.onnx", False,
               ["silero_vad_v5.onnx"]),
    "paraformer": (f"{BASE}/sherpa-onnx-streaming-paraformer-bilingual-zh-en.tar.bz2", True,
                   ["sherpa-onnx-streaming-paraformer-bilingual-zh-en/encoder.int8.onnx",
                    "sherpa-onnx-streaming-paraformer-bilingual-zh-en/decoder.int8.onnx",
                    "sherpa-onnx-streaming-paraformer-bilingual-zh-en/tokens.txt"]),
    "sensevoice": (f"{BASE}/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2", True,
                   ["sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/model.int8.onnx",
                    "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tokens.txt"]),
}


def _missing(models_dir, files):
    return [f for f in files if not (models_dir / f).exists()]


def _download(url, dest, log):
    req = urllib.request.Request(url, headers={"User-Agent": "wintalk-installer"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = last = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if total and got - last >= total // 20:
                last = got
                log(f"[models]   {got * 100 // total}%  ({got // 1048576}/{total // 1048576} MB)")


def ensure_models(models_dir, include_sensevoice=True, log=print):
    """补齐缺失模型。返回下载了的模型名列表。已就绪则跳过。"""
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    keys = ["silero", "paraformer"] + (["sensevoice"] if include_sensevoice else [])
    fetched = []
    for k in keys:
        url, archive, files = MODELS[k]
        if not _missing(models_dir, files):
            log(f"[models] {k} 已就绪")
            continue
        fname = url.split("/")[-1]
        log(f"[models] 下载 {k}：{fname}")
        tmp = models_dir / fname
        _download(url, tmp, log)
        if archive:
            log(f"[models] 解压 {k} …")
            with tarfile.open(tmp, "r:bz2") as t:
                try:
                    t.extractall(models_dir, filter="data")
                except TypeError:        # Python < 3.12 无 filter 参数
                    t.extractall(models_dir)
            tmp.unlink()
        still = _missing(models_dir, files)
        if still:
            raise RuntimeError(f"{k} 下载后仍缺文件：{still}")
        log(f"[models] {k} 完成")
        fetched.append(k)
    return fetched


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="下载/补齐 WinTalk 所需 ASR 模型")
    ap.add_argument("--models", default="./models", help="模型目录（默认 ./models）")
    ap.add_argument("--no-sensevoice", action="store_true", help="不下 SenseVoice 终稿复认模型")
    a = ap.parse_args()
    ensure_models(a.models, include_sensevoice=not a.no_sensevoice)

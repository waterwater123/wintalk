#!/usr/bin/env bash
# WinTalk 一键安装（macOS）：venv + 依赖 + 模型 + 采集助手 + key 模板。
# 用法：./install.sh   （可重复运行，已就绪的步骤自动跳过）
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"; PROTO="$ROOT/prototype"
RELEASE_TAG="v1.0.0"   # 预编译采集助手所在的 release
say(){ printf "\n\033[1;32m== %s\033[0m\n" "$*"; }
warn(){ printf "\033[1;33m! %s\033[0m\n" "$*"; }
die(){ printf "\033[1;31m✗ %s\033[0m\n" "$*" >&2; exit 1; }

[ "$(uname)" = "Darwin" ] || die "WinTalk 目前仅支持 macOS（采集依赖 CoreAudio）。"
command -v python3 >/dev/null || die "需要 python3（3.11+）。"
command -v curl >/dev/null || die "需要 curl。"

say "1/5 创建虚拟环境"
cd "$PROTO"
[ -d .venv ] || python3 -m venv .venv
PY="$PROTO/.venv/bin/python"

say "2/5 安装依赖（torch/torchaudio 已钉版本，勿改）"
if command -v uv >/dev/null 2>&1; then
  # uv 默认 HTTP 超时 30s，大 wheel（torch ~77MB）慢网会超时 → 抬到 300s
  UV_HTTP_TIMEOUT=300 uv pip install --python "$PY" -r requirements.txt
else
  "$PY" -m pip install --upgrade pip >/dev/null
  "$PY" -m pip install --timeout 120 --retries 5 -r requirements.txt
fi

say "3/5 下载模型（silero + paraformer + SenseVoice，约 2GB，已就绪自动跳过）"
"$PY" -m wintalk.fetch_models

say "4/5 采集助手（有 swiftc 就编译，否则下载预编译）"
if command -v swiftc >/dev/null 2>&1; then
  swiftc -O swift/capture.swift -o swift/capture
  say "   已编译 swift/capture"
elif [ "$(uname -m)" = "arm64" ]; then
  warn "未找到 swiftc，改用预编译采集助手（Apple Silicon）"
  curl -fL --retry 3 -o swift/capture \
    "https://github.com/waterwater123/wintalk/releases/download/${RELEASE_TAG}/capture-macos-arm64"
  chmod +x swift/capture
  xattr -d com.apple.quarantine swift/capture 2>/dev/null || true
  say "   已下载预编译 swift/capture"
else
  warn "未找到 swiftc 且非 Apple Silicon：请装 Xcode CLT（xcode-select --install）后手动编译：swiftc -O swift/capture.swift -o swift/capture"
fi

say "5/5 配置 API key"
if [ ! -f keys.env ]; then
  printf 'WIN_TALK_API_KEY=\n' > keys.env
  warn "已生成 prototype/keys.env 模板——请填入你的 DeepSeek API key 后再启动。"
else
  say "   keys.env 已存在"
fi

say "完成 🎉"
cat <<'TIP'

启动：
  cd prototype
  .venv/bin/python -m wintalk.cli --source capture
浏览器打开 http://127.0.0.1:8765/

提示：
  · 首次运行会弹麦克风授权，请允许。
  · CAM++ 声纹模型首次运行自动拉取（缓存在 ~/.wintalk/models/cache）。
  · 不想装声纹依赖/不用归属：启动加 --no-voiceprint。
  · 只用转写不出卡：--no-llm。
TIP

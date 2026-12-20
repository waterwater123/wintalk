# 3. Python 主干 + Swift 音频助手（而非纯 Swift 或纯 Python）

日期：2026-12-18 · 状态：已接受

> English: [docs/adr/en/0003-python-core-swift-audio-helper.md](en/0003-python-core-swift-audio-helper.md)

## 背景
需在"实时音频框架能力"与"模型迭代速度"之间选主干语言。本机实测：

- Apple `SpeechTranscriber`（zh_CN 已安装、支持流式）**只存在于 `Speech.swiftmodule`**：
  SDK `Speech.framework/Headers/` 内仅有旧版 `SFSpeechRecognizer`，`grep SpeechTranscriber Headers/*` = 0 命中，
  framework 无 ObjC modulemap 导出 → **Swift-only，Python/TS 无法直接调用**。
- 反向不成立：`sherpa-onnx`（中文在线 ASR + 声纹 `SpeakerEmbeddingExtractor`/`OnlineRecognizer`）
  在本机 Python 3.13 **可直接 import**，且无官方 SwiftPM 包（只有 C FFI）。
- 本地模型迭代（FR-3 提问检测 / FR-8 反驳）依赖 torch 2.9 + transformers 5.5 + mlx 0.31 + modelscope，
  均已在系统 Python 中就绪；实测 Qwen3-1.7B 生成 23.6 tok/s、FunASR RTF 0.09。
- 知识库真实素材为 本地知识库目录 240 xlsx + 162 pptx；`openpyxl 3.9` / `python-pptx 1.0` 已装，
  TS 侧无可行 pptx 解析。
- 本机 TS 存量（`本地工作目录` 6010 个 ts/tsx）经核对 **98.3% 位于 node_modules**，自有源码仅 43 个文件 → 不构成选型依据。

## 决策
- **主干 Python**：提问检测、反驳、知识库、立场化答案、会后总结、UI（pywebview）。
- **Swift 音频助手 ~600–1000 行**：CoreAudio tap（系统音频，实测 status 0）+ `AVAudioEngine` 麦克风
  + `SpeechTranscriber` zh_CN + sherpa-onnx 声纹，按 NDJSON 输出带时间戳的转写事件。
- 进程间接缝沿用已验证的做法（cuecard `listen.py` 即以 NDJSON 中继 Swift 助手）。

## 后果
- 需维护两套构建产物；跨进程时间戳对齐是已知易错点，必须在助手侧统一时钟。
- NFR-5 常驻内存由两个进程分担，Python 侧可延迟加载模型。
- 否决纯 Swift：核心差异化功能（FR-3/FR-8）的迭代成本约 3×，且 xlsx/pptx 解析需手写。
- 否决纯 Python：放弃已在本机安装就绪的 zh_CN 端上流式 ASR。

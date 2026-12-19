"""wintalk 原型（产品化版本）。

模块划分：
  hub.py      事件总线 + SSE 广播
  metrics.py  埋点记录（只落文本，不落音频，ADR-0020 §20.2）
  asr.py      VAD + 流式 ASR（sherpa-onnx）
  llm.py      DeepSeek 调用 + 应答卡解析（含来源标注，ADR-0022 §22.1）
  session.py  会话状态机 + 话轮 → 卡片
  server.py   HTTP + SSE + 控制端点
  cli.py      命令行入口
"""

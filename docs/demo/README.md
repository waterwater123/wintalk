# 免安装试玩页（GitHub Pages）

`index.html` 是一个纯静态回放页：打开即按时间轴重放一段真实 `--source replay` 录制的 SSE 事件流
（转写逐条冒出 → 应答卡弹出），**不需要后端、模型、API key**。用来给第一次听说 WinTalk 的人 35 秒看懂产品。

- 线上地址：<https://waterwater123.github.io/wintalk/demo/>（GitHub Pages 由 `main` 分支 `/docs` 目录发布）
- **是预录回放，不是实时运行**：页面底部有常驻提示条「预录回放 · 真实录音 replay，非实时」，不要去掉。
- 演示内容为 TTS 合成对话（模拟面试 · 订单履约中台），不含真实会议信息、人名或报价。

## 文件

| 文件 | 说明 |
|---|---|
| `index.html` | 生成物（勿手改）：`client/ui/index.html` + 假 `fetch`/`EventSource` + 回放脚本 + 内联事件 |
| `events.json` | 事件流：`[{t: 秒, ev: {...}}]`，来自 replay 运行的 `/events` SSE |

## 重新生成

UI 改版或想换演示录音时：

```bash
# 1) 录一段合成对话的 16k 单声道 wav，跑 replay 并抓事件流（需要本机有模型与 keys.env）
prototype/.venv/bin/python prototype/tools/capture_demo_events.py --wav demo.wav --out docs/demo/events.json

# 2) 重新生成静态页
python3 prototype/tools/build_demo.py
```

回放时长写在 `build_demo.py` 的 `duration`（默认 35s，事件流跨度约 33–34s）。

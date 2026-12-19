# 界面截图

这三张图由**合成音频演示**生成：对话内容是用 macOS 系统 TTS（两个不同嗓音）合成的通用技术面问题，
**不含任何真实会议内容、真实人名、客户名或报价**。

| 文件 | 内容 |
|---|---|
| `shot-01-transcript.png` | 左栏发言流：时间戳 + 归属标签（`对方` / `我` / `我（待确认）`） |
| `shot-02-cards.png` | 右栏应答卡：`T1a`/`T1b` 分层、首字与总耗时、`来源` 标注、`漏洞` + `话术` |
| `shot-03-prep.png` | 会前准备面板：主题 / 背景材料 / Obsidian 路径 / 热词列表 |

## 怎么自己复现这套截图

1. 用系统 `say` 造两个嗓音的台词，转成 16k 单声道 wav：

```bash
say -v Tingting "这里 G1 和 CMS 的区别是什么" -o /tmp/q.aiff
afconvert -f WAVE -d LEI16@16000 -c 1 /tmp/q.aiff /tmp/q.wav
```

2. 启动界面，浏览器打开 `http://127.0.0.1:8765/`；
   需要直接打开某个面板可用深链：`#prep`（会前准备）、`#voice`（测试声音）、`#terms`（术语表）。
3. 用 `Shift-Cmd-4` 框选窗口截图，或 headless 批量截：

```bash
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless=new --hide-scrollbars --force-device-scale-factor=2 \
  --window-size=1600,1000 --virtual-time-budget=3500 \
  --screenshot=shot.png "http://127.0.0.1:8765/#prep"
```

## 替换时的要求

- 尺寸：宽 1000–1600 px，单张 **< 400 KB**（PNG 量化到 120–192 色足够）
- 画面里**不要出现真实客户名、真实人名、真实报价**
- 不要放真实会议的录音或转写内容

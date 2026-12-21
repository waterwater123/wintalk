# WinTalk 桌面客户端（macOS 原型）

表现层包壳：**Tauri 2**（Rust + 系统 WKWebView）加载重排后的浅色 web UI，接真实后端数据。
**后端零改动**——Python 核心仍在 `prototype/`，HTTP+SSE 起在 `127.0.0.1:8765`。

## 架构

```
┌─ Tauri 原生窗口（红绿灯悬浮 + 自定义顶栏）─────────────┐
│  client/ui/index.html  ← 单文件、零构建、浅色主题      │
│        │ 相对路径 fetch / EventSource                  │
│        ▼                                               │
│  内嵌同源代理（src-tauri/src/proxy.rs，纯 std）        │
│        │  / → 伺服 UI；其余 → 字节转发                 │
│        ▼                                               │
│  Python 核心 127.0.0.1:8765（prototype/，不动）        │
└────────────────────────────────────────────────────────┘
```

代理让 webview 与 API **同源**：fetch/SSE 不需要 CORS，后端不加任何头。
SSE 是长连接，代理直接双向管道到对端关闭；客户端断开 → 后端自动退订。

## 运行

先起后端（采集需麦克风权限；回放不需要）：

```bash
cd prototype
.venv/bin/python -m wintalk.cli --source capture        # 实时采集
# 或回放本地音频（验收/调试用，无需权限）：
.venv/bin/python -m wintalk.cli --source replay --file /path/to/16k.wav --speed 2
```

再起客户端（三选一）：

```bash
cd client
npm install            # 首次：装 Tauri CLI
npm run dev            # 开发：cargo 编译 + 原生窗口（改 UI 需重编，UI 是 include_str! 内嵌）
npm run build          # 打包：产出 src-tauri/target/release/bundle/macos/WinTalk.app
npm run build -- --debug   # 快速打包 debug 产物（复用已编译二进制）

# 纯浏览器预览（不起 Tauri，调 UI 最方便；改 UI 刷新即生效）：
npm run preview        # → http://127.0.0.1:8766/
```

后端端口可用 `WINTALK_BACKEND_PORT` 覆盖（默认 8765）。

## 设计（与 docs/client-brief.md 一致）

- **浅色主题**，emerald 品牌色（#059669 / #34d399）。
- **顶栏**：原生红绿灯 + 「WinTalk」；右侧录制状态 + 开始/停止主按钮（绿/红）。
- **左侧可隐藏图标工具栏**：声纹 / 准备 / 术语 / 状态 / 设置（⌘⌥H 收起）。
- **主区上下分屏**：上对话、下答案；分隔条可上下拖（限位 22%–78%、双击复位 52%、记忆比例）。
- **下单卡轮播**：‹ › + 圆点 + N/M 计数 + 「跟随最新」开关 + 🔒锁定。
  - 仅当「跟随开 && 当前卡未锁 && 停在最新」才自动跳新卡；否则新卡只加 **＋N 角标**，不抽走正在读的卡。
  - 锁定卡不被 `card_update` 改写。
- **卡片**：开口句（念①，绿）+ 话术（念②，蓝）双醒目块；判断/要点/漏洞归「以下供参考·不用照念」；复制弱化为小图标。
- **状态面板**：必需 X/Y 就绪 + 逐项 ✓○⚠（后端 `/setup`）+ 声音自检电平/在场的人/诊断。

## 快捷键

| 键 | 作用 |
|---|---|
| 空格 | 开始 / 停止会议 |
| ← / → | 上一张 / 下一张答案卡 |
| L | 锁定 / 解锁当前卡 |
| F | 跟随最新开关 |
| ⌘⌥H | 收起 / 展开工具栏 |
| Esc | 关闭面板 |

## 复用后端

SSE `/events`（utterance / utterance_partial / card / card_update / status / stopped / level / diag / people …）
+ 端点 `/start /stop /state /setup /summary /click /mode /prep/* /terms/* /voiceprint/* /voice/* /utterance/* /card/regenerate`。
采集仅 macOS（CoreAudio Process Tap + Swift 助手）；核心跨平台。

## 验收

- `node serve.mjs` + headless 浏览器：轮播/锁定/跟随/角标/分隔条/工具栏/面板/重置/停止 **29 项逻辑断言全过**。
- 真实后端回放：转写/卡片实时流入、读旧卡+锁定不被抽走、`/setup` 9 项渲染（必需 4/5）。
- Tauri 原生窗口：内嵌代理伺服 UI + 转发 `/state`/SSE 正常。

## 不做 / 另列

不重写后端；不做 Windows/Linux 采集；logo 精修与吉祥物（`make-icon.mjs` 现为占位图标）。
回答语言设置 / 屏幕识别见 `ROADMAP.md`。

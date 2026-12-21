# WinTalk 客户端开发提示词（codex/client 分支）

> 把本文件整段交给新会话即可。目标：做一个原生观感的桌面客户端，复用现有后端与 web UI，不重写后端。

## 角色与任务
你是 WinTalk 的客户端工程师。在 `codex/client` 分支上，做一个 **macOS 桌面客户端原型**：
用 **Tauri（推荐）或 Electron** 包壳现有 web UI，把布局重排成下面的设计，并实现单卡轮播交互。
**后端不动**（Python 核心 + HTTP/SSE），客户端只是表现层。先出可点的原型，接真实后端数据。

## 产品背景
WinTalk = 实时谈话副驾驶：采集音频→本地转写→说话人归属→判定是否需要回应→右栏给"开口句+话术+要点+漏洞"。
当前 **v1.0.0-beta.1**（基本可用）。核心代码在 `prototype/wintalk/`，web UI 在 `prototype/ui/index.html`（单文件、零构建）。
后端起在 `http://127.0.0.1:8765`：`python -m wintalk.cli --source capture`。

## 设计决策（已与用户确认，照此实现）
1. **浅色主题**（白底深字，emerald #059669/#34d399 品牌色）。参考 `/tmp/client-light3.html`（最终浅色稿）。
2. **顶栏**：左 = 红绿灯 + 「WinTalk」（**无副标题**）；右 = 录制状态指示 + **开始/停止主按钮**（醒目，红/绿）。
3. **左侧图标工具栏（可隐藏）**：只放配置工具 **声纹 / 准备 / 术语 / 状态 / 设置** + 收起按钮。
   不放"对话/答案"（它们是常驻主视图，不是导航）；不放"必需5/5"（收进状态面板）。
4. **主区上下分屏**：上 = 对话内容（转写流），下 = 答案建议。**中间分隔条可上下拖**调比例，双击复位，两区留最小高度，悬停高亮+↕光标。
5. **下半屏单卡轮播**：一次一张答案卡。
   - 左右箭头 ‹ › 切换 + 圆点指示 + 「N/M」计数。
   - **「跟随最新」开关** + **🔒锁定**：用户在读旧卡/锁定时，新卡只加角标计数，**不自动抽走正在读的卡**；只有停在最新且未锁定且开启跟随才自动跳新卡。
   - 锁定的卡不被 `card_update` 改写。
6. **卡片内容**：**开口句（念①）+ 话术（念②）** 两个可直接念的醒目块（绿/蓝）；判断/要点/漏洞归"以下供参考·不用照念"。
7. **复制弱化**：块角落小图标即可（主路径是"照着念"，复制只用于文字沟通/会后整理，次要）。
8. **设置状态总览**：状态/设置面板里显示「必需 X/Y 就绪」+ 逐项 ✓就绪/○可选未配/⚠需处理（后端 `/setup` 已提供）。
9. macOS 原生窗口观感（圆角、红绿灯、柔和阴影）。

## 技术约束与复用
- **包壳**：Tauri（Rust+webview，轻量）优先；Electron 备选。窗口加载现有 web UI（可起本地服务或内嵌）。
- **后端复用**（不要重写）：HTTP+SSE `:8765`。
  - SSE `/events` 事件：`utterance`/`utterance_partial`/`utterance_drop`/`card`/`card_update`/`status`/`session_start`/`stopped`/`level`/`diag`/`people`/`suggest_voice`/`label_confirmed`/`mine`/`alert`/`minimal` 等。
  - 端点：`/start` `/stop` `/state` `/setup` `/summary` `/click` `/minimal` `/mode`；`/prep/*`（topic/notes/doc/vault/vaults/vault/set/terms）；`/terms/*`；`/voiceprint/*`（new/select/delete/rename）；`/voice/*`（name/forget/enroll）；`/utterance/*`（card/fix/text/confirm/label）；`/card/regenerate`。
- **采集 macOS-only**（CoreAudio Process Tap + AVAudioEngine + Swift 助手）；核心跨平台。Windows 采集另列，不在本任务。
- 现有 web UI 的渲染函数（renderRow/renderCard）、SSE 处理、面板逻辑可复用/重构进客户端。

## 关键交互逻辑（单卡轮播）
- 维护 `cards[]`、`currentIndex`、`followNewest`(默认开)、`locked:Set`。
- 新 `card` 事件：push；若 followNewest && !locked.has(current) && currentIndex===last → 跳到新卡；否则 currentIndex 不动，更新计数/角标。
- `card_update`：若目标卡 locked → 忽略；否则原地更新。
- 锁定按钮 toggle locked；‹ › 改 currentIndex；圆点点击跳转。
- 分隔条：mousedown 拖拽改上下 flex 比例，dblclick 复位，限位 min-height。

## 验收
- 可点的客户端原型，接真实后端（启动 core 后能看到转写/卡片实时进来）。
- 布局符合上述设计；单卡轮播/锁定/跟随最新/分隔条拖拽逻辑正确。
- 浅色主题；顶栏开始/停止可用；状态面板显示 /setup 数据。

## 不做 / 另列
- 不重写后端；不做 Windows/Linux 采集；logo 精修与吉祥物待定（矢量稿见 `/tmp/mascot.html`）。
- 回答语言设置、屏幕识别 = 后续需求（见 ROADMAP.md），不在本任务。

## 参考
- 设计稿：`/tmp/client-light3.html`（浅色最终）、`/tmp/client-light2.html`、`/tmp/mascot.html`。
- 现有 UI：`prototype/ui/index.html`；后端：`prototype/wintalk/server.py`（端点）、`session.py`（事件/状态）。
- 路线图：`ROADMAP.md`。

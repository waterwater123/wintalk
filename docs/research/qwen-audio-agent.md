# qwen-audio-agent 语音对话实现研究报告

> 研究对象：`QwenAudio/qwen-audio-agent`
> 研究基线：`git clone --depth 1`，HEAD = `cafb2c577e6637d37197e70cf0e727b9ed55e652`（`feat(desktop): streamline onboarding and macOS permission recovery (#642)`），与任务给定 HEAD 一致。
> 研究方法：仅依据一手来源（仓库源码、README、`docs/` 官方文档）。未运行任何需要 API key 的代码；所有结论落到 `文件路径:行号`，并附 GitHub 链接（`blob/main`，行号以本次 clone 的 `cafb2c5` 为准）。
> 标注约定：【事实】= 源码/文档可直接验证；【推测】= 基于命名/行为的合理推断，仓库内无直接实现证据。

---

## TL;DR

- **架构一句话**：这是一个「前台实时语音 + 后台异步任务」的双层 Agent 运行时——客户端（WebUI/TUI/桌面悬浮球/移动端）只负责采音与播放，通过 **WebSocket（Gateway Client Protocol v7.0，JSON 文本帧 + base64 PCM）** 连到本地 **Gateway**；Gateway 再用 **WSS** 连到云端**音频原生 Realtime 大模型**（默认 DashScope 百炼 `qwen-audio-3.1-realtime-plus`），把重活通过 `spawn_thinking` 工具异步委派给 **ACP/A2A 后台 Agent**（Qwen Code/OpenCode/OpenClaw/Codex/Claude Code 等）。
- **语音理解路径**：默认**不是**本地级联 ASR→LLM→TTS，而是**音频原生多模态 Realtime 模型**直接做语音理解+对话+语音合成（OpenAI Realtime 兼容事件协议）。ASR 转写只是模型回传的副产物，用于 UI 与历史。可选本地级联前端（HuggingFace `speech-to-speech`、MiniCPM-o）。
- **VAD/断句**：**服务端（模型侧）断句**，默认 `smart_turn_v2`（3.1）/`smart_turn`（3.0）语义断句；Omni 用 `semantic_vad`，OpenAI/Google/StepFun/火山用 `server_vad`。**客户端不做 VAD**（无 silero）；桌面端另有本地 sherpa-onnx 唤醒词「你好千问」（KWS，非断句）。
- **打断（barge-in）**：模型发 `input_audio_buffer.speech_started` → Gateway 立即 `response.cancel` 取消生成 + 下发 `playback.clear` → 客户端停掉所有 Web Audio 播放源并回 `playback.cancelled` 回执。Live 全双工模型则「已生成的话说完再停」（`interruptionPlaysOut`）。
- **TTS**：无独立 TTS 调用，语音是 Realtime 模型的 audio 输出模态；默认音色 `longanqian_v3.1`，输出 **24 kHz PCM** 流式 `response.output_audio.delta`。
- **延迟手段**：全链路流式（采集 20 ms 帧→WS→模型流式吐音频→Web Audio 20 ms 调度提前量）；远端播放仅 0.4 s 初始缓冲、本地直连立即播；拥塞时**丢麦克风旧帧/断慢连接**而非排队；`spawn_thinking` 非阻塞保证对话不被任务卡住；保前缀缓存（记忆写入不重发 `session.update`）；单响应槽 FIFO + 看门狗 + 指数退避重连。

---

## 1. 总体架构与音频流向

### 1.1 三个逻辑组件 + Gateway 服务宿主

【事实】逻辑上分三层（不是三个必需进程）：

| 组件 | 职责 |
|---|---|
| **Frontend Agent** | Realtime 模型 + instructions + 上下文 + 前台工具，负责自然对话与轻量工具调用 |
| **Orchestration Runtime** | 纯代码编排：任务/权限/会话/事件/结果投递，**不额外加一个推理模型** |
| **Backend Agent** | 一个可配置的动作 Agent，在用户环境里执行持续任务（ACP/A2A/自定义 BackendPort） |

Gateway 是承载上述能力的服务宿主，客户端只拥有 I/O 与呈现，**客户端不是 Frontend Agent**。
来源：[`docs/architecture/deep-dive.md:14-22`][deep-dive]、[`docs/architecture/overview.md:7-23`][overview]。

### 1.2 进程 / 协议划分

【事实】
- **客户端 ↔ Gateway**：默认单条 **WebSocket**（`/api/realtime`），Gateway Client Protocol **wire v7.0**，控制消息为 UTF-8 JSON 文本帧，**PCM 以 base64 装在 JSON 里**；可选 **WebRTC** 媒体传输（语义路由不变）；任务进度另有 **HTTP SSE**（`/api/tasks/:id/events`）。
  来源：[`docs/gateway-protocol.md:8,248,258-266`][gw-protocol]、[`server/src/transport/gateway-client-transport.mjs:74-78,126-146`][gw-transport]、[`server/src/app/gateway-http-routes.mjs:500-521`][http-routes]（SSE 在 507 行 `text/event-stream`）。
- **Gateway ↔ Realtime 模型服务**：**WSS**（`ws` 库），默认 `wss://dashscope.aliyuncs.com/api-ws/v1/realtime`，`Authorization: Bearer <key>`。
  来源：[`server/src/voice/realtime-provider.mjs:1,281-283`][rt-provider]、[`shared/realtime-provider-definitions.mjs:9`][provider-defs]、[`server/src/voice/providers/dashscope.mjs:20-24,126`][dashscope]。
- **Gateway ↔ 后台 Agent**：ACP（`@agentclientprotocol/sdk`）/ A2A（`@a2a-js/sdk`）/ 自定义适配器，协议细节封在 `server/src/backend/adapters`。来源：[`docs/architecture/deep-dive.md` §1/§9][deep-dive]、[`package.json:347-362`][pkg]。
- **音频快路径**：原始音频帧与输出 delta **绕过语义事件路由器**，只有「已提交的语义输入」才进语义路由。来源：[`docs/gateway-protocol.md:26,562`][gw-protocol]、[`server/src/transport/gateway-client-transport.mjs:335`][gw-transport]（`appendAudio` 直通）、[`server/src/voice/realtime-session-runtime.mjs:1202-1219`][session-runtime]（`AUDIO_APPEND` 门控后 `appendAudio`）。

### 1.3 音频流向图（ASCII）

```
 ┌─────────────────────────── 客户端（只负责 I/O）───────────────────────────┐
 │  WebUI: getUserMedia(AEC/NS/AGC) → AudioWorklet(128样本渲染量子)          │
 │         → 线性插值重采样 16kHz → PCM16LE → base64                          │
 │  TUI : Python sounddevice 16kHz/20ms 块  或  macOS Swift VoiceProcessingIO │
 │  桌面: 内嵌 Gateway + 本地 sherpa-onnx 唤醒词「你好千问」                   │
 └───────────────┬──────────────────────────────────────────▲───────────────┘
                 │ input_audio_buffer.append (JSON/base64)   │ response.output_audio.delta
                 │  WebSocket /api/realtime (GCP v7.0)       │ + playback.clear / voice.state
                 │  [可选 WebRTC: Opus 48k → 重采样 16k]      │ [WebRTC: 24k→48k, 10ms 帧]
                 ▼                                           │
 ┌────────────────────────────── Gateway（本地 Node 进程）────────────────────┐
 │ transport(WS/SSE/WebRTC) → voice/realtime-session-runtime                  │
 │   ├─ RealtimeInputRuntime：speech_started/stopped → 轮次/打断               │
 │   ├─ RealtimeFrontend：单响应槽 FIFO、response.cancel、工具回注              │
 │   ├─ ToolCallHandler：spawn_thinking / memory / web_search …               │
 │   ├─ AnnouncementManager：任务结果等「安全双工窗口」再播报                   │
 │   └─ Orchestration：TaskManager + BackendPort(ACP/A2A)                      │
 └───────────────┬──────────────────────────────────────────▲───────────────┘
                 │ WSS (OpenAI Realtime 兼容事件)             │ 音频/转写/工具调用事件
                 ▼                                           │
        ☁ DashScope 百炼 Realtime（音频原生 S2S 模型，服务端 smart_turn_v2 断句）
                 │  spawn_thinking(objective) 非阻塞委派
                 ▼
        后台 Agent（Qwen Code / OpenCode / OpenClaw / Codex / Claude Code …，ACP）
```

【事实】WebRTC 为可选扩展，媒体在**独立子进程**（`@roamhq/wrtc` + `sharp`）里解码/重采样，经 IPC 回会话运行时；上游模型连接仍是 WSS。输入 48k→16k、输出 24k→48k、10 ms（480 样本）帧。
来源：[`docs/gateway-webrtc-client.md:5-9`][webrtc-doc]、[`server/src/transport/webrtc/media.mjs:137-139,181,207-235`][webrtc-media]、[`server/src/transport/webrtc/pcm.mjs:1-46`][webrtc-pcm]（窗函数 sinc 重采样）、[`server/src/transport/webrtc/media-worker.mjs:13-14`][webrtc-worker]（IPC 8 MiB 背压）、[`packages/webrtc/package.json:26-29`][webrtc-pkg]。

---

## 2. 音频输入（采样率 / 帧长 / 采集方式）

【事实】统一音频契约：**单声道 PCM16 小端，输入 16 kHz / 输出 24 kHz**。
来源：[`server/src/voice/providers/dashscope.mjs:101-102`][dashscope]（`inputSampleRate:16000 / outputSampleRate:24000`）、[`docs/voice-frontends/qwen-audio-realtime.md:83-84`][qwen-rt-doc]。

### 2.1 浏览器 WebUI
- 采集：`navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true, noiseSuppression:true, autoGainControl:true}})`。[`web/src/realtime/useRealtimeVoice.js:981-983`][use-voice]
- **AudioWorklet**（`qwen-audio-microphone`）每个渲染量子（128 样本）把 Float32 通过 `postMessage` 传回主线程，输出端填零避免回授。[`web/src/realtime/microphone-audio-worklet-processor.js:4-24`][worklet-proc]
- 主线程用**保留插值相位的流式线性重采样器**降到 16 kHz，转 PCM16LE base64，发 `input_audio_buffer.append`。[`web/src/realtime/audio.js:23-102,118-130`][web-audio]、[`web/src/realtime/useRealtimeVoice.js:45,1029-1039`][use-voice]
- **没有固定毫秒级成帧**：以 worklet 回调为单位即采即发；发送侧拥塞控制见 §8。
- 麦克风设备热插拔/静音恢复有独立生命周期（重试 500/1000/2000/4000 ms）。[`web/src/realtime/microphone-capture.js:1,34-179`][mic-capture]

### 2.2 终端 TUI
- 默认跨平台：**Python `sounddevice` 助手子进程**，行分隔 JSON 走 stdin/stdout。`RawInputStream` 16 kHz 单声道 int16，`blocksize=max(160, rate//50)=320` 样本 = **20 ms**；`RawOutputStream` 24 kHz，`blocksize=480` = **20 ms**。
  来源：[`tui/src/portaudio-voice-io.mjs:7,21-33`][tui-portaudio]、[`tui/native/portaudio-voice-io.py:13-19,129-135,142-148`][py-voice]。
- **macOS 默认改用 Swift CoreAudio `VoiceProcessingIO`（硬件 AEC）全双工**，`swiftc` 现场编译助手；PortAudio 全双工**无 AEC**（提示用耳机），其它平台默认半双工。
  来源：[`tui/src/runtime-configuration.mjs:166-196`][tui-rtcfg]、[`tui/src/macos-voice-io.mjs:46`][tui-macos]、[`tui/native/macos-voice-io.swift:264-267`][swift-voice]。
- 半双工：采集时关闭输出流、播放时关闭输入流（流切换，非 VAD）；全双工：两流常开。[`tui/native/portaudio-voice-io.py:151-175`][py-voice]

### 2.3 服务端缓冲与背压
- 连接未就绪时最多缓冲 **30 个音频块**。[`server/src/voice/realtime-provider-session.mjs:31`][provider-session]
- 服务端有界发送：音频预算 **512 KiB**、控制 1 MiB、单消息 20 MiB；超限**直接 terminate 慢连接**触发重连，而非逐块丢音频（避免「连着但对话损坏」）。[`server/src/core/websocket-send.mjs:1-3,7-9,29-33`][ws-send]

---

## 3. 语音理解路径（级联 vs 音频原生）

【事实】**默认是音频原生多模态 Realtime 模型，不是本地级联 ASR→LLM→TTS。**
- 默认模型 `qwen-audio-3.1-realtime-plus`（DashScope/百炼），走 **OpenAI Realtime 兼容 WebSocket 事件协议**（`session.update / input_audio_buffer.append / response.create / response.audio.delta / conversation.item.input_audio_transcription.* …`）。
  来源：[`shared/realtime-models/dashscope.mjs:4,7`][ds-models]、[`server/src/voice/providers/dashscope.mjs:97-103,130-165`][dashscope]、[`server/src/voice/providers/openai-compatible-protocol.mjs:13-73`][oai-proto]。
- `session.update` 一次性带上 `instructions`（前端 Agent 提示词）、`tools`（函数调用）、`input_audio_format/output_audio_format:'pcm'`、`turn_detection`。[`server/src/voice/providers/dashscope.mjs:130-165`][dashscope]
- **ASR 转写是模型回传事件**（`conversation.item.input_audio_transcription.completed` 等），Gateway 仅记录用于 UI/历史/任务上下文，理解与生成都在模型内完成。[`server/src/voice/realtime-input-runtime.mjs:12-22,91-108,246-284`][input-runtime]
- 关键调用代码：连接 [`realtime-provider.mjs:281-283`][rt-provider]；会话装配 [`dashscope.mjs:130-165`][dashscope]；事件归一化 [`openai-compatible-protocol.mjs`][oai-proto] / GA 方言 [`ga-protocol.mjs:27-123`][ga-proto]。

【事实】**可替换前端**（同一 Realtime Provider 接口，云端或本地）：
| 前端 | 部署 | 断句 | 备注 |
|---|---|---|---|
| Qwen Audio 3.0/3.1 Realtime | 云（百炼 key） | `smart_turn`/`smart_turn_v2` | 默认，支持函数调用 |
| Qwen Audio 3.1 Live | 云（业务空间专属端点） | `duplex` | 全双工，**原生 Client 委派**，不注册前台工具 |
| Qwen3.5/3.8 Omni Realtime | 云 | `semantic_vad` | 支持视频输入 |
| GPT Realtime 2.1 / GPT-Live 1 | 云（OpenAI key） | `server_vad` / duplex | |
| Gemini Live / Seeduplex / StepAudio | 云 | `server_vad` | |
| **HuggingFace speech-to-speech** | **本地** | `server_vad` | **服务内自带 ASR→LLM→TTS 级联**，无需云 key |
| MiniCPM-o 4.5 | 本地/云 | — | 端到端，支持视频，无工具调用 |

来源：[`README.md` Voice Frontends 表][readme]、[`shared/realtime-models/dashscope.mjs:14-27`][ds-models]、[`shared/realtime-models/openai.mjs:3-15`][oai-models]、[`server/src/voice/providers/s2s.mjs:28-99`][s2s]、[`server/src/voice/providers/dashscope-live.mjs:41-58,75-88`][ds-live]。

【事实】本地级联前端 `speech-to-speech` 用 **GA（2025+）方言**适配器（`output_modalities`、`response.output_text.*`、按类型命名空间的 item id、response metadata 关联），首响应超时放宽到 **60 s**（本地 ASR→LLM→TTS 首包慢）。[`server/src/voice/providers/ga-protocol.mjs:27-123`][ga-proto]、[`server/src/voice/providers/s2s.mjs:41,88`][s2s]。

【事实】Live 前端（`qwen-audio-3.1-live`）内部绑定语音模型 `qwen-audio-4.0-realtime-preview`，`turn_detection:{type:'duplex'}`、`delegation:{type:'client'}`、`tools:[]`，任务委派走原生协议而非前台函数工具。[`server/src/voice/providers/dashscope-live.mjs:14-15,75-88`][ds-live]。

---

## 4. 断句 / 轮次检测（VAD）

【事实】**断句在模型服务端，客户端不做 VAD（仓库内无 silero/webrtcvad 等客户端 VAD）。**
- 默认 Audio 家族：3.0 用 `smart_turn`，3.1 Plus/Flash 用 `smart_turn_v2`；**模式由框架按模型固定，用户不可调 VAD 参数**。[`shared/realtime-models/dashscope.mjs:15,43-50`][ds-models]、[`shared/realtime-models/profile.mjs:16-27`][profile]、[`docs/voice-frontends/qwen-audio-realtime.md:66-68`][qwen-rt-doc]。
- Omni 家族 `semantic_vad`；OpenAI/Google/StepFun/火山 `server_vad`；本地 s2s `server_vad` 且 `interrupt_response:true`。[`shared/realtime-models/dashscope.mjs:16-22`][ds-models]、[`shared/realtime-models/openai.mjs:10`][oai-models]、[`server/src/voice/providers/s2s.mjs:88`][s2s]。
- **仓库内没有 DashScope 的静音阈值/`silence_duration_ms`/`prefix_padding` 常量**——这些参数归服务端所有（全仓 grep 仅见各 provider 的 `turn_detection.type` 字符串）。【事实：未找到客户端可调阈值】

【事实】Gateway 消费模型回传的 VAD/转写事件驱动统一轮次模型：
- `input_audio_buffer.speech_started` → 开始用户轮、打断（§5）；`speech_stopped` → 结束说话、进入 processing、`expectResponseFor`；`committed` → 提交音频。[`server/src/voice/realtime-input-runtime.mjs:80-110,112-135,157-198`][input-runtime]
- `speech_stopped` 带 `reason:'turn_invalid'` 时**丢弃该轮**（模型语义判定此轮无效，如背景人声），回 `transcript.discard`。[`server/src/voice/realtime-input-runtime.mjs:173-190`][input-runtime]
- 轮次状态机统一处理 provider 事件/手动输入/客户端打断。[`server/src/voice/realtime-turn-state.mjs:1-29`][turn-state]

【推测】`smart_turn`/`smart_turn_v2` 从命名与 `turn_invalid` 行为看是**语义级断句**（结合内容判断是否说完，而非纯静音时长），但其内部算法/阈值在 DashScope 服务端，仓库无实现证据。

【事实】**桌面端本地唤醒词**（不是断句）：sherpa-onnx **KWS transducer**，关键词「你好千问」，16 kHz、`keywordsThreshold:0.25`、CPU 单线程；休眠时只把麦克风音频喂给唤醒检测。[`desktop/src/wake-word/sherpa-detector.mjs:20-50`][sherpa]、[`desktop/src/wake-word/model-manager.mjs:95`][wake-model]、[`web/src/realtime/useRealtimeVoice.js:1003-1010`][use-voice]（`wakeWordOnly` 分支）。

---

## 5. 打断（barge-in）与全双工

### 5.1 标准 Realtime 前端的硬打断
【事实】链路（用户插话）：
1. 模型发 `input_audio_buffer.speech_started`。
2. `RealtimeInputRuntime.#startSpeech`：`turns.beginVoice` → `clearResponseCandidate` → `announcementWindow.beginTurn` → `announcements.dismissActive`（丢弃正在排队的任务播报）→ 下发 `playback.clear` → 发 `turn.started` + `voice.state:listening` → 调 `frontend.cancel({reason:'user_interruption', speech:true})`（除非 provider 自行处理打断）。[`server/src/voice/realtime-input-runtime.mjs:112-135`][input-runtime]
3. `RealtimeFrontend.cancel`：`responseQueueGeneration++`、把活跃/排队响应标记 cancelled 并 settle、发 `response.cancel`（单响应槽则 `responseSlot.recover()`），**1 s 宽限**后清理。[`server/src/voice/realtime-provider.mjs:141,953-1005`][rt-provider]
4. 客户端收到 `playback.clear`（或 `voice.state:listening`）→ `stopPlayback`：停掉所有 `AudioBufferSourceNode`、清定时器/队列、对每个活跃响应回 `playback.cancelled` 回执。[`web/src/realtime/useRealtimeVoice.js:415-455,741-746`][use-voice]
5. 客户端也可主动 `interrupt()` → 发 `interrupt` 事件；Gateway 侧 `advanceBoundary + announcementWindow.interrupt + dismissActive + cancelResponse + playback.clear`。[`web/src/realtime/useRealtimeVoice.js:1134-1138`][use-voice]、[`server/src/voice/realtime-session-runtime.mjs:1255-1266`][session-runtime]
6. **文字输入同样触发打断**（`submit` 里 `cancel + clearPlayback`）。[`server/src/voice/realtime-input-runtime.mjs:310-330`][input-runtime]

### 5.2 Live 全双工前端的「软打断」
【事实】`dashscope-live`/`openai-live` 声明 `concurrentVoicePlayback:true` + `interruptionPlaysOut:true`：
- 用户插话**只停播放**，后台任务与排队请求继续跑；通过协议 `interruptPlayback` 帧停模型说话，**模型把已生成的话说完**（不清空已生成音频）。[`server/src/voice/providers/dashscope-live.mjs:54-55`][ds-live]、[`server/src/voice/providers/openai-live.mjs:96-97`][oai-live]、[`server/src/voice/realtime-provider.mjs:953-965`][rt-provider]、[`server/src/voice/realtime-input-runtime.mjs:137-144`][input-runtime]。

### 5.3 声学全双工（AEC）
【事实】浏览器靠 `getUserMedia` 的 AEC/NS/AGC；macOS TUI 靠 CoreAudio VoiceProcessingIO；PortAudio 全双工无 AEC（建议耳机），否则半双工。见 §2。

### 5.4 「任务级全双工」
【事实】更核心的「全双工」是**对话不被后台任务阻塞**：`spawn_thinking` 立即返回、任务进有界队列（默认全局 1 个活跃槽 + 每 owner 1 个），用户可继续说话、随时问进度/取消；结果完成后等安全窗口自然播报。[`docs/architecture/deep-dive.md` §2/§7][deep-dive]、[`server/src/frontend/tools/spawn-thinking-tool.mjs:3-28`][spawn-tool]。

---

## 6. TTS / 音频输出

【事实】**没有独立 TTS 模型/调用**——语音是 Realtime 模型的 audio 输出模态，随 `response.audio.delta` / `response.output_audio.delta` 流式回传。
- 音色：3.1 默认 `longanqian_v3.1`、3.0 `longanqian`；Omni `Ethan`/`Tina`；Live `yunshu`；可 `QWEN_AUDIO_REALTIME_VOICE` 覆盖。[`shared/realtime-models/dashscope.mjs:8,30-56`][ds-models]、[`server/src/voice/providers/dashscope.mjs:120,130-165`][dashscope]。
- 输出 **24 kHz PCM16 base64**；Gateway 转成 `AUDIO_DELTA` 下发。[`server/src/voice/providers/dashscope.mjs:102`][dashscope]、[`web/src/realtime/useRealtimeVoice.js:747-753`][use-voice]。

【事实】**流式播放（Web）**：Web Audio API，`decodePcm`→`AudioBufferSourceNode` 按时间轴调度，**20 ms 调度提前量**；同响应小 chunk 合并；远端传输用 pacing 队列（参数见 §8），本地直连立即 flush。[`web/src/realtime/audio.js:132-141,236-238,240-274,282-366`][web-audio]。

【事实】**流式播放（TUI）**：重采样到 24 kHz 写入 sounddevice 输出回调 deque；`playback.started/ended` 信号由音频回调发出（末块渲染后才报完成）；`playback.mjs` 跟踪响应/取消集合。[`tui/src/playback.mjs:3,26-35`][tui-playback]、[`tui/native/portaudio-voice-io.py:75-113`][py-voice]。

【事实】**播放回执驱动投递**：客户端 `playback.started/ended/cancelled` 回执是 Gateway 认定「结果已送达」的依据，**服务端生成完不算送达**。[`docs/architecture/deep-dive.md` §7][deep-dive]、[`web/src/realtime/useRealtimeVoice.js:400-413`][use-voice]。

【事实】**两种「让模型说话」的注入**：
- `speak()`：`response.create` 带 `conversation:'none'` + 每响应 instructions（不污染对话历史）。[`server/src/voice/realtime-provider.mjs:788-803`][rt-provider]、[`server/src/voice/providers/dashscope.mjs:167-171`][dashscope]。
- `injectResult/injectDelivery`：把任务结果作为 `role:'user'` 的 `<background_work_result>` 文本项 + `response.create`（结果播报指令）注入，等安全窗口。[`server/src/voice/realtime-provider.mjs:805-893`][rt-provider]、[`server/src/voice/providers/dashscope.mjs:173-184`][dashscope]、[`server/src/voice/announcement/announcement-manager.mjs:9-10`][announce-mgr]。

---

## 7. Agent 能力与多轮上下文

### 7.1 工具如何接进语音回路
【事实】前台工具以**函数调用**注入 Realtime 会话（`session.tools`），模型在语音对话中直接发起 `function_call`：
- 核心契约工具：`spawn_thinking`、`update_agent_task`、`get_agent_task_status`、`cancel_agent_task`、`respond_permission`、`get_current_time`；可选：`memory`、`web_search`、`fetch_url`、`knowledge`、`recall`、`notes`、`schedule_reminder`、`enter_sleep` + 动态 MCP/OpenAPI/客户端工具。[`docs/architecture/deep-dive.md` §3][deep-dive]、[`server/src/frontend/frontend-tools.mjs:56-80`][fe-tools]、[`server/src/voice/providers/dashscope.mjs:136-138`][dashscope]。
- 工具循环：`response.function_call_arguments.done` → `ToolCallHandler` 执行 → `function_call_output` 对话项 + `response.create` 续接生成。[`server/src/voice/realtime-session-runtime.mjs:754-781`][session-runtime]、[`server/src/voice/realtime-provider.mjs:654-671,678-714`][rt-provider]、[`server/src/frontend/tools/tool-call-handler.mjs`][tool-handler]。
- 循环安全闸：每轮 **≤12 次调用、≤30 s**、精确重复调用拦截、结果 **≤64 KiB**。[`server/src/frontend/tools/frontend-tool-loop.mjs:1-4,44-50`][tool-loop]。
- `spawn_thinking` **非阻塞**：受理任务即返回，后台 ACP 协调器可 `session_start/session_send` 派发多个独立 Session 后结束本轮，不轮询。[`docs/architecture/deep-dive.md` §2/§4/§8][deep-dive]。

### 7.2 任务结果回到对话
【事实】`AnnouncementManager` 批处理（**120 ms 窗口、≤8 条**），等 `AnnouncementWindow.isBlocked()` 为假（用户不在说、无待决轮、无在播音频）+ **350 ms 安静窗**再注入；重试退避 1 s→10 s、≤8 次、确认超时 120 s；`playback.started` 回执确认。[`server/src/voice/announcement/announcement-manager.mjs:69-92`][announce-mgr]、[`server/src/voice/announcement/announcement-window.mjs:76-89`][announce-window]、[`server/src/voice/realtime-presentation-runtime.mjs:594-600`][presentation]、[`server/src/core/config.mjs:481-509`][config]。

### 7.3 多轮上下文管理
【事实】
- 对话历史由 provider 会话承载；Gateway `conversation-sync` 记录用户/助手转写用于 UI 与任务上下文。[`server/src/voice/realtime-input-runtime.mjs:266-284`][input-runtime]。
- **重连/换前端恢复上下文**：把最近对话（**≤3500 字符**）拼成 `<recent_conversation>` 注入 instructions。[`server/src/conversation/frontend-agent-context.mjs:11,104-131`][fe-context]、[`server/src/voice/realtime-provider.mjs:110`][rt-provider]（`restoreConversationContext` 能力）。
- **长期记忆**：`USER.md`（个性化）/`MEMORY.md`（事实）两个 Markdown，`memory` 工具原子 read/append/replace；会话结束有抽取器补漏。[`docs/architecture/deep-dive.md` §3][deep-dive]。
- 提示词分层：固定 `PROMPT.md`（核心策略）+ `ASSISTANT.md`（实例人设）+ 用户偏好/记忆/最近对话。[`config/frontend-agent/PROMPT.md`][prompt]、[`docs/architecture/deep-dive.md` §3][deep-dive]。

---

## 8. 延迟相关设计

【事实】汇总（均有一手代码）：
1. **全链路流式**：worklet 即采即发（无客户端成帧缓冲）→ WS append → 模型流式吐音频 delta → Web Audio 20 ms 提前量调度。[`web/src/realtime/audio.js:236-238`][web-audio]、[`web/src/realtime/useRealtimeVoice.js:1029-1039`][use-voice]。
2. **首包/播放缓冲**：远端 pacing 队列**初始储备仅 0.4 s**、恢复 0.32 s、低水位 0.12 s、批处理 0.1 s/60 ms；**本地直连（remote=false）立即 flush**；有时间轴余量时不囤可播音频（避免制造语音空隙）。[`web/src/realtime/audio.js:282-366`][web-audio]（参数 286-290）。
3. **拥塞丢帧而非排队**：客户端发送侧 `bufferedAmount` 高水位 **64 KiB**/低水位 16 KiB，超限**丢麦克风旧帧**（宁丢勿囤旧音频增加轮次延迟）；服务端音频预算 512 KiB 超限**断慢连接**走重连。[`web/src/realtime/audio.js:143-144,152-156`][web-audio]、[`server/src/core/websocket-send.mjs:7-9,29-33`][ws-send]。
4. **任务非阻塞**：`spawn_thinking` 立即返回，对话不被工具/长任务卡住；结果批处理 120 ms + 安静窗 350 ms 择机播报。[`docs/architecture/deep-dive.md` §2][deep-dive]、[`server/src/core/config.mjs:481-495`][config]。
5. **保前缀缓存**：记忆写入只刷新缓存、**不重发 `session.update`**（改 instructions = 改 prompt 前缀，会使整场会话前缀缓存失效），新值下次自然会話生效。[`server/src/voice/realtime-provider.mjs:470-484`][rt-provider]、[`server/src/voice/realtime-session-runtime.mjs:469-477`][session-runtime]（中文注释）。
6. **单响应槽治理**：DashScope 每会话单响应槽 → FIFO 排队 + `RealtimeResponseSlot`（占用→超时 cancel→必要时断连重建）；响应启动看门狗 **12 s**（会话层）/ provider 默认 **30 s**（s2s 60 s）；取消宽限 1 s。[`server/src/voice/realtime-response-slot.mjs:4-46`][resp-slot]、[`server/src/voice/realtime-session-runtime.mjs:35`][session-runtime]、[`server/src/voice/realtime-provider.mjs:141,223-225`][rt-provider]、[`server/src/voice/providers/s2s.mjs:41`][s2s]。
7. **重连与音频续接**：指数退避 **500 ms→10 s ±20% 抖动**；连接中缓冲 ≤30 块；稳定 10 s 重置退避。[`server/src/voice/reconnect-backoff.mjs:1-28`][backoff]、[`server/src/voice/realtime-provider-session.mjs:31-32`][provider-session]。
8. **小帧低延迟传输**：TUI 20 ms 块、WebRTC 10 ms 帧；图像注入用 **20 ms 静音**先建立音频时间轴（不开麦也能送视频）。[`tui/native/portaudio-voice-io.py:133,146`][py-voice]、[`server/src/transport/webrtc/media.mjs:232`][webrtc-media]、[`server/src/voice/realtime-provider.mjs:491-503`][rt-provider]。
9. **休眠/唤醒**：空闲 `SleepController` 休眠省成本，本地唤醒词/快捷键唤醒，避免长连接空转。[`server/src/voice/sleep-controller.mjs:1-60`][sleep]。
10. **可观测延迟埋点**：`speech_stopped → tool_call.received → tool_call.result_ready → playback.started` 按 session/turn 关联做前台工具延迟分析。[`docs/configuration/advanced.md:29-34`][advanced]。

【事实：未找到】**没有发现显式的模型「预热/prewarm」代码**；低延迟主要靠常连接 + 全链路流式 + 上述缓冲/背压策略，而非提前推理预热。

---

## 9. 部署形态与依赖

【事实】
- **运行环境**：Node **≥22.22.2**（`.nvmrc=22.22.2`）或 24.15.0+，npm 10+。[`README.md` Installation][readme]、[`.nvmrc`][nvmrc]。
- **安装/启动**：`npm install -g qwen-audio-agent` → `qwenaudio config`（填 key）→ `qwenaudio`（Gateway）+ `qwenaudio tui` / `qwenaudio webui`。CLI bin `qwenaudio`。[`README.md` Quick Start][readme]、[`cli/package.json:7`][cli-pkg]。
- **桌面**：Electron 应用**内嵌 Gateway**（也可连远端），悬浮语音球、本地唤醒、空闲休眠；数据目录与 CLI 隔离。[`README.md` Desktop][readme]、[`docs/architecture/overview.md:23`][overview]、[`server/src/app/gateway-application.mjs:484`][gateway-app]（非 Electron 宿主用 `child_process.fork` 内嵌）。
- **移动端**：Capacitor（android/ios）。[`mobile/`][mobile]。
- **是否依赖云 key**：默认 DashScope 前端**需要百炼 API key**；**可纯本地**：前端选 `speech-to-speech`（本地 ASR/LLM/TTS，配 URL 即可、无需云 key）或 MiniCPM-o，后台设 `none`（仅前端聊天）。[`README.md` Voice Frontends / Backend Agents 表][readme]、[`server/src/voice/providers/s2s.mjs:60-67`][s2s]、[`.env.example`][env]。
- **TUI 额外依赖**：PortAudio 模式需 `python3 + pip install sounddevice`；macOS 用 `swiftc` 编译 CoreAudio 助手。[`tui/native/portaudio-voice-io.py:13-19`][py-voice]、[`tui/src/macos-voice-io.mjs:46`][tui-macos]。
- **WebRTC 可选扩展**：`qwen-audio-agent-webrtc`（原生依赖 `@roamhq/wrtc`、`sharp` 单独打包，主包不含）。[`docs/gateway-webrtc-client.md:20-30,60-66`][webrtc-doc]、[`packages/webrtc/package.json:26-29`][webrtc-pkg]。
- **核心生产依赖**：`ws`、`express`、`zod`、`yaml`、`@agentclientprotocol/sdk`、`@a2a-js/sdk`、`@modelcontextprotocol/sdk`、`sherpa-onnx`（唤醒词）、`electron-updater`、`qrcode`、`selfsigned`、`tar-stream`、`unbzip2-stream`、`@qwen-code/open-computer-use`。[`package.json:347-362`][pkg]。

---

## 10. 关键代码摘录（短）

**1) DashScope provider：采样率 + OpenAI 兼容协议 + Bearer**（[`dashscope.mjs:97-126`][dashscope]）
```js
export const dashscopeProvider = {
  key: 'dashscope', aliases: ['qwen'],
  inputSampleRate: 16000, outputSampleRate: 24000,
  protocol: openAiCompatibleProtocol,
  url: realtimeUrl,                       // wss://dashscope.aliyuncs.com/api-ws/v1/realtime?model=...
  headers: () => ({ Authorization: `Bearer ${connection.credential}` }),
```

**2) 默认模型 + 语义断句**（[`shared/realtime-models/dashscope.mjs:7,43-46`][ds-models]）
```js
export const DEFAULT_DASHSCOPE_REALTIME_MODEL = 'qwen-audio-3.1-realtime-plus'
export const DEFAULT_DASHSCOPE_REALTIME_VOICE = 'longanqian_v3.1'
// qwen-audio-3.1-realtime-plus: { api:'audio', voice:..., turnDetection:'smart_turn_v2' }
```

**3) 用户插话 → 取消生成 + 清播放**（[`realtime-input-runtime.mjs:112-135`][input-runtime]）
```js
#startSpeech(event) {
  const started = this.turns.beginVoice(event.item_id)
  if (!started.accepted) return
  this.announcementWindow.beginTurn(started.context.turnId)
  this.announcements.dismissActive()
  this.#clearPlaybackForInterruption()        // 下发 playback.clear
  if (!event.providerHandlesInterruption)
    this.getFrontend()?.cancel({ reason: 'user_interruption', speech: true })
}
```

**4) 浏览器采集约束 + 即采即发**（[`useRealtimeVoice.js:981-983,1035-1039`][use-voice]）
```js
const media = await navigator.mediaDevices.getUserMedia({
  audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
})
// worklet 回调里：重采样到 16k 后
inputAudioSender.send({ type: GatewayClientEvent.AUDIO_APPEND, audio: pcmBase64(audio) })
```

**5) TUI 20 ms 采集块（sounddevice）**（[`portaudio-voice-io.py:129-135`][py-voice]）
```python
input_stream = sd.RawInputStream(
    samplerate=args.capture_rate, channels=1, dtype="int16",
    blocksize=max(160, args.capture_rate // 50),   # 16k → 320 样本 = 20ms
    callback=capture_callback)
```

**6) 远端播放 pacing 队列参数**（[`web/src/realtime/audio.js:286-290`][web-audio]）
```js
initialBufferSeconds = 0.4, resumeBufferSeconds = 0.32,
lowWaterSeconds = 0.12, batchSeconds = 0.1, batchDelayMs = 60,
```

**7) 本地唤醒词（sherpa-onnx KWS）**（[`sherpa-detector.mjs:26-43`][sherpa]、[`model-manager.mjs:95`][wake-model]）
```js
const keywordSpotter = createKws({ featConfig:{ samplingRate:16000, featureDim:80 },
  modelConfig:{ transducer:{encoder,decoder,joiner}, modelingUnit:'cjkchar', provider:'cpu' },
  keywordsThreshold: 0.25, ... })
// keywords.txt: 'n ǐ h ǎo q iān w èn @你好千问'
```

---

## 11. 值得注意的设计取舍

- **云 S2S 默认 vs 本地级联可选**：默认押注音频原生 Realtime（低延迟、自然打断、函数调用），但用统一 Realtime Provider 接口保留本地级联（s2s/MiniCPM-o）与多家云前端，避免锁死。[`docs/voice-frontends/custom-provider.md`][custom-provider]、[`server/src/voice/providers/registry.mjs`][registry]。
- **能力标志位而非 provider 名分支**：`singleResponseSlot`/`interruptionPlaysOut`/`automaticToolResponses`/`nativeDelegation` 等能力位驱动通用逻辑，供应商方言封在协议适配器里。[`server/src/voice/realtime-provider.mjs:88-138`][rt-provider]。
- **单响应槽的代价**：DashScope 每会话单响应槽 → 必须 FIFO + 槽恢复（cancel→重连），并用 metadata/FIFO 区分「网关请求的响应」与「服务端 VAD 自动响应」。[`server/src/voice/providers/dashscope.mjs:26-37`][dashscope]、[`server/src/voice/providers/ga-protocol.mjs:90-106`][ga-proto]。
- **送达 = 播放回执，而非生成完成**：任务结果以客户端 `playback.started` 为准，打断后不重复播报；配合安全双工窗口避免「抢话」。[`docs/architecture/deep-dive.md` §7][deep-dive]。
- **前缀缓存 vs 上下文新鲜度**：记忆写入延迟到下次自然 `session.update` 生效，换取整场会话前缀缓存不失效。[`server/src/voice/realtime-provider.mjs:470-484`][rt-provider]。
- **拥塞时丢/断 vs 排队**：客户端丢麦克风旧帧、服务端断慢连接，宁可重连也不让旧音频堆积拉高轮次延迟。[`web/src/realtime/audio.js:152-156`][web-audio]、[`server/src/core/websocket-send.mjs:7-9`][ws-send]。
- **硬打断 vs 软打断**：标准 Realtime 立即清播放；Live 全双工让已生成的话说完（更自然），后台任务不受用户插话影响。[`server/src/voice/realtime-input-runtime.mjs:137-144`][input-runtime]。
- **无 AEC 平台的降级**：PortAudio 全双工无回声消除 → 默认半双工 + 手动 `/interrupt`，macOS 用硬件 AEC 全双工。[`tui/src/runtime-configuration.mjs:166-196`][tui-rtcfg]。
- **协议信封归 Gateway 所有**：权限/进度/恢复上下文信封由 Gateway 独占，模型伪造的「像事件」不生效、不入历史。[`docs/architecture/deep-dive.md` §3][deep-dive]、[`server/src/voice/response-guards/reserved-protocol-envelope.mjs`][resp-guards]。

---

## 12. 事实与推测边界 / 未验证项

- 【推测】`smart_turn`/`smart_turn_v2` 为语义级断句：依据命名 + `turn_invalid` 行为推断；**内部算法/静音阈值在 DashScope 服务端，仓库无实现**。
- 【事实：未找到】客户端 VAD（silero 等）、DashScope 可调静音阈值、显式模型 prewarm 代码。
- 【未验证】真实端到端首包/轮次延迟数值：未运行任何需 key 的代码，未做实测；文档仅给出埋点方法（[`docs/configuration/advanced.md:29-34`][advanced]）。
- 【未验证】各云前端账号可用性与计费：README 明确「内置支持不验证 live 账号访问」。[`docs/voice-frontends/qwen-audio-realtime.md`][qwen-rt-doc]。
- 行号以本次 clone 的 `cafb2c5` 为准；GitHub 链接用 `blob/main`，若 main 前进可能漂移。

---

## 引用索引（GitHub `blob/main`）

[readme]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/README.md
[deep-dive]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/docs/architecture/deep-dive.md
[overview]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/docs/architecture/overview.md
[gw-protocol]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/docs/gateway-protocol.md
[webrtc-doc]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/docs/gateway-webrtc-client.md
[qwen-rt-doc]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/docs/voice-frontends/qwen-audio-realtime.md
[advanced]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/docs/configuration/advanced.md
[custom-provider]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/docs/voice-frontends/custom-provider.md
[prompt]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/config/frontend-agent/PROMPT.md
[env]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/.env.example
[nvmrc]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/.nvmrc
[pkg]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/package.json
[cli-pkg]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/cli/package.json
[webrtc-pkg]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/packages/webrtc/package.json
[mobile]: https://github.com/QwenAudio/qwen-audio-agent/tree/main/mobile
[dashscope]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/providers/dashscope.mjs
[ds-models]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/shared/realtime-models/dashscope.mjs
[ds-live]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/providers/dashscope-live.mjs
[oai-proto]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/providers/openai-compatible-protocol.mjs
[oai-models]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/shared/realtime-models/openai.mjs
[oai-live]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/providers/openai-live.mjs
[ga-proto]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/providers/ga-protocol.mjs
[s2s]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/providers/s2s.mjs
[profile]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/shared/realtime-models/profile.mjs
[provider-defs]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/shared/realtime-provider-definitions.mjs
[registry]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/providers/registry.mjs
[rt-provider]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/realtime-provider.mjs
[provider-session]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/realtime-provider-session.mjs
[session-runtime]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/realtime-session-runtime.mjs
[input-runtime]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/realtime-input-runtime.mjs
[turn-state]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/realtime-turn-state.mjs
[resp-slot]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/realtime-response-slot.mjs
[backoff]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/reconnect-backoff.mjs
[sleep]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/sleep-controller.mjs
[announce-mgr]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/announcement/announcement-manager.mjs
[announce-window]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/announcement/announcement-window.mjs
[presentation]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/realtime-presentation-runtime.mjs
[resp-guards]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/voice/response-guards/reserved-protocol-envelope.mjs
[fe-tools]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/frontend/frontend-tools.mjs
[spawn-tool]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/frontend/tools/spawn-thinking-tool.mjs
[tool-loop]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/frontend/tools/frontend-tool-loop.mjs
[tool-handler]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/frontend/tools/tool-call-handler.mjs
[fe-context]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/conversation/frontend-agent-context.mjs
[config]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/core/config.mjs
[ws-send]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/core/websocket-send.mjs
[gw-transport]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/transport/gateway-client-transport.mjs
[http-routes]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/app/gateway-http-routes.mjs
[gateway-app]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/app/gateway-application.mjs
[webrtc-media]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/transport/webrtc/media.mjs
[webrtc-pcm]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/transport/webrtc/pcm.mjs
[webrtc-worker]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/server/src/transport/webrtc/media-worker.mjs
[use-voice]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/web/src/realtime/useRealtimeVoice.js
[web-audio]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/web/src/realtime/audio.js
[worklet-proc]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/web/src/realtime/microphone-audio-worklet-processor.js
[mic-capture]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/web/src/realtime/microphone-capture.js
[tui-portaudio]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/tui/src/portaudio-voice-io.mjs
[py-voice]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/tui/native/portaudio-voice-io.py
[tui-playback]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/tui/src/playback.mjs
[tui-rtcfg]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/tui/src/runtime-configuration.mjs
[tui-macos]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/tui/src/macos-voice-io.mjs
[swift-voice]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/tui/native/macos-voice-io.swift
[sherpa]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/desktop/src/wake-word/sherpa-detector.mjs
[wake-model]: https://github.com/QwenAudio/qwen-audio-agent/blob/main/desktop/src/wake-word/model-manager.mjs

---

## 11. 对照分析：对 WinTalk 的启示（本节为 WinTalk 侧综合，非仓库事实）

> 定位差异先说清：qwen-audio-agent 是**会说话**的全双工语音 Agent（音频原生 S2S + TTS 播放 + 唤醒词）；
> WinTalk 是**不说话**的副驾驶（本地 ASR → 门控 → 文本应答卡，ADR-0005 手动控制、可见面板）。
> 因此 §6 的 TTS/音色/播放调度、§4 的唤醒词整体**不适用**；可迁移的是**轮次模型、取消语义、任务编排与延迟工程**。

### 11.1 机制对照表

| 机制 | qwen-audio-agent | WinTalk 现状 | 可迁移动作 |
|---|---|---|---|
| 断句 | 服务端语义断句 `smart_turn_v2`，另有 `turn_invalid` 丢弃背景人声轮（§4） | silero 纯声学：`min_silence 0.6s` + `max_speech 5s` 强切（`prototype/wintalk/asr.py`）；实测 47% 段混两人、强切吞字需补 0.5s 尾静音（benchmarks 2026-12-19 §8.5） | 用**partial 文本的完整性**干预切段：句法未闭合（疑问词/连词结尾）时延长等待；评估开源语义端点模型做离线 A/B（见 11.3 注意） |
| 打断 | `speech_started` → `response.cancel` + `responseQueueGeneration++` + `playback.clear`，迟到结果按代际丢弃（§5） | 同一人连续片段靠事后 `merge`（45s 窗），**在途 LLM 调用不取消**，旧卡照常生成再被合并/覆盖（`session.py _llm_worker`） | 给每张卡加代际号：新片段到达即 abort 旧 HTTP 流、丢弃迟到结果。省 token、消灭旧卡闪烁 |
| 重活编排 | `spawn_thinking` 非阻塞 + 有界队列；结果等**安全窗口**（用户不在说 + 350ms 安静）再播报（§5.4/§7.2） | 单 worker 队列 + 门控省卡（ADR-0013），方向一致；但卡片在对方说话中途持续流式刷新 | 卡片**更新**批处理、在段边界/静音窗推送；生成中不打断阅读 |
| 前缀缓存 | 记忆写入不重发 `session.update`，避免 instructions 变化击穿前缀缓存（§8.5） | `_card_prompt` 把每轮都变的【最近对话】放最前，术语表/会前材料放后面 → 稳定内容无法命中缓存（`llm.py`）；benchmark 已证缓存命中 input 降价 10–30× | 重排提示词：CARD_SYS + 术语表 + 会前材料在前，滚动对话在最后。用现有 benchmark 口径复测 TTFC/cached |
| 看门狗 | 响应启动 12s/30s 看门狗 + 单响应槽 FIFO + 超时 cancel 重建（§8.6） | `chat timeout=60s`（`llm.py`），对 3s 预算（NFR-1）太宽 | 会中路径加 per-card 看门狗（如 8–10s），超时走已有 `alert` 失败可见 |
| 拥塞策略 | 丢麦克风旧帧/断慢连接，**宁丢勿囤**（§8.3） | 采集→Python 管道无背压策略；声纹 CPU 尖峰时延迟会累积 | 预览/增量路径可丢帧保实时；最终转写路径保全（证据完整性优先，与对方取舍不同） |
| 送达回执 | `playback.started/ended` 回执才算送达，生成完不算（§6） | 已有 click/rescue 埋点，理念一致 | 可补「卡片可见」回执，把「生成≠被看到」纳入漏报归因 |

### 11.2 优先级建议

- **P0（小改动、直接收益）**：① 在途卡取消（代际号）；② 提示词稳定前缀重排；③ 会中 LLM 看门狗。都落在 `session.py`/`llm.py`，可用现有 eval/benchmark 验证。
- **P1（需实验）**：④ partial 文本驱动的切段干预 + 开源语义端点模型离线 A/B（攻击 47% 混段根因，指标用字符一致率 + 归属 FAR）；⑤ 卡片安全窗口推送。
- **P2（需新 ADR）**：⑥ 云端音频原生能力做**定点增强**——如术语密集段用带上下文偏置的云端 ASR 复核（对标 `terms.py` 的事后纠错），或实时转写副产物做对照。注意这要把**原始音频**送云，超出现有「埋点只落文本」的边界，ADR-0008 虽允许云端但需单独决策。
- **不建议照搬**：TTS/音色、唤醒词、全双工播放、Electron 壳——与「可见面板、用户自己开口」的产品定位冲突；音频原生 S2S 整体替换级联也不划算（ADR-0001 已引证：音频对受话人判定增益甚微）。

### 11.3 事实边界提醒

- `smart_turn_v2` 是 DashScope **服务端闭源**能力，仓库里只有类型字符串，**拿不到本地实现**；「语义断句更好」在本仓库语境是【推测】，迁移前必须用 WinTalk 自己的评测集验证。
- 对方不需要说话人归属（单人对话助理），WinTalk 的声纹/聚类难题它没有解法可抄。
- 对方延迟数字未实测（报告 §8 已注明），引用时不要当基准。

### 11.4 追问：能否用它的「音频原生理解」直接出卡？（2026-12-21 补充）

**结论：可行，且不必接受它的语音输出。** 证据：
- 模型能力表 `textOutput: true`（`shared/realtime-models/profile.mjs:2-5`），provider 按能力拼 `session.modalities`（`server/src/voice/providers/dashscope.mjs:59-65,140`）→ 协议层支持 `modalities:['text']` 纯文本响应；官方文档也写明该家族 Output: text, audio（`docs/voice-frontends/qwen-audio-realtime.md:90-91`）。【事实：协议支持；DashScope 服务端实际行为需实测】
- 转写是回传事件（`conversation.item.input_audio_transcription.*`），可只消费转写+轮次事件、不取音频。

**两种接入深度：**
- **A 段级（最小改动）**：保留 silero+paraformer+声纹归属；门控放行后，把该段音频+上下文送音频原生模型出卡 JSON（替换/增强 `llm.make_card`）。收益：术语切碎在音频层还原（比 `terms.py` 事后纠错稳）、语气/迟疑可用于 T1b。代价：上传延迟+音频 token 成本，TTFC 需对照 1.1s 基线实测。
- **B 流级（更接近原形态）**：常驻 WSS，只喂对方 sys 轨 16k PCM，`smart_turn_v2` 语义断句 + `turn_invalid` 滤环境声；我方 mic 轨留本地，以文本 item 注入会话（仓库 `injectResult`/`speak` 模式）。收益：语义断句攻击 47% 混段/强切根因。代价：持续音频上云、双轨同步复杂。
- **B-lite**：只取其转写+断句事件，卡片仍走 deepseek-flash，保住现有提示词与质量投资。

**三个硬前提：**
1. **隐私未决**：ADR-0008 明确「音频是否允许上云仍未决策」（U1），NFR-4 音频不出本机仍有效 → 先决 U1，「仅本地」开关须覆盖音频路径。
2. **证据留本地**：ADR-0004 要求逐字+时间戳；realtime 转写副产物的时间戳保真未验证 → 本地 ASR 仍是证据账本，音频原生只做理解层。
3. **归属不外包**：它是单流单人助理；sys=对方/mic=我 的轨间身份分离必须留在 WinTalk 手里。
4. 预期管理：ADR-0001 已引证音频对**受话人判定**增益甚微——收益在术语还原/语义断句/副语言，不在「是否问我」。

**建议第一步**：用现有 36 分钟录音（有人工真值）做段级 spike：音频理解 vs 现有级联，比术语还原率/卡质量/TTFC/成本；并行起草 U1 ADR。

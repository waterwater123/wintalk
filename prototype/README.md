# wintalk 原型（产品化版本 v0.3）

2026-12-19 · v0.2 基础上按连续使用反馈新增五块：
**声纹三态+档案库**（0026）· **术语表与本地纠错**（0027）· **问题合并/场景锚定/口头更正/选区重答**（0028）·
**会前准备（主题/材料/Obsidian/热词）**（0029）· **只保留最近一次会议录音**（0030）。

## 目录

```
prototype/
  wintalk/          # Python 主干（可安装包）
    cli.py                # 命令行入口
    server.py             # HTTP + SSE + 控制端点（/stop /click /minimal /state /metrics）
    session.py            # 会话状态机 + 话轮→卡片 + 失败可见性 + 口头更正
    terms.py              # 术语表（热词）与 ASR 后本地纠错
    prep.py               # 会前准备：主题 / 材料 / Obsidian 索引 / 关键词检索
    recorder.py           # 录音留存（只保留最近一次）
    voiceprint.py         # CAM++ 声纹：自适应阈值 + 三态 + 档案库（最多 3 个）
    speaker.py            # 单麦模式：说话人在线聚类（对方 A/B/C）+ 已命名声音档案
    paths.py              # 数据目录（~/.wintalk，兼容旧 ~/.meetinghelper）
    asr.py                # VAD(silero) + 流式 ASR(paraformer)，全本地
    llm.py                # DeepSeek 调用 + 应答卡解析 + 事实/策略分离
    metrics.py            # 埋点（只落文本，不落音频）
    eval.py               # 离线评测：覆盖率 / 漏报成因 / 误触 / 档位 / 证据合规 / 延迟 / 归属 FAR-FRR
    hub.py                # 事件总线
  swift/
    capture.swift         # 采集助手：CoreAudio Process Tap(系统音频) + AVAudioEngine(麦克风) → NDJSON
    capture               # 编译产物（不入库）
    probes/               # 调试用探针（源码入库，二进制不入库）
  ui/index.html           # 双栏界面（单文件、零构建）
  eval/                   # 评测夹具：合成样例，零依赖可直接跑（不含任何真实内容）
  out/                    # 运行产物：metrics-<sid>.jsonl / summary-<sid>.json（不入库）
```

## 跑起来

```bash
cd prototype

# 实时采集（首次运行需要麦克风权限）
python -m wintalk.cli --source capture

# 回放（不需要权限）
python -m wintalk.cli --source replay --file sample.wav --speed 10

# 常用开关
#   --no-record      完全不落盘音频（默认保留最近一次会议的双轨录音）
#   --no-llm         只做转写与归属，不出应答卡（无需 API key）
#   --no-voiceprint  不加载声纹模型，麦克风轨不做「我 vs 环境」判定
#   --store-dir DIR  自定义数据目录（默认 ~/.wintalk）
```

浏览器打开 `http://127.0.0.1:8765/`。

> 安装步骤与模型准备见根目录 [README.md](../README.md)。

## 本机数据目录（固定存盘，不入库）

| 内容 | 路径 |
|---|---|
| 声纹档案（最多 3 个） | `~/.wintalk/voiceprints/profiles.json` |
| 术语表（热词） | `~/.wintalk/terms.json` |
| 会前准备（主题/材料/Obsidian 索引） | `~/.wintalk/prep.json` |
| 最近一次会议录音（双轨 WAV + meta.json） | `~/.wintalk/last_session/` |
| 已命名的声音（最多 10 个） | `~/.wintalk/voices.json` |

## 两种采集模式

| 模式 | 前提 | 归属判定 | 出卡来源 |
|---|---|---|---|
| **双轨**（默认） | 对方的声音经过这台 Mac（腾讯会议/钉钉/微信在 Mac 上播放） | 系统音轨=对方（轨即身份 L0），麦克风轨只判"是不是我" | 系统音轨 |
| **单麦** | 对方的声音**不在** Mac 上（手机外放、会议室里说） | 我的声纹剔我 → 剩余在线聚类成 对方 A/B/C（ADR-0031） | 麦克风轨的"对方"簇 |

单麦模式实测（真实录音 189 段）：出卡精确率 100%、对方提问覆盖 97.3%、首次出卡零额外延迟。
代价：约 20% 漏卡风险，卡片上必须标"归属=声纹判定"。

## 离线评测

`wintalk/eval.py` 只读现有产物（`metrics-<sid>.jsonl` + `<sid>.meta.json`），**不改采集代码**。
它的第一个用途，是把上面那句「约 20% 漏卡」**拆成因**——漏在门控判错（`t3_not_need_me`）、
VAD 切碎（`too_short_or_noise`）还是链路失败（`llm_error`），三者修法完全不同，混在一个总数里没法定位。

```bash
cd prototype

# 1. 先看输出长什么样（用合成夹具，纯标准库，不需要模型）
python -m wintalk.eval --metrics eval/sample.metrics.jsonl \
  --labels eval/sample.labels.json --meta eval/sample.meta.json \
  --utterances eval/sample.utterances.ndjson

# 2. 校验计算逻辑本身
python -m wintalk.eval --selftest

# 3. 给自己那场会做标注：先生成骨架，再逐句填 needs_response / tier / is_me
python -m wintalk.eval --meta ~/.wintalk/last_session/<sid>.meta.json --template > labels.json

# 4. 出报告；--format json 存成基线，改动前后直接 diff
python -m wintalk.eval --metrics out/metrics-<sid>.jsonl \
  --labels labels.json --meta ~/.wintalk/last_session/<sid>.meta.json
```

指标口径对齐 ADR-0011 §11.6：**覆盖 / 时效 / 正确，不用采纳率**。
ADR-0004 的「反驳必须带逐字证据」在这里是可机器判定的：凡 `has_flaw=true` 的卡都必须有
非空 `sources`，否则计入违规。ADR-0002 的 `[方括号]` 规则**判不了**——埋点没存答案正文，
要覆盖它得先让 `metrics.py` 记一句 answer 摘要。

**标注文件不要入库**：真实现场的标注含人名与对话原文。放 `out/`（已在 `.gitignore`）
或 `~/.wintalk/` 下，仓库里只留合成夹具。

按段长分桶（复现 `docs/benchmarks/2026-12-19-real-recording.md` §8.4 那张表）需要每段的
`t0/t1`，而 `metrics.py` 现在不记段长——所以要额外抓一份 hub 的 utterance 事件 NDJSON
喂给 `--utterances`。没有它，其余指标照常输出。

## v0.2 相比 v0.1 补了什么

| 能力 | 说明 | 对应 ADR |
|---|---|---|
| 会话状态机 | idle → starting → running → stopping → stopped | 0020 §20.5 |
| **失败可见性** | 麦克风/采集/云端失败都**明确报错**，不静默降级 | 0020 §20.5 |
| **埋点** | 每卡记 TTFC/总耗时/tier/是否点开；每句未出卡记原因；会话结束记统计 | 0022 §22.3 |
| **漏报自查清单** | 会话面板直接列出"哪些句没出卡 + 为什么" | 0011 §11.7 |
| **来源标注** | 事实类无出处不给（标「待核实」）；策略类 `[方括号]`；标文件级来源 | 0022 §22.1 |
| 右栏可折叠 | 按钮或 `⌘⌥H`；窄屏自动收窄条 | 0023 |
| 优雅退出 | Ctrl-C / SIGTERM 也落盘 summary，不丢这场的埋点 | — |
| 界面形态 | 本地 Web（网页零权限，麦克风只在 Swift 助手侧） | 0023 |

## 关键参数（都在 `wintalk/asr.py` 顶部，附实测理由）

- `VAD_THRESHOLD = 0.35` / `VAD_MIN_SILENCE = 0.6s`：原 0.5/0.35 会在自然停顿处切段，
  把"项目"切成"项"+"目"（实测丢字）。
- `TAIL_SILENCE = 0.5s`：流式 paraformer 有 ~0.5s 右看，段末不补静音会吞掉句尾最后几个字。
- 这两个值是**当前实现的默认**，不是决策结论；改 `asr.py` 顶部即可。

## 已知限制

- **单麦模式有精度天花板**：声纹剔我 + 在线聚类出「对方 A/B/C」已经接上（ADR-0031），
  但 L1「是不是我」在远场/外放场景**不承诺达标**（0007 v3，实测依据见
  `docs/benchmarks/2026-12-19-real-recording.md` §8.5：任何阈值都无法同时满足 FAR≤5% & FRR≤10%）。
- ASR 参数照搬离线实验，现场噪声没调过；**热词表还没接**（0019：词表渐进补充，不阻塞交付）。
- 没有本地兜底：「必须有网」（0020 §20.3），云端不可用时明确报错。
- 录音**只留最近一次**（0020 §20.2 的修订版）：双轨 WAV + `meta.json` 写在本机、不上传，
  开新会即覆盖；`--no-record` 则全程不落盘任何音频。
- `⌘⌥H` 是**页面级**快捷键（浏览器需聚焦）；系统级全局热键需要原生能力，暂未做。

## 复现的踩坑（Swift 采集）

1. 聚合设备字典里**不能加** `kAudioAggregateDeviceTapAutoStartKey` / `kAudioSubTapDriftCompensationKey`
   —— 实测会让 `AudioDeviceCreateIOProcIDWithBlock` 永久挂起（无报错）。
2. 设备 UID 要用 **CFString** 读（`Unmanaged<CFString>`），C 字符串 buffer 会拿到乱码 → 同样卡死。
3. `AudioDeviceCreateIOProcIDWithBlock` 的 block 是 **5 个参数**（没有 `inRefCon`）。
4. 必须在**沙箱外**跑（沙箱里拿不到音频进程列表）；Swift 编译要带 `-module-cache-path`。
5. 本机 **AudioToolbox 解不了 AAC**（afconvert / AVAudioFile / AVAssetReader 全失败），
   解码要用 **ffmpeg**（已装 9.1）。

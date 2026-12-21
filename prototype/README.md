# wintalk（v1.0.0-beta.1）

2026-12-21 · 基本可用版（beta）。在此前基础上：
**SenseVoice 终稿复认 + 采纳闸** · **混合会议两路出卡 + 回声去重（无需切模式）** ·
**声纹库（我的档案 3 个 + 常用的人主动录入）** · **界面重设计（开口句/话术双念诵块、卡片锁定、术语标签云、Obsidian 库自动发现、停止/纪要解耦）** ·
**术语领域锚 / 结合本人背景 / 话术每卡都给** · 95 项回归测试。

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
    terms.py              # 术语表（热词）与 ASR 后本地纠错；G1|JVM 垃圾回收器 可加领域锚
    prep.py               # 会前准备：主题 / 材料 / Obsidian 索引 / 关键词检索
    recorder.py           # 录音留存（只保留最近一次）
    voiceprint.py         # CAM++ 声纹：自适应阈值 + 三态 + 档案库（最多 3 个）
    speaker.py            # 单麦模式：说话人在线聚类（对方 A/B/C）+ 已命名声音档案
    paths.py              # 数据目录（~/.wintalk，兼容旧 ~/.meetinghelper）
    asr.py                # VAD(silero) + 流式 ASR(paraformer) + SenseVoice 终稿复认，全本地
    llm.py                # DeepSeek 调用 + 应答卡解析 + 事实/策略分离
    metrics.py            # 埋点（只落文本，不落音频）
    eval.py               # 离线评测：覆盖率 / 漏报成因 / 误触 / 档位 / 证据合规 / 延迟 / 归属 FAR-FRR
    hub.py                # 事件总线
  swift/
    capture.swift         # 采集助手：CoreAudio Process Tap(系统音频) + AVAudioEngine(麦克风) → NDJSON
    capture               # 编译产物（不入库）
    probes/               # 调试用探针（源码入库，二进制不入库）
  ui/index.html           # 双栏界面（单文件、零构建）
  tests/                  # 回归测试（纯标准库 unittest，不需要模型）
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
#   --no-partial     关闭增量文本（左栏不等段结束才出字；省约一半 CPU）
#   --no-final-asr   关闭 SenseVoice 终稿复认（只用流式 paraformer 的最终结果）
#   --store-dir DIR  自定义数据目录（默认 ~/.wintalk）
```

浏览器打开 `http://127.0.0.1:8765/`。

**界面操作（v0.4 重设计）**
- 顶栏主按钮：**开始会议 / 停止会议**（大色块）；快捷键 **空格** = 开始/停止（不在输入框时）。
- 应答卡：**开口句**绿框可直接念，旁有「复制」；卡片底部「复制答案 / 重答」。
- 发言流：悬停浮现 **✓（确认校准）/ ✗（纠正）/ 答 / 不用**；点说话人标签改归属，点正文改转写。
- 会前准备为空且开会中 → 顶部蓝条提醒去填写（「结合你的项目」类问题靠它）。
- ⌘⌥H 折叠右栏；拖动中缝调左右宽度。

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

## 回归测试

```bash
cd prototype && python3 -m unittest discover -s tests
```

纯标准库，**不需要装 sherpa/torch、不需要 API key**，任何机器上都能跑。
`tests/test_terms.py` 把 `docs/benchmarks/` 里那两个真实失败案例（`c ms`→CMS、
`batti`→batch）连同**已知未覆盖的缺口**（`g 一` 不会还原成 G1：短词条 `_max_dist=0`
且中文会断开 ASCII 片段）一起钉住——将来要覆盖它，改断言的同时必须同步 ADR-0027 §3。

顺带说明接线位置：`terms.correct()` 是在 `cli.py` 里以 `post=terms.correct` 挂到
`TrackASR` 上的，也就是 **ASR 出口**（正是 ADR-0027 §1 要求的「ASR 之后」），
capture 与 replay 两条路径共用同一个 `tracks` 字典，所以都会经过它。

## 档位门控（省掉「生成整张卡再丢掉」）

默认路径下，**对方每说一句话都会先生成完整应答卡**，再由卡片自己报出 `tier`；
判为 T3（不需要你回应）时整张卡被丢弃——等于白付一次约 2.1 秒的往返。
`--gate` 在这之前插一次极短的判定（只要档位，`max_tokens=8`、`temperature=0`）：

| 模式 | 行为 | 什么时候用 |
|---|---|---|
| `off`（默认） | 完全不启用，行为与之前逐字节相同 | 日常 |
| `shadow` | 照常出卡，只把门控判定与云端最终档位**都记下来** | **先跑这个采对照数据** |
| `on` | 门控判 T3 就跳过整卡生成 | 仅在 shadow 证明漏判可接受之后 |

```bash
# 1. 影子模式跑一场（会额外增加每张卡约 0.3–0.6s 墙钟时间，只为采数据）
python -m wintalk.cli --source replay --file <你的音频> --gate shadow

# 2. 看门控会不会漏——关键项是 would_have_missed 与 miss_rate_of_skips
python -m wintalk.eval --metrics out/metrics-<sid>.jsonl --labels labels.json --meta <sid>.meta.json
```

**失败一律放行**：门控调用出错时照常出卡，并记一条 `gate_failed` 告警。
门控是省时间的优化，**不许它决定丢卡**。

### 实测结论：不建议开 `on`（2026-12-20 · 真实对话 41 轮 · 82 次云端调用）

| 指标 | 实测 |
|---|---|
| 门控 vs 云端档位一致率 | **63.4%** |
| 门控判 T3 的 32 条里，云端其实会出卡 | **11 条 = 漏判率 34.4%** |
| 门控调用中位延迟 | 280ms |
| 云端判 T3 时整卡调用中位延迟 | **396ms**（T3 输出近乎为空，本来就不贵） |
| 每句非提问实际只省 | **116ms** |

原先以为「非提问轮白付 2148ms」是错的——2148ms 是**真出卡**的耗时，而真出卡不该省。
加一条「对方话轮 ≥100 字必出卡」可把漏判从 11 降到 2，但多花的 6 次调用正好把省下的
2.4 秒吃回去，**净收益≈0，还多背一个拦截层**。所以 `--gate` 保留但默认 `off`。

顺带留下两条**比门控更值钱的实测规律**（它们该进提示词，而不是进拦截层）：

- **长度**：对方 200 字以上的话轮，83% 需要你表态；35 字以下的只有 32%。
- **关系性**：前一轮是**你自己在追问**时，对方这句需要回应的概率是 55%；
  前一轮是对方自己续讲时只有 33%。**判据应该是「对方在回应我吗」，而不是「对方在提问吗」。**

### 漏了怎么办：人工救回，而且救回会被计数

左栏每句都能点开 →「是对方问的 → 出卡」（ADR-0005 的手动控制原则，已实现）。
这条路径写一条 `rescue` 埋点，并标记它**是否曾被门控跳过**：

```
rescued_after_gate   ← 门控判 T3、后来被你手动救回的句子数
```

这就是能不能开 `on` 的最终依据：跳过 200 句、救回 3 句，门控是净赚；
跳过 200 句、救回 40 句，说明阈值太狠。`eval.py` 会把这两个数并排打出来。

但救回**不是免费的**：它要求你在开会时盯着左栏、自己发现「这句居然没出卡」，
而替你判断本来就是这产品的目的；等你点下去、卡生成出来，对话往往已经往前走了。
所以人工救回改变的是**可接受的漏判率**，不是把漏判归零。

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

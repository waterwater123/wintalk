# 答案模型对比实测：deepseek-flash / MiniMax-M3.1-Flash / 本地 Qwen4-35B-A3B

日期：2026-12-18 · 机器：MacBook Pro M3 Max 16C(12P+4E)/40C GPU/64GB · macOS 26.6.2
复现方式：按本文参数配置（key 由环境变量或 `keys.env` 提供；仓库内不含任何明文 key）

## 1. 测量口径（不写清就会被误读）

| 项 | 取值 |
|---|---|
| **TTFC** | 首个**可见正文** token 的毫秒数（`content`，**排除** `reasoning_content`）= 右栏卡片"第一个字出现"的时刻 |
| 完整卡片 | 流结束时刻（`max_tokens=420` 上限） |
| 载荷 | 12 轮转写 + 6 条 KB 块 + 已确认事实，约 970 字符 ≈ **614–783 input tokens** |
| 采样 | 每组 3 次，间隔 1.2s；本地第 1 次为冷启动 |
| 思考开关 | 见 §3，**三家都必须显式处理，否则延迟数字是假的** |

## 2. 结果

| 模型 | TTFC 中位 | 完整卡片 | 解码速率 | input tok | 单次成本 | 备注 |
|---|---|---|---|---|---|---|
| **deepseek-flash**（`thinking:disabled`） | **1114ms**（1003–1117） | **2148ms** | **约 282 c/s** | 613 | ≈¥0.0015 | 3 次全成功，方差最小 |
| **deepseek-v4-pro**（同参数） | **1821ms**（1215–2226） | **4546ms** | **约 107 c/s** | 613 | ≈¥0.001–0.006（峰谷差 3 倍） | 3 次全成功；cached=512；比 flash 慢约 1.6 倍 |
| **omlx Qwen4-35B-A3B**（`enable_thinking:false`） | 热 **435ms** / 冷 **2594ms** | 9210–14989ms | **约 46 c/s** | 677 | ¥0（电） | cached=672 时 TTFC 356–435ms |
| **MiniMax-M3.1-Flash**（`reasoning_effort:minimal` + `reasoning_split:true`） | **6115–6464ms** | ≈7726ms | ≈95 c/s | 783 | ≈¥0.0032（按 420 输出计费） | **run0 可见正文 0 字**；3 次中 1 次没吐出内容 |

**阅读速度换算**：中文舒适阅读约 10–12 c/s ⇒ 本地 46 c/s 是 4 倍、MiniMax 95 c/s 是 8 倍、deepseek 282 c/s 是 25 倍。
**三家都够"边生成边读"**；差别在**首字要等多久**，以及本地必须靠流式补全才不显得慢。

## 3. 四个会骗人的坑（均已实测）

1. **默认思考 = 白烧 token 预算**。`deepseek-flash` 默认思考：400 个 `max_tokens` 全被 `reasoning_tokens=400` 吃掉，正文只剩 23 字，看起来"又慢又短"。必须 `thinking:{type:"disabled"}`。
2. **MiniMax-M3.1-Flash 关不掉思考**。`reasoning_effort:"none"` 与 `thinking:{type:"disabled"}` 均返回 **HTTP 400 "requires adaptive thinking"**；`reasoning_split:false` 也 400（**必须 true**，即思考必须回传客户端）。唯一能压的是 `"minimal"` ⇒ 首字 6s 不是调参能救的。
3. **本地思考开关写法有讲究**：顶层 `enable_thinking:false`、`chat_template_kwargs:{enable_thinking:false}`、`reasoning_effort:"none"` 三种**都有效**；`thinking:{type:"disabled"}` 和 `template:"plain"` **无效且静默**（继续只吐 reasoning、正文 0 字）。omlx `model_settings.json` 里默认 `enable_thinking = True`。
4. **§4 里 `qwen3.5:9b` 的 1147–1753ms 要修正口径**：那是 Ollama 的整包时间、**含思考**，不能与上表 TTFC 直接比。统一口径后，本地 35B 反而比 deepseek-flash 出字更早（435ms vs 1114ms）。

## 4. 成本不是决策因素

按 §1 载荷 + 200 字输出估（牌价：deepseek-flash 输入 ¥1/百万·缓存未命中、命中 ¥0.02、输出 ¥4；MiniMax-M3.1-Flash 输入 ¥1、缓存 ¥0.10、输出 ¥4）：
单卡 deepseek ≈ **¥0.0015**，MiniMax ≈ **¥0.0032**（其中约四分之三买的是看不见的思考 token）。
按 ADR-0001 的 A 档 12–30 次/小时，两小时会议 ≈ **¥0.04–0.09** 与 **¥0.08–0.19**。
⇒ **钱可忽略，分歧全在延迟 / 隐私 / 质量。** MiniMax 的真实代价是"按不可见 token 计费 + 首字 6 秒"。

## 5. 结论

- **MiniMax-M3.1-Flash：会中路径出局**。TTFC 6.1–6.5s 直接吃光 NFR-1 的 3s 预算，思考不可关，且偶发可见正文为 0。
- **本地 Qwen4-35B-A3B：可行，但两个前提**——① 常驻预热（冷启动 2.6s）；② **卡片先出骨架再逐段补全**（即疑问清单 §3 已推导但未决策的那条设计，否则使用者盯 9–15s 空屏）。
  内存：33GB 权重常驻，omlx `final_ceiling≈40.8GB`、当前已载 2 模型占 15.5GB ⇒ 与 ASR/Embedding 同机的余量需在 M1 实测。
- **deepseek-flash：延迟最优**。TTFC 1.1s + 完整 2.1s + 282 c/s，方差最小；**缓存命中后 input 单价降 10–30 倍**（实测 cached 384/512/672），正好契合"同一场会议反复带上下文"的用法。
- **deepseek-v4-pro：留给会后**。TTFC 中位 1821ms 已贴 NFR-1 上限，完整卡片 4.5s 不适合会中推卡；但它是**同账户内质量上限更高的一档**，适合用在"不急"的会后纪要 / 反驳复核 / 待核实清单。
- ⚠️ 你提到的模型名与实际账户不符：可用的是 **`deepseek-flash` 与 `deepseek-v4-pro`**（**没有 v4.1**）；MiniMax 侧 `MiniMax-M3.1-Flash` 存在（同账户还有 M4 / M3 / M2.7 等 11 个）。
- **质量本轮未评**。3 次采样只测延迟。按 ADR-0011 §11.6，质量只能由**离线评测集 + rubric** 判定（**不用采纳率**：即使全部是最优答案也可能一条都不用（ADR-0011 §11.5））。**不要把本表当质量结论**。

## 6. 仍未决

答案模型选哪条，取决于**允许哪些文本上云**（见 ADR-0008、ADR-0020）。

## 7. 证据等级声明

| 结论 | 等级 |
|---|---|
| TTFC / 完整耗时 / 字符速率 / token 用量 | **一手实测**（本机、当日、N=3） |
| 各家"思考不可关闭 / 开关写法" | **一手实测**（HTTP 400 原文与 delta 字段均已记录） |
| 单价 | **二手，未核对官方价目页** → 只用于"成本可忽略"这一数量级判断，不作预算依据 |
| 输出质量 | **未测**，N=3 仅测延迟；评测口径见 ADR-0011 §11.6（覆盖/时效/正确，均不依赖采纳率） |
| 缓存命中后的实际计费档位 | **未测**（只能看到 `prompt_cache_hit_tokens`，未对账账单） |

---

## 附：真实素材首份到位（2026-12-19）与本机解码/ASR 实况

素材：一段 36.23 分钟双人对话录音（本地素材；一方为使用者（男），另一方（女），48 kHz **立体声 AAC**）

**声道判定（决定能否用 ADR-0007 的 L0）**：
| 指标 | 值 | 结论 |
|---|---|---|
| 全局相关系数（前 10 min） | **+0.701** | 两轨高度相关 |
| 最大相关处滞后 | **0 样本（0.0 ms）** | 非"各录一人"的分轨 |
| 声道能量差 | +0.02 dB | 几乎相同 |
| 分段相关（逐分钟） | +0.11 … +0.96 | 随内容浮动，符合**同一空间双麦** |
| 削顶 | <0.001% | 录音质量没问题 |

⇒ **这份属于"单麦/房间"模式，不是双轨**：拿不到 L0 的"轨道即身份"，
   说话人归属退到 **L1（是不是我）/ L2（对方是谁）**，正好是 0007 里承诺最弱的那一档。
   但它是本项目**第一份真实双人素材**，L1 的 FAR/FRR 可以拿它测。

**本机解码实况（推翻 §4 两条）**：
1. **AudioToolbox 解不了这个 AAC**：`afconvert`（4 种格式组合）失败、
   `AVAudioFile.read` 报 `1718449215`=`'fmt?'`、`AVAssetReader` 带 outputSettings 同样失败；
   但 **passthrough（不解码）能正常读到样本** ⇒ 文件完好，是**解码能力缺失**。
   ⇒ §4「ffmpeg 未装（不需要，验证用 afconvert）」**错误**；已装 **ffmpeg 9.1**（按需安装）。
2. **Apple `SpeechTranscriber` 在本机不可用于中文**：
   `requestAuthorization` → raw=1（已授权）、`isAvailable=true`，
   但 **`installedLocales = []`** 且 `supportedLocale(equivalentTo: zh_CN) = nil`，
   `analyzeSequence` 报 `Audio format is not supported`。
   ⇒ §4「**zh_CN/zh_TW 模型已在本机**」**当前不成立**（V11 再+1），
   也意味着 **ADR-0003 选型依据中"放弃 Swift 主干可保住已装好的中文 ASR"这一条红利已消失**。

**因此现在转写不了这份素材**：本地三个 ASR 候选（funasr / sherpa-onnx / modelscope）连同
torch、transformers、openpyxl、python-pptx **全部 MISSING**，无任何模型缓存（`~/.cache/modelscope` 0 文件）。
能立刻做的只有**信号级结构分析**（已做，见上表）+ 装上 ASR 后的实测。

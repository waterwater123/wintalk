# WinTalk

**Win this conversation.** 实时谈话副驾驶：听懂对方在质疑你 / 问你 → 抓出论证漏洞 → 给出带证据的回答和可直接说出口的话术。

中文定位：**赢下这场谈话**。

> 语言：**中文（本文）** · [English](README.en.md)

## 界面

▶ **[60 秒试玩（不用安装，浏览器直接看）](https://waterwater123.github.io/wintalk/demo/)**

**被问住的那一秒，它把对方的话拆开、给你能照念的回答。**

38 秒实录：对方追问 → 应答卡弹出（①开口句可直接念、②话术接着念；判断 / 要点 / 漏洞收进「参考·不用照念」折叠区）。

![动态演示](docs/assets/demo.gif)

▶ [完整演示视频（带声音，38s）](https://github.com/waterwater123/wintalk/releases/download/v1.1.1/wintalk-demo.mp4)

| 主界面 · 发言流（左）+ 应答卡（右）：语义标签 + ①开口句/②话术 + 应对策略，判断/要点/漏洞/来源收进「参考·不用照念」折叠区 |
|---|
| ![主界面](docs/assets/shot-main.png) |

| 会前准备 · 本场/材料/试问分页 + 会议选择器（Obsidian 库自动发现） |
|---|
| ![会前准备](docs/assets/shot-prep.png) |

> 截图取自一场**模拟面试**演示（通用业务推理，不含真实客户名/报价）。
> 界面素材复现见 [docs/assets/README.md](docs/assets/README.md)。

---

## 它是什么

**别在被问住的那一刻哑口无言。**

WinTalk 是你的**实时谈话副驾驶**：对方质疑你、追问你、给你挖坑时，它当场在右栏递给你——

- **开口就能念的答案**：开口句 + 接着念的话术，不用现想；
- **反制的弹药**：抓住对方论证里的漏洞，给你反驳 / 追问的句式；
- **贴合你的底牌**：用你的项目与资料作答、按你的简历约束表述，不是空泛定义。

你只管照常说话，它负责让你**接得住、答得准、说得赢**。会中应答是核心，会后纪要按需生成。

## 核心能力（v1.1.1）

- **实时转写（全本地）**：流式 ASR 增量出字 + SenseVoice 闭段终稿复认——术语碎片大幅减少、补回吞字、带回标点。
- **混合会议自动归属**：线上的人走系统音轨、同屋的人走麦克风聚类，两路都出卡；外放时同一句话两路都收到，按内容自动去重，**无需手动切模式**。
- **网页采集端（会议机零安装）**：会议机用浏览器整屏共享「系统音频（对方）+ 麦克风（你）」双轨，局域网直推 Mac 助手；会议机不装任何软件、不需要管理员权限。
- **应答卡**：卡头**语义标签（提问 / 追问 / 质疑）** + 「回应 mm:ss·说话人」回链；**开口句（念①）+ 话术（念②）** 两个醒目可直接念的块；**应对策略**可切换；判断/要点/漏洞 + 来源收进**「参考·不用照念」折叠区**；锁定移入卡内，锁定的卡不被新卡抽走。
- **立场按话题推断**：不预设角色也能逐话题判「谁的事 / 谁问谁 / 目标」——对方负责的事 + 我方非挑战 → 倾听/确认/问清（尊重边界也是赢），被挑战 → 拿证据防守。
- **声纹库**：「我的声纹」档案最多 3 个、跨会议复用；「常用的人」主动录入（面试官/同事/客户），下次开口自动认得。
- **会前准备**：**本场 / 材料 / 试问** 三分页——主题/目标/角色边界、背景材料 + Obsidian 库（自动发现）、**试问**用同一检索链路验证材料效果。
- **沟通排期 + 长期记忆**：提前建多场、各自准备；「下一场」继承上下文；会后决议/未决项写入 Obsidian「沟通记忆/」，下次自动衔接；按线程分组、开完留档。
- **桌面客户端**：面板分页（声纹 / 准备 / 设置）+ 空态三步引导 + 后端一键启停；阅读保护（锁定的卡不被改写）。
- **停止与纪要解耦**：停止秒停；纪要按需生成。
- **快捷键**：空格 开始/停止，←/→ 更新/更早一张，L 锁定，F 跟随，⌘⌥H 收起工具栏。

## 四个典型场景

| 场景 | 它帮你做什么 |
|---|---|
| **面试** | 技术题即时给出可照读的答案骨架，并按你的简历约束表述 |
| **评审 / 答辩** | 抓住评委质疑里"论据不支撑主张"的那一环，给出追问句式 |
| **竞标 / 谈判** | 对方改口或前后不一致时，给出带时间戳的逐字证据 |
| **争论 / 对线** | 识别维度错位、因果不成立、举证责任错位，给出反驳话术 |

## 快速开始

**一键安装（推荐）**

```bash
git clone https://github.com/waterwater123/wintalk.git
cd wintalk
./install.sh
```

脚本自动完成：建 venv → 装依赖 → 下载模型（silero / paraformer / SenseVoice，约 2GB）→ 编译采集助手 → 生成 `keys.env` 模板。
**可重复运行**，已就绪的步骤自动跳过。装完在 `prototype/keys.env` 填入你的 DeepSeek key，然后：

```bash
cd prototype && .venv/bin/python -m wintalk.cli --source capture
# 浏览器打开 http://127.0.0.1:8765/
```

> 首次运行会自动补齐缺失模型（`--no-download` 可关）；CAM++ 声纹模型首次运行自动拉取。
> 需要 `python3 (3.11+)`、`curl`；有 `uv` 时优先用它装依赖。
> 采集助手：有 `swiftc` 就本地编译，**没有则自动下载预编译版（Apple Silicon）**——无需 Xcode CLT。Intel Mac 需自行编译。

### 桌面客户端（可选，推荐）

不想用浏览器？下载打包好的 macOS app（Apple Silicon）：

- **[Releases 下载 WinTalk-macos-arm64.app.zip](https://github.com/waterwater123/wintalk/releases/latest)** → 解压 → **首次右键「打开」**（未签名/未公证，或 `xattr -dr com.apple.quarantine WinTalk.app`）。
- 客户端是外壳，**仍需先按上面启动后端**（`127.0.0.1:8765`），app 自动连接。
- 或源码运行：`cd client && npm install && npm run dev`（需 Node + Rust 工具链）。

### 网页采集端（会议机零安装，可选）

会议机不能装软件、没有管理员权限？让它用**浏览器**采集，Mac 当助手：

```bash
cd prototype && .venv/bin/python -m wintalk.webcapture --port 9443 --http-port 8765
```

- Mac 端（客户端或浏览器）连 `127.0.0.1:8765`；**会议机浏览器**打开 `https://<Mac 局域网 IP>:9443/capture`（自签证书首次点「高级 → 继续访问」）。
- **配对码**：启动时终端打印 6 位码。采集页先显示配对界面，输入码即可（或直接开 `…/capture?code=<码>`）。只有配对设备能采集，局域网其他设备读不到你的会议；完整助手 API 只在本机 `127.0.0.1`。
- **Windows 会议机**：选「整屏共享」并勾选「共享系统音频」才拿得到对方声音；麦克风轨 = 你。两路音频局域网直推 Mac。
- 需同一局域网；Mac 防火墙放行 9443 / 8765。会议机零安装、无需管理员。

### 手动安装（想逐步控制时）

**前置条件**

- macOS（依赖 CoreAudio Process Tap 抓系统音频、AVAudioEngine 抓麦克风，**不支持其他平台**）
- Python 3.11+
- 麦克风权限（首次运行会弹系统授权）
- 网络（会中答案默认走云端 DeepSeek）

**1. 安装依赖**

```bash
cd prototype
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

实测环境是 Python 3.11.14 / macOS（Apple Silicon），版本已钉在 `requirements.txt` 里。
其中 `modelscope / torch / torchaudio` 只被声纹用到——不需要说话人归属时可以不装，启动加 `--no-voiceprint`。
> 声纹依赖有两个坑：`torch` 与 `torchaudio` 必须同版本（`torchaudio` 冻结在 2.11.1 → 对应 `torch==2.11.0`），以及 `modelscope` 1.40.3 没声明 `addict` 这个传递依赖。`requirements.txt` 已按可用的组合钉死，详见 `docs/adr/0018` §18.8。

**2. 准备 ASR 模型**（约 1 GB，不入库）

CLI 的 `--models` 默认值是**当前目录**下的 `./models`，所以下面都在 `prototype/` 里执行：

```bash
cd prototype && mkdir -p models
curl -L -o models/silero_vad_v5.onnx \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad_v5.onnx
curl -L -o models/asr.tar.bz2 \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-paraformer-bilingual-zh-en.tar.bz2
tar -xjf models/asr.tar.bz2 -C models && rm models/asr.tar.bz2
```

两条直链来自 k2-fsa/sherpa-onnx 的 `asr-models` release，已验证返回 200（VAD 2.3 MB、ASR 1047 MB）。
解压后目录结构应为 `models/sherpa-onnx-streaming-paraformer-bilingual-zh-en/{tokens.txt,encoder.int8.onnx,decoder.int8.onnx}`。

**3.（可选，推荐）SenseVoice 终稿复认模型**（约 1 GB，不入库）

流式 paraformer 负责增量出字（快），闭段后用 SenseVoice 整段重认当最终文本（准，带标点）——
术语切碎/同音错字在源头少一大半。不装也能跑，自动退回单引擎；关闭用 `--no-final-asr`。

```bash
cd prototype/models
curl -L -o sensevoice.tar.bz2 \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2
tar -xjf sensevoice.tar.bz2 && rm sensevoice.tar.bz2
```

说话人模型（CAM++）不用手动下：`modelscope` 首次运行时自动拉取，缓存在 `~/.wintalk/models/cache`。

**4. 配置 API key**

`--keys` 默认读**当前目录**的 `keys.env`（已在 `.gitignore` 中，绝不提交）：

```bash
# prototype/keys.env
WIN_TALK_API_KEY=你的 DeepSeek API key
```

读取优先级：`keys.env` 里的 `WIN_TALK_API_KEY` → 旧变量名 `KEY_DS`（向后兼容）→ 同名环境变量。
也可以直接 `export WIN_TALK_API_KEY=...`。加 `--no-llm` 则只跑转写与说话人归属，不出应答卡。

**5. 编译采集助手并启动**

```bash
# 仍在 prototype/ 目录下
swiftc -O swift/capture.swift -o swift/capture
python -m wintalk.cli --source capture --port 8765
# 浏览器打开 http://127.0.0.1:8765/
```

回放本地音频（不占用麦克风，便于调试）：

```bash
python -m wintalk.cli --source replay --file /path/to/your.wav --speed 10
```

## 工作原理

```
系统音频 + 麦克风（Swift 采集助手 → NDJSON）
      ↓
VAD 切分 → 流式 ASR（本地 paraformer 中英双语）
      ↓
增量文本（对方还在说就出字，中位比最终结果早 4.8 秒）
      ↓
术语纠错（把被切碎的专有名词改回来）
      ↓
说话人归属（声纹 + 三态判定 / 单麦模式在线聚类）
      ↓
是否需要我回应（A/B 档门控 + T1a/T1b/T2/T3 分层）
      ↓
来源与证据（S1 本场对话 / S2 预热资料 / S3 通识；E1–E5 证据等级）
      ↓
应答卡（建议答案 + 漏洞 + 话术，事实与策略分离标注）
      ↓
会后纪要 + 漏报自查清单
```

## 关键设计

**1. A/B 档门控**：显式指向你才主动弹卡（A 档）；隐式或面向集体的只在侧栏标记（B 档）。误触发有预算上限。

**2. 答案分层，且"空输出合法"**：`T1a` 有确定答案（含算术一致性）、`T1b` 需要立场、`T2` 开放问题、`T3` 不需要你回应。判为 T3 时**整卡不出**——不输出也是一种正确输出。

**3. 证据等级 E1–E5，反驳必须带逐字证据**：E1 对方自我矛盾 / E2 与我方资料冲突 / E3 与你说过的话冲突 / E4 与外部事实冲突 / E5 论证结构缺陷。任何"对方说错了"的输出都必须附**原文片段 + 说话人 + 时间戳**，否则只允许提问式措辞。

**4. 立场化边界：策略话术强制留痕**：事实性内容要求出处；策略性、推测性内容（怎么让步、怎么反问）一律用 `[方括号]` 包裹，与事实同框可见。

**5. 双轨 vs 单麦两种采集模式**：对方声音经过本机时用双轨（轨即身份，最准）；不经过本机（如手机外放）时切单麦，靠声纹剔出你自己、剩余片段在线聚类成"对方 A/B/C"。

**6. 说话人归属按"簇"判，不按"句"判**（ADR-0032）：屋里几个人共用一支麦时，逐句比阈值必然出错——短句的声纹相似度天然低（1 秒的句子同一人只有 0.238），判不准就落进"待确认"，而"待确认"显示成「我」，于是整场会看起来全是自己说的。改成**先把整场的话按音色聚成说话人簇，再拿簇中心比你的模板**（同一人簇中心 ~0.66，不同人 ~0.25，实测聚类纯度 95%）。于是"我 vs 别人"和"别人有几个人"由同一套机制给出；顶栏「在场：…」可点开纠正任意一个人的身份，**点一次改这个人说的所有话**。

## 隐私与数据

- **音频不出本机**：没有任何音频上传路径，代码里唯一的网络请求是 `llm.py` 发送**文本**给答案模型。
- **默认只保留最近一次会议录音**（双轨 WAV + 转写 + 卡片元数据），用于事后定位问题；新一场会议开始时替换旧的。
- **完全不留录音**：加 `--no-record` 启动，全程不落盘任何音频文件（已验证：该模式下数据目录里 0 个文件）。
- 声纹档案、术语表、会前资料索引、已命名说话人全部存 `~/.wintalk/`，不上传、不入库。
- **文本会上云**：会中对话转写与你的资料片段会作为 prompt 发给答案模型（默认 DeepSeek）。如不接受，用 `--no-llm` 关闭应答卡。
- 本仓库不含任何真实录音、转写或人名。

## 现状与已知限制

- **v1.1.1（正式版）**：一键安装 + 预编译采集助手 + 模型自动下载 + 打包 `.app`（Releases 可下）；本版重做客户端 UI（面板分页 / 应答卡改造 / 空态引导）+ 沟通排期与长期记忆 + 网页采集端。**未签名/未公证**（首次右键打开）、无自动更新；签名公证待 Apple 开发者证书。已在本机构建并启动验证（新 UI / 连后端 / ASR 就绪）；**纯净机器 install.sh 冷启动仍建议复核**（见 ROADMAP「收口 / 发布」）。
- **仅 macOS**：采集层依赖 CoreAudio / AVAudioEngine。
- **必须有网**：断网时应答卡不可用（转写与归属仍在本地）。
- **声纹模板必须"只有你一个人"录**：模板里混进别人的声音 ⇒ 那一段人会被标成「我」而你会被标成「对方」。用 `prototype/tools/enroll_template.py` 录：安静房间、只有你一人、用**开会实际用的那支麦**、不戴耳机。脚本会做一致性自检，质量不达标直接拒绝保存。
- **声纹注册必须用同一支麦、同一房间**：换通道会把判别裕度从 0.33 降到 0.05（见 `docs/adr/0018`）。戴耳机会让模板走耳麦通道、与会议时的桌麦失配。
- **左栏文字会随说话推进而改写**：增量文本是流式 ASR 的中间态，与最终文本的相似度中位 **0.84**（不是逐字前缀，短段尤其明显）。**最终文本才是准的**；增量只用于抢时间。加 `--no-partial` 可关掉（省约一半 CPU）。
- **单麦远场归属有天花板**：一屋多人共用一支麦时混段率高、"是不是我"的 FAR 难达标；线上会议（对方走系统音）或近场麦才稳。混合会议已能自动两路出卡，但单麦远场的归属精度仍受音频条件限制。
- **ASR 字准率约 77%**（真实会议同源对照，33 分钟手机录音 vs 人工逐字稿，Levenshtein CER 22.6%）。**换更大的模型没用**，实测对比：

  | 转写方案 | 字准率 | 说明 |
  |---|---|---|
  | 本项目的流式 paraformer（实时） | **77.4%** | 当前生产路径 |
  | Whisper large-v3-turbo（1.5GB，批量） | 78.4% | 30 倍大的模型只 +1% |
  | Whisper + 会前术语提示 | 76.8% | 反而 −0.6（被提示词带偏） |
  | LLM 纠错整场文本 | 78.7% | +1.3，且**会改写原话**（与"逐字证据"契约冲突，不采用） |
  | 按说话人隔离音频再转写 | 更差 | 拼接破坏语音连续性；静音掩蔽会触发模型幻觉 |

  ⇒ **准确率的瓶颈是音频，不是模型**：4 个人共用一支麦时，麦克风把整个房间都收进去了。
  所以产品的做法是**把音频条件显性化**：自检面板显示「麦克风轨串音占比 / 系统音轨有没有对方 / 识别到几个人」并给出可执行建议（戴耳机、让对方共享系统音频）。
  见 `docs/adr/0033`。
- **声纹依赖必须版本对齐**：`torchaudio` 已冻结在 2.11.1，它要求 `torch==2.11.0`（**没有 2.11.1 这个版本号**）；torch 与 torchaudio 跨版本 = C++ ABI 不匹配，症状是 `import torch` 时在 `libtorch_cpu` 抛 `Xbyak::Error` 直接 abort。`requirements.txt` 已钉成可用的组合。
- **ASR 侧热词偏置未接入**：当前流式模型不支持上下文偏置，改用"术语表本地纠错 + 把术语注入答案模型"替代。
- **无本地答案模型兜底**：本地大模型路线已实测可行但未接入。
- **知识库检索是关键词打分**，不是向量检索。

## 参与

```bash
git clone https://github.com/waterwater123/wintalk.git
cd wintalk/prototype && python -m wintalk.cli --source replay --file <你的音频>
```

欢迎直接开 issue 或 PR。可上手的方向：

1. **Windows / Linux 采集层**（对应 WASAPI loopback / PulseAudio monitor），接口已按 NDJSON 事件解耦
2. **ASR 侧热词接入**（换成支持上下文偏置的模型，或做解码期约束）
3. **场景预设**（面试 / 评审 / 谈判各一套提示词与阈值）
4. **英文界面与英文 ASR 路径**
5. **评测集与指标**：把"覆盖率 / 首字延迟 / 归属准确率"做成可复现的 eval
6. ~~**单元测试**~~（已有 95 项回归测试，持续补充）：归属三态、聚类合并、应答卡解析、代际取消、回声去重等
7. **本地答案模型兜底**（离线场景）
8. **知识库检索升级**（向量检索或混合召回）
9. **文档与演示素材**（demo GIF、架构图）

## 许可

MIT，见 [LICENSE](LICENSE)。版权主体：**waterwater123**。
商用或双重授权需求请开 [Issue](https://github.com/waterwater123/wintalk/issues/new)。

## 社区

项目在 [LINUX DO](https://linux.do) 发布与讨论，欢迎提意见。

## 致谢与参考

- Meeting-Me（MIT 开源会议助手）— 采集 / AEC 层的思路参考；本项目代码独立，未复制其实现
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) — 本地流式 ASR 与 VAD
- [3D-Speaker / CAM++](https://github.com/alibaba-damo-academy/3D-Speaker) — 说话人嵌入模型
- [Silero VAD](https://github.com/snakers4/silero-vad) — 语音活动检测
- AVeriTeC / TrustNLP 2026 — 自动事实核查的能力上限参考（见 `docs/adr/0004`）

设计决策见 [docs/adr/](docs/adr/)，术语见 [GLOSSARY.md](GLOSSARY.md)，实测见 [docs/benchmarks/](docs/benchmarks/)，后续方向见 [ROADMAP.md](ROADMAP.md)。

注：ADR 编号 0024 未收录于本仓库，也没有任何文件引用它。

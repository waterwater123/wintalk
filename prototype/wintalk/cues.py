"""疑问线索：从**无标点**的 ASR 文本里抓「这句像在问人」的词面证据。

为什么要这个模块：实测 m0 那份 ASR 转写里 `？` 出现 0 次（52,515 字符，
`？?。，、：` 全为 0）——流式 paraformer 不产标点，而流水线里也没有标点恢复环节。
「是不是提问」最强的表层线索被整条抹掉了，模型只能靠语序猜。

本模块只做**词面证据**，不做决定：命中的结果连同长度、上一轮是谁，一起写进提示词，
最终判断仍交给答案模型。实测（用同期人工转写当答案卷，268 段）：
召回 70%、精确 45% —— 当过滤器不够，当输入信号是净增益。
"""
import re

_Q = re.compile(
    r"(什么|怎么|怎样|咋|为啥|为什么|哪(?![怕])|谁|多少|几点|是不是|能不能|"
    r"可不可以|有没有|行不行|好不好|要不要|会不会|用不用|麻烦|请问|你觉得|你怎么|"
    r"你怎么看|到底|还是)")
_Q_EN = re.compile(r"\b(what|how|why|which|who|when|where|do|does|can|could|would)\b", re.I)
# 句末语气词：只在结尾才算，否则「好吗」出现在句中会误报
_Q_TAIL = re.compile(r"(吗|呢|吧)\s*$")


def question_cues(text: str):
    """返回命中的疑问线索列表（可能为空）。"""
    if not text:
        return []
    hits = [m.group(0) for m in _Q.finditer(text)]
    hits += [m.group(0) for m in _Q_EN.finditer(text)]
    tail = _Q_TAIL.search(text.strip())
    if tail:
        hits.append("句末" + tail.group(1))
    seen, out = set(), []
    for h in hits:
        k = h.lower()
        if k not in seen:
            seen.add(k)
            out.append(h)
    return out


def structure_hint(context_lines, text):
    """给答案模型的一句「结构提示」：疑问线索 + 本轮长度 + 上一轮是谁说的。

    后两项来自实测规律（2026-12-20，真实对话 41 轮）：
      · 对方 200 字以上的话轮，83% 需要你表态；35 字以下只有 32%
      · 前一轮是「我」在提问时，对方这句需要回应的概率 55%；对方自己续讲时只有 33%
    """
    n = len(text or "")
    cues = question_cues(text)
    prev = (context_lines or [""])[-1]
    prev_mine = prev.startswith("我")
    bits = []
    if cues:
        bits.append("疑似提问（命中：" + "、".join(cues[:4]) + "）")
    elif n >= 200:
        # 实测：对方 200 字以上的话轮 83% 需要你表态（多为对你上一问的实质回答）
        bits.append(f"长段 {n} 字，多为实质回答，通常需要我表态")
    elif n <= 8 and not prev_mine:
        # 只覆盖「嗯嗯/好的/对」这类极短片段。实测 60 字以下需要回应的只有 32%，
        # 但十几字的正常陈述并不少见，标成附和会误导模型，所以阈值压到 8 字。
        bits.append(f"短句 {n} 字，多为附和或衔接")
    if prev_mine:
        bits.append("上一轮是「我」在问，本句很可能是对它的回答")
    return "【结构提示】" + "；".join(bits) if bits else ""


# 完整问句判定（提前断句用）：只有"看起来已经问完"才允许 0.3s 快切，
# 其余仍走 0.6s 常规静音等待，不动已调好的防切碎参数。
_Q_TAIL_WORDS = ("什么", "怎么", "怎样", "咋", "为啥", "为什么", "多少", "几点", "谁",
                 "哪", "哪里", "哪个", "是不是", "能不能", "可不可以", "有没有",
                 "行不行", "好不好", "要不要", "会不会", "用不用", "吗", "呢", "么")
_CONTINUE_TAIL = ("和", "跟", "还有", "然后", "以及", "并且", "但是", "不过", "那",
                  "所以", "因为", "如果", "就是", "比如", "包括", "或者", "还是")


def question_complete(text: str) -> bool:
    """partial 文本是否已构成完整问句。保守：结尾必须是疑问收束词且非续讲词。
    无疑问尾词的真问句（如"多久能落地"）不触发快切，退回常规等待——宁慢勿碎。"""
    t = (text or "").strip()
    if len(t) < 6:
        return False
    if t.endswith(_CONTINUE_TAIL):
        return False
    if t.endswith(("？", "?")):
        return True
    return t.endswith(_Q_TAIL_WORDS) and bool(question_cues(t))

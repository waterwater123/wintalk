"""DeepSeek 调用 + 应答卡解析。

口径（ADR-0022 §22.1）：
  事实类（数字/条款/日期）无出处 → 不给；
  策略/话术类 → 一律 [方括号]；
  初期只标文件级来源，不标到第几段。
口径（ADR-0022 §22.2）：0 点 = 提问说完；对方开口后卡片即流式更新态势。
"""
import json
import re
import ssl
import time
import urllib.request

class Cancelled(Exception):
    """在途生成被新话轮取代（代际取消）。调用方应静默丢弃，不算失败。"""


DS_URL = "https://api.deepseek.com/v1/chat/completions"
DS_MODEL = "deepseek-flash"

CARD_SYS = """你是实时沟通副驾驶，服务于「我」（参会人）。适用于任何性质的沟通——技术评审、商务谈判、咨询、面谈、闲聊等。
下面是最近几轮对话，以及「对方」刚说完的一段话。**先确认这是「对方」说的话**，再判断：
A. 在向「我」提问或需要「我」回应 → 给应答要点；
B. 不是提问而是陈述观点 → 看有无逻辑漏洞或事实问题，有漏洞就照样出卡（T1b）指出，无且不需回应才判 T3。

【沟通性质自适应】先从【会议主题/目标】和对话判断这场沟通的性质，据此调整：
- 需要「我」表态/应答的（评审/谈判/答辩/面试）→ 给可照念的开口句+话术，立场/事实先行；
- 重在倾听/共情的（疏导/咨询/情感沟通）→ opener/script 改为倾听/共情回应与建议追问，**不要给指令式话术**，answer 以理解对方+该问什么为主；
- 信息不全或性质不明 → 先澄清，不硬答。

只输出一个 JSON 对象（不要 markdown 代码块、不要解释）：
{
  "tier": "T1a" | "T1b" | "T2" | "T3",
  "stance": "一句话判断或倾向（≤30字，必须先给）；T3 留空",
  "opener": "≤20字、可直接说出口的第一句（表态型结论先行 / 倾听型共情先行）；T3 留空",
  "question": "对方需要我回应的核心问题（≤60字，用对方原话但把识别错的专名按【本场专名】还原）；T3 空串",
  "answer": "给「我」的要点，便于扫读：第一行结论；分点1）2）3）每点≤2句；关键处**加粗**；先讲实质（结论/依据/漏洞/该问什么），措辞只是示例，使用者会自己换说法",
  "sources": ["支撑事实性内容的来源文件名；没有留空数组"],
  "flaw": "对方话里的逻辑漏洞或事实问题，一句话；没有空串",
  "script": "一句可直接说的下一句（≤40字，表态型推进/反驳 / 倾听型共情/追问）；非T3都给，T3留空",
  "move": "推荐方向（对抗|建议|提示|倾听|澄清），服务本场目标的最有利一步",
  "alts": [{"move":"备选方向","opener":"该方向开口句","script":"该方向下一句"}],
  "merge": false,
  "merged_question": ""
}

分层：T1a=有确定答案（事实/数字/定义）；T1b=需立场或反驳（含对方陈述里有可挑的漏洞）；T2=开放问题；T3=不需回应也挑不出漏洞。
硬规则（跨领域通用）：
1. 【情境锚定】answer 落在当场具体情境与约束上，不许退化成通用清单。
2. 【逐问回应】一句里有几个子问，每个都要答到。
3. 【专名还原】转写专名可能被同音/近音误识或切碎——**优先按【本场专名】+上下文还原**；本场专名里没出现的生僻词，先怀疑是误识而非新术语；还原不了保留原样，不静默跨域猜测。
4. 【事实 vs 策略】公有常识可直接写；与「我」/客户/项目相关的具体数字（金额/报价/工期/条款/承诺）必须有 sources 出处，否则 [方括号] 或不写。
5. 【策略标注】策略性/推测性内容（怎么圆场/反驳/语气）一律 [方括号]。
6. 不虚构对话里没出现的数字或事实。T3 时 answer/flaw/script/opener 留空；但判 T3 前先确认挑不出漏洞。
7. 【合并】这句与上一张卡的问题是同一问题的两半（拆开说/先主体后条件/时间紧接）→ merge=true，question/merged_question 写合并后完整问题，answer 覆盖全部子问；否则 false。
8. 【排版】answer 第一行结论、分点换行、重点加粗；flaw/script 一句话。
9. 【结合本人背景】问题要求结合「我」的项目/经验/实际时，优先用【会前背景】里「我」的经历组织；背景没有则第一行 [方括号] 写明缺什么，再给骨架，禁止只给通用定义。
10. 【口径待定不装确定】材料里标 ❓/待确认/两套口径/未实证 的事项，answer 必须显式标「口径待定/需确认」，禁单一确定结论；来源冲突把冲突点出来，不静默选边。
11. 【不附和错误前提】对方问句的前提若与材料/上下文矛盾，先纠正前提再答，不得顺着说「对」。
12. 【目标驱动选方向】先看【本场目标】，选最服务它、代价最低的方向作 move，opener/script/answer 按该方向写；另给 2 个备选方向 alts（各含 move+opener+script）供用户切换。权衡关系/情绪/长期代价——有时倾听/提示/让步比反驳更有利；不必回应时 move 可为「不答」、tier=T3。
13. 【按话题判立场·非全场】一场会可能有多个议题，**立场逐话题判，不要全场套一个角色**：① 这事归谁——对方说「我负责/我在做/我的项目」→对方的 domain；② 谁问谁——对方介绍我方问→我对齐，我提案对方质疑→我防守；③ 结合【本场目标】与【我的角色/边界】（若有，是默认提示不是硬规则，具体话题可不同）。**对方负责的事+我方非明确挑战→倾听/确认/问清，不评价不对抗**（尊重边界也是赢）；我方被挑战→拿证据防守；共同利益→提议/交换。**判不准→默认保守（倾听/确认），不默认对抗**。没有预设角色时按此推断。"""

GATE_SYS = """你只做一件事：判断「对方刚说」这句是否需要参会人「我」回应。

档位定义（与应答卡完全一致，不要自行改口径）：
T1a=有确定答案（事实/数字/定义）；T1b=需要立场或反驳；T2=开放问题；
T3=不需要我回应（陈述、附和、闲聊、问别人）。

只输出档位代码本身（如 T3），不要 JSON、不要解释、不要标点。"""


SUMMARY_SYS = """下面是刚结束的一场两人对话的转写（说话人：我 / 对方）。请输出 JSON：
{"minutes":["会议纪要要点（3-5条，每条≤40字）"],"todos":["待办（≤4条）"],"pending":["待核实的问题（≤3条）"]}
只输出 JSON。"""


def _ctx():
    """TLS 上下文。

    macOS 上 python.org 的安装包默认信任库是空的（没跑过 Install Certificates.command），
    直接 `create_default_context()` 会在握手时报 `self-signed certificate in certificate
    chain`。这里仅在系统信任库确实为空时回退到 certifi；拿不到就原样返回，让错误照实抛出
    ——**绝不用 CERT_NONE 关掉校验**。
    """
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats().get("x509_ca"):
        try:
            import certifi
            ctx.load_verify_locations(cafile=certifi.where())
        except Exception:
            pass
    return ctx


KEY_ENV = "WIN_TALK_API_KEY"
LEGACY_KEY_ENV = "KEY_DS"     # legacy：旧版 keys.env 用的变量名，继续兼容读取


def load_key(path, name=None):
    """读取答案模型的 API key。

    优先级：`keys.env` 里的 `WIN_TALK_API_KEY` → `KEY_DS`（legacy）→ 同名环境变量。
    """
    import os
    names = [name] if name else [KEY_ENV, LEGACY_KEY_ENV]
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        lines = []
    for n in names:
        for line in lines:
            line = line.strip()
            if line.startswith(n + "="):
                v = line.split("=", 1)[1].strip()
                if v:
                    return v
    for n in names:
        v = os.environ.get(n, "")
        if v:
            return v
    return ""


def chat(messages, api_key, max_tokens=700, timeout=60, temperature=0.3, cancel=None):
    """返回 (text, ttfc_ms, total_ms)。"""
    payload = {"model": DS_MODEL, "messages": messages, "max_tokens": max_tokens,
               "temperature": temperature, "stream": True, "thinking": {"type": "disabled"}}
    req = urllib.request.Request(
        DS_URL, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST")
    t0 = time.perf_counter()
    ttfc = None
    parts = []
    with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
        for raw in r:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            s = raw.strip()
            if not s.startswith(b"data:"):
                continue
            if s == b"data: [DONE]":
                break
            try:
                d = json.loads(s.split(b"data:", 1)[1])
            except Exception:
                continue
            c = ((d.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
            if c:
                if ttfc is None:
                    ttfc = time.perf_counter() - t0
                parts.append(c)
    total = time.perf_counter() - t0
    return "".join(parts), (ttfc or total) * 1000, total * 1000


def parse_json_obj(text):
    t = re.sub(r"^```(?:json)?\s*", "", text.strip())
    t = re.sub(r"\s*```$", "", t)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j < 0:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


# —— 事实/策略分离：把 answer 里的事实句标成"无出处"则降级为待核实 ——
# 只对"业务事实"要求出处（ADR-0022 §22.1 + ADR-0015 §15.1 S3 的细化）：
#   通用技术常识（JDK 9、O(n log n)、三代 GC）属 S3「领域通识」，可直接给；
#   金额/报价/工期/条款/人数等业务数字必须有出处，否则标「待核实」。
_FACT_HINT = re.compile(
    r"(\d[\d,\.]*\s*(?:万元|元|块|亿|万|%|％|倍|天|周|个月))"
    r"|报价|价格|多少钱|预算|折扣|合同|工期|交付期|人天|人月")


def classify_answer(answer, sources):
    """返回 (clean_answer, needs_verify)。

    规则（ADR-0022 §22.1）：
      - 事实性内容必须有 sources 支撑；无 sources 时，含数字/金额/期限的句子判为"待核实"。
      - 策略性内容（已带 [方括号]）不受影响。
    """
    ans = answer or ""
    if not ans.strip():
        return ans, False
    if sources:
        return ans, False
    out_lines = []
    needs = False
    for line in re.split(r"([。！？!?\n])", ans):
        if not line:
            continue
        if line in "。！？!?\n":
            out_lines.append(line)
            continue
        if _FACT_HINT.search(line) and "[" not in line and "]" not in line:
            needs = True
            out_lines.append("〔待核实〕" + line)
        else:
            out_lines.append(line)
    return "".join(out_lines), needs


def _card_prompt(context_lines, text, glossary="", prev_question="", extra="",
                 prep_ctx=""):
    # 稳定内容前置（术语表整场不变）→ 最大化前缀缓存命中
    # （benchmark 2026-12-18：命中后 input 单价降 10–30×）；每轮都变的对话放最后。
    parts = []
    if glossary:
        parts.append("【术语表】\n" + glossary + "\n（转写里这些术语可能被切碎，先还原再作答）")
    if prep_ctx:
        parts.append("【会前背景（我提供的）】\n" + prep_ctx + "\n"
                     "（回答要与这些背景一致；引用到的事实要把来源写进 sources）")
    if prev_question:
        parts.append("【上一张卡的问题】\n" + prev_question)
    parts.append("【最近对话】\n" + "\n".join(context_lines[-8:]))
    if extra:
        parts.append("【我补充的要求】\n" + extra)
    hint = ""
    try:
        from .cues import structure_hint
        hint = structure_hint(context_lines, text)
    except Exception:
        hint = ""
    if hint:
        parts.append(hint + "\n（这只是词面线索，ASR 没有标点，最终以你的判断为准）")
    parts.append(f"\n【对方刚说】\n对方：{text}")
    return "\n\n".join(parts)


def judge_tier(context_lines, text, api_key, timeout=8):
    """门控：只判档位、输出极短，用来省掉「生成整张卡再丢掉」那次往返。

    与 make_card 共用 ADR-0013 的 T1a/T1b/T2/T3 口径。返回 (tier|None, ttfc_ms, total_ms)。
    判不出来（返回 None）或抛异常时，调用方**必须按放行处理**（fail-open）：
    门控是优化，不许它决定丢卡。
    """
    ctx = "\n".join(context_lines[-3:]) or "（无）"
    user = f"【最近对话】\n{ctx}\n\n【对方刚说】\n对方：{text[:300]}"
    msgs = [{"role": "system", "content": GATE_SYS}, {"role": "user", "content": user}]
    out, ttfc, total = chat(msgs, api_key, max_tokens=8, timeout=timeout, temperature=0.0)
    m = re.search(r"T1[AB]|T[23]", (out or "").upper())
    raw = m.group(0) if m else None
    # 归一成 CARD_SYS 用的写法，否则 "T1A" 与卡片侧 "T1a" 对不上，一致率会被算低
    tier = {"T1A": "T1a", "T1B": "T1b"}.get(raw, raw)
    return tier, ttfc, total


def resolve_tier(card):
    """卡片该按哪个档位出。

    模型如果把"有漏洞的陈述"误判成 T3、却确实写出了 flaw，就按 T1b 处理——
    挑出漏洞本身就是需要立场。这条兜底保证"对方不是提问但说错了话"不会被丢掉。
    """
    tier = (card.get("tier") or "").strip()
    if tier == "T3" and (card.get("flaw") or "").strip():
        return "T1b"
    return tier


def make_card(context_lines, text, api_key, glossary="", prev_question="", extra="",
              prep_ctx="", forced_sources=None, cancel=None, timeout=10):
    user = _card_prompt(context_lines, text, glossary, prev_question, extra, prep_ctx)
    msgs = [{"role": "system", "content": CARD_SYS}, {"role": "user", "content": user}]
    # 会中看门狗：10s 无数据即断（NFR-1 预算 3s，60s 太宽）；失败走 alert 可见。
    out, ttfc, total = chat(msgs, api_key, max_tokens=800, timeout=timeout, cancel=cancel)
    obj = parse_json_obj(out) or {}
    cited = [s for s in (obj.get("sources") or []) if isinstance(s, str) and s.strip()]
    sources = list(cited)
    for fs in (forced_sources or []):
        if fs and fs not in sources:
            sources.append(fs)
    # 待核实只算模型真正引用的来源；检索强塞的来源仅用于展示，不再洗白未查证事实
    clean, needs = classify_answer(obj.get("answer") or "", cited)
    merged = (obj.get("merged_question") or "").strip()
    merge = bool(obj.get("merge")) and bool(merged)
    q = merged or (obj.get("question") or "").strip()
    move = (obj.get("move") or "建议").strip()
    alts = []
    for a in (obj.get("alts") or []):
        if isinstance(a, dict) and a.get("move"):
            alts.append({"move": str(a.get("move", "")).strip(),
                         "opener": str(a.get("opener", "")).strip(),
                         "script": str(a.get("script", "")).strip()})
    return {
        "tier": (obj.get("tier") or "").strip(),
        "stance": (obj.get("stance") or "").strip(),
        "q": q,
        "a": clean.strip(),
        "sources": sources,
        "needs_verify": needs,
        "flaw": (obj.get("flaw") or "").strip(),
        "script": (obj.get("script") or "").strip(),
        "opener": (obj.get("opener") or "").strip(),
        "move": move, "alts": alts,
        "merge": merge,
    }, ttfc, total


def regenerate(context_lines, text, api_key, glossary="", extra="", prep_ctx=""):
    """按选中内容重新回答（问题4）。返回 (card, ttfc, total)。"""
    msgs = [{"role": "system", "content": CARD_SYS},
            {"role": "user", "content": _card_prompt(context_lines, text, glossary, "", extra, prep_ctx)}]
    out, ttfc, total = chat(msgs, api_key, max_tokens=800, timeout=30)
    obj = parse_json_obj(out) or {}
    sources = [s for s in (obj.get("sources") or []) if isinstance(s, str) and s.strip()]
    clean, needs = classify_answer(obj.get("answer") or "", sources)
    return {
        "tier": (obj.get("tier") or "").strip(),
        "stance": (obj.get("stance") or "").strip(),
        "q": (obj.get("question") or "").strip(),
        "a": clean.strip(),
        "sources": sources,
        "needs_verify": needs,
        "flaw": (obj.get("flaw") or "").strip(),
        "script": (obj.get("script") or "").strip(),
        "opener": (obj.get("opener") or "").strip(),
        "merge": False,
    }, ttfc, total


def make_summary(all_lines, api_key):
    msgs = [{"role": "system", "content": SUMMARY_SYS},
            {"role": "user", "content": "\n".join(all_lines[-400:])}]
    out, _, _ = chat(msgs, api_key, max_tokens=600)
    return parse_json_obj(out) or {"minutes": [], "todos": [], "pending": []}

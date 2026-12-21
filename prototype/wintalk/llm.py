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

CARD_SYS = """你是会议实时应答助手，服务于「我」（参会人）。
下面是最近几轮对话，以及「对方」刚说完的一段话。**先确认这是「对方」说的话**，再分两条路判断：
A. 如果它在向「我」提问或需要「我」回应 → 给出应答要点（该说什么，而不是逐字稿）；
B. 如果它**不是提问**，而是对方在陈述观点 → 检查这个观点有没有逻辑漏洞或事实问题；
   有漏洞就照样出卡（判 T1b），把漏洞和反驳话术给出来；没有漏洞也不需要回应时，才判 T3。

只输出一个 JSON 对象（不要 markdown 代码块、不要解释）：
{
  "tier": "T1a" | "T1b" | "T2" | "T3",
  "stance": "一句话给出你的判断或倾向（≤30字，必须先给，例如「该选 G1，别碰 CMS」「这个说法站不住，缺界定」）；T3 时留空",
  "opener": "≤20字、可直接念出口的第一句（结论/立场先行，口语化，不要称呼语）；T3 时留空",
  "question": "对方需要我回应的核心问题（≤60字，尽量用对方原话，但要把被切碎/识别错的术语还原正确）；T3 时为空串",
  "answer": "给「我」的应答要点，排版便于扫读：第一行给结论；随后分点 1）2）3），每点独立一行、≤2句；关键结论/数字/术语用 **加粗**；禁止一整段不换行。内容先把实质讲清楚（结论、数字、依据、要挑的漏洞）；措辞只是示例，使用者会自己换说法",
  "sources": ["支撑 answer 中事实性内容的来源文件名；没有就留空数组"],
  "flaw": "如果对方话里有逻辑漏洞或明显事实问题，用一句话指出；没有则空字符串",
  "script": "一句可直接念的下一句（口语化、≤40字）：有漏洞→反驳/追问；无漏洞→把答案往前推一步的展开/过渡/举例。每张非T3卡都要给，T3 时留空",
  "merge": false,
  "merged_question": ""
}

分层：T1a=有确定答案（事实/数字/定义）；T1b=需要立场或反驳，**包括对方不是提问、但其陈述里有可挑的漏洞**；
T2=开放问题；T3=既不需要我回应、也挑不出漏洞（纯附和、闲聊、问别人、无实质主张的过渡话）。
硬规则：
1. 【场景锚定】answer 必须落在问题给出的**具体场景与约束**上。问题里出现"AI 服务""高并发""频繁创建大对象和缓存""配置动态刷新"这类限定时，answer 就必须针对这个场景给做法，不许退化成通用清单。
2. 【逐问回应】一个问题里有几个子问（"…区别是什么，…你怎么调"），answer 必须**每个子问都给到**，不许只答第一问。
3. 【术语还原】转写里的专有名词可能被切碎或错写（如 "c ms"=CMS、"dnq"=G1、"batti"=batch）。先按【术语表】还原再作答；还原不了就保留原样，**不要猜成别的领域**（把 CMS 当成"内容管理系统"是典型错误）。术语表里带括号领域注的（如「G1（JVM 垃圾回收器）」）**必须**按该领域理解；没有领域注、上下文又不足以确定领域时，answer 开头先写明按哪个领域理解（如「按 JVM 的 G1 来说」），不许静默跨域猜测。
4. 【事实 vs 策略】通用技术常识（语言、框架、算法的公有知识）可以直接写进 answer；只有与「我」/客户/项目相关的具体数字（金额、报价、工期、条款、人名承诺）才必须在 sources 里有出处，否则用 [方括号] 包起来或不写。
5. 【策略标注】策略性/推测性内容（怎么圆场、怎么反驳、建议语气）一律用 [方括号] 包起来，例如 [我倾向先确认口径再谈价]。
6. 不要虚构对话里没有出现过的数字或事实。T3 时 answer/flaw/script/opener 留空；
   但**判 T3 之前必须先确认挑不出漏洞**——只要 flaw 有内容，就不该是 T3。
7. 【合并规则】如果【对方刚说】这句与【上一张卡的问题】其实是**同一个问题的两半**（对方把一句话拆开说、或先说主体再补条件、时间上紧接），则 "merge": true，"merged_question" 与 "question" 都写合并后的完整问题，answer 必须覆盖合并后问题的**全部**子问；否则 merge=false。
8. 【排版】answer 必须第一行结论、随后分点换行，重点用 **加粗**（界面会渲染加粗与换行）；flaw/script 保持一句话。
9. 【结合本人背景】问题要求"结合你的项目/经验/落地/简历/实际"时，answer 必须优先用【会前背景】里「我」的项目与经历组织（做了什么、怎么做的、量化结果），定义最多一句铺垫；会前背景没有相关内容时，answer 第一行用 [方括号] 写明缺什么（如 [需要你的项目背景：项目名/你负责什么/量化结果]），随后给"按你项目填"的骨架，禁止只给通用定义。"""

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
              prep_ctx="", forced_sources=None, cancel=None):
    user = _card_prompt(context_lines, text, glossary, prev_question, extra, prep_ctx)
    msgs = [{"role": "system", "content": CARD_SYS}, {"role": "user", "content": user}]
    # 会中看门狗：10s 无数据即断（NFR-1 预算 3s，60s 太宽）；失败走 alert 可见。
    out, ttfc, total = chat(msgs, api_key, max_tokens=800, timeout=10, cancel=cancel)
    obj = parse_json_obj(out) or {}
    sources = [s for s in (obj.get("sources") or []) if isinstance(s, str) and s.strip()]
    for fs in (forced_sources or []):
        if fs and fs not in sources:
            sources.append(fs)
    clean, needs = classify_answer(obj.get("answer") or "", sources)
    merged = (obj.get("merged_question") or "").strip()
    merge = bool(obj.get("merge")) and bool(merged)
    q = merged or (obj.get("question") or "").strip()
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

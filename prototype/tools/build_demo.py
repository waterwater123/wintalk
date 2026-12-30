#!/usr/bin/env python3
"""生成免安装回放页 docs/demo/index.html（纯静态，无后端）。

输入：
  client/ui/index.html      —— 产品前端 UI（单一来源，UI 更新后重跑本脚本即可）
  docs/demo/events.json     —— 用 `python -m wintalk.cli --source replay ...` 跑一遍后抓的 SSE 事件流
输出：
  docs/demo/index.html      —— 单文件：UI + 假 fetch/EventSource + 按时间轴回放 DEMO 事件

用法：
  python prototype/tools/build_demo.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "client" / "ui" / "index.html"
EVENTS = ROOT / "docs" / "demo" / "events.json"
OUT = ROOT / "docs" / "demo" / "index.html"

TITLE = "WinTalk — 60 秒试玩（预录回放，不用安装）"

# 假后端：只回答 UI 启动时会 fetch 的几个只读接口，让界面进入「录制中」可渲染状态。
# 数据取自演示录音对应的会前准备（模拟面试 · 订单履约中台），不含任何真实信息。
STUB = r"""<script>
(function(){
  // 演示页专用：把所有后端请求 stub 掉，界面只靠回放脚本喂事件，不联网、不需要后端。
  window.__WINTALK_DEMO__ = true;
  const routes = {
    '/prep': {comm_id:'demo', topic:'后端开发工程师 · 终面（模拟）', goal:'拿到这个岗位的 offer，同时把项目讲清楚',
      role:'履约模块负责人', boundary:'',
      notes:'候选人项目：订单履约中台。技术栈 Spring Boot、MySQL、Redis、Kafka。\n背景：从单体里拆出履约模块，其中库存预占、超时释放两块是自研，其余复用公司既有框架。\n角色：履约模块负责人，带 3 个人。\n结果：大促期间履约链路 P99 从 800ms 降到 300ms，服务器成本下降 40%（按大促 7 天机器账单对比去年同期口径计算）。',
      docs:[], vault:'', vault_count:0, vault_status:{}},
    '/prep/vaults': {vaults:[]},
    '/terms': {terms:['履约中台','库存预占','超时释放','P99','幂等','大促']},
    '/setup': {items:[
      {label:'麦克风权限', ok:true, detail:'已授权'},
      {label:'系统音频采集', ok:true, detail:'CoreAudio Tap 就绪'},
      {label:'转写模型（ASR）', ok:true, detail:'流式 + SenseVoice 已加载'},
      {label:'答案模型', ok:true, detail:'就绪'},
      {label:'我的声纹', ok:false, optional:true, detail:'未录 · 外放场景建议录'},
      {label:'会前准备', ok:true, detail:'主题 + 背景材料'}]},
    '/state': {state:'running', mode:'dual'},
    '/__client/backend': {running:true},
    '/voiceprint/list': {profiles:[], active:''},
    '/voice/list': {voices:[]},
    '/comms': {comms:[{id:'demo', title:'后端开发工程师 · 终面（模拟）', scheduled_at:'', goal:'拿到这个岗位的 offer，同时把项目讲清楚', role:'履约模块负责人'}], active:'demo'},
    '/people': {people:[]},
    '/voiceprint/prompts': {prompts:[], hint:''},
    '/prompts': {prompts:[], custom:[]}
  };
  window.fetch = async (url)=>{
    const p = String(url).split('?')[0];
    const body = routes[p] !== undefined ? routes[p] : {ok:true};
    return {ok:true, json:async()=>body, text:async()=>JSON.stringify(body)};
  };
  window.EventSource = class { constructor(){ setTimeout(()=>this.onopen&&this.onopen(),0); } close(){} };
})();
</script>"""

BAR_CSS = r"""<style>
  /* 演示回放条（固定底部，覆盖在产品 UI 之上） */
  #wt-demo-bar{position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:2147483000;
    display:flex;align-items:center;gap:10px;max-width:calc(100vw - 24px);
    background:rgba(15,23,42,.94);color:#e2e8f0;
    font:12.5px/1.4 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
    padding:7px 12px 7px 14px;border-radius:999px;box-shadow:0 8px 28px rgba(15,23,42,.3);white-space:nowrap}
  #wt-demo-dot{width:7px;height:7px;border-radius:50%;background:#94a3b8;flex:none}
  #wt-demo-bar.playing #wt-demo-dot{background:#f87171;animation:wtDemoPulse 1.2s ease-in-out infinite}
  @keyframes wtDemoPulse{50%{opacity:.3}}
  #wt-demo-track{position:relative;width:130px;height:3px;border-radius:2px;background:rgba(255,255,255,.18);overflow:hidden;flex:none}
  #wt-demo-fill{position:absolute;left:0;top:0;bottom:0;width:0;background:#34d399;border-radius:2px;transition:width .1s linear}
  #wt-demo-clock{font-variant-numeric:tabular-nums;opacity:.75;flex:none}
  #wt-demo-replay{cursor:pointer;border:1px solid rgba(255,255,255,.24);background:transparent;color:#e2e8f0;
    border-radius:999px;padding:3px 10px;font:inherit;flex:none}
  #wt-demo-replay:hover{background:rgba(255,255,255,.12)}
  #wt-demo-bar a{color:#34d399;text-decoration:none;font-weight:600;flex:none}
  @media(max-width:820px){#wt-demo-msg{display:none} #wt-demo-track{width:70px}}
</style>"""

BAR_HTML = """<div id="wt-demo-bar" role="status" aria-live="polite">
  <span id="wt-demo-dot"></span>
  <span id="wt-demo-msg">预录回放 · 真实录音 replay，非实时</span>
  <span id="wt-demo-track"><span id="wt-demo-fill"></span></span>
  <span id="wt-demo-clock">00 / 00s</span>
  <button id="wt-demo-replay" type="button">↻ 重播</button>
  <a href="https://github.com/waterwater123/wintalk" target="_blank" rel="noopener">GitHub →</a>
</div>"""

PLAYER = r"""<script>
(function(){
  const DEMO = __EVENTS__;
  const DURATION = __DURATION__;
  const bar = document.getElementById('wt-demo-bar');
  const fill = document.getElementById('wt-demo-fill');
  const clock = document.getElementById('wt-demo-clock');
  const msg = document.getElementById('wt-demo-msg');
  const replayBtn = document.getElementById('wt-demo-replay');
  const W = window.__wt;
  let idx = 0, t0 = 0, timer = null, running = false;

  const fmt = s => { s = Math.max(0, Math.floor(s)); return (s < 10 ? '0' : '') + s; };
  function stopTimer(){ if (timer) { clearTimeout(timer); timer = null; } running = false; }

  function tick(){
    if (!running) return;
    const now = (performance.now() - t0) / 1000;
    while (idx < DEMO.length && DEMO[idx].t <= now) {
      try { W.handle(DEMO[idx].ev); } catch (e) { console.error(e); }
      idx++;
    }
    clock.textContent = fmt(Math.min(now, DURATION)) + ' / ' + fmt(DURATION) + 's';
    fill.style.width = Math.min(100, now / DURATION * 100) + '%';
    if (now >= DURATION && idx >= DEMO.length) { finish(); return; }
    timer = setTimeout(tick, 80);
  }

  function finish(){
    stopTimer();
    bar.classList.remove('playing');
    msg.textContent = '回放结束 · 这是预录的演示录音';
    clock.textContent = fmt(DURATION) + ' / ' + fmt(DURATION) + 's';
    fill.style.width = '100%';
  }

  function play(){
    stopTimer();
    try { W.handle({type:'session_start'}); } catch (e) {}
    try { W.setStatusUI('running'); } catch (e) {}
    idx = 0; t0 = performance.now(); running = true;
    bar.classList.add('playing');
    msg.textContent = '预录回放 · 真实录音 replay，非实时';
    clock.textContent = '00 / ' + fmt(DURATION) + 's';
    fill.style.width = '0%';
    tick();
  }

  replayBtn.addEventListener('click', play);
  setTimeout(play, 350);
})();
</script>"""


def main():
    html = UI.read_text(encoding="utf-8")
    events = json.loads(EVENTS.read_text(encoding="utf-8"))
    duration = 35.0  # 秒；事件流跨度约 33.4s，尾部留 ~1.5s 停读

    if "<title>WinTalk</title>" in html:
        html = html.replace("<title>WinTalk</title>", f"<title>{TITLE}</title>", 1)
    if '<meta charset="utf-8">' in html:
        html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8">' + STUB, 1)
    else:
        raise SystemExit("找不到 <meta charset> 插入点")
    if "</head>" in html:
        html = html.replace("</head>", BAR_CSS + "\n</head>", 1)
    else:
        raise SystemExit("找不到 </head> 插入点")

    player = PLAYER.replace("__EVENTS__", json.dumps(events, ensure_ascii=False)) \
                   .replace("__DURATION__", str(duration))
    if "</body>" in html:
        html = html.replace("</body>", BAR_HTML + "\n" + player + "\n</body>", 1)
    else:
        raise SystemExit("找不到 </body> 插入点")

    OUT.write_text(html, encoding="utf-8")
    print(f"written {OUT.relative_to(ROOT)} ({len(html.encode())} bytes, {len(events)} events, {duration}s)")


if __name__ == "__main__":
    main()

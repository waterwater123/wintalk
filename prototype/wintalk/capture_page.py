# -*- coding: utf-8 -*-
"""局域网网页采集端（双轨）：系统音频=对方(sys) + 麦克风=我(mic)，各自重采样16k单声道 POST /ingest?track=。"""
CAPTURE_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>WinTalk 采集端</title>
<style>
:root{--bg:#f4f6f8;--panel:#fff;--line:#e3e7ec;--fg:#1c2430;--dim:#6b7684;--accent:#059669;--mine:#2563eb}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;padding:22px;max-width:640px;margin:0 auto}
h1{font-size:20px;margin:0 0 4px}.sub{color:var(--dim);font-size:13px;margin-bottom:18px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:14px}
button{font-family:inherit;font-size:16px;font-weight:700;border:none;border-radius:11px;padding:13px 20px;cursor:pointer}
#go{background:var(--accent);color:#fff;width:100%}#stop{background:#dc2626;color:#fff;width:100%;display:none}
.steps{font-size:13px;color:var(--dim);margin:10px 0 0;padding-left:18px}.steps li{margin:4px 0}
.trk{display:flex;align-items:center;gap:10px;margin-top:12px;font-size:13px}
.trk .nm{flex:none;width:120px;font-weight:700}.trk .nm.o{color:#b45309}.trk .nm.me{color:#1d4ed8}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#9aa4b2;margin-right:6px}.dot.on{background:var(--accent)}
.bar{flex:1;height:9px;background:#eef1f4;border-radius:6px;overflow:hidden}.bar>i{display:block;height:100%;width:0;background:var(--accent)}
.kb{flex:none;color:var(--dim);font-size:12px;width:74px;text-align:right}
.warn{background:rgba(217,119,6,.1);border:1px solid rgba(217,119,6,.4);color:#b45309;border-radius:10px;padding:10px 12px;font-size:13px;margin-top:12px;display:none}
</style></head><body>
<h1>🎙 WinTalk 采集端（双轨）</h1>
<div class="sub">同时采集「对方（系统音频）」和「我（麦克风）」，局域网推到 Mac。零安装。</div>
<div class="card">
<button id="go">开始采集</button>
<button id="stop">停止采集</button>
<ol class="steps">
<li>点「开始采集」，弹窗选 <b>整个屏幕</b> + <b>勾选「共享系统音频」</b>（采对方）。</li>
<li>接着会请求<b>麦克风权限</b>，请允许（采你自己）。</li>
<li>正常开会。<b>建议戴耳机</b>，避免对方声音从扬声器串进麦克风。</li>
</ol>
<div class="warn" id="warn"></div>
<div class="trk"><span class="nm o"><span class="dot" id="dotS"></span>对方·系统音</span><div class="bar"><i id="lvlS"></i></div><span class="kb" id="kbS">0 KB</span></div>
<div class="trk"><span class="nm me"><span class="dot" id="dotM"></span>我·麦克风</span><div class="bar"><i id="lvlM"></i></div><span class="kb" id="kbM">0 KB</span></div>
<div class="sub" style="margin-top:10px">采样率 <b id="sr">—</b> · 状态 <b id="st">未开始</b></div>
</div>
<div class="sub">仅 Windows 整屏+共享系统音频能采到对方；选「窗口」无声。本页需 HTTPS（已满足）。</div>
<script>
let sysStream,micStream,ctx,nodes=[],running=false;
const CODE=new URLSearchParams(location.search).get('code')||'';
const $=id=>document.getElementById(id);
function warn(m){$('warn').style.display='block';$('warn').textContent=m;}
function mkProc(stream,track,dot,lvl,kb){
  const src=ctx.createMediaStreamSource(stream);
  const proc=ctx.createScriptProcessor(4096,1,1);
  const gain=ctx.createGain();gain.gain.value=0;
  src.connect(proc);proc.connect(gain);gain.connect(ctx.destination);
  const ratio=ctx.sampleRate/16000;let sending=false,bytes=0;
  proc.onaudioprocess=e=>{
    const inp=e.inputBuffer.getChannelData(0);const n=Math.floor(inp.length/ratio);
    const out=new Int16Array(n);let peak=0;
    for(let i=0;i<n;i++){const v=inp[Math.floor(i*ratio)]||0;peak=Math.max(peak,Math.abs(v));out[i]=Math.max(-32768,Math.min(32767,v*32767));}
    $(lvl).style.width=Math.min(100,peak*140)+'%';
    if(!sending){sending=true;fetch('/ingest?track='+track+'&code='+encodeURIComponent(CODE),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:out.buffer})
      .then(()=>{bytes+=out.length*2;$(kb).textContent=Math.round(bytes/1024)+' KB';}).catch(()=>{}).finally(()=>{sending=false;});}
  };
  $(dot).classList.add('on');nodes.push(src,proc,gain);
}
async function start(){
  $('warn').style.display='none';
  try{ sysStream=await navigator.mediaDevices.getDisplayMedia({video:true,audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}}); }
  catch(e){warn('屏幕采集取消/失败：'+e.message);return;}
  if(!sysStream.getAudioTracks().length){warn('⚠️ 没有系统音频轨！请重选「整个屏幕」并勾选「共享系统音频」。');sysStream.getTracks().forEach(t=>t.stop());return;}
  try{ micStream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}}); }
  catch(e){warn('麦克风未授权（只采到对方，采不到你自己）：'+e.message);micStream=null;}
  ctx=new (window.AudioContext||window.webkitAudioContext)({sampleRate:16000});
  $('sr').textContent=ctx.sampleRate+' Hz';
  mkProc(sysStream,'sys','dotS','lvlS','kbS');
  if(micStream)mkProc(micStream,'mic','dotM','lvlM','kbM');
  sysStream.getVideoTracks()[0].addEventListener('ended',stop);
  running=true;$('go').style.display='none';$('stop').style.display='block';$('st').textContent='采集中';
}
function stop(){
  running=false;nodes.forEach(n=>{try{n.disconnect();}catch(e){}});nodes=[];
  try{ctx&&ctx.close();}catch(e){}
  sysStream&&sysStream.getTracks().forEach(t=>t.stop());micStream&&micStream.getTracks().forEach(t=>t.stop());
  ['dotS','dotM'].forEach(d=>$(d).classList.remove('on'));['lvlS','lvlM'].forEach(l=>$(l).style.width='0');
  $('go').style.display='block';$('stop').style.display='none';$('st').textContent='已停止';
}
$('go').onclick=start;$('stop').onclick=stop;
</script></body></html>"""


PAIR_HTML = r"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>WinTalk 采集端 · 配对</title>
<style>body{font:15px/1.6 -apple-system,"PingFang SC",sans-serif;background:#f4f6f8;color:#1c2430;max-width:420px;margin:0 auto;padding:40px 22px}h1{font-size:19px;margin:0 0 4px}input{font-size:22px;letter-spacing:6px;text-align:center;width:100%;padding:12px;border:1px solid #e3e7ec;border-radius:11px;box-sizing:border-box}button{margin-top:14px;width:100%;font-size:16px;font-weight:700;border:none;border-radius:11px;padding:13px;background:#059669;color:#fff;cursor:pointer}.s{color:#6b7684;font-size:13px;margin:8px 0 18px}</style></head><body>
<h1>🔒 输入配对码</h1><div class="s">在 Mac 终端查看 6 位配对码（启动时打印）。只有配对的设备才能采集，局域网其他设备无法读取你的会议。</div>
<input id="c" inputmode="numeric" maxlength="6" placeholder="______" autofocus>
<button onclick="go()">进入采集</button>
<script>function go(){const v=document.getElementById('c').value.trim();if(v)location.href='/capture?code='+encodeURIComponent(v);}document.getElementById('c').addEventListener('keydown',e=>{if(e.key==='Enter')go();});</script>
</body></html>"""

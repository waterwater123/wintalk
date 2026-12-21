// 浏览器预览 / 开发调试：静态伺服 ui/index.html，其余请求代理到 Python 核心。
// 与 Tauri 内嵌代理（src-tauri/src/proxy.rs）行为一致：同源、无 CORS、后端零改动。
// 用法：node serve.mjs [port]   （默认 8766；后端默认 127.0.0.1:8765，可用 WINTALK_BACKEND_PORT 覆盖）
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const port = Number(process.argv[2] || process.env.PORT || 8766);
const backendPort = Number(process.env.WINTALK_BACKEND_PORT || 8765);
const uiPath = path.join(root, 'ui', 'index.html');

const server = http.createServer((req, res) => {
  const p = (req.url || '/').split('?')[0];
  if (p === '/' || p === '/index.html') {
    const ui = fs.readFileSync(uiPath); // 每次读取：改 UI 刷新即生效
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Content-Length': ui.length });
    res.end(ui);
    return;
  }
  if (p === '/favicon.ico') { res.writeHead(204); res.end(); return; }
  const headers = { ...req.headers, host: `127.0.0.1:${backendPort}`, connection: 'close' };
  delete headers['keep-alive'];
  const up = http.request({ host: '127.0.0.1', port: backendPort, path: req.url, method: req.method, headers }, (r) => {
    res.writeHead(r.statusCode || 502, r.headers);
    r.pipe(res);
  });
  up.on('error', (e) => {
    res.writeHead(502, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({ ok: false, error: 'backend_unavailable', detail: String(e) }));
  });
  req.pipe(up);
});
server.listen(port, '127.0.0.1', () => {
  console.log(`WinTalk client preview → http://127.0.0.1:${port}/  (backend 127.0.0.1:${backendPort})`);
});

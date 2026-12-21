// 手写 icns（现代格式 = 各尺寸 PNG 块），绕开本机罢工的 iconutil。
// 用法：node make-icns.mjs  （先有 app-icon.png；内部用 sips 缩放）
import fs from 'node:fs';
import path from 'node:path';
import { execSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import os from 'node:os';

const root = path.dirname(fileURLToPath(import.meta.url));
const src = path.join(root, 'app-icon.png');
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'wt-icns-'));
const sizes = { icp4: 16, icp5: 32, ic11: 32, ic12: 64, ic07: 128, ic13: 256, ic08: 256, ic14: 512, ic09: 512, ic10: 1024 };
const chunks = [];
for (const [type, s] of Object.entries(sizes)) {
  const out = path.join(tmp, `${s}.png`);
  if (!fs.existsSync(out)) execSync(`sips -z ${s} ${s} "${src}" --out "${out}"`, { stdio: 'ignore' });
  const data = fs.readFileSync(out);
  const head = Buffer.alloc(8);
  head.write(type, 0, 'ascii');
  head.writeUInt32BE(data.length + 8, 4);
  chunks.push(Buffer.concat([head, data]));
}
const body = Buffer.concat(chunks);
const header = Buffer.alloc(8);
header.write('icns', 0, 'ascii');
header.writeUInt32BE(body.length + 8, 4);
const icns = Buffer.concat([header, body]);
const dest = path.join(root, 'src-tauri', 'icons', 'icon.icns');
fs.mkdirSync(path.dirname(dest), { recursive: true });
fs.writeFileSync(dest, icns);
fs.copyFileSync(src, path.join(root, 'src-tauri', 'icons', 'icon.png'));
fs.rmSync(tmp, { recursive: true, force: true });
console.log('icon.icns written:', icns.length, 'bytes');

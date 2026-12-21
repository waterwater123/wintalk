// 生成占位图标（logo 精修另列）：emerald 圆角方块 + 白色对话气泡 + 三点。
// 纯 node（zlib 内置）手写 PNG 编码，无第三方依赖。产物 app-icon.png（1024）。
import zlib from 'node:zlib';
import fs from 'node:fs';

const S = 1024;
const px = Buffer.alloc(S * S * 4); // RGBA，透明底

function crc32(buf) {
  let c, table = [];
  for (let n = 0; n < 256; n++) { c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; table[n] = c >>> 0; }
  let crc = 0xffffffff;
  for (const b of buf) crc = table[(crc ^ b) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type), data]);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
}
function set(x, y, r, g, b, a = 255) {
  if (x < 0 || y < 0 || x >= S || y >= S) return;
  const i = (y * S + x) * 4;
  const ia = a / 255, oa = px[i + 3] / 255, na = ia + oa * (1 - ia);
  if (na === 0) return;
  px[i] = Math.round((r * ia + px[i] * oa * (1 - ia)) / na);
  px[i + 1] = Math.round((g * ia + px[i + 1] * oa * (1 - ia)) / na);
  px[i + 2] = Math.round((b * ia + px[i + 2] * oa * (1 - ia)) / na);
  px[i + 3] = Math.round(na * 255);
}
// 超采样抗锯齿：每个像素 3x3
function paint(fn) {
  for (let y = 0; y < S; y++) for (let x = 0; x < S; x++) {
    let r = 0, g = 0, b = 0, a = 0;
    for (let dy = 0; dy < 3; dy++) for (let dx = 0; dx < 3; dx++) {
      const c = fn(x + (dx + 0.5) / 3, y + (dy + 0.5) / 3);
      if (c) { r += c[0]; g += c[1]; b += c[2]; a += (c[3] ?? 255); }
    }
    if (a > 0) set(x, y, Math.round(r / 9), Math.round(g / 9), Math.round(b / 9), Math.round(a / 9));
  }
}
const inRRect = (x, y, x0, y0, x1, y1, r) => {
  if (x < x0 || x > x1 || y < y0 || y > y1) return false;
  const cx = Math.max(x0 + r, Math.min(x1 - r, x)), cy = Math.max(y0 + r, Math.min(y1 - r, y));
  return (x - cx) ** 2 + (y - cy) ** 2 <= r * r || (x >= x0 + r && x <= x1 - r) || (y >= y0 + r && y <= y1 - r);
};
// 背景：emerald 纵向渐变圆角方块（Apple 图标网格留边）
paint((x, y) => {
  if (!inRRect(x, y, 100, 100, 924, 924, 185)) return null;
  const t = (y - 100) / 824;
  return [Math.round(5 + (4 - 5) * t), Math.round(150 + (120 - 150) * t), Math.round(105 + (87 - 105) * t)];
});
// 白色对话气泡
paint((x, y) => {
  const body = inRRect(x, y, 250, 300, 774, 640, 100);
  const tail = x >= 330 && x <= 480 && y >= 620 && y <= 740 && (y - 620) <= (480 - x) * 0.9 && (y - 620) >= (330 - x) * 0.9 + 0;
  return body || tail ? [255, 255, 255] : null;
});
// 气泡内三个 emerald 圆点
paint((x, y) => {
  for (const cx of [390, 512, 634]) if ((x - cx) ** 2 + (y - 470) ** 2 <= 42 * 42) return [5, 150, 105];
  return null;
});

const raw = Buffer.alloc((S * 4 + 1) * S);
for (let y = 0; y < S; y++) { raw[y * (S * 4 + 1)] = 0; px.copy(raw, y * (S * 4 + 1) + 1, y * S * 4, (y + 1) * S * 4); }
const ihdr = Buffer.alloc(13);
ihdr.writeUInt32BE(S, 0); ihdr.writeUInt32BE(S, 4); ihdr[8] = 8; ihdr[9] = 6;
const png = Buffer.concat([
  Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
  chunk('IHDR', ihdr), chunk('IDAT', zlib.deflateSync(raw, { level: 9 })), chunk('IEND', Buffer.alloc(0)),
]);
fs.writeFileSync(new URL('./app-icon.png', import.meta.url), png);
console.log('app-icon.png written:', png.length, 'bytes');

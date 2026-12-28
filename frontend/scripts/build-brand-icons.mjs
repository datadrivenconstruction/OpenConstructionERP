#!/usr/bin/env node
/**
 * Render the raster app icons from the brand-kit SVGs (never redraw the mark).
 *
 *   node frontend/scripts/build-brand-icons.mjs
 *
 * Source: frontend/public/brand/erp/erp-appicon-512.svg (white tile, readable on
 * light and dark surfaces), erp-appicon-small.svg for 48 px and below, and
 * erp-mark-light.svg where the platform draws its own tile. Uses the Playwright Chromium already
 * installed for e2e, so no new dependency.
 *
 * Writes:
 *   frontend/public/pwa/icon-{192,256,384,512}.png, icon-maskable-512.png
 *   frontend/public/apple-touch-icon.png (180), frontend/public/favicon.ico
 *   desktop/src-tauri/icons: every existing PNG re-rendered at its own size,
 *   icon.ico (16-256) and icon.icns (16-1024).
 *   desktop/src-tauri/installer: header.bmp and sidebar.bmp.
 */
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const here = path.dirname(fileURLToPath(import.meta.url));
const front = path.resolve(here, '..');
const brand = path.join(front, 'public', 'brand', 'erp');
const tauriIcons = path.resolve(front, '..', 'desktop', 'src-tauri', 'icons');
const installer = path.resolve(tauriIcons, '..', 'installer');
const INK = '#181B1F';
const PLATE = '#FFFFFF';

const dataUrl = async (file) =>
  `data:image/svg+xml;base64,${(await fs.readFile(path.join(brand, file))).toString('base64')}`;

async function renderer() {
  // PW_CHANNEL=msedge or chrome reuses an installed browser when Playwright's own is missing.
  const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || undefined });
  const page = await browser.newPage({ deviceScaleFactor: 1 });
  // `scale` < 1 centres the icon; `plate` fills the whole square, for platforms that paint transparency black.
  const render = async (src, size, { scale = 1, plate = null } = {}) => {
    const inner = Math.round(size * scale);
    await page.setViewportSize({ width: size, height: size });
    await page.setContent(
      `<html><body style="margin:0;width:${size}px;height:${size}px;display:flex;align-items:center;` +
        `justify-content:center;background:${plate ?? 'transparent'}">` +
        `<img src="${src}" width="${inner}" height="${inner}"></body></html>`,
    );
    await page.waitForFunction(() => document.images[0]?.complete);
    return page.screenshot({ omitBackground: !plate, clip: { x: 0, y: 0, width: size, height: size } });
  };
  // 24-bit BMP, the only format NSIS accepts for its header and sidebar.
  const bmp = async (width, height, body) => {
    await page.setViewportSize({ width, height });
    await page.setContent(`<html><body style="margin:0;background:${PLATE}">${body}</body></html>`);
    await page.waitForFunction(() => [...document.images].every((i) => i.complete));
    const png = (await page.screenshot()).toString('base64');
    const px = await page.evaluate(async ([b64, w, h]) => {
      const img = new Image();
      img.src = `data:image/png;base64,${b64}`;
      await img.decode();
      const c = document.createElement('canvas');
      c.width = w;
      c.height = h;
      const g = c.getContext('2d');
      g.drawImage(img, 0, 0);
      return Array.from(g.getImageData(0, 0, w, h).data);
    }, [png, width, height]);
    const stride = Math.ceil((width * 3) / 4) * 4;
    const out = Buffer.alloc(54 + stride * height);
    out.write('BM', 0, 'ascii');
    out.writeUInt32LE(out.length, 2);
    out.writeUInt32LE(54, 10);
    out.writeUInt32LE(40, 14);
    out.writeInt32LE(width, 18);
    out.writeInt32LE(height, 22);
    out.writeUInt16LE(1, 26);
    out.writeUInt16LE(24, 28);
    out.writeUInt32LE(stride * height, 34);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        const from = (y * width + x) * 4;
        const to = 54 + (height - 1 - y) * stride + x * 3;
        out[to] = px[from + 2];
        out[to + 1] = px[from + 1];
        out[to + 2] = px[from];
      }
    }
    return out;
  };
  return { render, bmp, close: () => browser.close() };
}

function ico(entries) {
  const head = Buffer.alloc(6 + 16 * entries.length);
  head.writeUInt16LE(1, 2);
  head.writeUInt16LE(entries.length, 4);
  let offset = head.length;
  entries.forEach(([size, png], i) => {
    const o = 6 + 16 * i;
    head.writeUInt8(size >= 256 ? 0 : size, o);
    head.writeUInt8(size >= 256 ? 0 : size, o + 1);
    head.writeUInt16LE(1, o + 4);
    head.writeUInt16LE(32, o + 6);
    head.writeUInt32LE(png.length, o + 8);
    head.writeUInt32LE(offset, o + 12);
    offset += png.length;
  });
  return Buffer.concat([head, ...entries.map(([, png]) => png)]);
}

function icns(entries) {
  const chunks = entries.map(([type, png]) => {
    const h = Buffer.alloc(8);
    h.write(type, 0, 'ascii');
    h.writeUInt32BE(png.length + 8, 4);
    return Buffer.concat([h, png]);
  });
  const total = 8 + chunks.reduce((n, c) => n + c.length, 0);
  const h = Buffer.alloc(8);
  h.write('icns', 0, 'ascii');
  h.writeUInt32BE(total, 4);
  return Buffer.concat([h, ...chunks]);
}

async function pngSize(file) {
  const b = await fs.readFile(file);
  return [b.readUInt32BE(16), b.readUInt32BE(20)];
}

async function walkPngs(dir) {
  const out = [];
  for (const e of await fs.readdir(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) out.push(...(await walkPngs(p)));
    else if (e.name.endsWith('.png')) out.push(p);
  }
  return out;
}

const r = await renderer();
try {
  const app = await dataUrl('erp-appicon-512.svg');
  const small = await dataUrl('erp-appicon-small.svg');
  const mark = await dataUrl('erp-mark-light.svg');
  const at = async (s) => r.render(s <= 48 ? small : app, s);
  const pwa = path.join(front, 'public', 'pwa');
  await fs.mkdir(pwa, { recursive: true });
  for (const s of [192, 256, 384, 512]) await fs.writeFile(path.join(pwa, `icon-${s}.png`), await r.render(app, s));
  await fs.writeFile(path.join(pwa, 'icon-maskable-512.png'), await r.render(mark, 512, { scale: 0.5, plate: PLATE }));
  await fs.writeFile(path.join(front, 'public', 'apple-touch-icon.png'), await r.render(mark, 180, { scale: 0.66, plate: PLATE }));

  await fs.writeFile(
    path.join(front, 'public', 'favicon.ico'),
    ico([[16, await at(16)], [32, await at(32)], [48, await at(48)]]),
  );

  for (const file of await walkPngs(tauriIcons)) {
    const [w, h] = await pngSize(file);
    if (w !== h) continue;
    const rel = path.relative(tauriIcons, file).split(path.sep).join('/');
    let png;
    if (rel.startsWith('ios/')) png = await r.render(mark, w, { scale: 0.66, plate: PLATE });
    else if (rel.endsWith('_foreground.png')) png = await r.render(mark, w, { scale: 0.42 });
    else png = await at(w);
    await fs.writeFile(file, png);
  }
  const icoEntries = [];
  for (const s of [16, 24, 32, 48, 64, 256]) icoEntries.push([s, await at(s)]);
  await fs.writeFile(path.join(tauriIcons, 'icon.ico'), ico(icoEntries));
  const icnsTypes = [['icp4', 16], ['icp5', 32], ['icp6', 64], ['ic07', 128], ['ic08', 256], ['ic09', 512], ['ic10', 1024],
    ['ic11', 32], ['ic12', 64], ['ic13', 256], ['ic14', 512]];
  const icnsEntries = [];
  // macOS leaves about a tenth of the canvas free on each side of the tile.
  for (const [type, s] of icnsTypes) icnsEntries.push([type, await r.render(s <= 32 ? small : app, s, { scale: s <= 32 ? 1 : 0.82 })]);
  await fs.writeFile(path.join(tauriIcons, 'icon.icns'), icns(icnsEntries));

  await fs.writeFile(
    path.join(installer, 'header.bmp'),
    await r.bmp(150, 57, `<img src="${mark}" width="33" height="33" style="position:absolute;right:14px;top:12px">`),
  );
  await fs.writeFile(
    path.join(installer, 'sidebar.bmp'),
    await r.bmp(
      164,
      314,
      `<div style="position:absolute;inset:0;background:linear-gradient(#FFFFFF,#E3EFFF);text-align:center;color:${INK};font-family:'Segoe UI',Arial,sans-serif">` +
        `<img src="${mark}" width="72" height="72" style="display:block;margin:74px auto 24px">` +
        `<div style="font-size:14px;font-weight:600">OpenConstructionERP</div>` +
        `<div style="font-size:11px;margin-top:6px;color:#5B6068">by DataDrivenConstruction</div></div>`,
    ),
  );
  console.log('brand icons written');
} finally {
  await r.close();
}

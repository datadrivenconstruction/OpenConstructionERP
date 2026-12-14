// @vitest-environment node
// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Timing and peak memory of reading a very large sheet (A0 at 300 dpi, 14043 x 9933 px). Needs the pinned
 * models (`OE_OCR_MODEL_DIR`) and a raw 8-bit grey raster (`OE_OCR_A0=<file.gray>`, expected strings one
 * per line in `<file>.txt`, made by `__fixtures__/generate_a0.py`); skipped otherwise. `OE_OCR_REPORT` gets
 * the numbers as JSON.
 */
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { readPage } from './pipeline';
import { resampleArea, resampleBilinear } from './raster';
import type { RasterSource } from './types';
import { modelDir } from './__fixtures__/testing';
import { nodeBackend } from './__fixtures__/harness';

const dir = modelDir();
const a0 = process.env.OE_OCR_A0;
const ready = !!dir && !!a0 && existsSync(a0);
const W = 14043;
const H = 9933;

function graySource(data: Uint8Array): RasterSource {
  return {
    width: W,
    height: H,
    read(x, y, w, h, outW, outH, mode) {
      const x0 = Math.max(0, Math.floor(x));
      const y0 = Math.max(0, Math.floor(y));
      const cw = Math.max(1, Math.min(W, Math.ceil(x + w)) - x0);
      const ch = Math.max(1, Math.min(H, Math.ceil(y + h)) - y0);
      const crop = new Uint8Array(cw * ch);
      for (let yy = 0; yy < ch; yy++) crop.set(data.subarray((y0 + yy) * W + x0, (y0 + yy) * W + x0 + cw), yy * cw);
      const g = cw === outW && ch === outH ? crop : outW < cw || outH < ch ? resampleArea(crop, cw, ch, 1, outW, outH) : resampleBilinear(crop, cw, ch, 1, outW, outH);
      if (mode === 'gray') return g;
      const rgb = new Uint8Array(g.length * 3);
      for (let i = 0; i < g.length; i++) rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = g[i]!;
      return rgb;
    },
  };
}

describe.skipIf(!ready)('A0 sheet at 300 dpi', () => {
  it('is read within the time and memory budget and finds the text', async () => {
    const data = new Uint8Array(readFileSync(a0!));
    expect(data.length).toBe(W * H);
    const wanted = readFileSync(`${a0}.txt`, 'utf-8').split(/\r?\n/).filter(Boolean);
    const backend = await nodeBackend(dir!);
    const t0 = performance.now();
    const page = await readPage(graySource(data), backend, { langs: ['en'] });
    const ms = Math.round(performance.now() - t0);
    const peakRssMb = Math.round(process.resourceUsage().maxRSS / 1024);
    const text = page.lines.map((l) => l.text.toLowerCase().replace(/\s+/g, ' '));
    const found = wanted.filter((w) => text.some((t) => t.includes(w.toLowerCase().replace(/\s+/g, ' ')))).length;
    const recall = found / wanted.length;
    if (process.env.OE_OCR_REPORT) {
      writeFileSync(`${process.env.OE_OCR_REPORT}.a0.json`, JSON.stringify({ px: W * H, ms, peakRssMb, lines: page.lines.length, recall, limits: page.limits, sourceMb: Math.round(data.length / 1048576) }, null, 1));
    }
    // generous ceilings: they catch a regression to minutes or gigabytes, the measured numbers are in the report
    expect(recall).toBeGreaterThan(0.5); // exact-substring match on a sheet with 800 strokes crossing the text
    expect(ms).toBeLessThan(10 * 60_000);
    expect(peakRssMb).toBeLessThan(3000);
  }, 15 * 60_000);
});

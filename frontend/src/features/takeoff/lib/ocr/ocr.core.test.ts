// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it } from 'vitest';
import { boxContains, convexHull, minAreaRect } from './geometry';
import { ceil32, dbPostprocess, detInput } from './detect';
import { ctcDecode, recBatchInput, recWidth, REC_HEIGHT } from './recognize';
import { pinsForScripts, scriptsForLangs, totalBytes } from './models';
import { estimateSkewDeg, mergeFragments, readingOrder, readPage, tileStarts, type OcrBackend } from './pipeline';
import { memorySource } from './raster';
import type { OcrLine, OrientedBox } from './types';

const rad = (d: number) => (d * Math.PI) / 180;

function rectPoints(cx: number, cy: number, w: number, h: number, deg: number) {
  const c = Math.cos(rad(deg));
  const s = Math.sin(rad(deg));
  const pts = [];
  for (let u = -w / 2; u <= w / 2; u += 1) for (let v = -h / 2; v <= h / 2; v += 1) pts.push({ x: cx + u * c - v * s, y: cy + u * s + v * c });
  return pts;
}

describe('geometry', () => {
  it('hull of a square with interior points keeps four corners', () => {
    const pts = [{ x: 0, y: 0 }, { x: 4, y: 0 }, { x: 4, y: 4 }, { x: 0, y: 4 }, { x: 2, y: 2 }, { x: 1, y: 3 }];
    expect(convexHull(pts)).toHaveLength(4);
  });

  it.each([0, 15, -30, 45, 80, -80])('minAreaRect recovers a %i degree text frame', (deg) => {
    const r = minAreaRect(rectPoints(100, 60, 80, 20, deg));
    expect(r.w).toBeGreaterThan(79);
    expect(r.w).toBeLessThan(81.5);
    expect(r.h).toBeGreaterThan(19);
    expect(r.h).toBeLessThan(21.5);
    const d = Math.abs(((r.angle * 180) / Math.PI - deg + 540) % 180 - 180);
    expect(Math.min(d, 180 - d)).toBeLessThan(1.5);
    expect(r.cx).toBeCloseTo(100, 0);
    expect(r.cy).toBeCloseTo(60, 0);
  });

  it('handles degenerate input', () => {
    expect(minAreaRect([])).toMatchObject({ w: 0, h: 0 });
    expect(minAreaRect([{ x: 3, y: 4 }])).toMatchObject({ cx: 3, cy: 4, w: 0 });
    const line = minAreaRect([{ x: 0, y: 0 }, { x: 10, y: 0 }, { x: 5, y: 0 }]);
    expect(line.w).toBeCloseTo(10);
    expect(line.h).toBeCloseTo(0);
  });

  it('boxContains respects rotation', () => {
    const b: OrientedBox = { cx: 0, cy: 0, w: 20, h: 4, angle: rad(90) };
    expect(boxContains(b, 0, 9)).toBe(true);
    expect(boxContains(b, 9, 0)).toBe(false);
  });
});

describe('detection post-processing', () => {
  function map(w: number, h: number, blobs: Array<{ cx: number; cy: number; w: number; h: number; deg: number; p: number }>) {
    const prob = new Float32Array(w * h);
    for (const b of blobs) for (const p of rectPoints(b.cx, b.cy, b.w, b.h, b.deg)) prob[Math.round(p.y) * w + Math.round(p.x)] = b.p;
    return prob;
  }

  it('finds an upright and a slanted line and grows them by the unclip distance', () => {
    const prob = map(256, 128, [
      { cx: 70, cy: 30, w: 100, h: 14, deg: 0, p: 0.95 },
      { cx: 170, cy: 85, w: 90, h: 12, deg: 20, p: 0.9 },
    ]);
    const boxes = dbPostprocess(prob, 256, 128);
    expect(boxes).toHaveLength(2);
    const up = boxes.find((b) => Math.abs(b.box.angle) < 0.1)!;
    expect(up.box.w).toBeGreaterThan(105);
    expect(up.box.h).toBeGreaterThan(19);
    expect(up.score).toBeGreaterThan(0.85);
    const slanted = boxes.find((b) => Math.abs(b.box.angle - rad(20)) < 0.1)!;
    expect(slanted).toBeDefined();
  });

  it('drops weak regions, specks and below-threshold maps', () => {
    const faint = map(128, 64, [{ cx: 60, cy: 30, w: 60, h: 12, deg: 0, p: 0.4 }]);
    expect(dbPostprocess(faint, 128, 64)).toHaveLength(0);
    const speck = map(128, 64, [{ cx: 60, cy: 30, w: 2, h: 2, deg: 0, p: 1 }]);
    expect(dbPostprocess(speck, 128, 64)).toHaveLength(0);
    expect(dbPostprocess(new Float32Array(64 * 64), 64, 64)).toEqual([]);
  });

  it('caps the number of candidates', () => {
    const blobs = Array.from({ length: 30 }, (_, i) => ({ cx: 20 + (i % 6) * 40, cy: 20 + Math.floor(i / 6) * 30, w: 24, h: 8, deg: 0, p: 0.95 }));
    expect(dbPostprocess(map(256, 192, blobs), 256, 192, { maxCandidates: 10 })).toHaveLength(10);
  });

  it('builds BGR planes with ImageNet normalisation and rounds sizes to 32', () => {
    const rgb = new Uint8Array([255, 0, 0, 0, 0, 255]);
    const t = detInput(rgb, 2, 1);
    // plane 0 is blue: the second pixel is pure blue
    expect(t[1]).toBeCloseTo((1 - 0.485) / 0.229, 4);
    expect(t[0]).toBeCloseTo((0 - 0.485) / 0.229, 4);
    // plane 2 is red: the first pixel is pure red
    expect(t[4]).toBeCloseTo((1 - 0.406) / 0.225, 4);
    expect(ceil32(1)).toBe(32);
    expect(ceil32(33)).toBe(64);
    expect(ceil32(1024)).toBe(1024);
  });
});

describe('recognition decoding', () => {
  const chars = ['a', 'b', 'c', ' '];
  const classes = chars.length + 1;
  function seq(path: number[]) {
    const p = new Float32Array(path.length * classes);
    path.forEach((c, t) => (p[t * classes + c] = 0.9));
    return p;
  }

  it('collapses repeats, drops blanks, keeps a repeated letter separated by a blank', () => {
    const d = ctcDecode(seq([0, 1, 1, 0, 1, 2, 2, 0, 3, 0, 4, 0]), 0, 12, classes, 12, chars);
    expect(d.text).toBe('aabc');
    expect(d.conf).toBeCloseTo(0.9);
  });

  it('gives monotonic spans inside 0..1 that cover the strip proportionally', () => {
    const d = ctcDecode(seq([0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 3, 0, 0, 0, 0, 0]), 0, 16, classes, 16, chars);
    expect(d.text).toBe('abc');
    for (let i = 0; i < d.spans.length; i++) {
      expect(d.spans[i]![0]).toBeGreaterThanOrEqual(0);
      expect(d.spans[i]![1]).toBeLessThanOrEqual(1);
      expect(d.spans[i]![1]).toBeGreaterThan(d.spans[i]![0]);
      if (i) expect(d.spans[i]![0]).toBeGreaterThanOrEqual(d.spans[i - 1]![0] - 1e-9);
    }
    expect(d.spans[0]![0]).toBeLessThan(0.2);
    expect(d.spans[2]![1]).toBeGreaterThan(0.7);
  });

  it('ignores padding steps and trims spaces', () => {
    const d = ctcDecode(seq([4, 0, 1, 0, 4, 0, 2, 0, 2, 2]), 0, 10, classes, 6, chars);
    expect(d.text).toBe('a');
    expect(d.spans).toHaveLength(1);
  });

  it('reads blank-only output as empty', () => {
    expect(ctcDecode(seq([0, 0, 0]), 0, 3, classes, 3, chars)).toEqual({ text: '', conf: 0, spans: [] });
  });

  it('sizes strips to a multiple of the stride and caps very long lines', () => {
    expect(recWidth(10) % 8).toBe(0);
    expect(recWidth(1000)).toBe(3200);
    expect(recWidth(0.01)).toBeGreaterThanOrEqual(16);
  });

  it('pads short strips with zeros in a batch tensor', () => {
    const a = { width: 16, rgb: new Uint8Array(16 * REC_HEIGHT * 3).fill(255) };
    const b = { width: 8, rgb: new Uint8Array(8 * REC_HEIGHT * 3).fill(0) };
    const { data, width } = recBatchInput([a, b]);
    expect(width).toBe(16);
    const plane = REC_HEIGHT * width;
    expect(data[0]).toBeCloseTo(1);
    expect(data[3 * plane]).toBeCloseTo(-1);
    expect(data[3 * plane + 12]).toBe(0);
  });
});

describe('language routing and pins', () => {
  it('routes languages to scripts, keeps order and reports unsupported ones', () => {
    expect(scriptsForLangs(['ru-RU', 'en', 'uk']).scripts).toEqual(['eslav', 'latin']);
    expect(scriptsForLangs(['bg']).scripts).toEqual(['cyrillic']);
    expect(scriptsForLangs(['zh-Hans', 'ja']).scripts).toEqual(['ch']);
    expect(scriptsForLangs(['ar', 'fa', 'ur']).scripts).toEqual(['arabic']);
    expect(scriptsForLangs(['he', 'en'])).toEqual({ scripts: ['latin'], unsupported: ['he'] });
    expect(scriptsForLangs([]).scripts).toEqual(['latin']);
  });

  it('lists the files a script needs and their size', () => {
    const pins = pinsForScripts(['latin']);
    expect(pins.map((p) => p.kind).sort()).toEqual(['chars', 'cls', 'det', 'rec']);
    expect(totalBytes(pins)).toBeGreaterThan(13_000_000);
    expect(totalBytes(pins)).toBeLessThan(16_000_000);
  });
});

describe('tiling and fragments', () => {
  it('covers the extent with overlapping tiles and full-size last tile', () => {
    expect(tileStarts(500, 1024, 896)).toEqual([0]);
    expect(tileStarts(1024, 1024, 896)).toEqual([0]);
    const s = tileStarts(3000, 1024, 896);
    expect(s[0]).toBe(0);
    expect(s[s.length - 1]! + 1024).toBe(3000);
    for (let i = 1; i < s.length; i++) expect(s[i]! - s[i - 1]!).toBeLessThanOrEqual(896);
  });

  it('merges the two halves of a line cut by a seam, and only those', () => {
    const half = (cx: number): { box: OrientedBox; score: number; cut: boolean } => ({ box: { cx, cy: 50, w: 300, h: 20, angle: 0 }, score: 1, cut: true });
    const merged = mergeFragments([half(850), half(1100), { box: { cx: 850, cy: 200, w: 300, h: 20, angle: 0 }, score: 1, cut: true }]);
    expect(merged).toHaveLength(2);
    const joined = merged.find((b) => Math.abs(b.cy - 50) < 1)!;
    expect(joined.w).toBeCloseTo(550, 0);
    expect(joined.cx).toBeCloseTo(975, 0);
  });

  it('does not merge a different row, a different angle or a distant box', () => {
    const mk = (cx: number, cy: number, angle = 0) => ({ box: { cx, cy, w: 100, h: 20, angle }, score: 1, cut: true });
    expect(mergeFragments([mk(0, 0), mk(110, 40)])).toHaveLength(2);
    expect(mergeFragments([mk(0, 0), mk(90, 0, 0.3)])).toHaveLength(2);
    expect(mergeFragments([mk(0, 0), mk(300, 0)])).toHaveLength(2);
  });
});

describe('page ordering and skew', () => {
  const line = (text: string, cx: number, cy: number, angleDeg = 0, w = 100): OcrLine => {
    const box = { cx, cy, w, h: 20, angle: rad(angleDeg) };
    return { text, conf: 1, box, bbox: [cx - w / 2, cy - 10, cx + w / 2, cy + 10], script: 'latin', spans: [...text].map((_, i) => [i / text.length, (i + 1) / text.length] as [number, number]) };
  };

  it('orders rows top to bottom and each row left to right', () => {
    const out = readingOrder([line('c', 200, 100), line('b', 300, 52), line('a', 100, 48), line('d', 50, 160)]);
    expect(out.map((l) => l.text)).toEqual(['a', 'b', 'c', 'd']);
  });

  it('estimates skew from long lines only and needs enough of them', () => {
    const lines = Array.from({ length: 7 }, (_, i) => line('Wall thickness', 100, 20 * i, 1.5, 200));
    expect(estimateSkewDeg(lines)).toBeCloseTo(1.5, 1);
    expect(estimateSkewDeg(lines.slice(0, 3))).toBeNull();
    const flipped = lines.map((l) => ({ ...l, box: { ...l.box, angle: l.box.angle + Math.PI } }));
    expect(estimateSkewDeg(flipped)).toBeCloseTo(1.5, 1);
  });
});

describe('readPage with a scripted network', () => {
  /** Blob detector: marks every dark region of the input as text. Recogniser returns a fixed word. */
  function backend(counter: { det: number; rec: number; sizes: number[][] }): OcrBackend {
    return {
      async det(input, w, h) {
        counter.det++;
        counter.sizes.push([w, h]);
        const prob = new Float32Array(w * h);
        const n = w * h;
        for (let i = 0; i < n; i++) if (input[i]! < -1.5) prob[i] = 0.95; // dark pixel in the blue plane
        return prob;
      },
      async cls(_input, n) {
        const out = new Float32Array(n * 2);
        for (let i = 0; i < n; i++) out[i * 2] = 1;
        return out;
      },
      async rec(_script, _input, n, width) {
        counter.rec += n;
        const steps = width / 8;
        const classes = 5;
        const data = new Float32Array(n * steps * classes);
        for (let k = 0; k < n; k++) for (let t = 0; t < steps; t++) data[(k * steps + t) * classes + (t === 1 ? 1 : t === 3 ? 2 : 0)] = 0.95;
        return { data, steps, classes };
      },
      chars: () => ['a', 'b', 'c', ' '],
    };
  }

  const sheet = (w: number, h: number, boxes: Array<[number, number, number, number]>) => {
    const data = new Uint8ClampedArray(w * h * 4).fill(255);
    for (const [x0, y0, x1, y1] of boxes) for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) data.fill(0, (y * w + x) * 4, (y * w + x) * 4 + 3);
    return memorySource({ width: w, height: h, data });
  };

  it('reads lines of a small sheet and reports its geometry', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const page = await readPage(sheet(400, 200, [[40, 40, 200, 70], [40, 120, 160, 150]]), backend(c), { langs: ['en'] });
    expect(page.lines).toHaveLength(2);
    expect(page.lines[0]!.text).toBe('ab');
    expect(page.lines[0]!.box.cy).toBeLessThan(page.lines[1]!.box.cy);
    expect(page.width).toBe(400);
    expect(page.engine).toBe('device');
    expect(page.limits).toEqual([]);
    expect(c.sizes[0]).toEqual([416, 224]);
  });

  it('skips blank tiles without running the network', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const page = await readPage(sheet(3000, 300, [[100, 100, 300, 130]]), backend(c), { detScale: 1 });
    expect(page.lines).toHaveLength(1);
    expect(c.det).toBe(1);
  });

  it('reads a line that crosses a tile seam once, whole', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const page = await readPage(sheet(2000, 200, [[700, 80, 1300, 120]]), backend(c), { detScale: 1 });
    expect(page.lines).toHaveLength(1);
    expect(page.lines[0]!.box.w).toBeGreaterThan(590);
  });

  it('does not duplicate lines that sit inside the overlap of two tiles', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const page = await readPage(sheet(2000, 200, [[920, 80, 1000, 120]]), backend(c), { detScale: 1 });
    expect(page.lines).toHaveLength(1);
  });

  it('reads a very large sheet at reduced scale instead of failing, and says so', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const page = await readPage(sheet(1600, 1600, [[100, 100, 500, 140]]), backend(c), { maxPixels: 1_000_000, detScale: 1 });
    expect(page.limits).toContain('pixel-cap');
    expect(page.width).toBe(1600);
    expect(page.lines[0]!.box.cx).toBeGreaterThan(250);
    expect(page.lines[0]!.box.cx).toBeLessThan(350);
  });

  it('caps the number of tiles by lowering the scale', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const page = await readPage(sheet(4000, 4000, [[100, 100, 500, 140]]), backend(c), { maxTiles: 4, detScale: 1 });
    expect(page.limits).toContain('tile-cap');
    expect(c.det).toBeLessThanOrEqual(4);
  });

  it('stops at the line cap', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const boxes: Array<[number, number, number, number]> = Array.from({ length: 6 }, (_, i) => [20, 20 + i * 40, 200, 44 + i * 40]);
    const page = await readPage(sheet(300, 300, boxes), backend(c), { maxLines: 3 });
    expect(page.lines).toHaveLength(3);
    expect(page.limits).toContain('line-cap');
  });

  it('aborts between tiles with an AbortError', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const ac = new AbortController();
    const be = backend(c);
    const det = be.det.bind(be);
    be.det = async (...a) => {
      ac.abort();
      return det(...a);
    };
    await expect(readPage(sheet(3000, 300, [[100, 100, 300, 130], [2500, 100, 2700, 130]]), be, { signal: ac.signal, detScale: 1 })).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('reports progress up to 1 and handles an empty sheet', async () => {
    const c = { det: 0, rec: 0, sizes: [] as number[][] };
    const seen: number[] = [];
    const page = await readPage(sheet(300, 200, []), backend(c), { onProgress: (p) => seen.push(p.fraction) });
    expect(page.lines).toEqual([]);
    expect(seen[seen.length - 1]).toBe(1);
    expect(seen).toEqual([...seen].sort((a, b) => a - b));
  });
});

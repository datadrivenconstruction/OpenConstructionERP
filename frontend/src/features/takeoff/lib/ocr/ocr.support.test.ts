// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
import { describe, expect, it, vi } from 'vitest';
import { estimateSkew, flattenBackground, otsuThreshold, preprocessScan, rotateGray, rotationMapper, sauvolaBinarize } from './preprocess';
import { findInOcrPage, foldForSearch, ocrPageToTextItems, ocrWords } from './text-api';
import { cacheKey, createResultCache, memoryKv } from './result-cache';
import { ModelIntegrityError, ModelUnavailableError, createModelStore, type CacheLike } from './model-store';
import { createOcrClient, isDeviceFailure, type WorkerLike } from './client';
import { OCR_MODELS } from './models';
import { serverResponseToPage } from './server-ocr';
import type { GrayImage } from './raster';
import type { FromWorker, ToWorker } from './protocol';
import type { OcrLine, OcrPage } from './types';

/** A synthetic "page": dark text-like bars on paper, optionally tilted and with a lighting gradient. */
function bars(w = 600, h = 420, tiltDeg = 0, shade = false): GrayImage {
  const data = new Uint8Array(w * h).fill(235);
  for (let row = 0; row < 12; row++) {
    const y0 = 30 + row * 30;
    for (let y = y0; y < y0 + 9; y++) for (let x = 40; x < w - 60; x++) if ((x >> 3) % 5 !== 4) data[y * w + x] = 25;
  }
  let g: GrayImage = { width: w, height: h, data };
  if (tiltDeg) g = rotateGray(g, tiltDeg, 235);
  if (shade) for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) g.data[y * w + x] = Math.round(g.data[y * w + x]! * (0.45 + 0.55 * (x / w)));
  return g;
}

describe('scan pre-processing', () => {
  it.each([-3, -1.2, 0.8, 2.5, 4])('estimates a %f degree skew within 0.3 degrees', (deg) => {
    const est = estimateSkew(bars(600, 420, deg));
    expect(Math.abs(est.angleDeg - deg)).toBeLessThan(0.3);
    expect(est.confidence).toBeGreaterThan(1.5);
  });

  it('finds no skew on an upright page and no preference on blank paper', () => {
    expect(Math.abs(estimateSkew(bars()).angleDeg)).toBeLessThan(0.2);
    const blank: GrayImage = { width: 200, height: 200, data: new Uint8Array(200 * 200).fill(240) };
    expect(estimateSkew(blank)).toEqual({ angleDeg: 0, confidence: 1 });
  });

  it('straightens a tilted page: lines become level again', () => {
    const tilted = bars(600, 420, 2.5);
    const res = preprocessScan(tilted, { flatten: false });
    expect(res.rotatedDeg).toBeCloseTo(-2.5, 0);
    expect(Math.abs(estimateSkew(res.gray).angleDeg)).toBeLessThan(0.3);
    expect(res.binary).not.toBeNull();
  });

  it('leaves tiny skews alone', () => {
    const res = preprocessScan(bars(600, 420, 0.05), { flatten: false });
    expect(res.rotatedDeg).toBe(0);
  });

  it('maps points between the scan and the straightened image consistently', () => {
    const m = rotationMapper(600, 420, -2.5);
    const p = { x: 123, y: 321 };
    const back = m.inverse(m.forward(p));
    expect(back.x).toBeCloseTo(p.x, 6);
    expect(back.y).toBeCloseTo(p.y, 6);
    // the centre does not move
    expect(m.forward({ x: 299.5, y: 209.5 }).x).toBeCloseTo(299.5, 6);
  });

  it('keeps distances: rotation preserves the length of a measured segment', () => {
    const m = rotationMapper(600, 420, 1.7);
    const a = m.forward({ x: 10, y: 20 });
    const b = m.forward({ x: 410, y: 320 });
    expect(Math.hypot(b.x - a.x, b.y - a.y)).toBeCloseTo(500, 6);
  });

  it('binarises unevenly lit ink: dark-side paper stays paper, bars survive on both sides', () => {
    const g = bars(600, 420, 0, true);
    const bin = sauvolaBinarize(g, 31, 0.2);
    const count = (x0: number, x1: number, y0: number, y1: number) => {
      let n = 0;
      for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) if (bin.data[y * bin.width + x] === 0) n++;
      return n;
    };
    expect(count(0, 150, 0, 24)).toBe(0); // the dim end of the margin, no ink
    expect(count(40, 160, 30, 39)).toBeGreaterThan(600); // a bar on the dim side
    expect(count(400, 540, 30, 39)).toBeGreaterThan(900); // a bar on the bright side
  });

  it('flattening evens out illumination', () => {
    const g = bars(600, 420, 0, true);
    const flat = flattenBackground(g);
    const paper = (img: GrayImage, x: number) => img.data[5 * img.width + x]!;
    expect(Math.abs(paper(g, 20) - paper(g, 580))).toBeGreaterThan(80);
    expect(Math.abs(paper(flat, 20) - paper(flat, 580))).toBeLessThan(25);
  });

  it('survives tiny and degenerate images', () => {
    const tiny: GrayImage = { width: 3, height: 2, data: new Uint8Array([0, 255, 0, 255, 0, 255]) };
    expect(() => preprocessScan(tiny)).not.toThrow();
    expect(sauvolaBinarize(tiny).data).toHaveLength(6);
  });
});

function line(text: string, cx: number, cy: number, w: number, angle = 0): OcrLine {
  const h = 20;
  const spans = [...text].map((_, i) => [i / text.length, (i + 1) / text.length] as [number, number]);
  const c = Math.abs(Math.cos(angle));
  const s = Math.abs(Math.sin(angle));
  const ex = (w * c + h * s) / 2;
  const ey = (w * s + h * c) / 2;
  return { text, conf: 0.97, box: { cx, cy, w, h, angle }, bbox: [cx - ex, cy - ey, cx + ex, cy + ey], script: 'latin', spans };
}

const page = (lines: OcrLine[], pxPerUnit = 2): OcrPage => ({ width: 1000, height: 800, pxPerUnit, lines, engine: 'device', scripts: ['latin'], ms: 1, skewDeg: null, limits: [] });

describe('text API', () => {
  const p = page([line('Scale 1:100', 200, 100, 220), line('Wall W-12 thickness 200 mm', 400, 300, 520), line('Grundriss Erdgeschoß Büro', 300, 500, 500)]);

  it('splits lines into words with their own boxes', () => {
    const words = ocrWords(p);
    expect(words.map((w) => w.text)).toEqual(['Scale', '1:100', 'Wall', 'W-12', 'thickness', '200', 'mm', 'Grundriss', 'Erdgeschoß', 'Büro']);
    const scale = words[0]!;
    expect(scale.bbox[0]).toBeCloseTo(90, 0);
    expect(scale.bbox[2]).toBeLessThan(words[1]!.bbox[0] + 1);
  });

  it('finds a sub-string and boxes only those characters', () => {
    const [hit] = findInOcrPage(p, 'w-12');
    expect(hit).toBeDefined();
    const l = p.lines[1]!;
    expect(hit!.bbox[0]).toBeGreaterThan(l.bbox[0]);
    expect(hit!.bbox[2]).toBeLessThan(l.bbox[2]);
    expect(hit!.bbox[2] - hit!.bbox[0]).toBeCloseTo((4 / l.text.length) * 520, 0);
  });

  it('matches regardless of case and accents, and finds repeats', () => {
    expect(findInOcrPage(p, 'BURO')).toHaveLength(1);
    expect(findInOcrPage(page([line('aa aa aa', 100, 100, 160)]), 'aa')).toHaveLength(3);
    expect(findInOcrPage(p, '')).toEqual([]);
    expect(findInOcrPage(p, 'zzz')).toEqual([]);
    expect(foldForSearch('Ünï Çafé')).toBe('uni cafe');
    expect(foldForSearch('Масштаб')).toBe('масштаб');
  });

  it('boxes a hit on a rotated line along its direction', () => {
    const rot = page([line('Door D-12', 300, 300, 200, Math.PI / 2)]);
    const [hit] = findInOcrPage(rot, 'D-12');
    // text runs downward: the hit is the lower part, narrow in x and tall in y
    expect(hit!.bbox[3] - hit!.bbox[1]).toBeGreaterThan(70);
    expect(hit!.bbox[2] - hit!.bbox[0]).toBeLessThan(30);
    expect(hit!.bbox[1]).toBeGreaterThan(300);
  });

  it('converts lines to placed text items in PDF units for search and scale detection', () => {
    const items = ocrPageToTextItems(p);
    expect(items[0]).toEqual({ str: 'Scale 1:100', box: { minX: 45, minY: 45, maxX: 155, maxY: 55 } });
    expect(ocrPageToTextItems(p, 4)[0]!.box.maxX).toBe(77.5);
  });
});

describe('result cache', () => {
  const pg = (n: number): OcrPage => page([line('x'.repeat(n), 1, 1, 10)]);

  it('builds keys from everything that changes the answer', () => {
    const base = { sheet: 'doc1:rev2', page: 3, langs: ['en', 'DE'], pxPerUnit: 2.7778 };
    expect(cacheKey(base)).toBe(cacheKey({ ...base, langs: ['de-AT', 'en'] }));
    expect(cacheKey(base)).not.toBe(cacheKey({ ...base, page: 4 }));
    expect(cacheKey(base)).not.toBe(cacheKey({ ...base, langs: ['en'] }));
    expect(cacheKey(base)).not.toBe(cacheKey({ ...base, pxPerUnit: 4 }));
    expect(cacheKey(base)).not.toBe(cacheKey({ ...base, sheet: 'doc1:rev3' }));
  });

  it('keeps memory under its cap, evicting the least recently used, and still serves from storage', async () => {
    const kv = memoryKv();
    const cache = createResultCache(kv, 2000, 100);
    for (let i = 0; i < 8; i++) await cache.put(`k${i}`, pg(40));
    expect(cache.memoryBytes()).toBeLessThanOrEqual(2000);
    expect(await cache.get('k0')).toBeDefined(); // evicted from memory, read back from storage
    expect((await kv.keys()).length).toBe(8);
  });

  it('trims the persistent store and forgets one sheet', async () => {
    const kv = memoryKv();
    const cache = createResultCache(kv, 1e6, 3);
    for (let i = 0; i < 6; i++) await cache.put(`v|s${i % 2}|${i}`, pg(5));
    expect((await kv.keys()).length).toBe(3);
    await cache.forgetSheet('s1');
    expect((await kv.keys()).every((k) => !k.includes('|s1|'))).toBe(true);
    expect(await cache.get('v|s1|5')).toBeUndefined();
  });

  it('works without any persistent storage', async () => {
    const cache = createResultCache(null);
    await cache.put('a', pg(3));
    expect(await cache.get('a')).toBeDefined();
    expect(await cache.get('b')).toBeUndefined();
  });
});

describe('model store', () => {
  const pin = OCR_MODELS.find((m) => m.kind === 'cls')!;
  const bytes = new Uint8Array(pin.size).fill(7);
  const okSha = async () => pin.sha256;
  const memCache = (): CacheLike & { map: Map<string, Response> } => {
    const map = new Map<string, Response>();
    return {
      map,
      match: async (u) => map.get(u)?.clone(),
      put: async (u, r) => void map.set(u, r),
      delete: async (u) => map.delete(u),
    };
  };
  const reply = (b: Uint8Array, status = 200) => new Response(b as BufferSource, { status });

  it('downloads, verifies, reports progress and caches', async () => {
    const cache = memCache();
    const fetchFn = vi.fn(async () => reply(bytes));
    const store = createModelStore({ fetch: fetchFn as never, cache, sha256: okSha });
    let got = 0;
    const out = await store.load(pin.file, (n) => (got += n));
    expect(out.byteLength).toBe(pin.size);
    expect(got).toBe(pin.size);
    expect(await store.isCached(pin.file)).toBe(true);
    await store.load(pin.file);
    expect(fetchFn).toHaveBeenCalledTimes(1);
  });

  it('rejects bytes that do not match the pinned hash, never caching them', async () => {
    const cache = memCache();
    const store = createModelStore({ fetch: (async () => reply(bytes)) as never, cache, sha256: async () => 'deadbeef' });
    await expect(store.load(pin.file)).rejects.toBeInstanceOf(ModelIntegrityError);
    expect(cache.map.size).toBe(0);
  });

  it('rejects a wrong size and a response bigger than the pin', async () => {
    const small = createModelStore({ fetch: (async () => reply(bytes.subarray(0, 10))) as never, cache: null, sha256: okSha });
    await expect(small.load(pin.file)).rejects.toBeInstanceOf(ModelIntegrityError);
    const big = createModelStore({ fetch: (async () => reply(new Uint8Array(pin.size + 5))) as never, cache: null, sha256: okSha });
    await expect(big.load(pin.file)).rejects.toThrow(/larger than the pinned size/);
  });

  it('discards a corrupted cached copy and downloads again', async () => {
    const cache = memCache();
    cache.map.set('/api/v1/takeoff/ocr/models/' + pin.file, reply(new Uint8Array(pin.size).fill(1)));
    let calls = 0;
    const sha = async (b: Uint8Array) => (b[0] === 7 ? pin.sha256 : 'bad');
    const store = createModelStore({ fetch: (async () => (calls++, reply(bytes))) as never, cache, sha256: sha });
    const out = await store.load(pin.file);
    expect(out[0]).toBe(7);
    expect(calls).toBe(1);
  });

  it('reports a missing host file without retrying, and refuses unpinned names', async () => {
    const f = vi.fn(async () => reply(new Uint8Array(0), 404));
    const store = createModelStore({ fetch: f as never, cache: null, sha256: okSha });
    await expect(store.load(pin.file)).rejects.toBeInstanceOf(ModelUnavailableError);
    expect(f).toHaveBeenCalledTimes(1);
    await expect(store.load('evil.onnx')).rejects.toBeInstanceOf(ModelIntegrityError);
  });

  it('shares one download between concurrent callers', async () => {
    const f = vi.fn(async () => reply(bytes));
    const store = createModelStore({ fetch: f as never, cache: null, sha256: okSha });
    await Promise.all([store.load(pin.file), store.load(pin.file)]);
    expect(f).toHaveBeenCalledTimes(1);
  });
});

class FakeWorker implements WorkerLike {
  onmessage: WorkerLike['onmessage'] = null;
  onerror: WorkerLike['onerror'] = null;
  sent: ToWorker[] = [];
  terminated = false;
  constructor(private readonly behave: (m: ToWorker, reply: (r: FromWorker) => void) => void) {}
  postMessage(m: ToWorker) {
    this.sent.push(m);
    queueMicrotask(() => this.behave(m, (r) => this.onmessage?.({ data: r } as MessageEvent<FromWorker>)));
  }
  terminate() {
    this.terminated = true;
  }
}

describe('OCR client', () => {
  const src = { width: 100, height: 100, read: vi.fn(() => new Uint8Array(4)) };
  const doneWith = (text: string) => (m: ToWorker, reply: (r: FromWorker) => void) => {
    if (m.t === 'read') reply({ t: 'done', id: m.id, page: page([line(text, 5, 5, 30)], 1) });
  };
  const req = (over: Record<string, unknown> = {}) => ({ sheet: 's1', page: 1, pxPerUnit: 2, source: src, langs: ['en'], ...over });

  it('reads once, caches per sheet and page, and stamps the scale', async () => {
    const w = new FakeWorker(doneWith('A'));
    const client = createOcrClient({ createWorker: () => w, cache: createResultCache(null) });
    const a = await client.read(req());
    const b = await client.read(req());
    expect(b).toBe(a);
    expect(a.pxPerUnit).toBe(2);
    expect(w.sent.filter((m) => m.t === 'read')).toHaveLength(1);
    await client.read(req({ page: 2 }));
    expect(w.sent.filter((m) => m.t === 'read')).toHaveLength(2);
    await client.read(req({ refresh: true }));
    expect(w.sent.filter((m) => m.t === 'read')).toHaveLength(3);
  });

  it('joins identical in-flight requests', async () => {
    const w = new FakeWorker(doneWith('A'));
    const client = createOcrClient({ createWorker: () => w, cache: createResultCache(null) });
    const [a, b] = await Promise.all([client.read(req()), client.read(req())]);
    expect(a).toBe(b);
    expect(w.sent.filter((m) => m.t === 'read')).toHaveLength(1);
  });

  it('serves the worker the pixel regions it asks for', async () => {
    const read = vi.fn(() => new Uint8Array([1, 2, 3]));
    const w = new FakeWorker((m, reply) => {
      if (m.t === 'read') reply({ t: 'source-req', id: m.id, reqId: 9, x: 1, y: 2, w: 3, h: 4, outW: 3, outH: 1, mode: 'gray' });
      if (m.t === 'source-result') reply({ t: 'done', id: 1, page: page([], 1) });
    });
    const client = createOcrClient({ createWorker: () => w, cache: createResultCache(null) });
    await client.read(req({ source: { width: 10, height: 10, read } }));
    expect(read).toHaveBeenCalledWith(1, 2, 3, 4, 3, 1, 'gray');
  });

  it('falls back to the server when the models are not hosted, but not for other errors', async () => {
    const w = new FakeWorker((m, reply) => m.t === 'read' && reply({ t: 'error', id: m.id, name: 'ModelUnavailableError', message: 'OCR model x is not available (404)' }));
    const server = page([line('S', 1, 1, 5)], 1);
    const client = createOcrClient({ createWorker: () => w, cache: createResultCache(null) });
    const fb = vi.fn(async () => ({ ...server, engine: 'server' as const }));
    expect((await client.read(req({ fallback: fb }))).engine).toBe('server');
    const w2 = new FakeWorker((m, reply) => m.t === 'read' && reply({ t: 'error', id: m.id, name: 'Error', message: 'boom' }));
    const c2 = createOcrClient({ createWorker: () => w2, cache: createResultCache(null) });
    await expect(c2.read(req({ fallback: fb }))).rejects.toThrow('boom');
    await expect(createOcrClient({ createWorker: () => w, cache: createResultCache(null) }).read(req())).rejects.toThrow(/not available/);
  });

  it('goes straight to the server for languages with no on-device recogniser', async () => {
    const w = new FakeWorker(doneWith('A'));
    const fb = vi.fn(async () => page([line('שלום', 1, 1, 5)], 1));
    const client = createOcrClient({ createWorker: () => w, cache: createResultCache(null) });
    await client.read(req({ langs: ['he'], fallback: fb }));
    expect(fb).toHaveBeenCalled();
    expect(w.sent).toHaveLength(0);
  });

  it('sends abort to the worker and never starts a queued read that was cancelled', async () => {
    const ac = new AbortController();
    const w = new FakeWorker((m, reply) => {
      if (m.t === 'abort') reply({ t: 'error', id: 1, name: 'AbortError', message: 'OCR aborted' });
    });
    const client = createOcrClient({ createWorker: () => w, cache: createResultCache(null) });
    const first = client.read(req({ signal: ac.signal }));
    await new Promise((r) => setTimeout(r, 5));
    ac.abort();
    await expect(first).rejects.toMatchObject({ name: 'AbortError' });
    const pre = new AbortController();
    pre.abort();
    await expect(client.read(req({ sheet: 'other', signal: pre.signal }))).rejects.toMatchObject({ name: 'AbortError' });
    expect(w.sent.filter((m) => m.t === 'read')).toHaveLength(1);
  });

  it('frees the worker when idle', async () => {
    vi.useFakeTimers();
    try {
      const w = new FakeWorker(doneWith('A'));
      const client = createOcrClient({ createWorker: () => w, cache: createResultCache(null), idleMs: 1000 });
      const p = client.read(req());
      await vi.advanceTimersByTimeAsync(10);
      await p;
      expect(w.terminated).toBe(false);
      await vi.advanceTimersByTimeAsync(1500);
      expect(w.terminated).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('classifies device failures', () => {
    expect(isDeviceFailure(new ModelUnavailableError('f', 404))).toBe(true);
    expect(isDeviceFailure(new Error('WebAssembly.instantiate(): out of memory'))).toBe(true);
    expect(isDeviceFailure(new Error('boom'))).toBe(false);
  });
});

describe('server read conversion', () => {
  it('groups words into lines with per-character spans', () => {
    const p = serverResponseToPage({
      width: 800,
      height: 600,
      px_per_unit: 2.7,
      languages: ['eng'],
      ms: 5,
      words: [
        { text: '1:100', conf: 0.9, bbox: [200, 10, 300, 30], line: 0 },
        { text: 'Scale', conf: 0.8, bbox: [100, 10, 190, 30], line: 0 },
        { text: 'Wall', conf: 0.7, bbox: [100, 80, 160, 100], line: 1 },
      ],
    });
    expect(p.engine).toBe('server');
    expect(p.lines.map((l) => l.text)).toEqual(['Scale 1:100', 'Wall']);
    expect(p.lines[0]!.conf).toBeCloseTo(0.85);
    expect(p.lines[0]!.spans).toHaveLength(11);
    expect(p.lines[0]!.spans[0]![0]).toBe(0);
    expect(p.lines[0]!.spans[10]![1]).toBeCloseTo(1);
    expect(p.pxPerUnit).toBe(2.7);
  });
});

describe('otsu', () => {
  it('splits a two-level image between its levels', () => {
    const g: GrayImage = { width: 10, height: 10, data: Uint8Array.from({ length: 100 }, (_, i) => (i < 30 ? 20 : 220)) };
    const t = otsuThreshold(g);
    expect(t).toBeGreaterThanOrEqual(20);
    expect(t).toBeLessThan(220);
  });
});

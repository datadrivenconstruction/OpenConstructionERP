// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Page reading: tile the sheet, detect text lines, straighten each, fix upside-down ones, recognise with
 * the requested scripts, and assemble an `OcrPage`.
 *
 * Memory stays bounded however large the sheet is: only one tile of pixels, its detection tensors and its
 * line strips exist at a time (`RasterSource` hands out regions on demand). Work is capped by pixel count,
 * tile count and line count; when a cap bites, the page is read at a reduced scale (never partially) and
 * `limits` says so.
 */

import { boundsArea, boundsIntersection, boxBounds, orient, transformBox } from './geometry';
import { DEFAULT_DET, ceil32, dbPostprocess, detInput, type DetBox } from './detect';
import { REC_HEIGHT, REC_STRIDE, clsBatchInput, ctcDecode, recBatchInput, recWidth, type Strip } from './recognize';
import { scriptsForLangs } from './models';
import { cropOriented, resampleArea, type Patch } from './raster';
import type { OcrLimit, OcrLine, OcrOptions, OcrPage, OrientedBox, RasterSource } from './types';

/** The neural-network calls the pipeline needs; implemented over onnxruntime in `ort-backend.ts`. */
export interface OcrBackend {
  /** Probability map (`w * h`) for a `[1, 3, h, w]` input. */
  det(input: Float32Array, w: number, h: number): Promise<Float32Array>;
  /** `[n, 2]` probabilities (upright, upside-down) for an `[n, 3, 80, 160]` input. */
  cls(input: Float32Array, n: number): Promise<Float32Array>;
  /** `[n, steps, classes]` softmax output for an `[n, 3, 48, width]` input. */
  rec(script: string, input: Float32Array, n: number, width: number): Promise<{ data: Float32Array; steps: number; classes: number }>;
  chars(script: string): readonly string[];
}

export const DEFAULTS = {
  maxPixels: 60_000_000,
  maxTiles: 400,
  maxLines: 20_000,
  minConf: 0.5,
  /** Detection input tile, pixels of the (possibly reduced) detection image. */
  tile: 1024,
  overlap: 128,
  /** Lines below this confidence are re-read with the other requested scripts. */
  retryConf: 0.8,
  /** Orientation classifier certainty needed to turn a line around. */
  flipConf: 0.9,
  /** Strips per recognition call, bounded by total width as well. */
  batchSize: 16,
  batchWidth: 4800,
};

interface Candidate {
  box: OrientedBox;
  score: number;
  /** Touches a tile seam, so the line may continue in the neighbouring tile. */
  cut: boolean;
}

function abortIfNeeded(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException('OCR aborted', 'AbortError');
}

/** Read a page. Coordinates in the result are in `source` pixels. */
export async function readPage(source: RasterSource, backend: OcrBackend, options: OcrOptions = {}): Promise<OcrPage> {
  const t0 = performance.now();
  const opts = { ...DEFAULTS, ...stripUndefined(options) };
  const { scripts } = scriptsForLangs(options.langs ?? ['en']);
  const limits: OcrLimit[] = [];

  // Working scale: reduce when the pixel or tile budget would be exceeded.
  let scale = 1;
  if (source.width * source.height > opts.maxPixels) {
    scale = Math.sqrt(opts.maxPixels / (source.width * source.height));
    limits.push('pixel-cap');
  }
  const stride = opts.tile - opts.overlap;
  // Large renders carry text well above the detector's needs; reading them at half size is ~3x faster.
  const ds = Math.min(1, Math.max(0.25, options.detScale ?? (Math.max(source.width, source.height) * scale >= 1600 ? 0.5 : 1)));
  const countTiles = (s: number) =>
    Math.ceil(Math.max(1, Math.round(source.width * s * ds) - opts.overlap) / stride) *
    Math.ceil(Math.max(1, Math.round(source.height * s * ds) - opts.overlap) / stride);
  while (countTiles(scale) > opts.maxTiles) {
    scale *= 0.9;
    if (!limits.includes('tile-cap')) limits.push('tile-cap');
  }
  const ww = Math.max(1, Math.round(source.width * scale));
  const wh = Math.max(1, Math.round(source.height * scale));
  const inv = 1 / scale;

  // Detection space is the working raster scaled by `ds`; recognition reads the working raster itself.
  const dw = Math.max(1, Math.round(ww * ds));
  const dh = Math.max(1, Math.round(wh * ds));
  const xs = tileStarts(dw, opts.tile, stride);
  const ys = tileStarts(dh, opts.tile, stride);
  const totalTiles = xs.length * ys.length;

  const lines: OcrLine[] = [];
  const accepted: Array<[number, number, number, number]> = [];
  const cutBoxes: Candidate[] = [];
  let done = 0;

  const report = (phase: 'detect' | 'recognize' | 'done', fraction: number) =>
    options.onProgress?.({ phase, fraction: Math.min(1, fraction), lines: lines.length });

  for (const ty of ys) {
    for (const tx of xs) {
      abortIfNeeded(options.signal);
      const tw = Math.min(opts.tile, dw - tx);
      const th = Math.min(opts.tile, dh - ty);
      // native (working-raster) region of this detection tile
      const nx = Math.round(tx / ds);
      const ny = Math.round(ty / ds);
      const nw = Math.min(ww - nx, Math.max(1, Math.round(tw / ds)));
      const nh = Math.min(wh - ny, Math.max(1, Math.round(th / ds)));
      const gray = await source.read(nx * inv, ny * inv, nw * inv, nh * inv, nw, nh, 'gray');
      if (isBlank(gray)) {
        done++;
        report('detect', done / totalTiles);
        continue;
      }
      const patch = grayPatch(gray, nx, ny, nw, nh);
      const detPatch = ds < 1 ? grayPatch(resampleArea(gray, nw, nh, 1, tw, th), 0, 0, tw, th) : patch;
      const cands = await detectTile(detPatch, backend, tx, ty, tw, th, dw, dh, ds);
      const whole: Candidate[] = [];
      for (const c of cands) {
        if (c.cut) {
          cutBoxes.push(c);
          continue;
        }
        const b = boxBounds(c.box);
        if (overlapsAny(accepted, b)) continue;
        accepted.push(b);
        whole.push(c);
      }
      const room = opts.maxLines - lines.length;
      if (room <= 0) {
        if (!limits.includes('line-cap')) limits.push('line-cap');
      } else {
        const take = whole.length > room ? whole.slice(0, room) : whole;
        if (take.length < whole.length && !limits.includes('line-cap')) limits.push('line-cap');
        lines.push(...(await recogniseBoxes(patch, take.map((c) => c.box), backend, scripts, opts, options.signal)));
      }
      done++;
      report('recognize', done / (totalTiles + 1));
    }
  }

  // Lines that crossed a tile seam: join the fragments, then read them from a fresh crop.
  const merged = mergeFragments(cutBoxes.filter((c) => !overlapsAny(accepted, boxBounds(c.box), 0.5)));
  for (const box of merged) {
    abortIfNeeded(options.signal);
    if (lines.length >= opts.maxLines) {
      if (!limits.includes('line-cap')) limits.push('line-cap');
      break;
    }
    const b = boxBounds(box);
    const pad = 4;
    const x0 = Math.max(0, Math.floor(b[0]) - pad);
    const y0 = Math.max(0, Math.floor(b[1]) - pad);
    const x1 = Math.min(ww, Math.ceil(b[2]) + pad);
    const y1 = Math.min(wh, Math.ceil(b[3]) + pad);
    if (x1 - x0 < 2 || y1 - y0 < 2) continue;
    const g = await source.read(x0 * inv, y0 * inv, (x1 - x0) * inv, (y1 - y0) * inv, x1 - x0, y1 - y0, 'gray');
    const patch = grayPatch(g, x0, y0, x1 - x0, y1 - y0);
    lines.push(...(await recogniseBoxes(patch, [box], backend, scripts, opts, options.signal)));
  }

  // Back to source pixels, reading order.
  const out = lines
    .filter((l) => l.conf >= opts.minConf && l.text.length > 0)
    .map((l) => toSource(l, inv));
  const ordered = readingOrder(out);
  report('done', 1);
  return {
    width: source.width,
    height: source.height,
    pxPerUnit: 1,
    lines: ordered,
    engine: 'device',
    scripts,
    ms: Math.round(performance.now() - t0),
    skewDeg: estimateSkewDeg(ordered),
    limits,
  };
}

function stripUndefined<T extends object>(o: T): Partial<T> {
  return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined)) as Partial<T>;
}

/** Tile origins along one axis: full coverage, last tile pulled back so every tile is full size. */
export function tileStarts(extent: number, tile: number, stride: number): number[] {
  if (extent <= tile) return [0];
  const out: number[] = [];
  for (let s = 0; ; s += stride) {
    if (s + tile >= extent) {
      out.push(Math.max(0, extent - tile));
      break;
    }
    out.push(s);
  }
  return out;
}

/** A tile with (almost) no ink is skipped without running the network. */
function isBlank(gray: Uint8Array): boolean {
  let min = 255;
  let max = 0;
  const step = Math.max(1, Math.floor(gray.length / 20000));
  for (let i = 0; i < gray.length; i += step) {
    const v = gray[i]!;
    if (v < min) min = v;
    if (v > max) max = v;
  }
  return max - min < 24;
}

function grayPatch(gray: Uint8Array, x0: number, y0: number, w: number, h: number): Patch {
  const rgb = new Uint8Array(w * h * 3);
  for (let i = 0, j = 0; i < w * h; i++, j += 3) rgb[j] = rgb[j + 1] = rgb[j + 2] = gray[i]!;
  return { x0, y0, width: w, height: h, rgb };
}

async function detectTile(patch: Patch, backend: OcrBackend, tx: number, ty: number, tw: number, th: number, ww: number, wh: number, ds: number): Promise<Candidate[]> {
  const iw = ceil32(tw);
  const ih = ceil32(th);
  let rgb = patch.rgb;
  if (iw !== tw || ih !== th) {
    rgb = new Uint8Array(iw * ih * 3).fill(255);
    for (let y = 0; y < th; y++) rgb.set(patch.rgb.subarray(y * tw * 3, (y + 1) * tw * 3), y * iw * 3);
  }
  const prob = await backend.det(detInput(rgb, iw, ih), iw, ih);
  const found: DetBox[] = dbPostprocess(prob, iw, ih, DEFAULT_DET);
  const seam = 3;
  const out: Candidate[] = [];
  for (const d of found) {
    const b = boxBounds(d.box);
    // drop boxes that are only padding or sit beyond the real tile
    if (b[0] >= tw || b[1] >= th) continue;
    const cutL = tx > 0 && b[0] <= seam;
    const cutT = ty > 0 && b[1] <= seam;
    const cutR = tx + tw < ww && b[2] >= tw - seam;
    const cutB = ty + th < wh && b[3] >= th - seam;
    out.push({ box: transformBox(d.box, 1 / ds, tx / ds, ty / ds), score: d.score, cut: cutL || cutT || cutR || cutB });
  }
  return out;
}

function overlapsAny(list: ReadonlyArray<[number, number, number, number]>, b: [number, number, number, number], ratio = 0.5): boolean {
  const area = boundsArea(b);
  if (area <= 0) return true;
  for (const o of list) {
    if (o[2] < b[0] || o[0] > b[2] || o[3] < b[1] || o[1] > b[3]) continue;
    const inter = boundsIntersection(o, b);
    if (inter / Math.min(area, boundsArea(o)) > ratio) return true;
  }
  return false;
}

/** Join pieces of one line that were cut by neighbouring tiles: same direction, same row, touching along it. */
export function mergeFragments(cands: ReadonlyArray<Candidate>): OrientedBox[] {
  const boxes = cands.map((c) => ({ ...c.box }));
  let changed = true;
  while (changed) {
    changed = false;
    outer: for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        const m = tryMerge(boxes[i]!, boxes[j]!);
        if (m) {
          boxes[i] = m;
          boxes.splice(j, 1);
          changed = true;
          break outer;
        }
      }
    }
  }
  return boxes;
}

function tryMerge(a: OrientedBox, b: OrientedBox): OrientedBox | null {
  let da = Math.abs(a.angle - b.angle);
  da = Math.min(da, Math.PI - da);
  if (da > 0.05) return null;
  const hMin = Math.min(a.h, b.h);
  if (Math.max(a.h, b.h) > hMin * 1.6) return null;
  const c = Math.cos(a.angle);
  const s = Math.sin(a.angle);
  const ua = a.cx * c + a.cy * s;
  const ub = b.cx * c + b.cy * s;
  const va = -a.cx * s + a.cy * c;
  const vb = -b.cx * s + b.cy * c;
  if (Math.abs(va - vb) > hMin * 0.5) return null;
  const a0 = ua - a.w / 2;
  const a1 = ua + a.w / 2;
  const b0 = ub - b.w / 2;
  const b1 = ub + b.w / 2;
  if (Math.max(a0, b0) - Math.min(a1, b1) > 4) return null;
  const u0 = Math.min(a0, b0);
  const u1 = Math.max(a1, b1);
  const v = (va * a.w + vb * b.w) / (a.w + b.w);
  const u = (u0 + u1) / 2;
  return orient({ cx: u * c - v * s, cy: u * s + v * c, w: u1 - u0, h: Math.max(a.h, b.h), angle: a.angle });
}

interface Strips {
  boxes: OrientedBox[];
  strips: Strip[];
}

function makeStrips(patch: Patch, boxes: OrientedBox[]): Strips {
  const strips = boxes.map((b) => {
    const width = recWidth(b.w / b.h);
    return { width, rgb: cropOriented(patch, b, width, REC_HEIGHT) };
  });
  return { boxes, strips };
}

/** Turn upside-down lines around (orientation classifier), then recognise. */
async function recogniseBoxes(
  patch: Patch,
  boxes: OrientedBox[],
  backend: OcrBackend,
  scripts: readonly string[],
  opts: typeof DEFAULTS & OcrOptions,
  signal?: AbortSignal,
): Promise<OcrLine[]> {
  if (boxes.length === 0) return [];
  // Orientation: the classifier is confident on Latin text but wrong on some scripts, so a line it would
  // turn (or doubts) is read both ways and the more confident reading wins.
  const first = makeStrips(patch, boxes);
  const entries: Array<{ idx: number; box: OrientedBox }> = [];
  for (let i = 0; i < boxes.length; i += 32) {
    abortIfNeeded(signal);
    const part = first.strips.slice(i, i + 32).map((s) => ({ width: s.width, height: REC_HEIGHT, rgb: s.rgb }));
    const probs = await backend.cls(clsBatchInput(part), part.length);
    for (let k = 0; k < part.length; k++) {
      const box = boxes[i + k]!;
      const turned = { ...box, angle: box.angle + Math.PI };
      const p180 = probs[k * 2 + 1]!;
      if (p180 > opts.flipConf) entries.push({ idx: i + k, box: turned }, { idx: i + k, box });
      else if (p180 > 0.2) entries.push({ idx: i + k, box }, { idx: i + k, box: turned });
      else entries.push({ idx: i + k, box });
    }
  }
  const final = makeStrips(patch, entries.map((e) => e.box));

  type Read = { text: string; conf: number; spans: Array<[number, number]>; script: string; box: OrientedBox };
  const results: Array<Read | null> = boxes.map(() => null);
  for (let si = 0; si < scripts.length; si++) {
    const script = scripts[si]!;
    const todo = final.strips
      .map((_, i) => i)
      .filter((i) => results[entries[i]!.idx] === null || results[entries[i]!.idx]!.conf < opts.retryConf);
    if (todo.length === 0) break;
    todo.sort((a, b) => final.strips[a]!.width - final.strips[b]!.width);
    let i = 0;
    while (i < todo.length) {
      abortIfNeeded(signal);
      const batch: number[] = [];
      let widest = 0;
      while (i < todo.length && batch.length < opts.batchSize) {
        const w = final.strips[todo[i]!]!.width;
        if (batch.length > 0 && Math.max(widest, w) * (batch.length + 1) > opts.batchWidth) break;
        batch.push(todo[i]!);
        widest = Math.max(widest, w);
        i++;
      }
      const { data, width } = recBatchInput(batch.map((k) => final.strips[k]!));
      const out = await backend.rec(script, data, batch.length, width);
      const chars = backend.chars(script);
      batch.forEach((k, n) => {
        const valid = Math.min(out.steps, Math.floor(final.strips[k]!.width / REC_STRIDE));
        const dec = ctcDecode(out.data, n * out.steps * out.classes, out.steps, out.classes, valid, chars);
        const idx = entries[k]!.idx;
        const prev = results[idx];
        if (dec.text && (!prev || dec.conf > prev.conf)) results[idx] = { ...dec, script, box: entries[k]!.box };
      });
    }
  }

  const lines: OcrLine[] = [];
  results.forEach((r) => {
    if (!r) return;
    lines.push({ text: r.text, conf: r.conf, box: r.box, bbox: boxBounds(r.box), script: r.script, spans: r.spans });
  });
  return lines;
}

function toSource(l: OcrLine, inv: number): OcrLine {
  if (inv === 1) return l;
  const box = transformBox(l.box, inv, 0, 0);
  return { ...l, box, bbox: boxBounds(box) };
}

/** Top-to-bottom rows, left to right within a row (rows are lines whose vertical extents mostly overlap). */
export function readingOrder(lines: OcrLine[]): OcrLine[] {
  const sorted = [...lines].sort((a, b) => a.box.cy - b.box.cy);
  const rows: OcrLine[][] = [];
  for (const l of sorted) {
    const row = rows[rows.length - 1];
    if (row) {
      const ref = row[0]!;
      const overlap = Math.min(ref.bbox[3], l.bbox[3]) - Math.max(ref.bbox[1], l.bbox[1]);
      if (overlap > 0.5 * Math.min(ref.bbox[3] - ref.bbox[1], l.bbox[3] - l.bbox[1])) {
        row.push(l);
        continue;
      }
    }
    rows.push([l]);
  }
  return rows.flatMap((r) => r.sort((a, b) => a.box.cx - b.box.cx));
}

/** Median text angle in degrees (clockwise-positive) from lines long enough to be trusted. */
export function estimateSkewDeg(lines: ReadonlyArray<OcrLine>): number | null {
  const angles: number[] = [];
  for (const l of lines) {
    if (l.box.w / l.box.h < 3 || l.text.length < 4) continue;
    let a = (l.box.angle * 180) / Math.PI;
    if (a > 90) a -= 180;
    else if (a <= -90) a += 180;
    if (Math.abs(a) <= 20) angles.push(a);
  }
  if (angles.length < 5) return null;
  angles.sort((x, y) => x - y);
  const mid = angles.length >> 1;
  return angles.length % 2 ? angles[mid]! : (angles[mid - 1]! + angles[mid]!) / 2;
}

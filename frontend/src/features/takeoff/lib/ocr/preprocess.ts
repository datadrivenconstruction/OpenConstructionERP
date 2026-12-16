// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Raster pre-processing for scanned sheets: flatten uneven lighting, binarise, estimate and remove skew.
 *
 * Measurements on a scan need the page upright and the ink separated from the paper; the same steps raise
 * OCR accuracy on poor scans. Everything here is pure (grey bytes in, grey bytes out) and linear in the
 * pixel count, so it can run in a worker on a tile or a down-scaled copy of a large sheet.
 *
 * Angles are in degrees, clockwise-positive on screen (y down), the same convention as `OcrPage.skewDeg`.
 */

import { resampleArea, type GrayImage } from './raster';

/** Otsu's global threshold of a grey image (0..255). */
export function otsuThreshold(g: GrayImage): number {
  const hist = new Float64Array(256);
  for (let i = 0; i < g.data.length; i++) hist[g.data[i]!]!++;
  const total = g.data.length;
  let sum = 0;
  for (let t = 0; t < 256; t++) sum += t * hist[t]!;
  let wB = 0;
  let sumB = 0;
  let best = 0;
  let threshold = 127;
  for (let t = 0; t < 256; t++) {
    wB += hist[t]!;
    if (wB === 0) continue;
    const wF = total - wB;
    if (wF === 0) break;
    sumB += t * hist[t]!;
    const mB = sumB / wB;
    const mF = (sum - sumB) / wF;
    const between = wB * wF * (mB - mF) * (mB - mF);
    if (between > best) {
      best = between;
      threshold = t;
    }
  }
  return threshold;
}

/** Integral images of the values and their squares, `(w + 1) x (h + 1)`. */
function integrals(g: GrayImage): { sum: Float64Array; sq: Float64Array; stride: number } {
  const stride = g.width + 1;
  const sum = new Float64Array(stride * (g.height + 1));
  const sq = new Float64Array(stride * (g.height + 1));
  for (let y = 0; y < g.height; y++) {
    let rs = 0;
    let rq = 0;
    for (let x = 0; x < g.width; x++) {
      const v = g.data[y * g.width + x]!;
      rs += v;
      rq += v * v;
      const o = (y + 1) * stride + x + 1;
      sum[o] = sum[o - stride]! + rs;
      sq[o] = sq[o - stride]! + rq;
    }
  }
  return { sum, sq, stride };
}

/**
 * Sauvola adaptive threshold: a pixel is ink when it is darker than `mean * (1 + k * (std / r - 1))` of
 * its window. Returns 0 for ink and 255 for paper. `window` is the odd side length in pixels.
 */
export function sauvolaBinarize(g: GrayImage, window = 31, k = 0.2, r = 128): GrayImage {
  const { sum, sq, stride } = integrals(g);
  const half = window >> 1;
  const out = new Uint8Array(g.data.length);
  for (let y = 0; y < g.height; y++) {
    const y0 = Math.max(0, y - half);
    const y1 = Math.min(g.height, y + half + 1);
    for (let x = 0; x < g.width; x++) {
      const x0 = Math.max(0, x - half);
      const x1 = Math.min(g.width, x + half + 1);
      const n = (x1 - x0) * (y1 - y0);
      const s = sum[y1 * stride + x1]! - sum[y0 * stride + x1]! - sum[y1 * stride + x0]! + sum[y0 * stride + x0]!;
      const q = sq[y1 * stride + x1]! - sq[y0 * stride + x1]! - sq[y1 * stride + x0]! + sq[y0 * stride + x0]!;
      const mean = s / n;
      const std = Math.sqrt(Math.max(0, q / n - mean * mean));
      out[y * g.width + x] = g.data[y * g.width + x]! <= mean * (1 + k * (std / r - 1)) ? 0 : 255;
    }
  }
  return { width: g.width, height: g.height, data: out };
}

/**
 * Remove uneven illumination: divide by the local background (a large box mean) and rescale so paper maps
 * to white. `window` should be several times the size of a character.
 */
export function flattenBackground(g: GrayImage, window = 61): GrayImage {
  // Background estimate from a reduced copy: mean of a big window is smooth, so 1/4 scale is exact enough.
  const f = Math.max(1, Math.min(4, Math.floor(window / 15)));
  const sw = Math.max(1, Math.ceil(g.width / f));
  const sh = Math.max(1, Math.ceil(g.height / f));
  const small: GrayImage = { width: sw, height: sh, data: resampleArea(g.data, g.width, g.height, 1, sw, sh) };
  const { sum, stride } = integrals(small);
  const half = Math.max(1, Math.round(window / f / 2));
  const bg = new Float32Array(sw * sh);
  for (let y = 0; y < sh; y++) {
    const y0 = Math.max(0, y - half);
    const y1 = Math.min(sh, y + half + 1);
    for (let x = 0; x < sw; x++) {
      const x0 = Math.max(0, x - half);
      const x1 = Math.min(sw, x + half + 1);
      bg[y * sw + x] = (sum[y1 * stride + x1]! - sum[y0 * stride + x1]! - sum[y1 * stride + x0]! + sum[y0 * stride + x0]!) / ((x1 - x0) * (y1 - y0));
    }
  }
  const out = new Uint8Array(g.data.length);
  for (let y = 0; y < g.height; y++) {
    const sy = Math.min(sh - 1, Math.floor(y / f));
    for (let x = 0; x < g.width; x++) {
      const b = bg[sy * sw + Math.min(sw - 1, Math.floor(x / f))]!;
      const v = g.data[y * g.width + x]!;
      // the mean includes ink, so paper sits a little above it: scale so a pixel at the mean maps to ~235
      out[y * g.width + x] = Math.max(0, Math.min(255, Math.round((v / Math.max(8, b)) * 235)));
    }
  }
  return { width: g.width, height: g.height, data: out };
}

export interface SkewEstimate {
  /** Clockwise-positive angle of the text/rule direction, degrees. */
  angleDeg: number;
  /** Peak sharpness over the median of the scan: ~1 means no preferred direction. */
  confidence: number;
}

/**
 * Skew by projection profile: rotate the ink points through candidate angles and keep the one whose row
 * histogram is sharpest (text lines and long horizontal rules collapse into a few tall rows).
 */
export function estimateSkew(g: GrayImage, maxAngleDeg = 6): SkewEstimate {
  const longest = Math.max(g.width, g.height);
  const scale = Math.min(1, 1400 / longest);
  const w = Math.max(8, Math.round(g.width * scale));
  const h = Math.max(8, Math.round(g.height * scale));
  const small: GrayImage = scale < 1 ? { width: w, height: h, data: resampleArea(g.data, g.width, g.height, 1, w, h) } : g;
  const bin = sauvolaBinarize(small, Math.max(15, (Math.min(small.width, small.height) / 40) | 1), 0.25);

  const xs: number[] = [];
  const ys: number[] = [];
  let ink = 0;
  for (let i = 0; i < bin.data.length; i++) if (bin.data[i] === 0) ink++;
  const keep = Math.max(1, Math.floor(ink / 80000));
  let seen = 0;
  for (let y = 0; y < bin.height; y++) {
    for (let x = 0; x < bin.width; x++) {
      if (bin.data[y * bin.width + x] === 0 && seen++ % keep === 0) {
        xs.push(x);
        ys.push(y);
      }
    }
  }
  if (xs.length < 50) return { angleDeg: 0, confidence: 1 };

  const diag = Math.ceil(Math.hypot(bin.width, bin.height)) + 2;
  const hist = new Float64Array(diag * 2);
  const sharpness = (deg: number): number => {
    const a = (deg * Math.PI) / 180;
    const c = Math.cos(a);
    const s = Math.sin(a);
    hist.fill(0);
    for (let i = 0; i < xs.length; i++) hist[Math.round(-xs[i]! * s + ys[i]! * c) + diag]!++;
    let score = 0;
    for (let i = 1; i < hist.length; i++) {
      const d = hist[i]! - hist[i - 1]!;
      score += d * d;
    }
    return score;
  };

  const scores: Array<[number, number]> = [];
  for (let a = -maxAngleDeg; a <= maxAngleDeg + 1e-9; a += 0.25) scores.push([a, sharpness(a)]);
  let best = scores[0]!;
  for (const sc of scores) if (sc[1] > best[1]) best = sc;
  let refined = best;
  for (let a = best[0] - 0.25; a <= best[0] + 0.25 + 1e-9; a += 0.05) {
    const sc = sharpness(a);
    if (sc > refined[1]) refined = [a, sc];
  }
  const sorted = scores.map((s) => s[1]).sort((x, y) => x - y);
  const median = sorted[sorted.length >> 1]!;
  return { angleDeg: Math.round(refined[0] * 100) / 100, confidence: median > 0 ? refined[1] / median : 1 };
}

/** Rotate by `deg` clockwise about the image centre, same canvas size, bilinear, `fill` outside. */
export function rotateGray(g: GrayImage, deg: number, fill = 255): GrayImage {
  const a = (deg * Math.PI) / 180;
  const c = Math.cos(a);
  const s = Math.sin(a);
  const cx = (g.width - 1) / 2;
  const cy = (g.height - 1) / 2;
  const out = new Uint8Array(g.data.length);
  for (let y = 0; y < g.height; y++) {
    for (let x = 0; x < g.width; x++) {
      const dx = x - cx;
      const dy = y - cy;
      // inverse rotation (counter-clockwise by deg) to find the source pixel
      const sx = cx + dx * c + dy * s;
      const sy = cy - dx * s + dy * c;
      if (sx < 0 || sy < 0 || sx > g.width - 1 || sy > g.height - 1) {
        out[y * g.width + x] = fill;
        continue;
      }
      const x0 = Math.floor(sx);
      const y0 = Math.floor(sy);
      const x1 = Math.min(g.width - 1, x0 + 1);
      const y1 = Math.min(g.height - 1, y0 + 1);
      const tx = sx - x0;
      const ty = sy - y0;
      const p = (g.data[y0 * g.width + x0]! * (1 - tx) + g.data[y0 * g.width + x1]! * tx) * (1 - ty) + (g.data[y1 * g.width + x0]! * (1 - tx) + g.data[y1 * g.width + x1]! * tx) * ty;
      out[y * g.width + x] = Math.round(p);
    }
  }
  return { width: g.width, height: g.height, data: out };
}

/** Maps a point of the original raster to its place in the image rotated by `deg`, and back. */
export function rotationMapper(width: number, height: number, deg: number): { forward(p: { x: number; y: number }): { x: number; y: number }; inverse(p: { x: number; y: number }): { x: number; y: number } } {
  const a = (deg * Math.PI) / 180;
  const c = Math.cos(a);
  const s = Math.sin(a);
  const cx = (width - 1) / 2;
  const cy = (height - 1) / 2;
  return {
    forward: (p) => ({ x: cx + (p.x - cx) * c - (p.y - cy) * s, y: cy + (p.x - cx) * s + (p.y - cy) * c }),
    inverse: (p) => ({ x: cx + (p.x - cx) * c + (p.y - cy) * s, y: cy - (p.x - cx) * s + (p.y - cy) * c }),
  };
}

export interface ScanOptions {
  /** Remove uneven lighting first. Default true. */
  flatten?: boolean;
  /** Produce the ink/paper image. Default true. */
  binarise?: boolean;
  /** Straighten the page. Default true. */
  deskew?: boolean;
  /** Skews smaller than this (degrees) are left alone. Default 0.15. */
  minSkewDeg?: number;
  /** Estimates less sharp than this are not trusted. Default 1.5. */
  minConfidence?: number;
  maxSkewDeg?: number;
}

export interface ScanResult {
  /** The straightened, flattened grey image. */
  gray: GrayImage;
  /** Ink (0) / paper (255), when `binarise` was on. */
  binary: GrayImage | null;
  skew: SkewEstimate;
  /** Degrees the image was rotated counter-clockwise by to straighten it (0 when none). */
  rotatedDeg: number;
  /** Maps points of the input raster to the result and back. */
  map: ReturnType<typeof rotationMapper>;
}

/** The full scan clean-up: flatten, estimate skew, rotate, binarise. */
export function preprocessScan(input: GrayImage, o: ScanOptions = {}): ScanResult {
  const minSkew = o.minSkewDeg ?? 0.15;
  let gray = o.flatten === false ? input : flattenBackground(input, Math.max(31, ((Math.min(input.width, input.height) / 20) | 1)));
  const skew = o.deskew === false ? { angleDeg: 0, confidence: 1 } : estimateSkew(gray, o.maxSkewDeg ?? 6);
  let rotatedDeg = 0;
  if (o.deskew !== false && Math.abs(skew.angleDeg) >= minSkew && skew.confidence >= (o.minConfidence ?? 1.5)) {
    rotatedDeg = -skew.angleDeg;
    gray = rotateGray(gray, rotatedDeg);
  }
  const binary = o.binarise === false ? null : sauvolaBinarize(gray, Math.max(15, ((Math.min(gray.width, gray.height) / 40) | 1)), 0.2);
  return { gray, binary, skew, rotatedDeg, map: rotationMapper(input.width, input.height, rotatedDeg) };
}

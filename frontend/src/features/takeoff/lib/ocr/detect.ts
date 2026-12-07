// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Text detection around the DB (differentiable binarisation) network: build the input tensor from pixels
 * and turn the probability map into oriented text boxes. Pure functions; the network call lives in
 * `pipeline.ts` so this part is testable without a model.
 */

import { boxBounds, minAreaRect, orient } from './geometry';
import type { OrientedBox, Pt } from './types';

export interface DetParams {
  /** Probability above which a pixel is text. */
  thresh: number;
  /** Boxes whose mean probability is lower are dropped. */
  boxThresh: number;
  /** Expansion of the shrunk text region, as a multiple of area / perimeter. */
  unclip: number;
  /** Shortest side kept, in pixels of the detection input. */
  minSize: number;
  /** Most boxes returned from one map. */
  maxCandidates: number;
}

export const DEFAULT_DET: DetParams = { thresh: 0.3, boxThresh: 0.6, unclip: 1.5, minSize: 3, maxCandidates: 3000 };

export interface DetBox {
  box: OrientedBox;
  score: number;
}

const MEAN = [0.485, 0.456, 0.406];
const STD = [0.229, 0.224, 0.225];

/** CHW float input, BGR plane order, ImageNet mean/std (the order the weights were trained with).
 *  `rgb` is interleaved RGB; width and height must be multiples of 32. */
export function detInput(rgb: Uint8Array, w: number, h: number): Float32Array {
  const n = w * h;
  const out = new Float32Array(3 * n);
  const kB = 1 / (255 * STD[0]!);
  const kG = 1 / (255 * STD[1]!);
  const kR = 1 / (255 * STD[2]!);
  const oB = -MEAN[0]! / STD[0]!;
  const oG = -MEAN[1]! / STD[1]!;
  const oR = -MEAN[2]! / STD[2]!;
  for (let i = 0, j = 0; i < n; i++, j += 3) {
    out[i] = rgb[j + 2]! * kB + oB;
    out[n + i] = rgb[j + 1]! * kG + oG;
    out[2 * n + i] = rgb[j]! * kR + oR;
  }
  return out;
}

/** Round up to a multiple of 32 (the network downsamples by 32 and upsamples back). */
export function ceil32(v: number): number {
  return Math.max(32, Math.ceil(v / 32) * 32);
}

/**
 * Oriented boxes from a probability map (`w x h`, row-major). Connected regions above `thresh` become
 * boxes by minimum-area rectangle, are scored by the mean probability inside the rectangle, and are grown
 * by the unclip distance because the network predicts a shrunk core of each text line.
 */
export function dbPostprocess(prob: Float32Array, w: number, h: number, params: Partial<DetParams> = {}): DetBox[] {
  const p = { ...DEFAULT_DET, ...params };
  const mask = new Uint8Array(w * h);
  for (let i = 0; i < mask.length; i++) mask[i] = prob[i]! > p.thresh ? 1 : 0;
  const stack = new Int32Array(w * h);
  const out: DetBox[] = [];

  for (let start = 0; start < mask.length; start++) {
    if (mask[start] !== 1) continue;
    // flood fill (8-connected), collecting boundary pixels for the hull
    let sp = 0;
    stack[sp++] = start;
    mask[start] = 2;
    const edge: Pt[] = [];
    let count = 0;
    while (sp > 0) {
      const cur = stack[--sp]!;
      const cx = cur % w;
      const cy = (cur - cx) / w;
      count++;
      let boundary = false;
      for (let dy = -1; dy <= 1; dy++) {
        const ny = cy + dy;
        for (let dx = -1; dx <= 1; dx++) {
          if (dx === 0 && dy === 0) continue;
          const nx = cx + dx;
          if (nx < 0 || ny < 0 || nx >= w || ny >= h) {
            boundary = true;
            continue;
          }
          const ni = ny * w + nx;
          const m = mask[ni]!;
          if (m === 0) {
            if (dx === 0 || dy === 0) boundary = true;
          } else if (m === 1) {
            mask[ni] = 2;
            stack[sp++] = ni;
          }
        }
      }
      if (boundary) edge.push({ x: cx, y: cy });
    }
    if (count < 6) continue;
    const rect = minAreaRect(edge);
    // pixel centres span (extent - 1); a pixel is one unit wide
    const core = orient({ ...rect, w: rect.w + 1, h: rect.h + 1 });
    if (Math.min(core.w, core.h) < p.minSize) continue;
    const score = rectMeanProb(prob, w, h, core);
    if (score < p.boxThresh) continue;
    const d = (core.w * core.h * p.unclip) / (2 * (core.w + core.h));
    const grown = orient({ ...core, w: core.w + 2 * d, h: core.h + 2 * d });
    if (Math.min(grown.w, grown.h) < p.minSize + 2) continue;
    out.push({ box: grown, score });
    if (out.length >= p.maxCandidates) break;
  }
  return out;
}

/** Mean probability inside an oriented rectangle. */
export function rectMeanProb(prob: Float32Array, w: number, h: number, box: OrientedBox): number {
  const [x0, y0, x1, y1] = boxBounds(box);
  const c = Math.cos(box.angle);
  const s = Math.sin(box.angle);
  const ix0 = Math.max(0, Math.floor(x0));
  const iy0 = Math.max(0, Math.floor(y0));
  const ix1 = Math.min(w - 1, Math.ceil(x1));
  const iy1 = Math.min(h - 1, Math.ceil(y1));
  let sum = 0;
  let n = 0;
  const hw = box.w / 2;
  const hh = box.h / 2;
  for (let y = iy0; y <= iy1; y++) {
    for (let x = ix0; x <= ix1; x++) {
      const dx = x + 0.5 - box.cx;
      const dy = y + 0.5 - box.cy;
      const u = dx * c + dy * s;
      const v = -dx * s + dy * c;
      if (Math.abs(u) <= hw && Math.abs(v) <= hh) {
        sum += prob[y * w + x]!;
        n++;
      }
    }
  }
  return n > 0 ? sum / n : 0;
}

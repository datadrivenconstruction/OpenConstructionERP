// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/** Pixel helpers shared by pre-processing and OCR: grey conversion, resampling, oriented crops. */

import type { OrientedBox, RasterSource } from './types';

export interface RgbaImage {
  width: number;
  height: number;
  /** RGBA, 4 bytes per pixel (the shape of canvas `ImageData`). */
  data: Uint8ClampedArray | Uint8Array;
}

export interface GrayImage {
  width: number;
  height: number;
  data: Uint8Array;
}

/** Rec. 601 luma, integer maths. */
export function rgbaToGray(img: RgbaImage): GrayImage {
  const n = img.width * img.height;
  const out = new Uint8Array(n);
  const d = img.data;
  for (let i = 0, j = 0; i < n; i++, j += 4) {
    out[i] = (d[j]! * 77 + d[j + 1]! * 150 + d[j + 2]! * 29) >> 8;
  }
  return { width: img.width, height: img.height, data: out };
}

/** Box-filter (area average) resample of an interleaved image with `ch` channels. Exact for downscaling. */
export function resampleArea(
  src: Uint8Array | Uint8ClampedArray,
  sw: number,
  sh: number,
  ch: number,
  dw: number,
  dh: number,
): Uint8Array {
  const out = new Uint8Array(dw * dh * ch);
  if (dw === sw && dh === sh) {
    out.set(src.subarray(0, out.length));
    return out;
  }
  const xs = sw / dw;
  const ys = sh / dh;
  const acc = new Float64Array(ch);
  for (let y = 0; y < dh; y++) {
    const y0 = y * ys;
    const y1 = (y + 1) * ys;
    const iy0 = Math.floor(y0);
    const iy1 = Math.min(sh, Math.ceil(y1));
    for (let x = 0; x < dw; x++) {
      const x0 = x * xs;
      const x1 = (x + 1) * xs;
      const ix0 = Math.floor(x0);
      const ix1 = Math.min(sw, Math.ceil(x1));
      acc.fill(0);
      let wsum = 0;
      for (let sy = iy0; sy < iy1; sy++) {
        const wy = Math.min(sy + 1, y1) - Math.max(sy, y0);
        for (let sx = ix0; sx < ix1; sx++) {
          const w = wy * (Math.min(sx + 1, x1) - Math.max(sx, x0));
          const o = (sy * sw + sx) * ch;
          for (let c = 0; c < ch; c++) acc[c]! += src[o + c]! * w;
          wsum += w;
        }
      }
      const o = (y * dw + x) * ch;
      for (let c = 0; c < ch; c++) out[o + c] = wsum > 0 ? Math.round(acc[c]! / wsum) : 255;
    }
  }
  return out;
}

/** Bilinear resample used when enlarging; clamps at the edges. */
export function resampleBilinear(
  src: Uint8Array | Uint8ClampedArray,
  sw: number,
  sh: number,
  ch: number,
  dw: number,
  dh: number,
): Uint8Array {
  const out = new Uint8Array(dw * dh * ch);
  const xr = sw / dw;
  const yr = sh / dh;
  for (let y = 0; y < dh; y++) {
    const fy = Math.max(0, Math.min(sh - 1, (y + 0.5) * yr - 0.5));
    const y0 = Math.floor(fy);
    const y1 = Math.min(sh - 1, y0 + 1);
    const ty = fy - y0;
    for (let x = 0; x < dw; x++) {
      const fx = Math.max(0, Math.min(sw - 1, (x + 0.5) * xr - 0.5));
      const x0 = Math.floor(fx);
      const x1 = Math.min(sw - 1, x0 + 1);
      const tx = fx - x0;
      for (let c = 0; c < ch; c++) {
        const a = src[(y0 * sw + x0) * ch + c]!;
        const b = src[(y0 * sw + x1) * ch + c]!;
        const cc = src[(y1 * sw + x0) * ch + c]!;
        const d = src[(y1 * sw + x1) * ch + c]!;
        out[(y * dw + x) * ch + c] = Math.round((a * (1 - tx) + b * tx) * (1 - ty) + (cc * (1 - tx) + d * tx) * ty);
      }
    }
  }
  return out;
}

/** A `RasterSource` over an in-memory RGBA bitmap. */
export function memorySource(img: RgbaImage): RasterSource {
  const gray = rgbaToGray(img);
  return {
    width: img.width,
    height: img.height,
    read(x, y, w, h, outW, outH, mode) {
      const ch = mode === 'gray' ? 1 : 3;
      const x0 = Math.max(0, Math.floor(x));
      const y0 = Math.max(0, Math.floor(y));
      const x1 = Math.min(img.width, Math.ceil(x + w));
      const y1 = Math.min(img.height, Math.ceil(y + h));
      const cw = Math.max(1, x1 - x0);
      const chh = Math.max(1, y1 - y0);
      const crop = new Uint8Array(cw * chh * ch);
      for (let yy = 0; yy < chh; yy++) {
        for (let xx = 0; xx < cw; xx++) {
          const si = (y0 + yy) * img.width + (x0 + xx);
          if (mode === 'gray') crop[yy * cw + xx] = gray.data[si]!;
          else {
            crop[(yy * cw + xx) * 3] = img.data[si * 4]!;
            crop[(yy * cw + xx) * 3 + 1] = img.data[si * 4 + 1]!;
            crop[(yy * cw + xx) * 3 + 2] = img.data[si * 4 + 2]!;
          }
        }
      }
      if (cw === outW && chh === outH) return crop;
      return outW < cw || outH < chh ? resampleArea(crop, cw, chh, ch, outW, outH) : resampleBilinear(crop, cw, chh, ch, outW, outH);
    },
  };
}

/**
 * Sample an oriented box into an `outW x outH` strip, text running left to right. `rgb` data are returned
 * in B, G, R plane order as CHW floats scaled by `scale` after `(v / 255 - mean) / std`; the models were
 * trained on BGR input.
 *
 * `sample` reads grey/RGB from a patch held in memory; `patch` is the pixel region (x0,y0 origin) that
 * contains the box.
 */
export interface Patch {
  x0: number;
  y0: number;
  width: number;
  height: number;
  /** Interleaved RGB. */
  rgb: Uint8Array;
}

/** Bilinear sample of a patch at global coordinates. Outside the patch is white. */
function sampleRgb(p: Patch, gx: number, gy: number, out: Float32Array | number[], o: number): void {
  const x = gx - p.x0 - 0.5;
  const y = gy - p.y0 - 0.5;
  if (x < -1 || y < -1 || x > p.width || y > p.height) {
    out[o] = out[o + 1] = out[o + 2] = 255;
    return;
  }
  const xf = Math.floor(x);
  const yf = Math.floor(y);
  const tx = x - xf;
  const ty = y - yf;
  const cx0 = Math.max(0, Math.min(p.width - 1, xf));
  const cx1 = Math.max(0, Math.min(p.width - 1, xf + 1));
  const cy0 = Math.max(0, Math.min(p.height - 1, yf));
  const cy1 = Math.max(0, Math.min(p.height - 1, yf + 1));
  const i00 = (cy0 * p.width + cx0) * 3;
  const i10 = (cy0 * p.width + cx1) * 3;
  const i01 = (cy1 * p.width + cx0) * 3;
  const i11 = (cy1 * p.width + cx1) * 3;
  for (let c = 0; c < 3; c++) {
    const top = p.rgb[i00 + c]! * (1 - tx) + p.rgb[i10 + c]! * tx;
    const bot = p.rgb[i01 + c]! * (1 - tx) + p.rgb[i11 + c]! * tx;
    out[o + c] = top * (1 - ty) + bot * ty;
  }
}

/** Interleaved RGB of an oriented box straightened to `outW x outH` (text left to right, optionally flipped 180 deg). */
export function cropOriented(p: Patch, box: OrientedBox, outW: number, outH: number, flip = false): Uint8Array {
  const out = new Uint8Array(outW * outH * 3);
  const c = Math.cos(box.angle);
  const s = Math.sin(box.angle);
  const tmp = [0, 0, 0];
  for (let y = 0; y < outH; y++) {
    const v = ((y + 0.5) / outH - 0.5) * box.h * (flip ? -1 : 1);
    for (let x = 0; x < outW; x++) {
      const u = ((x + 0.5) / outW - 0.5) * box.w * (flip ? -1 : 1);
      sampleRgb(p, box.cx + u * c - v * s, box.cy + u * s + v * c, tmp, 0);
      const o = (y * outW + x) * 3;
      out[o] = tmp[0]!;
      out[o + 1] = tmp[1]!;
      out[o + 2] = tmp[2]!;
    }
  }
  return out;
}

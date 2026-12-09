// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Text recognition around the CRNN/CTC network: batch tensors from straightened line crops, greedy CTC
 * decoding with a per-character position and confidence. Pure functions.
 */

export const REC_HEIGHT = 48;
/** The network emits one time step per 8 input columns. */
export const REC_STRIDE = 8;
/** Widest strip fed to the network; longer lines are squeezed to this. */
export const REC_MAX_WIDTH = 3200;
export const CLS_H = 80;
export const CLS_W = 160;

/** Width of the strip for a line of aspect ratio `w / h`, a multiple of the stride. */
export function recWidth(aspect: number): number {
  const raw = Math.ceil(REC_HEIGHT * Math.max(aspect, 0.1));
  const w = Math.min(REC_MAX_WIDTH, Math.max(REC_STRIDE * 2, raw));
  return Math.ceil(w / REC_STRIDE) * REC_STRIDE;
}

/** One straightened line crop: interleaved RGB, `REC_HEIGHT` tall. */
export interface Strip {
  width: number;
  rgb: Uint8Array;
}

/** Batch tensor `[n, 3, 48, maxW]`, BGR planes, `(v/255 - 0.5)/0.5`, short strips right-padded with 0. */
export function recBatchInput(strips: ReadonlyArray<Strip>): { data: Float32Array; width: number } {
  const width = strips.reduce((m, s) => Math.max(m, s.width), 0);
  const plane = REC_HEIGHT * width;
  const data = new Float32Array(strips.length * 3 * plane);
  strips.forEach((s, n) => {
    const base = n * 3 * plane;
    for (let y = 0; y < REC_HEIGHT; y++) {
      for (let x = 0; x < s.width; x++) {
        const j = (y * s.width + x) * 3;
        const o = base + y * width + x;
        data[o] = s.rgb[j + 2]! / 127.5 - 1;
        data[o + plane] = s.rgb[j + 1]! / 127.5 - 1;
        data[o + 2 * plane] = s.rgb[j]! / 127.5 - 1;
      }
    }
  });
  return { data, width };
}

/** Orientation classifier input `[n, 3, 80, 160]`: each strip scaled to height 80, right-padded with 0. */
export function clsBatchInput(strips: ReadonlyArray<{ width: number; height: number; rgb: Uint8Array }>): Float32Array {
  const plane = CLS_H * CLS_W;
  const data = new Float32Array(strips.length * 3 * plane);
  strips.forEach((s, n) => {
    const base = n * 3 * plane;
    const outW = Math.min(CLS_W, Math.max(1, Math.ceil((CLS_H * s.width) / s.height)));
    for (let y = 0; y < CLS_H; y++) {
      const sy = Math.min(s.height - 1, Math.floor(((y + 0.5) * s.height) / CLS_H));
      for (let x = 0; x < outW; x++) {
        const sx = Math.min(s.width - 1, Math.floor(((x + 0.5) * s.width) / outW));
        const j = (sy * s.width + sx) * 3;
        const o = base + y * CLS_W + x;
        data[o] = s.rgb[j + 2]! / 127.5 - 1;
        data[o + plane] = s.rgb[j + 1]! / 127.5 - 1;
        data[o + 2 * plane] = s.rgb[j]! / 127.5 - 1;
      }
    }
  });
  return data;
}

export interface Decoded {
  text: string;
  conf: number;
  /** Per UTF-16 code unit of `text`: start/end as a fraction of the (unpadded) strip width. */
  spans: Array<[number, number]>;
}

/**
 * Greedy CTC decode of one sequence of class probabilities (`steps x classes`, row-major, already
 * softmaxed). Class 0 is blank; class `i` is `chars[i - 1]`. Only the first `validSteps` steps belong to
 * the strip (the rest is batch padding). Leading and trailing spaces are trimmed.
 *
 * A character's span runs from the middle between its emission and the previous character's to the middle
 * between its emission and the next one's; the ends are bounded by half the typical pitch.
 */
export function ctcDecode(probs: Float32Array, offset: number, steps: number, classes: number, validSteps: number, chars: readonly string[]): Decoded {
  const emitted: Array<{ ch: string; pos: number; p: number }> = [];
  let prev = 0;
  let runStart = 0;
  let runBest = 0;
  let runIdx = 0;
  const flush = (end: number) => {
    if (runIdx > 0) emitted.push({ ch: chars[runIdx - 1] ?? '', pos: (runStart + end) / 2 + 0.5, p: runBest });
  };
  const n = Math.min(steps, validSteps);
  for (let t = 0; t < n; t++) {
    const base = offset + t * classes;
    let best = 0;
    let bp = probs[base]!;
    for (let c = 1; c < classes; c++) {
      const v = probs[base + c]!;
      if (v > bp) {
        bp = v;
        best = c;
      }
    }
    if (best !== prev) {
      flush(t - 1);
      runStart = t;
      runBest = best === 0 ? 0 : bp;
      runIdx = best;
    } else if (best !== 0 && bp > runBest) {
      runBest = bp;
    }
    prev = best;
  }
  flush(n - 1);

  if (emitted.length === 0) return { text: '', conf: 0, spans: [] };
  const pitch =
    emitted.length > 1 ? (emitted[emitted.length - 1]!.pos - emitted[0]!.pos) / (emitted.length - 1) : 4;
  let text = '';
  const spans: Array<[number, number]> = [];
  let confSum = 0;
  let confN = 0;
  emitted.forEach((e, i) => {
    const left = i === 0 ? e.pos - pitch / 2 : (emitted[i - 1]!.pos + e.pos) / 2;
    const right = i === emitted.length - 1 ? e.pos + pitch / 2 : (emitted[i + 1]!.pos + e.pos) / 2;
    const s: [number, number] = [Math.max(0, left) / validSteps, Math.min(validSteps, right) / validSteps];
    for (let k = 0; k < e.ch.length; k++) {
      text += e.ch[k];
      spans.push(s);
    }
    confSum += e.p;
    confN++;
  });
  // trim spaces
  let a = 0;
  let b = text.length;
  while (a < b && text[a] === ' ') a++;
  while (b > a && text[b - 1] === ' ') b--;
  return { text: text.slice(a, b), conf: confN ? confSum / confN : 0, spans: spans.slice(a, b) };
}

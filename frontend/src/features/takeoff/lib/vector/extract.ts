// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * PDF.js operator list -> flat line segments in viewer units.
 *
 * Pure and dependency-free so it runs unchanged in a Web Worker, in the main
 * thread fallback and in unit tests. The operator ids below are the PDF.js 6
 * `OPS` values; `extract.test.ts` asserts they still match the installed
 * library so a PDF.js bump cannot silently break extraction.
 *
 * PDF.js 6 folds the painting operator into `constructPath`:
 * `args = [paintOp, [Float32Array path], minMax]` where the path is a stream of
 * `DrawOPS` codes followed by their coordinates. Clip-only paths (`endPath`,
 * `clip`) are skipped: they are not drawn geometry.
 */

import {
  SEG_CURVE,
  SEG_END_REAL,
  SEG_FILL,
  SEG_START_REAL,
  SEG_STROKE,
  type VectorSheetData,
} from './types';

export const OP = {
  setLineWidth: 2,
  save: 10,
  restore: 11,
  transform: 12,
  stroke: 20,
  closeStroke: 21,
  fill: 22,
  eoFill: 23,
  fillStroke: 24,
  eoFillStroke: 25,
  closeFillStroke: 26,
  closeEOFillStroke: 27,
  endPath: 28,
  clip: 29,
  paintFormXObjectBegin: 74,
  paintFormXObjectEnd: 75,
  constructPath: 91,
} as const;

const DRAW_MOVE = 0;
const DRAW_LINE = 1;
const DRAW_CUBIC = 2;
const DRAW_QUAD = 3;
const DRAW_CLOSE = 4;

type Matrix = readonly [number, number, number, number, number, number];

/** `a` applied after `b` (PDF `cm`: new CTM = compose(ctm, m)). */
export function composeMatrix(a: Matrix, b: Matrix): Matrix {
  return [
    a[0] * b[0] + a[2] * b[1],
    a[1] * b[0] + a[3] * b[1],
    a[0] * b[2] + a[2] * b[3],
    a[1] * b[2] + a[3] * b[3],
    a[0] * b[4] + a[2] * b[5] + a[4],
    a[1] * b[4] + a[3] * b[5] + a[5],
  ];
}

export interface ExtractOptions {
  /** Hard cap on emitted segments; the sheet is flagged `truncated` past it. */
  maxSegments?: number;
  /** Max deviation (viewer units) allowed when flattening curves. */
  curveTolerance?: number;
}

export const DEFAULT_MAX_SEGMENTS = 3_000_000;

/** Growable segment sink backed by typed arrays. */
class Sink {
  coords: Float32Array;
  flags: Uint8Array;
  widths: Float32Array;
  count = 0;
  truncated = false;
  constructor(
    private readonly cap: number,
    initial = 4096,
  ) {
    const n = Math.min(initial, cap);
    this.coords = new Float32Array(n * 4);
    this.flags = new Uint8Array(n);
    this.widths = new Float32Array(n);
  }
  private grow(): void {
    const n = Math.min(this.cap, Math.max(this.flags.length * 2, 4096));
    const c = new Float32Array(n * 4);
    c.set(this.coords);
    const f = new Uint8Array(n);
    f.set(this.flags);
    const w = new Float32Array(n);
    w.set(this.widths);
    this.coords = c;
    this.flags = f;
    this.widths = w;
  }
  push(x1: number, y1: number, x2: number, y2: number, flags: number, width: number): void {
    if (x1 === x2 && y1 === y2) return;
    if (!(Number.isFinite(x1) && Number.isFinite(y1) && Number.isFinite(x2) && Number.isFinite(y2))) return;
    if (this.count >= this.cap) {
      this.truncated = true;
      return;
    }
    if (this.count >= this.flags.length) this.grow();
    const o = this.count * 4;
    this.coords[o] = x1;
    this.coords[o + 1] = y1;
    this.coords[o + 2] = x2;
    this.coords[o + 3] = y2;
    this.flags[this.count] = flags;
    this.widths[this.count] = width;
    this.count++;
  }
}

function flattenCubic(
  sink: Sink,
  x0: number, y0: number, x1: number, y1: number,
  x2: number, y2: number, x3: number, y3: number,
  tol: number, flags: number, width: number,
): void {
  // Control-polygon deviation bounds the curve error; n grows with sqrt.
  const dx = Math.max(Math.abs(x0 - 2 * x1 + x2), Math.abs(x1 - 2 * x2 + x3));
  const dy = Math.max(Math.abs(y0 - 2 * y1 + y2), Math.abs(y1 - 2 * y2 + y3));
  const dd = Math.hypot(dx, dy);
  const n = Math.max(1, Math.min(32, Math.ceil(Math.sqrt((0.75 * dd) / tol))));
  let px = x0;
  let py = y0;
  for (let i = 1; i <= n; i++) {
    const t = i / n;
    const u = 1 - t;
    const a = u * u * u;
    const b = 3 * u * u * t;
    const c = 3 * u * t * t;
    const d = t * t * t;
    const x = a * x0 + b * x1 + c * x2 + d * x3;
    const y = a * y0 + b * y1 + c * y2 + d * y3;
    const f = flags | SEG_CURVE | (i === 1 ? SEG_START_REAL : 0) | (i === n ? SEG_END_REAL : 0);
    sink.push(px, py, x, y, f, width);
    px = x;
    py = y;
  }
}

export type SegmentSet = Omit<VectorSheetData, 'width' | 'height'>;

export function extractSegments(
  fnArray: ArrayLike<number>,
  argsArray: ArrayLike<unknown>,
  viewTransform: Matrix,
  opts: ExtractOptions = {},
): SegmentSet {
  const sink = new Sink(opts.maxSegments ?? DEFAULT_MAX_SEGMENTS);
  const tol = opts.curveTolerance ?? 0.25;
  let ctm: Matrix = viewTransform;
  let lineWidth = 1;
  const stack: Array<{ ctm: Matrix; lineWidth: number }> = [];

  const n = fnArray.length;
  for (let i = 0; i < n; i++) {
    const fn = fnArray[i]!;
    const args = argsArray[i] as unknown[] | null;
    switch (fn) {
      case OP.save:
        stack.push({ ctm, lineWidth });
        break;
      case OP.restore: {
        const s = stack.pop();
        if (s) {
          ctm = s.ctm;
          lineWidth = s.lineWidth;
        }
        break;
      }
      case OP.transform:
        if (args && args.length >= 6) ctm = composeMatrix(ctm, args as unknown as Matrix);
        break;
      case OP.paintFormXObjectBegin:
        stack.push({ ctm, lineWidth });
        if (args && Array.isArray(args[0]) && (args[0] as number[]).length >= 6) {
          ctm = composeMatrix(ctm, args[0] as unknown as Matrix);
        }
        break;
      case OP.paintFormXObjectEnd: {
        const s = stack.pop();
        if (s) {
          ctm = s.ctm;
          lineWidth = s.lineWidth;
        }
        break;
      }
      case OP.setLineWidth:
        if (args && typeof args[0] === 'number') lineWidth = args[0];
        break;
      case OP.constructPath: {
        if (!args) break;
        const paint = args[0] as number;
        const stroke =
          paint === OP.stroke || paint === OP.closeStroke || paint === OP.fillStroke ||
          paint === OP.eoFillStroke || paint === OP.closeFillStroke || paint === OP.closeEOFillStroke;
        const fill =
          paint === OP.fill || paint === OP.eoFill || paint === OP.fillStroke ||
          paint === OP.eoFillStroke || paint === OP.closeFillStroke || paint === OP.closeEOFillStroke;
        if (!stroke && !fill) break; // clip / endPath: not geometry
        const data = (args[1] as ArrayLike<number>[] | null)?.[0];
        if (!data) break;
        const scale = Math.sqrt(Math.abs(ctm[0] * ctm[3] - ctm[1] * ctm[2]));
        const w = stroke ? lineWidth * scale : 0;
        emitPath(sink, data, ctm, (stroke ? SEG_STROKE : 0) | (fill ? SEG_FILL : 0), w, tol);
        break;
      }
      default:
        break;
    }
  }

  const count = sink.count;
  return {
    coords: sink.coords.subarray(0, count * 4),
    flags: sink.flags.subarray(0, count),
    widths: sink.widths.subarray(0, count),
    count,
    truncated: sink.truncated,
  };
}

function emitPath(
  sink: Sink,
  d: ArrayLike<number>,
  m: Matrix,
  kind: number,
  width: number,
  tol: number,
): void {
  const [a, b, c, dd, e, f] = m;
  const tx = (x: number, y: number) => a * x + c * y + e;
  const ty = (x: number, y: number) => b * x + dd * y + f;
  const base = kind | SEG_START_REAL | SEG_END_REAL;
  let sx = 0;
  let sy = 0;
  let cx = 0;
  let cy = 0;
  let open = false;
  for (let i = 0; i < d.length; ) {
    const op = d[i++]!;
    if (op === DRAW_MOVE) {
      const x = tx(d[i]!, d[i + 1]!);
      const y = ty(d[i]!, d[i + 1]!);
      i += 2;
      sx = cx = x;
      sy = cy = y;
      open = true;
    } else if (op === DRAW_LINE) {
      const x = tx(d[i]!, d[i + 1]!);
      const y = ty(d[i]!, d[i + 1]!);
      i += 2;
      if (!open) {
        sx = cx;
        sy = cy;
        open = true;
      }
      sink.push(cx, cy, x, y, base, width);
      cx = x;
      cy = y;
    } else if (op === DRAW_CUBIC) {
      const x1 = tx(d[i]!, d[i + 1]!);
      const y1 = ty(d[i]!, d[i + 1]!);
      const x2 = tx(d[i + 2]!, d[i + 3]!);
      const y2 = ty(d[i + 2]!, d[i + 3]!);
      const x3 = tx(d[i + 4]!, d[i + 5]!);
      const y3 = ty(d[i + 4]!, d[i + 5]!);
      i += 6;
      flattenCubic(sink, cx, cy, x1, y1, x2, y2, x3, y3, tol, kind, width);
      cx = x3;
      cy = y3;
    } else if (op === DRAW_QUAD) {
      // Quadratic as the equivalent cubic.
      const qx = tx(d[i]!, d[i + 1]!);
      const qy = ty(d[i]!, d[i + 1]!);
      const x3 = tx(d[i + 2]!, d[i + 3]!);
      const y3 = ty(d[i + 2]!, d[i + 3]!);
      i += 4;
      flattenCubic(
        sink, cx, cy,
        cx + (2 / 3) * (qx - cx), cy + (2 / 3) * (qy - cy),
        x3 + (2 / 3) * (qx - x3), y3 + (2 / 3) * (qy - y3),
        x3, y3, tol, kind, width,
      );
      cx = x3;
      cy = y3;
    } else if (op === DRAW_CLOSE) {
      if (open) sink.push(cx, cy, sx, sy, base, width);
      cx = sx;
      cy = sy;
    } else {
      return; // unknown opcode: stop rather than misread coordinates
    }
  }
}

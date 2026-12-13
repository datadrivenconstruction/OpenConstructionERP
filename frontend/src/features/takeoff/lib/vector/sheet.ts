// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * `VectorSheet`: the object other takeoff features import.
 *
 *   const sheet = await loadVectorSheet(page);   // cached per page
 *   sheet.snap({ x, y }, { radius: 12 / zoom });  // magnetic cursor
 *   sheet.index.queryRect(...)                    // region / fill / sweep work
 *   sheet.segment(i), sheet.flags[i], sheet.widths[i]
 *
 * Extraction and index build run in a Web Worker; querying is synchronous on
 * the main thread (microseconds) because the index arrays are transferred back.
 */

import { extractSegments, type ExtractOptions } from './extract';
import { buildIndex, SegmentIndex } from './index';
import { findSnap } from './snap';
import type { SegmentIndexData, SnapHit, SnapOptions, VectorSheetData } from './types';

export class VectorSheet {
  readonly index: SegmentIndex;

  constructor(
    readonly data: VectorSheetData,
    indexData: SegmentIndexData,
  ) {
    this.index = new SegmentIndex(indexData);
  }

  get count(): number {
    return this.data.count;
  }
  get width(): number {
    return this.data.width;
  }
  get height(): number {
    return this.data.height;
  }
  get truncated(): boolean {
    return this.data.truncated;
  }
  get flags(): Uint8Array {
    return this.data.flags;
  }
  get widths(): Float32Array {
    return this.data.widths;
  }
  segment(i: number): [number, number, number, number] {
    return this.index.segment(i);
  }
  snap(cursor: { x: number; y: number }, opts: SnapOptions): SnapHit | null {
    return findSnap(this.index, this.data.flags, cursor, opts);
  }
}

/** Build a sheet from an operator list in the calling thread (tests, fallback). */
export function buildVectorSheet(
  fnArray: ArrayLike<number>,
  argsArray: ArrayLike<unknown>,
  viewTransform: readonly [number, number, number, number, number, number],
  size: { width: number; height: number },
  opts?: ExtractOptions,
): VectorSheet {
  const seg = extractSegments(fnArray, argsArray, viewTransform, opts);
  const coords = seg.coords.slice();
  const index = buildIndex(coords, seg.count);
  return new VectorSheet(
    { ...size, coords, flags: seg.flags.slice(), widths: seg.widths.slice(), count: seg.count, truncated: seg.truncated },
    index,
  );
}

/** Worker reply shape (kept here so worker and client share one definition). */
export interface VectorWorkerReply {
  id: number;
  ok: boolean;
  error?: string;
  sheet?: VectorSheetData;
  index?: Omit<SegmentIndexData, 'coords'>;
}

export interface VectorWorkerRequest {
  id: number;
  fnArray: ArrayLike<number>;
  argsArray: ArrayLike<unknown>;
  viewTransform: [number, number, number, number, number, number];
  width: number;
  height: number;
  opts?: ExtractOptions;
}

let worker: Worker | null = null;
let seq = 0;
const pending = new Map<number, { resolve: (s: VectorSheet) => void; reject: (e: Error) => void }>();

function getWorker(): Worker | null {
  if (typeof Worker === 'undefined') return null;
  if (worker) return worker;
  try {
    worker = new Worker(new URL('./vector.worker.ts', import.meta.url), { type: 'module' });
  } catch {
    return null;
  }
  worker.onmessage = (ev: MessageEvent<VectorWorkerReply>) => {
    const r = ev.data;
    const p = pending.get(r.id);
    if (!p) return;
    pending.delete(r.id);
    if (r.ok && r.sheet && r.index) p.resolve(new VectorSheet(r.sheet, { ...r.index, coords: r.sheet.coords }));
    else p.reject(new Error(r.error ?? 'vector worker failed'));
  };
  worker.onerror = () => {
    for (const p of pending.values()) p.reject(new Error('vector worker crashed'));
    pending.clear();
    worker?.terminate();
    worker = null;
  };
  return worker;
}

/** Minimal slice of a pdf.js page this module needs (keeps pdf.js out of the worker). */
export interface VectorPageSource {
  getViewport(p: { scale: number }): { transform: number[]; width: number; height: number };
  getOperatorList(): Promise<{ fnArray: ArrayLike<number>; argsArray: ArrayLike<unknown> }>;
}

const cache = new WeakMap<object, Promise<VectorSheet>>();

export function loadVectorSheet(page: VectorPageSource, opts?: ExtractOptions): Promise<VectorSheet> {
  const hit = cache.get(page);
  if (hit) return hit;
  const p = (async () => {
    const vp = page.getViewport({ scale: 1 });
    const ol = await page.getOperatorList();
    const t = vp.transform as [number, number, number, number, number, number];
    const w = getWorker();
    if (!w) return buildVectorSheet(ol.fnArray, ol.argsArray, t, { width: vp.width, height: vp.height }, opts);
    const id = ++seq;
    return new Promise<VectorSheet>((resolve, reject) => {
      pending.set(id, { resolve, reject });
      const req: VectorWorkerRequest = {
        id, fnArray: ol.fnArray, argsArray: ol.argsArray, viewTransform: t,
        width: vp.width, height: vp.height, opts,
      };
      w.postMessage(req);
    });
  })();
  cache.set(page, p);
  p.catch(() => cache.delete(page));
  return p;
}

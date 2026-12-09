// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Main-thread entry to sheet OCR.
 *
 *   const page = await sheetOcr.read({ sheet, page, source, langs, pxPerUnit, ... });
 *
 * One read runs at a time in a worker (the models are large and the work is CPU bound); the result is
 * cached per sheet; and when the device cannot do it (models not hosted, WebAssembly unavailable, a
 * language without an on-device recogniser, an out-of-memory worker) the stored page is read on the server
 * instead, so a sheet is never left unread for a technical reason.
 */

import { cacheKey, createResultCache, type OcrResultCache } from './result-cache';
import { scriptsForLangs } from './models';
import { ModelIntegrityError, ModelUnavailableError } from './model-store';
import type { FromWorker, SerialOptions, ToWorker } from './protocol';
import type { OcrPage, OcrProgress, RasterSource } from './types';

export interface WorkerLike {
  postMessage(m: ToWorker, transfer?: Transferable[]): void;
  terminate(): void;
  onmessage: ((ev: MessageEvent<FromWorker>) => void) | null;
  onerror: ((ev: ErrorEvent) => void) | null;
}

export interface SheetOcrRequest {
  /** Stable identity of the sheet content (document id plus a revision or size stamp). */
  sheet: string;
  /** 1-based page number. */
  page: number;
  /** Raster pixels per PDF unit of `source`. */
  pxPerUnit: number;
  source: RasterSource;
  langs?: string[];
  options?: SerialOptions;
  signal?: AbortSignal;
  onProgress?: (p: OcrProgress) => void;
  /** Server read used when the device cannot (omit to surface the error instead). */
  fallback?: () => Promise<OcrPage>;
  /** Ignore a cached result and read again. */
  refresh?: boolean;
}

export interface OcrClientDeps {
  createWorker?: () => WorkerLike;
  cache?: OcrResultCache;
  /** Terminate the idle worker (frees the models' memory) after this many ms. */
  idleMs?: number;
}

/** Errors after which the server read is the right answer. */
export function isDeviceFailure(e: unknown): boolean {
  if (e instanceof ModelUnavailableError || e instanceof ModelIntegrityError) return true;
  const name = (e as { name?: string })?.name ?? '';
  const msg = String((e as { message?: string })?.message ?? '');
  return name === 'ModelUnavailableError' || name === 'ModelIntegrityError' || /WebAssembly|wasm|out of memory|Aborted\(|no available backend/i.test(msg);
}

export function createOcrClient(deps: OcrClientDeps = {}) {
  const cache = deps.cache ?? createResultCache();
  const idleMs = deps.idleMs ?? 60_000;
  const make =
    deps.createWorker ??
    (() => new Worker(new URL('./ocr.worker.ts', import.meta.url), { type: 'module' }) as unknown as WorkerLike);

  let worker: WorkerLike | null = null;
  let idleTimer: ReturnType<typeof setTimeout> | null = null;
  let seq = 0;
  let chain: Promise<unknown> = Promise.resolve();
  const inflight = new Map<string, Promise<OcrPage>>();
  const jobs = new Map<number, { source: RasterSource; onProgress?: (p: OcrProgress) => void; done(p: OcrPage): void; fail(e: Error): void; ready?: () => void }>();

  function ensureWorker(): WorkerLike {
    if (idleTimer) clearTimeout(idleTimer);
    if (worker) return worker;
    const w = make();
    w.onmessage = (ev) => {
      const m = ev.data;
      const job = jobs.get(m.id as number);
      if (m.t === 'source-req' && job) {
        Promise.resolve(job.source.read(m.x, m.y, m.w, m.h, m.outW, m.outH, m.mode))
          .then((data) => w.postMessage({ t: 'source-result', reqId: m.reqId, data }))
          .catch((e: Error) => w.postMessage({ t: 'source-error', reqId: m.reqId, message: String(e?.message ?? e) }));
      } else if (m.t === 'progress') job?.onProgress?.(m.p);
      else if (m.t === 'done') job?.done(m.page);
      else if (m.t === 'prepared') job?.ready?.();
      else if (m.t === 'error') {
        const err = new Error(m.message);
        err.name = m.name;
        job?.fail(err);
      }
    };
    w.onerror = (ev) => {
      const err = new Error(ev.message || 'OCR worker failed');
      for (const j of jobs.values()) j.fail(err);
      w.terminate();
      if (worker === w) worker = null;
    };
    worker = w;
    return w;
  }

  function scheduleIdle() {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      if (jobs.size === 0 && worker) {
        worker.terminate();
        worker = null;
      }
    }, idleMs);
  }

  function runOnDevice(req: SheetOcrRequest): Promise<OcrPage> {
    return new Promise<OcrPage>((resolve, reject) => {
      const id = ++seq;
      const w = ensureWorker();
      const abort = () => {
        w.postMessage({ t: 'abort', id });
      };
      req.signal?.addEventListener('abort', abort, { once: true });
      const finish = () => {
        jobs.delete(id);
        req.signal?.removeEventListener('abort', abort);
        scheduleIdle();
      };
      jobs.set(id, {
        source: req.source,
        onProgress: req.onProgress,
        done: (p) => (finish(), resolve(p)),
        fail: (e) => (finish(), reject(e)),
      });
      w.postMessage({
        t: 'read',
        id,
        width: req.source.width,
        height: req.source.height,
        options: { ...req.options, langs: req.langs ?? ['en'] },
      });
    });
  }

  async function read(req: SheetOcrRequest): Promise<OcrPage> {
    const langs = req.langs ?? ['en'];
    const key = cacheKey({ sheet: req.sheet, page: req.page, langs, pxPerUnit: req.pxPerUnit });
    if (!req.refresh) {
      const hit = await cache.get(key);
      if (hit) return hit;
    }
    const running = inflight.get(key);
    if (running) return running;

    const job = (async () => {
      // jobs run one after another; a caller that gave up while queued never starts
      const result = chain.then(async () => {
        if (req.signal?.aborted) throw new DOMException('OCR aborted', 'AbortError');
        const { unsupported } = scriptsForLangs(langs);
        let page: OcrPage;
        if (unsupported.length === langs.length && req.fallback) {
          page = await req.fallback();
        } else {
          try {
            page = await runOnDevice(req);
          } catch (e) {
            if ((e as Error).name === 'AbortError' || !req.fallback || !isDeviceFailure(e)) throw e;
            page = await req.fallback();
          }
        }
        return { ...page, pxPerUnit: req.pxPerUnit };
      });
      chain = result.catch(() => undefined);
      const page = await result;
      await cache.put(key, page);
      return page;
    })().finally(() => inflight.delete(key));
    inflight.set(key, job);
    return job;
  }

  /** Fetch and verify the models for the languages ahead of time (no sheet involved). */
  function prefetch(langs: string[], onProgress?: (p: OcrProgress) => void): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      const id = ++seq;
      const w = ensureWorker();
      jobs.set(id, {
        source: { width: 0, height: 0, read: () => new Uint8Array(0) },
        onProgress,
        done: () => undefined,
        fail: (e) => (jobs.delete(id), scheduleIdle(), reject(e)),
        ready: () => (jobs.delete(id), scheduleIdle(), resolve()),
      });
      w.postMessage({ t: 'prepare', id, langs });
    });
  }

  return {
    read,
    prefetch,
    cache,
    dispose() {
      if (idleTimer) clearTimeout(idleTimer);
      worker?.postMessage({ t: 'dispose' });
      worker?.terminate();
      worker = null;
    },
  };
}

export type OcrClient = ReturnType<typeof createOcrClient>;

let shared: OcrClient | null = null;
/** The app-wide client (one worker, one cache). */
export function sheetOcr(): OcrClient {
  return (shared ??= createOcrClient());
}

// DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
// Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
/**
 * Worker entry: owns the onnxruntime-web sessions and runs the reader off the main thread. Pixels are
 * pulled from the main thread region by region (`source-req`), so a large sheet never has to be copied
 * into the worker whole.
 */

import * as ort from 'onnxruntime-web/wasm';
import wasmUrl from 'onnxruntime-web/ort-wasm-simd-threaded.wasm?url';
import { createOcrEngine, type OcrEngine } from './engine';
import { createModelStore } from './model-store';
import type { FromWorker, ToWorker } from './protocol';
import type { OrtLike } from './ort-backend';
import type { RasterSource } from './types';

declare const self: DedicatedWorkerGlobalScope;

ort.env.wasm.wasmPaths = { wasm: wasmUrl } as never;
// Threads need cross-origin isolation (SharedArrayBuffer); without it one thread is the only option.
ort.env.wasm.numThreads = (self as unknown as { crossOriginIsolated?: boolean }).crossOriginIsolated ? Math.min(4, self.navigator.hardwareConcurrency || 2) : 1;

let engine: OcrEngine | null = null;
const getEngine = () => (engine ??= createOcrEngine(ort as unknown as OrtLike, createModelStore()));
const post = (m: FromWorker) => self.postMessage(m);

const controllers = new Map<number, AbortController>();
const pending = new Map<number, { resolve(d: Uint8Array): void; reject(e: Error): void }>();
let reqSeq = 0;

function remoteSource(id: number, width: number, height: number): RasterSource {
  return {
    width,
    height,
    read: (x, y, w, h, outW, outH, mode) =>
      new Promise<Uint8Array>((resolve, reject) => {
        const reqId = ++reqSeq;
        pending.set(reqId, { resolve, reject });
        post({ t: 'source-req', id, reqId, x, y, w, h, outW, outH, mode });
      }),
  };
}

self.onmessage = async (ev: MessageEvent<ToWorker>) => {
  const m = ev.data;
  if (m.t === 'source-result') {
    pending.get(m.reqId)?.resolve(m.data);
    pending.delete(m.reqId);
  } else if (m.t === 'source-error') {
    pending.get(m.reqId)?.reject(new Error(m.message));
    pending.delete(m.reqId);
  } else if (m.t === 'abort') {
    controllers.get(m.id)?.abort();
  } else if (m.t === 'dispose') {
    await engine?.dispose();
    engine = null;
  } else if (m.t === 'prepare') {
    try {
      await getEngine().prepare(m.langs, (p) => post({ t: 'progress', id: m.id, p }));
      post({ t: 'prepared', id: m.id });
    } catch (e) {
      post({ t: 'error', id: m.id, name: (e as Error).name, message: (e as Error).message });
    }
  } else if (m.t === 'read') {
    const ac = new AbortController();
    controllers.set(m.id, ac);
    try {
      const page = await getEngine().read(remoteSource(m.id, m.width, m.height), {
        ...m.options,
        signal: ac.signal,
        onProgress: (p) => post({ t: 'progress', id: m.id, p }),
      });
      post({ t: 'done', id: m.id, page });
    } catch (e) {
      post({ t: 'error', id: m.id, name: (e as Error).name, message: (e as Error).message });
    } finally {
      controllers.delete(m.id);
    }
  }
};
